"""§九：全球能源供需与库存时钟（EIA 周度石油/天然气库存 + 炼厂实体流动 + STEO 全球供需与修订考古）。

纯物理范式复刻 §六：可用天数（千桶 ÷ 千桶/日，渲染时现算不落库）+ 剔除政策储备池（商业原油剔 SPR）
+ 5 年同周季节分位 + eia_steo_vintage 修订考古。
安全：全部动态字段（库内文本/日期/单位）经 _esc 转义；季节带图仅在本节内生成并即时 1:1 引用——
进入本节先清理上一轮遗留的 eia_*.svg，数据不足 52 周时不产图，杜绝孤儿图/缺失图。
"""
from datetime import date as _date, timedelta as _td
from pathlib import Path
import re

from console_ui import _esc, _safe_url, _spark_line
from tp import charts, indicators

TITLE = "九、全球能源供需与库存时钟"
_MIN_CHART_WEEKS = 52
_YEARS = 5

# (序列, 图文件名, 标题, 单位, 刻度换算除数):石油 千桶→亿桶(÷1e5),天然气 Bcf 原值
_CHARTS = (
    ("WCESTUS1", "eia_crude_5y.svg", "美国商业原油库存(剔 SPR)· 5 年季节带", "亿桶", 1e5),
    ("WDISTUS1", "eia_distillate_5y.svg", "美国馏分油(柴油)库存 · 5 年季节带", "亿桶", 1e5),
    ("NW2_EPG0_SWO_R48_BCF", "eia_natgas_5y.svg", "Lower 48 地下工作天然气库存 · 5 年季节带", "Bcf", 1.0),
)
# (库存序列, 名称, 可用天数分母序列(None=不适用), oil/gas, 角标)
_STOCK_ROWS = (
    ("WCESTUS1", "商业原油(剔 SPR)", "WCRRIUS2", "oil", "可贸易缓冲"),
    ("WGTSTUS1", "车用汽油", "WGFUPUS2", "oil", "出行消费"),
    ("WDISTUS1", "馏分油(柴油)", "WDIUPUS2", "oil", "工业货运景气"),
    ("W_EPC0_SAX_YCUOK_MBBL", "库欣(WTI 交割地)", None, "oil", "交割逼仓前瞻"),
    ("NW2_EPG0_SWO_R48_BCF", "天然气储库(Lower 48)", None, "gas", "季节性最强"),
)


# ---- 取数与物理口径 ----

def _iso_date(s):
    """库内日期须为严格 10 位 ISO(YYYY-MM-DD)才进入渲染：既是解析前提，也把投毒/残缺行挡在页面之外
    （不截断——截断会让 `2026-12-11'><script>` 伪装成合法日期混入序列）。"""
    s = str(s)
    if len(s) != 10:
        return None
    try:
        return _date.fromisoformat(s).isoformat()
    except ValueError:
        return None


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


_ISO_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _iso_month(s):
    """STEO 期号须为严格的 YYYY-MM(01–12),否则不入渲染(与周报日期闸门同样不截断、不补救)。"""
    s = str(s)
    return s if _ISO_MONTH_RE.match(s) else None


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
    """分母(流量)序列相对库存周的滞后天数：其 ≤ 库存周的最新观测距库存周的天数（同周有观测则为 0）。
    滞后时 4 周均会静默取到更早的窗口，调用方须在页面上明示而不是照常展示。"""
    dates = [d for d, _v in flow_series if d <= wk]
    return (_date.fromisoformat(wk) - _date.fromisoformat(dates[-1])).days if dates else None


def same_week_history(series, cur, *, years=_YEARS):
    """过去 years 个完整 ISO 年、ISO 周号与 cur 相邻(±1 周，跨年环绕)的历史值集合。

    年份按 ISO 年（与季节带图同口径）：跨年那几天（如 2027-01-01 属 ISO 2026-W53）不会把当年的观测
    误当历史，也不会漏掉去年同季；周号相邻判定环绕，第 1 周与第 52/53 周互为相邻。"""
    cy, cw, _wd = _date.fromisoformat(cur).isocalendar()
    out = []
    for d, v in series:
        y, w, _wd = _date.fromisoformat(d).isocalendar()
        if cy - years <= y < cy and _iso_week_near(w, cw):
            out.append(v)
    return out


def _iso_week_near(w1, w2):
    """ISO 周号是否相邻(±1 周)：跨年环绕，第 1 周与第 52/53 周互为相邻。"""
    if abs(w1 - w2) <= 1:
        return True
    return (w1 <= 1 and w2 >= 52) or (w2 <= 1 and w1 >= 52)


def seasonal_pct(series, cur, *, years=_YEARS, min_n=8):
    """5 年同周季节分位（%）；历史样本 < min_n 或最新值缺失时返回 None。"""
    hist = same_week_history(series, cur, years=years)
    cur_v = dict(series).get(cur)
    if cur_v is None or len(hist) < min_n:
        return None
    return indicators.percentile_of(cur_v, hist)


def _yoy4(series, end):
    """近 4 周均值 vs 去年同窗（52 周前截止）4 周均值的同比 %。"""
    cur = _mean4(series, end)
    ed = _date.fromisoformat(end)
    cands = [d for d, _v in series if abs((_date.fromisoformat(d) - (ed - _td(days=364))).days) <= 16]
    base_end = min(cands, key=lambda d: abs((_date.fromisoformat(d) - (ed - _td(days=364))).days)) if cands else None
    base = _mean4(series, base_end) if base_end else None
    return (100.0 * (cur - base) / base) if (cur is not None and base) else None


# ---- 渲染辅助 ----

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
    return "s6-dt-neg" if (v is not None and v < 0) else ("s6-dt-pos" if (v is not None and v > 0) else "s6-dt-0")


