"""§九 中国海关板块数据聚合与量价/环比/跨源计算内核（纯只读 SQL，零 HTML）。

所有外部文本字段保持原值返回，由 render.py 在 HTML 边界统一转义；
本模块同步产出可供 summary.json 写入的纯数值结构化字典（供 Agent Research 直接消费）。
"""
import calendar
import json
import sqlite3
import statistics

from tp import indicators, parse

from .labels import (
    ANCHOR_EXPORT,
    ANCHOR_IMPORT,
    COLLAPSE_LUMPY_HS,
    COMPUTE_CHAIN_KEYS,
    RADAR_LUMPY_EXCLUDE,
    UNIT_MAP,
    VALUE_ONLY_ANCHORS,
    commodity_cn,
    hs2_cn,
    partner_cn,
    province_cn,
    regime_cn,
)

# 跨月归因与雷达门槛
RADAR_MIN_USD = 1e8            # 全库量价异动雷达月额门槛：1 亿美元
RADAR_MOM_MIN_USD = 2e8        # 单月急变雷达月额门槛：2 亿美元
RADAR_MIN_DISCRETE_N = 50.0    # 计件(unit='N')最低台/艘数，过滤单月极少数大单跳价噪声
COLLAPSE_MIN_PREV_1M = 2e8     # 单月基数门槛：2 亿美元
COLLAPSE_MIN_PREV_3M = 5e8     # 3 月滚动基数门槛：5 亿美元
SHARE_MIN_TOTAL_DELTA_USD = 1e9  # 「占总量同比增量」列的门槛：总量同比Δ须 ≥ 10 亿美元，否则比值失真不渲染


def _safe_fetchall(conn, sql, params=()):
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def _safe_fetchone(conn, sql, params=()):
    try:
        return conn.execute(sql, params).fetchone()
    except sqlite3.OperationalError:
        return None


def _ym_range(start_ym: str, end_ym: str) -> list[str]:
    out = []
    cur = start_ym
    while cur <= end_ym:
        out.append(cur)
        cur = parse.shift_ym(cur, 1)
    return out


def _days_in_month(ym: str) -> int:
    try:
        return calendar.monthrange(int(ym[:4]), int(ym[5:7]))[1]
    except (ValueError, IndexError):
        return 30


def _norm_qty(qty_m, unit):
    """按 UNIT_MAP 换算至基础自然单位，返回 (norm_qty, dim, base_unit) 或 (None, None, None)。"""
    if qty_m is None or not unit or unit not in UNIT_MAP:
        return None, None, None
    try:
        q = float(qty_m)
    except (TypeError, ValueError):
        return None, None, None
    if q <= 0:
        return None, None, None
    mult, dim, base_u = UNIT_MAP[unit]
    return q * mult, dim, base_u


def _midpoint_decomp(v1, q1, v0, q0):
    """精确中点恒等分解：ΔV = ΔV_qty + ΔV_price（零残差，单位为美元）。

    ΔV_qty   = (Q1 - Q0) * (P1 + P0) / 2
    ΔV_price = (P1 - P0) * (Q1 + Q0) / 2
    """
    if None in (v1, q1, v0, q0) or q1 <= 0 or q0 <= 0:
        return None, None, None
    p1, p0 = v1 / q1, v0 / q0
    dv = v1 - v0
    dv_q = (q1 - q0) * (p1 + p0) / 2.0
    dv_p = (p1 - p0) * (q1 + q0) / 2.0
    return dv, dv_q, dv_p


def classify_vp_quadrant(flow: str, qty_yoy, price_yoy) -> tuple[str, str, str]:
    """量价象限分类，返回 (中文标签, 简短供需释义, CSS 样式类)。"""
    if qty_yoy is None or price_yoy is None:
        return "待补齐", "缺量或价同比", "cn-q-neu"
    q_up, q_dn = qty_yoy >= 3.0, qty_yoy <= -3.0
    p_up, p_dn = price_yoy >= 5.0, price_yoy <= -5.0

    if flow == "imp":
        if q_up and p_up:
            return "量价齐升", "强实物补库", "cn-q-hot"
        if q_dn and p_up:
            return "价涨量缩", "高价压制/上游紧", "cn-q-warn"
        if q_up and p_dn:
            return "量增价跌", "逢低补库/扩产", "cn-q-cool"
        if q_dn and p_dn:
            return "量价双弱", "需求磨底", "cn-q-weak"
        if p_up:
            return "量平价涨", "纯价格推升", "cn-q-warn"
        if p_dn:
            return "量平价跌", "进口成本回落", "cn-q-cool"
        if q_up:
            return "稳价放量", "温和补库", "cn-q-hot"
        if q_dn:
            return "稳价缩量", "需求放缓", "cn-q-weak"
        return "量价平稳", "供需均衡", "cn-q-neu"

    # flow == "exp"
    if q_up and p_up:
        return "量价齐升", "紧缺/强定价权", "cn-q-hot"
    if q_up and p_dn:
        return "以价换量", "供给过剩/让利出海", "cn-q-warn"
    if q_up:
        return "稳价放量", "高性价比扩份额", "cn-q-cool"
    if q_dn and p_up:
        return "量缩价撑", "高端升级/外需壁垒", "cn-q-shift"
    if q_dn and p_dn:
        return "量价双弱", "外需承压", "cn-q-weak"
    if p_up:
        return "量平价涨", "提价/结构升级", "cn-q-hot"
    if p_dn:
        return "量平价跌", "降价稳份额", "cn-q-warn"
    if q_dn:
        return "稳价缩量", "外需走弱", "cn-q-weak"
    return "量价平稳", "供需均衡", "cn-q-neu"


def price_shock_flag(price_yoy, price_mom) -> tuple[str, str]:
    """识别巨幅价格波动（本身即强烈供需失衡信号）。"""
    if price_yoy is not None and price_yoy >= 30.0:
        return "⚡ 暴涨", "cn-shk-up"
    if price_yoy is not None and price_yoy <= -25.0:
        return "❄️ 暴跌", "cn-shk-dn"
    if price_mom is not None and price_mom >= 15.0:
        return "⚡ 急涨", "cn-shk-up"
    if price_mom is not None and price_mom <= -15.0:
        return "❄️ 急跌", "cn-shk-dn"
    return "", ""


def _load_issues(conn) -> dict:
    rows = _safe_fetchall(
        conn,
        "SELECT month, p_start, p_end, published, tables FROM cn_bulletin_issue ORDER BY month",
    )
    if not rows:
        return {
            "issues": [], "months": [], "latest": None, "first": None,
            "combined": set(), "gaps": set(), "by_month": {},
        }
    months = [r[0] for r in rows]
    by_month = {
        r[0]: {"p_start": r[1], "p_end": r[2], "published": r[3], "tables": r[4]}
        for r in rows
    }
    combined = {r[0] for r in rows if r[1] and r[2] and r[1] != r[2]}
    full_span = _ym_range(months[0], months[-1])
    mset = set(months)
    gaps = {m for m in full_span if m not in mset}
    return {
        "issues": rows, "months": months, "latest": months[-1], "first": months[0],
        "combined": combined, "gaps": gaps, "by_month": by_month,
    }


def _load_totals(conn) -> list[dict]:
    rows = _safe_fetchall(
        conn,
        "SELECT date, exp_total, imp_total, extra FROM partner_monthly "
        "WHERE country='CN' ORDER BY date",
    )
    out = []
    for d, exp_m, imp_m, extra_s in rows:
        try:
            ex = json.loads(extra_s) if extra_s else {}
        except ValueError:
            ex = {}
        bal_m = ex.get("bal")
        if bal_m is None and exp_m is not None and imp_m is not None:
            bal_m = exp_m - imp_m
        out.append({
            "month": d,
            "exp_m": exp_m,
            "imp_m": imp_m,
            "bal_m": bal_m,
            "yoy_exp": ex.get("yoy_exp"),
            "yoy_imp": ex.get("yoy_imp"),
            "yoy_total": ex.get("yoy_total"),
            "mom_exp": ex.get("mom_exp"),
            "mom_imp": ex.get("mom_imp"),
            "cum_exp_m": ex.get("cum_exp"),
            "cum_imp_m": ex.get("cum_imp"),
            "yoy_cum_exp": ex.get("yoy_cum_exp"),
            "yoy_cum_imp": ex.get("yoy_cum_imp"),
        })
    return out


def _load_sitc_l1(conn, latest: str) -> dict:
    """加载 SITC 一级二分法：G1 初级产品（原料大宗）vs G2 工业制成品。"""
    rows = _safe_fetchall(
        conn,
        "SELECT code, exp_usd, imp_usd, yoy_exp, yoy_imp "
        "FROM cn_sitc_monthly WHERE month=? AND lvl=1 AND code IN ('G1', 'G2')",
        (latest,),
    )
    if not rows:
        return {}
    by_code = {r[0]: r for r in rows}
    g1, g2 = by_code.get("G1"), by_code.get("G2")
    tot_e = sum(r[1] for r in rows if r[1] is not None)
    tot_i = sum(r[2] for r in rows if r[2] is not None)
    out = {}
    for code, rec in (("G1", g1), ("G2", g2)):
        if not rec:
            continue
        _, eu, iu, ye, yi = rec
        out[code] = {
            "exp_usd": eu, "imp_usd": iu,
            "bal_usd": (eu - iu) if (eu is not None and iu is not None) else None,
            "exp_share": (100.0 * eu / tot_e) if (eu is not None and tot_e) else None,
            "imp_share": (100.0 * iu / tot_i) if (iu is not None and tot_i) else None,
            "yoy_exp": ye, "yoy_imp": yi,
        }
    return out


