"""§九 子模块：EIA 周度原油/成品油库存时钟、3-2-1 裂解价差与现货分位、精简实体流向与 STEO 全球平衡。

纯物理范式复刻 §六：可用天数（千桶 ÷ 千桶/日，渲染时现算不落库）+ 剔除政策储备池（商业原油剔 SPR）
+ 5 年同周季节分位 + eia_steo_vintage 修订考古。
紧凑零信息损失设计：
  - ① 库存矩阵保留 4 品种（商业原油剔 SPR / 汽油 / 馏分油 / 库欣）；主屏直出商业原油 5 年季节带图，
    馏分油 5 年季节带图收纳至紧邻折叠块（仍 1:1 引用零孤儿）；
  - 实体流向精简合并：炼厂开工率、美湾 3-2-1 裂解价差（同格内嵌 Brent 现货 5 年分位）、原油产量、
    原油净进口（同格内嵌进/出口与出口同比）、汽/柴油表观消费、SPR 战略储备；
  - STEO 主屏仅铺最硬 2 行（隐含供需差、OPEC 剩余产能）；OECD 商业库存、完整产需拆解与跨月修订考古
    收纳至 Block ② 统一折叠块（并在折叠标题栏直接亮出修订结论）。
"""
from datetime import date as _date, timedelta as _td
import re

from console_ui import _esc, _spark_line
from tp import charts, indicators

_MIN_CHART_WEEKS = 52
_YEARS = 5

# 石油 5 年季节带图（均满足 1:1 零孤儿；主屏展示商业原油，馏分油收纳于折叠块）
_CHARTS = (
    ("WCESTUS1", "eia_crude_5y.svg", "美国商业原油库存(剔 SPR)· 5 年季节带", "亿桶", 1e5),
    ("WDISTUS1", "eia_distillate_5y.svg", "美国馏分油(柴油)库存 · 5 年季节带", "亿桶", 1e5),
)

# (库存序列, 名称, 可用天数分母序列(None=不适用), oil, 角标)
_STOCK_ROWS = (
    ("WCESTUS1", "商业原油(剔 SPR)", "WCRRIUS2", "oil", "可贸易缓冲"),
    ("WGTSTUS1", "车用汽油", "WGFUPUS2", "oil", "出行消费"),
    ("WDISTUS1", "馏分油(柴油)", "WDIUPUS2", "oil", "工业货运景气"),
    ("W_EPC0_SAX_YCUOK_MBBL", "库欣(WTI 交割地)", None, "oil", "交割逼仓前瞻"),
)

_ISO_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


# ---- 取数与物理口径 ----

def _iso_date(s):
    """库内日期须为严格 10 位 ISO(YYYY-MM-DD)才进入渲染：既是解析前提，也把投毒/残缺行挡在页面之外。"""
    s = str(s)
    if len(s) != 10:
        return None
    try:
        return _date.fromisoformat(s).isoformat()
    except ValueError:
        return None


def _iso_month(s):
    """期号须为严格的 YYYY-MM(01–12),否则不入渲染。"""
    s = str(s)
    return s if _ISO_MONTH_RE.match(s) else None


def _shift_ym(ym, delta):
    y, m = int(ym[:4]), int(ym[5:7]) + delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def _load_weekly(c):
    out = {}
    try:
        rows = c.execute(
            "SELECT series_id, week_end, value FROM eia_weekly "
            "WHERE value IS NOT NULL ORDER BY series_id, week_end").fetchall()
    except Exception:  # noqa: BLE001 旧库缺表时降级为空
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


def _load_steo(c):
    out = {}
    try:
        rows = c.execute(
            "SELECT series_id, period, value FROM eia_steo "
            "WHERE value IS NOT NULL ORDER BY series_id, period").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    for sid, p, v in rows:
        p = _iso_month(p)
        if p is None:
            continue
        try:
            out.setdefault(str(sid), {})[p] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def _snapshot_dates(c):
    try:
        return [d for d in (_iso_date(r[0]) for r in c.execute(
            "SELECT DISTINCT snapshot_date FROM eia_steo_vintage ORDER BY snapshot_date")) if d]
    except Exception:  # noqa: BLE001
        return []


def _nearest(series, target, tol=3):
    """序列中日期与 target 相差 ≤ tol 天的最近观测值（周度数据偶有缺周，按日期而非下标回看）。"""
    best = None
    for d, v in series:
        delta = abs((_date.fromisoformat(d) - target).days)
        if delta <= tol and (best is None or delta < best[0]):
            best = (delta, v)
    return best[1] if best else None


def _delta(series, cur_d, back_days, tol=3):
    cur = _nearest(series, cur_d, 0)
    base = _nearest(series, cur_d - _td(days=back_days), tol)
    return (cur - base) if (cur is not None and base is not None) else None


