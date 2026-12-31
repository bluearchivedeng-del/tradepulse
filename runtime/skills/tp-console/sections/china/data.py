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
    UNIT_MAP,
    commodity_cn,
    hs2_cn,
    partner_cn,
    province_cn,
    regime_cn,
)

# 跨月归因与雷达门槛
RADAR_MIN_USD = 1e8        # 全库量价异动雷达月额门槛：1 亿美元
RADAR_MOM_MIN_USD = 2e8    # 单月急变雷达月额门槛：2 亿美元
COLLAPSE_MIN_PREV_USD = 2e8  # 伙伴×HS2 去向崩塌/激增基数门槛：去年同月 ≥ 2 亿美元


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

    # 提取 4 条核心供需循环指标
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
    """加载企业类型结构（年初累计 YTD + 若上月无溢出 NULL 则差分当月）。"""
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
            # 若大额行(如 Ordinary Trade)官方溢出落为 NULL，整体求和标记为不完整(None)，绝不静默少算
            vals = [r[idx] for r in rs]
            for r in rs:
                if r[0] == "Ordinary Trade" and r[idx] is None:
                    return None
            non_null = [v for v in vals if v is not None]
            return sum(non_null) if non_null else None

        tot = _sum_col(rows, 1)
        soe = _sum_col(rows, 2)
        fie = _sum_col(rows, 3)
        poe = _sum_col(rows, 4)
        overflow = any(x is None for x in (tot, soe, fie, poe))

        # 同期 YTD 同比（取去年同月）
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

        # 单月差分（仅当当月与上月均完整无溢出）
        m_vals = {"poe": None, "fie": None, "soe": None, "tot": None}
        if latest.endswith("-01") or latest in combined:
            m_vals = {"tot": tot, "soe": soe, "fie": fie, "poe": poe}
        elif can_diff and not overflow:
            pm_rows = _safe_fetchall(
                conn,
                "SELECT regime, total_ytd_usd, soe_ytd_usd, fie_ytd_usd, poe_ytd_usd "
                "FROM cn_enttype_monthly WHERE month=? AND flow=?",
                (prev_m, flow),
            )
            if pm_rows:
                pt, ps, pf, pp = (_sum_col(pm_rows, i) for i in (1, 2, 3, 4))
                if None not in (pt, ps, pf, pp):
                    m_vals = {
                        "tot": tot - pt, "soe": soe - ps,
                        "fie": fie - pf, "poe": poe - pp,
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
            "m_diff": m_vals,
        }
    return out


