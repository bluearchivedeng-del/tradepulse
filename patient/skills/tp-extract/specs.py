"""tp-extract 公告文本提取源声明注册表（单一事实源）。

扩展指南：后续引入新的公告文本数据源（如日本财务省、印尼 BPS、印度商工部等），
无需修改引擎代码、也无需编写提数正则，只需：
  1. 采集器将网页去脚本后的原始正文写入 text_archive(source, item_key, raw_content, content, title, url, fetched_at)；
  2. 在 reduce.py 的 PRESETS 添加该源的 ReduceSpec；
  3. 在本文件声明一份 SourceSpec 并登记到 SPECS。
"""
import json

from engine import FieldSpec, SourceSpec
import reduce as _reduce

# 韩国 MOTIE 20 品目标准白名单
MOTIE_ITEMS = (
    "반도체", "디스플레이", "무선통신기기", "컴퓨터", "자동차",
    "자동차부품", "선박", "석유제품", "석유화학", "이차전지",
    "일반기계", "전기기기", "철강", "비철금속", "농수산식품",
    "화장품", "생활용품", "섬유", "가전", "바이오헬스",
)


# ==================== 1. 韩国关税厅旬/月报 (korea_flash) ====================

_KF_COLS = ("exp_usd", "exp_yoy", "imp_usd", "imp_yoy",
            "balance_usd", "dayavg_exp_yoy", "semis_usd")


def _kf_list_keys(conn, *, include_legacy=False):
    keys = [k for (k,) in conn.execute(
        "SELECT item_key FROM text_archive WHERE source='korea_flash' ORDER BY item_key DESC")]
    if include_legacy:
        seen = set(keys)
        for p, s, b in conn.execute(
                "SELECT period, seg, basis FROM korea_flash ORDER BY period DESC"):
            k = f"{p}|{s}|{b}"
            if k not in seen:
                keys.append(k)
    return keys


def _kf_load_item(conn, item_key):
    parts = item_key.split("|")
    if len(parts) != 3:
        return None
    period, seg, basis = parts
    row = conn.execute(
        "SELECT title, url, exp_usd, exp_yoy, imp_usd, imp_yoy, balance_usd,"
        " dayavg_exp_yoy, semis_usd, content FROM korea_flash"
        " WHERE period=? AND seg=? AND basis=?",
        (period, seg, basis)).fetchone()
    arch = conn.execute(
        "SELECT raw_content, content, title, url FROM text_archive"
        " WHERE source='korea_flash' AND item_key=?",
        (item_key,)).fetchone()
    raw_text = None
    if arch:
        raw_text = arch[0] or arch[1]
    if not raw_text and row:
        raw_text = row[9]
    if not raw_text:
        return None
    seg_desc = {"P1": "1~10일(上旬)", "P2": "1~20일(上中旬累计)",
                "M": "월간(全月)"}.get(seg, seg)
    basis_desc = "확정치(终值)" if basis == "final" else "잠정치(暂定值)"
    title = (arch[2] if arch and arch[2] else (row[0] if row else "")) or ""
    db_vals = dict(zip(_KF_COLS, row[2:9])) if row else {c: None for c in _KF_COLS}
    return {
        "meta": {"目标期间": f"{period}（{seg_desc} / {basis_desc}）", "标题": title},
        "raw_text": raw_text,
        "db_values": db_vals,
    }


def _kf_check_invariants(conn, item_key, merged):
    errs = []
    exp, imp, bal = merged.get("exp_usd"), merged.get("imp_usd"), merged.get("balance_usd")
    if exp is not None and imp is not None and bal is not None:
        if abs(bal - (exp - imp)) > 150.0:
            errs.append(f"exp−imp={exp - imp:.0f} 与 balance={bal:.0f} 差超 ±150M")
    semis = merged.get("semis_usd")
    if exp is not None and semis is not None and semis > exp:
        errs.append(f"semis_usd={semis:.0f} 大于当期总出口 exp_usd={exp:.0f}")
    return errs


