"""§九 子模块：期货期限结构(④) + 亚洲实盘与东亚炼化快源侧写(⑤: PAJ + §八 台湾成品油/LNG + 台塑化/塑化月营收与备注)
+ 跨境海运油轮与地缘预期交叉印证(⑥: §一海峡/运价 · §二中国油气港 · §七乌债)。

全自动、低滞后、零人工投喂：
  - ④ 期货曲线与月差：T+0 日频全球隐含库存实时代理（按真实合约月历差计算 M1−M2 / M1−M6 与 Brent−WTI）；
  - ⑤ 亚洲实盘与东亚炼化快源：
      5.1 日本 PAJ 石連週報（美国之外高频官方周度原油库存/炼厂稼働锚，T+4–5d）；
      5.2 台湾 MOF 成品油出口(柴油/汽油/燃料油/航煤) + 石脑油/亚洲 LNG 进口（直连 §八.2 tw_item，T+7–8d）；
      5.3 台股油電燃氣業/塑膠工業月营收 + 6505 台塑化及台塑四宝 + LLM 涨价/顺价/承压备注标签（直连 §八.2 TWSE，T+11d）；
  - ⑥ 跨境实体、油运与地缘预期：直连 §一 BDTI/BCTI 与霍尔木兹/红海/黑海油轮、§二中国 8 大油气港油轮挂靠、
      以及 §七 乌克兰 2029 主权债（俄乌和谈与俄油制裁预期晴雨表）。
"""
from datetime import date as _date, timedelta as _td
import hashlib

from console_ui import _esc, _spark_line
from tp import charts, indicators

from .eia import (
    _iso_date,
    _iso_month,
    _shift_ym,
    _signed,
    _signed_price,
)

# ---- ④ 期货隐含库存:原油期限结构与月差(布伦特 / WTI) ----


def _load_curve(c):
    """oil_curve_daily → {product: {month: {date: price}}}。"""
    out = {}
    try:
        rows = c.execute(
            "SELECT product, month, date, price FROM oil_curve_daily "
            "WHERE price IS NOT NULL").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    for prod, m, d, v in rows:
        if _iso_month(m) is None or _iso_date(d) is None:
            continue
        try:
            out.setdefault(str(prod), {}).setdefault(str(m), {})[str(d)] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def _curve_snapshot(curve):
    """最新行情日的 {(product): [(month, price) 升序]} 与该日期;月差在此现算不落库。"""
    all_dates = sorted({d for m in curve.values() for ds in m.values() for d in ds})
    if not all_dates:
        return None, {}
    latest = all_dates[-1]
    snaps = {}
    for prod, months in curve.items():
        pts = sorted((m, ds[latest]) for m, ds in months.items() if latest in ds)
        if pts:
            snaps[prod] = pts
    return latest, snaps


def _curve_points_by_offset(pts):
    """按真实合约月历差（而非数组下标）提取 M1 / M2 / M6 / M12，避免中间缺月或换月错位造成月差漂移。"""
    if not pts:
        return None, None, None, None, None
    m1_ym, m1 = pts[0]
    by_m = dict(pts)
    return (
        m1_ym,
        m1,
        by_m.get(_shift_ym(m1_ym, 1)),
        by_m.get(_shift_ym(m1_ym, 5)),
        by_m.get(_shift_ym(m1_ym, 11)),
    )