def _mean4(series, end):
    """截至 end（含）最近 4 个观测的均值。"""
    vals = [v for d, v in series if d <= end][-4:]
    return sum(vals) / len(vals) if vals else None


def days_of_supply(stock_series, flow_series):
    """可用天数 = 最新库存 ÷ 截至同周的 4 周均流量（千桶 ÷ 千桶/日 = 天；库存须为 MBBL、流量须为 MBBL/D）。"""
    if not stock_series or not flow_series:
        return None, None
    wk, stock = stock_series[-1]
    flow = _mean4(flow_series, wk)
    return (wk, stock / flow) if flow else (wk, None)


def flow_lag_days(flow_series, wk):
    """分母(流量)序列相对库存周的滞后天数：其 ≤ 库存周的最新观测距库存周的天数（同周有观测则为 0）。"""
    dates = [d for d, _v in flow_series if d <= wk]
    return (_date.fromisoformat(wk) - _date.fromisoformat(dates[-1])).days if dates else None


def _iso_week_near(w1, w2):
    """ISO 周号是否相邻(±1 周)：跨年环绕，第 1 周与第 52/53 周互为相邻。"""
    if abs(w1 - w2) <= 1:
        return True
    return (w1 <= 1 and w2 >= 52) or (w2 <= 1 and w1 >= 52)


def same_week_history(series, cur, *, years=_YEARS):
    """过去 years 个完整 ISO 年、ISO 周号与 cur 相邻(±1 周，跨年环绕)的历史值集合。"""
    cy, cw, _wd = _date.fromisoformat(cur).isocalendar()
    out = []
    for d, v in series:
        y, w, _wd = _date.fromisoformat(d).isocalendar()
        if cy - years <= y < cy and _iso_week_near(w, cw):
            out.append(v)
    return out


def seasonal_pct(series, cur, *, years=_YEARS, min_n=8):
    """5 年同周季节分位（%）；历史样本 < min_n 或最新值缺失时返回 None。"""
    hist = same_week_history(series, cur, years=years)
    cur_v = dict(series).get(cur)
    if cur_v is None or len(hist) < min_n:
        return None
    return indicators.percentile_of(cur_v, hist)


def rolling_5y_pct(series, cur, *, min_n=52):
    """非季节性绝对价格（如布伦特/WTI 现货价）的近 5 年滚动历史分位（%）。"""
    cur_v = dict(series).get(cur)
    if cur_v is None:
        return None
    cutoff = (_date.fromisoformat(cur) - _td(days=365 * _YEARS)).isoformat()
    hist = [v for d, v in series if cutoff <= d < cur]
    if len(hist) < min_n:
        return None
    return indicators.percentile_of(cur_v, hist)


def crack_spread_321_series(weekly):
    """现算美湾 3-2-1 裂解价差周度序列（$/BBL）= (2×美湾汽油 + 1×美湾超低硫柴油) × 42 / 3 − WTI。

    仅在同周三项现货价齐全时出数，不落库（1 桶 = 42 加仑）。"""
    wti = dict(weekly.get("RWTC") or ())
    gas = dict(weekly.get("EER_EPMRU_PF4_RGC_DPG") or ())
    dsl = dict(weekly.get("EER_EPD2DXL0_PF4_RGC_DPG") or ())
    common = sorted(set(wti) & set(gas) & set(dsl))
    return [(d, (2.0 * gas[d] + dsl[d]) * 42.0 / 3.0 - wti[d]) for d in common]


def _yoy4(series, end):
    """近 4 周均值 vs 去年同窗（52 周前截止）4 周均值的同比 %。"""
    cur = _mean4(series, end)
    ed = _date.fromisoformat(end)
    cands = [d for d, _v in series if abs((_date.fromisoformat(d) - (ed - _td(days=364))).days) <= 16]
    base_end = min(cands, key=lambda d: abs((_date.fromisoformat(d) - (ed - _td(days=364))).days)) if cands else None
    base = _mean4(series, base_end) if base_end else None
    return (100.0 * (cur - base) / base) if (cur is not None and base) else None


# ---- 公共配色与格式化辅助（供 eia / global_oil / __init__ 共享） ----

def _lit(pct):
    """分位告警：≤15% 红格(低库存/紧平衡)、≤35% 橙格偏紧、≥80% 浅绿(高库存宽松)。"""
    if pct is None:
        return None
    if pct <= 15:
        return "red"
    if pct <= 35:
        return "org"
    if pct >= 80:
        return "grn"
    return None


def _status_text(pct):
    if pct is None:
        return "⏳ 样本积累中"
    if pct <= 15:
        return "🔴 极低·紧平衡"
    if pct <= 35:
        return "🟠 偏低"
    if pct >= 80:
        return "🟢 宽松"
    return "⚪ 中性"