def _load_regime_snapshot(conn, latest: str, combined: set, gaps: set) -> dict:
    """加载最新月监管方式结构（一般贸易 / 进料加工 / 来料加工 / 特殊区物流 / 保税仓库等）。"""
    rows = _safe_fetchall(
        conn,
        "SELECT regime, exp_usd, imp_usd, exp_cum_usd, imp_cum_usd, "
        "yoy_exp, yoy_imp, yoy_exp_cum, yoy_imp_cum "
        "FROM cn_regime_monthly WHERE month=? ORDER BY COALESCE(exp_usd, 0) + COALESCE(imp_usd, 0) DESC",
        (latest,),
    )
    if not rows:
        return {"rows": [], "summary": {}}
    prev_m = parse.shift_ym(latest, -1)
    prev_map = {}
    if latest not in combined and prev_m not in combined and prev_m not in gaps:
        for rg, pe, pi in _safe_fetchall(
            conn, "SELECT regime, exp_usd, imp_usd FROM cn_regime_monthly WHERE month=?", (prev_m,)
        ):
            prev_map[rg] = (pe, pi)

    tot_e = sum(r[1] for r in rows if r[1] is not None)
    tot_i = sum(r[2] for r in rows if r[2] is not None)
    items = []
    by_reg = {}
    for rg, eu, iu, ecu, icu, ye, yi, yec, yic in rows:
        pe, pi = prev_map.get(rg, (None, None))
        rec = {
            "regime": rg,
            "cn": regime_cn(rg),
            "exp_usd": eu, "imp_usd": iu,
            "exp_share": (100.0 * eu / tot_e) if (eu is not None and tot_e) else None,
            "imp_share": (100.0 * iu / tot_i) if (iu is not None and tot_i) else None,
            "yoy_exp": ye, "yoy_imp": yi,
            "yoy_exp_cum": yec, "yoy_imp_cum": yic,
            "mom_exp_usd": (eu - pe) if (eu is not None and pe is not None) else None,
            "mom_imp_usd": (iu - pi) if (iu is not None and pi is not None) else None,
        }
        items.append(rec)
        by_reg[rg] = rec

    ord_r = by_reg.get("Ordinary Trade") or {}
    proc_imp = by_reg.get("Processing with Imported Materials") or {}
    proc_asm = by_reg.get("Processing and Assembling") or {}
    log_r = by_reg.get("Logistics Goods by Customs Special Control Area") or {}
    wh_r = by_reg.get("Customs Warehousing Trade") or {}
    proc_exp_usd = (proc_imp.get("exp_usd") or 0) + (proc_asm.get("exp_usd") or 0)
    proc_imp_usd = (proc_imp.get("imp_usd") or 0) + (proc_asm.get("imp_usd") or 0)
    bonded_imp_usd = (log_r.get("imp_usd") or 0) + (wh_r.get("imp_usd") or 0)
    summary = {
        "ordinary_exp_share": ord_r.get("exp_share"),
        "ordinary_exp_yoy": ord_r.get("yoy_exp"),
        "ordinary_imp_share": ord_r.get("imp_share"),
        "ordinary_imp_yoy": ord_r.get("yoy_imp"),
        "processing_exp_share": (100.0 * proc_exp_usd / tot_e) if tot_e else None,
        "processing_imp_share": (100.0 * proc_imp_usd / tot_i) if tot_i else None,
        "processing_with_imp_mat_imp_yoy": proc_imp.get("yoy_imp"),
        "processing_with_imp_mat_imp_usd": proc_imp.get("imp_usd"),
        "processing_with_imp_mat_exp_yoy": proc_imp.get("yoy_exp"),
        "bonded_logistics_imp_yoy": log_r.get("yoy_imp"),
        "bonded_logistics_exp_yoy": log_r.get("yoy_exp"),
        "warehouse_imp_yoy": wh_r.get("yoy_imp"),
        "bonded_total_imp_share": (100.0 * bonded_imp_usd / tot_i) if tot_i else None,
    }
    return {"rows": items, "summary": summary}


def _load_enttype_snapshot(conn, latest: str, combined: set, gaps: set) -> dict:
    """加载企业类型结构（年初累计 YTD + 若上月无溢出 NULL 则差分当月及单月占比）。"""
    out = {}
    prev_m = parse.shift_ym(latest, -1)
    can_diff = (
        not latest.endswith("-01")
        and latest not in combined
        and prev_m not in combined
        and prev_m not in gaps
    )
    for flow in ("exp", "imp"):
        rows = _safe_fetchall(
            conn,
            "SELECT regime, total_ytd_usd, soe_ytd_usd, fie_ytd_usd, poe_ytd_usd, other_ytd_usd "
            "FROM cn_enttype_monthly WHERE month=? AND flow=?",
            (latest, flow),
        )
        if not rows:
            continue

        def _sum_col(rs, idx):
            for r in rs:
                if r[0] == "Ordinary Trade" and r[idx] is None:
                    return None
            non_null = [r[idx] for r in rs if r[idx] is not None]
            return sum(non_null) if non_null else None

        tot = _sum_col(rows, 1)
        soe = _sum_col(rows, 2)
        fie = _sum_col(rows, 3)
        poe = _sum_col(rows, 4)
        overflow = any(x is None for x in (tot, soe, fie, poe))

        prev_y = parse.shift_ym(latest, -12)
        py_rows = _safe_fetchall(
            conn,
            "SELECT regime, total_ytd_usd, soe_ytd_usd, fie_ytd_usd, poe_ytd_usd "
            "FROM cn_enttype_monthly WHERE month=? AND flow=?",
            (prev_y, flow),
        ) if (prev_y not in gaps and latest not in combined and prev_y not in combined) else []

        def _yoy(cur_v, py_idx):
            if cur_v is None or not py_rows:
                return None
            pv = _sum_col(py_rows, py_idx)
            return (100.0 * (cur_v / pv - 1.0)) if (pv and pv > 0) else None

        # 单月差分（含当月占比）
        m_diff = None
        if not overflow:
            if latest.endswith("-01") or latest in combined:
                m_tot, m_soe, m_fie, m_poe = tot, soe, fie, poe
            elif can_diff:
                pm_rows = _safe_fetchall(
                    conn,
                    "SELECT regime, total_ytd_usd, soe_ytd_usd, fie_ytd_usd, poe_ytd_usd "
                    "FROM cn_enttype_monthly WHERE month=? AND flow=?",
                    (prev_m, flow),
                )
                if pm_rows:
                    pt, ps, pf, pp = (_sum_col(pm_rows, i) for i in (1, 2, 3, 4))
                    if None not in (pt, ps, pf, pp) and (tot - pt) > 0:
                        m_tot, m_soe, m_fie, m_poe = tot - pt, soe - ps, fie - pf, poe - pp
                    else:
                        m_tot = m_soe = m_fie = m_poe = None
                else:
                    m_tot = m_soe = m_fie = m_poe = None
            else:
                m_tot = m_soe = m_fie = m_poe = None
            if m_tot and m_tot > 0 and None not in (m_soe, m_fie, m_poe):
                m_diff = {
                    "tot_usd": m_tot, "poe_usd": m_poe, "fie_usd": m_fie, "soe_usd": m_soe,
                    "poe_share": 100.0 * m_poe / m_tot,
                    "fie_share": 100.0 * m_fie / m_tot,
                    "soe_share": 100.0 * m_soe / m_tot,
                }

        out[flow] = {
            "overflow": overflow,
            "tot_ytd": tot, "soe_ytd": soe, "fie_ytd": fie, "poe_ytd": poe,
            "poe_share": (100.0 * poe / tot) if (poe is not None and tot) else None,
            "fie_share": (100.0 * fie / tot) if (fie is not None and tot) else None,
            "soe_share": (100.0 * soe / tot) if (soe is not None and tot) else None,
            "yoy_poe_ytd": _yoy(poe, 4),
            "yoy_fie_ytd": _yoy(fie, 3),
            "yoy_soe_ytd": _yoy(soe, 2),
            "m_diff": m_diff,
        }
    return out