def _render_curve(curve, charts_root):
    out = ["<h3 id='en-curve'>④ 期货隐含库存:原油期限结构与月差(布伦特 / WTI)</h3>"]
    meta = {}
    latest, snaps = _curve_snapshot(curve)
    if not snaps:
        out.append("<p class='note'>⏸ 期货分月合约尚未采集(oilcurve 采集器直连新浪,交易日)。</p>")
        return "".join(out), meta
    names = {"brent": "ICE 布伦特", "wti": "NYMEX WTI"}
    rows = ["<table><tr><th>品种(M1 合约月)</th><th>M1</th><th>M6</th><th>M12</th>"
            "<th>M1−M2(即期)</th><th>M1−M6 月差</th><th>期限结构</th></tr>"]
    m1_prices = {}
    for prod in ("brent", "wti"):
        pts = snaps.get(prod)
        if not pts or len(pts) < 2:
            rows.append(f"<tr><td>{_esc(names.get(prod, prod))}</td><td class='s6-na' colspan='6'>—</td></tr>")
            continue
        m1_ym, m1, m2, m6, m12 = _curve_points_by_offset(pts)
        m1_prices[prod] = (m1_ym, m1)
        sp12 = (m1 - m2) if m2 is not None else None
        spread = (m1 - m6) if m6 is not None else None
        if spread is None:
            state, cls = "—", "s6-dt-0"
        elif spread > 0.5:
            state, cls = "Backwardation · 近月升水(现货紧)", "s6-dt-bull"
        elif spread < -0.5:
            state, cls = "Contango · 近月贴水(过剩)", "s6-dt-bear"
        else:
            state, cls = "扁平", "s6-dt-0"
        rows.append(
            f"<tr><td>{_esc(names.get(prod, prod))}<span class='s6-badge'>{_esc(m1_ym)}</span></td>"
            f"<td><b>{m1:,.2f}</b></td>"
            f"<td>{'—' if m6 is None else f'{m6:,.2f}'}</td>"
            f"<td>{'—' if m12 is None else f'{m12:,.2f}'}</td>"
            + (f"<td>{_signed_price(sp12, 'demand', 2, ' 美元')}</td>" if sp12 is not None else "<td class='s6-na'>—</td>")
            + (f"<td>{_signed_price(spread, 'demand', 2, ' 美元')}</td>" if spread is not None else "<td class='s6-na'>—</td>")
            + f"<td><span class='s6-dt {cls}'>{_esc(state)}</span></td></tr>")
        if prod == "brent":
            meta["curve_brent_m1_usd"] = round(m1, 2)
            meta["curve_brent_m1m2_usd"] = round(sp12, 2) if sp12 is not None else None
            meta["curve_brent_m1m6_usd"] = round(spread, 2) if spread is not None else None
        elif prod == "wti":
            meta["curve_wti_m1_usd"] = round(m1, 2)
            meta["curve_wti_m1m6_usd"] = round(spread, 2) if spread is not None else None

    if "brent" in m1_prices and "wti" in m1_prices:
        bw = m1_prices["brent"][1] - m1_prices["wti"][1]
        meta["curve_brent_wti_usd"] = round(bw, 2)
        bw_note = ("出口套利窗口打开（利好美油出口与 VLCC 吨海里）" if bw >= 4.0 else
                   "价差偏窄（美油出口动能偏弱）" if bw <= 2.0 else "常态区间")
        rows.append(
            f"<tr class='tot-row'><td><b>Brent − WTI 价差</b><span class='s6-badge'>套利窗</span></td>"
            f"<td colspan='4'><b>{bw:+.2f} 美元/桶</b>"
            f"<span class='note'>（布伦特 {_esc(m1_prices['brent'][0])} − WTI {_esc(m1_prices['wti'][0])}）</span></td>"
            f"<td colspan='2' class='note'>{_esc(bw_note)}</td></tr>")
    rows.append("</table>")
    out.append("".join(rows))

    charts_root.mkdir(parents=True, exist_ok=True)
    ba = snaps.get("brent") or []
    wa = snaps.get("wti") or []
    if len(ba) >= 2 and len(wa) >= 2:
        p = charts.dual_line_chart(ba, wa, ("布伦特", "WTI"),
                                   f"原油期货期限结构(行情日 {latest})",
                                   "连续合约月收盘价;近月高=现货紧(Backwardation)",
                                   charts_root / "curve_brent_wti.svg", unit=" 美元/桶")
        if p is not None:
            out.append(f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='原油期货期限结构'>"
                       "<figcaption><b>原油期货期限结构</b><br><span class='note'>蓝=布伦特 紫=WTI;"
                       "曲线右倾下行=近月升水(现货紧) / 上行=贴水(过剩)</span></figcaption></figure>")

    spread_hist = []
    for d in sorted({d for months in (curve.get("brent") or {}).values() for d in months}):
        pts = sorted((m, ds[d]) for m, ds in (curve.get("brent") or {}).items() if d in ds)
        if pts:
            _m1y, m1v, _m2v, m6v, _m12v = _curve_points_by_offset(pts)
            if m6v is not None:
                spread_hist.append((d, m1v - m6v))
    if len(spread_hist) >= 2:
        p = charts.line_chart(spread_hist, "布伦特 M1−M6 月差时序", charts_root / "curve_spread.svg",
                              ma_window=5, unit=" 美元")
        if p is not None:
            out.append(f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='布伦特月差时序'>"
                       "<figcaption><b>布伦特 M1−M6 月差时序</b><br><span class='note'>"
                       "<span class='s6-dt-bull'>正值=升水·现货紧</span> / <span class='s6-dt-bear'>负值=贴水·过剩</span>"
                       ";周报滞后窗口内最灵敏的全球实时隐含库存代理</span></figcaption></figure>")
    else:
        out.append("<p class='note'>📈 布伦特 M1−M6 月差时序图:待积累——期货快照日频落库,"
                   "自第 2 个交易日起自动出现。</p>")
    out.append(
        "<p class='note'>新浪财经外盘期货分月合约(直连免 Key,交易日行情;已到期合约自动跳过)。"
        "月差按真实日历月差(M1+1月 / M1+5月)匹配，缺月留空防错位:"
        "<span class='s6-dt-bull'>升水(Backwardation)=现货紧俏→隐含去库·利多·绿</span>;"
        "<span class='s6-dt-bear'>贴水(Contango)=囤油套利→隐含累库·利空·红</span>。"
        "M1−M2 灵敏反映即期/库欣挤仓，M1−M6 反映中期宏观平衡，Brent−WTI 反映美油出口套利窗口。</p>")
    meta["curve_as_of"] = latest
    return "".join(out), meta