def _num(v, digits=0, suffix=""):
    return "—" if v is None else f"{v:+,.{digits}f}{suffix}"


def _signed_cls(v):
    """库存/供需差语义：负值(去库/缺口)=利多·绿(s6-dt-neg)，正值(累库/过剩)=利空·红(s6-dt-pos)。"""
    return "s6-dt-neg" if (v is not None and v < 0) else ("s6-dt-pos" if (v is not None and v > 0) else "s6-dt-0")


def _flow_cls(val, side):
    """价格含义配色(不按纯数值符号):
    - demand（消费/出口/炼厂负荷/裂解价差/期货升水/SPR 收储）：正值=利多·绿(s6-dt-bull)，负值=利空·红(s6-dt-bear)；
    - supply（原油产量/供给增量）：正值=利空·红(s6-dt-bear)，负值=利多·绿(s6-dt-bull)。"""
    if val is None or val == 0:
        return "s6-dt-0"
    bull = (val > 0) if side == "demand" else (val < 0)
    return "s6-dt-bull" if bull else "s6-dt-bear"


def _signed(v, digits=0, suffix=""):
    """库存/供需差类带符号着色（负绿正红）。"""
    if v is None:
        return "—"
    return f"<span class='s6-dt {_signed_cls(v)}'>{_num(v, digits, suffix)}</span>"


def _signed_price(v, side, digits=0, suffix=""):
    """按价格含义着色的带符号数值（demand 正绿负红 / supply 正红负绿）。"""
    if v is None:
        return "—"
    return f"<span class='s6-dt {_flow_cls(v, side)}'>{_num(v, digits, suffix)}</span>"


def _diff(a, b):
    return (a - b) if (a is not None and b is not None) else None


def _fmt_rev(v, digits=2):
    if v is None:
        return "—"
    if abs(v) < 10 ** -digits:
        return "持平"
    return f"{v:+.{digits}f}"


def _avg_over(perm, periods):
    """期均值:须该期月份齐全(季度 3 个月 / 年度 12 个月)才出数——缺月时的均值有偏,宁可留空。"""
    vals = [perm[p] for p in periods if p in perm]
    return sum(vals) / len(vals) if len(vals) == len(periods) else None


def _quarter_months(qy, q):
    """日历年 qy 第 q 季(0 起)的 3 个月:YYYY-MM 升序。"""
    return [f"{qy:04d}-{q * 3 + 1 + i:02d}" for i in range(3)]


# ---- ① 周度库存时钟（4 行主矩阵 + 原油 5 年季节带主图 + 馏分油季节带折叠） ----

def _render_stock_row(weekly, sid, name, flow_sid, kind, badge):
    na = "<td class='s6-na'>—</td>"
    head = f"<tr><td class='s6-cty'>{_esc(name)}<span class='s6-badge'>{_esc(badge)}</span></td>"
    s = weekly.get(sid)
    if not s:
        return head + na * 6 + "</tr>", {}
    wk, cur = s[-1]
    cur_d = _date.fromisoformat(wk)
    pct = seasonal_pct(s, wk)
    lit = _lit(pct)
    lvl, lvl_unit = cur / 1e5, "亿桶"
    d_unit, d_div = "万桶", 10.0
    d1 = _delta(s, cur_d, 7)
    d4 = _delta(s, cur_d, 28)
    days = lag = flow_as_of = None
    if flow_sid and weekly.get(flow_sid):
        days = days_of_supply(s, weekly[flow_sid])[1]
        lag = flow_lag_days(weekly[flow_sid], wk)
        flow_as_of = next((d for d, _v in reversed(weekly[flow_sid]) if d <= wk), None)
    lag_note = (f"<div class='s6-dt s6-dt-pos' style='text-align:left'>分母滞后 {lag / 7:.0f} 周</div>"
                if (days is not None and lag is not None and lag > 3) else "")
    spark = ""
    if len(s) >= 4:
        col = ("#dc2626" if lit == "red" else "#d97706" if lit == "org"
               else "#16a34a" if lit == "grn" else "#64748b")
        spark = f"<div class='s6-spark'>{_spark_line([v for _d, v in s[-40:]], w=100, h=24, stroke=col, dot=True)}</div>"
    ptg = (f"<span class='s6-ptg{f' s6-ptg-{lit}' if lit else ''}'>分位 {pct:.0f}%</span>"
           if pct is not None else "")
    bar = ""
    if d4 is not None and d4 != 0:
        width = min(abs(d4) / max(abs(cur) * 0.10, 1e-9) * 48.0, 48.0)
        bar = f"<div class='{'s6-bar-neg' if d4 < 0 else 's6-bar-pos'}' style='width:{width:.0f}%'></div>"
    lit_cls = f" s6-cell-{lit}" if lit else ""
    cells = (
        f"<td class='s6-cell{lit_cls}'>"
        f"<div class='s6-top'><span class='s6-val'>{lvl:,.2f}</span><span class='s6-unit'>{lvl_unit}</span></div>"
        f"<div class='s6-dt' style='text-align:left'>至 {_esc(wk[5:])}</div></td>"
        + (f"<td class='s6-cell'><div class='s6-top'><span class='s6-val'>{days:.1f}</span>"
           f"<span class='s6-unit'>天</span></div>{lag_note}</td>" if days is not None else na)
        + f"<td class='s6-cell'>{ptg}{spark}</td>"
        + (f"<td class='s6-cell'>{_signed(d1 / d_div, 0, f' {d_unit}')}</td>" if d1 is not None else na)
        + (f"<td class='s6-cell'><div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div>{bar}</div>"
           f"{_signed(d4 / d_div, 0, f' {d_unit}')}</div></td>" if d4 is not None else na)
        + f"<td class='s6-cell'>{_status_text(pct)}</td>"
    )
    return head + cells + "</tr>", {"week": wk, "level": cur, "pct": pct, "days": days, "lag": lag,
                                    "flow_as_of": flow_as_of, "d1": d1 / d_div if d1 is not None else None}


