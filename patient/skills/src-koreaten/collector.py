"""韩国旬报多通道档案:korea_tenraw 的 wayback / kcs_attach 通道与覆盖率报告。

2026-11-07 旬报全史存档任务(用户需求:过往旬报尽量追溯到 2019,
每月三期 P1/P2/M;多通道获取、每通道结果分开存档互为备份,并据此
知道哪些方法稳定哪些不好用)。korea_flash 仍是下游解析层(现算消费),
本模块维护**原始文档层** korea_tenraw:

- channel=kcs_news —— 官网新闻页散文,sp/koreacustoms.py 采集时同步
  写入(含附件 fileKey 清单),本模块不负责;
- channel=wayback —— web.archive.org 快照备份。判例(2026-11-07 实测):
  * web.archive.org 本机**直连超时,须代理**(config koreaten.proxy 留空=
    跟随环境变量 http(s)_proxy,可显式填代理 URL 覆盖;与 Google News
    RSS 同款);
  * CDX 前缀查 selectNttInfo.do 有 500+ 唯一 URL(2020 年起,2022 年代
    的 URL 甚至无 nttSnUrl 令牌——快照直接就是内容,绕开政府站限流);
  * CDX 大页(limit≥1000)易 502/503:limit=1000+collapse=urlkey+
    showResumeKey 分页,5xx 退避重试,失败即用已取部分(增量幂等);
  * 快照抓快了**429 Too Many Requests**:snapshot_sleep 默认 3s,
    429/503 退避 90s×尝试数,单快照 3 次败弃,留下轮再试;
  * 快照取法 /web/{ts}id_/{original}(id_=原始字节免 wayback 模板壳,
    original 的 &amp; 须还原);<title> 带"관세청-"前缀,h3 才是纯标题;
    存档页可能本身就是令牌失效空壳 → 解析 MISS 自然跳过;
  * 2019 以前的快照照收(档案层不裁剪),korea_flash 只补 start 之后。
- channel=kcs_attach —— 官方附件文档(.pdf+.hwpx 同报双格式)。
  /common/nttFileDownload.do?fileKey={hex32} **免会话直连**,fileKey
  从任一通道的详情页(live 或 wayback 快照)HTML 抽取,跨年仍有效;
  hwpx=Hancom OOXML:zipfile 读 Contents/section*.xml,段落=<hp:p>内
  <hp:t> 拼接(Preview/PrvText.txt 兜底);**老版 .hwp(OLE2,2019-2024
  主格式)正文流加密读不出,但 PrvText 预览流是明文 UTF-16LE,内容=
  文档头部约 2K 字恰含총괄数值段(_hwp_prvtext,OLE2 层复用
  biffread._read_ole_stream;2026-11-10 判例:13 期 attach-only 缺口
  由此破局,2019 年 9 期与官网散文逐位对数一致)**。内容=官方新闻稿
  文档,**比网页散文富**(月별수출입현황史表/年内累计/조업일수),但无
  分国别商品表("PDF 含全表"假设已证伪);文件落 data/korea/attach/,
  sha1+路径+大小存 extra,期号级聚合一行(fmt=attach,raw=hwpx/PrvText
  提取文本)。attach_pass 末尾自动跑 flash_fill_from_archives:档案层
  →korea_flash 补缺+旧行 NULL 三列 COALESCE(数值不猜,MISS 即留缺)。

纪律:SQLite 单写者——本模块写库须与其他写进程串行;对 customs.go.kr
下载保持 attach_sleep(默认 1.5s)+冷却重试;一切幂等(快照 URL 已在库
即跳过、文件存在即跳过、INSERT OR REPLACE)。
"""
import errno
import hashlib
import html as html_mod
import io
import json
import re
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, timedelta
from pathlib import Path

from . import biffread, db, koreacustoms
_read_ole_stream = biffread._read_ole_stream

ATTACH_DIR = db.REPO_ROOT / "data" / "korea" / "attach"
CDX_CACHE = db.REPO_ROOT / "data" / "cache" / "wayback_cdx.json"
DOWNLOAD_URL = "https://www.customs.go.kr/common/nttFileDownload.do"