# ---- ⑤ 亚洲实盘与东亚炼化快源侧写（PAJ 日本周报 · §八 台湾成品油/LNG · 台塑化与塑化月营收） ----

# (序列, 名称, kl→展示单位换算, 展示单位, 价格语义 stock/demand, 角标): 1 kl 原油 = 6.2898 桶
_PAJ_ROWS = (
    ("CRUDE_STOCK_KL", "原油周末库存", 6.2898e-6, "百万桶", "stock", "不含洋上在库"),
    ("SEMI_STOCK_KL", "半制品+装置原料", 6.2898e-6, "百万桶", "stock", "炼厂中间缓冲"),
    ("CRUDE_RUNS_KL", "周间原油处理量", 6.2898 / 7e6, "百万桶/日", "demand", "炼厂抢货强度"),
    ("REFINERY_UTIL_PCT", "常压蒸馏实稼働率", 1.0, "%", "demand", ">90% 高负荷"),
)
_KL_BBL = 6.2898

# §八.2 台湾 MOF 品目表（tw_item，滞后 7–8 天）原油下游与亚洲能源锚
_TW_REFINED_EXPORTS = (
    ("Diesel Fuel", "柴油出口", "亚洲工业/货运裂解主力"),
    ("Gasoline", "汽油出口", "亚太出行成品油需求"),
    ("Fuel Oil", "燃料油出口", "船燃/重质油需求"),
    ("Kerosene Type Jet Fuel", "航空煤油出口", "亚太航空景气"),
)
_TW_ENERGY_IMPORTS = (
    ("Naphtha, Mineral", "轻油/石脑油进口", "乙烯裂解与化工原料需求(单月易受船期扰动，看3月均)"),
    ("Liquefied Natural Gas", "液化天然气(LNG)进口", "真实亚洲 JKM 气价×气量账单(替代北美区域天然气)"),
)

# §八.2 TWSE 月营收（tw_revenue_monthly + tw_remark_labels，滞后 ~11 天）
_TWSE_OIL_INDUSTRIES = ("油電燃氣業", "塑膠工業")
_TWSE_SPOTLIGHT = (
    ("6505", "亚洲炼化龙头 · 成品油裂解价差最直接映射"),
    ("1326", "芳烃/PTA/苯乙烯中游顺价风向标"),
    ("1301", "烯烃/PVC 基础石化景气"),
    ("1303", "聚酯/EG 与电子材料双腿"),
)
_REMARK_PLACEHOLDERS = frozenset({"", "-", "—", "無", "无", "不適用", "N/A", "n/a", "NA", "0"})
_PRICE_TYPE_BADGE = {
    "supply_tight": ("供需偏紧", "s6-ptg s6-ptg-org"),
    "cost_pass": ("顺价传导", "s6-badge"),
    "hurt": ("成本承压", "s6-ptg s6-ptg-red"),
}


def _remark_hash(text: str) -> str:
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:16]


def _load_paj(c):
    out = {}
    try:
        rows = c.execute(
            "SELECT series_id, week_end, value FROM paj_weekly "
            "WHERE value IS NOT NULL ORDER BY series_id, week_end").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    for sid, d, v in rows:
        d = _iso_date(d)
        if d is None:
            continue
        try:
            out.setdefault(str(sid), []).append((d, float(v)))
        except (TypeError, ValueError):
            continue
    return out