def _compute_anchor_commodities(conn, flow: str, specs: tuple, issues: dict) -> list[dict]:
    """计算固定宏观锚定商品的完整量价、同比/环比、LMDI 归因、分位、春节 1-2 月累计平滑与全史序列。"""
    latest = issues["latest"]
    if not latest:
        return []
    combined, gaps = issues["combined"], issues["gaps"]
    prev_m = parse.shift_ym(latest, -1)
    prev_y = parse.shift_ym(latest, -12)
    valid_mom = latest not in combined and prev_m not in combined and prev_m not in gaps
    valid_yoy = latest not in combined and prev_y not in combined and prev_y not in gaps
    cny_feb_smooth = latest.endswith("-02") and latest not in combined

    all_names = tuple({v for sp in specs for v in sp["variants"]})
    if not all_names:
        return []
    ph = ",".join("?" * len(all_names))
    raw_rows = _safe_fetchall(
        conn,
        f"SELECT month, commodity, unit, qty_m, value_usd, qty_cum, value_cum_usd, yoy_qty, yoy_value "
        f"FROM cn_commodity_monthly WHERE flow=? AND commodity IN ({ph}) ORDER BY month",
        (flow, *all_names),
    )
    by_name: dict[str, dict[str, tuple]] = {}
    for m, cname, unit, qm, val, qc, vc, yq, yv in raw_rows:
        by_name.setdefault(cname, {})[m] = (unit, qm, val, qc, vc, yq, yv)

    results = []
    for sp in specs:
        series: dict[str, dict] = {}
        for vname in sp["variants"]:
            for m, (unit, qm, val, qc, vc, yq, yv) in by_name.get(vname, {}).items():
                if m in series:
                    continue
                nq, dim, _bu = _norm_qty(qm, unit)
                nqc, dim_c, _ = _norm_qty(qc, unit)
                price = (val / nq) if (val is not None and nq and nq > 0) else None
                price_c = (vc / nqc) if (vc is not None and nqc and nqc > 0) else None
                series[m] = {
                    "month": m, "unit": unit, "qty_raw": qm, "norm_qty": nq,
                    "norm_qty_cum": nqc, "dim": dim, "dim_c": dim_c,
                    "val": val, "val_cum": vc, "price": price, "price_cum": price_c,
                    "yoy_qty_off": yq, "yoy_val_off": yv,
                }

        cur = series.get(latest)
        if not cur:
            continue
        py = series.get(prev_y) if valid_yoy else None
        pm = series.get(prev_m) if valid_mom else None

        same_dim_y = bool(py and cur["dim"] and py["dim"] == cur["dim"])
        same_dim_m = bool(pm and cur["dim"] and pm["dim"] == cur["dim"])

        # 2 月春节平滑：优先采用 1-2 月累计同比（若去年 2 月同样有累计且同量纲）
        cny_used = False
        yoy_q = yoy_v = yoy_p = None
        dv_y = dv_yq = dv_yp = None
        if (
            cny_feb_smooth and py and cur["dim_c"] and py["dim_c"] == cur["dim_c"]
            and cur["norm_qty_cum"] and py["norm_qty_cum"]
            and cur["val_cum"] is not None and py["val_cum"]
        ):
            yoy_q = 100.0 * (cur["norm_qty_cum"] / py["norm_qty_cum"] - 1.0)
            yoy_v = 100.0 * (cur["val_cum"] / py["val_cum"] - 1.0)
            if cur["price_cum"] and py["price_cum"]:
                yoy_p = 100.0 * (cur["price_cum"] / py["price_cum"] - 1.0)
            dv_y, dv_yq, dv_yp = _midpoint_decomp(
                cur["val_cum"], cur["norm_qty_cum"], py["val_cum"], py["norm_qty_cum"]
            )
            cny_used = True

        if not cny_used:
            yoy_q = cur["yoy_qty_off"]
            if yoy_q is None and same_dim_y and cur["norm_qty"] and py["norm_qty"]:
                yoy_q = 100.0 * (cur["norm_qty"] / py["norm_qty"] - 1.0)
            yoy_v = cur["yoy_val_off"]
            if yoy_v is None and py and cur["val"] is not None and py["val"]:
                yoy_v = 100.0 * (cur["val"] / py["val"] - 1.0)
            if same_dim_y and cur["price"] and py["price"]:
                yoy_p = 100.0 * (cur["price"] / py["price"] - 1.0)
            elif yoy_v is not None and yoy_q is not None and (100.0 + yoy_q) > 5.0:
                yoy_p = ((100.0 + yoy_v) / (100.0 + yoy_q) - 1.0) * 100.0
            dv_y, dv_yq, dv_yp = (
                _midpoint_decomp(cur["val"], cur["norm_qty"], py["val"], py["norm_qty"])
                if same_dim_y else (None, None, None)
            )

        mom_q = (
            100.0 * (cur["norm_qty"] / pm["norm_qty"] - 1.0)
            if (same_dim_m and cur["norm_qty"] and pm["norm_qty"]) else None
        )
        mom_p = (
            100.0 * (cur["price"] / pm["price"] - 1.0)
            if (same_dim_m and cur["price"] and pm["price"]) else None
        )
        mom_v = (
            100.0 * (cur["val"] / pm["val"] - 1.0)
            if (pm and cur["val"] is not None and pm["val"]) else None
        )
        dv_m, dv_mq, dv_mp = (
            _midpoint_decomp(cur["val"], cur["norm_qty"], pm["val"], pm["norm_qty"])
            if same_dim_m else (None, None, None)
        )

        # 分位：实物量用同月历史分位（去季节性），单价用全史分位（周期位置）
        cur_mm = latest[5:7]
        cur_dim = cur["dim"]
        same_mm_q = [
            rec["norm_qty"] for m, rec in series.items()
            if m != latest and m[5:7] == cur_mm and m not in combined and m not in gaps
            and rec["dim"] == cur_dim and rec["norm_qty"] is not None
        ]
        qty_pct = (
            round(indicators.percentile_of(cur["norm_qty"], same_mm_q))
            if (cur["norm_qty"] is not None and len(same_mm_q) >= 3) else None
        )
        all_hist_p = [
            rec["price"] for m, rec in series.items()
            if m != latest and m not in combined and m not in gaps
            and rec["dim"] == cur_dim and rec["price"] is not None
        ]
        price_pct = (
            round(indicators.percentile_of(cur["price"], all_hist_p))
            if (cur["price"] is not None and len(all_hist_p) >= 6) else None
        )

        q_lbl, q_desc, q_cls = classify_vp_quadrant(flow, yoy_q, yoy_p)
        shk_lbl, shk_cls = price_shock_flag(yoy_p, mom_p)

        chart_pts = []
        if sp.get("chart_slug"):
            for m in sorted(series):
                if m in combined or m in gaps:
                    continue
                rec = series[m]
                if rec["dim"] == cur_dim and rec["norm_qty"] is not None and rec["price"] is not None:
                    chart_pts.append((
                        m,
                        rec["norm_qty"] / sp["qty_div"],
                        rec["price"] * sp["price_mult"],
                    ))

        results.append({
            "key": sp["key"],
            "group": sp["group"],
            "label": sp["label"],
            "price_kind": sp.get("price_kind", "pure"),
            "cny_smoothed": cny_used,
            "qty_disp": (cur["norm_qty"] / sp["qty_div"]) if cur["norm_qty"] is not None else None,
            "qty_unit": sp["qty_unit"],
            "price_disp": (cur["price"] * sp["price_mult"]) if cur["price"] is not None else None,
            "price_unit": sp["price_unit"],
            "val_usd": cur["val"],
            "yoy_qty": yoy_q,
            "yoy_price": yoy_p,
            "yoy_val": yoy_v,
            "mom_qty": mom_q,
            "mom_price": mom_p,
            "mom_val": mom_v,
            "dv_y": dv_y, "dv_yq": dv_yq, "dv_yp": dv_yp,
            "dv_m": dv_m, "dv_mq": dv_mq, "dv_mp": dv_mp,
            "qty_pct": qty_pct,
            "price_pct": price_pct,
            "quad_label": q_lbl,
            "quad_desc": q_desc,
            "quad_cls": q_cls,
            "shock_label": shk_lbl,
            "shock_cls": shk_cls,
            "chart_slug": sp.get("chart_slug"),
            "chart_primary": bool(sp.get("chart_primary")),
            "chart_pts": chart_pts,
            "n_months": len(series),
        })
    return results


def _compute_yoy_increment_share(
    anchors: list[dict], totals: list[dict], latest: str, combined: set, *, flow: str,
) -> dict | None:
    """量价表「占出口/进口同比增量」列与表底汇总行的数据源：各项同比Δ ÷ 总量同比Δ（%）。

    口径与锚定品保持一致：2 月沿用 1-2 月累计平滑（总量取 cum_*_m，未走平滑的锚定品不计份额）；
    上年同月缺失或总量同比Δ不足 SHARE_MIN_TOTAL_DELTA_USD 时返回 None，整列不渲染。
    算力链小计只合计 COMPUTE_CHAIN_KEYS 中有同比Δ 的项。
    """
    if not latest:
        return None
    by_m = {t["month"]: t for t in totals}
    prev_y = parse.shift_ym(latest, -12)
    cur, py = by_m.get(latest), by_m.get(prev_y)
    if not cur or not py:
        return None
    cum_key, key = f"cum_{flow}_m", f"{flow}_m"
    use_cum = (
        latest.endswith("-02") and latest not in combined
        and cur.get(cum_key) is not None and py.get(cum_key) is not None
    )
    cur_v = cur[cum_key] if use_cum else cur.get(key)
    py_v = py[cum_key] if use_cum else py.get(key)
    if cur_v is None or py_v is None:
        return None
    total_delta = (cur_v - py_v) * 1e6      # 百万美元 → 美元
    if abs(total_delta) < SHARE_MIN_TOTAL_DELTA_USD:
        return None

    shares: dict[str, float | None] = {}
    chain = []
    for r in anchors:
        dv = r.get("dv_y")
        if dv is None or bool(r.get("cny_smoothed")) != use_cum:
            shares[r["key"]] = None
            continue
        shares[r["key"]] = 100.0 * dv / total_delta
        if r["key"] in COMPUTE_CHAIN_KEYS:
            chain.append(r)
    chain_vals = [r["val_usd"] for r in chain if r.get("val_usd") is not None]
    return {
        "flow": flow,
        "latest": latest,
        "cum_mode": use_cum,
        "total_usd": cur_v * 1e6,
        "total_delta_usd": total_delta,
        "total_yoy": cur.get(f"yoy_cum_{flow}" if use_cum else f"yoy_{flow}"),
        "shares": shares,
        # 累计口径下锚定品只有当月金额，与小计Δ(累计)不同口径，故不给金额
        "chain_val_usd": (sum(chain_vals) if chain_vals else None) if not use_cum else None,
        "chain_delta_usd": sum(r["dv_y"] for r in chain),
        "chain_n": len(chain),
    }


