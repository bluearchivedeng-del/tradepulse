#!/usr/bin/env python3
"""tp-verify：跨模块数据复核器（确定性守门 + LLM 复核，markdown 输入）。

两道闸,修正只在确定性界内落库：
  ① 确定性守门(无网络、无 key,必跑)：
     - 表内不变式：korea_flash 的 balance≈exp−imp(억舍入带 ±150M)、
       同月 P1≤P2≤M、M 段 prelim↔final 漂移 >10%；
     - 跨表对账：TW partner_monthly↔tw_item Total(±1%)、vn_fast↔E01 终值(±3%)、
       flash(M,final)↔Σkcs_item lvl3 比率对历史中位 ±2pp、semis↔44300(±5%)、
       BDI 日环比 |>15%|。
  ② LLM 复核(仅文本腿 korea_flash/korea_motie/vn_fast,需 TPA_LLM_API_KEY)：
     公告原文 + 库内值渲染为 markdown → OpenAI 兼容接口 → 逐字段
     agree/corrected/unclear。corrected 仅当「值==不变式推导值」或
     「数字可在留档原文中定位」才自动落库,否则记 needs_review。
无 key 时降级为纯守门,exit 0 不阻塞采集产出。

留档来源：korea_flash.content 列;motie/vnfast 的 text_archive 表。
产出：cross_verify(+korea_verify/tw_verify 控制台徽章镜像)与 verify_report.json。
"""
import argparse
import datetime as _dtm
import json
import os
from pathlib import Path
import random
import statistics
import sys
import time

_VERIFY_DIR = Path(__file__).resolve().parent
_PATIENT_ROOT = _VERIFY_DIR.parent.parent
if str(_PATIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PATIENT_ROOT))

from tp import db, llmc, net  # noqa: E402

SYSTEM_PROMPT = (
    "你是数据复核员。给你官方统计公告的归一化原文与数据库提取值,逐字段判断提取"
    "是否忠实于原文的**当期(月度/旬度)**口径。规则:agree=值与原文一致;"
    "corrected=原文支持不同的当期值(必须给 value 与 evidence=原文引文,≤120字);"
    "unclear=原文无该字段或无法判定。注意 연간/누계/누적(年累计)、전년도(上年)"
    "口径的数字不属于当期值,不得据此 corrected。"
    '只输出 JSON:{"fields":{"<字段名>":{"verdict":"agree|corrected|unclear",'
    '"value":<数字>,"evidence":"<引文>"}}}')

# korea_flash 字段表:(列名, 人类可读说明)
_FIELDS_KF = (
    ("exp_usd", "수출 총액(백만$)"), ("exp_yoy", "수출 증감률(%)"),
    ("imp_usd", "수입 총액(백만$)"), ("imp_yoy", "수입 증감률(%)"),
    ("balance_usd", "무역수지(백만$, 흑자+/적자−)"),
    ("dayavg_exp_yoy", "일평균 수출 증감률(%)"), ("semis_usd", "반도체 수출(백만$)"))
_FIELDS_VN = (
    ("exp_b", "当月出口(十亿$)"), ("imp_b", "当月进口(十亿$)"),
    ("cum_exp_us_b", "对美累计出口(十亿$)"), ("cum_imp_cn_b", "对华累计进口(十亿$)"))

_VERDICTS = ("verified", "corrected", "mismatch", "needs_review",
             "unverified", "none")


# ==================== LLM 配置与调用 ====================

def _llm_conf():
    """→ (base_url, api_key, model);未配 key 返回 (…, None, …)。"""
    return (os.environ.get("TPA_LLM_BASE_URL", ""),
            os.environ.get("TPA_LLM_API_KEY", ""),
            os.environ.get("TPA_LLM_MODEL", ""))


def _call_llm(system, user):
    base_url, api_key, model = _llm_conf()
    return llmc.call_json(base_url=base_url, api_key=api_key, model=model,
                          system=system, user=user, timeout=90.0)


def _norm_fields(out):
    """LLM 返回 → {字段: (verdict, value, evidence)};容错 list/dict 两种形态。"""
    fields = out.get("fields") if isinstance(out, dict) else None
    if isinstance(fields, dict):
        items = fields.items()
    elif isinstance(fields, list):
        items = ((f.get("field"), f) for f in fields if isinstance(f, dict))
    else:
        return {}
    res = {}
    for name, f in items:
        if not name or not isinstance(f, dict):
            continue
        v = f.get("verdict")
        if v in ("agree", "corrected", "unclear"):
            res[str(name)] = (v, f.get("value"), (f.get("evidence") or "")[:160])
    return res