def _render_paj_block(paj):
    """5.1 日本 PAJ 石連週報：返回 (html, meta)。"""
    if not paj:
        return ("<h4>5.1 日本 PAJ 石連週報（亚洲周度实盘锚）</h4>"
                "<p class='note'>⏸ PAJ 石連週報尚未采集(paj 采集器经免费公开通道直连,周度)。</p>"), {}
    rows = ["<table><tr><th>序列(全国口径)</th><th>最新周</th><th>最新值</th><th>周环比</th><th>近 40 周走势</th></tr>"]
    meta = {"paj_as_of": None, "paj_jp_crude_mmb": None}
    for sid, name, div, unit, sem, badge in _PAJ_ROWS:
        s = paj.get(sid)
        if not s:
            rows.append(f"<tr><td>{_esc(name)}</td><td class='s6-na' colspan='4'>—</td></tr>")
            continue
        wk, cur = s[-1]
        base = dict(s).get((_date.fromisoformat(wk) - _td(days=7)).isoformat())
        wow = (cur - base) if base is not None else None
        spark = (f"<div class='s6-spark'>{_spark_line([v * div for _d, v in s[-40:]], w=100, h=24, stroke='#64748b', dot=True)}</div>"
                 if len(s) >= 4 else "")
        digits = 1 if unit == "%" else 2
        if wow is None:
            wow_td = "<td class='s6-na'>—</td>"
        elif sem == "stock":
            wow_td = f"<td>{_signed(wow * div, digits)}</td>"
        else:
            wow_td = f"<td>{_signed_price(wow * div, 'demand', digits)}</td>"
        rows.append(
            f"<tr><td>{_esc(name)}<span class='s6-badge'>{_esc(badge)}</span></td>"
            f"<td class='note'>{_esc(wk)}</td><td><b>{cur * div:,.{digits}f}</b> <span class='s6-unit'>{_esc(unit)}</span></td>"
            f"{wow_td}<td>{spark}</td></tr>")
        if sid == "CRUDE_STOCK_KL":
            meta["paj_as_of"], meta["paj_jp_crude_mmb"] = wk, round(cur * _KL_BBL / 1e6, 1)
        elif sid == "REFINERY_UTIL_PCT":
            meta["paj_refinery_util_pct"] = round(cur, 1)
    rows.append("</table>")
    html = (
        "<h4>5.1 日本 PAJ 石連週報（美国之外的周度官方实盘锚 · 滞后 4–5 天）</h4>"
        + "".join(rows)
        + "<p class='note'>日本石油连盟(PAJ)週報:対象周至周六截止,下周二发布(免费版次日正午),1 kl=6.2898 桶;"
        "原油周末库存<b>不含洋上在库</b>;成品油库存 2026 年起源方暂停推估。"
        "配色按价格含义：库存下降=利多·绿，炼厂处理量/稼働率上升=利多·绿。</p>"
    )
    return html, meta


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


def _render_tw_mof_oil_block(c):
    """5.2 台湾 MOF 成品油出口与石脑油/LNG 进口（直连 §八.2 tw_item，零新采集器）。"""
    wanted_x = tuple(it for it, _cn, _n in _TW_REFINED_EXPORTS)
    wanted_m = tuple(it for it, _cn, _n in _TW_ENERGY_IMPORTS)
    wanted_all = wanted_x + wanted_m
    try:
        ph = ",".join("?" * len(wanted_all))
        rows = c.execute(
            f"SELECT flow, item, month, value_usd FROM tw_item "
            f"WHERE item IN ({ph}) AND value_usd IS NOT NULL ORDER BY month",
            wanted_all,
        ).fetchall()
    except Exception:  # noqa: BLE001 旧库缺表时优雅跳过
        return "", {}
    if not rows:
        return "", {}

    by_key = {}
    for flow, item, m, v in rows:
        m = _iso_month(m)
        if m is None:
            continue
        try:
            by_key.setdefault((str(flow), str(item)), {})[m] = float(v)
        except (TypeError, ValueError):
            continue

    relevant_months = set()
    for it in wanted_x:
        relevant_months.update(by_key.get(("X", it), ()))
    for it in wanted_m:
        relevant_months.update(by_key.get(("M", it), ()))
    if not relevant_months:
        return "", {}
    lm = max(relevant_months)

    # 聚合 4 品成品油出口合计
    refined_tot = {}
    for m in sorted(relevant_months):
        vals = [by_key.get(("X", it), {}).get(m) for it in wanted_x]
        present = [v for v in vals if v is not None]
        if present:
            refined_tot[m] = sum(present)

    def _row_html(label, badge, smap, note, *, bold=False, stroke="#0284c7"):
        if not smap or lm not in smap:
            return None, None, None
        cur_v = smap[lm] / 1e8
        m3_vals = [smap[_shift_ym(lm, -k)] for k in (0, 1, 2) if _shift_ym(lm, -k) in smap]
        m3_v = (sum(m3_vals) / len(m3_vals) / 1e8) if m3_vals else None
        yoy, yoy_tag = _tw_oil_yoy(smap, lm)
        pts = [smap[m] / 1e8 for m in sorted(smap)[-36:]]
        spark = (f"<div class='s6-spark'>{_spark_line(pts, w=100, h=24, stroke=stroke, dot=True)}</div>"
                 if len(pts) >= 4 else "")
        yoy_td = (f"<td>{_signed_price(yoy, 'demand', 1, '%')} <span class='note'>{_esc(yoy_tag)}</span></td>"
                  if yoy is not None else "<td class='s6-na'>—</td>")
        nm_html = f"<b>{_esc(label)}</b>" if bold else _esc(label)
        tr_cls = " class='tot-row'" if bold else ""
        tr = (
            f"<tr{tr_cls}><td>{nm_html}<span class='s6-badge'>{_esc(badge)}</span></td>"
            f"<td><b>{cur_v:,.2f}</b></td>"
            f"<td>{'—' if m3_v is None else f'{m3_v:,.2f}'}</td>"
            f"{yoy_td}<td>{spark}</td><td class='note'>{_esc(note)}</td></tr>"
        )
        return tr, cur_v, yoy

    tbl_rows = [
        f"<table><tr><th>品目（最新月 {_esc(lm)}，亿美元）</th><th>当月</th><th>近 3 月均</th>"
        "<th>同比</th><th>近 36 月走势</th><th>炼化/能源读法</th></tr>"
    ]
    meta = {"tw_oil_as_of": lm}
    has_row = False

    tr, cur_v, yoy = _row_html(
        "成品油出口合计(4 品)", "出口总量", refined_tot,
        "柴油+汽油+燃料油+航煤合计，反映亚太炼厂出口景气与裂解利润", bold=True, stroke="#059669",
    )
    if tr:
        tbl_rows.append(tr)
        has_row = True
        meta["tw_refined_exp_100m_usd"] = round(cur_v, 2)
        if yoy is not None:
            meta["tw_refined_exp_yoy_pct"] = round(yoy, 1)

    for it, cn, note in _TW_REFINED_EXPORTS:
        tr, _cv, _yv = _row_html(cn, "成品油出口", by_key.get(("X", it), {}), note, stroke="#64748b")
        if tr:
            tbl_rows.append(tr)
            has_row = True

    for it, cn, note in _TW_ENERGY_IMPORTS:
        tr, cur_v, yoy = _row_html(
            cn, "亚洲进口", by_key.get(("M", it), {}), note,
            bold=(it == "Liquefied Natural Gas"), stroke="#d97706",
        )
        if tr:
            tbl_rows.append(tr)
            has_row = True
            if it == "Liquefied Natural Gas":
                meta["tw_lng_imp_100m_usd"] = round(cur_v, 2)
                if yoy is not None:
                    meta["tw_lng_imp_yoy_pct"] = round(yoy, 1)

    if not has_row:
        return "", {}
    tbl_rows.append("</table>")
    html = (
        "<h4>5.2 台湾 MOF 成品油出口与亚洲能源进口（直连 <a href='#ea-tw'>§八.2</a> · 次月 7–8 日发布）</h4>"
        + "".join(tbl_rows)
        + "<p class='note'>台湾财政部通关月报(<code>tw_item</code>，滞后仅 7–8 天，金额口径=量×价)："
        "同比优先取近 3 月累计同比以平滑单月油轮船期噪音（不足 3 月时退回单月同比）。"
        "成品油出口与石脑油进口反映东亚炼化景气，LNG 进口账单直接映射亚洲 JKM 气价与工业用能压力。</p>"
    )
    return html, meta