def _load_value_only_heavyweights(conn, issues: dict) -> list[dict]:
    """加载无数量列的纯金额重磅大类（机电/高新/纺服/塑料/汽配/化工/家具/HS71 黄金等）。"""
    latest = issues["latest"]
    if not latest:
        return []
    combined, gaps = issues["combined"], issues["gaps"]
    prev_m = parse.shift_ym(latest, -1)
    can_mom = latest not in combined and prev_m not in combined and prev_m not in gaps
    months = [latest, prev_m] if can_mom else [latest]
    ph = ",".join("?" * len(months))

    # 预拉 cn_commodity_monthly 与 cn_hs2_monthly
    comm_names = tuple({key for _fl, src, key, _lbl in VALUE_ONLY_ANCHORS if src == "comm"})
    c_map: dict[tuple[str, str, str], tuple] = {}
    if comm_names:
        cph = ",".join("?" * len(comm_names))
        for m, fl, cname, val, yv in _safe_fetchall(
            conn,
            f"SELECT month, flow, commodity, value_usd, yoy_value FROM cn_commodity_monthly "
            f"WHERE month IN ({ph}) AND commodity IN ({cph}) AND value_usd IS NOT NULL",
            (*months, *comm_names),
        ):
            c_map[(fl, cname, m)] = (val, yv)

    hs_codes = tuple({key for _fl, src, key, _lbl in VALUE_ONLY_ANCHORS if src == "hs2"})
    h_map: dict[tuple[str, str, str], tuple] = {}
    if hs_codes:
        hph = ",".join("?" * len(hs_codes))
        for m, hs, eu, iu, ye, yi in _safe_fetchall(
            conn,
            f"SELECT month, hs, exp_usd, imp_usd, yoy_exp, yoy_imp FROM cn_hs2_monthly "
            f"WHERE lvl=2 AND month IN ({ph}) AND hs IN ({hph})",
            (*months, *hs_codes),
        ):
            if eu is not None:
                h_map[("exp", hs, m)] = (eu, ye)
            if iu is not None:
                h_map[("imp", hs, m)] = (iu, yi)

    out = []
    for fl, src, key, label in VALUE_ONLY_ANCHORS:
        mp = c_map if src == "comm" else h_map
        cur = mp.get((fl, key, latest))
        if not cur:
            continue
        val, yoy = cur
        pm = mp.get((fl, key, prev_m)) if can_mom else None
        mom_usd = (val - pm[0]) if (pm and pm[0] is not None) else None
        mom_pct = (100.0 * (val / pm[0] - 1.0)) if (pm and pm[0]) else None
        out.append({
            "flow": fl, "key": key, "label": label,
            "val_usd": val, "yoy_val": yoy,
            "mom_usd": mom_usd, "mom_pct": mom_pct,
        })
    return out


def _dedupe_parent_child(ranked: list[dict], limit: int) -> list[dict]:
    """按 cn_commodity_monthly.parent 去除父子同榜重影（保留排序更靠前或金额更大的一条）。"""
    out = []
    picked_raw = set()
    picked_parents = set()
    for x in ranked:
        raw = x["commodity"]
        par = x.get("parent")
        # 若其父项已在榜，或它是已上榜子项的父项，则跳过防占双名额
        if (par and par in picked_raw) or (raw in picked_parents):
            continue
        out.append(x)
        picked_raw.add(raw)
        if par:
            picked_parents.add(par)
        if len(out) >= limit:
            break
    return out


def _compute_price_shock_radar(conn, flow: str, issues: dict) -> dict:
    """全库扫描 ≥1亿$ 实物商品捕捉巨幅价变黑马（剔除偶发大单/混装计件项 + 父子去重）。"""
    latest = issues["latest"]
    if not latest:
        return {"up": [], "down": [], "mom_jump": []}
    combined, gaps = issues["combined"], issues["gaps"]
    prev_y = parse.shift_ym(latest, -12)
    prev_m = parse.shift_ym(latest, -1)
    valid_yoy = latest not in combined and prev_y not in combined and prev_y not in gaps
    valid_mom = latest not in combined and prev_m not in combined and prev_m not in gaps

    months_q = [latest]
    if valid_yoy:
        months_q.append(prev_y)
    if valid_mom:
        months_q.append(prev_m)
    ph = ",".join("?" * len(months_q))
    rows = _safe_fetchall(
        conn,
        f"SELECT month, commodity, parent, unit, qty_m, value_usd, yoy_qty, yoy_value "
        f"FROM cn_commodity_monthly WHERE flow=? AND month IN ({ph}) "
        f"AND qty_m IS NOT NULL AND qty_m > 0 AND value_usd IS NOT NULL",
        (flow, *months_q),
    )
    by_m: dict[str, dict[str, tuple]] = {m: {} for m in months_q}
    for m, cname, par, unit, qm, val, yq, yv in rows:
        by_m[m][cname] = (par, unit, qm, val, yq, yv)

    cur_map = by_m.get(latest, {})
    py_map = by_m.get(prev_y, {}) if valid_yoy else {}
    pm_map = by_m.get(prev_m, {}) if valid_mom else {}

    items = []
    seen_cn = set()
    for cname, (par, unit, qm, val, yq, yv) in sorted(cur_map.items(), key=lambda kv: -(kv[1][3] or 0)):
        if val < RADAR_MIN_USD or cname in RADAR_LUMPY_EXCLUDE:
            continue
        if unit == "N" and qm < RADAR_MIN_DISCRETE_N:
            continue
        nq, dim, base_u = _norm_qty(qm, unit)
        if not nq:
            continue
        p_cur = val / nq
        cn_name = commodity_cn(cname)
        if cn_name in seen_cn:
            continue

        py = py_map.get(cname)
        pm = pm_map.get(cname)
        p_yoy = None
        dv_y = dv_yq = dv_yp = None
        q_yoy = yq
        if py:
            if not (py[1] == "N" and py[2] < RADAR_MIN_DISCRETE_N):
                pq, pdim, _ = _norm_qty(py[2], py[1])
                if pq and pdim == dim and py[3]:
                    p_yoy = 100.0 * ((p_cur / (py[3] / pq)) - 1.0)
                    dv_y, dv_yq, dv_yp = _midpoint_decomp(val, nq, py[3], pq)
                    if q_yoy is None:
                        q_yoy = 100.0 * (nq / pq - 1.0)
        if p_yoy is None and yv is not None and yq is not None and (100.0 + yq) > 5.0:
            p_yoy = ((100.0 + yv) / (100.0 + yq) - 1.0) * 100.0

        p_mom = None
        q_mom = None
        dv_m = dv_mq = dv_mp = None
        if pm and not (pm[1] == "N" and pm[2] < RADAR_MIN_DISCRETE_N):
            mq, mdim, _ = _norm_qty(pm[2], pm[1])
            if mq and mdim == dim and pm[3]:
                p_mom = 100.0 * ((p_cur / (pm[3] / mq)) - 1.0)
                q_mom = 100.0 * (nq / mq - 1.0)
                dv_m, dv_mq, dv_mp = _midpoint_decomp(val, nq, pm[3], mq)

        if p_yoy is None and p_mom is None:
            continue
        seen_cn.add(cn_name)
        qlbl, qdesc, qcls = classify_vp_quadrant(flow, q_yoy, p_yoy)
        items.append({
            "commodity": cname,
            "parent": par,
            "cn": cn_name,
            "unit": base_u,
            "val_usd": val,
            "yoy_qty": q_yoy,
            "yoy_price": p_yoy,
            "yoy_val": yv,
            "mom_qty": q_mom,
            "mom_price": p_mom,
            "dv_y": dv_y, "dv_yq": dv_yq, "dv_yp": dv_yp,
            "dv_m": dv_m, "dv_mq": dv_mq, "dv_mp": dv_mp,
            "quad_label": qlbl, "quad_desc": qdesc, "quad_cls": qcls,
        })

    up_cand = sorted((x for x in items if x["yoy_price"] is not None and x["yoy_price"] >= 20.0),
                     key=lambda x: -x["yoy_price"])
    dn_cand = sorted((x for x in items if x["yoy_price"] is not None and x["yoy_price"] <= -15.0),
                     key=lambda x: x["yoy_price"])
    mj_cand = sorted(
        (x for x in items
         if x["mom_price"] is not None and abs(x["mom_price"]) >= 15.0 and x["val_usd"] >= RADAR_MOM_MIN_USD),
        key=lambda x: -abs(x["mom_price"]),
    )
    return {
        "up": _dedupe_parent_child(up_cand, 6),
        "down": _dedupe_parent_child(dn_cand, 6),
        "mom_jump": _dedupe_parent_child(mj_cand, 6),
    }