def _text_has_number(content, v):
    """数字是否可在原文定位(接受千分位/小数点/逗号小数/억 口径变体)。"""
    if v is None or content is None:
        return False
    try:
        v = float(v)
    except (TypeError, ValueError):
        return False
    cands = set()
    for base in (v, v / 100.0):   # 백만$ 原值与 억 口径
        for fmt in ("{:.10g}", "{:,.0f}", "{:.2f}", "{:.1f}"):
            s = fmt.format(base)
            cands.add(s)
            if "." in s and "," not in s:
                cands.add(s.replace(".", ","))   # 越南逗号小数(65,32)
    return any(c in content for c in cands)


# ==================== 确定性守门 ====================

def _det_korea_flash(conn):
    """表内不变式 → {item_key: finding}。"""
    out = {}
    rows = conn.execute(
        "SELECT period, seg, basis, exp_usd, imp_usd, balance_usd FROM korea_flash"
    ).fetchall()
    by_month = {}
    for period, seg, basis, exp, imp, bal in rows:
        key = f"{period}|{seg}|{basis}"
        mirror = ("korea_verify", ("period", "seg", "basis"), (period, seg, basis))
        if bal is not None and exp is not None and imp is not None:
            expected = exp - imp
            if abs(bal - expected) > 150.0:   # 억 단위 반올림 1억=100M 舍入带
                out[key] = {
                    "module": "korea_flash", "item_key": key, "metric": "balance",
                    "db_value": f"{bal:.0f}", "verdict": "mismatch",
                    "evidence": (f"不变式 exp−imp={expected:,.0f} 与存储 balance"
                                 f"={bal:,.0f} 差 {abs(bal-expected):,.0f}(>150)"),
                    "expected": {"balance_usd": expected}, "mirror": mirror,
                    "content": ("korea_flash", key)}
            elif key not in out:
                out.setdefault(key, _ok(key, mirror))
        else:
            out.setdefault(key, _ok(key, mirror))
        by_month.setdefault((period[:7], basis), {})[seg] = (exp, imp)
    for (ym, basis), segs in by_month.items():
        vals = {s: segs.get(s, (None, None))[0] for s in ("P1", "P2", "M")}
        if all(v is not None for v in vals.values()) and not (
                vals["P1"] <= vals["P2"] + 150.0 <= vals["M"] + 300.0):
            key = f"{ym}-monotonic|{basis}"
            out[key] = {
                "module": "korea_flash", "item_key": key, "metric": "monotonic",
                "db_value": "/".join(f"{vals[s]:.0f}" for s in ("P1", "P2", "M")),
                "verdict": "needs_review",
                "evidence": "同月 P1≤P2≤M 单调性被破坏", "mirror": None,
                "content": None}
    return out


def _ok(key, mirror):
    return {"module": "korea_flash", "item_key": key, "metric": "invariants",
            "db_value": "-", "verdict": "verified", "evidence": None,
            "mirror": mirror, "content": ("korea_flash", key)}


def _det_taiwan(conn):
    """TW partner_monthly ↔ tw_item Total 对账 → findings(镜像 tw_verify)。"""
    out = {}
    for d, et, tot in conn.execute(
            """SELECT p.date, p.exp_total, t.value_usd FROM partner_monthly p
               JOIN tw_item t ON t.month=p.date AND t.flow='X' AND t.item='Total'
               WHERE p.country='TW' ORDER BY p.date"""):
        r = (tot / 1e6) / et if et else None
        out[d] = {
            "module": "taiwan", "item_key": d, "metric": "exp_vs_tw_item",
            "db_value": f"{et:,.0f}", "verdict":
                "verified" if (r and abs(r - 1) <= 0.01) else "mismatch",
            "evidence": (f"tw_item Total={tot/1e6:,.0f}M 比率 {r:.4f}"
                         if r else "exp_total 缺失"),
            "mirror": ("tw_verify", ("date",), (d,)), "content": None}
    return out