def _render_twse_oil_block(c):
    """5.3 台股炼化与塑化月营收及备注定价权信号（直连 §八.2 tw_revenue_monthly + tw_remark_labels）。"""
    try:
        ph_ind = ",".join("?" * len(_TWSE_OIL_INDUSTRIES))
        lm_row = c.execute(
            f"SELECT MAX(year_month) FROM tw_revenue_monthly WHERE industry IN ({ph_ind})",
            _TWSE_OIL_INDUSTRIES,
        ).fetchone()
    except Exception:  # noqa: BLE001 旧库缺表时优雅跳过
        return "", {}
    lm = _iso_month(lm_row[0]) if (lm_row and lm_row[0]) else None
    if not lm:
        return "", {}

    raw_rows = c.execute(
        "SELECT code, name, industry, rev_current, rev_prev_year_month, mom_pct, yoy_pct, remark "
        f"FROM tw_revenue_monthly WHERE year_month=? AND industry IN ({ph_ind}) "
        "ORDER BY COALESCE(rev_current, 0) DESC",
        (lm, *_TWSE_OIL_INDUSTRIES),
    ).fetchall()
    if not raw_rows:
        return "", {}

    # 同月跨上市/上柜按 code 去重（保留营收主行，与 twrevenue.py 口径一致）
    dedup = []
    seen = set()
    for r in raw_rows:
        code = str(r[0]).strip()
        if code in seen:
            continue
        seen.add(code)
        dedup.append((code, str(r[1] or ""), str(r[2] or ""), r[3], r[4], r[5], r[6], str(r[7] or "")))

    # 读取对应备注语义标签（缺表或空表时静默降级，不影响营收表展示）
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

    # 行业汇总 + 备注信号计数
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
        lbl = None
        if s_rem and s_rem not in _REMARK_PLACEHOLDERS:
            lbl = label_map.get((code, _remark_hash(s_rem)))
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

    meta = {
        "twse_oil_ym": lm,
        "twse_oil_tight_cnt": len(tight_hits),
        "twse_oil_cost_pass_cnt": len(pass_hits),
        "twse_oil_hurt_cnt": len(hurt_hits),
    }

    rows_html = [
        f"<table><tr><th>板块 / 核心标的（{_esc(lm)}）</th><th>当月营收(亿NT$)</th>"
        "<th>环比</th><th>同比</th><th>定价权备注信号 / 读法</th></tr>"
    ]
    for ind, meta_key, ind_note in (
        ("油電燃氣業", "twse_oil_ind_yoy_pct", "台湾炼化与燃气全行业合计(台塑化为核心权重)"),
        ("塑膠工業", "twse_plastic_ind_yoy_pct", "下游塑化全行业合计(检验油价上涨能否向下游顺价)"),
    ):
        st = ind_stats[ind]
        if st["n"] == 0:
            continue
        ind_yoy = (100.0 * (st["cur"] - st["prev"]) / st["prev"]) if st["prev"] > 0 else None
        if ind_yoy is not None:
            meta[meta_key] = round(ind_yoy, 1)
        rows_html.append(
            f"<tr class='tot-row'><td><b>{_esc(ind)}合计</b><span class='s6-badge'>{st['n']} 家</span></td>"
            f"<td><b>{st['cur'] / 1e5:,.1f}</b></td>"
            "<td class='s6-na'>—</td>"
            f"<td>{'—' if ind_yoy is None else _signed_price(ind_yoy, 'demand', 1, '%')}</td>"
            f"<td class='note'>{_esc(ind_note)}</td></tr>"
        )

    spotlight_codes = set()
    for code, role_note in _TWSE_SPOTLIGHT:
        rec = by_code.get(code)
        if not rec:
            continue
        spotlight_codes.add(code)
        if code == "6505":
            if rec["yoy"] is not None:
                meta["twse_6505_yoy_pct"] = round(rec["yoy"], 1)
            if rec["rev"] is not None:
                meta["twse_6505_rev_yi_ntd"] = round(rec["rev"] / 1e5, 1)
        lbl = rec["lbl"]
        sig_html = f"<span class='note'>{_esc(role_note)}</span>"
        if lbl and lbl["price_type"] in _PRICE_TYPE_BADGE:
            b_txt, b_cls = _PRICE_TYPE_BADGE[lbl["price_type"]]
            summary_txt = f" {_esc(lbl['reason_summary'])}" if lbl["reason_summary"] else ""
            sig_html = f"<span class='{b_cls}'>{_esc(b_txt)}</span>{summary_txt}"
        elif lbl and lbl["reason_summary"]:
            sig_html = f"<span class='note'>{_esc(lbl['reason_summary'])}</span>"
        rev_txt = "—" if rec["rev"] is None else f"{rec['rev'] / 1e5:,.1f}"
        mom_td = "<td>—</td>" if rec["mom"] is None else f"<td>{_signed_price(rec['mom'], 'demand', 1, '%')}</td>"
        yoy_td = "<td>—</td>" if rec["yoy"] is None else f"<td>{_signed_price(rec['yoy'], 'demand', 1, '%')}</td>"
        rows_html.append(
            f"<tr><td><b>{_esc(rec['code'])} {_esc(rec['name'])}</b>"
            f"<span class='s6-badge'>{_esc(rec['industry'])}</span></td>"
            f"<td><b>{rev_txt}</b></td>{mom_td}{yoy_td}<td>{sig_html}</td></tr>"
        )
    rows_html.append("</table>")

    # 行业内其余命中涨价/顺价/承压备注的代表公司（简短一行，避免信息过载）
    extra_notes = []
    for bucket in (tight_hits, pass_hits, hurt_hits):
        for rec in bucket:
            if rec["code"] in spotlight_codes:
                continue
            b_txt, b_cls = _PRICE_TYPE_BADGE[rec["lbl"]["price_type"]]
            yoy_s = f" {rec['yoy']:+.1f}%" if rec["yoy"] is not None else ""
            rs = f"：{rec['lbl']['reason_summary']}" if rec["lbl"]["reason_summary"] else ""
            extra_notes.append(
                f"<span class='{b_cls}'>{_esc(b_txt)}</span> "
                f"<b>{_esc(rec['code'])} {_esc(rec['name'])}</b>{_esc(yoy_s)}{_esc(rs)}"
            )
            if len(extra_notes) >= 4:
                break
        if len(extra_notes) >= 4:
            break

    tally_line = (
        f"<p class='note'>当期炼化+塑化有效备注信号（<code>tw_remark_labels</code>）："
        f"供需偏紧 <b>{len(tight_hits)}</b> 家 · 顺价/成本传导 <b>{len(pass_hits)}</b> 家 · "
        f"上游承压 <b>{len(hurt_hits)}</b> 家。"
        + (" 同业补充：" + "；".join(extra_notes) + "。" if extra_notes else "")
        + " 读法：台塑化高增且塑化同现「顺价/偏紧」= 成品油与化工需求共振；若仅原油涨而塑化现「承压」= 成本挤压需求。"
        " 完整全市场侧写见 <a href='#ea-tw-rev'>§八.2 台股月营收侧写</a>。</p>"
    )
    html = (
        "<h4>5.3 台股炼化与塑化月营收及定价权备注（直连 <a href='#ea-tw-rev'>§八.2</a> · 次月 11 日起可得）</h4>"
        + "".join(rows_html)
        + tally_line
    )
    return html, meta