def _load_hs2_series(conn, flow: str) -> tuple[dict, dict, dict]:
    """加载 HS2 两位章月度序列 -> (series_by_hs, tot_by_month, raw_names)。"""
    col = "exp_usd" if flow == "exp" else "imp_usd"
    series: dict[str, dict[str, float]] = {}
    tot: dict[str, float] = {}
    names: dict[str, str] = {}
    for m, hs, nm, val in _safe_fetchall(
        conn,
        f"SELECT month, hs, name, {col} FROM cn_hs2_monthly "
        f"WHERE lvl=2 AND {col} IS NOT NULL ORDER BY month",
    ):
        series.setdefault(hs, {})[m] = val
        tot[m] = tot.get(m, 0.0) + val
        if nm:
            names[hs] = nm
    return series, tot, names


def _load_partner_series(conn, flow: str) -> tuple[dict, dict]:
    """加载国别(kind='country')月度序列 -> (series_by_partner, tot_by_month)。"""
    col = "exp_usd" if flow == "exp" else "imp_usd"
    series: dict[str, dict[str, float]] = {}
    tot: dict[str, float] = {}
    for m, partner, val in _safe_fetchall(
        conn,
        f"SELECT month, partner, {col} FROM cn_partner_monthly "
        f"WHERE kind='country' AND {col} IS NOT NULL ORDER BY month",
    ):
        series.setdefault(partner, {})[m] = val
        tot[m] = tot.get(m, 0.0) + val
    return series, tot


def _load_top_breakdown(conn, flow: str, latest: str, issues: dict, *,
                        by: str, key: str, top_n: int = 3) -> list[dict]:
    """为环比贡献第一的 HS 章拆主要伙伴，或为贡献第一伙伴拆主要 HS 章。"""
    if not latest or not key:
        return []
    prev_m = parse.shift_ym(latest, -1)
    can_mom = latest not in issues["combined"] and prev_m not in issues["combined"] and prev_m not in issues["gaps"]
    months = [latest, prev_m] if can_mom else [latest]
    ph = ",".join("?" * len(months))
    if by == "hs":
        rows = _safe_fetchall(
            conn,
            f"SELECT partner, month, value_usd FROM cn_partner_hs_monthly "
            f"WHERE flow=? AND hs=? AND month IN ({ph}) AND value_usd IS NOT NULL",
            (flow, key, *months),
        )
        label_fn = partner_cn
    else:
        rows = _safe_fetchall(
            conn,
            f"SELECT hs, month, value_usd FROM cn_partner_hs_monthly "
            f"WHERE flow=? AND partner=? AND hs != 'TOTAL' AND month IN ({ph}) AND value_usd IS NOT NULL",
            (flow, key, *months),
        )
        label_fn = hs2_cn

    mp: dict[str, dict[str, float]] = {}
    for k, m, v in rows:
        mp.setdefault(k, {})[m] = v

    out = []
    for k, mv in mp.items():
        cv = mv.get(latest)
        pv = mv.get(prev_m) if can_mom else None
        if cv is None:
            continue
        dm = (cv - pv) if pv is not None else None
        out.append({"key": k, "label": label_fn(k), "cur_usd": cv, "mom_usd": dm})
    if can_mom and any(x["mom_usd"] is not None for x in out):
        out.sort(key=lambda x: -(abs(x["mom_usd"]) if x["mom_usd"] is not None else -1))
    else:
        out.sort(key=lambda x: -x["cur_usd"])
    return out[:top_n]


def _load_blocs_and_partners(conn, issues: dict) -> dict:
    """加载核心外需版图（三大极/大洲/贸易集团/前15伙伴，含双边顺逆差与拉美/非洲新兴曲线）。"""
    latest = issues["latest"]
    if not latest:
        return {"chart_series": {}, "emerging_series": {}, "blocs": [], "continents": [], "top_countries": []}
    combined, gaps = issues["combined"], issues["gaps"]

    def _exp_pts(p_name: str, p_kind: str) -> list[tuple[str, float]]:
        return [
            (m, v / 1e8)
            for m, v in _safe_fetchall(
                conn,
                "SELECT month, exp_usd FROM cn_partner_monthly "
                "WHERE kind=? AND partner=? AND exp_usd IS NOT NULL ORDER BY month",
                (p_kind, p_name),
            )
            if m not in combined and m not in gaps
        ]

    # 主图：东盟 / 欧盟 / 美国 / 拉美 / 非洲（含新兴市场两极！）
    chart_series: dict[str, list[tuple[str, float]]] = {}
    for p_name, p_kind, cn_lbl in (
        ("ASEAN", "aggregate", "东盟"),
        ("EU", "aggregate", "欧盟"),
        ("United States", "country", "美国"),
        ("Latin America", "group", "拉丁美洲"),
        ("Africa", "group", "非洲"),
    ):
        pts = _exp_pts(p_name, p_kind)
        if pts:
            chart_series[cn_lbl] = pts

    # 亚太重点单国图：越南 / 日本 / 韩国 / 印度 / 墨西哥
    emerging_series: dict[str, list[tuple[str, float]]] = {}
    for p_name, p_kind, cn_lbl in (
        ("Viet Nam", "country", "越南"),
        ("Republic of Korea", "country", "韩国"),
        ("Japan", "country", "日本"),
        ("India", "country", "印度"),
        ("Mexico", "country", "墨西哥"),
    ):
        pts = _exp_pts(p_name, p_kind)
        if pts:
            emerging_series[cn_lbl] = pts

    tot_row = _safe_fetchone(
        conn,
        "SELECT SUM(exp_usd), SUM(imp_usd) FROM cn_hs2_monthly WHERE month=? AND lvl=2",
        (latest,),
    )
    if not tot_row or not tot_row[0]:
        tot_row = _safe_fetchone(
            conn,
            "SELECT SUM(exp_usd), SUM(imp_usd) FROM cn_partner_monthly WHERE month=? AND kind='country'",
            (latest,),
        )
    tot_e, tot_i = (tot_row[0] or 0.0, tot_row[1] or 0.0) if tot_row else (0.0, 0.0)

    def _pack_rows(kind_sql: str, limit_sql: str = "") -> list[dict]:
        res = []
        for p, eu, iu, ye, yi in _safe_fetchall(
            conn,
            f"SELECT partner, exp_usd, imp_usd, yoy_exp, yoy_imp FROM cn_partner_monthly "
            f"WHERE month=? AND kind=? ORDER BY exp_usd DESC{limit_sql}",
            (latest, kind_sql),
        ):
            bal = (eu - iu) if (eu is not None and iu is not None) else None
            res.append({
                "partner": p, "cn": partner_cn(p),
                "exp_usd": eu, "imp_usd": iu, "bal_usd": bal,
                "exp_share": (100.0 * eu / tot_e) if (eu is not None and tot_e) else None,
                "imp_share": (100.0 * iu / tot_i) if (iu is not None and tot_i) else None,
                "yoy_exp": ye, "yoy_imp": yi,
            })
        return res

    return {
        "chart_series": chart_series,
        "emerging_series": emerging_series,
        "blocs": _pack_rows("aggregate"),
        "continents": _pack_rows("group"),
        "top_countries": _pack_rows("country", " LIMIT 15"),
    }