def _det_vietnam(conn):
    """vn_fast ↔ E01 终值(±3%,信息级;快报补位月排除)。"""
    out = {}
    for month, eb, et, extra in conn.execute(
            """SELECT v.month, v.exp_b, p.exp_total, p.extra
               FROM vn_fast_monthly v
               JOIN partner_monthly p ON p.country='VN' AND p.date=v.month"""):
        try:
            basis = (json.loads(extra or "{}")).get("basis")
        except ValueError:
            basis = None
        if basis == "fast" or not eb or not et:
            continue
        r = (et / 1000.0) / eb
        out[month] = {
            "module": "vietnam", "item_key": month, "metric": "fast_vs_final",
            "db_value": f"{eb:.2f}B", "verdict":
                "verified" if abs(r - 1) <= 0.03 else "mismatch",
            "evidence": f"E01 终值={et/1000.0:.2f}B 比率 {r:.4f}",
            "mirror": None, "content": None}
    return out


def _det_korea_cross(conn):
    """flash(M,final)↔Σkcs_item lvl3 比率带 + semis↔44300。"""
    out = {}
    ratios = {}
    for period, exp, s in conn.execute(
            """SELECT f.period, f.exp_usd, k.s FROM korea_flash f
               JOIN (SELECT month, SUM(usd) s FROM korea_kcs_item
                     WHERE flow='X' AND lvl=3 GROUP BY month) k
                 ON k.month=substr(f.period,1,7)
               WHERE f.seg='M' AND f.basis='final'"""):
        if exp:
            ratios[period] = (s / 1e6) / exp
    if len(ratios) >= 6:
        med = statistics.median(ratios.values())
        for period, r in ratios.items():
            if abs(r - med) > 0.02:
                out[f"L3ratio|{period}"] = {
                    "module": "korea_flash", "item_key": f"L3ratio|{period}",
                    "metric": "vs_kcs_l3", "db_value": f"{r:.4f}",
                    "verdict": "needs_review",
                    "evidence": f"성질별 L3 覆盖率 {r:.4f} 偏离历史中位 {med:.4f}",
                    "mirror": None, "content": None}
    for period, sem, usd in conn.execute(
            """SELECT f.period, f.semis_usd, i.usd FROM korea_flash f
               JOIN korea_kcs_item i ON i.month=substr(f.period,1,7)
                 AND i.flow='X' AND i.code='44300'
               WHERE f.seg='M' AND f.basis='final' AND f.semis_usd IS NOT NULL"""):
        r = (usd / 1e6) / sem
        out[f"semis|{period}"] = {
            "module": "korea_flash", "item_key": f"semis|{period}",
            "metric": "semis_vs_44300", "db_value": f"{sem:,.0f}",
            "verdict": "verified" if abs(r - 1) <= 0.05 else "mismatch",
            "evidence": f"kcs 44300={usd/1e6:,.0f}M 比率 {r:.4f}",
            "mirror": None, "content": None}
    return out


def _det_freight(conn):
    """BDI 日环比 |>15%| 跳变标记。"""
    out = {}
    prev_d = prev_v = None
    for d, v in conn.execute(
            "SELECT date, value FROM freight_daily WHERE index_id='BDI'"
            " AND value IS NOT NULL ORDER BY date"):
        if prev_v and abs(v / prev_v - 1) > 0.15:
            out[f"BDI|{d}"] = {
                "module": "freight", "item_key": f"BDI|{d}",
                "metric": "day_jump", "db_value": f"{v:.0f}",
                "verdict": "mismatch",
                "evidence": f"日环比 {100*(v/prev_v-1):+.1f}%({prev_d} {prev_v:.0f}→{d} {v:.0f})",
                "mirror": None, "content": None}
        prev_d, prev_v = d, v
    return out


DET_CHECKS = {
    "korea_flash": _det_korea_flash,
    "taiwan": _det_taiwan,
    "vietnam": _det_vietnam,
    "korea_cross": _det_korea_cross,
    "freight": _det_freight,
}


# ==================== 文本腿条目装配与 markdown 渲染 ====================

def _fetch_text(conn, source, item_key):
    """→ 留档原文;korea_flash 用自带 content 列,其余查 text_archive。"""
    if source == "korea_flash":
        period, seg, basis = item_key.split("|")
        row = conn.execute(
            "SELECT content FROM korea_flash WHERE period=? AND seg=? AND basis=?",
            (period, seg, basis)).fetchone()
        return row[0] if row else None
    row = conn.execute(
        "SELECT content FROM text_archive WHERE source=? AND item_key=?",
        (source, item_key)).fetchone()
    return row[0] if row else None