def _flow_cls(yoy, side):
    """流量同比配色按价格含义(与库存「去库绿·利多 / 累库红·利空」同一语义),不按数值符号:
    需求侧(demand:出口/表观消费)增长=利多→绿、下降=利空→红;供给侧(supply:原油产量)增长=利空→红、下降=利多→绿。"""
    if yoy is None or yoy == 0:
        return "s6-dt-0"
    bull = (yoy > 0) if side == "demand" else (yoy < 0)
    return "s6-dt-bull" if bull else "s6-dt-bear"


def _signed(v, digits=0, suffix=""):
    if v is None:
        return "—"
    return f"<span class='s6-dt {_signed_cls(v)}'>{_num(v, digits, suffix)}</span>"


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
    is_oil = kind == "oil"
    # 展示单位：石油类库存 千桶→亿桶(÷1e5)、Δ 千桶→万桶(÷10)；天然气保持 Bcf
    lvl, lvl_unit = (cur / 1e5, "亿桶") if is_oil else (cur, "Bcf")
    d_unit, d_div = ("万桶", 10.0) if is_oil else ("Bcf", 1.0)
    d1 = _delta(s, cur_d, 7)
    d4 = _delta(s, cur_d, 28)
    days = lag = flow_as_of = None
    if flow_sid and weekly.get(flow_sid):
        days = days_of_supply(s, weekly[flow_sid])[1]
        lag = flow_lag_days(weekly[flow_sid], wk)
        flow_as_of = next((d for d, _v in reversed(weekly[flow_sid]) if d <= wk), None)
    # 分母(流量)未覆盖到库存周:4 周均会静默取到更早窗口,必须在格内明示滞后而不是照常展示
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
        width = min(abs(d4) / max(abs(cur) * (0.10 if is_oil else 0.20), 1e-9) * 48.0, 48.0)
        bar = f"<div class='{'s6-bar-neg' if d4 < 0 else 's6-bar-pos'}' style='width:{width:.0f}%'></div>"
    lvl_txt = f"{lvl:,.2f}" if is_oil else f"{lvl:,.0f}"
    lit_cls = f" s6-cell-{lit}" if lit else ""
    cells = (
        f"<td class='s6-cell{lit_cls}'>"
        f"<div class='s6-top'><span class='s6-val'>{lvl_txt}</span><span class='s6-unit'>{lvl_unit}</span></div>"
        f"<div class='s6-dt' style='text-align:left'>至 {_esc(wk[5:])}</div></td>"
        + (f"<td class='s6-cell'><div class='s6-top'><span class='s6-val'>{days:.1f}</span>"
           f"<span class='s6-unit'>天</span></div>{lag_note}</td>" if days is not None else na)
        + f"<td class='s6-cell'>{ptg}{spark}</td>"
        + (f"<td class='s6-cell'>{_signed(d1 / d_div, 0, f' {d_unit}')}</td>" if d1 is not None else na)
        + (f"<td class='s6-cell'><div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div>{bar}</div>"
           f"{_signed(d4 / d_div, 0, f' {d_unit}')}</div></td>" if d4 is not None else na)
        + f"<td class='s6-cell'>{_status_text(pct)}</td>"
    )
    return head + cells + "</tr>", {"week": wk, "pct": pct, "days": days, "lag": lag, "flow_as_of": flow_as_of,
                                    "d1": d1 / d_div if d1 is not None else None}


def _render_matrix(weekly):
    rows = ["<div class='s6-wrap'><table class='s6'><tr><th style='width:150px'>品种</th><th>最新库存</th>"
            "<th>可用天数</th><th>5 年同周分位</th><th>本周 Δ</th><th>近 4 周累计 Δ</th><th>状态</th></tr>"]
    meta = {}
    for sid, name, flow_sid, kind, badge in _STOCK_ROWS:
        tr, info = _render_stock_row(weekly, sid, name, flow_sid, kind, badge)
        rows.append(tr)
        meta[sid] = info
    rows.append("</table></div>")
    return "".join(rows), meta


def _render_flows(weekly):
    out = ["<h3>② 炼厂抢货与实体流动晴雨表</h3>",
           "<table><tr><th>指标</th><th>最新周</th><th>最新值</th><th>4 周均</th><th>同比(4 周均)</th><th>读法</th></tr>"]
    meta = {}
    u = weekly.get("WPULEUS3")
    if u:
        wk, cur = u[-1]
        cd = _date.fromisoformat(wk)
        d1 = _delta(u, cd, 7)
        pct = seasonal_pct(u, wk)
        out.append(
            f"<tr><td>炼厂开工率</td><td class='note'>{_esc(wk)}</td><td><b>{cur:.1f}%</b></td>"
            f"<td class='note'>周环比 {_num(d1, 1, 'pp')}</td><td>{'—' if pct is None else f'分位 {pct:.0f}%'}</td>"
            "<td class='note'>&gt;90% = 炼厂抢货(与原油投入、可用天数并读);急降多为检修/飓风</td></tr>")
        meta["refinery_util_pct"] = cur
    for sid, name, side, note in (
        ("WCRFPUS2", "美国原油产量", "supply", "页岩油边际供给;创新高 = 压制油价、支撑出口"),
        ("WCREXUS2", "美国原油出口", "demand", "出口放大 = 原油轮吨海里需求(直连 §一 BDTI/VLCC)"),
        ("WGFUPUS2", "汽油表观消费", "demand", "出行需求锚(汽油可用天数分母)"),
        ("WDIUPUS2", "馏分油表观消费", "demand", "工业与货运真实景气(柴油可用天数分母)"),
    ):
        s = weekly.get(sid)
        if not s:
            continue
        wk, cur = s[-1]
        m4 = _mean4(s, wk)
        yoy = _yoy4(s, wk)
        cls = _flow_cls(yoy, side)
        out.append(
            f"<tr><td>{name}</td><td class='note'>{_esc(wk)}</td><td>{cur / 1000.0:,.2f} 百万桶/日</td>"
            f"<td>{'—' if m4 is None else f'{m4 / 1000.0:,.2f}'} 百万桶/日</td>"
            f"<td><span class='{cls}'>{_num(yoy, 1, '%')}</span></td><td class='note'>{note}</td></tr>")
        meta[sid] = {"week": wk, "yoy4": yoy}
    out.append("</table><p class='note'>流量类单位为千桶/日(MBBL/D)，展示换算为百万桶/日；"
               "同比=近 4 周均值 vs 去年同窗 4 周均值(双端平滑，免疫单周扰动)。"
               "同比配色按<b>价格含义</b>(与库存「去库绿·利多 / 累库红·利空」同一语义,而非数值符号):"
               "<span class='s6-dt-bull'>需求侧(出口/表观消费)增长=利多·绿</span>、"
               "<span class='s6-dt-bear'>下降=利空·红</span>;"
               "<span class='s6-dt-bear'>供给侧(原油产量)增长=利空·红</span>、"
               "<span class='s6-dt-bull'>下降=利多·绿</span>。</p>")
    return "".join(out), meta


