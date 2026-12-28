"""§九 子模块：期货期限结构(②内) + 亚洲实盘、东亚炼化与跨境油运地缘统一印证表(③) — 终极精简零信息损失版。

优化亮点：
  - ② 期货月差：支持将单日曲线快照 `curve_brent_wti.svg` 交回 Block ② 与 STEO 拆解合并为单一折叠块，
    消除主屏分散的多重折叠栏；
  - ③ 统一印证表每行新增 `日 / 周 / 月` 频度角标，彻底防止跨时间错配误判；
  - 将高船期噪音的 `轻油/石脑油进口` 移至底部拆解折叠块（主表留平滑的成品油出口合计 + LNG 进口 +
    6505 台塑化 + 台湾塑膠工業合计），主屏压至 10 行且 100% 零信息损失；
  - 输出 `maritime_hormuz_pct` 与 `maritime_bdti_chg4w_pct` 供顶部周期诊断条判定海运咽喉扰动。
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


def _freq_tag(kind, stamp):
    """频度角标（日/周/月）+ 截止期，一眼识别即时信号 vs 上月确认。"""
    lbl, cls = {"d": ("日", "en-fq-d"), "w": ("周", "en-fq-w"), "m": ("月", "en-fq-m")}[kind]
    return f"<span class='en-fq {cls}'>{lbl}</span>{_esc(stamp)}"


# ---- ② 期货隐含库存:原油期限结构与月差(布伦特 / WTI) ----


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


def _render_curve(curve, charts_root, *, defer_snapshot_fig=False):
    """渲染期货月差表与走势图。

    defer_snapshot_fig=True 时，若已产出主屏走势图，则把单日曲线快照 `curve_brent_wti.svg`
    放入 meta['_deferred_curve_fig'] 供 Block ② 与 STEO 拆解合并为同一折叠块，减少主屏折叠数量。
    """
    out = ["<h4 id='en-curve'>布伦特 / WTI 期货期限结构与月差（T+0 实时全球隐含库存）</h4>"]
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
    curve_fig = ""
    if len(ba) >= 2 and len(wa) >= 2:
        p = charts.dual_line_chart(ba, wa, ("布伦特", "WTI"),
                                   f"原油期货期限结构(行情日 {latest})",
                                   "连续合约月收盘价;近月高=现货紧(Backwardation)",
                                   charts_root / "curve_brent_wti.svg", unit=" 美元/桶")
        if p is not None:
            curve_fig = (
                f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='原油期货期限结构'>"
                "<figcaption><b>原油期货期限结构</b> <span class='note'>(蓝=布伦特 紫=WTI · "
                "右倾下行=升水现货紧 / 上行=贴水过剩)</span></figcaption></figure>"
            )

    spread_hist = []
    for d in sorted({d for months in (curve.get("brent") or {}).values() for d in months}):
        pts = sorted((m, ds[d]) for m, ds in (curve.get("brent") or {}).items() if d in ds)
        if pts:
            _m1y, m1v, _m2v, m6v, _m12v = _curve_points_by_offset(pts)
            if m6v is not None:
                spread_hist.append((d, m1v - m6v))

    spread_fig = ""
    if len(spread_hist) >= 2:
        p = charts.line_chart(spread_hist, "布伦特 M1−M6 月差时序", charts_root / "curve_spread.svg",
                              ma_window=5, unit=" 美元")
        if p is not None:
            spread_fig = (
                f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='布伦特月差时序'>"
                "<figcaption><b>布伦特 M1−M6 月差时序</b> <span class='note'>("
                "<span class='s6-dt-bull'>正=升水现货紧</span> / <span class='s6-dt-bear'>负=贴水过剩</span>"
                ")</span></figcaption></figure>"
            )

    if spread_fig:
        out.append(spread_fig)
        if curve_fig:
            if defer_snapshot_fig:
                meta["_deferred_curve_fig"] = curve_fig
                meta["_deferred_curve_label"] = f"期货曲线快照({latest})"
            else:
                out.append(
                    f"<details><summary>📈 展开行情日 {_esc(latest)} 布伦特 vs WTI 期限结构曲线快照</summary>"
                    f"{curve_fig}</details>")
    elif curve_fig:
        out.append(curve_fig)
        out.append("<p class='note'>📈 布伦特 M1−M6 月差时序图：自第 2 个交易日起自动出现。</p>")
    else:
        out.append("<p class='note'>📈 布伦特 M1−M6 月差时序图：自第 2 个交易日起自动出现。</p>")

    out.append(
        "<p class='note'><span class='s6-dt-bull'>升水=现货紧利多</span> / "
        "<span class='s6-dt-bear'>贴水=过剩利空</span> · 真实日历月差匹配 · M1−M2 测即期挤仓。</p>")
    meta["curve_as_of"] = latest
    return "".join(out), meta


# ---- ③ 亚洲实盘、东亚炼化与跨境油运地缘（10 行统一核心表 + 零信息损失拆解折叠块） ----

_PAJ_ROWS = (
    ("CRUDE_STOCK_KL", "原油周末库存", 6.2898e-6, "百万桶", "stock", "不含洋上在库"),
    ("SEMI_STOCK_KL", "半制品+装置原料", 6.2898e-6, "百万桶", "stock", "炼厂中间缓冲"),
    ("CRUDE_RUNS_KL", "周间原油处理量", 6.2898 / 7e6, "百万桶/日", "demand", "炼厂抢货强度"),
    ("REFINERY_UTIL_PCT", "常压蒸馏实稼働率", 1.0, "%", "demand", ">90% 高负荷"),
)
_KL_BBL = 6.2898

_TW_REFINED_EXPORTS = (
    ("Diesel Fuel", "柴油出口", "亚洲工业/货运裂解主力"),
    ("Gasoline", "汽油出口", "亚太出行成品油需求"),
    ("Fuel Oil", "燃料油出口", "船燃/重质油需求"),
    ("Kerosene Type Jet Fuel", "航空煤油出口", "亚太航空景气"),
)
_TW_ENERGY_IMPORTS = (
    ("Naphtha, Mineral", "轻油/石脑油进口", "乙烯裂解与化工原料需求(单月船期波动大，看近3月均)"),
    ("Liquefied Natural Gas", "液化天然气(LNG)进口", "真实亚洲 JKM 气价×气量账单(替代北美区域气)"),
)

_TWSE_OIL_INDUSTRIES = ("油電燃氣業", "塑膠工業")
_TWSE_SPOTLIGHT = (
    ("6505", "亚洲炼化龙头 · 成品油裂解价差最直接映射"),
    ("1326", "芳烃/PTA/苯乙烯中游顺价风向标"),
    ("1301", "烯烃/PVC 基础石化景气"),
)
_REMARK_PLACEHOLDERS = frozenset({"", "-", "—", "無", "无", "不適用", "N/A", "n/a", "NA", "0"})
_PRICE_TYPE_BADGE = {
    "supply_tight": ("供需偏紧", "s6-ptg s6-ptg-org"),
    "cost_pass": ("顺价传导", "s6-badge"),
    "hurt": ("成本承压", "s6-ptg s6-ptg-red"),
}

_OIL_CHOKEPOINTS = (
    ("Strait of Hormuz", "霍尔木兹海峡", "全球 ~20% 海运原油咽喉"),
    ("Bab el-Mandeb Strait", "曼德海峡(红海)", "欧亚油品/苏伊士绕行锚"),
    ("Bosporus Strait", "博斯普鲁斯海峡(黑海)", "俄/哈黑海原油出海口"),
)
_CN_OIL_PORTS = (
    "port824", "port1429", "port1069", "port1070",
    "port273", "port484", "port1409", "port1426",
)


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


def _collect_paj_rows(paj):
    """返回 (main_rows, detail_html, meta)。主表放原油库存 + 炼厂実稼働率(内嵌处理量)；折叠区放全 4 项。"""
    if not paj:
        return [], "", {}
    meta = {"paj_as_of": None, "paj_jp_crude_mmb": None}
    parsed = {}
    detail_rows = ["<table><tr><th>PAJ 序列(全国口径)</th><th>最新周</th><th>最新值</th><th>周环比</th><th>近 40 周走势</th></tr>"]
    for sid, name, div, unit, sem, badge in _PAJ_ROWS:
        s = paj.get(sid)
        if not s:
            detail_rows.append(f"<tr><td>{_esc(name)}</td><td class='s6-na' colspan='4'>—</td></tr>")
            continue
        wk, cur = s[-1]
        base = dict(s).get((_date.fromisoformat(wk) - _td(days=7)).isoformat())
        wow = (cur - base) if base is not None else None
        spark = (f"<div class='s6-spark'>{_spark_line([v * div for _d, v in s[-40:]], w=100, h=24, stroke='#64748b', dot=True)}</div>"
                 if len(s) >= 4 else "")
        digits = 1 if unit == "%" else 2
        if wow is None:
            wow_html = "—"
        elif sem == "stock":
            wow_html = _signed(wow * div, digits)
        else:
            wow_html = _signed_price(wow * div, "demand", digits)
        parsed[sid] = {
            "wk": wk, "val": cur * div, "unit": unit, "digits": digits,
            "wow_html": wow_html, "spark": spark, "badge": badge,
        }
        detail_rows.append(
            f"<tr><td>{_esc(name)}<span class='s6-badge'>{_esc(badge)}</span></td>"
            f"<td class='note'>{_esc(wk)}</td>"
            f"<td><b>{cur * div:,.{digits}f}</b> <span class='s6-unit'>{_esc(unit)}</span></td>"
            f"<td>{wow_html}</td><td>{spark}</td></tr>")
        if sid == "CRUDE_STOCK_KL":
            meta["paj_as_of"], meta["paj_jp_crude_mmb"] = wk, round(cur * _KL_BBL / 1e6, 1)
        elif sid == "REFINERY_UTIL_PCT":
            meta["paj_refinery_util_pct"] = round(cur, 1)
    detail_rows.append("</table>")

    main_rows = []
    if "CRUDE_STOCK_KL" in parsed:
        p = parsed["CRUDE_STOCK_KL"]
        main_rows.append(
            f"<tr><td>日本原油周末库存<span class='s6-badge'>PAJ</span></td>"
            f"<td class='note'>{_freq_tag('w', p['wk'])}</td>"
            f"<td><b>{p['val']:,.2f}</b> <span class='s6-unit'>百万桶</span></td>"
            f"<td>周环比 {p['wow_html']}{p['spark']}</td>"
            "<td class='note'>亚洲高频官方实盘锚(不含洋上在库;降=利多绿)</td></tr>")
    if "REFINERY_UTIL_PCT" in parsed:
        p = parsed["REFINERY_UTIL_PCT"]
        runs = parsed.get("CRUDE_RUNS_KL")
        runs_sub = (f"<div class='note'>周处理量 {runs['val']:,.2f} 百万桶/日（{runs['wow_html']}）</div>"
                    if runs else "")
        main_rows.append(
            f"<tr><td>日本炼厂実稼働率<span class='s6-badge'>PAJ</span></td>"
            f"<td class='note'>{_freq_tag('w', p['wk'])}</td>"
            f"<td><b>{p['val']:,.1f}%</b>{runs_sub}</td>"
            f"<td>周环比 {p['wow_html']}{p['spark']}</td>"
            "<td class='note'>&gt;90% 亚洲炼厂高负荷抢货(升=利多绿)</td></tr>")
    elif "CRUDE_RUNS_KL" in parsed:
        p = parsed["CRUDE_RUNS_KL"]
        main_rows.append(
            f"<tr><td>日本周间原油处理量<span class='s6-badge'>PAJ</span></td>"
            f"<td class='note'>{_freq_tag('w', p['wk'])}</td>"
            f"<td><b>{p['val']:,.2f}</b> <span class='s6-unit'>百万桶/日</span></td>"
            f"<td>周环比 {p['wow_html']}{p['spark']}</td>"
            "<td class='note'>亚洲炼厂抢货强度(升=利多绿)</td></tr>")

    detail_html = (
        "<p class='note'><b>PAJ 石連週報完整 4 项</b>（1 kl=6.2898 桶，含半制品与原油处理量）</p>"
        + "".join(detail_rows)
    )
    return main_rows, detail_html, meta


def _collect_tw_mof_rows(c):
    """返回 (main_rows, detail_html, meta)。
    主表 2 行（成品油出口合计 + LNG 进口，均平滑高信噪比）；
    高船期波动的轻油/石脑油进口 + 4 品成品油出口分项全收底部折叠块（零信息损失）。"""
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
    except Exception:  # noqa: BLE001
        return [], "", {}
    if not rows:
        return [], "", {}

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
        return [], "", {}
    lm = max(relevant_months)

    refined_tot = {}
    for m in sorted(relevant_months):
        vals = [by_key.get(("X", it), {}).get(m) for it in wanted_x]
        present = [v for v in vals if v is not None]
        if present:
            refined_tot[m] = sum(present)

    def _stats(smap):
        if not smap or lm not in smap:
            return None
        cur_v = smap[lm] / 1e8
        m3_vals = [smap[_shift_ym(lm, -k)] for k in (0, 1, 2) if _shift_ym(lm, -k) in smap]
        m3_v = (sum(m3_vals) / len(m3_vals) / 1e8) if m3_vals else None
        yoy, yoy_tag = _tw_oil_yoy(smap, lm)
        pts = [smap[m] / 1e8 for m in sorted(smap)[-36:]]
        return cur_v, m3_v, yoy, yoy_tag, pts

    main_rows = []
    meta = {"tw_oil_as_of": lm}

    # 主表行 1：成品油出口合计(4 品)
    rt = _stats(refined_tot)
    if rt:
        cur_v, m3_v, yoy, yoy_tag, pts = rt
        meta["tw_refined_exp_100m_usd"] = round(cur_v, 2)
        if yoy is not None:
            meta["tw_refined_exp_yoy_pct"] = round(yoy, 1)
        diesel_cur = by_key.get(("X", "Diesel Fuel"), {}).get(lm)
        sub_bits = [f"近3月均 {m3_v:,.2f}"] if m3_v is not None else []
        if diesel_cur is not None:
            sub_bits.append(f"主力柴油 {diesel_cur / 1e8:,.2f}")
        spark = (f"<div class='s6-spark'>{_spark_line(pts, w=100, h=24, stroke='#059669', dot=True)}</div>"
                 if len(pts) >= 4 else "")
        yoy_s = (f"{_signed_price(yoy, 'demand', 1, '%')} <span class='note'>{_esc(yoy_tag)}同比</span>"
                 if yoy is not None else "—")
        main_rows.append(
            f"<tr><td><b>台湾成品油出口合计(4 品)</b><span class='s6-badge'>§八.2</span></td>"
            f"<td class='note'>{_freq_tag('m', lm)}</td>"
            f"<td><b>{cur_v:,.2f}</b> <span class='s6-unit'>亿$</span>"
            + (f"<div class='note'>{' · '.join(sub_bits)}</div>" if sub_bits else "")
            + f"</td><td>{yoy_s}{spark}</td>"
            "<td class='note'>亚太炼厂出口景气与裂解利润月度快源(滞后7-8天)</td></tr>")

    # 主表行 2：液化天然气(LNG)进口（平滑且代表真实亚洲 JKM 能源账单）
    lng_st = _stats(by_key.get(("M", "Liquefied Natural Gas"), {}))
    if lng_st:
        cur_v, m3_v, yoy, yoy_tag, pts = lng_st
        meta["tw_lng_imp_100m_usd"] = round(cur_v, 2)
        if yoy is not None:
            meta["tw_lng_imp_yoy_pct"] = round(yoy, 1)
        spark = (f"<div class='s6-spark'>{_spark_line(pts, w=100, h=24, stroke='#d97706', dot=True)}</div>"
                 if len(pts) >= 4 else "")
        yoy_s = (f"{_signed_price(yoy, 'demand', 1, '%')} <span class='note'>{_esc(yoy_tag)}同比</span>"
                 if yoy is not None else "—")
        m3_sub = f"<div class='note'>近3月均 {m3_v:,.2f} 亿$</div>" if m3_v is not None else ""
        main_rows.append(
            f"<tr><td><b>液化天然气(LNG)进口</b><span class='s6-badge'>§八.2</span></td>"
            f"<td class='note'>{_freq_tag('m', lm)}</td>"
            f"<td><b>{cur_v:,.2f}</b> <span class='s6-unit'>亿$</span>{m3_sub}</td>"
            f"<td>{yoy_s}{spark}</td>"
            "<td class='note'>真实亚洲 JKM 气价×气量账单(替代北美区域气)</td></tr>")

    # 折叠区：4 品成品油出口分项 + 轻油/石脑油进口（单月易受船期扰动，归入拆解明细看近 3 月均）
    sub_rows = [
        f"<table><tr><th>台湾 MOF 能源品目明细（{_esc(lm)}，亿美元）</th><th>当月</th><th>近 3 月均</th>"
        "<th>同比</th><th>近 36 月走势</th><th>读法</th></tr>"
    ]
    has_sub = False
    for flow, it, cn, note in (
        *[("X", it, cn, n) for it, cn, n in _TW_REFINED_EXPORTS],
        ("M", "Naphtha, Mineral", "轻油/石脑油进口", "乙烯裂解与化工原料需求(单月船期波动大，重点看近3月均)"),
    ):
        st = _stats(by_key.get((flow, it), {}))
        if not st:
            continue
        has_sub = True
        cur_v, m3_v, yoy, yoy_tag, pts = st
        spark = (f"<div class='s6-spark'>{_spark_line(pts, w=100, h=24, stroke='#64748b', dot=True)}</div>"
                 if len(pts) >= 4 else "")
        yoy_td = (f"<td>{_signed_price(yoy, 'demand', 1, '%')} <span class='note'>{_esc(yoy_tag)}</span></td>"
                  if yoy is not None else "<td class='s6-na'>—</td>")
        sub_rows.append(
            f"<tr><td>{_esc(cn)}</td><td><b>{cur_v:,.2f}</b></td>"
            f"<td>{'—' if m3_v is None else f'{m3_v:,.2f}'}</td>{yoy_td}<td>{spark}</td>"
            f"<td class='note'>{_esc(note)}</td></tr>")
    sub_rows.append("</table>")
    detail_html = (
        "<p class='note'><b>台湾 MOF 成品油出口 4 分项与石脑油进口</b>（<code>tw_item</code>，金额口径=量×价）</p>"
        + "".join(sub_rows)
    ) if has_sub else ""
    return main_rows, detail_html, meta


def _collect_twse_rows(c):
    """返回 (main_rows, detail_html, meta)。
    主表 2 行（6505 台塑化[内嵌油電燃氣業同比] + 塑膠工業合计[内嵌备注计数与 1326 台化]），
    剔除 AI 电子材料干扰的 1303 南亞；折叠区保留完整行业汇总 + 核心炼化/塑化个股与同业备注明细。"""
    try:
        ph_ind = ",".join("?" * len(_TWSE_OIL_INDUSTRIES))
        lm_row = c.execute(
            f"SELECT MAX(year_month) FROM tw_revenue_monthly WHERE industry IN ({ph_ind})",
            _TWSE_OIL_INDUSTRIES,
        ).fetchone()
    except Exception:  # noqa: BLE001
        return [], "", {}
    lm = _iso_month(lm_row[0]) if (lm_row and lm_row[0]) else None
    if not lm:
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
            f"<td>{_lbl_html(rec_6505, '亚洲炼化龙头·成品油裂解价差最直接映射')}</td></tr>")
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


def _collect_maritime_geo_rows(c):
    """返回 (main_rows, detail_html, meta)。
    主表 4 行（BDTI[内嵌 BCTI] / 霍尔木兹油轮 / 中国 8 大油气港 / 乌克兰 2029 主权债）；
    折叠区保留 BCTI + 曼德海峡(红海) + 博斯普鲁斯海峡(黑海) 完整行。"""
    main_rows, extra_rows = [], []
    meta = {}

    freight_info = {}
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
        freight_info[fid] = (last_d, last_v, chg4w, st, label, note)
        if fid == "BDTI":
            meta["maritime_bdti"] = round(last_v, 1)
            meta["maritime_bdti_as_of"] = last_d
            if chg4w is not None:
                meta["maritime_bdti_chg4w_pct"] = round(chg4w, 1)

    if "BDTI" in freight_info:
        last_d, last_v, chg4w, st, label, note = freight_info["BDTI"]
        bcti = freight_info.get("BCTI")
        bcti_sub = f"<div class='note'>成品油轮 BCTI {bcti[1]:,.0f} 点</div>" if bcti else ""
        pct = st.get("pct")
        pct_s = "—" if pct is None else f"分位 {pct:.0f}% {_esc(st.get('status', ''))}"
        main_rows.append(
            f"<tr><td>{_esc(label)}<span class='s6-badge'>§一</span></td>"
            f"<td class='note'>{_freq_tag('d', last_d)}</td>"
            f"<td><b>{last_v:,.0f} 点</b>{bcti_sub}</td>"
            f"<td>近4周 {'—' if chg4w is None else _signed_price(chg4w, 'demand', 1, '%')} · <span class='note'>{pct_s}</span></td>"
            f"<td class='note'>{_esc(note)}</td></tr>")
    if "BCTI" in freight_info:
        last_d, last_v, chg4w, st, label, note = freight_info["BCTI"]
        pct = st.get("pct")
        pct_s = "—" if pct is None else f"分位 {pct:.0f}% {_esc(st.get('status', ''))}"
        target = extra_rows if "BDTI" in freight_info else main_rows
        target.append(
            f"<tr><td>{_esc(label)}<span class='s6-badge'>§一</span></td>"
            f"<td class='note'>{_freq_tag('d', last_d)}</td><td><b>{last_v:,.0f} 点</b></td>"
            f"<td>近4周 {'—' if chg4w is None else _signed_price(chg4w, 'demand', 1, '%')} · <span class='note'>{pct_s}</span></td>"
            f"<td class='note'>{_esc(note)}</td></tr>")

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
                "<td class='note'>宁波/舟山/青岛/董家口/大连/惠州/洋浦/湛江合计(旁证中国到港买盘)</td></tr>")
            meta["maritime_cn_oil_ports_30d"] = round(avg30, 1)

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
        main_rows.append(
            f"<tr><td>乌克兰 2029 主权债<span class='s6-badge'>§七</span></td>"
            f"<td class='note'>{_freq_tag('d', last_d)}</td><td><b>{price:.1f} 美分</b></td>"
            f"<td>{'—' if chg4w is None else f'{chg4w:+.1f}% (近4周)'}</td>"
            "<td class='note'>俄乌停火/俄油制裁预期晴雨表(走强=风险溢价收敛)</td></tr>")
        meta["geo_ukr_2029_price"] = round(price, 1)
        meta["geo_ukr_2029_as_of"] = last_d
        if chg4w is not None:
            meta["geo_ukr_2029_chg4w_pct"] = round(chg4w, 1)

    detail_html = (
        "<p class='note'><b>次要海峡与成品油轮明细</b>（完整走势见 <a href='#s1'>§一</a>、<a href='#s2'>§二</a>、<a href='#s7'>§七</a>）</p>"
        "<table><tr><th>通道 / 运价</th><th>数据至</th><th>最新水平</th><th>边际与分位</th><th>读法</th></tr>"
        + "".join(extra_rows) + "</table>"
    ) if extra_rows else ""
    return main_rows, detail_html, meta


def _render_asia_and_geo(c, paj):
    """③ 亚洲实盘、东亚炼化与跨境油运地缘统一交叉印证表（10 行） + 零信息损失拆解折叠块。"""
    groups = []
    details = []
    meta = {}

    for grp_title, fn in (
        ("▼ 日本 PAJ 周度实盘锚（滞后 4–5 天）", lambda: _collect_paj_rows(paj)),
        ("▼ 东亚炼化与亚洲能源快源（直连 <a href='#ea-tw'>§八.2</a> · 滞后 7–11 天）", lambda: _collect_tw_mof_rows(c)),
        ("__TWSE__", lambda: _collect_twse_rows(c)),
        ("▼ 跨境海运油轮与地缘预期（直连 <a href='#s1'>§一</a> · <a href='#s2'>§二</a> · <a href='#s7'>§七</a>）",
         lambda: _collect_maritime_geo_rows(c)),
    ):
        try:
            mrows, dhtml, bmeta = fn()
        except Exception as e:  # noqa: BLE001
            print(f"[reality-console][WARN] §九③ {grp_title} 渲染异常,已跳过: {type(e).__name__}: {e}")
            mrows, dhtml, bmeta = [], "", {}
        meta.update(bmeta)
        if dhtml:
            details.append(dhtml)
        if not mrows:
            continue
        if grp_title == "__TWSE__":
            if not any(t.startswith("▼ 东亚炼化") for t, _r in groups):
                groups.append(("▼ 东亚炼化与亚洲能源快源（直连 <a href='#ea-tw-rev'>§八.2</a> · 滞后 ~11 天）", mrows))
            else:
                groups[-1][1].extend(mrows)
        else:
            groups.append((grp_title, mrows))

    if not groups:
        return ("<h3 id='en-asia'>③ 亚洲实盘、东亚炼化与跨境油运地缘</h3>"
                "<p class='note'>⏸ PAJ 与站内东亚/海运联动数据尚未入库。</p>"), meta

    tbl = ["<table><tr><th>核心指标</th><th>频度 / 数据至</th><th>最新水平</th><th>边际变化</th><th>核心信号与读法</th></tr>"]
    for title, mrows in groups:
        tbl.append(f"<tr class='s6-grp'><td colspan='5'>{title}</td></tr>")
        tbl.extend(mrows)
    tbl.append("</table>")

    out = [
        "<h3 id='en-asia'>③ 亚洲实盘、东亚炼化与跨境油运地缘</h3>",
        "".join(tbl),
        "<p class='note'><span class='en-fq en-fq-d'>日</span>即时/滞后8-10天 · "
        "<span class='en-fq en-fq-w'>周</span>滞后4-5天 · <span class='en-fq en-fq-m'>月</span>上月确认(防跨频误判)。</p>",
    ]
    if details:
        out.append(
            "<details><summary>📋 展开完整拆解明细（PAJ 全项 · 台湾成品油 4 分项与石脑油 · 台股炼化/塑化同业备注 · 红海/黑海与 BCTI）</summary>"
            + "".join(details) + "</details>")
    return "".join(out), meta
