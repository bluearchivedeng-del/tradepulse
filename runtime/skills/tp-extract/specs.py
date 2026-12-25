"""tp-extract 公告文本提取源声明注册表（单一事实源）。

扩展指南：后续引入新的公告文本数据源（如日本财务省、印尼 BPS、印度商工部等），
无需修改引擎代码、也无需编写提数正则，只需：
  1. 采集器将网页去脚本后的原始正文写入 text_archive(source, item_key, raw_content, content, title, url, fetched_at)；
  2. 在 reduce.py 的 PRESETS 添加该源的 ReduceSpec；
  3. 在本文件声明一份 SourceSpec 并登记到 SPECS。
"""
import json
import re

from tp import parse
import engine as _engine
from engine import FieldSpec, SourceSpec, TextFieldSpec
import reduce as _reduce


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
        "SELECT title, exp_usd, exp_yoy, imp_usd, imp_yoy, balance_usd,"
        " dayavg_exp_yoy, semis_usd, content FROM korea_flash"
        " WHERE period=? AND seg=? AND basis=?",
        (period, seg, basis)).fetchone()
    arch = conn.execute(
        "SELECT raw_content, content, title FROM text_archive"
        " WHERE source='korea_flash' AND item_key=?",
        (item_key,)).fetchone()
    raw_text = None
    if arch:
        raw_text = arch[0] or arch[1]
    if not raw_text and row:
        raw_text = row[8]
    if not raw_text:
        return None
    seg_desc = {"P1": "1~10일(上旬)", "P2": "1~20일(上中旬累计)",
                "M": "월간(全月)"}.get(seg, seg)
    basis_desc = "확정치(终值)" if basis == "final" else "잠정치(暂定值)"
    title = (arch[2] if arch and arch[2] else (row[0] if row else "")) or ""
    db_vals = dict(zip(_KF_COLS, row[1:8])) if row else {c: None for c in _KF_COLS}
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


# ==================== 2. 越南 NSO 月度快报 (vnfast) ====================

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
        prev_ym = parse.shift_ym(item_key, -1)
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
        prev_ym = parse.shift_ym(month, -1)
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
        next_ym = parse.shift_ym(item_key, 1)
        if conn.execute("SELECT 1 FROM vn_fast_monthly WHERE month=?", (next_ym,)).fetchone():
            _vn_sync_partner_monthly(conn, next_ym)
    return applied


# ==================== 3. IEA OMR / OPEC MOMR 月报 (iea_omr / opec_momr) ====================
# 一份月报 = text_archive 一行(item_key=报告期号 YYYY-MM)；提取按「报告期号|目标年份」逐条进行：
#   目标年份：2–12 月刊为 [当年, 下一年]，1 月刊为 [上年, 当年]（1 月刊讲的仍是刚结束的一年与新年）。
# 守门在通用三道之外追加(均为确定性代码，LLM 不做任何加减)：
#   - 引文须提及目标年份(串年防护：一份月报同时写两个年份的数字)；
#   - 变化量引文所在分句的英文方向词须与正负号一致；
#   - 同一报告相邻两年「水平差 ≈ 同比变化」(容差 0.15 吸收 0.1 精度舍入)；
#   - 证据句由代码从原文定位(含目标年份且命中最多所提数值)，落库即原文连续片段；
#   - key_note 只能是原文连续片段(≤160 字符)，LLM 不得自由撰写。

_OIL_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_OIL_COLS = ("supply_mmbd", "demand_mmbd", "supply_chg_yoy_mmbd", "demand_chg_yoy_mmbd", "key_note")
_OIL_NUM = ("supply_mmbd", "demand_mmbd", "supply_chg_yoy_mmbd", "demand_chg_yoy_mmbd")
_OIL_UNIT_CUES = ("mb/d", "mbpd", "million b/d", "million barrels per day")
_MONTHS_EN = {m: i for i, m in enumerate(
    ("january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"), 1)}
