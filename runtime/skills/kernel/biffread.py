"""零依赖最小 BIFF8(.xls) 读取器——越南 NSO 月度表专用。

项目红线零第三方依赖;.xls 是 OLE2 复合文档容器 + BIFF8 记录流,
本模块用 struct 实现恰好够用的子集:
- OLE2:扇区 FAT 链 + 目录项定位 "Workbook"/"Book" 流(含 miniFAT 小流);
  头部 DIFAT 109 槽足够本用例文件(数百 KB),不实现 DIFAT 续链;
- BIFF8:BOF/EOF 顺序切表;SST 共享串(UTF-16/latin1,富文本段跳过;
  串跨 CONTINUE 记录的拼接按"剔除 CONTINUE 记录头后直接续"处理——
  本用例(越南 E 表)实测无跨界串,跨界属边缘情形按尽力解码);
  单元格 LABELSST/NUMBER/RK/MULRK/LABEL/FORMULA 数值结果。
  样式/公式文本/日期格式一律不解(调用方只取标签与数值)。
"""
import math
import struct


def _read_ole_stream(data: bytes, want_lower: str):
    """返回目录中指定名字流的字节;找不到返回 None。"""
    if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError("非 OLE2 复合文档(签名不符)")
    sect_shift, = struct.unpack_from("<H", data, 0x1E)
    mini_shift, = struct.unpack_from("<H", data, 0x20)
    sect_size = 1 << sect_shift
    mini_size = 1 << mini_shift
    dir_start, = struct.unpack_from("<I", data, 0x30)
    mini_fat_start, = struct.unpack_from("<I", data, 0x3C)

    # FAT 表:头部 DIFAT 109 槽(本用例足够)→ {扇区号: 下一跳}。
    # 判例:DIFAT 第 j 槽的 FAT 扇区描述卷上第 j*(sect_size/4)批扇区,
    # 与该 FAT 扇区自身的扇区号无关(踩坑:按扇区号编址会把链全读断)。
    fat = {}
    for j, fs in enumerate(struct.unpack_from("<109I", data, 0x4C)):
        if fs >= 0xFFFFFFFA or (fs + 1) * sect_size + sect_size > len(data):
            continue
        vals = struct.unpack_from(f"<{sect_size // 4}I", data,
                                  (fs + 1) * sect_size)
        for i, v in enumerate(vals):
            fat[j * (sect_size // 4) + i] = v

    def read_chain(start):
        out, s, seen = [], start, set()
        while s < 0xFFFFFFFA and s not in seen:
            seen.add(s)
            out.append(data[(s + 1) * sect_size:(s + 2) * sect_size])
            s = fat.get(s, 0xFFFFFFFE)
        return b"".join(out)

    dir_data = read_chain(dir_start)
    entries = []
    for i in range(len(dir_data) // 128):
        e = dir_data[i * 128:(i + 1) * 128]
        name_len, = struct.unpack_from("<H", e, 64)
        if name_len < 2:
            continue
        name = e[:max(0, name_len - 2)].decode("utf-16-le", "ignore")
        entries.append((name, e[66],
                        *struct.unpack_from("<II", e, 116)))
    root = next((e for e in entries if e[1] == 5), None)
    mini_fat = {}
    if mini_fat_start < 0xFFFFFFFA:
        mf = read_chain(mini_fat_start)
        for i in range(0, len(mf) - 3, 4):
            mini_fat[i // 4], = struct.unpack_from("<I", mf, i)
    mini_stream = read_chain(root[2])[:root[3]] if root else b""

    for name, etype, start, size in entries:
        if etype != 2 or name.lower() != want_lower:
            continue
        if size >= 4096:
            return read_chain(start)[:size]
        out, s, seen = [], start, set()
        while s < 0xFFFFFFFA and s not in seen:
            seen.add(s)
            out.append(mini_stream[s * mini_size:(s + 1) * mini_size])
            s = mini_fat.get(s, 0xFFFFFFFE)
        return b"".join(out)[:size]
    return None


def _rk_to_double(raw: int) -> float:
    """RK 值解包:bit0=÷100 修正,bit1=整数位,高 30 位为有符号载荷。"""
    hundred = raw & 1
    is_int = raw & 2
    if is_int:
        # 高 30 位为有符号二补码整数（MS-XLS RkNumber）
        signed = raw - 0x100000000 if (raw & 0x80000000) else raw
        val = float(signed >> 2)
    else:
        # IEEE754 double 高 32 位=rk 低 30 位左移 2(低 2 位为标志),低 32 位=0
        val = struct.unpack("<d", b"\x00\x00\x00\x00"
                            + struct.pack("<I", raw & 0xFFFFFFFC))[0]
    return val / 100.0 if hundred else val


def _parse_sst(data: bytes):
    """SST 记录体(已剥 4 字节记录头并拼接 CONTINUE)→ 共享字符串列表。"""
    if len(data) < 8:
        return []
    _, unique = struct.unpack_from("<II", data, 0)
    out = []
    pos = 8
    for _ in range(unique):
        if pos + 3 > len(data):
            break
        cchars, = struct.unpack_from("<H", data, pos)
        pos += 2
        flags = data[pos]
        pos += 1
        rich = 0
        if flags & 8:
            if pos + 2 > len(data):
                break
            rich, = struct.unpack_from("<H", data, pos)
            pos += 2
        cext = 0
        if flags & 4:
            if pos + 4 > len(data):
                break
            cext, = struct.unpack_from("<I", data, pos)
            pos += 4
        utf16 = bool(flags & 1)
        take = cchars * (2 if utf16 else 1)
        raw = data[pos:pos + take]
        # FormatRun 项每项 4 字节；cbExtRst(cext) 本身即为字节数
        pos += take + rich * 4 + cext
        out.append(raw.decode("utf-16-le", "ignore") if utf16
                   else raw.decode("latin-1", "ignore"))
    return out


def read_workbook(stream: bytes):
    """BIFF8 Workbook 流 → [(sheet_name, {(row,col): value})]。"""
    pos = 0
    sheets = []
    cur = None
    bof_depth = 0
    bound_names = []
    bound_by_offset = {}
    ws_idx = 0
    sst = []
    pending = []          # SST 主记录 + CONTINUE 体累积

    while pos + 4 <= len(stream):
        rec_pos = pos
        rid, rlen = struct.unpack_from("<HH", stream, pos)
        body = stream[pos + 4:pos + 4 + rlen]
        pos += 4 + rlen
        if rid == 0x00FC or (rid == 0x003C and pending):
            pending.append(body)
            continue
        if pending:
            sst = _parse_sst(b"".join(pending))
            pending = []
        if rid == 0x0085 and len(body) >= 8:    # BOUNDSHEET:按顺序与偏移登记工作表名
            lb_ply_pos, = struct.unpack_from("<I", body, 0)
            cch, flags = body[6], body[7]
            if flags & 1:
                sname = body[8:8 + cch * 2].decode("utf-16-le", "ignore")
            else:
                sname = body[8:8 + cch].decode("latin-1", "ignore")
            bound_names.append(sname)
            if lb_ply_pos:
                bound_by_offset[lb_ply_pos] = sname
        elif rid == 0x0809:                     # BOF:区分 Globals/工作表/嵌套图表子流
            dt = struct.unpack_from("<H", body, 2)[0] if len(body) >= 4 else 0x0010
            bof_depth += 1
            if bof_depth == 1:
                if dt == 0x0005:                # Workbook Globals，不作为工作表产出
                    cur = None
                else:
                    name = bound_by_offset.get(rec_pos)
                    if name is None:
                        name = bound_names[ws_idx] if ws_idx < len(bound_names) else ""
                    ws_idx += 1
                    cur = {}
                    sheets.append((name, cur))
        elif rid == 0x000A:                     # EOF:结束当前子流
            if bof_depth > 0:
                bof_depth -= 1
            if bof_depth == 0:
                cur = None
        elif cur is None or bof_depth != 1:
            continue
        elif rid == 0x00FD and len(body) >= 10:  # LABELSST
            r, c = struct.unpack_from("<HH", body, 0)
            idx, = struct.unpack_from("<I", body, 6)
            cur[(r, c)] = sst[idx] if idx < len(sst) else ""
        elif rid == 0x0203 and len(body) >= 14:  # NUMBER
            r, c = struct.unpack_from("<HH", body, 0)
            val = struct.unpack_from("<d", body, 6)[0]
            if math.isfinite(val):
                cur[(r, c)] = val
        elif rid == 0x027E and len(body) >= 10:  # RK
            r, c = struct.unpack_from("<HH", body, 0)
            raw, = struct.unpack_from("<I", body, 6)
            cur[(r, c)] = _rk_to_double(raw)
        elif rid == 0x00BD and len(body) >= 6:   # MULRK
            r, cf = struct.unpack_from("<HH", body, 0)
            n = (len(body) - 6) // 6
            for i in range(n):
                raw, = struct.unpack_from("<I", body, 6 + i * 6)
                cur[(r, cf + i)] = _rk_to_double(raw)
        elif rid == 0x0204 and len(body) >= 9:   # LABEL(BIFF8 内联串)
            r, c = struct.unpack_from("<HH", body, 0)
            cch, = struct.unpack_from("<H", body, 6)
            flags = body[8]
            if flags & 1:
                cur[(r, c)] = body[9:9 + cch * 2].decode("utf-16-le", "ignore")
            else:
                cur[(r, c)] = body[9:9 + cch].decode("latin-1", "ignore")
        elif rid == 0x0006 and len(body) >= 14:  # FORMULA:仅取数值结果(高 2 字节 0xFFFF 为非数值标记)
            if body[12:14] != b"\xff\xff":
                r, c = struct.unpack_from("<HH", body, 0)
                val = struct.unpack_from("<d", body, 6)[0]
                if math.isfinite(val):
                    cur[(r, c)] = val
    return sheets


def sheets_from_bytes(data: bytes):
    """文件字节 → [(表名, 行×列网格)];空单元格=None 保持列对齐。"""
    stream = _read_ole_stream(data, "workbook") or _read_ole_stream(data, "book")
    if stream is None:
        raise ValueError("OLE 容器中无 Workbook/Book 流")
    result = []
    for name, cells in read_workbook(stream):
        maxc = max((c for _, c in cells), default=-1)
        maxr = max((r for r, _ in cells), default=-1)
        grid = [[None] * (maxc + 1) for _ in range(maxr + 1)]
        for (r, c), v in cells.items():
            grid[r][c] = v
        result.append((name, grid))
    return result