def _load_item(conn, source, item_key):
    """→ {'fields': {字段: 值}, 'meta': {...}, 'content': 原文} 或 None。"""
    content = _fetch_text(conn, source, item_key)
    if not content:
        return None
    if source == "korea_flash":
        period, seg, basis = item_key.split("|")
        row = conn.execute(
            "SELECT title, url, exp_usd, exp_yoy, imp_usd, imp_yoy, balance_usd,"
            " dayavg_exp_yoy, semis_usd FROM korea_flash"
            " WHERE period=? AND seg=? AND basis=?", (period, seg, basis)).fetchone()
        if not row:
            return None
        return {"fields": dict(zip([f[0] for f in _FIELDS_KF], row[2:])),
                "meta": {"标题": row[0], "URL": row[1],
                         "期间": f"{period} {seg}/{basis}"},
                "content": content}
    if source == "motie":
        rows = conn.execute(
            "SELECT name, value_usd, yoy FROM korea_motie"
            " WHERE kind='item' AND month=?", (item_key,)).fetchall()
        arch = conn.execute(
            "SELECT url, fetched_at FROM text_archive WHERE source='motie'"
            " AND item_key=?", (item_key,)).fetchone()
        return {"fields": {f"item:{n}:{c}": v
                           for n, val, yoy in rows
                           for c, v in (("value_usd", val), ("yoy", yoy))},
                "meta": {"月份": item_key, "URL": arch[0] if arch else "",
                         "抓取": arch[1] if arch else ""},
                "content": content}
    if source == "vnfast":
        row = conn.execute(
            "SELECT exp_b, imp_b, cum_exp_us_b, cum_imp_cn_b, url, fetched_at"
            " FROM vn_fast_monthly WHERE month=?", (item_key,)).fetchone()
        if not row:
            return None
        return {"fields": dict(zip([f[0] for f in _FIELDS_VN], row[:4])),
                "meta": {"月份": item_key, "URL": row[4], "抓取": row[5]},
                "content": content}
    return None


def render_md(source, item):
    """条目 → LLM 友好的 markdown 复核文档。"""
    fields = item["fields"]
    lines = [f"# 复核:{source} {item['meta'].get('期间') or item['meta'].get('月份','')}",
             ""]
    lines += [f"- {k}: {v}" for k, v in item["meta"].items() if v] + [""]
    lines += ["## 公告原文(归一化)", "", item["content"][:12000], "",
              "## 库内值", "", "| 字段 | 值 |", "|---|---|"]
    if source == "motie":
        for name in sorted({k.split(":")[1] for k in fields}):
            lines.append(f"| item:{name}:value_usd(백만$) | {fields.get(f'item:{name}:value_usd')} |")
            lines.append(f"| item:{name}:yoy(%) | {fields.get(f'item:{name}:yoy')} |")
    else:
        spec = _FIELDS_KF if source == "korea_flash" else _FIELDS_VN
        for col, desc in spec:
            lines.append(f"| {col} ({desc}) | {fields.get(col)} |")
    lines += ["", "## 任务",
              "", "逐字段判定提取是否忠实原文**当期口径**。연간/누계/누적/전년도"
              "口径的数字不是当期值。corrected 必须给 value 与原文引文 evidence。",
              '输出 JSON:{"fields":{"<字段名>":{"verdict":"agree|corrected|unclear",'
              '"value":<数字>,"evidence":"<引文>"}}}']
    return "\n".join(lines)


# ==================== 修正落库(界内才动数) ====================

def _expected_ok(finding, field, value):
    exp = (finding or {}).get("expected") if isinstance(finding, dict) else None
    return bool(exp and field in exp and exp[field] is not None
                and value is not None and abs(float(value) - exp[field]) < 1e-6)


def _apply_correction(conn, source, item_key, field, value):
    """→ 旧值 或 None(不做任何 NULL 覆盖)。"""
    if value is None:
        return None
    value = float(value)
    if source == "korea_flash":
        period, seg, basis = item_key.split("|")
        cols = {"exp_usd", "exp_yoy", "imp_usd", "imp_yoy", "balance_usd",
                "dayavg_exp_yoy", "semis_usd"}
        if field not in cols:
            return None
        old = conn.execute(f"SELECT {field} FROM korea_flash WHERE period=?"
                           " AND seg=? AND basis=?", (period, seg, basis)).fetchone()
        if not old or old[0] is None:
            return None
        conn.execute(f"UPDATE korea_flash SET {field}=? WHERE period=?"
                     " AND seg=? AND basis=?", (value, period, seg, basis))
        return old[0]
    if source == "motie" and field.startswith("item:") and field.count(":") == 2:
        _, name, col = field.split(":")
        if col not in ("value_usd", "yoy"):
            return None
        old = conn.execute(f"SELECT {col} FROM korea_motie WHERE kind='item'"
                           " AND month=? AND name=?", (item_key, name)).fetchone()
        if not old or old[0] is None:
            return None
        conn.execute(f"UPDATE korea_motie SET {col}=? WHERE kind='item'"
                     " AND month=? AND name=?", (value, item_key, name))
        return old[0]
    if source == "vnfast":
        cols = {f[0] for f in _FIELDS_VN}
        if field not in cols:
            return None
        old = conn.execute(f"SELECT {field} FROM vn_fast_monthly WHERE month=?",
                           (item_key,)).fetchone()
        if not old or old[0] is None:
            return None
        conn.execute(f"UPDATE vn_fast_monthly SET {field}=? WHERE month=?",
                     (value, item_key))
        return old[0]
    return None