_RELEASE_RE = re.compile(
    r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b")
_YEAR_TOKEN_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z“\"])")
# 分句切分：标点与转折/并列连词之后的方向词只管它自己那半句
_CLAUSE_SPLIT_RE = re.compile(r"[,;:.]|\b(?:while|whereas|but|and|as|after|before|despite)\b", re.I)
_NEG_DIR_RE = re.compile(
    r"\b(?:contract\w*|declin\w*|fall\w*|fell|drop\w*|decreas\w*|down\w*|lower\w*|shrink\w*|reduc\w*|"
    r"cut|cuts|revised down|weaker|slump\w*|tumbl\w*|loss|losses|below|less than|draw\w*|downward)\b", re.I)
_POS_DIR_RE = re.compile(
    r"\b(?:ris(?:e|es|ing|en)|grow\w*|growth|increas\w*|expand\w*|climb\w*|gain\w*|recover\w*|rebound\w*|"
    r"upward|higher|revised up|improv\w*|jump\w*|surg\w*|above|more than|build\w*)\b", re.I)
_OIL_ARITH_TOL = 0.15


def _oil_target_years(report_month):
    """报告期号 → 该期应提取的目标年份（升序）；期号非严格 YYYY-MM 返回空。"""
    m = _OIL_MONTH_RE.match(str(report_month))
    if not m:
        return []
    y, mo = int(str(report_month)[:4]), int(str(report_month)[5:7])
    return [y - 1, y] if mo == 1 else [y, y + 1]


def _oil_parse_key(item_key):
    """「报告期号|目标年份」→ (report_month, year)；年份不在该期目标集合内视为非法。"""
    month, _, year = str(item_key).partition("|")
    if not year.isdigit():
        return None
    years = _oil_target_years(month)
    return (month, f"{int(year):04d}") if int(year) in years else None


def _oil_role(month, year):
    pub_y = int(month[:4])
    return "当年" if int(year) == pub_y else ("下一年" if int(year) == pub_y + 1 else "上年(刚结束的一年)")


def _oil_release_date(md_text, month):
    """发布日取原文首个「D Month YYYY」且须与报告期号同年同月；否则留空。"""
    for d, name, y in _RELEASE_RE.findall(md_text or ""):
        if f"{int(y):04d}-{_MONTHS_EN[name.lower()]:02d}" == month and 1 <= int(d) <= 31:
            return f"{int(y):04d}-{_MONTHS_EN[name.lower()]:02d}-{int(d):02d}"
    return None


def _oil_sentences(md_text):
    """缩减原文 → 句子/表格行列表（空白折叠）。"""
    out = []
    for line in (md_text or "").splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        if line.startswith("|"):
            out.append(line)
            continue
        out.extend(s.strip() for s in _SENT_SPLIT_RE.split(line) if s.strip())
    return out


def _oil_num_hits(text, value):
    """数值是否以词边界在文本中出现（复用引擎的写法候选与边界模式）。"""
    return any(re.search(_engine._num_pattern(c), text) for c in _engine._num_candidates(abs(value)))


def _oil_evidence(md_text, year, values):
    """证据句：含目标年份且命中最多已提数值的原文句子（空白折叠，≤240 字符的连续前缀）；找不到返回空串。"""
    best, best_hits = "", 0
    year_pat = re.compile(rf"(?<!\d){re.escape(year)}(?!\d)")
    for sent in _oil_sentences(md_text):
        if not year_pat.search(sent):
            continue
        hits = sum(1 for k in _OIL_NUM if values.get(k) is not None and _oil_num_hits(sent, values[k]))
        if hits > best_hits:
            best = sent if len(sent) <= 240 else sent[:240].rsplit(" ", 1)[0]
            best_hits = hits
    return best


def _oil_direction(quote, abs_val):
    """变化量引文中数值所在分句的方向：'neg' | 'pos' | None(无线索或有歧义)。"""
    q = " ".join((quote or "").split())
    cues = set()
    for cand in _engine._num_candidates(abs(abs_val)):
        for m in re.finditer(_engine._num_pattern(cand), q):
            clause = _CLAUSE_SPLIT_RE.split(q[:m.start()])[-1]
            neg, pos = bool(_NEG_DIR_RE.search(clause)), bool(_POS_DIR_RE.search(clause))
            cues.add("neg" if neg and not pos else "pos" if pos and not neg else "?")
    cues.discard("?")
    return next(iter(cues)) if len(cues) == 1 else None