def _render_chart_fig(weekly, charts_root, spec):
    sid, fname, title, unit, div = spec
    s = weekly.get(sid) or []
    note = "灰带=5 年同周区间 · 虚线=5 年中位 · 细线=去年 · 实线=今年"
    p = (charts.seasonal_band_chart(s, title, charts_root / fname, unit=unit, div=div)
         if len(s) >= _MIN_CHART_WEEKS else None)
    if p is not None:
        return (f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='{_esc(title)}'>"
                f"<figcaption><b>{_esc(title)}</b> <span class='note'>({note}，单位:{_esc(unit)})</span></figcaption></figure>")
    return (f"<figure><figcaption><b>{_esc(title)}</b> "
            f"<span class='note'>(数据不足 {_MIN_CHART_WEEKS} 周,未绘图)</span></figcaption></figure>")


def _render_matrix_and_charts(weekly, charts_root):
    """渲染 4 品种库存矩阵 + 主屏原油 5 年季节带图 + 折叠的馏分油(柴油)季节带图（零信息损失、零孤儿 SVG）。"""
    hdr = ("<div class='s6-wrap'><table class='s6'><tr><th style='width:155px'>品种</th><th>最新库存</th>"
           "<th>可用天数</th><th>5 年同周分位</th><th>本周 Δ</th><th>近 4 周累计 Δ</th><th>状态</th></tr>")
    rows = [hdr]
    meta = {}
    for sid, name, flow_sid, kind, badge in _STOCK_ROWS:
        tr, info = _render_stock_row(weekly, sid, name, flow_sid, kind, badge)
        rows.append(tr)
        meta[sid] = info
    rows.append("</table></div>")
    out = [
        "".join(rows),
        "<p class='note'>可用天数=库存÷近4周均流量 · 红/橙格低库存告警(≤15%/≤35%) · 绿=去库利多 / 红=累库利空。</p>",
    ]
    charts_root.mkdir(parents=True, exist_ok=True)
    out.append(_render_chart_fig(weekly, charts_root, _CHARTS[0]))
    dist_info = meta.get("WDISTUS1") or {}
    dist_bits = []
    if dist_info.get("level") is not None:
        dist_bits.append(f"{dist_info['level'] / 1e5:.2f} 亿桶")
    if dist_info.get("pct") is not None:
        dist_bits.append(f"5 年分位 {dist_info['pct']:.0f}%")
    dist_sum = " · ".join(dist_bits) if dist_bits else "5 年季节带"
    dist_fig = _render_chart_fig(weekly, charts_root, _CHARTS[1])
    out.append(f"<details><summary>📈 展开美国馏分油(柴油)库存 5 年季节带图（{_esc(dist_sum)}）</summary>{dist_fig}</details>")
    return out, meta


# ---- 实体流向与裂解价差精简表（合并进/出/净进口与汽/柴油消费，新增 3-2-1 裂解价差与现货分位） ----

def _net_imports_series(imp_s, exp_s):
    """同周原油净进口 = 原油进口(WCRIMUS2) − 原油出口(WCREXUS2)（千桶/日）。"""
    exp_map = dict(exp_s or ())
    return [(d, v - exp_map[d]) for d, v in (imp_s or ()) if d in exp_map]