def _avg_over(perm, periods):
    """期均值:须该期月份齐全(季度 3 个月 / 年度 12 个月)才出数——缺月时的均值有偏,宁可留空。"""
    vals = [perm[p] for p in periods if p in perm]
    return sum(vals) / len(vals) if len(vals) == len(periods) else None


def _quarter_months(qy, q):
    """日历年 qy 第 q 季(0 起)的 3 个月:YYYY-MM 升序。"""
    return [f"{qy:04d}-{q * 3 + 1 + i:02d}" for i in range(3)]


def _steo_periods(steo, snaps, today):
    """聚合期：最近 4 个季度(含当季) + 当年 + 次年；标注预测期(期首月 ≥ 最新快照月)。"""
    fc_from = (snaps[-1] if snaps else today.isoformat())[:7]
    y, m = today.year, today.month
    q0 = (m - 1) // 3                                   # 当季序号
    periods = []
    for k in (3, 2, 1, 0):
        qy, q = y + (q0 - k) // 4, (q0 - k) % 4
        periods.append((f"{qy}Q{q + 1}", _quarter_months(qy, q)))
    for yy in (y, y + 1):
        periods.append((f"{yy} 年", [f"{yy:04d}-{i:02d}" for i in range(1, 13)]))
    prod, cons, oecd = steo.get("PAPR_WORLD", {}), steo.get("PATC_WORLD", {}), steo.get("PASC_OECD_T3", {})
    cols = []
    for label, months in periods:
        p, c = _avg_over(prod, months), _avg_over(cons, months)
        cols.append({"label": label, "months": months, "prod": p, "cons": c,
                     "bal": (p - c) if (p is not None and c is not None) else None,
                     "oecd": oecd.get(months[-1]),          # 期末口径:严格取该期最后一个月,缺月不出数
                     "forecast": months[0] >= fc_from})
    return cols


def _render_steo(c, steo, snaps, today):
    out = ["<h3>③ EIA STEO 全球液体燃料供需平衡与修订考古</h3>"]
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
    body = (
        "<tr><td>全球液态燃料产量</td>" + "".join(_cell(col["prod"]) for col in cols) + "</tr>"
        "<tr><td>全球液态燃料消费</td>" + "".join(_cell(col["cons"]) for col in cols) + "</tr>"
        "<tr><td><b>隐含供需差(产−需)</b></td>" + "".join(_cell(col["bal"], 2, "", bal=True) for col in cols) + "</tr>"
        "<tr><td>OECD 商业库存(期末,百万桶)</td>" + "".join(_cell(col["oecd"], 0) for col in cols) + "</tr>"
    )
    out.append(
        f"<table>{head}{body}</table><p class='note'>隐含供需差 = 产量 − 消费(百万桶/日):"
        "<span class='s6-dt-neg'>负值=全球去库·利多</span> / <span class='s6-dt-pos'>正值=全球累库·利空</span>;"
        "季度与年度为月度均值(月份齐全才出数,缺月留空)。STEO 自最新快照月起为预测值，历史月含 EIA 模型估算。</p>")
    this_year, next_year = today.year, today.year + 1
    meta["steo_global_balance_mmbd"] = {
        col["label"]: (round(col["bal"], 3) if col["bal"] is not None else None)
        for col in cols if col["label"].endswith(" 年") and col["label"][:4] in (str(this_year), str(next_year))
    }

    # 修订考古：最近两期不同月份的快照
    out.append("<h3>STEO 修订考古:本期快照较上一期改了什么</h3>")
    s1 = snaps[-1] if snaps else None
    s0 = next((s for s in reversed(snaps[:-1]) if s[:7] != s1[:7]), None) if s1 else None
    if not s1 or not s0:
        out.append(
            f"<p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照 {len(snaps)} 份"
            + (f"({_esc(snaps[0])}→{_esc(snaps[-1])})" if snaps else "")
            + "，尚无跨月基线可比;STEO 每月发布后首个采集日自动追加当日快照，自第二份(跨月)起本表自动出现。</p>")
        return "".join(out), meta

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
        return sum(vals) / len(vals) if len(vals) == 12 else None    # 年度均值须凑满 12 个月

    def _bal(sid_p, sid_c, snap, yy):
        p, c_ = _avg(sid_p, snap, yy), _avg(sid_c, snap, yy)
        return (p - c_) if (p is not None and c_ is not None) else None

    rv_rows = ["<table><tr><th>年份</th><th>全球产量修订</th><th>全球消费修订</th><th>隐含供需差修订</th><th>解读</th></tr>"]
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
    rv_rows.append("</table>")
    out.append("".join(rv_rows))
    out.append(f"<p class='note'>对比基准:{_esc(s0)} → {_esc(s1)}(单位:百万桶/日;年度=当年 12 个月均值)。</p>")
    return "".join(out), meta


def _diff(a, b):
    return (a - b) if (a is not None and b is not None) else None


def _fmt_rev(v, digits=2):
    if v is None:
        return "—"
    if abs(v) < 10 ** -digits:
        return "持平"
    return f"{v:+.{digits}f}"


# ---- ④ 三机构全球供需平衡对照(EIA STEO / IEA OMR / OPEC MOMR) ----