def _oil_year_ok(quote, year, month):
    """引文须提及目标年份；非 1 月刊可用相对表述(this year=当年 / next year=下一年)。"""
    if year in _YEAR_TOKEN_RE.findall(quote or ""):
        return True
    if month[5:7] == "01":
        return False
    q_low = " ".join((quote or "").lower().split())
    pub_y = int(month[:4])
    if year == f"{pub_y:04d}":
        return "this year" in q_low
    return "next year" in q_low if year == f"{pub_y + 1:04d}" else False


def _oil_check_quotes(item_key, extracted, quotes):
    parsed = _oil_parse_key(item_key)
    if not parsed:
        return {k: "条目键非法" for k in extracted}
    month, year = parsed
    out = {}
    for fk in _OIL_NUM:
        if fk not in extracted:
            continue
        q = quotes.get(fk) or ""
        if not _oil_year_ok(q, year, month):
            out[fk] = f"引文未提及目标年份 {year}(串年防护)"
            continue
        if fk.endswith("chg_yoy_mmbd"):
            cue = _oil_direction(q, extracted[fk])
            if (cue == "neg" and extracted[fk] > 0) or (cue == "pos" and extracted[fk] < 0):
                out[fk] = f"正负号与引文方向词冲突(分句为 {cue})"
    return out


def _make_oil_invariants(source):
    def _check(conn, item_key, merged):
        parsed = _oil_parse_key(item_key)
        if not parsed:
            return ["条目键非法"]
        month, year = parsed
        errs = []
        arch = conn.execute(
            "SELECT content FROM text_archive WHERE source=? AND item_key=?", (source, month)).fetchone()
        if not _oil_evidence(arch[0] if arch else "", year, merged):
            errs.append(f"未能定位含目标年份 {year} 与所提数值的证据句")
        y = int(year)
        for pk in (y - 1, y + 1):
            sib = conn.execute(
                f"SELECT {','.join(_OIL_NUM)} FROM oil_balance_snapshot"
                " WHERE source=? AND report_month=? AND period=?",
                (source, month, f"{pk:04d}")).fetchone()
            if not sib:
                continue
            sib_vals = dict(zip(_OIL_NUM, sib))
            prev, cur = (sib_vals, merged) if pk == y - 1 else (merged, sib_vals)
            for lvl, chg, name in (("supply_mmbd", "supply_chg_yoy_mmbd", "供给"),
                                   ("demand_mmbd", "demand_chg_yoy_mmbd", "需求")):
                if None in (cur.get(lvl), prev.get(lvl), cur.get(chg)):
                    continue
                gap = (cur[lvl] - prev[lvl]) - cur[chg]
                if abs(gap) > _OIL_ARITH_TOL:
                    lo_y = min(y, pk)
                    errs.append(f"{name} {lo_y:04d}→{lo_y + 1:04d} 水平差 {cur[lvl] - prev[lvl]:+.1f}"
                                f" 与同比变化 {cur[chg]:+.1f} 不符(差 {gap:+.2f})")
        return errs
    return _check


def _oil_recompute_revisions(conn, source, period):
    """rev_balance = 本期平衡 − 上一期报告同 period 平衡；乱序补档后按期号重算全链。"""
    prev = None
    for month, bal in conn.execute(
            "SELECT report_month, balance_mmbd FROM oil_balance_snapshot"
            " WHERE source=? AND period=? ORDER BY report_month", (source, period)).fetchall():
        rev = round(bal - prev, 4) if (bal is not None and prev is not None) else None
        conn.execute(
            "UPDATE oil_balance_snapshot SET rev_balance_mmbd=? WHERE source=? AND report_month=? AND period=?",
            (rev, source, month, period))
        if bal is not None:
            prev = bal


