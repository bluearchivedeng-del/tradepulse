"""§九 子模块：高频纯物理流向验证（美国 EIA 周报 + §一/§二海运油轮实体船数 + §八东亚炼化实体贸易与台塑化月营收）。

彻底去价格化：不采期货价格、不采现货价、不引 BDTI/BCTI 运价、不引主权债价格；
只聚合真实桶数、真实油轮通行/挂靠艘数、真实进出口额与台股炼化/塑化月营收，用于高频核验 STEO 预测并兜底月度盲区。
"""
from datetime import date as _date, timedelta as _td
import hashlib

from console_ui import _esc
from tp import indicators

from .eia import (
    _collect_us_weekly_rows,
    _freq_tag,
    _iso_date,
    _shift_ym,
    _signed_price,
)

# §八.2 台湾 MOF 品目表（tw_item）中的亚洲炼化与能源快源品目
_TW_REFINED_EXPORTS = (
    ("Diesel Fuel", "柴油"),
    ("Gasoline", "汽油"),
    ("Fuel Oil", "燃料油"),
    ("Kerosene Type Jet Fuel", "航煤"),
)
_TW_ENERGY_IMPORTS = (
    ("Naphtha, Mineral", "轻油/石脑油进口", "石化裂解原料补库景气(轻质油需求锚)"),
    ("Liquefied Natural Gas", "液化天然气(LNG)进口", "亚洲现货气价与气油替代温度计"),
)

# §八.2 台湾证交所月营收（tw_revenue_monthly + tw_remark_labels）炼化/塑化实体联动
_TWSE_OIL_INDUSTRIES = ("油電燃氣業", "塑膠工業")
_TWSE_SPOTLIGHT = (
    ("6505", "亚洲炼化龙头·成品油裂解价差最直接映射"),
    ("1326", "芳香烃/芳烃塑化龙头·检验油价向中游顺价"),
    ("1301", "烯烃/氯碱塑化龙头·检验下游需求承压度"),
)
_REMARK_PLACEHOLDERS = frozenset({"", "-", "—", "無", "无", "不適用", "N/A", "n/a", "NA", "0"})
_PRICE_TYPE_BADGE = {
    "supply_tight": ("供需偏紧", "s6-ptg s6-ptg-org"),
    "cost_pass": ("顺价传导", "s6-badge"),
    "hurt": ("成本承压", "s6-ptg s6-ptg-red"),
}

_OIL_CHOKEPOINTS = (
    ("Strait of Hormuz", "霍尔木兹海峡", "全球 ~20% 海运原油咽喉（捕捉 STEO 月报前的突发断供）"),
    ("Bab el-Mandeb Strait", "曼德海峡(红海)", "欧亚油品/苏伊士绕行锚"),
    ("Bosporus Strait", "博斯普鲁斯海峡(黑海)", "俄/哈黑海原油出海口"),
)
_CN_OIL_PORTS = (
    "port824", "port1429", "port1069", "port1070",
    "port273", "port484", "port1409", "port1426",
)


def _remark_hash(text: str) -> str:
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:16]


def _tw_oil_yoy(smap, lm):
    """优先近 3 月累计同比(平滑船期扰动),样本不足 3 月时退回单月同比;基数过小(<$1M)留空防畸高。"""
    cur3_ms = [_shift_ym(lm, -k) for k in (0, 1, 2)]
    prev3_ms = [_shift_ym(lm, -12 - k) for k in (0, 1, 2)]
    if all(m in smap for m in cur3_ms) and all(m in smap for m in prev3_ms):
        cur_s = sum(smap[m] for m in cur3_ms)
        prev_s = sum(smap[m] for m in prev3_ms)
        if prev_s >= 1e6:
            return 100.0 * (cur_s - prev_s) / prev_s, "3月"
    prev1 = _shift_ym(lm, -12)
    if lm in smap and prev1 in smap and smap[prev1] >= 1e6:
        return 100.0 * (smap[lm] - smap[prev1]) / smap[prev1], "单月"
    return None, ""