def _load_partner_hs_extremes(conn, flow: str, issues: dict, *, n_down: int = 6, n_up: int = 5) -> dict:
    """伙伴 × HS2 分市场崩塌与异常激增榜（剔除 HS88/HS89 偶发大单；优先近 3 月滚动同比，辅以当月同比）。"""
    latest = issues["latest"]
    if not latest:
        return {"mode": "none", "window_months": [], "down": [], "up": []}
    combined, gaps = issues["combined"], issues["gaps"]
    valid_set = {m for m in issues["months"] if m not in combined and m not in gaps}

    # 尝试构造连续 3 个月滚动窗（本期 3 月与去年同期 3 月均须在 valid_set 内）
    cur3 = [parse.shift_ym(latest, -k) for k in (2, 1, 0)]
    prev3 = [parse.shift_ym(m, -12) for m in cur3]
    use_3m = all(m in valid_set for m in cur3 + prev3)

    if use_3m:
        cur_ms, prev_ms = cur3, prev3
        min_prev = COLLAPSE_MIN_PREV_3M
        mode = "3m"
    else:
        prev1 = parse.shift_ym(latest, -12)
        if latest in combined or prev1 in combined or prev1 in gaps:
            return {"mode": "none", "window_months": [], "down": [], "up": []}
        cur_ms, prev_ms = [latest], [prev1]
        min_prev = COLLAPSE_MIN_PREV_1M
        mode = "1m"

    all_ms = cur_ms + prev_ms
    ph_all = ",".join("?" * len(all_ms))
    ph_cur = ",".join("?" * len(cur_ms))
    ph_prev = ",".join("?" * len(prev_ms))

    # 该 HS 章同期总额（用于计算同口径章总额 3M/1M 同比对照）
    hs_col = "exp_usd" if flow == "exp" else "imp_usd"
    hs_tot_yoy = {}
    for hs, cv_h, pv_h in _safe_fetchall(
        conn,
        f"SELECT hs, "
        f"SUM(CASE WHEN month IN ({ph_cur}) THEN {hs_col} ELSE 0 END), "
        f"SUM(CASE WHEN month IN ({ph_prev}) THEN {hs_col} ELSE 0 END) "
        f"FROM cn_hs2_monthly WHERE lvl=2 AND month IN ({ph_all}) AND {hs_col} IS NOT NULL "
        f"GROUP BY hs",
        (*cur_ms, *prev_ms, *all_ms),
    ):
        if pv_h and pv_h > 0:
            hs_tot_yoy[hs] = 100.0 * (cv_h - pv_h) / pv_h

    prev_latest = parse.shift_ym(latest, -12)
    rows = _safe_fetchall(
        conn,
        f"SELECT partner, hs, "
        f"SUM(CASE WHEN month IN ({ph_cur}) THEN value_usd ELSE 0 END) AS cur_w, "
        f"SUM(CASE WHEN month IN ({ph_prev}) THEN value_usd ELSE 0 END) AS prev_w, "
        f"SUM(CASE WHEN month=? THEN value_usd END) AS cur_1m, "
        f"SUM(CASE WHEN month=? THEN value_usd END) AS prev_1m "
        f"FROM cn_partner_hs_monthly "
        f"WHERE flow=? AND month IN ({ph_all}) AND hs != 'TOTAL' AND value_usd IS NOT NULL "
        f"GROUP BY partner, hs "
        f"HAVING prev_w >= ? AND cur_w > 0",
        (*cur_ms, *prev_ms, latest, prev_latest, flow, *all_ms, min_prev),
    )

    recs = []
    for p, hs, cw, pw, c1, p1 in rows:
        if hs in COLLAPSE_LUMPY_HS:
            continue
        yoy_w = 100.0 * (cw - pw) / pw
        yoy_1m = (100.0 * (c1 - p1) / p1) if (c1 is not None and p1 and p1 > 0) else None
        recs.append({
            "partner": p, "partner_cn": partner_cn(p),
            "hs": hs, "hs_cn": hs2_cn(hs),
            "cur_usd": cw, "prev_usd": pw,
            "delta_usd": cw - pw,
            "yoy": yoy_w,
            "yoy_1m": yoy_1m,
            "cur_1m_usd": c1,
            "hs_total_yoy": hs_tot_yoy.get(hs),
        })

    def _cap_per_hs(sorted_list, limit, max_per_hs=2):
        picked, cnt = [], {}
        for r in sorted_list:
            if cnt.get(r["hs"], 0) >= max_per_hs:
                continue
            picked.append(r)
            cnt[r["hs"]] = cnt.get(r["hs"], 0) + 1
            if len(picked) >= limit:
                break
        return picked

    downs = _cap_per_hs(sorted((r for r in recs if r["yoy"] <= -15.0), key=lambda r: r["yoy"]), n_down)
    ups = _cap_per_hs(sorted((r for r in recs if r["yoy"] >= 35.0), key=lambda r: -r["yoy"]), n_up)
    return {"mode": mode, "window_months": cur_ms, "down": downs, "up": ups}


def _load_cross_source_checks(conn, issues: dict, imp_anchors: list[dict], totals: list[dict]) -> dict:
    """跨源物理互验：美豆(§五)、原油STEO(§九)、东亚双边镜像(§八)、TradeNow/中国港口物量(§二/§三)。"""
    latest = issues["latest"]
    if not latest:
        return {}
    by_key = {x["key"]: x for x in imp_anchors}
    out = {}

    # 1. 大豆：海关总进口 vs 美国 FGIS/ESR
    soya = by_key.get("imp_soya")
    if soya:
        fg_rows = _safe_fetchall(
            conn,
            "SELECT SUM(tons) FROM fgis_weekly WHERE grain='SOYBEANS' "
            "AND destination LIKE 'CHINA%' AND substr(week_end, 1, 7)=?",
            (latest,),
        )
        us_fgis_wt = (fg_rows[0][0] / 1e4) if (fg_rows and fg_rows[0][0]) else None
        esr_rows = _safe_fetchall(
            conn,
            "SELECT SUM(net_sales) FROM esr_weekly WHERE commodity_code=801 "
            "AND country_code=5700 AND substr(week_end, 1, 7)=?",
            (latest,),
        )
        us_esr_wt = (esr_rows[0][0] / 1e4) if (esr_rows and esr_rows[0][0] is not None) else None
        out["soybeans"] = {
            "month": latest,
            "cn_total_imp_wt": soya["qty_disp"],
            "cn_yoy_qty": soya["yoy_qty"],
            "cn_price_usd_t": soya["price_disp"],
            "cn_yoy_price": soya["yoy_price"],
            "us_fgis_wt": us_fgis_wt,
            "us_esr_net_wt": us_esr_wt,
            "us_share_pct": (
                100.0 * us_fgis_wt / soya["qty_disp"]
                if (us_fgis_wt is not None and soya["qty_disp"]) else None
            ),
        }

    # 2. 原油：海关清关量(换算百万桶/日) vs EIA STEO PATC_CH（若表存在）
    crude = by_key.get("imp_crude")
    if crude and crude["qty_disp"] is not None:
        days = _days_in_month(latest)
        imp_mbd = crude["qty_disp"] * 0.0733 / days
        steo_row = _safe_fetchone(
            conn,
            "SELECT value FROM eia_steo WHERE series_id='PATC_CH' AND period=?",
            (latest,),
        )
        steo_mbd = float(steo_row[0]) if (steo_row and steo_row[0] is not None) else None
        out["crude"] = {
            "month": latest,
            "cn_imp_wt": crude["qty_disp"],
            "cn_imp_mbd": imp_mbd,
            "cn_yoy_qty": crude["yoy_qty"],
            "cn_price_usd_t": crude["price_disp"],
            "cn_price_usd_bbl": (crude["price_disp"] / 7.33) if crude["price_disp"] else None,
            "cn_yoy_price": crude["yoy_price"],
            "steo_patc_ch_mbd": steo_mbd,
        }

    # 3. 东亚双边镜像贸易差（台湾 / 越南）
    mirrors = []
    for code, cn_p, label in (
        ("TW", "Taiwan, China", "台湾"),
        ("VN", "Viet Nam", "越南"),
    ):
        pm = _safe_fetchone(
            conn,
            "SELECT exp_to_chn, imp_from_chn FROM partner_monthly WHERE country=? AND date=?",
            (code, latest),
        )
        cn_r = _safe_fetchone(
            conn,
            "SELECT imp_usd, exp_usd FROM cn_partner_monthly WHERE partner=? AND month=?",
            (cn_p, latest),
        )
        if not pm or not cn_r:
            continue
        p_exp_to_cn, p_imp_fr_cn = pm[0], pm[1]
        cn_imp_fr_p = (cn_r[0] / 1e6) if cn_r[0] is not None else None
        cn_exp_to_p = (cn_r[1] / 1e6) if cn_r[1] is not None else None
        hist_imp_r, hist_exp_r = [], []
        for _hm, pe, pi, ci, ce in _safe_fetchall(
            conn,
            "SELECT p.date, p.exp_to_chn, p.imp_from_chn, c.imp_usd/1e6, c.exp_usd/1e6 "
            "FROM partner_monthly p JOIN cn_partner_monthly c "
            "ON c.month=p.date AND c.partner=? WHERE p.country=? AND p.date < ? "
            "ORDER BY p.date DESC LIMIT 12",
            (cn_p, code, latest),
        ):
            if pe and ci:
                hist_imp_r.append(ci / pe)
            if pi and ce:
                hist_exp_r.append(ce / pi)

        mirrors.append({
            "code": code, "label": label, "month": latest,
            "partner_exp_to_cn_eok": (p_exp_to_cn / 100.0) if p_exp_to_cn is not None else None,
            "cn_imp_from_partner_eok": (cn_imp_fr_p / 100.0) if cn_imp_fr_p is not None else None,
            "imp_ratio": (cn_imp_fr_p / p_exp_to_cn) if (cn_imp_fr_p and p_exp_to_cn) else None,
            "imp_ratio_med": statistics.median(hist_imp_r) if len(hist_imp_r) >= 3 else None,
            "partner_imp_from_cn_eok": (p_imp_fr_cn / 100.0) if p_imp_fr_cn is not None else None,
            "cn_exp_to_partner_eok": (cn_exp_to_p / 100.0) if cn_exp_to_p is not None else None,
            "exp_ratio": (cn_exp_to_p / p_imp_fr_cn) if (cn_exp_to_p and p_imp_fr_cn) else None,
            "exp_ratio_med": statistics.median(hist_exp_r) if len(hist_exp_r) >= 3 else None,
        })
    if mirrors:
        out["eastasia_mirrors"] = mirrors

    # 4. 海运物理物量对照（联动 §三 IMF TradeNow CHN 同月集装箱/干散货吨数 vs 海关金额同比）
    prev_y = parse.shift_ym(latest, -12)
    tn_map = {}
    for sid, d, val in _safe_fetchall(
        conn,
        "SELECT series_id, date, value FROM wto_monthly "
        "WHERE series_id IN ('TN_EXP_BOX_CHN','TN_IMP_BOX_CHN','TN_IMP_DRY_CHN') "
        "AND date IN (?, ?) AND value IS NOT NULL",
        (latest, prev_y),
    ):
        tn_map.setdefault(sid, {})[d] = float(val)
    if tn_map:
        def _tn_stat(sid):
            mp = tn_map.get(sid) or {}
            cv, pv = mp.get(latest), mp.get(prev_y)
            if cv is None:
                return None
            return {
                "wt": round(cv / 1e4, 1),
                "yoy": round(100.0 * (cv / pv - 1.0), 1) if (pv and pv > 0) else None,
            }

        t_cur = next((t for t in reversed(totals) if t["month"] == latest), None)
        tn_box = {
            "month": latest,
            "exp_box": _tn_stat("TN_EXP_BOX_CHN"),
            "imp_box": _tn_stat("TN_IMP_BOX_CHN"),
            "imp_dry": _tn_stat("TN_IMP_DRY_CHN"),
            "cn_yoy_exp": t_cur.get("yoy_exp") if t_cur else None,
            "cn_yoy_imp": t_cur.get("yoy_imp") if t_cur else None,
        }
        if any(tn_box[k] is not None for k in ("exp_box", "imp_box", "imp_dry")):
            out["tradenow_physical"] = tn_box

    return out