def _make_oil_write_values(source):
    def _write(conn, item_key, updates, md_text):
        parsed = _oil_parse_key(item_key)
        if not parsed:
            return {}
        month, year = parsed
        valid = {k: v for k, v in updates.items() if k in _OIL_COLS and v is not None}
        if not valid:
            return {}
        row = conn.execute(
            f"SELECT {','.join(_OIL_COLS)} FROM oil_balance_snapshot"
            " WHERE source=? AND report_month=? AND period=?", (source, month, year)).fetchone()
        old = dict(zip(_OIL_COLS, row)) if row else {c: None for c in _OIL_COLS}
        vals = dict(old)
        vals.update(valid)
        supply, demand = vals["supply_mmbd"], vals["demand_mmbd"]
        balance = round(supply - demand, 4) if (supply is not None and demand is not None) else None
        arch = conn.execute(
            "SELECT url, fetched_at FROM text_archive WHERE source=? AND item_key=?",
            (source, month)).fetchone()
        conn.execute(
            "INSERT OR REPLACE INTO oil_balance_snapshot(source, report_month, period, supply_mmbd,"
            " demand_mmbd, balance_mmbd, demand_chg_yoy_mmbd, supply_chg_yoy_mmbd, key_note,"
            " evidence_quote, release_date, source_url, fetched_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (source, month, year, supply, demand, balance,
             vals["demand_chg_yoy_mmbd"], vals["supply_chg_yoy_mmbd"], vals["key_note"],
             _oil_evidence(md_text, year, vals), _oil_release_date(md_text, month),
             arch[0] if arch else None, arch[1] if arch else None))
        _oil_recompute_revisions(conn, source, year)
        return {k: (old[k], v) for k, v in valid.items()}
    return _write


def _make_oil_list_keys(source):
    def _keys(conn, *, include_legacy=False):
        out = []
        for (month,) in conn.execute(
                "SELECT item_key FROM text_archive WHERE source=? ORDER BY item_key DESC", (source,)):
            out.extend(f"{month}|{y:04d}" for y in _oil_target_years(month))
        return out
    return _keys


def _make_oil_load_item(source):
    def _load(conn, item_key):
        parsed = _oil_parse_key(item_key)
        if not parsed:
            return None
        month, year = parsed
        arch = conn.execute(
            "SELECT raw_content, content, title FROM text_archive WHERE source=? AND item_key=?",
            (source, month)).fetchone()
        if not arch or not (arch[0] or arch[1]):
            return None
        row = conn.execute(
            f"SELECT {','.join(_OIL_COLS)} FROM oil_balance_snapshot"
            " WHERE source=? AND report_month=? AND period=?", (source, month, year)).fetchone()
        return {
            "meta": {"报告期": month, "目标年份": year, "年份口径": _oil_role(month, year),
                     "发布日": _oil_release_date(arch[0] or arch[1], month) or "原文未注明"},
            "raw_text": arch[0],
            "db_values": dict(zip(_OIL_COLS, row)) if row else {c: None for c in _OIL_COLS},
        }
    return _load