def _collect_tw_mof_rows(c):
    """返回 (main_rows, detail_html, meta)。
    主表 2 行（台湾成品油出口合计 4 品 / LNG 进口）；折叠区保留 4 品明细 + 轻油/石脑油进口。"""
    exp_names = tuple(it for it, _ in _TW_REFINED_EXPORTS)
    imp_names = tuple(it for it, _, _ in _TW_ENERGY_IMPORTS)
    try:
        ph_e = ",".join("?" * len(exp_names))
        ph_i = ",".join("?" * len(imp_names))
        rows = c.execute(
            f"SELECT flow, item, month, value_usd FROM tw_item "
            f"WHERE value_usd IS NOT NULL AND ("
            f"(flow='X' AND item IN ({ph_e})) OR (flow='M' AND item IN ({ph_i}))) "
            f"ORDER BY month",
            (*exp_names, *imp_names),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return [], "", {}
    if not rows:
        return [], "", {}

    by_key = {}
    for flow, item, m, val in rows:
        if len(str(m)) != 7:
            continue
        try:
            by_key.setdefault((str(flow), str(item)), {})[str(m)] = float(val)
        except (TypeError, ValueError):
            continue
    if not by_key:
        return [], "", {}

    main_rows, det_rows = [], []
    meta = {}

    ref_tot = {}
    for it, _ in _TW_REFINED_EXPORTS:
        for m, v in by_key.get(("X", it), {}).items():
            ref_tot[m] = ref_tot.get(m, 0.0) + v
    if ref_tot:
        lm = max(ref_tot)
        yoy, win = _tw_oil_yoy(ref_tot, lm)
        cur_100m = ref_tot[lm] / 1e8
        main_rows.append(
            f"<tr><td><b>台湾成品油出口合计(4 品)</b><span class='s6-badge'>§八.2</span></td>"
            f"<td class='note'>{_freq_tag('m', lm)}</td>"
            f"<td><b>{cur_100m:,.2f}</b> <span class='s6-unit'>亿美元</span></td>"
            f"<td>{win or '单月'}同比 {'—' if yoy is None else _signed_price(yoy, 'demand', 1, '%')}</td>"
            "<td class='note'>柴油+汽油+燃料油+航煤（亚洲高响应成品油外需）</td></tr>")
        meta["tw_oil_as_of"] = lm
        meta["tw_refined_exp_100m_usd"] = round(cur_100m, 2)
        if yoy is not None:
            meta["tw_refined_exp_yoy_pct"] = round(yoy, 1)
        for it, cn in _TW_REFINED_EXPORTS:
            sm = by_key.get(("X", it), {})
            if not sm:
                continue
            im = max(sm)
            iyoy, iwin = _tw_oil_yoy(sm, im)
            det_rows.append(
                f"<tr><td>出口 · {_esc(cn)} ({_esc(it)})</td><td class='note'>{_esc(im)}</td>"
                f"<td><b>{sm[im] / 1e8:,.2f}</b> <span class='s6-unit'>亿美元</span></td>"
                f"<td>{iwin or '单月'}同比 {'—' if iyoy is None else _signed_price(iyoy, 'demand', 1, '%')}</td></tr>")

    for it, label, note in _TW_ENERGY_IMPORTS:
        sm = by_key.get(("M", it), {})
        if not sm:
            continue
        lm = max(sm)
        yoy, win = _tw_oil_yoy(sm, lm)
        cur_100m = sm[lm] / 1e8
        meta.setdefault("tw_oil_as_of", lm)
        if it == "Naphtha, Mineral":
            meta["tw_naphtha_imp_100m_usd"] = round(cur_100m, 2)
            det_rows.append(
                f"<tr><td>进口 · {_esc(label)} <span class='note'>(船期月波动大)</span></td>"
                f"<td class='note'>{_esc(lm)}</td>"
                f"<td><b>{cur_100m:,.2f}</b> <span class='s6-unit'>亿美元</span></td>"
                f"<td>{win or '单月'}同比 {'—' if yoy is None else _signed_price(yoy, 'demand', 1, '%')}</td></tr>")
            continue
        main_rows.append(
            f"<tr><td>{_esc(label)}<span class='s6-badge'>§八.2</span></td>"
            f"<td class='note'>{_freq_tag('m', lm)}</td>"
            f"<td><b>{cur_100m:,.2f}</b> <span class='s6-unit'>亿美元</span></td>"
            f"<td>{win or '单月'}同比 {'—' if yoy is None else _signed_price(yoy, 'demand', 1, '%')}</td>"
            f"<td class='note'>{_esc(note)}</td></tr>")
        if it == "Liquefied Natural Gas":
            meta["tw_lng_imp_100m_usd"] = round(cur_100m, 2)

    detail_html = (
        "<p class='note'><b>台湾 MOF 成品油出口 4 分项与石脑油进口明细</b>（完整东亚贸易见 <a href='#ea-tw'>§八.2</a>）</p>"
        "<table><tr><th>品目</th><th>最新月</th><th>当月额</th><th>近 3 月累计同比</th></tr>"
        + "".join(det_rows) + "</table>"
    ) if det_rows else ""
    return main_rows, detail_html, meta


def _collect_twse_rows(c):
    """返回 (main_rows, detail_html, meta)。
    主表 2 行（6505 台塑化[内嵌油電燃氣業合计] / 台湾塑膠工業合计[内嵌备注计数+1326 台化]）；
    折叠区保留全量同业明细与备注信号（排除以电子材料为主的 1303 南亞防误导）。"""
    try:
        ph_ind = ",".join("?" * len(_TWSE_OIL_INDUSTRIES))
        lm_row = c.execute(
            f"SELECT MAX(year_month) FROM tw_revenue_monthly WHERE industry IN ({ph_ind})",
            _TWSE_OIL_INDUSTRIES,
        ).fetchone()
    except Exception:  # noqa: BLE001
        return [], "", {}
    lm = str(lm_row[0]) if (lm_row and lm_row[0]) else ""
    if len(lm) != 7:
        return [], "", {}

    raw_rows = c.execute(
        "SELECT code, name, industry, rev_current, rev_prev_year_month, mom_pct, yoy_pct, remark "
        f"FROM tw_revenue_monthly WHERE year_month=? AND industry IN ({ph_ind}) "
        "ORDER BY COALESCE(rev_current, 0) DESC",
        (lm, *_TWSE_OIL_INDUSTRIES),
    ).fetchall()
    if not raw_rows:
        return [], "", {}

    dedup, seen = [], set()
    for r in raw_rows:
        code = str(r[0]).strip()
        if code in seen:
            continue
        seen.add(code)
        dedup.append((code, str(r[1] or ""), str(r[2] or ""), r[3], r[4], r[5], r[6], str(r[7] or "")))

    label_map = {}
    try:
        codes = tuple(r[0] for r in dedup)
        ph_c = ",".join("?" * len(codes))
        for code, rh, is_noise, pt, rsum in c.execute(
            f"SELECT code, remark_hash, is_noise, price_type, reason_summary "
            f"FROM tw_remark_labels WHERE code IN ({ph_c})",
            codes,
        ).fetchall():
            label_map[(str(code).strip(), str(rh))] = {
                "is_noise": int(is_noise or 0),
                "price_type": str(pt or "none"),
                "reason_summary": str(rsum or ""),
            }
    except Exception:  # noqa: BLE001
        label_map = {}

    ind_stats = {ind: {"n": 0, "cur": 0.0, "prev": 0.0} for ind in _TWSE_OIL_INDUSTRIES}
    by_code = {}
    tight_hits, pass_hits, hurt_hits = [], [], []
    for code, name, ind, rev, rev_py, mom, yoy, rem in dedup:
        st = ind_stats[ind]
        st["n"] += 1
        if rev is not None:
            st["cur"] += float(rev)
            if rev_py is not None:
                st["prev"] += float(rev_py)
        s_rem = rem.strip()
        lbl = label_map.get((code, _remark_hash(s_rem))) if (s_rem and s_rem not in _REMARK_PLACEHOLDERS) else None
        rec = {
            "code": code, "name": name, "industry": ind,
            "rev": float(rev) if rev is not None else None,
            "mom": float(mom) if mom is not None else None,
            "yoy": float(yoy) if yoy is not None else None,
            "lbl": lbl if (lbl and not lbl["is_noise"]) else None,
        }
        by_code[code] = rec
        if rec["lbl"]:
            pt = rec["lbl"]["price_type"]
            if pt == "supply_tight":
                tight_hits.append(rec)
            elif pt == "cost_pass":
                pass_hits.append(rec)
            elif pt == "hurt":
                hurt_hits.append(rec)

    oil_st, pla_st = ind_stats["油電燃氣業"], ind_stats["塑膠工業"]
    oil_yoy = (100.0 * (oil_st["cur"] - oil_st["prev"]) / oil_st["prev"]) if oil_st["prev"] > 0 else None
    pla_yoy = (100.0 * (pla_st["cur"] - pla_st["prev"]) / pla_st["prev"]) if pla_st["prev"] > 0 else None

    meta = {
        "twse_oil_ym": lm,
        "twse_oil_tight_cnt": len(tight_hits),
        "twse_oil_cost_pass_cnt": len(pass_hits),
        "twse_oil_hurt_cnt": len(hurt_hits),
    }
    if oil_yoy is not None:
        meta["twse_oil_ind_yoy_pct"] = round(oil_yoy, 1)
    if pla_yoy is not None:
        meta["twse_plastic_ind_yoy_pct"] = round(pla_yoy, 1)

    def _lbl_html(rec, fallback):
        lbl = rec["lbl"]
        if lbl and lbl["price_type"] in _PRICE_TYPE_BADGE:
            b_txt, b_cls = _PRICE_TYPE_BADGE[lbl["price_type"]]
            s_txt = f" {_esc(lbl['reason_summary'])}" if lbl["reason_summary"] else ""
            return f"<span class='{b_cls}'>{_esc(b_txt)}</span>{s_txt}"
        if lbl and lbl["reason_summary"]:
            return f"<span class='note'>{_esc(lbl['reason_summary'])}</span>"
        return f"<span class='note'>{_esc(fallback)}</span>"

    main_rows = []
    rec_6505 = by_code.get("6505")
    if rec_6505:
        if rec_6505["yoy"] is not None:
            meta["twse_6505_yoy_pct"] = round(rec_6505["yoy"], 1)
        if rec_6505["rev"] is not None:
            meta["twse_6505_rev_yi_ntd"] = round(rec_6505["rev"] / 1e5, 1)
        rev_s = "—" if rec_6505["rev"] is None else f"{rec_6505['rev'] / 1e5:,.1f}"
        ind_sub = (f"<div class='note'>油電燃氣業({oil_st['n']}家)合计同比 {oil_yoy:+.1f}%</div>"
                   if oil_yoy is not None else "")
        yoy_s = "—" if rec_6505["yoy"] is None else _signed_price(rec_6505["yoy"], "demand", 1, "%")
        mom_s = "" if rec_6505["mom"] is None else f" <span class='note'>(环比 {rec_6505['mom']:+.1f}%)</span>"
        main_rows.append(
            f"<tr><td><b>6505 {_esc(rec_6505['name'])}</b><span class='s6-badge'>§八.2</span></td>"
            f"<td class='note'>{_freq_tag('m', lm)}</td>"
            f"<td><b>{rev_s}</b> <span class='s6-unit'>亿NT$</span>{ind_sub}</td>"
            f"<td>同比 {yoy_s}{mom_s}</td>"
            f"<td>{_lbl_html(rec_6505, '亚洲炼化龙头·实体营收与出货最直接映射')}</td></tr>")
    elif oil_st["n"] > 0:
        main_rows.append(
            f"<tr><td><b>油電燃氣業合计</b><span class='s6-badge'>{oil_st['n']} 家</span></td>"
            f"<td class='note'>{_freq_tag('m', lm)}</td>"
            f"<td><b>{oil_st['cur'] / 1e5:,.1f}</b> <span class='s6-unit'>亿NT$</span></td>"
            f"<td>同比 {'—' if oil_yoy is None else _signed_price(oil_yoy, 'demand', 1, '%')}</td>"
            "<td class='note'>台湾炼化与燃气全行业合计</td></tr>")

    if pla_st["n"] > 0:
        tally = (f"备注：偏紧 <b>{len(tight_hits)}</b> · 顺价 <b>{len(pass_hits)}</b> · "
                 f"承压 <b>{len(hurt_hits)}</b>")
        rec_1326 = by_code.get("1326")
        rep_bit = ""
        if rec_1326 and rec_1326["yoy"] is not None:
            rep_bit = f"；1326 {_esc(rec_1326['name'])} {rec_1326['yoy']:+.1f}%"
            if rec_1326["lbl"] and rec_1326["lbl"]["price_type"] in _PRICE_TYPE_BADGE:
                b_txt, b_cls = _PRICE_TYPE_BADGE[rec_1326["lbl"]["price_type"]]
                rep_bit += f" <span class='{b_cls}'>{_esc(b_txt)}</span>"
        main_rows.append(
            f"<tr><td><b>台湾塑膠工業合计</b><span class='s6-badge'>§八.2 · {pla_st['n']} 家</span></td>"
            f"<td class='note'>{_freq_tag('m', lm)}</td>"
            f"<td><b>{pla_st['cur'] / 1e5:,.1f}</b> <span class='s6-unit'>亿NT$</span></td>"
            f"<td>同比 {'—' if pla_yoy is None else _signed_price(pla_yoy, 'demand', 1, '%')}</td>"
            f"<td class='note'>{tally}{rep_bit}（检验下游能否顺价）</td></tr>")

    det_rows = [
        f"<table><tr><th>台股炼化/塑化明细（{_esc(lm)}）</th><th>当月营收(亿NT$)</th>"
        "<th>环比</th><th>同比</th><th>备注定价权信号</th></tr>"
    ]
    for ind, st, iyoy in (("油電燃氣業", oil_st, oil_yoy), ("塑膠工業", pla_st, pla_yoy)):
        if st["n"] == 0:
            continue
        det_rows.append(
            f"<tr class='tot-row'><td><b>{_esc(ind)}合计</b><span class='s6-badge'>{st['n']} 家</span></td>"
            f"<td><b>{st['cur'] / 1e5:,.1f}</b></td><td class='s6-na'>—</td>"
            f"<td>{'—' if iyoy is None else _signed_price(iyoy, 'demand', 1, '%')}</td>"
            "<td class='note'>行业全口径汇总</td></tr>")
    shown_codes = set()
    for code, role_note in _TWSE_SPOTLIGHT:
        rec = by_code.get(code)
        if not rec:
            continue
        shown_codes.add(code)
        rev_s = "—" if rec["rev"] is None else f"{rec['rev'] / 1e5:,.1f}"
        mom_td = "<td>—</td>" if rec["mom"] is None else f"<td>{_signed_price(rec['mom'], 'demand', 1, '%')}</td>"
        yoy_td = "<td>—</td>" if rec["yoy"] is None else f"<td>{_signed_price(rec['yoy'], 'demand', 1, '%')}</td>"
        det_rows.append(
            f"<tr><td><b>{_esc(rec['code'])} {_esc(rec['name'])}</b><span class='s6-badge'>{_esc(rec['industry'])}</span></td>"
            f"<td><b>{rev_s}</b></td>{mom_td}{yoy_td}<td>{_lbl_html(rec, role_note)}</td></tr>")
    for bucket in (tight_hits, pass_hits, hurt_hits):
        for rec in bucket:
            if rec["code"] in shown_codes:
                continue
            shown_codes.add(rec["code"])
            rev_s = "—" if rec["rev"] is None else f"{rec['rev'] / 1e5:,.1f}"
            mom_td = "<td>—</td>" if rec["mom"] is None else f"<td>{_signed_price(rec['mom'], 'demand', 1, '%')}</td>"
            yoy_td = "<td>—</td>" if rec["yoy"] is None else f"<td>{_signed_price(rec['yoy'], 'demand', 1, '%')}</td>"
            det_rows.append(
                f"<tr><td><b>{_esc(rec['code'])} {_esc(rec['name'])}</b><span class='s6-badge'>{_esc(rec['industry'])}</span></td>"
                f"<td><b>{rev_s}</b></td>{mom_td}{yoy_td}<td>{_lbl_html(rec, '')}</td></tr>")
    det_rows.append("</table>")
    detail_html = (
        "<p class='note'><b>台股炼化与塑化月营收及备注明细</b>（已排除以电子材料为主的 1303 南亞防误导；"
        "完整全市场侧写见 <a href='#ea-tw-rev'>§八.2</a>）</p>"
        + "".join(det_rows)
    )
    return main_rows, detail_html, meta


def _collect_maritime_physical_rows(c):
    """返回 (main_rows, detail_html, meta)——纯物理海运油轮船数，不含任何运价或债券价格。
    主表 2 行（霍尔木兹油轮通行 / 中国 8 大油气港油轮挂靠）；折叠区保留红海曼德 + 黑海博斯普鲁斯油轮。"""
    main_rows, extra_rows = [], []
    meta = {}

    for pname, label, note in _OIL_CHOKEPOINTS:
        try:
            crows = c.execute(
                "SELECT date, n_tanker FROM chokepoints_daily WHERE portname=? AND n_tanker IS NOT NULL "
                "ORDER BY date", (pname,)).fetchall()
        except Exception:  # noqa: BLE001
            crows = []
        if not crows or _iso_date(crows[-1][0]) is None:
            continue
        last_d = crows[-1][0]
        cut14 = (_date.fromisoformat(last_d) - _td(days=14)).isoformat()
        cut28 = (_date.fromisoformat(last_d) - _td(days=28)).isoformat()
        r14 = [v for d, v in crows if d > cut14]
        p14 = [v for d, v in crows if cut28 < d <= cut14]
        if not r14:
            continue
        avg14 = sum(r14) / len(r14)
        chg14 = (100.0 * (avg14 - sum(p14) / len(p14)) / (sum(p14) / len(p14))) if (p14 and sum(p14)) else None
        st = indicators.stats(crows)
        pct = st.get("pct")
        pct_s = "—" if pct is None else f"分位 {pct:.0f}% {_esc(st.get('status', ''))}"
        row_html = (
            f"<tr><td>{_esc(label)} · 油轮<span class='s6-badge'>§一</span></td>"
            f"<td class='note'>{_freq_tag('d', last_d)}</td>"
            f"<td><b>{avg14:.1f} 艘/日</b><span class='note'>(14日均)</span></td>"
            f"<td>{'—' if chg14 is None else f'{chg14:+.1f}% (较前14日)'} · <span class='note'>{pct_s}</span></td>"
            f"<td class='note'>{_esc(note)}</td></tr>")
        if pname == "Strait of Hormuz":
            meta["maritime_hormuz_tankers_14d"] = round(avg14, 1)
            if pct is not None:
                meta["maritime_hormuz_pct"] = round(pct, 1)
            main_rows.append(row_html)
        else:
            extra_rows.append(row_html)

    try:
        ph = ",".join("?" * len(_CN_OIL_PORTS))
        prows = c.execute(
            f"SELECT date, SUM(portcalls_tanker) FROM ports_daily "
            f"WHERE portid IN ({ph}) AND portcalls_tanker IS NOT NULL GROUP BY date ORDER BY date",
            _CN_OIL_PORTS,
        ).fetchall()
    except Exception:  # noqa: BLE001
        prows = []
    if prows and _iso_date(prows[-1][0]):
        last_d = prows[-1][0]
        cut30 = (_date.fromisoformat(last_d) - _td(days=30)).isoformat()
        r30 = [v for d, v in prows if d > cut30]
        avg30 = sum(r30) / len(r30) if r30 else None
        st = indicators.stats(prows, seasonal=True)
        pct, yoy = st.get("pct"), st.get("yoy")
        if avg30 is not None:
            pct_s = "—" if pct is None else f"同季分位 {pct:.0f}% {_esc(st.get('status', ''))}"
            main_rows.append(
                f"<tr><td>中国 8 大油气港 · 油轮挂靠<span class='s6-badge'>§二</span></td>"
                f"<td class='note'>{_freq_tag('d', last_d)}</td>"
                f"<td><b>{avg30:.1f} 艘/日</b><span class='note'>(30日均)</span></td>"
                f"<td>{'—' if yoy is None else _signed_price(yoy, 'demand', 1, '% 同比')} · <span class='note'>{pct_s}</span></td>"
                "<td class='note'>宁波/舟山/青岛/董家口/大连/惠州/洋浦/湛江（高频核验 STEO 中国需求）</td></tr>")
            meta["maritime_cn_oil_ports_30d"] = round(avg30, 1)

    detail_html = (
        "<p class='note'><b>次要海峡油轮通行明细</b>（完整走势见 <a href='#s1'>§一</a>、<a href='#s2'>§二</a>）</p>"
        "<table><tr><th>海峡通道</th><th>数据至</th><th>最新水平</th><th>边际与分位</th><th>读法</th></tr>"
        + "".join(extra_rows) + "</table>"
    ) if extra_rows else ""
    return main_rows, detail_html, meta


def _render_physical_flows(c, weekly):
    """② 高频纯物理流向验证（美国 EIA 周报 + 全球海运油轮船数 + 东亚炼化实体贸易/月营收）+ 唯一折叠明细。"""
    groups = []
    details = []
    meta = {}

    for grp_title, fn in (
        ("▼ 美国边际物理供给与库存（EIA 周报 · 滞后 5 天 · 纯桶数）", lambda: _collect_us_weekly_rows(weekly)),
        ("▼ 全球海运油轮实体流量（直连 <a href='#s1'>§一</a> · <a href='#s2'>§二</a> · 纯船数，非运价）",
         lambda: _collect_maritime_physical_rows(c)),
        ("▼ 东亚炼化实体贸易与月营收（直连 <a href='#ea-tw'>§八.2</a> · 滞后 7–11 天）", lambda: _collect_tw_mof_rows(c)),
        ("__TWSE__", lambda: _collect_twse_rows(c)),
    ):
        try:
            mrows, dhtml, bmeta = fn()
        except Exception as e:  # noqa: BLE001
            print(f"[reality-console][WARN] §九② {grp_title} 渲染异常,已跳过: {type(e).__name__}: {e}")
            mrows, dhtml, bmeta = [], "", {}
        meta.update(bmeta)
        if dhtml:
            details.append(dhtml)
        if not mrows:
            continue
        if grp_title == "__TWSE__":
            if not any(t.startswith("▼ 东亚炼化") for t, _r in groups):
                groups.append(("▼ 东亚炼化实体贸易与月营收（直连 <a href='#ea-tw-rev'>§八.2</a> · 滞后 ~11 天）", mrows))
            else:
                groups[-1][1].extend(mrows)
        else:
            groups.append((grp_title, mrows))

    if not groups:
        return ("<h3 id='en-flows'>② 高频纯物理流向验证</h3>"
                "<p class='note'>⏸ EIA 周报及站内海运/东亚联动数据尚未入库。</p>"), meta

    tbl = ["<table><tr><th>物理指标</th><th>频度 / 数据至</th><th>最新水平</th><th>边际变化</th><th>核验含义</th></tr>"]
    for title, mrows in groups:
        tbl.append(f"<tr class='s6-grp'><td colspan='5'>{title}</td></tr>")
        tbl.extend(mrows)
    tbl.append("</table>")

    out = [
        "<h3 id='en-flows'>② 高频纯物理流向验证（兜底 STEO 月度盲区 · 零价格）</h3>",
        "".join(tbl),
        "<p class='note'><span class='en-fq en-fq-d'>日</span>滞后8-10天 · "
        "<span class='en-fq en-fq-w'>周</span>滞后5天 · <span class='en-fq en-fq-m'>月</span>上月确认；"
        "配色按供需含义：<span class='s6-dt-bull'>去库/需求与出口增长/收储=收紧绿</span> · "
        "<span class='s6-dt-bear'>累库/产与进口增长/抛储=偏松红</span>。</p>",
    ]
    if details:
        out.append(
            "<details><summary>📋 展开完整物理明细（美国汽柴油与库欣库存 · 红海/黑海油轮 · 台湾成品油 4 分项与石脑油 · 台股炼化/塑化同业备注）</summary>"
            + "".join(details) + "</details>")
    return "".join(out), meta