def _local_attach(path):
    """登记路径 → 当前 ATTACH_DIR 下的本地文件(位置无关)。

    extra.files[].path 存的是登记时的绝对路径:跨仓库迁移与容器挂载
    (/srv/trade-pulse)下旧路径一律失效,若按原路径判「已归档」会把全部
    附件重下一遍(2026-12-01 ship-pulse→patient 迁移判例:544 份)。文件名
    ={期号}__{附件名} 全局唯一,按文件名落到当前目录即可。"""
    return ATTACH_DIR / Path(path).name
WB_CDX = ("https://web.archive.org/cdx/search/cdx?"
          "url=customs.go.kr/kcs/na/ntt/selectNttInfo.do&matchType=prefix"
          "&output=json&collapse=urlkey&fl=timestamp,original,statuscode"
          "&limit=1000&showResumeKey=true")


def _opener(proxy):
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler(
            {"http": proxy, "https": proxy}))
    return urllib.request.build_opener(*handlers)


def _wb_get(opener, url, timeout=60, tries=3):
    """wayback 专用 GET:429/503 长退避(本机代理出口 IP 易触发)。"""
    last = None
    for t in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with opener.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 502, 503) and t < tries:
                time.sleep(90 * t)
                continue
            raise
        except Exception as e:  # noqa: BLE001 网络抖动退避
            last = e
            if t < tries:
                time.sleep(20 * t)
                continue
            raise
    raise last


def _cdx_all(opener, page_cap):
    """CDX 分页拉取 → [(ts, original, statuscode)];失败即用已取部分。"""
    rows, resume = [], None
    for _ in range(page_cap):
        url = WB_CDX + (f"&resumeKey={resume}" if resume else "")
        try:
            page = json.loads(_wb_get(opener, url, timeout=60, tries=2))
        except Exception as e:  # noqa: BLE001
            print(f"[koreaten] CDX 页失败({str(e)[:60]}),用已取 {len(rows)} 行续跑")
            break
        body = [r for r in page if len(r) == 3]
        keys = [r for r in page if len(r) == 1]
        rows += body
        if keys and keys[0] and keys[0][0]:
            resume = keys[0][0]
            time.sleep(2)
        else:
            break  # 最后一页(无 resumeKey)
    return rows


def _snapshot_title(html):
    """快照/详情页 → 纯文章标题。h3 优先;<title> 形如
    '관세청-2026년 10월 수출입 현황 [잠정치]',须剥站点前缀。"""
    m = re.search(r"<h3[^>]*>\s*([^<]{5,120}?)\s*</h3>", html)
    if m and "수출입" in m.group(1):
        return html_mod.unescape(m.group(1)).strip()
    m = re.search(r"<title>([^<]*)</title>", html)
    if m:
        t = html_mod.unescape(m.group(1)).strip()
        return t.split("관세청-", 1)[-1] if "관세청-" in t else t
    return None


def _parse_snapshot(html):
    """wayback 快照 → dict(period/seg/basis/数值/附件/发布日)或 None。"""
    title = _snapshot_title(html)
    if not title:
        return None
    parsed = koreacustoms._parse_title(title)
    if not parsed:
        return None
    period, seg, basis, d1, d2 = parsed
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    body = koreacustoms._parse_body(text)
    if not body:
        return None
    pub = re.search(r"등록일</th>\s*<td>\s*(\d{4})\.(\d{2})\.(\d{2})", html)
    return {
        **body,
        "title": title,
        "period": period, "seg": seg, "basis": basis,
        "start_day": d1, "end_day": d2,
        "pub_date": (f"{pub.group(1)}-{pub.group(2)}-{pub.group(3)}"
                     if pub else None),
        "attachments": koreacustoms._attachments(html),
    }