def _render_flows(weekly):
    rows = []
    meta = {}

    # 1. 美湾 3-2-1 裂解价差（周频炼油利润领先指标，同格附带 Brent/WTI 现货 5 年历史分位）
    crack_s = crack_spread_321_series(weekly)
    brent_s, wti_s = weekly.get("RBRTE") or [], weekly.get("RWTC") or []
    if brent_s:
        bwk, bv = brent_s[-1]
        bpct = rolling_5y_pct(brent_s, bwk)
        meta["spot_brent_usd"] = round(bv, 2)
        if bpct is not None:
            meta["spot_brent_pct_5y"] = round(bpct, 1)
    if wti_s:
        meta["spot_wti_usd"] = round(wti_s[-1][1], 2)

    if crack_s:
        wk, cur = crack_s[-1]
        d1 = _delta(crack_s, _date.fromisoformat(wk), 7)
        pct = seasonal_pct(crack_s, wk)
        pct_s = " · 分位积累中" if pct is None else f" · 5年同周分位 {pct:.0f}%"
        spot_sub = ""
        if brent_s:
            bp = meta.get("spot_brent_pct_5y")
            spot_sub = (f"<div class='note'>Brent 现货 {meta['spot_brent_usd']:.1f}$"
                        + (f"（5年分位 {bp:.0f}%）" if bp is not None else "") + "</div>")
        rows.append(
            f"<tr><td><b>美湾 3-2-1 裂解价差</b><span class='s6-badge'>领先锚</span></td>"
            f"<td class='note'>{_esc(wk)}</td>"
            f"<td><b>{cur:,.1f}</b> <span class='s6-unit'>$/桶</span>{spot_sub}</td>"
            f"<td>周环比 {_signed_price(d1, 'demand', 1, '$')}<span class='note'>{pct_s}</span></td>"
            "<td class='note'>炼油利润领先油价拐点：走阔=炼厂抢货·利多绿 / 骤塌=需求转弱</td></tr>")
        meta["crack_321_usd"] = round(cur, 2)
        meta["crack_321_as_of"] = wk
        if pct is not None:
            meta["crack_321_pct_5y"] = round(pct, 1)

    # 2. 炼厂开工率
    u = weekly.get("WPULEUS3")
    if u:
        wk, cur = u[-1]
        d1 = _delta(u, _date.fromisoformat(wk), 7)
        pct = seasonal_pct(u, wk)
        pct_s = "" if pct is None else f" · 分位 {pct:.0f}%"
        rows.append(
            f"<tr><td>炼厂开工率</td><td class='note'>{_esc(wk)}</td><td><b>{cur:.1f}%</b></td>"
            f"<td>周环比 {_signed_price(d1, 'demand', 1, 'pp')}<span class='note'>{pct_s}</span></td>"
            "<td class='note'>&gt;90%=高负荷抢货;急降多为检修/飓风</td></tr>")
        meta["refinery_util_pct"] = cur
        meta["refinery_util_d1"] = d1

    # 3. 美国原油产量
    prod = weekly.get("WCRFPUS2")
    if prod:
        wk, cur = prod[-1]
        m4, yoy = _mean4(prod, wk), _yoy4(prod, wk)
        cls = _flow_cls(yoy, "supply")
        m4_s = "—" if m4 is None else f"{m4 / 1000.0:,.2f}"
        rows.append(
            f"<tr><td>美国原油产量</td><td class='note'>{_esc(wk)}</td>"
            f"<td><b>{cur / 1000.0:,.2f}</b> <span class='s6-unit'>百万桶/日</span></td>"
            f"<td>4周均 {m4_s} · 同比 <span class='{cls}'>{_num(yoy, 1, '%')}</span></td>"
            "<td class='note'>页岩油边际供给;创新高压制油价</td></tr>")
        meta["WCRFPUS2"] = {"week": wk, "yoy4": yoy, "val_mmbd": round(cur / 1000.0, 2)}

    # 4. 美国原油净进口（合并 进口 + 出口 + 净进口 + 出口同比）
    imp_s, exp_s = weekly.get("WCRIMUS2"), weekly.get("WCREXUS2")
    net_imp = _net_imports_series(imp_s, exp_s)
    if imp_s:
        meta["WCRIMUS2"] = {"week": imp_s[-1][0], "yoy4": _yoy4(imp_s, imp_s[-1][0]),
                            "val_mmbd": round(imp_s[-1][1] / 1000.0, 2)}
    if exp_s:
        meta["WCREXUS2"] = {"week": exp_s[-1][0], "yoy4": _yoy4(exp_s, exp_s[-1][0]),
                            "val_mmbd": round(exp_s[-1][1] / 1000.0, 2)}
    if net_imp:
        wk, cur = net_imp[-1]
        d1 = _delta(net_imp, _date.fromisoformat(wk), 7)
        imp_v, exp_v = dict(imp_s)[wk] / 1000.0, dict(exp_s)[wk] / 1000.0
        exp_yoy = meta["WCREXUS2"]["yoy4"]
        exp_cls = _flow_cls(exp_yoy, "demand")
        d1_mmbd = d1 / 1000.0 if d1 is not None else None
        d1_s = _num(d1_mmbd, 2, "")
        rows.append(
            f"<tr><td>美国原油净进口(进−出)</td><td class='note'>{_esc(wk)}</td>"
            f"<td><b>{cur / 1000.0:,.2f}</b> <span class='s6-unit'>百万桶/日</span>"
            f"<div class='note'>进 {imp_v:,.2f} / 出 {exp_v:,.2f}</div></td>"
            f"<td>周环比 {d1_s} · 出口同比 <span class='{exp_cls}'>{_num(exp_yoy, 1, '%')}</span></td>"
            "<td class='note'>净进口骤降提示船期假去库;出口扩大利好 VLCC</td></tr>")
        meta["crude_net_imports_mmbd"] = round(cur / 1000.0, 2)
        if d1_mmbd is not None:
            meta["crude_net_imports_d1_mmbd"] = round(d1_mmbd, 2)
    elif exp_s or imp_s:
        for sid, name, side, note in (
            ("WCREXUS2", "美国原油出口", "demand", "出口放大=原油轮吨海里需求(直连 §一 BDTI/VLCC)"),
            ("WCRIMUS2", "美国原油进口", "supply", "进口骤降常由船期引发,用于甄别商业原油假去库"),
        ):
            s = weekly.get(sid)
            if not s:
                continue
            wk, cur = s[-1]
            m4, yoy = _mean4(s, wk), meta[sid]["yoy4"]
            cls = _flow_cls(yoy, side)
            m4_s = "—" if m4 is None else f"{m4 / 1000.0:,.2f}"
            rows.append(
                f"<tr><td>{name}</td><td class='note'>{_esc(wk)}</td>"
                f"<td><b>{cur / 1000.0:,.2f}</b> <span class='s6-unit'>百万桶/日</span></td>"
                f"<td>4周均 {m4_s} · 同比 <span class='{cls}'>{_num(yoy, 1, '%')}</span></td>"
                f"<td class='note'>{note}</td></tr>")

    # 5. 汽/柴油表观消费（双品同格）
    gas_s, dist_s = weekly.get("WGFUPUS2"), weekly.get("WDIUPUS2")
    if gas_s or dist_s:
        val_bits, yoy_bits = [], []
        wk_show = ""
        for sid, label in (("WDIUPUS2", "柴油"), ("WGFUPUS2", "汽油")):
            s = weekly.get(sid)
            if not s:
                continue
            wk, cur = s[-1]
            wk_show = max(wk_show, wk)
            yoy = _yoy4(s, wk)
            cls = _flow_cls(yoy, "demand")
            meta[sid] = {"week": wk, "yoy4": yoy, "val_mmbd": round(cur / 1000.0, 2)}
            val_bits.append(f"{label} <b>{cur / 1000.0:,.2f}</b>")
            yoy_bits.append(f"{label}同比 <span class='{cls}'>{_num(yoy, 1, '%')}</span>")
        rows.append(
            f"<tr><td>汽/柴油表观消费</td><td class='note'>{_esc(wk_show)}</td>"
            f"<td>{' · '.join(val_bits)} <span class='s6-unit'>百万桶/日</span></td>"
            f"<td>{' · '.join(yoy_bits)}</td>"
            "<td class='note'>柴油锚工业货运,汽油锚出行消费(4周均同比)</td></tr>")

    # 6. SPR 战略石油储备
    spr = weekly.get("WCSSTUS1")
    if spr:
        wk, cur = spr[-1]
        cd = _date.fromisoformat(wk)
        d1, d4 = _delta(spr, cd, 7), _delta(spr, cd, 28)
        rows.append(
            f"<tr><td>美国战略储备(SPR)<span class='s6-badge'>政策阀</span></td><td class='note'>{_esc(wk)}</td>"
            f"<td><b>{cur / 1e5:,.2f}</b> <span class='s6-unit'>亿桶</span></td>"
            f"<td>本周 {_signed_price(d1 / 10.0 if d1 is not None else None, 'demand', 0, ' 万桶')} · "
            f"近4周 {_signed_price(d4 / 10.0 if d4 is not None else None, 'demand', 0, ' 万桶')}</td>"
            "<td class='note'>收储(+)吸走商业供给·偏多绿 / 抛储(−)压价·偏空红</td></tr>")
        meta["spr_mmb"] = round(cur / 1000.0, 1)
        meta["spr_d4_mmb"] = round(d4 / 1000.0, 2) if d4 is not None else None

    if not rows:
        return "", meta
    html = (
        "<h4 id='en-flows'>美国裂解利润、炼厂与实体流向</h4>"
        "<table><tr><th>指标</th><th>最新周</th><th>最新水平</th><th>4 周均 / 同比 / 变动</th><th>读法</th></tr>"
        + "".join(rows) + "</table>"
        "<p class='note'>配色按<b>价格含义</b>：<span class='s6-dt-bull'>裂解/需求/出口/SPR收储增长=利多绿</span> · "
        "<span class='s6-dt-bear'>产量/进口增长=利空红</span>。</p>"
    )
    return html, meta