_OIL_FIELDS = (
    FieldSpec("supply_mmbd", "目标年份全球石油供给年均水平(百万桶/日)", units={"mbd": 1.0},
              min_val=50.0, max_val=150.0, agree_tol=0.05, unit_require_in_doc={"mbd": _OIL_UNIT_CUES}),
    FieldSpec("demand_mmbd", "目标年份全球石油需求年均水平(百万桶/日)", units={"mbd": 1.0},
              min_val=50.0, max_val=150.0, agree_tol=0.05, unit_require_in_doc={"mbd": _OIL_UNIT_CUES}),
    FieldSpec("supply_chg_yoy_mmbd", "目标年份全球石油供给较上年变化量(百万桶/日)", units={"mbd": 1.0},
              allow_negative=True, min_val=-15.0, max_val=15.0, agree_tol=0.05,
              unit_require_in_doc={"mbd": _OIL_UNIT_CUES}),
    FieldSpec("demand_chg_yoy_mmbd", "目标年份全球石油需求较上年变化量(百万桶/日)", units={"mbd": 1.0},
              allow_negative=True, min_val=-15.0, max_val=15.0, agree_tol=0.05,
              unit_require_in_doc={"mbd": _OIL_UNIT_CUES}),
)
# 英文摘要句普遍 80-150 字符(真实样本首句即 86),上限按字符放宽到 160(计划口径「≤80 字」系中文长度)
_OIL_NOTE_MAX = 160
_OIL_TEXT_FIELDS = (TextFieldSpec("key_note", "目标年份供需形势摘要句", max_len=_OIL_NOTE_MAX),)
_OIL_COMMON_RULES = (
    "一条目只提取 <meta> 目标年份一个年份的全球年均数字；原文没有的目标年份数值必须填 null，"
    "严禁把另一年份、季度(如 4Q26)、单月(如 November)的数字填进来。",
    "水平(supply_mmbd / demand_mmbd)与同比变化量(*_chg_yoy_mmbd)都必须是原文逐字出现的数字；"
    "变化量下降/收缩/下滑填 sign='neg'，增长/反弹/上升填 sign='pos'。",
    "严禁心算：原文只给变化量未给水平时水平填 null，不得用「下一年水平 − 变化量」倒推；"
    "也不得用两年水平相减得出变化量。单位统一填 mbd(mb/d)。",
    "quote 须含目标年份(如 2027)或其相对表述(this year / next year)，只提到另一年份的句子不得作引文。",
    "key_note 的 value 直接填原文中最能概括目标年份供需形势的一句连续片段(逐字照抄,≤160 字符,不改写不翻译)；"
    "没有合适句子填 null。",
)


def _oil_spec(source, description, extra_rules, anti_examples):
    return SourceSpec(
        source=source,
        description=description,
        reduce_spec=_reduce.PRESETS[source],
        fields=_OIL_FIELDS,
        text_fields=_OIL_TEXT_FIELDS,
        prompt_rules=_OIL_COMMON_RULES + tuple(extra_rules),
        anti_examples=tuple(anti_examples),
        list_keys=_make_oil_list_keys(source),
        load_item=_make_oil_load_item(source),
        check_quotes=_oil_check_quotes,
        check_invariants=_make_oil_invariants(source),
        write_values=_make_oil_write_values(source),
    )


_OIL_SPECS = (
    _oil_spec(
        "iea_omr", "国际能源署(IEA)《Oil Market Report》月报公开摘要",
        ("supply_mmbd 只取全球石油供给(world / global oil supply，全部液体燃料年均)，"
         "严禁取 OPEC/OPEC+ 产量、crude output、炼厂开工率(refinery throughputs)、库存(stocks)或某一国家/地区数字；"
         "demand_mmbd 只取 global oil demand 年均水平。",),
        # 反例句式取自 IEA 公开摘要的真实写法，数值刻意改写：不得把任何一期的答案写进常驻提示词（零锚定）
        (
            "「After declining by 5.5 mb/d this year, global output is projected to rebound by 5.0 mb/d to average"
            " 105.0 mb/d in 2027」：目标年份 2027 时 supply_mmbd=105.0、supply_chg_yoy_mmbd=5.0(sign=pos)；"
            "105.0 与 5.0 不得填入 2026 年条目。",
            "「Global oil demand is set to contract by 1.9 mb/d both in 4Q26 and for 2026 as a whole」："
            "1.9 是 2026 全年 demand_chg_yoy_mmbd(sign=neg)，不是需求水平，也不是 4Q26 单季水平。",
            "「World oil supply fell by 1.2 mb/d m-o-m in November to 102.0 mb/d」：102.0 是 11 月单月水平、"
            "1.2 是环比，均不是任何年份的年均水平或同比变化，必须填 null。",
            "「Global observed stocks fell by 30 mb」「refinery throughputs rose by 0.9 mb/d in November to 82.0 mb/d」："
            "库存与炼厂开工不是供需，必须填 null。",
        )),
    _oil_spec(
        "opec_momr", "石油输出国组织(OPEC)《Monthly Oil Market Report》月报公开摘要",
        ("supply_mmbd 只取全球石油总供给(total / world oil supply，含 OPEC 与非 OPEC，年均)，"
         "严禁取 OPEC / OPEC-12 crude oil production、「OPEC crude output」等组织内产量；"
         "demand_mmbd 只取 world oil demand 年均水平；OECD 库存、现货价格与船运量一律填 null。",),
        (
            "「OPEC-12 crude oil production in November increased by 0.2 mb/d to 27.6 mb/d」："
            "这是 OPEC 组织内单月产量，不是全球供给，supply_mmbd 必须填 null。",
            "「In 2027, world oil demand is projected to increase by 1.2 mb/d」：目标年份 2027 时 "
            "demand_chg_yoy_mmbd=1.2(sign=pos)；原文未给 2027 需求水平，demand_mmbd 填 null，不得倒推。",
            "「world oil demand in 2026 is estimated to have grown by 1.4 mb/d, while total oil supply rose by 1.0 mb/d」："
            "目标年份 2026 时 demand_chg_yoy_mmbd=1.4、supply_chg_yoy_mmbd=1.0，两个量不得互换。",
        )),
)