# (oil_balance_snapshot.source, 展示名, 机构中文名)
_OIL_SOURCES = (("iea_omr", "IEA OMR", "国际能源署"), ("opec_momr", "OPEC MOMR", "石油输出国组织"))
_OIL_PERIOD_RE = re.compile(r"^\d{4}$")


def _f(v):
    """数值化：None/非数/NaN → None。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _load_oil(c):
    """oil_balance_snapshot → {source: {report_month, release_date, source_url, periods: {YYYY: {字段: 值}}}}。

    仅取各源最新一期报告(期号=发布月，严格 YYYY-MM)；年份非四位数字的行不进渲染。
    """
    try:
        rows = c.execute(
            "SELECT source, report_month, period, supply_mmbd, demand_mmbd, balance_mmbd,"
            " demand_chg_yoy_mmbd, supply_chg_yoy_mmbd, rev_balance_mmbd, key_note,"
            " evidence_quote, release_date, source_url FROM oil_balance_snapshot").fetchall()
    except Exception:  # noqa: BLE001 旧库缺表时降级为空
        return {}
    by_src = {}
    for r in rows:
        src, month, period = str(r[0]), _iso_month(r[1]), str(r[2])
        if src not in {s for s, _n, _o in _OIL_SOURCES} or month is None or not _OIL_PERIOD_RE.match(period):
            continue
        by_src.setdefault(src, {})[(month, period)] = r
    out = {}
    for src, d in by_src.items():
        latest = max(m for m, _p in d)
        rec = {"report_month": latest, "release_date": None, "source_url": None, "periods": {}}
        for (m, p), r in d.items():
            if m != latest:
                continue
            rec["release_date"] = rec["release_date"] or _iso_date(r[11])
            rec["source_url"] = rec["source_url"] or (str(r[12]) if r[12] else None)
            rec["periods"][p] = {
                "supply": _f(r[3]), "demand": _f(r[4]), "balance": _f(r[5]),
                "supply_chg": _f(r[7]), "demand_chg": _f(r[6]), "rev": _f(r[8]),
                "key_note": (str(r[9]) if r[9] else None),
            }
        out[src] = rec
    return out


def _eia_annual(steo, year):
    """EIA STEO 年度口径：某年 12 个月齐全才出年均；同比变化 = 本年均 − 上年均(两年都齐才出)。"""
    def _mean(sid, y):
        return _avg_over(steo.get(sid, {}), [f"{y:04d}-{i:02d}" for i in range(1, 13)])

    p, c_ = _mean("PAPR_WORLD", year), _mean("PATC_WORLD", year)
    pp, cc = _mean("PAPR_WORLD", year - 1), _mean("PATC_WORLD", year - 1)
    return {"supply": p, "demand": c_,
            "balance": (p - c_) if (p is not None and c_ is not None) else None,
            "supply_chg": _diff(p, pp), "demand_chg": _diff(c_, cc), "rev": None, "key_note": None}


def consensus_table(c, steo, snaps, today):
    """三机构对照纯数据(不产 HTML)：rows=机构行，by_year=各年平衡的来源数/均值/极差(≥2 家才出均值)。"""
    oil = _load_oil(c)
    years = (today.year, today.year + 1)
    rows = [{
        "key": "eia", "name": "EIA STEO", "report": snaps[-1] if snaps else None,
        "url": None, "cells": {y: _eia_annual(steo, y) for y in years},
    }]
    for key, name, _org in _OIL_SOURCES:
        rec = oil.get(key)
        rows.append({
            "key": key, "name": name,
            "report": rec["report_month"] if rec else None,
            "url": rec["source_url"] if rec else None,
            "cells": ({y: rec["periods"].get(str(y)) for y in years} if rec else {y: None for y in years}),
        })
    by_year = {}
    for y in years:
        have = [v for v in ((r["cells"][y] or {}).get("balance") for r in rows) if v is not None]
        by_year[y] = {
            **{r["key"]: (round(r["cells"][y]["balance"], 4) if (r["cells"][y] or {}).get("balance") is not None else None)
               for r in rows},
            "n_sources": len(have),
            "mean": round(sum(have) / len(have), 4) if len(have) >= 2 else None,
            "range": round(max(have) - min(have), 4) if len(have) >= 2 else None,
        }
    return rows, by_year


def _render_consensus(c, steo, snaps, today):
    rows, by_year = consensus_table(c, steo, snaps, today)
    years = sorted(by_year)
    out = ["<h3>④ 三机构全球供需平衡对照(EIA STEO · IEA OMR · OPEC MOMR)</h3>"]

    def _cell(v, side):
        if not v or (v[side] is None and v[f"{side}_chg"] is None):
            return "<td>—</td>"
        chg = v[f"{side}_chg"]
        sub = (f"<div class='s6-dt {_flow_cls(chg, side)}' style='text-align:left'>同比 {_num(chg, 1)}</div>"
               if chg is not None else "")
        return f"<td><span class='s6-val'>{'—' if v[side] is None else f'{v[side]:,.1f}'}</span>{sub}</td>"

    def _bal(v):
        if not v or v["balance"] is None:
            return "<td>—</td>"
        rev = (f"<div class='s6-dt' style='text-align:left'>较上期 {_fmt_rev(v['rev'], 1)}</div>"
               if v["rev"] is not None else "")
        return f"<td>{_signed(v['balance'], 1)}{rev}</td>"

    head = ("<tr><th rowspan='2'>机构(最新报告期)</th>"
            + "".join(f"<th colspan='3'>{y} 年</th>" for y in years) + "</tr>"
            + "<tr>" + "<th>供给</th><th>需求</th><th>隐含平衡</th>" * len(years) + "</tr>")
    body = []
    for r in rows:
        if r["report"] is None:
            tag = "—" if r["key"] == "eia" else "⏳ 月报待采集"
            body.append(f"<tr><td>{_esc(r['name'])}<br><span class='note'>{tag}</span></td>"
                        f"<td class='s6-na' colspan='{3 * len(years)}'>—</td></tr>")
            continue
        label = (f"<a href='{_esc(_safe_url(r['url']))}' target='_blank' rel='noopener noreferrer'>{_esc(r['name'])}</a>"
                 if r["url"] else _esc(r["name"]))
        stamp = (f"快照 {_esc(r['report'])}" if r["key"] == "eia" else f"{_esc(r['report'])} 期")
        note = next((r["cells"][y]["key_note"] for y in years
                     if r["cells"][y] and r["cells"][y]["key_note"]), None)
        note_html = f"<div class='note' style='max-width:280px'>{_esc(note)}</div>" if note else ""
        cells = "".join(_cell(r["cells"][y], "supply") + _cell(r["cells"][y], "demand") + _bal(r["cells"][y])
                        for y in years)
        body.append(f"<tr><td>{label}<br><span class='note'>{stamp}</span>{note_html}</td>{cells}</tr>")
    if any(by_year[y]["n_sources"] >= 2 for y in years):
        agg = "".join(
            (f"<td colspan='3'>均值 <b>{by_year[y]['mean']:+.2f}</b> ｜ 极差 {by_year[y]['range']:.2f}"
             f"({by_year[y]['n_sources']} 家)</td>") if by_year[y]["n_sources"] >= 2
            else "<td colspan='3'>—</td>" for y in years)
        body.append(f"<tr><td><b>三机构均值 / 分歧度</b><br><span class='note'>仅 ≥2 家有平衡值的年份出数</span></td>"
                    f"{agg}</tr>")
    out.append(f"<table>{head}{''.join(body)}</table>")
    out.append(
        "<p class='note'>单位:百万桶/日。三家口径不同——EIA STEO 为「全球液态燃料」产量−消费的月度年均(须 12 个月齐全);"
        "IEA OMR、OPEC MOMR 为各机构「世界石油」供需年均(仅取最新一期月报公开摘要,原文未给出的年份留空,不由代码倒推)。"
        "统计边界、定义与发布时点各异,只看方向与量级,不可视作同一口径。"
        "<span class='s6-dt-neg'>隐含平衡为负=去库·利多</span> / <span class='s6-dt-pos'>为正=累库·利空</span>;"
        "同比配色按价格含义(需求增长=利多·绿,供给增长=利空·红)。"
        "IEA/OPEC 源站有人机验证,月报正文靠投喂箱留档后自动提取。</p>")
    return "".join(out), {"consensus_balance_mmbd": {str(y): by_year[y] for y in years}}


# ---- ⑤ JODI 全球(含非 OECD)月度库存拼图 / ⑥ PAJ 日本周度锚 / ⑦ 期货期限结构 ----

# (区域码, 展示名):按 JODI 实际上报库存水平的国家选行;CN/RU 不向 JODI 披露库存水平,
# 显式保留「不公布」行以正视听(中国仅报产量/炼厂/进出口,俄罗斯已停报)
_JODI_ROWS = (
    ("CN", "中国"), ("IN", "印度"), ("SA", "沙特"), ("AE", "阿联酋"),
    ("IQ", "伊拉克"), ("RU", "俄罗斯"), ("JP", "日本"), ("KR", "韩国"),
    ("NL", "荷兰(ARA 枢纽)"), ("US", "美国(JODI 全口径)"),
)
_JODI_CHARTS = (
    ("IN", "jodi_in.svg", "印度原油期末库存 · JODI 月度"),
    ("SA", "jodi_sa.svg", "沙特原油期末库存 · JODI 月度"),
)
# (序列, 名称, kl→展示单位换算, 展示单位, 角标):1 kl 原油 = 6.2898 桶
_PAJ_ROWS = (
    ("CRUDE_STOCK_KL", "原油周末库存", 6.2898e-6, "百万桶", "不含洋上在库"),
    ("SEMI_STOCK_KL", "半制品+装置原料", 6.2898e-6, "百万桶", "炼厂中间缓冲"),
    ("CRUDE_RUNS_KL", "周间原油处理量", 6.2898 / 7e6, "百万桶/日", "炼厂抢货强度"),
    ("REFINERY_UTIL_PCT", "常压蒸馏实稼働率", 1.0, "%", "&gt;90% 高负荷"),
)
_KL_BBL = 6.2898


def _load_jodi(c):
    """jodi_stocks(CRUDEOIL×CLOSTLV) → {ref_area: [(YYYY-MM, 千桶)] 升序};月份须严格闸门。"""
    out = {}
    try:
        rows = c.execute(
            "SELECT ref_area, period, value FROM jodi_stocks "
            "WHERE energy_product='CRUDEOIL' AND flow='CLOSTLV' AND value IS NOT NULL "
            "ORDER BY ref_area, period").fetchall()
    except Exception:  # noqa: BLE001 旧库缺表时降级为空
        return {}
    for area, p, v in rows:
        p = _iso_month(p)
        if p is None:
            continue
        try:
            out.setdefault(str(area), []).append((p, float(v)))
        except (TypeError, ValueError):
            continue
    return out


def _jodi_yoy(series, cur_p):
    """最新期 vs 去年同月(±2 月内就近取;千桶差与 % 一起返回)。"""
    def _near(ym):
        if ym in dict(series):
            return dict(series)[ym]
        vals = {p: v for p, v in series if abs((int(p[:4]) * 12 + int(p[5:7]))
                                               - (int(ym[:4]) * 12 + int(ym[5:7]))) <= 2}
        return vals.get(max(vals)) if vals else None
    y, m = int(cur_p[:4]), int(cur_p[5:7])
    base_ym = f"{y - 1:04d}-{m:02d}"
    cur, base = dict(series).get(cur_p), _near(base_ym)
    if cur is None or base is None:
        return None, None
    return cur - base, (100.0 * (cur - base) / base if base else None)


def _render_jodi(jodi, charts_root):
    out = ["<h3>⑤ JODI 全球库存拼图:非 OECD 月度原油期末库存</h3>"]
    if not jodi:
        out.append("<p class='note'>⏸ JODI 世界数据库尚未采集(jodi 采集器免 Key 直连,月度)。</p>")
        return "".join(out), {}
    rows = ["<table><tr><th>国家/地区</th><th>数据至</th><th>期末库存(百万桶)</th>"
            "<th>同比 Δ(百万桶)</th><th>同比</th><th>近 36 月走势</th></tr>"]
    meta = {"jodi_as_of": None, "jodi_cn_mmb": None}
    _NO_REPORT = {"CN": "不向 JODI 公布库存", "RU": "已停报"}
    for area, name in _JODI_ROWS:
        s = jodi.get(area)
        if not s:
            tag = _NO_REPORT.get(area)
            rows.append(f"<tr><td>{_esc(name)}</td>"
                        + (f"<td class='note' colspan='5'>— ({_esc(tag)})</td>" if tag
                           else "<td class='s6-na' colspan='5'>—</td>") + "</tr>")
            continue
        cur_p, cur_v = s[-1]
        diff, pct = _jodi_yoy(s, cur_p)
        spark = f"<div class='s6-spark'>{_spark_line([v / 1000.0 for _p, v in s[-36:]], w=100, h=24, stroke='#64748b', dot=True)}</div>" if len(s) >= 4 else ""
        cls = _signed_cls(-diff if diff is not None else None)  # 去库=利多与 §九 语义一致
        d_txt = "—" if diff is None else f"<span class='s6-dt {cls}'>{diff / 1000.0:+,.0f}</span>"
        p_txt = "—" if pct is None else f"<span class='s6-dt {cls}'>{pct:+.1f}%</span>"
        rows.append(
            f"<tr><td>{_esc(name)}</td><td class='note'>{_esc(cur_p)}</td>"
            f"<td><b>{cur_v / 1000.0:,.0f}</b></td><td>{d_txt}</td><td>{p_txt}</td><td>{spark}</td></tr>")
        if area == "SA":
            meta["jodi_as_of"], meta["jodi_sa_mmb"] = cur_p, round(cur_v / 1000.0, 1)
    rows.append("</table>")
    out.append("".join(rows))
    charts_root.mkdir(parents=True, exist_ok=True)
    figs = []
    for area, fname, title in _JODI_CHARTS:
        s = [(p, v / 1000.0) for p, v in (jodi.get(area) or [])]
        p = charts.line_chart(s, title, charts_root / fname, ma_window=6, unit=" 百万桶") if len(s) >= 2 else None
        if p is not None:
            figs.append(f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='{_esc(title)}'>"
                        f"<figcaption><b>{_esc(title)}</b><br><span class='note'>单位:百万桶;各国上报滞后 1-2 月,虚线=6 月均线</span></figcaption></figure>")
    if figs:
        out.append("".join(figs))
    out.append(
        "<p class='note'>JODI-Oil 世界数据库(IEF/IEA/OPEC 等联合维护,各国官方上报,免注册):单位千桶→百万桶;"
        "同比配色按价格含义(<span class='s6-dt-bull'>去库·利多·绿</span>/<span class='s6-dt-bear'>累库·利空·红</span>)。"
        "口径提醒:各国库存含政府/战略储备(如日本 JODI≈3.4 亿桶 vs PAJ 商业口径 0.66 亿桶),"
        "美国行为跨口径对照(JODI 全口径 vs ① 商业剔 SPR)。"
        "<b>中国与俄罗斯不向 JODI 披露库存水平</b>(中国仅报产量/炼厂投入/进出口且库存变化记 0,"
        "俄罗斯已停报)——非 OECD 盲区只能靠海关进出口与港口活动旁证。"
        "§①② 看美国周度实体,本表看非 OECD 世界的水位与方向。</p>")
    return "".join(out), meta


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


def _render_paj(paj):
    out = ["<h3>⑥ 亚洲周度锚:日本 PAJ 石連週報</h3>"]
    if not paj:
        out.append("<p class='note'>⏸ PAJ 石連週報尚未采集(paj 采集器经免费公开通道直连,周度)。</p>")
        return "".join(out), {}
    rows = ["<table><tr><th>序列(全国口径)</th><th>最新周</th><th>最新值</th><th>周环比</th><th>近 40 周走势</th></tr>"]
    meta = {"paj_as_of": None, "paj_jp_crude_mmb": None}
    for sid, name, div, unit, badge in _PAJ_ROWS:
        s = paj.get(sid)
        if not s:
            rows.append(f"<tr><td>{_esc(name)}</td><td class='s6-na' colspan='4'>—</td></tr>")
            continue
        wk, cur = s[-1]
        base = dict(s).get((_date.fromisoformat(wk) - _td(days=7)).isoformat())
        wow = (cur - base) if base is not None else None
        spark = f"<div class='s6-spark'>{_spark_line([v * div for _d, v in s[-40:]], w=100, h=24, stroke='#64748b', dot=True)}</div>" if len(s) >= 4 else ""
        digits = 1 if unit == "%" else 2
        rows.append(
            f"<tr><td>{_esc(name)}<span class='s6-badge'>{badge}</span></td>"
            f"<td class='note'>{_esc(wk)}</td><td><b>{cur * div:,.{digits}f}</b> <span class='s6-unit'>{unit}</span></td>"
            + (f"<td>{_signed(wow * div, digits if unit != '%' else 1)}</td>" if wow is not None else "<td class='s6-na'>—</td>")
            + f"<td>{spark}</td></tr>")
        if sid == "CRUDE_STOCK_KL":
            meta["paj_as_of"], meta["paj_jp_crude_mmb"] = wk, round(cur * _KL_BBL / 1e6, 1)
    rows.append("</table>")
    out.append("".join(rows))
    out.append(
        "<p class='note'>日本石油连盟(PAJ)原油・石油製品供給統計週報:対象周周日至周六截止,下周二发布(免费版次日正午)。"
        "单位 kl,展示按 1 kl=6.2898 桶换算;原油周末库存<b>不含洋上在库</b>,与 JODI 日本行(含国家储备)口径不同;"
        "成品油库存 2026 年起源方暂停推估(国际局势致推计精度不保)。美国之外唯一免费高频官方原油库存锚。</p>")
    return "".join(out), meta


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
    all_dates = sorted({d for m in curve.values() for d in m.values() for d in d})
    if not all_dates:
        return None, {}
    latest = all_dates[-1]
    snaps = {}
    for prod, months in curve.items():
        pts = sorted((m, ds[latest]) for m, ds in months.items() if latest in ds)
        if pts:
            snaps[prod] = pts
    return latest, snaps


def _render_curve(curve, charts_root):
    out = ["<h3>⑦ 期货隐含库存:原油期限结构与月差(布伦特 / WTI)</h3>"]
    meta = {}
    latest, snaps = _curve_snapshot(curve)
    if not snaps:
        out.append("<p class='note'>⏸ 期货分月合约尚未采集(oilcurve 采集器直连新浪,交易日)。</p>")
        return "".join(out), meta
    names = {"brent": "ICE 布伦特", "wti": "NYMEX WTI"}
    rows = ["<table><tr><th>品种</th><th>M1(下月)</th><th>M6</th><th>M12</th><th>M1−M6 月差</th><th>期限结构</th></tr>"]
    for prod in ("brent", "wti"):
        pts = snaps.get(prod)
        if not pts or len(pts) < 2:
            rows.append(f"<tr><td>{_esc(names.get(prod, prod))}</td><td class='s6-na' colspan='5'>—</td></tr>")
            continue
        m1, m6, m12 = pts[0][1], (pts[5][1] if len(pts) >= 6 else None), (pts[11][1] if len(pts) >= 12 else None)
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
            f"<tr><td>{_esc(names.get(prod, prod))}</td><td>{m1:,.2f}</td>"
            f"<td>{'—' if m6 is None else f'{m6:,.2f}'}</td><td>{'—' if m12 is None else f'{m12:,.2f}'}</td>"
            + (f"<td>{_signed(spread, 2, ' 美元')}</td>" if spread is not None else "<td class='s6-na'>—</td>")
            + f"<td><span class='s6-dt {cls}'>{_esc(state)}</span></td></tr>")
        if prod == "brent":
            meta["curve_brent_m1m6_usd"] = round(spread, 2) if spread is not None else None
    rows.append(f"</table>")
    out.append("".join(rows))
    # 双曲线图:布伦特 vs WTI(最新行情日,自下月起)
    charts_root.mkdir(parents=True, exist_ok=True)
    ba = snaps.get("brent") or []
    wa = snaps.get("wti") or []
    if len(ba) >= 2 and len(wa) >= 2:
        p = charts.dual_line_chart(ba, wa, ("布伦特", "WTI"),
                                   f"原油期货期限结构(行情日 {latest})",
                                   "自下月起连续 12 个合约月;近月高=现货紧(Backwardation)",
                                   charts_root / "curve_brent_wti.svg", unit=" 美元/桶")
        if p is not None:
            out.append(f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='原油期货期限结构'>"
                       "<figcaption><b>原油期货期限结构</b><br><span class='note'>蓝=布伦特 橙=WTI;"
                       "曲线右倾下行=近月升水(现货紧) / 上行=贴水(过剩)</span></figcaption></figure>")
    # 月差时序:需 ≥2 个行情日才成图,冷启动期显示待积累
    spread_hist = []
    for d in sorted({d for months in (curve.get("brent") or {}).values() for d in months}):
        pts = sorted((m, ds[d]) for m, ds in (curve.get("brent") or {}).items() if d in ds)
        if len(pts) >= 6:
            spread_hist.append((d, pts[0][1] - pts[5][1]))
    if len(spread_hist) >= 2:
        p = charts.line_chart(spread_hist, "布伦特 M1−M6 月差时序", charts_root / "curve_spread.svg",
                              ma_window=5, unit=" 美元")
        if p is not None:
            out.append(f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='布伦特月差时序'>"
                       "<figcaption><b>布伦特 M1−M6 月差时序</b><br><span class='note'>"
                       "<span class='s6-dt-bull'>正值=升水·现货紧</span> / <span class='s6-dt-bear'>负值=贴水·过剩</span>"
                       ";免费库存数据的滞后窗口内,这是最灵敏的实时隐含库存代理</span></figcaption></figure>")
    else:
        out.append("<p class='note'>📈 布伦特 M1−M6 月差时序图:待积累——期货快照自本轮起日频落库,"
                   "自第 2 个交易日起自动出现。</p>")
    out.append(
        "<p class='note'>新浪财经外盘期货分月合约(直连免 Key,交易日行情;已到期合约自动跳过)。"
        "月差=近月−远月价差:<span class='s6-dt-bull'>升水(Backwardation)=市场为现货紧俏付费→隐含去库·利多</span>;"
        "<span class='s6-dt-bear'>贴水(Contango)=囤油套利→隐含累库·利空</span>。"
        "价格数据不作本库事实源,只作实体库存(①-⑥)的即时旁证。</p>")
    meta["curve_as_of"] = latest
    return "".join(out), meta


def render_energy(conn, cfg, charts_dir=None):
    """§九 入口：返回 (html_fragments, meta)。空表时返回紧凑待采集提示且不产任何 SVG。"""
    c = conn.cursor()
    charts_root = Path(charts_dir) if charts_dir is not None else charts.CHARTS_DIR
    # 清理上一轮遗留的本节图表，保证「有文件必有引用」
    if charts_root.exists():
        for pat in ("eia_*.svg", "jodi_*.svg", "curve_*.svg"):
            for p in charts_root.glob(pat):
                try:
                    p.unlink()
                except OSError:
                    pass
    weekly = _load_weekly(c)
    steo = _load_steo(c)
    snaps = _snapshot_dates(c)
    jodi = _load_jodi(c)
    paj = _load_paj(c)
    curve = _load_curve(c)
    if not weekly and not steo and not jodi and not paj and not curve:
        return [f"<h2 id='energy'>{_esc(TITLE)}</h2>",
                "<p class='note'>⏳ EIA 能源周报与 STEO 尚未采集:配置 EIA_API_KEY 后由 eia 采集器回填"
                "(docker compose run --rm --no-deps skill-runner python3 main.py run eia --backfill)。</p>"], {}
    today = _date.today()
    wk_all = [d for s in weekly.values() for d, _v in s]
    steo_all = [p for s in steo.values() for p in s]
    # 新源(JODI/PAJ/期货月差)任一有数据才扩写数据来源行;仅 EIA 时保持与历史版本逐字节一致(回归基线)
    src_note = ("<p class='note'>数据来源:美国能源信息署(EIA) Open Data API v2(周度 WPSR/天然气周报 + 月度 STEO)"
                " + JODI-Oil 世界数据库(非 OECD 月度库存) + 日本 PAJ 石連週報(亚洲周度锚)"
                " + 新浪外盘期货分月合约(期限结构)。</p>" if (jodi or paj or curve) else
                "<p class='note'>数据来源:美国能源信息署(EIA) Open Data API v2——周度石油周报 WPSR / 天然气储存周报 + 月度短期能源展望 STEO。</p>")
    H = [
        f"<h2 id='energy'>{_esc(TITLE)}</h2>",
        src_note,
        "<p class='note'>数据窗口:周报 " + (_esc(min(wk_all)) + " 至 " + (_esc(max(wk_all))) if wk_all else "—")
        + ";STEO " + (_esc(min(steo_all)) + " 至 " + (_esc(max(steo_all))) if steo_all else "—") + "(含预测期)。</p>",
    ]
    meta = {}
    if weekly:
        H.append("<h3>① 能源周度库存时钟</h3>")
        mtx, minfo = _render_matrix(weekly)
        H.append(mtx)
        H.append(
            "<p class='note'>格内:主数=期末库存(石油类 千桶→亿桶;天然气 Bcf);「可用天数」=库存 ÷ 近 4 周均流量"
            "(千桶 ÷ 千桶/日 = 天,渲染时现算不落库);「分位%」=过去 5 个完整 ISO 年同周(±1 周,跨年环绕)历史分位;"
            "红/橙格=低库存告警(≤15%/≤35%),浅绿格=高库存宽松(≥80%);微柱=近 4 周累计变化"
            "(左<b>绿</b>=去库·利多/右<b>红</b>=累库·利空,与 §六 颜色语义一致);"
            "「分母滞后 n 周」=该品种的流量序列未覆盖到库存周,可用天数按更早的 4 周均流量估算。</p>")
        last_wk = max(wk_all)
        meta.update({
            "weekly_as_of": last_wk,
            "crude_ex_spr_days": minfo["WCESTUS1"].get("days"),
            "crude_ex_spr_flow_as_of": minfo["WCESTUS1"].get("flow_as_of"),
            "crude_pct_5y": minfo["WCESTUS1"].get("pct"),
            "distillate_pct_5y": minfo["WDISTUS1"].get("pct"),
            "natgas_pct_5y": minfo["NW2_EPG0_SWO_R48_BCF"].get("pct"),
        })
        flow_html, fmeta = _render_flows(weekly)
        meta["refinery_util_pct"] = fmeta.get("refinery_util_pct")
        meta["crude_exports_yoy4_pct"] = (fmeta.get("WCREXUS2") or {}).get("yoy4")
        # 季节带图：仅 ≥52 周时生成，生成即引用（1:1）
        charts_root.mkdir(parents=True, exist_ok=True)
        figs = []
        for sid, fname, title, unit, div in _CHARTS:
            s = weekly.get(sid) or []
            note = "灰带=过去 5 年同周区间;虚线=5 年中位;细线=去年;实线=今年"
            if len(s) >= _MIN_CHART_WEEKS:
                p = charts.seasonal_band_chart(s, title, charts_root / fname, unit=unit, div=div)
            else:
                p = None
            if p is not None:
                figs.append(
                    f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='{_esc(title)}'>"
                    f"<figcaption><b>{_esc(title)}</b><br><span class='note'>{note}(单位:{_esc(unit)})</span></figcaption></figure>")
            else:
                figs.append(
                    f"<figure><figcaption><b>{_esc(title)}</b><br>"
                    f"<span class='note'>{note}(数据不足 {_MIN_CHART_WEEKS} 周,未绘图)</span></figcaption></figure>")
        H.extend(figs)
        H.append(flow_html)
    if steo:
        steo_html, smeta = _render_steo(c, steo, snaps, today)
        H.append(steo_html)
        meta.update(smeta)
    # ④ 三机构对照独立隔离：IEA/OPEC 月报快照的任何异常都不得拖垮 ①–③
    try:
        cons_html, cons_meta = _render_consensus(c, steo, snaps, today)
    except Exception as e:  # noqa: BLE001
        print(f"[reality-console][WARN] §九④ 三机构对照渲染异常,已降级为提示: {type(e).__name__}: {e}")
        cons_html = ("<h3>④ 三机构全球供需平衡对照(EIA STEO · IEA OMR · OPEC MOMR)</h3>"
                     f"<p class='warnline'>⚠️ 三机构对照本次渲染失败({type(e).__name__}),①–③ 不受影响。</p>")
        cons_meta = {}
    H.append(cons_html)
    meta.update(cons_meta)
    # ⑤⑥⑦ 同样独立隔离：JODI/PAJ/期货月差任一异常只降级自身
    for label, fn in (("⑤ JODI", lambda: _render_jodi(jodi, charts_root)),
                      ("⑥ PAJ", lambda: _render_paj(paj)),
                      ("⑦ 期货月差", lambda: _render_curve(curve, charts_root))):
        try:
            blk_html, blk_meta = fn()
        except Exception as e:  # noqa: BLE001
            print(f"[reality-console][WARN] §九{label} 渲染异常,已降级为提示: {type(e).__name__}: {e}")
            blk_html, blk_meta = f"<p class='warnline'>⚠️ {label} 本次渲染失败({type(e).__name__}),其余节不受影响。</p>", {}
        H.append(blk_html)
        meta.update(blk_meta)
    return H, meta