def wayback_backfill(conn, cfg):
    """CDX → 按 nttSn 聚合 → 逐快照解析入库(tenraw wayback 行 +
    flash 缺期补齐)。增量=快照 URL 已在库即跳过。"""
    kt = cfg.get("koreaten") or {}
    if kt.get("skip_wayback"):
        print("[koreaten] skip_wayback=true(config),本轮跳过 wayback 段"
              "(archive 限流期省时间;false/删键即恢复)", flush=True)
        return
    # 代理约定与本项目一致:config 显式 proxy 优先,留空=跟随环境变量
    # (build_opener 自动识别 http(s)_proxy;原 ship-pulse 版内置本机代理默认值,
    #  CI/海外直连形态下会误连 127.0.0.1)
    proxy = kt.get("proxy") or ""
    start = (kt.get("start") or "2019-01-01")[:7]
    sleep_s = float(kt.get("snapshot_sleep", 3.0))
    opener = _opener(proxy)

    rows = None
    # CDX 磁盘缓存(12h):archive CDX 整夜 503/429 判例,重启别反复拉
    if CDX_CACHE.is_file() and time.time() - CDX_CACHE.stat().st_mtime < 43200:
        try:
            rows = json.loads(CDX_CACHE.read_text(encoding="utf-8"))
            print(f"[koreaten] CDX 用缓存 {len(rows)} 行(<12h)", flush=True)
        except Exception:  # noqa: BLE001 缓存损坏重拉
            rows = None
    if rows is None:
        rows = _cdx_all(opener, int(kt.get("cdx_pages", 12)))
        if not rows:  # CDX 整夜 503 判例:长眠一轮再试一次,仍败才放弃
            print("[koreaten] CDX 零结果,600s 后重试一次", flush=True)
            time.sleep(600)
            rows = _cdx_all(opener, int(kt.get("cdx_pages", 12)))
        if rows:
            CDX_CACHE.parent.mkdir(parents=True, exist_ok=True)
            CDX_CACHE.write_text(json.dumps(rows), encoding="utf-8")
    by_ntt = {}
    for ts, orig, sc in rows:
        m = re.search(r"nttSn=(\d+)", orig)
        if m:
            by_ntt.setdefault(m.group(1), []).append(
                (ts, str(sc), orig.replace("&amp;", "&")))
    print(f"[koreaten] CDX {len(rows)} 行 → {len(by_ntt)} 唯一 nttSn", flush=True)
    if not by_ntt:
        print("[koreaten] CDX 无结果(wayback 429/5xx 冷却中?),本轮放弃,重跑续")
        return

    known_urls = {r[0] for r in conn.execute(
        "SELECT url FROM korea_tenraw WHERE channel='wayback'")}
    known_flash = {(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT period, seg, basis FROM korea_flash")}

    ok = skip = fill = fail = 0
    fail_streak = 0  # 连续抓取失败熔断:wayback 限流态下别空转退避几小时
    miss_titles = {}  # 标题解析未命中采样(新旧格式之外的第三种形态发现渠道)
    for i, ntt in enumerate(sorted(by_ntt, key=int), 1):
        # 该篇的候选快照:状态 200 优先,时间早→晚
        caps = sorted(by_ntt[ntt], key=lambda c: (c[1] != "200", c[0]))
        for ts, sc, orig in caps:
            if sc != "200":
                continue
            snap = f"https://web.archive.org/web/{ts}id_/{orig}"
            if snap in known_urls:
                skip += 1
                break
            try:
                html = _wb_get(opener, snap, tries=1).decode("utf-8", "ignore")
                fail_streak = 0
            except Exception as e:  # noqa: BLE001 单快照失败留下轮
                print(f"  [koreaten] nttSn={ntt} {ts} 抓取失败: {str(e)[:50]}")
                fail += 1
                fail_streak += 1
                if "429" in str(e):  # 自适应降速:archive 限流窗内越抓越罚
                    time.sleep(300)
                    sleep_s = min(sleep_s * 1.5, 12.0)
                    print(f"  [koreaten] 429 限流,间隔升至 {sleep_s:.1f}s",
                          flush=True)
                if fail_streak >= 6:
                    print("[koreaten] 连续 8 次抓取失败(wayback 限流),"
                          "熔断本轮(幂等,重跑续)", flush=True)
                    return
                time.sleep(sleep_s)
                continue
            time.sleep(sleep_s)
            art = _parse_snapshot(html)
            if not art:
                t = _snapshot_title(html)
                if t and ("수출입" in t or "수출" in t):
                    miss_titles[t] = miss_titles.get(t, 0) + 1
                continue  # 非수출입现황公告或空壳快照 → 试该篇下一快照
            db.upsert_many(conn, "korea_tenraw",
                           ["channel", "period", "seg", "basis", "title",
                            "pub_date", "url", "fmt", "raw", "extra",
                            "fetched_at"],
                           [("wayback", art["period"], art["seg"],
                             art["basis"], art["title"], art["pub_date"],
                             snap, "prose", art["content"],
                             json.dumps({"nttSn": ntt, "capture": ts,
                                         "attachments": art["attachments"]},
                                        ensure_ascii=False),
                             time.strftime("%Y-%m-%d %H:%M:%S"))])
            # flash 缺期补齐(start 之后才入,系统窗口对齐)
            key = (art["period"], art["seg"], art["basis"])
            if key not in known_flash and art["period"][:7] >= start:
                db.upsert_many(conn, "korea_flash",
                               ["period", "seg", "basis", "start_day",
                                "end_day", "exp_usd", "exp_yoy", "imp_usd",
                                "imp_yoy", "balance_usd", "dayavg_exp_yoy",
                                "semis_usd", "title", "url", "content"],
                               [(art["period"], art["seg"], art["basis"],
                                 art["start_day"], art["end_day"],
                                 art["exp_usd"], art["exp_yoy"],
                                 art["imp_usd"], art["imp_yoy"],
                                 art["balance_usd"], art["dayavg_exp_yoy"],
                                 art["semis_usd"], art["title"], snap,
                                 art["content"])])
                known_flash.add(key)
                fill += 1
            elif key in known_flash and art["period"][:7] >= start and (
                    art["balance_usd"] is not None
                    or art["dayavg_exp_yoy"] is not None
                    or art["semis_usd"] is not None):
                # 旧行补 NULL 衍生列(替代被中断的链尾刷新;COALESCE
                # 不碰已有值)
                conn.execute(
                    "UPDATE korea_flash SET "
                    "balance_usd=COALESCE(balance_usd, ?), "
                    "dayavg_exp_yoy=COALESCE(dayavg_exp_yoy, ?), "
                    "semis_usd=COALESCE(semis_usd, ?) "
                    "WHERE period=? AND seg=? AND basis=? "
                    "AND (balance_usd IS NULL OR dayavg_exp_yoy IS NULL "
                    "OR semis_usd IS NULL)",
                    (art["balance_usd"], art["dayavg_exp_yoy"],
                     art["semis_usd"], art["period"], art["seg"],
                     art["basis"]))
            conn.commit()
            known_urls.add(snap)
            ok += 1
            break
        if i % 20 == 0:
            print(f"  [koreaten] wayback 进度 {i}/{len(by_ntt)}"
                  f"(入档 {ok} 跳过 {skip} 补flash {fill} 失败 {fail})", flush=True)
    print(f"[koreaten] wayback 完成:入档 {ok} 篇 / 跳过(已有) {skip} / "
          f"补 korea_flash {fill} 期 / 抓取失败 {fail}", flush=True)
    for t, n in list(miss_titles.items())[:30]:
        print(f"  [标题未识别×{n}] {t[:70]}")


def _hwpx_text(data):
    """hwpx(Hancom OOXML)字节 → 纯文本(段落逐行;PrvText 兜底)。"""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:  # noqa: BLE001 非 zip(如 hwp 旧格式)
        return ""
    names = sorted(n for n in z.namelist()
                   if re.match(r"Contents/section\d+\.xml$", n))
    lines = []
    for n in names:
        xml = z.read(n).decode("utf-8", "ignore")
        for pm in re.finditer(r"<hp:p[ >].*?</hp:p>", xml, re.S):
            line = "".join(re.findall(r"<hp:t[^>]*>([^<]*)</hp:t>",
                                      pm.group(0))).strip()
            if line:
                lines.append(html_mod.unescape(line))
    if not lines and "Preview/PrvText.txt" in z.namelist():
        return z.read("Preview/PrvText.txt").decode("utf-8", "ignore")
    return "\n".join(lines)


def _hwp_prvtext(data):
    """老版二进制 .hwp(OLE2)字节 → PrvText 预览流纯文本。

    2026-11-10 判例(13 期 attach-only 缺口破局):KCS 2019-2024 附件为
    老版 .hwp——BodyText 正文流加密(Section0 读出乱码),但 **PrvText
    预览流是明文 UTF-16LE**,且内容=文档头部约 2K 字,恰含 총괄 段
    (수출/수입억 달러+전년동기대비%+무역수지),koreacustoms._parse_body
    直接可解。对数:2019 年 9 期与官网散文通道逐位一致(150/297/257/
    283/249/150/119…억 全对)。OLE2 层复用 biffread._read_ole_stream
    (零依赖先例);流名实测 "PrvText"(hwpx 里叫 PrvText.txt,两写都容)。
    <> 字段定界符剥除;无 PrvText 流返回 ""。
    """
    for name in ("prvtext", "prvtext.txt"):
        try:
            raw = _read_ole_stream(data, name)
        except Exception:  # noqa: BLE001 非 OLE2/损坏
            return ""
        if raw:
            text = raw.decode("utf-16-le", "ignore")
            text = re.sub(r"<>\s*", " ", text)
            return re.sub(r"[<>]", " ", text).strip()
    return ""


def _collect_filekeys(conn):
    """所有通道 tenraw 行的附件清单 → {fileKey: (period, seg, basis,
    name, src_channel)}。"""
    out = {}
    for channel, period, seg, basis, extra in conn.execute(
            "SELECT channel, period, seg, basis, extra FROM korea_tenraw"):
        try:
            ex = json.loads(extra or "{}")
        except Exception:  # noqa: BLE001
            continue
        for a in ex.get("attachments", []):
            fk = a.get("fileKey")
            if fk and fk not in out:
                out[fk] = (period, seg, basis,
                           (a.get("name") or "").strip() or f"{fk[:8]}.bin",
                           channel)
    return out


def attach_pass(conn, cfg, recent_days=None):
    """按 extra 里的 fileKey 批量下载附件(免会话判例)→ 落
    data/korea/attach/ + 建/刷 kcs_attach 期号行(hwpx 提取文本为 raw)。
    幂等:fileKey 对应文件已在盘上(现有行登记)即跳过。
    recent_days 非空=增量窗:只追窗口内期号的缺档附件;窗外的历史缺档
    (冷档案:CI 每日全新 runner 没有附件盘)留待 backfill 挂载全量补——
    否则 collect 挂载点会退化成每轮重下全史数百份附件(2026-12-01 迁入
    tradepulse 判例:附件盘不随数据库快照走)。"""
    kt = cfg.get("koreaten") or {}
    sleep_s = float(kt.get("attach_sleep", 1.5))
    ATTACH_DIR.mkdir(parents=True, exist_ok=True)
    opener = _opener(None)  # customs.go.kr 直连

    filekeys = _collect_filekeys(conn)
    # 已登记且文件在盘的 fileKey
    have = set()
    for (extra,) in conn.execute(
            "SELECT extra FROM korea_tenraw WHERE channel='kcs_attach'"):
        try:
            ex = json.loads(extra or "{}")
        except Exception:  # noqa: BLE001
            continue
        for f in ex.get("files", []):
            if f.get("fileKey") and f.get("path") \
                    and _local_attach(f["path"]).is_file():
                have.add(f["fileKey"])
    todo = {fk: v for fk, v in filekeys.items() if fk not in have}
    if recent_days:
        cutoff = (date.today() - timedelta(days=int(recent_days))).isoformat()
        n_all = len(todo)
        todo = {fk: v for fk, v in todo.items() if (v[0] or "") >= cutoff}
        if n_all > len(todo):
            print(f"[koreaten] 增量窗 {recent_days} 天外的历史缺档附件 "
                  f"{n_all - len(todo)} 份留待 backfill 挂载", flush=True)
    print(f"[koreaten] 附件待下 {len(todo)} / 已档 {len(have)}"
          f"(fileKey 免会话直连判例)", flush=True)

    fetched = {}  # (period, seg, basis) -> [file dicts]
    fail_streak = 0  # 连续失败熔断:政府站限流态下别整轮空转
    for fk, (period, seg, basis, name, src) in todo.items():
        safe = re.sub(r"[^\w\.\-\[\]()]", "_", name) or f"{fk[:8]}.bin"
        fname = f"{period}_{seg}_{basis}__{safe}"
        path = ATTACH_DIR / fname
        if path.is_file():  # 文件在但未登记(上轮中断)——直接登记
            data = path.read_bytes()
        else:
            data = None
            for attempt in (1, 2):  # 失败冷却 45s 重试一次
                try:
                    req = urllib.request.Request(
                        DOWNLOAD_URL + "?fileKey=" + fk,
                        headers={"User-Agent": "Mozilla/5.0"})
                    with opener.open(req, timeout=120) as r:
                        data = r.read()
                    break
                except Exception as e:  # noqa: BLE001
                    print(f"  [koreaten] {fname} 下载失败({str(e)[:50]})"
                          f"{',冷却 45s 重试' if attempt == 1 else ',放弃'}")
                    time.sleep(45)
            if data is None:
                fail_streak += 1
                if fail_streak >= 6:
                    print("[koreaten] 连续 6 个附件失败(政府站限流),"
                          "熔断本轮(幂等,重跑续)")
                    break
                continue
            fail_streak = 0
            time.sleep(sleep_s)
            # 魔数判例:%PDF=pdf;PK=hwpx(OOXML,可提取文本);
            # D0CF11E0=老版二进制 hwp(2024-04 及更早的附件,含名字
            # 叫 .hwpx 实为 OLE2 的)——只存档不解析;PNG/ÿØ=
            # 인포그래픽 图片(확정치 M 常挂,2026-11-08 判例)亦存档
            if len(data) < 1000 or data[:4] not in (
                    b"%PDF", b"PK\x03\x04", b"\xd0\xcf\x11\xe0",
                    b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1"):
                print(f"  [koreaten] {fname} 非法文件({len(data)}B"
                      f" magic={data[:4]!r}),跳过")
                continue
            try:
                path.write_bytes(data)
            except OSError as e:
                # agent 诊断沙箱内 patient/ 为只读挂载(compose: 仅库快照可写):
                # 下载本身成功=网络无恙,不登记即可;其余落盘错误(磁盘满/权限)
                # 同样不中断整腿,留待下轮幂等重下
                _ro = e.errno in (errno.EROFS, errno.EACCES, errno.EPERM)
                print(f"  [koreaten] {fname} "
                      f"{'只读挂载,跳过落盘登记(下载正常)' if _ro else '落盘失败(' + str(e)[:60] + ')'}")
                continue
        fetched.setdefault((period, seg, basis), []).append({
            "fileKey": fk, "name": name, "src_channel": src,
            "path": str(path), "size": len(data),
            "sha1": hashlib.sha1(data).hexdigest(),
        })

    # 期号级聚合行(与已有行合并)
    for (period, seg, basis), files in fetched.items():
        ex_rows = conn.execute(
            "SELECT extra, raw FROM korea_tenraw WHERE channel='kcs_attach' "
            "AND period=? AND seg=? AND basis=?",
            (period, seg, basis)).fetchone()
        old_files, old_raw = [], ""
        if ex_rows:
            try:
                old_files = json.loads(ex_rows[0] or "{}").get("files", [])
            except Exception:  # noqa: BLE001
                old_files = []
            old_raw = ex_rows[1] or ""
        merged = {f["fileKey"]: f for f in old_files}
        merged.update({f["fileKey"]: f for f in files})
        raw = old_raw
        for f in files:  # hwpx 提取文本(有则覆盖,新于旧)
            if f["name"].lower().endswith(".hwpx") and Path(f["path"]).is_file():
                txt = _hwpx_text(Path(f["path"]).read_bytes())
                if txt:
                    raw = txt
            elif f["name"].lower().endswith(".hwp") \
                    and Path(f["path"]).is_file() and not raw:
                # 老版二进制 hwp:PrvText 预览流提取(2026-11-10 判例)
                txt = _hwp_prvtext(Path(f["path"]).read_bytes())
                if txt:
                    raw = txt
        title_row = conn.execute(
            "SELECT title FROM korea_tenraw WHERE period=? AND seg=? "
            "AND basis=? ORDER BY CASE channel WHEN 'kcs_news' THEN 0 "
            "ELSE 1 END LIMIT 1", (period, seg, basis)).fetchone()
        db.upsert_many(conn, "korea_tenraw",
                       ["channel", "period", "seg", "basis", "title",
                        "pub_date", "url", "fmt", "raw", "extra",
                        "fetched_at"],
                       [("kcs_attach", period, seg, basis,
                         title_row[0] if title_row else None, None,
                         DOWNLOAD_URL + "?fileKey=" +
                         (files[0]["fileKey"] if files else ""),
                         "attach", raw,
                         json.dumps({"files": list(merged.values())},
                                    ensure_ascii=False),
                         time.strftime("%Y-%m-%d %H:%M:%S"))])
        conn.commit()
    print(f"[koreaten] 附件完成:新下 {sum(len(v) for v in fetched.values())}"
          f" 个文件,覆盖 {len(fetched)} 期", flush=True)

    # 老档 .hwp 的 PrvText 补扫(2026-11-10 判例):已登记但 raw 为空的行
    # (2019-2024 主 .hwp 时代的历史档,当时只存文件不解析),读盘提取
    # 预览文本回填 raw——attach-only 期的数值由此可得
    swept = 0
    for row_id, extra in conn.execute(
            "SELECT rowid, extra FROM korea_tenraw WHERE channel='kcs_attach' "
            "AND (raw IS NULL OR raw='')").fetchall():
        try:
            files = json.loads(extra or "{}").get("files", [])
        except Exception:  # noqa: BLE001
            continue
        for f in files:
            p = _local_attach(f["path"]) if f.get("path") else None
            if p is None or not p.is_file():
                continue
            if f.get("name", "").lower().endswith(".hwp"):
                txt = _hwp_prvtext(p.read_bytes())
                if txt:
                    conn.execute("UPDATE korea_tenraw SET raw=? WHERE rowid=?",
                                 (txt, row_id))
                    swept += 1
                    break
    if swept:
        conn.commit()
        print(f"[koreaten] PrvText 补扫:老档 .hwp 提取预览文本 {swept} 行",
              flush=True)
    # 档案层 → flash 补缺(缺期+旧行 NULL 三列;幂等)
    flash_fill_from_archives(conn, cfg)


def flash_fill_from_archives(conn, cfg=None):
    """档案层 → korea_flash 补缺(kcs_news prose 优先,kcs_attach 兜底)。

    2026-11-10 缺口收口动作:官网回填只进散文有数值的公告,两类档案行
    此前只入 korea_tenraw 不进 flash——①删表事故遗留(kcs_news prose
    在档但 flash 行丢失,如 2022-06 P2/2022-10~12 P1·P2);②attach-only
    帖(正文"첨부 파일 참조",数值在 hwp 附件=PrvText/hwpx 提取文本,
    2019-09~12 集中出现)。本函数对 flash 缺失的 (period, seg, basis)
    依次以存档原文跑 koreacustoms._parse_body 现析入库(**数值不猜
    红线:解析 MISS 即跳过留缺**);顺带 COALESCE 补旧行 NULL 的
    balance/dayavg/semis 三列。hwpx 长文档有锚点歧义判例(연간누적句),
    故 prose 通道永远优先,attach 仅兜底。幂等,attach_pass 末尾自动跑。
    """
    kt = (cfg or {}).get("koreaten") or {}
    start = (kt.get("start") or "2019-01-01")[:7]
    known = {(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT period, seg, basis FROM korea_flash")}
    filled = coalesced = 0
    rows = conn.execute(
        "SELECT channel, period, seg, basis, title, raw FROM korea_tenraw "
        "WHERE (channel='kcs_news' AND fmt='prose') "
        "   OR (channel='kcs_attach' AND raw IS NOT NULL AND raw != '') "
        "ORDER BY CASE channel WHEN 'kcs_news' THEN 0 ELSE 1 END, period"
    ).fetchall()
    for channel, period, seg, basis, title, raw in rows:
        if not raw or period[:7] < start:
            continue
        body = koreacustoms._parse_body(raw)
        if not body:
            continue
        if (period, seg, basis) not in known:
            db.upsert_many(conn, "korea_flash",
                           ["period", "seg", "basis", "start_day", "end_day",
                            "exp_usd", "exp_yoy", "imp_usd", "imp_yoy",
                            "balance_usd", "dayavg_exp_yoy", "semis_usd",
                            "title", "url", "content"],
                           [(period, seg, basis, None, None,
                             body["exp_usd"], body["exp_yoy"],
                             body["imp_usd"], body["imp_yoy"],
                             body["balance_usd"], body["dayavg_exp_yoy"],
                             body["semis_usd"], title,
                             f"archive:{channel}", body["content"])])
            known.add((period, seg, basis))
            filled += 1
            print(f"  ◇ 档案补缺:{period} {seg}/{basis} ← {channel}"
                  f"(exp={body['exp_usd']:.0f}M)", flush=True)
        elif body["balance_usd"] is not None \
                or body["dayavg_exp_yoy"] is not None \
                or body["semis_usd"] is not None:
            cur = conn.execute(
                "UPDATE korea_flash SET "
                "balance_usd=COALESCE(balance_usd, ?), "
                "dayavg_exp_yoy=COALESCE(dayavg_exp_yoy, ?), "
                "semis_usd=COALESCE(semis_usd, ?) "
                "WHERE period=? AND seg=? AND basis=? "
                "AND (balance_usd IS NULL OR dayavg_exp_yoy IS NULL "
                "OR semis_usd IS NULL)",
                (body["balance_usd"], body["dayavg_exp_yoy"],
                 body["semis_usd"], period, seg, basis)).rowcount
            coalesced += cur
    conn.commit()
    if filled or coalesced:
        print(f"[koreaten] 档案→flash 补缺 {filled} 期 / 补旧行 NULL 列 "
              f"{coalesced} 行", flush=True)


def coverage(conn, start=None):
    """月×通道覆盖矩阵 + 汇总(P1/P2/M 三发齐否),回答
    "哪些方法能稳定获取"。start 默认 2019-01。"""
    if not start:
        start = "2019-01"
    today = date.today()
    months, y, m = [], int(start[:4]), int(start[5:7])
    while (y, m) <= (today.year, today.month):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1

    ten = {}
    for channel, mon, seg in conn.execute(
            "SELECT channel, substr(period,1,7), seg FROM korea_tenraw"):
        ten.setdefault((channel, mon), set()).add(seg)
    flash = {}
    for mon, seg in conn.execute(
            "SELECT substr(period,1,7), seg FROM korea_flash"):
        flash.setdefault(mon, set()).add(seg)

    channels = [("kcs_news", "官网"), ("wayback", "存档"),
                ("kcs_attach", "附件")]
    segs = ("P1", "P2", "M")

    def cell(s):
        return "".join(seg if seg in s else "·" for seg in segs)

    print(f"== 韩国旬报覆盖矩阵({months[0]}~{months[-1]},单元格=P1/P2/M)==")
    head = "月份      " + "".join(f"{lbl:^9}" for _, lbl in channels) + "flash"
    print(head)
    for mon in months:
        row = " ".join(
            f"{cell(ten.get((ch, mon), set())):^9}" for ch, _ in channels)
        print(f"{mon}  {row}  {cell(flash.get(mon, set()))}")
    print("\n== 通道汇总(行数/覆盖月数/P1·P2·M 期数)==")
    for ch, lbl in channels:
        rows = [r for r in ten if r[0] == ch]
        mons = {r[1] for r in rows}
        counts = {seg: sum(1 for r in rows if seg in ten[r]) for seg in segs}
        print(f"{ch:<12}{lbl}:行 {sum(len(ten[r]) for r in rows):>4}  "
              f"月 {len(mons):>3}  P1 {counts['P1']:>3}  "
              f"P2 {counts['P2']:>3}  M {counts['M']:>3}")
    print(f"korea_flash:月 {len(flash)}  P1 {sum('P1' in s for s in flash.values())}"
          f"  P2 {sum('P2' in s for s in flash.values())}"
          f"  M {sum('M' in s for s in flash.values())}")
    gaps = [mon for mon in months
            if any(seg not in flash.get(mon, set()) for seg in segs)]
    print(f"flash 三发缺口月:{len(gaps)}"
          + (f" → {' '.join(gaps[:24])}{'…' if len(gaps) > 24 else ''}" if gaps else ""))


def run(conn, cfg):
    """collect 挂载点:只跑附件通道(便宜,追新发布文件);
    wayback 深回填与全史附件补档走 backfill 挂载或手跑。"""
    kt = cfg.get("koreaten") or {}
    attach_pass(conn, cfg, recent_days=int(kt.get("attach_recent_days", 180)))