# ---- STEO 全球液体燃料供需平衡（主屏最硬 2 行；OECD 商业库存 + 产需拆解 + 修订考古入折叠） ----

def _steo_periods(steo, snaps, today):
    """聚合期：最近 4 个季度(含当季) + 当年 + 次年；标注预测期(期首月 ≥ 最新快照月)。"""
    fc_from = (snaps[-1] if snaps else today.isoformat())[:7]
    y, m = today.year, today.month
    q0 = (m - 1) // 3
    periods = []
    for k in (3, 2, 1, 0):
        qy, q = y + (q0 - k) // 4, (q0 - k) % 4
        periods.append((f"{qy}Q{q + 1}", _quarter_months(qy, q)))
    for yy in (y, y + 1):
        periods.append((f"{yy} 年", [f"{yy:04d}-{i:02d}" for i in range(1, 13)]))
    prod, cons, oecd = steo.get("PAPR_WORLD", {}), steo.get("PATC_WORLD", {}), steo.get("PASC_OECD_T3", {})
    opec_p = steo.get("COPR_OPEC", {})
    opec_sp = steo.get("COPS_OPEC", {})
    nonopec = steo.get("PAPR_NONOPEC", {})
    cols = []
    for label, months in periods:
        p, c = _avg_over(prod, months), _avg_over(cons, months)
        cols.append({
            "label": label, "months": months, "prod": p, "cons": c,
            "bal": (p - c) if (p is not None and c is not None) else None,
            "oecd": oecd.get(months[-1]),          # 期末口径:严格取该期最后一个月,缺月不出数
            "opec_prod": _avg_over(opec_p, months),
            "opec_spare": _avg_over(opec_sp, months),
            "nonopec_prod": _avg_over(nonopec, months),
            "forecast": months[0] >= fc_from,
        })
    return cols