def _kf_write_values(conn, item_key, updates, md_text):
    parts = item_key.split("|")
    if len(parts) != 3:
        return {}
    period, seg, basis = parts
    valid = {k: float(v) for k, v in updates.items() if k in _KF_COLS and v is not None}
    if not valid:
        return {}
    row = conn.execute(
        f"SELECT {','.join(_KF_COLS)} FROM korea_flash WHERE period=? AND seg=? AND basis=?",
        (period, seg, basis)).fetchone()
    applied = {}
    if row is None:
        if not all(k in valid for k in ("exp_usd", "imp_usd")):
            return {}
        d_end = {"P1": 10, "P2": 20}.get(
            seg, int(period[8:10]) if len(period) >= 10 and period[8:10].isdigit() else 31)
        arch = conn.execute(
            "SELECT title, url FROM text_archive WHERE source='korea_flash' AND item_key=?",
            (item_key,)).fetchone()
        vals = [valid.get(c) for c in _KF_COLS]
        conn.execute(
            "INSERT INTO korea_flash(period, seg, basis, start_day, end_day,"
            " exp_usd, exp_yoy, imp_usd, imp_yoy, balance_usd, dayavg_exp_yoy,"
            " semis_usd, title, url, content)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (period, seg, basis, 1, d_end, *vals,
             (arch[0] if arch and arch[0] else f"{period} {seg}/{basis}"),
             arch[1] if arch else None, md_text))
        for k, v in valid.items():
            applied[k] = (None, v)
        return applied

    old_map = dict(zip(_KF_COLS, row))
    sets = ", ".join(f"{k}=?" for k in valid)
    conn.execute(
        f"UPDATE korea_flash SET {sets} WHERE period=? AND seg=? AND basis=?",
        (*valid.values(), period, seg, basis))
    for k, v in valid.items():
        applied[k] = (old_map[k], v)
    return applied


def _kf_mirror_key(item_key):
    parts = item_key.split("|")
    if len(parts) != 3:
        return None
    return ("korea_verify", ("period", "seg", "basis"), tuple(parts))


# ==================== 2. 韩国 MOTIE 月度品目出口结构 (motie) ====================

def _motie_list_keys(conn, *, include_legacy=False):
    return [k for (k,) in conn.execute(
        "SELECT item_key FROM text_archive WHERE source='motie' ORDER BY item_key DESC")]


def _motie_load_item(conn, item_key):
    arch = conn.execute(
        "SELECT raw_content, content, title FROM text_archive WHERE source='motie' AND item_key=?",
        (item_key,)).fetchone()
    if not arch:
        return None
    raw_text = arch[0] or arch[1]
    if not raw_text:
        return None
    rows = conn.execute(
        "SELECT name, value_usd, yoy FROM korea_motie WHERE kind='item' AND month=?",
        (item_key,)).fetchall()
    db_vals = {f"item:{nm}:{col}": v
               for nm, val, yoy in rows
               for col, v in (("value_usd", val), ("yoy", yoy))}
    return {
        "meta": {"目标月份": item_key, "标题": arch[2] or ""},
        "raw_text": raw_text,
        "db_values": db_vals,
    }


def _motie_check_invariants(conn, item_key, merged):
    errs = []
    vals = [v for k, v in merged.items()
            if k.startswith("item:") and k.endswith(":value_usd") and v is not None]
    if len(vals) < 3:
        errs.append(f"有效品目金额不足 3 项({len(vals)})")
        return errs
    total_m = sum(vals)
    row = conn.execute(
        "SELECT exp_usd FROM korea_flash WHERE substr(period,1,7)=? AND seg='M'"
        " ORDER BY CASE basis WHEN 'final' THEN 2 ELSE 1 END DESC LIMIT 1",
        (item_key,)).fetchone()
    if row and row[0]:
        ratio = total_m / row[0]
        if ratio > 1.25:
            errs.append(f"品目合计 {total_m:.0f}M 超出 KCS 月总出口 {row[0]:.0f}M 合理上限({ratio:.2f})")
        elif len(vals) >= 15 and ratio < 0.50:
            errs.append(f"全量品目合计 {total_m:.0f}M 占 KCS 月总出口 {row[0]:.0f}M 比率过低({ratio:.2f})")
    return errs