def _render_asia_refining(c, paj):
    """⑤ 亚洲实盘与东亚炼化快源侧写（5.1 PAJ + 5.2 台湾 MOF 成品油/LNG + 5.3 TWSE 台塑化/塑化）。"""
    parts = ["<h3 id='en-asia'>⑤ 亚洲实盘与东亚炼化快源侧写（PAJ 周报 · §八 台湾成品油/LNG · 台塑化月营收）</h3>"]
    meta = {}

    paj_html, paj_meta = _render_paj_block(paj)
    parts.append(paj_html)
    meta.update(paj_meta)

    for label, fn in (
        ("5.2 台湾成品油/LNG", lambda: _render_tw_mof_oil_block(c)),
        ("5.3 台股炼化/塑化", lambda: _render_twse_oil_block(c)),
    ):
        try:
            blk, bmeta = fn()
        except Exception as e:  # noqa: BLE001 单子块异常不拖垮 PAJ 与其余章节
            print(f"[reality-console][WARN] §九⑤ {label} 渲染异常,已跳过: {type(e).__name__}: {e}")
            blk, bmeta = "", {}
        if blk:
            parts.append(blk)
            meta.update(bmeta)
    return "".join(parts), meta


# ---- ⑥ 跨境海运油轮与地缘预期交叉印证（直连既有 §一 / §二 / §七，零新增外部源） ----