def _load_background_folds(conn, issues: dict) -> dict:
    """加载折叠区 & Agent Research 高维后台侧写（省区 Top12、商品×监管方式、年度长史）。"""
    latest = issues["latest"]
    if not latest:
        return {"provinces": [], "commodity_regime": [], "annual": []}

    tot_loc = _safe_fetchone(
        conn,
        "SELECT SUM(exp_usd), SUM(imp_usd) FROM cn_location_monthly "
        "WHERE month=? AND basis='importer' AND parent IS NULL",
        (latest,),
    )
    le_tot, li_tot = (tot_loc[0] or 0.0, tot_loc[1] or 0.0) if tot_loc else (0.0, 0.0)
    provinces = []
    for reg, eu, ye, iu, yi in _safe_fetchall(
        conn,
        "SELECT region, exp_usd, yoy_exp, imp_usd, yoy_imp FROM cn_location_monthly "
        "WHERE month=? AND basis='importer' AND parent IS NULL "
        "ORDER BY COALESCE(exp_usd, 0) + COALESCE(imp_usd, 0) DESC LIMIT 12",
        (latest,),
    ):
        provinces.append({
            "region": reg, "cn": province_cn(reg),
            "exp_usd": eu, "yoy_exp": ye,
            "exp_share": (100.0 * eu / le_tot) if (eu is not None and le_tot) else None,
            "imp_usd": iu, "yoy_imp": yi,
            "imp_share": (100.0 * iu / li_tot) if (iu is not None and li_tot) else None,
        })

    cr_rows = _safe_fetchall(
        conn,
        "SELECT flow, commodity, "
        "SUM(CASE WHEN regime='ordinary' THEN value_ytd_usd ELSE 0 END), "
        "SUM(CASE WHEN regime='processing' THEN value_ytd_usd ELSE 0 END), "
        "SUM(CASE WHEN regime='bonded' THEN value_ytd_usd ELSE 0 END), "
        "SUM(value_ytd_usd) AS tot "
        "FROM cn_commodity_regime_monthly WHERE month=? AND value_ytd_usd IS NOT NULL "
        "GROUP BY flow, commodity ORDER BY tot DESC LIMIT 16",
        (latest,),
    )
    comm_reg = []
    for fl, cname, ord_v, proc_v, bnd_v, tot_v in cr_rows:
        if not tot_v:
            continue
        comm_reg.append({
            "flow": fl,
            "commodity": cname,
            "cn": commodity_cn(cname),
            "tot_ytd_usd": tot_v,
            "ordinary_pct": 100.0 * ord_v / tot_v,
            "processing_pct": 100.0 * proc_v / tot_v,
            "bonded_pct": 100.0 * bnd_v / tot_v,
        })

    annual = [
        {"year": r[0], "exp_m": r[1], "imp_m": r[2], "bal_m": r[3],
         "yoy_exp": r[4], "yoy_imp": r[5], "release": r[6]}
        for r in _safe_fetchall(
            conn,
            "SELECT year, exp_m, imp_m, bal_m, yoy_exp, yoy_imp, release "
            "FROM cn_annual ORDER BY year DESC LIMIT 10",
        )
    ]
    return {"provinces": provinces, "commodity_regime": comm_reg, "annual": annual}


def load_china_snapshot(conn) -> dict:
    """一次性加载中国海关板块全部事实与结构化指标（空库/缺表安全返回 has_data=False）。"""
    issues = _load_issues(conn)
    totals = _load_totals(conn)
    if not issues["latest"] and not totals:
        return {"has_data": False}

    if not issues["latest"] and totals:
        issues["latest"] = totals[-1]["month"]
        issues["first"] = totals[0]["month"]
        issues["months"] = [t["month"] for t in totals]

    latest = issues["latest"]
    imp_anchors = _compute_anchor_commodities(conn, "imp", ANCHOR_IMPORT, issues)
    exp_anchors = _compute_anchor_commodities(conn, "exp", ANCHOR_EXPORT, issues)

    hs2_exp_s, hs2_exp_t, hs2_exp_n = _load_hs2_series(conn, "exp")
    hs2_imp_s, hs2_imp_t, hs2_imp_n = _load_hs2_series(conn, "imp")
    prt_exp_s, prt_exp_t = _load_partner_series(conn, "exp")
    prt_imp_s, prt_imp_t = _load_partner_series(conn, "imp")

    return {
        "has_data": True,
        "latest": latest,
        "first": issues["first"],
        "issues": issues,
        "totals": totals,
        "sitc_l1": _load_sitc_l1(conn, latest),
        "regime": _load_regime_snapshot(conn, latest, issues["combined"], issues["gaps"]),
        "enttype": _load_enttype_snapshot(conn, latest, issues["combined"], issues["gaps"]),
        "imp_anchors": imp_anchors,
        "exp_anchors": exp_anchors,
        "exp_yoy_share": _compute_yoy_increment_share(
            exp_anchors, totals, latest, issues["combined"], flow="exp",
        ),
        "value_only": _load_value_only_heavyweights(conn, issues),
        "imp_radar": _compute_price_shock_radar(conn, "imp", issues),
        "exp_radar": _compute_price_shock_radar(conn, "exp", issues),
        "hs2_exp": (hs2_exp_s, hs2_exp_t, hs2_exp_n),
        "hs2_imp": (hs2_imp_s, hs2_imp_t, hs2_imp_n),
        "partner_exp": (prt_exp_s, prt_exp_t),
        "partner_imp": (prt_imp_s, prt_imp_t),
        "blocs": _load_blocs_and_partners(conn, issues),
        "collapse_exp": _load_partner_hs_extremes(conn, "exp", issues),
        "collapse_imp": _load_partner_hs_extremes(conn, "imp", issues),
        "cross": _load_cross_source_checks(conn, issues, imp_anchors, totals),
        "folds": _load_background_folds(conn, issues),
        "conn": conn,
    }


def _round_opt(v, n=1):
    return round(v, n) if v is not None else None