def _motie_write_values(conn, item_key, updates, md_text):
    by_item = {}
    for fk, v in updates.items():
        if fk.startswith("item:") and fk.count(":") == 2 and v is not None:
            _, nm, col = fk.split(":")
            if nm in MOTIE_ITEMS and col in ("value_usd", "yoy"):
                by_item.setdefault(nm, {})[col] = float(v)
    applied = {}
    for nm, cols in by_item.items():
        row = conn.execute(
            "SELECT value_usd, yoy FROM korea_motie WHERE month=? AND kind='item' AND name=?",
            (item_key, nm)).fetchone()
        if row is None:
            new_v = cols.get("value_usd")
            new_y = cols.get("yoy")
            if new_v is None:
                continue
            conn.execute(
                "INSERT INTO korea_motie(month, kind, name, value_usd, yoy)"
                " VALUES(?, 'item', ?, ?, ?)", (item_key, nm, new_v, new_y))
            for col, val in cols.items():
                applied[f"item:{nm}:{col}"] = (None, val)
        else:
            old_map = {"value_usd": row[0], "yoy": row[1]}
            sets = ", ".join(f"{c}=?" for c in cols)
            conn.execute(
                f"UPDATE korea_motie SET {sets} WHERE month=? AND kind='item' AND name=?",
                (*cols.values(), item_key, nm))
            for col, val in cols.items():
                applied[f"item:{nm}:{col}"] = (old_map[col], val)
    return applied


# ==================== 3. 越南 NSO 月度快报 (vnfast) ====================

_VN_COLS = ("exp_b", "imp_b", "cum_exp_us_b", "cum_imp_cn_b")


def _vn_list_keys(conn, *, include_legacy=False):
    return [k for (k,) in conn.execute(
        "SELECT item_key FROM text_archive WHERE source='vnfast' ORDER BY item_key DESC")]


def _vn_load_item(conn, item_key):
    arch = conn.execute(
        "SELECT raw_content, content, title FROM text_archive WHERE source='vnfast' AND item_key=?",
        (item_key,)).fetchone()
    if not arch:
        return None
    raw_text = arch[0] or arch[1]
    if not raw_text:
        return None
    row = conn.execute(
        "SELECT exp_b, imp_b, cum_exp_us_b, cum_imp_cn_b FROM vn_fast_monthly WHERE month=?",
        (item_key,)).fetchone()
    db_vals = dict(zip(_VN_COLS, row)) if row else {c: None for c in _VN_COLS}
    return {
        "meta": {"目标月份": item_key, "标题": arch[2] or ""},
        "raw_text": raw_text,
        "db_values": db_vals,
    }


def _vn_check_invariants(conn, item_key, merged):
    errs = []
    eb, ib = merged.get("exp_b"), merged.get("imp_b")
    if eb is not None and ib is not None and abs(eb - ib) < 1e-4:
        errs.append(f"当月出口与进口完全相等({eb:.2f}B)，疑似同句串读")
    if len(item_key) == 7 and not item_key.endswith("-01"):
        y, m = int(item_key[:4]), int(item_key[5:7])
        prev_ym = f"{y:04d}-{m - 1:02d}"
        prow = conn.execute(
            "SELECT cum_exp_us_b, cum_imp_cn_b FROM vn_fast_monthly WHERE month=?",
            (prev_ym,)).fetchone()
        if prow:
            if prow[0] and merged.get("cum_exp_us_b") is not None and merged["cum_exp_us_b"] + 0.5 < prow[0]:
                errs.append(f"对美累计 {merged['cum_exp_us_b']:.2f}B < 上月 {prow[0]:.2f}B")
            if prow[1] and merged.get("cum_imp_cn_b") is not None and merged["cum_imp_cn_b"] + 0.5 < prow[1]:
                errs.append(f"对华累计 {merged['cum_imp_cn_b']:.2f}B < 上月 {prow[1]:.2f}B")
    return errs