_OIL_CHOKEPOINTS = (
    ("Strait of Hormuz", "霍尔木兹海峡", "全球 ~20% 海运原油咽喉"),
    ("Bab el-Mandeb Strait", "曼德海峡(红海)", "欧亚油品/苏伊士绕行锚"),
    ("Bosporus Strait", "博斯普鲁斯海峡(黑海)", "俄/哈黑海原油出海口"),
)
_CN_OIL_PORTS = (
    "port824",   # 宁波
    "port1429",  # 舟山(鱼山石化)
    "port1069",  # 青岛
    "port1070",  # 董家口
    "port273",   # 大连
    "port484",   # 惠州
    "port1409",  # 洋浦
    "port1426",  # 湛江
)


def _render_maritime_link(c):
    """汇总既有 chokepoints_daily / freight_daily / ports_daily / bond_daily 的原油运输与地缘预期脉搏。"""
    rows = []
    meta = {}

    # 1. 油轮运价 BDTI / BCTI（日频最灵敏）
    for fid, label, note in (
        ("BDTI", "原油轮运价 BDTI", "VLCC/油轮即期景气(联动美油出口与长航距绕行)"),
        ("BCTI", "成品油轮运价 BCTI", "白油/成品油跨区套利热度"),
    ):
        try:
            frows = c.execute(
                "SELECT date, value FROM freight_daily WHERE index_id=? AND value IS NOT NULL "
                "ORDER BY date", (fid,)).fetchall()
        except Exception:  # noqa: BLE001
            frows = []
        if not frows:
            continue
        st = indicators.stats(frows)
        last_d, last_v = frows[-1]
        base_d = (_date.fromisoformat(last_d) - _td(days=28)).isoformat() if _iso_date(last_d) else ""
        base_cand = [v for d, v in frows if d <= base_d]
        chg4w = (100.0 * (last_v - base_cand[-1]) / base_cand[-1]) if (base_cand and base_cand[-1]) else None
        pct = st.get("pct")
        rows.append(
            f"<tr><td>{_esc(label)}<span class='s6-badge'>§一运价</span></td>"
            f"<td class='note'>{_esc(last_d)}</td><td><b>{last_v:,.0f} 点</b></td>"
            f"<td>{'—' if chg4w is None else _signed_price(chg4w, 'demand', 1, '%')}</td>"
            f"<td>{'—' if pct is None else f'分位 {pct:.0f}%'} {_esc(st.get('status', ''))}</td>"
            f"<td class='note'>{_esc(note)}</td></tr>")
        if fid == "BDTI":
            meta["maritime_bdti"] = round(last_v, 1)
            meta["maritime_bdti_as_of"] = last_d

    # 2. 战略海峡油轮通行（近 14 日均 vs 前 14 日均）
    for pname, label, note in _OIL_CHOKEPOINTS:
        try:
            crows = c.execute(
                "SELECT date, n_tanker FROM chokepoints_daily WHERE portname=? AND n_tanker IS NOT NULL "
                "ORDER BY date", (pname,)).fetchall()
        except Exception:  # noqa: BLE001
            crows = []
        if not crows:
            continue
        last_d = crows[-1][0]
        if _iso_date(last_d) is None:
            continue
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
        rows.append(
            f"<tr><td>{_esc(label)} · 油轮<span class='s6-badge'>§一海峡</span></td>"
            f"<td class='note'>{_esc(last_d)}</td><td><b>{avg14:.1f} 艘/日</b><span class='note'>(14日均)</span></td>"
            f"<td>{'—' if chg14 is None else f'{chg14:+.1f}% (较前14日)'}</td>"
            f"<td>{'—' if pct is None else f'分位 {pct:.0f}%'} {_esc(st.get('status', ''))}</td>"
            f"<td class='note'>{_esc(note)}</td></tr>")
        if pname == "Strait of Hormuz":
            meta["maritime_hormuz_tankers_14d"] = round(avg14, 1)

    # 3. 中国 8 大核心油气港油轮挂靠（近 30 日均 + 同比，滞后仅 8–10 天，直接替代滞后月报追踪中国买盘）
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
            rows.append(
                f"<tr><td>中国 8 大油气港 · 油轮挂靠<span class='s6-badge'>§二港口</span></td>"
                f"<td class='note'>{_esc(last_d)}</td><td><b>{avg30:.1f} 艘/日</b><span class='note'>(30日均)</span></td>"
                f"<td>{'—' if yoy is None else _signed_price(yoy, 'demand', 1, '% 同比')}</td>"
                f"<td>{'—' if pct is None else f'同季分位 {pct:.0f}%'} {_esc(st.get('status', ''))}</td>"
                "<td class='note'>宁波/舟山/青岛/董家口/大连/惠州/洋浦/湛江合计(高频旁证中国原油到港买盘)</td></tr>")
            meta["maritime_cn_oil_ports_30d"] = round(avg30, 1)

    # 4. 乌克兰 2029 主权债（§七地缘预期：俄乌停火 / 俄油制裁放松的真金白银定价代理）
    try:
        brows = [
            (str(d), float(p))
            for d, p in c.execute(
                "SELECT date, price FROM bond_daily WHERE series_id='UKRBOND_2029D' "
                "AND price IS NOT NULL ORDER BY date"
            ).fetchall()
            if _iso_date(d) is not None
        ]
    except Exception:  # noqa: BLE001
        brows = []
    if len(brows) >= 2:
        last_d, price = brows[-1]
        tgt = (_date.fromisoformat(last_d) - _td(days=28)).isoformat()
        cands = [r for r in brows if r[0] <= tgt]
        base = cands[-1][1] if cands else brows[0][1]
        chg4w = (100.0 * (price - base) / base) if base else None
        rows.append(
            f"<tr><td>乌克兰 2029 主权债<span class='s6-badge'>§七地缘</span></td>"
            f"<td class='note'>{_esc(last_d)}</td><td><b>{price:.1f} 美分</b></td>"
            f"<td>{'—' if chg4w is None else f'{chg4w:+.1f}% (近4周)'}</td>"
            "<td class='note'>地缘赔率锚</td>"
            "<td class='note'>俄乌停火/俄油制裁预期晴雨表(走强=和谈升温·油价风险溢价收敛；走弱=冲突升级)</td></tr>")
        meta["geo_ukr_2029_price"] = round(price, 1)
        meta["geo_ukr_2029_as_of"] = last_d
        if chg4w is not None:
            meta["geo_ukr_2029_chg4w_pct"] = round(chg4w, 1)

    if not rows:
        return "", {}
    html = (
        "<h3 id='en-maritime'>⑥ 跨境海运油轮与地缘预期交叉印证（直连 §一海峡/运价 · §二中国油气港 · §七乌债）</h3>"
        "<table><tr><th>物理通道 / 运价 / 地缘锚</th><th>数据至</th><th>最新水平</th><th>边际变化</th><th>历史分位</th><th>读法</th></tr>"
        + "".join(rows) + "</table>"
        "<p class='note'>油轮运价与海峡/港口存在 1–2 周发布差：海峡油轮骤降若伴随 BDTI 飙升=真实断流/绕行；"
        "中国 8 大油气港挂靠走强+期货升水=亚洲实物买盘落地；乌债急升则提示关注俄油制裁放松风险。"
        "详细曲线见 <a href='#s1'>§一</a>、<a href='#s2'>§二</a> 与 <a href='#s7'>§七</a>。</p>"
    )
    return html, meta