def _save_result(conn, res, checked_at):
    conn.execute(
        "INSERT INTO cross_verify(module, item_key, metric, db_value, verdict,"
        " evidence, dom, checked_at) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT(module, item_key) DO UPDATE SET "
        "metric=excluded.metric, db_value=excluded.db_value, verdict=excluded.verdict, "
        "evidence=excluded.evidence, dom=excluded.dom, checked_at=excluded.checked_at",
        (res["module"], res["item_key"], res["metric"], res["db_value"],
         res["verdict"], res["evidence"], res.get("dom"), checked_at))
    if res.get("mirror"):
        tbl, key_cols, key_vals = res["mirror"]
        cols = list(key_cols) + ["verdict", "evidence", "dom", "checked_at"]
        ph = ",".join("?" * len(cols))
        conflict = ",".join(key_cols)
        conn.execute(
            f"INSERT INTO {tbl}({','.join(cols)}) VALUES({ph}) "
            f"ON CONFLICT({conflict}) DO UPDATE SET "
            "verdict=excluded.verdict, evidence=excluded.evidence, "
            "dom=excluded.dom, checked_at=excluded.checked_at",
            (*key_vals, res["verdict"], res["evidence"], res.get("dom"),
             checked_at))
    conn.commit()


# ==================== 主流程 ====================

def _llm_queue(conn, mode, sample, seed, flagged):
    """→ [(source, item_key)] 待 LLM 复核条目:守门命中 + 抽样的未见条目。"""
    queue = list(flagged)
    if sample <= 0:
        return queue
    seen = {r[0] for r in conn.execute("SELECT item_key FROM cross_verify")}
    pool = [("korea_flash", f"{p}|{s}|{b}") for p, s, b in conn.execute(
        "SELECT period, seg, basis FROM korea_flash ORDER BY period DESC")]
    for source in ("motie", "vnfast"):
        pool += [(source, k) for (k,) in conn.execute(
            "SELECT item_key FROM text_archive WHERE source=?", (source,))]
    pool = [p for p in pool if p[1] not in seen]
    rng = random.Random(seed)
    rng.shuffle(pool)
    return queue + [p for p in pool[:sample] if p not in queue]