# ==================== 源规约总注册表 ====================

_KR_AMT_UNITS = {"million_usd": 1.0, "eok_usd": 100.0}
_KR_FORBID = {"million_usd": ("억",), "eok_usd": ("백만",)}
_KR_REQUIRE = {"million_usd": ("백만",), "eok_usd": ("억",)}
_VN_BILLION_REQUIRE = {"billion_usd": ("tỷ", "tỉ", "billion")}

SPECS = {
    "korea_flash": SourceSpec(
        source="korea_flash",
        description="韩国关税厅(KCS)旬/月度进出口快报",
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
            "확정치汇总表每格形如「12,345 (6.7)」，整行常超 120 字；「수출 | 23,456」这种跳过中间列却没有 … 的写法"
            "不是原文连续片段，应写「수출 … 23,456」或连续片段「678,901 | 23,456」。",
        ),
        list_keys=_kf_list_keys,
        load_item=_kf_load_item,
        check_invariants=_kf_check_invariants,
        write_values=_kf_write_values,
        mirror_key=_kf_mirror_key,
    ),

    "vnfast": SourceSpec(
        source="vnfast",
        description="越南统计总局(NSO)越语月度社会经济报告货物贸易快报",
        reduce_spec=_reduce.PRESETS["vnfast"],
        fields=(
            FieldSpec("exp_b", "当月单月货物出口额(十亿美元)",
                      units={"billion_usd": 1.0}, allow_negative=False,
                      min_val=10.0, max_val=95.0, agree_tol=0.05, required=True,
                      unit_require_in_doc=_VN_BILLION_REQUIRE),
            FieldSpec("imp_b", "当月单月货物进口额(十亿美元)",
                      units={"billion_usd": 1.0}, allow_negative=False,
                      min_val=10.0, max_val=95.0, agree_tol=0.05, required=True,
                      unit_require_in_doc=_VN_BILLION_REQUIRE),
            FieldSpec("cum_exp_us_b", "年初至今对美累计出口额(十亿美元)",
                      units={"billion_usd": 1.0}, allow_negative=False,
                      min_val=3.0, max_val=400.0, agree_tol=0.1,
                      unit_require_in_doc=_VN_BILLION_REQUIRE),
            FieldSpec("cum_imp_cn_b", "年初至今自华累计进口额(十亿美元)",
                      units={"billion_usd": 1.0}, allow_negative=False,
                      min_val=3.0, max_val=500.0, agree_tol=0.1,
                      unit_require_in_doc=_VN_BILLION_REQUIRE),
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
# IEA OMR / OPEC MOMR 月报：与上面两源共用同一套引擎，规约由工厂函数生成
SPECS.update({sp.source: sp for sp in _OIL_SPECS})


def register_spec(spec):
    """动态注册新的公告文本源规约（供扩展与测试使用）。"""
    SPECS[spec.source] = spec
    return spec