def _render_steo(c, steo, snaps, today, *, extra_fold_html="", extra_fold_label=""):
    """渲染 STEO 核心 2 行主表 + 折叠块（含完整产需/OECD 库存/修订考古，可选附带期货曲线快照合并为 1 个折叠）。"""
    out = ["<h4 id='en-steo'>EIA STEO 全球供需平衡与 OPEC 安全垫（含 12–24 个月预测）</h4>"]
    meta = {"steo_latest_snapshot": snaps[-1] if snaps else None}
    cols = _steo_periods(steo, snaps, today)

    def _cell(v, digits=2, suffix="", *, bal=False):
        if v is None:
            return "<td>—</td>"
        if bal:
            cls = "s6-dt-neg" if v < 0 else ("s6-dt-pos" if v > 0 else "s6-dt-0")
            return f"<td><span class='{cls}' style='min-width:0'>{v:+.{digits}f}{suffix}</span></td>"
        return f"<td>{v:,.{digits}f}{suffix}</td>"

    head = "<tr><th>百万桶/日</th>" + "".join(
        f"<th>{_esc(col['label'])}{'<br><span class=\'note\'>预测</span>' if col['forecast'] else ''}</th>"
        for col in cols) + "</tr>"

    # 主屏最硬 2 行：隐含供需差（多空大方向）+ OPEC 剩余产能（地缘弹性/天花板）
    core_rows = [
        "<tr><td><b>隐含供需差(产−需)</b></td>" + "".join(_cell(col["bal"], 2, "", bal=True) for col in cols) + "</tr>",
    ]
    if any(col["opec_spare"] is not None for col in cols):
        core_rows.append(
            "<tr><td><b>OPEC 剩余产能(安全垫)</b></td>"
            + "".join(_cell(col["opec_spare"]) for col in cols) + "</tr>")

    out.append(
        f"<table>{head}{''.join(core_rows)}</table>"
        "<p class='note'>供需差<span class='s6-dt-neg'>负=去库利多</span>/<span class='s6-dt-pos'>正=累库利空</span> · "
        "OPEC 余能厚(&gt;3.5)压顶、薄(&lt;2.0)易出地缘高弹性。</p>")

    this_year, next_year = today.year, today.year + 1
    meta["steo_global_balance_mmbd"] = {
        col["label"]: (round(col["bal"], 3) if col["bal"] is not None else None)
        for col in cols if col["label"].endswith(" 年") and col["label"][:4] in (str(this_year), str(next_year))
    }
    cur_col = next((col for col in cols if col["label"] == f"{this_year} 年"), None)
    if cur_col and cur_col["opec_spare"] is not None:
        meta["steo_opec_spare_mmbd"] = round(cur_col["opec_spare"], 2)

    # 折叠详情：完整产需结构 + OECD 商业库存 + 跨月修订考古
    detail_rows = [
        "<tr><td>全球液态燃料产量</td>" + "".join(_cell(col["prod"]) for col in cols) + "</tr>",
        "<tr><td>全球液态燃料消费</td>" + "".join(_cell(col["cons"]) for col in cols) + "</tr>",
        "<tr><td>OECD 商业库存(期末,百万桶)</td>" + "".join(_cell(col["oecd"], 0) for col in cols) + "</tr>",
    ]
    if any(col["opec_prod"] is not None for col in cols):
        detail_rows.append("<tr><td>OPEC 原油产量</td>" + "".join(_cell(col["opec_prod"]) for col in cols) + "</tr>")
    if any(col["nonopec_prod"] is not None for col in cols):
        detail_rows.append("<tr><td>非 OPEC 液态燃料产量</td>" + "".join(_cell(col["nonopec_prod"]) for col in cols) + "</tr>")
    detail_tbl = f"<table>{head}{''.join(detail_rows)}</table>"

    s1 = snaps[-1] if snaps else None
    s0 = next((s for s in reversed(snaps[:-1]) if s[:7] != s1[:7]), None) if s1 else None
    if not s1 or not s0:
        rev_summary = f"月度修订幅度表:待命 · 现有快照 {len(snaps)} 份" + (f"({s1})" if s1 else "")
        rev_body = (
            f"<p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照 {len(snaps)} 份"
            + (f"({_esc(snaps[0])}→{_esc(snaps[-1])})" if snaps else "")
            + "，尚无跨月基线可比;自第二份跨月快照起自动对比。</p>"
        )
    else:
        try:
            series_map = {}
            for sid, snap, p, v in c.execute(
                    "SELECT series_id, snapshot_date, period, value FROM eia_steo_vintage "
                    "WHERE snapshot_date IN (?, ?) AND value IS NOT NULL", (s0, s1)):
                pm = _iso_month(p)
                if pm:
                    series_map.setdefault((str(sid), str(snap), pm[:4]), []).append(float(v))
        except Exception:  # noqa: BLE001
            series_map = {}

        def _avg(sid, snap, yy):
            vals = series_map.get((sid, snap, yy)) or []
            return sum(vals) / len(vals) if len(vals) == 12 else None

        def _bal(sid_p, sid_c, snap, yy):
            p, c_ = _avg(sid_p, snap, yy), _avg(sid_c, snap, yy)
            return (p - c_) if (p is not None and c_ is not None) else None

        rv_rows = ["<table><tr><th>年份</th><th>全球产量修订</th><th>全球消费修订</th><th>隐含供需差修订</th><th>解读</th></tr>"]
        sum_bits = []
        for yy in (str(this_year), str(next_year)):
            dp = _diff(_avg("PAPR_WORLD", s1, yy), _avg("PAPR_WORLD", s0, yy))
            dc = _diff(_avg("PATC_WORLD", s1, yy), _avg("PATC_WORLD", s0, yy))
            db = _diff(_bal("PAPR_WORLD", "PATC_WORLD", s1, yy), _bal("PAPR_WORLD", "PATC_WORLD", s0, yy))
            note = ("—(年度月份不齐)" if db is None else
                    "⚠️ 缺口收紧" if db < -0.05 else
                    "⚠️ 过剩扩大" if db > 0.05 else "基本持平")
            rv_rows.append(
                f"<tr><td>{yy} 年</td><td>{_fmt_rev(dp)}</td><td>{_fmt_rev(dc)}</td><td>{_fmt_rev(db)}</td>"
                f"<td class='note'>{note}</td></tr>")
            if db is not None:
                sum_bits.append(f"{yy}年 {_fmt_rev(db)} {note}")
        rv_rows.append("</table>")
        rev_summary = (" · ".join(sum_bits) if sum_bits else "年度月份不齐") + f"（{s0} → {s1}）"
        rev_body = (
            "<p class='note'><b>STEO 修订考古（本期较上期跨月快照）</b></p>"
            + "".join(rv_rows)
            + f"<p class='note'>对比基准:{_esc(s0)} → {_esc(s1)}(百万桶/日;年度须 12 个月齐全)。</p>"
        )

    fold_title = "📊 展开 STEO 完整产需/OECD 库存/修订考古"
    if extra_fold_html and extra_fold_label:
        fold_title += f" · {extra_fold_label}"
    out.append(
        f"<details><summary>{_esc(fold_title)}（{_esc(rev_summary)}）</summary>"
        + extra_fold_html + detail_tbl + rev_body + "</details>")
    return "".join(out), meta