def _compute_anchor_commodities(conn, flow: str, specs: tuple, issues: dict) -> list[dict]:
    """计算固定宏观锚定商品的完整量价、同比/环比、LMDI 归因、分位与全史序列。"""
    latest = issues["latest"]
    if not latest:
        return []
    combined, gaps = issues["combined"], issues["gaps"]
    prev_m = parse.shift_ym(latest, -1)
    prev_y = parse.shift_ym(latest, -12)
    valid_mom = latest not in combined and prev_m not in combined and prev_m not in gaps
    valid_yoy = latest not in combined and prev_y not in combined and prev_y not in gaps

    all_names = tuple({v for sp in specs for v in sp["variants"]})
    if not all_names:
        return []
    ph = ",".join("?" * len(all_names))
    raw_rows = _safe_fetchall(
        conn,
        f"SELECT month, commodity, unit, qty_m, value_usd, yoy_qty, yoy_value "
        f"FROM cn_commodity_monthly WHERE flow=? AND commodity IN ({ph}) ORDER BY month",
        (flow, *all_names),
    )
    by_name: dict[str, dict[str, tuple]] = {}
    for m, cname, unit, qm, val, yq, yv in raw_rows:
        by_name.setdefault(cname, {})[m] = (unit, qm, val, yq, yv)

    results = []
    for sp in specs:
        # 按 variants 优先级合并历年拼写变体（同月只取优先级最高者，防重复）
        series: dict[str, dict] = {}
        for vname in sp["variants"]:
            for m, (unit, qm, val, yq, yv) in by_name.get(vname, {}).items():
                if m in series:
                    continue
                nq, dim, _bu = _norm_qty(qm, unit)
                price = (val / nq) if (val is not None and nq and nq > 0) else None
                series[m] = {
                    "month": m, "unit": unit, "qty_raw": qm, "norm_qty": nq,
                    "dim": dim, "val": val, "price": price,
                    "yoy_qty_off": yq, "yoy_val_off": yv,
                }

        cur = series.get(latest)
        if not cur:
            continue
        py = series.get(prev_y) if valid_yoy else None
        pm = series.get(prev_m) if valid_mom else None

        # 同量纲校验
        same_dim_y = bool(py and cur["dim"] and py["dim"] == cur["dim"])
        same_dim_m = bool(pm and cur["dim"] and pm["dim"] == cur["dim"])

        # 同比：优先官方，缺失时按归一化序列自算
        yoy_q = cur["yoy_qty_off"]
        if yoy_q is None and same_dim_y and cur["norm_qty"] and py["norm_qty"]:
            yoy_q = 100.0 * (cur["norm_qty"] / py["norm_qty"] - 1.0)
        yoy_v = cur["yoy_val_off"]
        if yoy_v is None and py and cur["val"] is not None and py["val"]:
            yoy_v = 100.0 * (cur["val"] / py["val"] - 1.0)

        # 单价同比：优先归一化单价直接相除，缺失时从官方量/值同比反推
        yoy_p = None
        if same_dim_y and cur["price"] and py["price"]:
            yoy_p = 100.0 * (cur["price"] / py["price"] - 1.0)
        elif yoy_v is not None and yoy_q is not None and (100.0 + yoy_q) > 5.0:
            yoy_p = ((100.0 + yoy_v) / (100.0 + yoy_q) - 1.0) * 100.0

        # 环比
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

        # 同比 & 环比金额变动精确量/价归因（美元）
        dv_y, dv_yq, dv_yp = (
            _midpoint_decomp(cur["val"], cur["norm_qty"], py["val"], py["norm_qty"])
            if same_dim_y else (None, None, None)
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

        # 完整月度量价序列（供双轴图使用，跳过合并期防尖刺）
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


def _compute_price_shock_radar(conn, flow: str, issues: dict) -> dict:
    """全库扫描所有 ≥1亿美元实物商品，捕捉巨幅单价同比涨跌与单月急变黑马。"""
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
        f"SELECT month, commodity, unit, qty_m, value_usd, yoy_qty, yoy_value "
        f"FROM cn_commodity_monthly WHERE flow=? AND month IN ({ph}) "
        f"AND qty_m IS NOT NULL AND qty_m > 0 AND value_usd IS NOT NULL",
        (flow, *months_q),
    )
    by_m: dict[str, dict[str, tuple]] = {m: {} for m in months_q}
    for m, cname, unit, qm, val, yq, yv in rows:
        by_m[m][cname] = (unit, qm, val, yq, yv)

    cur_map = by_m.get(latest, {})
    py_map = by_m.get(prev_y, {}) if valid_yoy else {}
    pm_map = by_m.get(prev_m, {}) if valid_mom else {}

    items = []
    seen_cn = set()
    for cname, (unit, qm, val, yq, yv) in sorted(cur_map.items(), key=lambda kv: -(kv[1][2] or 0)):
        if val < RADAR_MIN_USD:
            continue
        nq, dim, base_u = _norm_qty(qm, unit)
        if not nq:
            continue
        p_cur = val / nq
        cn_name = commodity_cn(cname)
        # 同中文译名仅保留金额最大者，避免父子/变体重复刷屏
        if cn_name in seen_cn:
            continue

        py = py_map.get(cname)
        pm = pm_map.get(cname)
        p_yoy = None
        dv_y = dv_yq = dv_yp = None
        q_yoy = yq
        if py:
            pq, pdim, _ = _norm_qty(py[1], py[0])
            if pq and pdim == dim and py[2]:
                p_yoy = 100.0 * ((p_cur / (py[2] / pq)) - 1.0)
                dv_y, dv_yq, dv_yp = _midpoint_decomp(val, nq, py[2], pq)
                if q_yoy is None:
                    q_yoy = 100.0 * (nq / pq - 1.0)
        if p_yoy is None and yv is not None and yq is not None and (100.0 + yq) > 5.0:
            p_yoy = ((100.0 + yv) / (100.0 + yq) - 1.0) * 100.0

        p_mom = None
        q_mom = None
        dv_m = dv_mq = dv_mp = None
        if pm:
            mq, mdim, _ = _norm_qty(pm[1], pm[0])
            if mq and mdim == dim and pm[2]:
                p_mom = 100.0 * ((p_cur / (pm[2] / mq)) - 1.0)
                q_mom = 100.0 * (nq / mq - 1.0)
                dv_m, dv_mq, dv_mp = _midpoint_decomp(val, nq, pm[2], mq)

        if p_yoy is None and p_mom is None:
            continue
        seen_cn.add(cn_name)
        qlbl, qdesc, qcls = classify_vp_quadrant(flow, q_yoy, p_yoy)
        items.append({
            "commodity": cname,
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

    up = sorted((x for x in items if x["yoy_price"] is not None and x["yoy_price"] >= 20.0),
                key=lambda x: -x["yoy_price"])[:6]
    down = sorted((x for x in items if x["yoy_price"] is not None and x["yoy_price"] <= -15.0),
                  key=lambda x: x["yoy_price"])[:6]
    mom_jump = sorted(
        (x for x in items
         if x["mom_price"] is not None and abs(x["mom_price"]) >= 15.0 and x["val_usd"] >= RADAR_MOM_MIN_USD),
        key=lambda x: -abs(x["mom_price"]),
    )[:6]
    return {"up": up, "down": down, "mom_jump": mom_jump}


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
    """加载核心外需版图（东盟/欧盟/美国/一带一路/RCEP/主要单国）趋势与最新月快照。"""
    latest = issues["latest"]
    if not latest:
        return {"chart_series": {}, "blocs": [], "top_countries": []}
    combined, gaps = issues["combined"], issues["gaps"]

    # 走势图：2019起连续的三大极（东盟/欧盟/美国）+ 香港/日本/韩国/越南
    chart_targets = (
        ("ASEAN", "aggregate", "东盟"),
        ("EU", "aggregate", "欧盟"),
        ("United States", "country", "美国"),
        ("Viet Nam", "country", "越南"),
        ("Japan", "country", "日本"),
        ("Republic of Korea", "country", "韩国"),
    )
    chart_series: dict[str, list[tuple[str, float]]] = {}
    for p_name, p_kind, cn_lbl in chart_targets:
        pts = [
            (m, v / 1e8)
            for m, v in _safe_fetchall(
                conn,
                "SELECT month, exp_usd FROM cn_partner_monthly "
                "WHERE kind=? AND partner=? AND exp_usd IS NOT NULL ORDER BY month",
                (p_kind, p_name),
            )
            if m not in combined and m not in gaps
        ]
        if pts:
            chart_series[cn_lbl] = pts

    # 最新月集团+大洲与前15国份额（分母优先用全口径 HS2 汇总，避免不含中国复进口行拉高进口份额）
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

    blocs = []
    for p, eu, iu, ye, yi in _safe_fetchall(
        conn,
        "SELECT partner, exp_usd, imp_usd, yoy_exp, yoy_imp FROM cn_partner_monthly "
        "WHERE month=? AND kind='aggregate' ORDER BY exp_usd DESC",
        (latest,),
    ):
        blocs.append({
            "partner": p, "cn": partner_cn(p),
            "exp_usd": eu, "imp_usd": iu,
            "exp_share": (100.0 * eu / tot_e) if (eu is not None and tot_e) else None,
            "imp_share": (100.0 * iu / tot_i) if (iu is not None and tot_i) else None,
            "yoy_exp": ye, "yoy_imp": yi,
        })

    top_countries = []
    for p, eu, iu, ye, yi in _safe_fetchall(
        conn,
        "SELECT partner, exp_usd, imp_usd, yoy_exp, yoy_imp FROM cn_partner_monthly "
        "WHERE month=? AND kind='country' ORDER BY exp_usd DESC LIMIT 15",
        (latest,),
    ):
        top_countries.append({
            "partner": p, "cn": partner_cn(p),
            "exp_usd": eu, "imp_usd": iu,
            "exp_share": (100.0 * eu / tot_e) if (eu is not None and tot_e) else None,
            "imp_share": (100.0 * iu / tot_i) if (iu is not None and tot_i) else None,
            "yoy_exp": ye, "yoy_imp": yi,
        })

    return {"chart_series": chart_series, "blocs": blocs, "top_countries": top_countries}


def _load_partner_hs_extremes(conn, flow: str, issues: dict, *, n_down: int = 6, n_up: int = 5) -> dict:
    """伙伴 × HS2 分市场崩塌与异常激增榜（基数 ≥ 2 亿美元，并列章总额同比作对冲腿对照）。"""
    latest = issues["latest"]
    if not latest:
        return {"down": [], "up": []}
    prev_y = parse.shift_ym(latest, -12)
    if latest in issues["combined"] or prev_y in issues["combined"] or prev_y in issues["gaps"]:
        return {"down": [], "up": []}

    hs_yoy_col = "yoy_exp" if flow == "exp" else "yoy_imp"
    hs_tot_yoy = {
        hs: yoy
        for hs, yoy in _safe_fetchall(
            conn,
            f"SELECT hs, {hs_yoy_col} FROM cn_hs2_monthly WHERE month=? AND lvl=2",
            (latest,),
        )
    }
    rows = _safe_fetchall(
        conn,
        "SELECT partner, hs, "
        "SUM(CASE WHEN month=? THEN value_usd END) AS cur_v, "
        "SUM(CASE WHEN month=? THEN value_usd END) AS prev_v "
        "FROM cn_partner_hs_monthly "
        "WHERE flow=? AND month IN (?, ?) AND hs != 'TOTAL' AND value_usd IS NOT NULL "
        "GROUP BY partner, hs "
        "HAVING prev_v >= ? AND cur_v IS NOT NULL",
        (latest, prev_y, flow, latest, prev_y, COLLAPSE_MIN_PREV_USD),
    )
    recs = []
    for p, hs, cv, pv in rows:
        yoy = 100.0 * (cv - pv) / pv
        recs.append({
            "partner": p, "partner_cn": partner_cn(p),
            "hs": hs, "hs_cn": hs2_cn(hs),
            "cur_usd": cv, "prev_usd": pv,
            "delta_usd": cv - pv,
            "yoy": yoy,
            "hs_total_yoy": hs_tot_yoy.get(hs),
        })

    # 崩塌榜优先展示与章总额背离明显或深跌的组合；单 HS 章最多占 2 行防止 HS98 霸屏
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
    ups = _cap_per_hs(sorted((r for r in recs if r["yoy"] >= 40.0), key=lambda r: -r["yoy"]), n_up)
    return {"down": downs, "up": ups}


def _load_cross_source_checks(conn, issues: dict, imp_anchors: list[dict]) -> dict:
    """跨源物理互验：美豆(§五)、原油STEO(§九,若存在)、台/越/韩双边镜像(§八)。"""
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
        # 1 万吨原油 ≈ 7.33 万桶 → 百万桶/日 = 万吨 * 0.0733 / 天数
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

    # 3. 东亚双边镜像贸易差（台湾 / 越南 / 韩国）
    mirrors = []
    # TW & VN from partner_monthly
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
        p_exp_to_cn = pm[0]  # 伙伴报：对华出口(百万美元)
        p_imp_fr_cn = pm[1]  # 伙伴报：自华进口(百万美元)
        cn_imp_fr_p = (cn_r[0] / 1e6) if cn_r[0] is not None else None  # 中国报：自伙伴进口(百万美元)
        cn_exp_to_p = (cn_r[1] / 1e6) if cn_r[1] is not None else None  # 中国报：对伙伴出口(百万美元)
        # 计算近 12 期镜像比中位数以判断本期是否显著偏离
        hist_imp_r, hist_exp_r = [], []
        for hm, pe, pi, ci, ce in _safe_fetchall(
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
    return out


def _load_background_folds(conn, issues: dict) -> dict:
    """加载折叠区 & Agent Research 高维后台侧写（省区 Top10、商品×监管方式、年度长史）。"""
    latest = issues["latest"]
    if not latest:
        return {"provinces": [], "commodity_regime": [], "annual": []}

    # 1. Top 10 省区（经营单位所在地）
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

    # 2. 重点商品 × 监管方式（累计 YTD 占比：一般贸易 vs 加工贸易 vs 保税物流）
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

    # 3. 年度总值近 10 年（1981 起最新 10 年，供折叠长史参照）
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

    # 若 cn_bulletin_issue 为空但 partner_monthly(CN) 有值，兜底取后者最新月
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
        "regime": _load_regime_snapshot(conn, latest, issues["combined"], issues["gaps"]),
        "enttype": _load_enttype_snapshot(conn, latest, issues["combined"], issues["gaps"]),
        "imp_anchors": imp_anchors,
        "exp_anchors": exp_anchors,
        "imp_radar": _compute_price_shock_radar(conn, "imp", issues),
        "exp_radar": _compute_price_shock_radar(conn, "exp", issues),
        "hs2_exp": (hs2_exp_s, hs2_exp_t, hs2_exp_n),
        "hs2_imp": (hs2_imp_s, hs2_imp_t, hs2_imp_n),
        "partner_exp": (prt_exp_s, prt_exp_t),
        "partner_imp": (prt_imp_s, prt_imp_t),
        "blocs": _load_blocs_and_partners(conn, issues),
        "collapse_exp": _load_partner_hs_extremes(conn, "exp", issues),
        "collapse_imp": _load_partner_hs_extremes(conn, "imp", issues),
        "cross": _load_cross_source_checks(conn, issues, imp_anchors),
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

    def _proj_anchor(rows):
        return [
            {
                "key": r["key"], "group": r["group"], "label": r["label"],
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
            for r in rows
        ]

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
                    "hs_total_yoy": _round_opt(x["hs_total_yoy"], 1),
                }
                for x in lst
            ]
        return {"down": _slim(col["down"]), "up": _slim(col["up"])}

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
            }
            for fl, d in snap["enttype"].items()
        },
        "import_volume_price": _proj_anchor(snap["imp_anchors"]),
        "export_volume_price": _proj_anchor(snap["exp_anchors"]),
        "price_shock_radar": {
            "imp": _proj_radar(snap["imp_radar"]),
            "exp": _proj_radar(snap["exp_radar"]),
        },
        "blocs": [
            {
                "partner": b["partner"], "cn": b["cn"],
                "exp_eok": _round_opt(b["exp_usd"] / 1e8, 1) if b["exp_usd"] is not None else None,
                "exp_share": _round_opt(b["exp_share"], 1),
                "yoy_exp": _round_opt(b["yoy_exp"], 1),
                "imp_eok": _round_opt(b["imp_usd"] / 1e8, 1) if b["imp_usd"] is not None else None,
                "yoy_imp": _round_opt(b["yoy_imp"], 1),
            }
            for b in snap["blocs"]["blocs"]
        ],
        "top_partners": [
            {
                "partner": c["partner"], "cn": c["cn"],
                "exp_eok": _round_opt(c["exp_usd"] / 1e8, 1) if c["exp_usd"] is not None else None,
                "exp_share": _round_opt(c["exp_share"], 1),
                "yoy_exp": _round_opt(c["yoy_exp"], 1),
                "imp_eok": _round_opt(c["imp_usd"] / 1e8, 1) if c["imp_usd"] is not None else None,
                "yoy_imp": _round_opt(c["yoy_imp"], 1),
            }
            for c in snap["blocs"]["top_countries"]
        ],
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