def _vn_sync_partner_monthly(conn, month):
    """若 partner_monthly(VN, month) 无终值锁定（缺行或 basis='fast'），同步回写最新快报值。"""
    prow = conn.execute(
        "SELECT extra FROM partner_monthly WHERE country='VN' AND date=?",
        (month,)).fetchone()
    if prow is not None:
        try:
            basis = json.loads(prow[0] or "{}").get("basis")
        except ValueError:
            basis = None
        if basis != "fast":
            return
    vrow = conn.execute(
        "SELECT exp_b, imp_b, cum_exp_us_b, cum_imp_cn_b FROM vn_fast_monthly WHERE month=?",
        (month,)).fetchone()
    if not vrow or vrow[0] is None or vrow[1] is None:
        return
    eb, ib, cu, cc = vrow
    is_jan = month.endswith("-01")
    base_us = 0.0 if is_jan else None
    base_cn = 0.0 if is_jan else None
    if not is_jan and len(month) == 7:
        y, m = int(month[:4]), int(month[5:7])
        prev_ym = f"{y:04d}-{m - 1:02d}"
        pr = conn.execute(
            "SELECT cum_exp_us_b, cum_imp_cn_b FROM vn_fast_monthly WHERE month=?",
            (prev_ym,)).fetchone()
        if pr:
            base_us, base_cn = pr[0], pr[1]
    leg_us = (cu - base_us) if (cu is not None and base_us is not None) else None
    leg_cn = (cc - base_cn) if (cc is not None and base_cn is not None) else None
    extra = {"unit": "USD_M", "src": "NSO 月报帖(快报 M+6)", "basis": "fast"}
    if leg_us is not None and leg_us > 0:
        extra["exp_to_us"] = round(leg_us * 1000.0, 1)
    conn.execute(
        "INSERT OR REPLACE INTO partner_monthly"
        "(country, date, exp_total, imp_total, exp_to_chn, imp_from_chn, extra)"
        " VALUES('VN', ?, ?, ?, NULL, ?, ?)",
        (month, round(eb * 1000.0, 1), round(ib * 1000.0, 1),
         round(leg_cn * 1000.0, 1) if (leg_cn is not None and leg_cn > 0) else None,
         json.dumps(extra, ensure_ascii=False)))


def _vn_write_values(conn, item_key, updates, md_text):
    valid = {k: float(v) for k, v in updates.items() if k in _VN_COLS and v is not None}
    if not valid:
        return {}
    row = conn.execute(
        f"SELECT {','.join(_VN_COLS)} FROM vn_fast_monthly WHERE month=?",
        (item_key,)).fetchone()
    applied = {}
    if row is None:
        if not (valid.get("exp_b") or valid.get("imp_b")):
            return {}
        arch = conn.execute(
            "SELECT url, fetched_at FROM text_archive WHERE source='vnfast' AND item_key=?",
            (item_key,)).fetchone()
        conn.execute(
            "INSERT INTO vn_fast_monthly(month, exp_b, imp_b, cum_exp_us_b, cum_imp_cn_b, url, fetched_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (item_key, valid.get("exp_b"), valid.get("imp_b"),
             valid.get("cum_exp_us_b"), valid.get("cum_imp_cn_b"),
             arch[0] if arch else None, arch[1] if arch else None))
        for k, v in valid.items():
            applied[k] = (None, v)
    else:
        old_map = dict(zip(_VN_COLS, row))
        sets = ", ".join(f"{k}=?" for k in valid)
        conn.execute(
            f"UPDATE vn_fast_monthly SET {sets} WHERE month=?",
            (*valid.values(), item_key))
        for k, v in valid.items():
            applied[k] = (old_map[k], v)
    _vn_sync_partner_monthly(conn, item_key)
    # 批量逆序(DESC)回填/修正上月累计后，若次月同属快报补位则联动重算次月单月美/华差值
    if len(item_key) == 7 and not item_key.endswith("-12"):
        y, m = int(item_key[:4]), int(item_key[5:7])
        next_ym = f"{y:04d}-{m + 1:02d}"
        if conn.execute("SELECT 1 FROM vn_fast_monthly WHERE month=?", (next_ym,)).fetchone():
            _vn_sync_partner_monthly(conn, next_ym)
    return applied


# ==================== 源规约总注册表 ====================

_KR_AMT_UNITS = {"million_usd": 1.0, "eok_usd": 100.0}
_KR_FORBID = {"million_usd": ("억",), "eok_usd": ("백만",)}
_KR_REQUIRE = {"million_usd": ("백만",), "eok_usd": ("억",)}