def build_research_meta(snap: dict) -> dict | None:
    """提炼零 HTML、机器可读的 china_customs 结构化摘要写入 summary.json（供 Agent Research 直接消费）。"""
    if not snap.get("has_data"):
        return None
    latest = snap["latest"]
    t_latest = next((t for t in reversed(snap["totals"]) if t["month"] == latest), None)
    if not t_latest and snap["totals"]:
        t_latest = snap["totals"][-1]

    def _proj_anchor(rows, share=None):
        """share 给定时（出口侧）附上各项同比Δ占出口总量同比Δ的份额（%），口径不一致者为 None。"""
        out = []
        for r in rows:
            d = {
                "key": r["key"], "group": r["group"], "label": r["label"],
                "price_kind": r["price_kind"],
                "cny_smoothed": r["cny_smoothed"],
                "qty": _round_opt(r["qty_disp"], 1), "qty_unit": r["qty_unit"],
                "price": _round_opt(r["price_disp"], 2), "price_unit": r["price_unit"],
                "val_eok": _round_opt((r["val_usd"] / 1e8) if r["val_usd"] is not None else None, 2),
                "yoy_qty": _round_opt(r["yoy_qty"], 1),
                "yoy_price": _round_opt(r["yoy_price"], 1),
                "yoy_val": _round_opt(r["yoy_val"], 1),
                "mom_qty": _round_opt(r["mom_qty"], 1),
                "mom_price": _round_opt(r["mom_price"], 1),
                "yoy_delta_eok": _round_opt((r["dv_y"] / 1e8) if r["dv_y"] is not None else None, 2),
                "yoy_qty_contrib_eok": _round_opt((r["dv_yq"] / 1e8) if r["dv_yq"] is not None else None, 2),
                "yoy_price_contrib_eok": _round_opt((r["dv_yp"] / 1e8) if r["dv_yp"] is not None else None, 2),
                "qty_pct": r["qty_pct"],
                "price_pct": r["price_pct"],
                "quadrant": r["quad_label"],
                "price_shock": r["shock_label"] or None,
            }
            if share is not None:
                d["yoy_share_of_total"] = _round_opt(share["shares"].get(r["key"]), 1)
            out.append(d)
        return out

    def _proj_yoy_share(sh):
        """出口总量同比增量与算力链小计（量价表表底两行汇总的零 HTML 投影）。"""
        if not sh:
            return None
        return {
            "mode": "cum_2m" if sh["cum_mode"] else "month",
            "total_eok": _round_opt(sh["total_usd"] / 1e8, 1),
            "total_yoy": _round_opt(sh["total_yoy"], 1),
            "total_delta_eok": _round_opt(sh["total_delta_usd"] / 1e8, 1),
            "compute_chain_keys": list(COMPUTE_CHAIN_KEYS),
            "compute_chain_val_eok": (
                _round_opt(sh["chain_val_usd"] / 1e8, 1) if sh["chain_val_usd"] is not None else None
            ),
            "compute_chain_delta_eok": _round_opt(sh["chain_delta_usd"] / 1e8, 1),
            "compute_chain_share": (
                _round_opt(100.0 * sh["chain_delta_usd"] / sh["total_delta_usd"], 1) if sh["chain_n"] else None
            ),
        }

    def _proj_radar(rad):
        def _slim(lst):
            return [
                {
                    "commodity": x["commodity"], "cn": x["cn"],
                    "val_eok": _round_opt(x["val_usd"] / 1e8, 2),
                    "yoy_qty": _round_opt(x["yoy_qty"], 1),
                    "yoy_price": _round_opt(x["yoy_price"], 1),
                    "mom_price": _round_opt(x["mom_price"], 1),
                    "quadrant": x["quad_label"],
                }
                for x in lst
            ]
        return {"up": _slim(rad["up"]), "down": _slim(rad["down"]), "mom_jump": _slim(rad["mom_jump"])}

    def _proj_collapse(col):
        def _slim(lst):
            return [
                {
                    "partner": x["partner"], "partner_cn": x["partner_cn"],
                    "hs": x["hs"], "hs_cn": x["hs_cn"],
                    "cur_eok": _round_opt(x["cur_usd"] / 1e8, 2),
                    "delta_eok": _round_opt(x["delta_usd"] / 1e8, 2),
                    "yoy": _round_opt(x["yoy"], 1),
                    "yoy_1m": _round_opt(x["yoy_1m"], 1),
                    "hs_total_yoy": _round_opt(x["hs_total_yoy"], 1),
                }
                for x in lst
            ]
        return {
            "mode": col["mode"],
            "window_months": col["window_months"],
            "down": _slim(col["down"]),
            "up": _slim(col["up"]),
        }

    def _proj_partners(rows):
        return [
            {
                "partner": p["partner"], "cn": p["cn"],
                "exp_eok": _round_opt(p["exp_usd"] / 1e8, 1) if p["exp_usd"] is not None else None,
                "exp_share": _round_opt(p["exp_share"], 1),
                "yoy_exp": _round_opt(p["yoy_exp"], 1),
                "imp_eok": _round_opt(p["imp_usd"] / 1e8, 1) if p["imp_usd"] is not None else None,
                "imp_share": _round_opt(p["imp_share"], 1),
                "yoy_imp": _round_opt(p["yoy_imp"], 1),
                "bal_eok": _round_opt(p["bal_usd"] / 1e8, 1) if p["bal_usd"] is not None else None,
            }
            for p in rows
        ]

    issues = snap["issues"]
    meta = {
        "latest_month": latest,
        "first_month": snap["first"],
        "issue_count": len(issues["issues"]),
        "combined_months": sorted(issues["combined"]),
        "gap_months": sorted(issues["gaps"]),
        "totals": {
            "month": t_latest["month"],
            "exp_eok": _round_opt(t_latest["exp_m"] / 100.0, 1) if t_latest["exp_m"] is not None else None,
            "imp_eok": _round_opt(t_latest["imp_m"] / 100.0, 1) if t_latest["imp_m"] is not None else None,
            "bal_eok": _round_opt(t_latest["bal_m"] / 100.0, 1) if t_latest["bal_m"] is not None else None,
            "yoy_exp": _round_opt(t_latest["yoy_exp"], 1),
            "yoy_imp": _round_opt(t_latest["yoy_imp"], 1),
            "mom_exp": _round_opt(t_latest["mom_exp"], 1),
            "mom_imp": _round_opt(t_latest["mom_imp"], 1),
        } if t_latest else None,
        "sitc_l1": {
            k: {
                "exp_eok": _round_opt(v["exp_usd"] / 1e8, 1) if v["exp_usd"] is not None else None,
                "imp_eok": _round_opt(v["imp_usd"] / 1e8, 1) if v["imp_usd"] is not None else None,
                "bal_eok": _round_opt(v["bal_usd"] / 1e8, 1) if v["bal_usd"] is not None else None,
                "exp_share": _round_opt(v["exp_share"], 1),
                "imp_share": _round_opt(v["imp_share"], 1),
                "yoy_exp": _round_opt(v["yoy_exp"], 1),
                "yoy_imp": _round_opt(v["yoy_imp"], 1),
            }
            for k, v in (snap.get("sitc_l1") or {}).items()
        },
        "regime_summary": {
            k: _round_opt(v / 1e8 if k.endswith("_usd") else v, 2)
            for k, v in (snap["regime"].get("summary") or {}).items()
            if v is not None
        },
        "enttype_summary": {
            fl: {
                "overflow": d["overflow"],
                "poe_share": _round_opt(d["poe_share"], 1),
                "fie_share": _round_opt(d["fie_share"], 1),
                "soe_share": _round_opt(d["soe_share"], 1),
                "yoy_poe_ytd": _round_opt(d["yoy_poe_ytd"], 1),
                "yoy_fie_ytd": _round_opt(d["yoy_fie_ytd"], 1),
                "yoy_soe_ytd": _round_opt(d["yoy_soe_ytd"], 1),
                "m_diff_shares": (
                    {
                        "poe": _round_opt(d["m_diff"]["poe_share"], 1),
                        "fie": _round_opt(d["m_diff"]["fie_share"], 1),
                        "soe": _round_opt(d["m_diff"]["soe_share"], 1),
                    }
                    if d.get("m_diff") else None
                ),
            }
            for fl, d in snap["enttype"].items()
        },
        "import_volume_price": _proj_anchor(snap["imp_anchors"]),
        "export_volume_price": _proj_anchor(snap["exp_anchors"], snap.get("exp_yoy_share")),
        "export_yoy_increment": _proj_yoy_share(snap.get("exp_yoy_share")),
        "value_only_heavyweights": [
            {
                "flow": x["flow"], "key": x["key"], "label": x["label"],
                "val_eok": _round_opt(x["val_usd"] / 1e8, 1),
                "yoy_val": _round_opt(x["yoy_val"], 1),
                "mom_eok": _round_opt((x["mom_usd"] / 1e8) if x["mom_usd"] is not None else None, 1),
                "mom_pct": _round_opt(x["mom_pct"], 1),
            }
            for x in (snap.get("value_only") or [])
        ],
        "price_shock_radar": {
            "imp": _proj_radar(snap["imp_radar"]),
            "exp": _proj_radar(snap["exp_radar"]),
        },
        "blocs": _proj_partners(snap["blocs"]["blocs"]),
        "continents": _proj_partners(snap["blocs"]["continents"]),
        "top_partners": _proj_partners(snap["blocs"]["top_countries"]),
        "partner_hs_extremes": {
            "exp": _proj_collapse(snap["collapse_exp"]),
            "imp": _proj_collapse(snap["collapse_imp"]),
        },
        "cross_source": snap["cross"],
        "top_provinces": [
            {
                "region": p["region"], "cn": p["cn"],
                "exp_eok": _round_opt(p["exp_usd"] / 1e8, 1) if p["exp_usd"] is not None else None,
                "exp_share": _round_opt(p["exp_share"], 1),
                "yoy_exp": _round_opt(p["yoy_exp"], 1),
                "imp_eok": _round_opt(p["imp_usd"] / 1e8, 1) if p["imp_usd"] is not None else None,
                "imp_share": _round_opt(p["imp_share"], 1),
                "yoy_imp": _round_opt(p["yoy_imp"], 1),
            }
            for p in snap["folds"]["provinces"]
        ],
        "commodity_regime_top": [
            {
                "flow": x["flow"], "commodity": x["commodity"], "cn": x["cn"],
                "tot_ytd_eok": _round_opt(x["tot_ytd_usd"] / 1e8, 1),
                "ordinary_pct": _round_opt(x["ordinary_pct"], 1),
                "processing_pct": _round_opt(x["processing_pct"], 1),
                "bonded_pct": _round_opt(x["bonded_pct"], 1),
            }
            for x in snap["folds"]["commodity_regime"]
        ],
    }
    return meta