def run(conn, cfg=None, *, mode="daily", modules=None, sample=8, seed=None,
        report_dir=None, llm=None, sleep_s=1.0):
    """执行复核。mode: daily(默认)/backfill(同 daily,队列限量可调)/det-only。"""
    checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
    active = [m for m in (modules or DET_CHECKS) if m in DET_CHECKS]
    findings = {}     # (source, item_key) → finding(det 结果)
    results = []
    corrections = []

    # ① 确定性守门
    det = {}
    for m in active:
        try:
            det.update({(m, k): v for k, v in DET_CHECKS[m](conn).items()})
        except Exception as e:  # noqa: BLE001 单检查缺表不拖垮其余
            print(f"[tp-verify] 守门 {m} 跳过: {e}")
    flagged = set()
    for (m, key), f in det.items():
        src = "korea_flash" if m in ("korea_flash", "korea_cross") else m
        findings[(src, key)] = f
        if f["verdict"] != "verified":
            flagged.add((src, key))

    # ② LLM 复核(文本腿;无 key 降级)
    llm_fn = llm if llm is not None else (
        _call_llm if all(_llm_conf()[1:]) else None)
    if mode == "det-only":
        llm_fn = None
    queue = _llm_queue(conn, mode, sample, seed, flagged) if llm_fn else []
    if llm_fn is None and mode != "det-only" and not _llm_conf()[1]:
        print("[tp-verify] 未配置 TPA_LLM_API_KEY,降级为纯确定性守门")

    for src, key in queue:
        item = _load_item(conn, src, key)
        if item is None:
            continue
        try:
            out = llm_fn(SYSTEM_PROMPT, render_md(src, item))
        except Exception as e:  # noqa: BLE001 单条失败不拖垮本轮
            print(f"[tp-verify] LLM 复核 {src}/{key} 失败: {str(e)[:80]}")
            continue
        fields = _norm_fields(out)
        det_f = findings.get((src, key))
        verdict = "verified"
        evid_parts = []
        for fld, (v, value, evid) in fields.items():
            if v != "corrected" or value is None:
                if v == "unclear":
                    verdict = max(verdict, "needs_review", key=_RANK.get)
                continue
            old = None
            if (_expected_ok(det_f, fld, value)
                    or _text_has_number(item["content"], value)):
                old = _apply_correction(conn, src, key, fld, value)
            if old is not None:
                verdict = "corrected"
                evid_parts.append(f"{fld}: {old:.10g} → {value:.10g} ← {evid}")
                corrections.append({"source": src, "item_key": key,
                                    "field": fld, "old": old, "new": value,
                                    "evidence": evid})
            else:
                verdict = max(verdict, "needs_review", key=_RANK.get)
                evid_parts.append(f"{fld}: LLM 建议 {value:.10g} 超出确定性界"
                                  f"({evid})")
        res = {"module": src, "item_key": key, "metric": "llm_review",
               "db_value": "-", "verdict": verdict,
               "evidence": "; ".join(evid_parts)[:500] or None,
               "dom": None,
               "mirror": (det_f or {}).get("mirror") if src == "korea_flash" else None}
        if det_f and det_f["verdict"] == "mismatch" and verdict == "verified":
            res["verdict"] = "mismatch"   # 守门命中但 LLM 未修正,保留告警
            res["evidence"] = (det_f["evidence"] or "")[:500] or None
        results.append(res)
        _save_result(conn, res, checked_at)
        print(f"  [llm] {src}/{key} -> {verdict}"
              + (f" ({len(evid_parts)} 项)" if evid_parts else ""))
        if sleep_s > 0:
            net.polite_sleep(sleep_s)

    # 守门结果落库(未进 LLM 队列的)
    llm_done = {(r["module"], r["item_key"]) for r in results}
    for (src, key), f in findings.items():
        if (src, key) in llm_done:
            continue
        results.append({"module": f["module"], "item_key": key,
                        "metric": f["metric"], "db_value": f["db_value"],
                        "verdict": f["verdict"], "evidence": f["evidence"],
                        "dom": None, "mirror": f.get("mirror")})
        _save_result(conn, results[-1], checked_at)

    # ③ 报告
    out_dir = report_dir or (db.REPO_ROOT / "reality_console")
    if out_dir.exists():
        summary = {
            "generated_utc": _dtm.datetime.now(_dtm.timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "mode": mode, "checked": len(results),
            "counts": {v: sum(1 for r in results if r["verdict"] == v)
                       for v in _VERDICTS},
            "corrections": corrections,
            "flags": [r for r in results if r["verdict"] in
                      ("mismatch", "needs_review")],
        }
        (out_dir / "verify_report.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    print(f"[tp-verify] 复核完成: {len(results)} 项"
          f"(修正 {len(corrections)},待审 "
          f"{sum(1 for r in results if r['verdict'] == 'needs_review')})")
    return results


_RANK = {"verified": 0, "none": 1, "unverified": 1, "corrected": 2,
         "mismatch": 3, "needs_review": 4}


def main():
    ap = argparse.ArgumentParser(description="tp-verify：跨模块数据复核器")
    ap.add_argument("--mode", choices=["daily", "backfill", "det-only"],
                    default="daily")
    ap.add_argument("--modules", default="",
                    help="限定守门模块(逗号分隔: korea_flash,taiwan,vietnam,"
                         "korea_cross,freight)")
    ap.add_argument("--sample", type=int, default=8,
                    help="每轮 LLM 复核的新条目上限(默认 8;0=仅守门命中)")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    cfg = json.loads((db.REPO_ROOT / "config.json").read_text(encoding="utf-8"))
    mods = [m.strip() for m in args.modules.split(",") if m.strip()] or None
    conn = db.connect()
    try:
        run(conn, cfg, mode=args.mode, modules=mods,
            sample=args.sample, seed=args.seed)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