SPECS = {
    "korea_flash": SourceSpec(
        source="korea_flash",
        description="韩国关税厅(KCS)旬/月度进出口快报",
        shape="record",
        reduce_spec=_reduce.PRESETS["korea_flash"],
        fields=(
            FieldSpec("exp_usd", "当期出口总额", units=_KR_AMT_UNITS,
                      allow_negative=False, min_val=1000.0, max_val=250000.0,
                      agree_tol=150.0, required=True,
                      unit_forbid_in_quote=_KR_FORBID, unit_require_in_doc=_KR_REQUIRE),
            FieldSpec("exp_yoy", "当期出口同比增减率(%)", units={"pct": 1.0},
                      allow_negative=True, min_val=-95.0, max_val=500.0,
                      agree_tol=0.15, required=True),
            FieldSpec("imp_usd", "当期进口总额", units=_KR_AMT_UNITS,
                      allow_negative=False, min_val=1000.0, max_val=250000.0,
                      agree_tol=150.0, required=True,
                      unit_forbid_in_quote=_KR_FORBID, unit_require_in_doc=_KR_REQUIRE),
            FieldSpec("imp_yoy", "当期进口同比增减率(%)", units={"pct": 1.0},
                      allow_negative=True, min_val=-95.0, max_val=500.0,
                      agree_tol=0.15, required=True),
            FieldSpec("balance_usd", "当期贸易收支（흑자=pos / 적자=neg）",
                      units=_KR_AMT_UNITS, allow_negative=True,
                      min_val=-100000.0, max_val=150000.0, agree_tol=150.0,
                      unit_forbid_in_quote=_KR_FORBID, unit_require_in_doc=_KR_REQUIRE),
            FieldSpec("dayavg_exp_yoy", "当期日均出口额同比增减率(%)", units={"pct": 1.0},
                      allow_negative=True, min_val=-95.0, max_val=500.0, agree_tol=0.15),
            FieldSpec("semis_usd", "当期半导体出口额（不含半导体进口额）",
                      units=_KR_AMT_UNITS, allow_negative=False,
                      min_val=500.0, max_val=150000.0, agree_tol=150.0,
                      unit_forbid_in_quote=_KR_FORBID, unit_require_in_doc=_KR_REQUIRE),
        ),
        prompt_rules=(
            "只取 <meta> 指定当期（당월/당旬，如 11월 p 或 1~10일）数值，严禁取 연간/누계/누적/1~N월/전년동월 列。",
            "若正文内含「단위: 백만 달러」汇总表，优先取表中当期列的精确值（unit 填 million_usd）；否则取摘要句「억 달러」（unit 填 eok_usd）。",
            "증가/흑자 填 sign='pos'，감소/적자/△/负号 填 sign='neg'；무역흑자 N억 달러 即 balance_usd 正值。",
            "semis_usd 仅取当期半导体出口额，若正文只给半导体同比%未给金额、或只提到半导体进口额，必须填 null。",
        ),
        anti_examples=(
            "12 月公报常先写「연간 무역수지 392억 달러 흑자」，这是全年值，当月值应取「12월 … 무역수지 20억 달러 흑자」。",
            "表内「1~11월 p」列为年内累计，不得误当「11월 p」单月值。",
        ),
        list_keys=_kf_list_keys,
        load_item=_kf_load_item,
        check_invariants=_kf_check_invariants,
        write_values=_kf_write_values,
        mirror_key=_kf_mirror_key,
    ),

    "motie": SourceSpec(
        source="motie",
        description="韩国产业通商资源部(MOTIE)月度品目出口结构",
        shape="items",
        reduce_spec=_reduce.PRESETS["motie"],
        item_vocab=MOTIE_ITEMS,
        min_items=3,
        fields=(
            FieldSpec("value_usd", "该品目当月出口额", units={"eok_usd": 100.0, "million_usd": 1.0},
                      allow_negative=False, min_val=50.0, max_val=150000.0,
                      agree_tol=50.0, required=True,
                      unit_forbid_in_quote=_KR_FORBID, unit_require_in_doc=_KR_REQUIRE),
            FieldSpec("yoy", "该品目当月出口同比增减率(%)", units={"pct": 1.0},
                      allow_negative=True, min_val=-99.0, max_val=2000.0,
                      agree_tol=0.2, required=False),
        ),
        prompt_rules=(
            "提取 <meta> 目标月份正文/表内明确给出金额与同比的白名单品目（新版为 20 品目表，旧版散文通常含 6~11 个品目）。",
            "表头或正文若为 억 달러 则 unit='eok_usd'，若为 백만 달러 则 unit='million_usd'；括号内 △ 或 - 开头填 sign='neg'。",
            "原文缩写须映射为白名单标准全称：차부품→자동차부품、무선통신→무선통신기기、바이오→바이오헬스；键名必须严格属于白名单。",
            "只取目标当月主品目数值，严禁提取「월별 수출 추이（1월→2월→…）」历史月或子品类（如 메모리 반도체、중고차、하이브리드、바이오 의약품）。",
            "若品目名与数值分占上下相邻两行（如双行 Markdown 表），quote 请写「<原文品目名> ... <数值> (<同比>)」以同时包含品目名与数值。",
        ),
        anti_examples=(
            "「생활용품 8 (-13.0) 섬유 9 (+5.0)」中 생활용품 的 yoy 是 -13.0，不得跳过负号把 섬유 的 +5.0 错配给 생활용품。",
            "「반도체 수출 147.1억 달러 … 메모리 반도체 94.7억 달러」中 반도체 应取 147.1，不可误取子项 94.7。",
        ),
        list_keys=_motie_list_keys,
        load_item=_motie_load_item,
        check_invariants=_motie_check_invariants,
        write_values=_motie_write_values,
    ),

    "vnfast": SourceSpec(
        source="vnfast",
        description="越南统计总局(NSO)越语月度社会经济报告货物贸易快报",
        shape="record",
        reduce_spec=_reduce.PRESETS["vnfast"],
        fields=(
            FieldSpec("exp_b", "当月单月货物出口额(十亿美元)",
                      units={"billion_usd": 1.0}, allow_negative=False,
                      min_val=10.0, max_val=95.0, agree_tol=0.05, required=True,
                      unit_require_in_doc={"billion_usd": ("tỷ", "tỉ", "billion")}),
            FieldSpec("imp_b", "当月单月货物进口额(十亿美元)",
                      units={"billion_usd": 1.0}, allow_negative=False,
                      min_val=10.0, max_val=95.0, agree_tol=0.05, required=True,
                      unit_require_in_doc={"billion_usd": ("tỷ", "tỉ", "billion")}),
            FieldSpec("cum_exp_us_b", "年初至今对美累计出口额(十亿美元)",
                      units={"billion_usd": 1.0}, allow_negative=False,
                      min_val=3.0, max_val=400.0, agree_tol=0.1,
                      unit_require_in_doc={"billion_usd": ("tỷ", "tỉ", "billion")}),
            FieldSpec("cum_imp_cn_b", "年初至今自华累计进口额(十亿美元)",
                      units={"billion_usd": 1.0}, allow_negative=False,
                      min_val=3.0, max_val=500.0, agree_tol=0.1,
                      unit_require_in_doc={"billion_usd": ("tỷ", "tỉ", "billion")}),
        ),
        prompt_rules=(
            "exp_b 与 imp_b 必须为 <meta> 目标月份的**单月**货物出口/进口额（单位 tỷ USD，越语逗号小数如 65,32 请填标准数字 65.32，unit='billion_usd'）。",
            "严禁取 tổng kim ngạch xuất, nhập khẩu（进出口合计总额，注意原文可能误拆为 't ổng'）、quý（季度）、tính chung / N tháng đầu năm（前 N 月累计）或 tỷ đồng（越南盾）作为 exp_b / imp_b。",
            "cum_exp_us_b 取「Hoa Kỳ là thị trường xuất khẩu lớn nhất ... đạt X tỷ USD」，cum_imp_cn_b 取「Trung Quốc là thị trường nhập khẩu lớn nhất ... đạt X tỷ USD」（均为年初至今累计）。",
        ),
        anti_examples=(
            "「xuất khẩu hàng hóa tháng 12 đạt 65,32 tỷ USD, nhập khẩu hàng hóa đạt 61,08 tỷ USD」中 exp_b=65.32、imp_b=61.08，不得把出口值抄给进口。",
            "「Trong tháng Năm, t ổng kim ngạch xuất, nhập khẩu hàng hóa đạt 99,07 tỷ USD」是进出口合计总额，不是单月进口额。",
        ),
        list_keys=_vn_list_keys,
        load_item=_vn_load_item,
        check_invariants=_vn_check_invariants,
        write_values=_vn_write_values,
    ),
}


def register_spec(spec):
    """动态注册新的公告文本源规约（供扩展与测试使用）。"""
    SPECS[spec.source] = spec
    return spec
