"""§九 子模块：EIA STEO 全球/分国别产需历史与预测、跨月修订考古（主屏主角，镜像 §六 WASDE）
+ 美国 EIA 周报纯物理核验（整体收入底部折叠区，零干扰主屏）。

纯物理范式（零金融价格噪音、零滞后下游联动）：
  - ① 主屏：EIA STEO 全球液态燃料近期季度与今明两年总平衡（产/需/隐含供需差/OPEC 剩余产能/OECD 商业库存）
    + 按月全史至预测折线图（参考 §八 韩国 `tenday_lines_chart`，历史实盘作起点、右侧阴影标预测区）
    + 历史年度基线表（折叠收纳，零信息损失）
    + 跨月修订考古（eia_steo_vintage）+ 重点国家/阵营（美/俄/OPEC/非OPEC 产量，美/中/印 消费）拆解；
  - ② 折叠核验（美国周报）：商业原油可用天数(剔 SPR)、原油产量、原油净进口(进−出)、炼厂开工与汽柴油表观消费、
    SPR 政策阀，以及汽油/馏分油/库欣 3 项库存明细，供按需核验 STEO 预测是否兑现及排查炼厂成品油瓶颈。
"""
from datetime import date as _date, timedelta as _td
from pathlib import Path
import re

from console_ui import _esc
from tp import charts, indicators

_YEARS = 5

# 其余 3 项美国油品库存（收纳于第 ② 块折叠明细，零信息损失、不占主屏）
_EXTRA_STOCK_ROWS = (
    ("WGTSTUS1", "车用汽油", "WGFUPUS2", "出行消费"),
    ("WDISTUS1", "馏分油(柴油)", "WDIUPUS2", "工业货运景气"),
    ("W_EPC0_SAX_YCUOK_MBBL", "库欣(WTI 交割地)", None, "交割地缓冲"),
)

# STEO 核心国家/阵营产需拆解（全部单位为 million barrels per day；side 决定同比/修订配色语义）
_STEO_COUNTRY_DRIVERS = (
    ("COPR_OPEC", "OPEC 原油产量", "supply", "卡特尔实际出货"),
    ("PAPR_NONOPEC", "非 OPEC 总产量", "supply", "美/巴/加/圭亚那等增量总盘"),
    ("PAPR_US", "美国液态燃料产量", "supply", "页岩油+NGL 全球第一边际供给"),
    ("PAPR_RS", "俄罗斯液态燃料产量", "supply", "制裁与 OPEC+ 关键变量"),
    ("PATC_US", "美国液态燃料消费", "demand", "全球最大单一消费国"),
    ("PATC_CH", "中国液态燃料消费", "demand", "核心增量与炼化开工锚"),
    ("PATC_IN", "印度液态燃料消费", "demand", "新兴市场最大需求引擎"),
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


def _freq_tag(kind, stamp):
    """频度角标（日/周/月）+ 期号，防跨频混看误判。"""
    lbl = {"d": "日", "w": "周", "m": "月"}.get(kind, "")
    badge = f"<span class='en-fq en-fq-{kind}'>{lbl}</span>" if lbl else ""
    return f"{badge}{_esc(stamp)}"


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


def _yoy4(series, end):
    """近 4 周均值 vs 去年同窗（52 周前截止）4 周均值的同比 %。"""
    cur = _mean4(series, end)
    ed = _date.fromisoformat(end)
    cands = [d for d, _v in series if abs((_date.fromisoformat(d) - (ed - _td(days=364))).days) <= 16]
    base_end = min(cands, key=lambda d: abs((_date.fromisoformat(d) - (ed - _td(days=364))).days)) if cands else None
    base = _mean4(series, base_end) if base_end else None
    return (100.0 * (cur - base) / base) if (cur is not None and base) else None


# ---- 公共配色与格式化辅助 ----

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
    """库存/供需差语义：负值(去库/缺口)=偏紧·绿(s6-dt-neg)，正值(累库/过剩)=偏松·红(s6-dt-pos)。"""
    if v is None or abs(v) < 1e-9:
        return "s6-dt-0"
    return "s6-dt-neg" if v < 0 else "s6-dt-pos"


def _signed(v, digits=0, suffix=""):
    if v is None:
        return "—"
    return f"<span class='s6-dt {_signed_cls(v)}'>{v:+,.{digits}f}{suffix}</span>"


def _signed_price(v, side="demand", digits=1, suffix=""):
    """按供需物理方向上色（demand: 增=收紧绿 / 减=转松红；supply: 增=转松红 / 减=收紧绿）。"""
    if v is None:
        return "—"
    cls = _flow_cls(v, side)
    return f"<span class='s6-dt {cls}'>{v:+,.{digits}f}{suffix}</span>"


def _flow_cls(val, side):
    """实体流量同比/增减着色：side='demand'(需求/出口/收储)正=绿负=红；side='supply'(产量/进口)正=红负=绿。"""
    if val is None or abs(val) < 0.05:
        return "s6-dt-0"
    bull = (val > 0) if side == "demand" else (val < 0)
    return "s6-dt-bull" if bull else "s6-dt-bear"


def _quarter_months(y, q):
    return [f"{y:04d}-{q * 3 + k:02d}" for k in (1, 2, 3)]


def _avg_over(mp, months):
    """严格全月齐全才取均：缺任一月返回 None（防半截年/半截季误报）。"""
    vals = [mp.get(m) for m in months]
    return (sum(vals) / len(vals)) if all(v is not None for v in vals) else None


def _diff(a, b):
    return (a - b) if (a is not None and b is not None) else None


def _fmt_rev(v, *, side="balance"):
    """修订格式化：side='balance' 负=收紧绿/正=过剩红；'supply' 负=减产收紧绿/正=增产转松红；'demand' 正=增需收紧绿/负=减需转松红。"""
    if v is None:
        return "—"
    if abs(v) < 0.005:
        return "<span class='s6-dt-0'>0.00</span>"
    if side == "demand":
        cls = "s6-dt-bull" if v > 0 else "s6-dt-bear"
    else:
        cls = "s6-dt-neg" if v < 0 else "s6-dt-pos"
    return f"<span class='{cls}'>{v:+.2f}</span>"


def _net_imports_series(imp_s, exp_s):
    """原油净进口（进 − 出，MBBL/D），仅在同周两项均存在时计算。"""
    if not imp_s or not exp_s:
        return []
    em = dict(exp_s)
    return [(d, v - em[d]) for d, v in imp_s if d in em]


# ---- ① STEO 全球/分国别供需预测与修订考古（绝对主角，镜像 §六 WASDE） ----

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
    opec_sp = steo.get("COPS_OPEC", {})
    cols = []
    for label, months in periods:
        p, c_ = _avg_over(prod, months), _avg_over(cons, months)
        drv = {sid: _avg_over(steo.get(sid, {}), months) for sid, *_ in _STEO_COUNTRY_DRIVERS}
        cols.append({
            "label": label, "months": months, "prod": p, "cons": c_,
            "bal": (p - c_) if (p is not None and c_ is not None) else None,
            "oecd": oecd.get(months[-1]),          # 期末口径:严格取该期最后一个月,缺月不出数
            "opec_spare": _avg_over(opec_sp, months),
            "drivers": drv,
            "forecast": months[0] >= fc_from,
        })
    return cols


def _steo_history_years(steo, today, *, max_years=8):
    """汇总库内早于当年的完整历史年度（默认最多近 8 个历史年，升序），供与今明两年预测同表对照。"""
    prod, cons = steo.get("PAPR_WORLD", {}), steo.get("PATC_WORLD", {})
    oecd, opec_sp = steo.get("PASC_OECD_T3", {}), steo.get("COPS_OPEC", {})
    cand_years = sorted({
        int(p[:4]) for mp in (prod, cons, oecd) for p in mp if int(p[:4]) < today.year
    })
    cols = []
    for yy in cand_years:
        months = [f"{yy:04d}-{i:02d}" for i in range(1, 13)]
        p, c_ = _avg_over(prod, months), _avg_over(cons, months)
        oc = oecd.get(f"{yy:04d}-12")
        if p is None and c_ is None and oc is None:
            continue
        cols.append({
            "label": f"{yy} 年",
            "months": months,
            "prod": p,
            "cons": c_,
            "bal": (p - c_) if (p is not None and c_ is not None) else None,
            "oecd": oc,
            "opec_spare": _avg_over(opec_sp, months),
            "forecast": False,
        })
    return cols[-max_years:]


def _steo_balance_table(cols):
    """渲染标准 4–5 行 STEO 全球平衡表（产/需/隐含供需差/[OPEC剩余产能]/OECD期末库存）。"""
    def _cell(v, digits=2, suffix="", *, bal=False):
        if v is None:
            return "<td>—</td>"
        if bal:
            cls = "s6-dt-neg" if v < 0 else ("s6-dt-pos" if v > 0 else "s6-dt-0")
            return f"<td><span class='{cls}' style='min-width:0'>{v:+.{digits}f}{suffix}</span></td>"
        return f"<td>{v:,.{digits}f}{suffix}</td>"

    head = "<tr><th>百万桶/日（库存为百万桶）</th>" + "".join(
        f"<th>{_esc(col['label'])}{'<br><span class=\'note\'>预测</span>' if col['forecast'] else ''}</th>"
        for col in cols) + "</tr>"
    rows = [
        "<tr><td>全球液态燃料产量</td>" + "".join(_cell(col["prod"]) for col in cols) + "</tr>",
        "<tr><td>全球液态燃料消费</td>" + "".join(_cell(col["cons"]) for col in cols) + "</tr>",
        "<tr><td><b>隐含供需差(产−需)</b></td>" + "".join(_cell(col["bal"], 2, "", bal=True) for col in cols) + "</tr>",
    ]
    if any(col["opec_spare"] is not None for col in cols):
        rows.append(
            "<tr><td><b>OPEC 剩余产能(安全垫)</b></td>"
            + "".join(_cell(col["opec_spare"]) for col in cols) + "</tr>")
    rows.append(
        "<tr><td>OECD 商业库存(期末,百万桶)</td>" + "".join(_cell(col["oecd"], 0) for col in cols) + "</tr>")
    return f"<table>{head}{''.join(rows)}</table>", head, _cell


def _steo_forecast_shade(all_months, fc_from):
    """计算预测区高亮区间 (start_ym, end_ym, label)；无历史或无预测段时返回 None。"""
    if not all_months:
        return None
    fc_months = [m for m in all_months if m >= fc_from]
    if not fc_months:
        return None
    fc_start, last_m = fc_months[0], all_months[-1]
    if fc_start <= all_months[0] or last_m <= fc_start:
        return None
    return (fc_start, last_m, f"预测({fc_start} 起)")


def _render_steo_charts(steo, snaps, today, charts_dir):
    """参考 §八 韩国月度折线图范式（charts.tenday_lines_chart + shade 预测高亮）：
    将 STEO 全球 5 项核心指标自库内最早历史月（如 2018-01）起按月绘至未来预测末月。"""
    if charts_dir is None:
        return []
    charts_root = Path(charts_dir)
    fc_from = (snaps[-1] if snaps else today.isoformat())[:7]

    prod_mp = steo.get("PAPR_WORLD") or {}
    cons_mp = steo.get("PATC_WORLD") or {}
    spare_mp = steo.get("COPS_OPEC") or {}
    oecd_mp = steo.get("PASC_OECD_T3") or {}

    prod_pts = sorted(prod_mp.items())
    cons_pts = sorted(cons_mp.items())
    bal_pts = [(m, prod_mp[m] - cons_mp[m]) for m in sorted(set(prod_mp) & set(cons_mp))]
    spare_pts = sorted(spare_mp.items())
    oecd_pts = sorted(oecd_mp.items())

    out = []

    def _emit(fname, alt, series_map, title, **kw):
        months = sorted({m for pts in series_map.values() for m, _v in pts})
        shade = _steo_forecast_shade(months, fc_from)
        if charts.tenday_lines_chart(series_map, title, charts_root / fname, shade=shade, **kw):
            out.append(f"<figure><img src='charts/{fname}' alt='{_esc(alt)}' loading='lazy'></figure>")

    sd_map = {k: v for k, v in (("全球产量", prod_pts), ("全球消费", cons_pts)) if v}
    if sd_map:
        _emit(
            "eia_steo_supply_demand.svg",
            "STEO 全球液态燃料月度：产量 vs 消费",
            sd_map,
            "STEO 全球液态燃料月度：产量 vs 消费(百万桶/日)",
            colors=("#2563eb", "#dc2626"),
            y_fmt=lambda v: f"{v:.1f}",
            end_fmt=lambda _d, v: f"{v:.1f}",
        )

    if bal_pts:
        _emit(
            "eia_steo_balance.svg",
            "STEO 全球隐含供需差月度(产−需)",
            {"隐含供需差(产−需)": bal_pts},
            "STEO 全球隐含供需差月度：产−需(百万桶/日，负=去库/正=累库)",
            legend=False,
            color="#2563eb",
            y_fmt=lambda v: f"{v:+.1f}",
            end_fmt=lambda _d, v: f"{v:+.2f}",
            ref_lines=((0.0, "#64748b", "0 平衡"),),
            y_include=(0.0,),
        )

    if spare_pts:
        _emit(
            "eia_steo_opec_spare.svg",
            "STEO OPEC 剩余产能月度(安全垫)",
            {"OPEC 剩余产能": spare_pts},
            "STEO OPEC 剩余产能月度：安全垫(百万桶/日)",
            legend=False,
            color="#2563eb",
            y_fmt=lambda v: f"{v:.1f}",
            end_fmt=lambda _d, v: f"{v:.2f}",
            ref_lines=((2.0, "#dc2626", "2.0 警戒"), (3.5, "#16a34a", "3.5 缓冲")),
            y_include=(0.0, 2.0),
        )

    if oecd_pts:
        _emit(
            "eia_steo_oecd_stocks.svg",
            "STEO OECD 商业石油库存月度(期末,百万桶)",
            {"OECD 商业库存": oecd_pts},
            "STEO OECD 商业石油库存月度(期末,百万桶)",
            legend=False,
            color="#2563eb",
            y_fmt=lambda v: f"{v:,.0f}",
            end_fmt=lambda _d, v: f"{v:,.0f}",
        )

    return out


def _render_steo(c, steo, snaps, today, charts_dir=None):
    """① 全球原油供需预测与跨月修订考古（EIA STEO · 原油版 WASDE）：
      1. 全球总平衡主表直出（近 4 季度 + 当年/次年：产/需/隐含供需差/OPEC 剩余产能/OECD 商业库存）；
      2. 月度全史至预测折线图直出（产量 vs 消费 / 隐含供需差 / OPEC 剩余产能 / OECD 商业库存，参考韩国月度图）；
      3. 历史年度基线表收进默认折叠块（保留精确年均数值与 summary.steo_history_annual，零信息损失）；
      4. 跨月修订考古表主屏直出（跟踪每月对今明两年供需差的上修/下修方向）；
      5. 重点国家/阵营产需拆解直出 + 分国别逐季完整明细收入折叠块。"""
    out = ["<h3 id='en-steo'>① 全球原油供需预测与跨月修订考古（EIA STEO · 原油版 WASDE）</h3>"]
    meta = {"steo_latest_snapshot": snaps[-1] if snaps else None}
    cols = _steo_periods(steo, snaps, today)

    bal_tbl, head, _cell = _steo_balance_table(cols)
    out.append(
        bal_tbl
        + "<p class='note'>供需差<span class='s6-dt-neg'>负=去库偏紧(绿)</span>/<span class='s6-dt-pos'>正=累库过剩(红)</span> · "
        "OPEC 剩余产能&lt;2.0 百万桶/日=无备用安全垫(高确定性紧缺前提)，&gt;3.5=余能厚压顶。</p>")
    out.extend(_render_steo_charts(steo, snaps, today, charts_dir))

    this_year, next_year = today.year, today.year + 1
    by_label = {col["label"]: col for col in cols}
    cur_col = by_label.get(f"{this_year} 年")
    nxt_col = by_label.get(f"{next_year} 年")

    meta["steo_global_balance_mmbd"] = {
        col["label"]: (round(col["bal"], 3) if col["bal"] is not None else None)
        for col in cols if col["label"].endswith(" 年") and col["label"][:4] in (str(this_year), str(next_year))
    }
    if cur_col and cur_col["opec_spare"] is not None:
        meta["steo_opec_spare_mmbd"] = round(cur_col["opec_spare"], 2)
    if cur_col and cur_col["oecd"] is not None:
        meta["steo_oecd_stocks_mmb"] = round(cur_col["oecd"], 1)
    if nxt_col and nxt_col["oecd"] is not None:
        meta["steo_oecd_next_mmb"] = round(nxt_col["oecd"], 1)

    # 历史年度基线表（月度图已全史可视化，年表收进默认折叠块做到零信息损失）
    hist_cols = _steo_history_years(steo, today)
    if hist_cols:
        cmp_cols = hist_cols + [
            col for col in (cur_col, nxt_col)
            if col is not None and any(col[k] is not None for k in ("prod", "cons", "oecd"))
        ]
        hist_tbl, _, _ = _steo_balance_table(cmp_cols)
        oecd_hist = [(col["label"], col["oecd"]) for col in hist_cols if col["oecd"] is not None]
        range_note = ""
        span = (f"{hist_cols[0]['label'][:4]}–{hist_cols[-1]['label'][:4]}"
                if len(hist_cols) >= 2 else hist_cols[0]["label"][:4])
        sum_bits = [f"{span} 年实盘 vs 今明两年预测"]
        if len(oecd_hist) >= 2:
            lo_lbl, lo_v = min(oecd_hist, key=lambda x: x[1])
            hi_lbl, hi_v = max(oecd_hist, key=lambda x: x[1])
            range_note = (f"<p class='note'>历史年末 OECD 商业库存区间：{_esc(lo_lbl)}低点 <b>{lo_v:,.0f}</b> ～ "
                          f"{_esc(hi_lbl)}高点 <b>{hi_v:,.0f}</b> 百万桶（便于对照今明两年期末水位）。</p>")
            sum_bits.append(f"历史年末 OECD 库存 {lo_v:,.0f}～{hi_v:,.0f} 百万桶")
        out.append(
            f"<details id='en-steo-hist'><summary>📅 展开历史年度基线表（{_esc(' · '.join(sum_bits))}）</summary>"
            f"<div class='s6-wrap'>{hist_tbl}</div>{range_note}</details>")
        meta["steo_history_annual"] = {
            col["label"]: {
                k: (round(col[k], 2) if k != "oecd" else round(col[k], 1))
                for k in ("prod", "cons", "bal", "opec_spare", "oecd")
                if col[k] is not None
            }
            for col in hist_cols
        }

    # 跨月修订考古（主屏直出，镜像 §六 WASDE）
    s1 = snaps[-1] if snaps else None
    s0 = next((s for s in reversed(snaps[:-1]) if s[:7] != s1[:7]), None) if s1 else None
    series_map = {}
    if s1 and s0:
        try:
            for sid, snap, p, v in c.execute(
                    "SELECT series_id, snapshot_date, period, value FROM eia_steo_vintage "
                    "WHERE snapshot_date IN (?, ?) AND value IS NOT NULL", (s0, s1)):
                pm = _iso_month(p)
                if pm:
                    series_map.setdefault((str(sid), str(snap), pm[:4]), []).append(float(v))
        except Exception:  # noqa: BLE001
            series_map = {}

    def _vavg(sid, snap, yy):
        vals = series_map.get((sid, snap, yy)) or []
        return sum(vals) / len(vals) if len(vals) == 12 else None

    def _vbal(snap, yy):
        p, c_ = _vavg("PAPR_WORLD", snap, yy), _vavg("PATC_WORLD", snap, yy)
        return (p - c_) if (p is not None and c_ is not None) else None

    meta["steo_rev_balance_mmbd"] = {}
    if not s1 or not s0:
        out.append(
            f"<p class='note'>⏸ <b>STEO 跨月修订考古:待命</b>——现有快照 {len(snaps)} 份"
            + (f"（{_esc(snaps[0])}→{_esc(snaps[-1])}）" if snaps else "")
            + "，尚无跨月基线可比；自第二份跨月快照起自动对比每月修订。</p>")
    else:
        rv_rows = [
            f"<h4 id='en-steo-rev'>STEO 跨月修订考古（{_esc(s0)} → {_esc(s1)}，百万桶/日）</h4>",
            "<table><tr><th>年份</th><th>全球产量修订</th><th>全球消费修订</th><th>隐含供需差修订</th><th>解读</th></tr>",
        ]
        for yy in (str(this_year), str(next_year)):
            dp = _diff(_vavg("PAPR_WORLD", s1, yy), _vavg("PAPR_WORLD", s0, yy))
            dc = _diff(_vavg("PATC_WORLD", s1, yy), _vavg("PATC_WORLD", s0, yy))
            db_ = _diff(_vbal(s1, yy), _vbal(s0, yy))
            meta["steo_rev_balance_mmbd"][f"{yy} 年"] = round(db_, 3) if db_ is not None else None
            note = ("—(年度月份不齐)" if db_ is None else
                    "⚠️ 缺口收紧" if db_ < -0.05 else
                    "⚠️ 过剩扩大" if db_ > 0.05 else "基本持平")
            rv_rows.append(
                f"<tr><td><b>{yy} 年</b></td><td>{_fmt_rev(dp, side='supply')}</td>"
                f"<td>{_fmt_rev(dc, side='demand')}</td><td>{_fmt_rev(db_, side='balance')}</td>"
                f"<td class='note'>{note}</td></tr>")
        rv_rows.append("</table>")
        out.append("".join(rv_rows))

    # 重点国家/阵营产需驱动与修订拆解（主屏直出，一眼定位谁在扩产/减产/拉动需求）
    present_drivers = [
        item for item in _STEO_COUNTRY_DRIVERS
        if any(col["drivers"].get(item[0]) is not None for col in cols)
    ]
    if present_drivers:
        has_rev = bool(s1 and s0)
        d_head = (
            f"<tr><th>重点国家 / 阵营（百万桶/日）</th><th>{this_year} 年</th><th>{next_year} 年</th>"
            f"<th>{next_year} 同比增量</th>"
            + (f"<th>{this_year} 跨月修订</th><th>{next_year} 跨月修订</th>" if has_rev else "")
            + "<th>角色</th></tr>"
        )
        colspan = 7 if has_rev else 5
        d_rows = []
        countries_meta = {}
        for grp_side, grp_label in (
            ("supply", "▼ 供给端核心驱动（增产=偏松红 · 减产=收紧绿）"),
            ("demand", "▼ 需求端核心驱动（增需=收紧绿 · 减需=转松红）"),
        ):
            grp_items = [it for it in present_drivers if it[2] == grp_side]
            if not grp_items:
                continue
            d_rows.append(f"<tr class='s6-grp'><td colspan='{colspan}'>{grp_label}</td></tr>")
            for sid, name, side, role in grp_items:
                v0 = cur_col["drivers"].get(sid) if cur_col else None
                v1 = nxt_col["drivers"].get(sid) if nxt_col else None
                yoy_d = _diff(v1, v0)
                rec = {}
                if v0 is not None:
                    rec[f"{this_year} 年"] = round(v0, 2)
                if v1 is not None:
                    rec[f"{next_year} 年"] = round(v1, 2)
                if yoy_d is not None:
                    rec["yoy_delta"] = round(yoy_d, 2)
                rev_tds = ""
                if has_rev:
                    r0 = _diff(_vavg(sid, s1, str(this_year)), _vavg(sid, s0, str(this_year)))
                    r1 = _diff(_vavg(sid, s1, str(next_year)), _vavg(sid, s0, str(next_year)))
                    if r0 is not None:
                        rec[f"rev_{this_year}"] = round(r0, 2)
                    if r1 is not None:
                        rec[f"rev_{next_year}"] = round(r1, 2)
                    rev_tds = f"<td>{_fmt_rev(r0, side=side)}</td><td>{_fmt_rev(r1, side=side)}</td>"
                if rec:
                    countries_meta[sid] = rec
                d_rows.append(
                    f"<tr><td><b>{_esc(name)}</b></td>"
                    f"<td>{'—' if v0 is None else f'{v0:,.2f}'}</td>"
                    f"<td>{'—' if v1 is None else f'{v1:,.2f}'}</td>"
                    f"<td>{_signed_price(yoy_d, side, 2)}</td>"
                    f"{rev_tds}<td class='note'>{_esc(role)}</td></tr>")
        if countries_meta:
            meta["steo_countries"] = countries_meta
        out.append(
            "<h4 id='en-steo-drivers'>重点国家/阵营产需拆解（找增量与修订来源）</h4>"
            f"<table>{d_head}{''.join(d_rows)}</table>")

        # 折叠明细：分国别逐季完整产需表（零信息损失）
        q_rows = [
            f"<tr><td>{_esc(name)}</td>" + "".join(_cell(col["drivers"].get(sid)) for col in cols) + "</tr>"
            for sid, name, _side, _role in present_drivers
        ]
        out.append(
            "<details><summary>📊 展开分国别逐季产需明细（最近 4 季度 + 当年/次年）</summary>"
            f"<table>{head}{''.join(q_rows)}</table></details>")

    return "".join(out), meta


# ---- ② 美国 EIA 周报实盘核验（整体收入底部折叠区：零价格、零易误导季节带图） ----

def _collect_us_weekly_rows(weekly):
    """返回 (main_rows, detail_html, meta)。
    主表 5 行纯物理核心流向（商业原油可用天数 / 原油产量 / 原油净进口 / 炼厂开工+汽柴油消费 / SPR）；
    折叠区保留汽油/馏分油/库欣 3 项库存物理明细。"""
    if not weekly:
        return [], "", {}

    main_rows = []
    meta = {}
    wk_all = [d for s in weekly.values() for d, _v in s]
    if wk_all:
        meta["weekly_as_of"] = max(wk_all)

    # 1. 商业原油库存(剔 SPR)
    crude = weekly.get("WCESTUS1")
    if crude:
        wk, cur = crude[-1]
        cd = _date.fromisoformat(wk)
        d1 = _delta(crude, cd, 7)
        d4 = _delta(crude, cd, 28)
        pct = seasonal_pct(crude, wk)
        runs = weekly.get("WCRRIUS2") or []
        _dwk, days = days_of_supply(crude, runs)
        lag = flow_lag_days(runs, wk) if runs else None
        flow_as_of = max((d for d, _v in runs if d <= wk), default=None)
        days_s = "—" if days is None else f"<b>{days:.1f} 天</b>"
        if lag and lag > 0 and flow_as_of:
            days_s += f" <span class='note'>(流量至 {_esc(flow_as_of)})</span>"
        pct_s = "样本积累中" if pct is None else f"5年同周 {pct:.0f}% {_status_text(pct)}"
        main_rows.append(
            f"<tr><td><b>商业原油库存(剔SPR)</b><span class='s6-badge'>可贸易缓冲</span></td>"
            f"<td class='note'>{_freq_tag('w', wk)}</td>"
            f"<td>{days_s}<div class='note'>{cur / 1e5:,.2f} 亿桶</div></td>"
            f"<td>本周 {_signed(d1 / 10.0 if d1 is not None else None, 0, '万桶')} · "
            f"4周 {_signed(d4 / 10.0 if d4 is not None else None, 0, '万桶')}"
            f"<div class='note'>{pct_s}</div></td>"
            "<td class='note'>须对照上方 STEO 平衡，勿单凭夏季例行去库追多</td></tr>")
        meta["crude_ex_spr_days"] = round(days, 2) if days is not None else None
        meta["crude_ex_spr_flow_as_of"] = flow_as_of
        meta["crude_pct_5y"] = round(pct, 1) if pct is not None else None
        if d1 is not None:
            meta["crude_d1_wan"] = round(d1 / 10.0, 1)
        if d4 is not None:
            meta["crude_d4_wan"] = round(d4 / 10.0, 1)

    # 2. 美国原油产量
    prod = weekly.get("WCRFPUS2")
    if prod:
        wk, cur = prod[-1]
        m4, yoy = _mean4(prod, wk), _yoy4(prod, wk)
        cls = _flow_cls(yoy, "supply")
        m4_s = "—" if m4 is None else f"{m4 / 1000.0:,.2f}"
        main_rows.append(
            f"<tr><td>美国原油产量</td><td class='note'>{_freq_tag('w', wk)}</td>"
            f"<td><b>{cur / 1000.0:,.2f}</b> <span class='s6-unit'>百万桶/日</span></td>"
            f"<td>4周均 {m4_s} · 同比 <span class='{cls}'>{_num(yoy, 1, '%')}</span></td>"
            "<td class='note'>页岩油边际实盘供给（高频核验 STEO 美国产量预测）</td></tr>")
        meta["crude_prod_mmbd"] = round(cur / 1000.0, 2)

    # 3. 美国原油净进口(进 − 出)
    imp_s, exp_s = weekly.get("WCRIMUS2"), weekly.get("WCREXUS2")
    net_imp = _net_imports_series(imp_s, exp_s)
    exp_yoy = _yoy4(exp_s, exp_s[-1][0]) if exp_s else None
    meta["crude_exports_yoy4_pct"] = round(exp_yoy, 1) if exp_yoy is not None else None
    if net_imp:
        wk, cur = net_imp[-1]
        d1 = _delta(net_imp, _date.fromisoformat(wk), 7)
        imp_v, exp_v = dict(imp_s)[wk] / 1000.0, dict(exp_s)[wk] / 1000.0
        exp_cls = _flow_cls(exp_yoy, "demand")
        d1_mmbd = d1 / 1000.0 if d1 is not None else None
        main_rows.append(
            f"<tr><td>美国原油净进口(进−出)</td><td class='note'>{_freq_tag('w', wk)}</td>"
            f"<td><b>{cur / 1000.0:,.2f}</b> <span class='s6-unit'>百万桶/日</span>"
            f"<div class='note'>进 {imp_v:,.2f} / 出 {exp_v:,.2f}</div></td>"
            f"<td>周环比 {_num(d1_mmbd, 2)} · 出口同比 <span class='{exp_cls}'>{_num(exp_yoy, 1, '%')}</span></td>"
            "<td class='note'>净进口骤降提示船期假去库；出口反映美油对外实盘供给</td></tr>")
        meta["crude_net_imports_mmbd"] = round(cur / 1000.0, 2)
        if d1_mmbd is not None:
            meta["crude_net_imports_d1_mmbd"] = round(d1_mmbd, 2)
    elif exp_s or imp_s:
        for sid, name, side, note in (
            ("WCREXUS2", "美国原油出口", "demand", "美油对外实盘供给"),
            ("WCRIMUS2", "美国原油进口", "supply", "进口骤降常由船期引发，用于甄别假去库"),
        ):
            s = weekly.get(sid)
            if not s:
                continue
            wk, cur = s[-1]
            m4, yoy = _mean4(s, wk), _yoy4(s, wk)
            cls = _flow_cls(yoy, side)
            m4_s = "—" if m4 is None else f"{m4 / 1000.0:,.2f}"
            main_rows.append(
                f"<tr><td>{name}</td><td class='note'>{_freq_tag('w', wk)}</td>"
                f"<td><b>{cur / 1000.0:,.2f}</b> <span class='s6-unit'>百万桶/日</span></td>"
                f"<td>4周均 {m4_s} · 同比 <span class='{cls}'>{_num(yoy, 1, '%')}</span></td>"
                f"<td class='note'>{note}</td></tr>")

    # 4. 炼厂开工率 · 汽/柴油表观消费（纯物理加工与终端需求）
    u = weekly.get("WPULEUS3")
    gas_s, dist_s = weekly.get("WGFUPUS2"), weekly.get("WDIUPUS2")
    if u or gas_s or dist_s:
        wk_show = ""
        lvl_parts, chg_parts = [], []
        if u:
            wk, cur = u[-1]
            wk_show = max(wk_show, wk)
            d1 = _delta(u, _date.fromisoformat(wk), 7)
            lvl_parts.append(f"开工 <b>{cur:.1f}%</b>")
            chg_parts.append(f"开工周环比 {_signed_price(d1, 'demand', 1, 'pp')}")
            meta["refinery_util_pct"] = cur
        cons_vals, cons_yoys = [], []
        for sid, label in (("WDIUPUS2", "柴"), ("WGFUPUS2", "汽")):
            s = weekly.get(sid)
            if not s:
                continue
            wk, cur = s[-1]
            wk_show = max(wk_show, wk)
            yoy = _yoy4(s, wk)
            cls = _flow_cls(yoy, "demand")
            cons_vals.append(f"{label} {cur / 1000.0:,.2f}")
            cons_yoys.append(f"{label}同比 <span class='{cls}'>{_num(yoy, 1, '%')}</span>")
        if cons_vals:
            lvl_parts.append(f"<div class='note'>表观消费 {' · '.join(cons_vals)} 百万桶/日</div>")
        if cons_yoys:
            chg_parts.append(" · ".join(cons_yoys))
        main_rows.append(
            f"<tr><td>炼厂开工 · 汽/柴油消费</td><td class='note'>{_freq_tag('w', wk_show)}</td>"
            f"<td>{''.join(lvl_parts)}</td>"
            f"<td>{'<br>'.join(chg_parts)}</td>"
            "<td class='note'>纯物理加工与终端消费（柴油锚货运、汽油锚出行）</td></tr>")

    # 5. 美国战略储备(SPR)
    spr = weekly.get("WCSSTUS1")
    if spr:
        wk, cur = spr[-1]
        cd = _date.fromisoformat(wk)
        d1, d4 = _delta(spr, cd, 7), _delta(spr, cd, 28)
        main_rows.append(
            f"<tr><td>美国战略储备(SPR)<span class='s6-badge'>政策阀</span></td>"
            f"<td class='note'>{_freq_tag('w', wk)}</td>"
            f"<td><b>{cur / 1e5:,.2f}</b> <span class='s6-unit'>亿桶</span></td>"
            f"<td>本周 {_signed_price(d1 / 10.0 if d1 is not None else None, 'demand', 0, '万桶')} · "
            f"4周 {_signed_price(d4 / 10.0 if d4 is not None else None, 'demand', 0, '万桶')}</td>"
            "<td class='note'>收储(+)吸走商业供给·偏紧绿 / 抛储(−)补供·偏松红</td></tr>")
        meta["spr_mmb"] = round(cur / 1000.0, 1)
        meta["spr_d4_mmb"] = round(d4 / 1000.0, 2) if d4 is not None else None

    # 折叠明细：美国汽油 / 馏分油 / 库欣 3 项库存物理表
    dist_s_stock = weekly.get("WDISTUS1")
    if dist_s_stock:
        meta["distillate_pct_5y"] = (
            round(p, 1) if (p := seasonal_pct(dist_s_stock, dist_s_stock[-1][0])) is not None else None
        )
    ex_rows = []
    for sid, label, fsid, badge in _EXTRA_STOCK_ROWS:
        s = weekly.get(sid)
        if not s:
            continue
        wk, cur = s[-1]
        cd = _date.fromisoformat(wk)
        d1, d4 = _delta(s, cd, 7), _delta(s, cd, 28)
        pct = seasonal_pct(s, wk)
        _dwk, days = days_of_supply(s, weekly.get(fsid) or []) if fsid else (None, None)
        days_s = f"<b>{days:.1f} 天</b>" if days is not None else "—"
        pct_s = "—" if pct is None else f"{pct:.0f}% {_status_text(pct)}"
        ex_rows.append(
            f"<tr><td>{_esc(label)}<span class='s6-badge'>{_esc(badge)}</span></td>"
            f"<td class='note'>{_esc(wk)}</td><td>{days_s}</td><td>{cur / 1e5:,.2f} 亿桶</td>"
            f"<td>{_signed(d1 / 10.0 if d1 is not None else None, 0, '万桶')} / "
            f"{_signed(d4 / 10.0 if d4 is not None else None, 0, '万桶')}</td>"
            f"<td class='note'>{pct_s}</td></tr>")
    detail_html = (
        "<p class='note'><b>美国成品油与库欣库存物理明细（EIA 周报）</b></p>"
        "<table><tr><th>品种</th><th>最新周</th><th>可用天数</th><th>绝对库存</th><th>本周 / 近4周</th><th>5年同周分位</th></tr>"
        + "".join(ex_rows) + "</table>"
    ) if ex_rows else ""

    return main_rows, detail_html, meta


def _render_us_weekly_fold(weekly, *, default_open=False):
    """② 美国 EIA 周报实盘核验（整体收入底部唯一折叠区，主屏零干扰）。
    保留商业原油/产量/净进口/炼厂开工与汽柴油消费/SPR + 汽油/馏分油/库欣明细，
    用于按需核验 STEO 累库/去库预测是否兑现，以及排查炼厂成品油瓶颈。"""
    main_rows, extra_html, meta = _collect_us_weekly_rows(weekly)
    if not main_rows:
        return "", meta

    bits = []
    if meta.get("weekly_as_of"):
        bits.append(f"截至 {_esc(meta['weekly_as_of'])}")
    if meta.get("crude_ex_spr_days") is not None:
        p5 = f" / 5年分位 {meta['crude_pct_5y']:.0f}%" if meta.get("crude_pct_5y") is not None else ""
        bits.append(f"商业原油 {meta['crude_ex_spr_days']:.1f} 天{p5}")
    if meta.get("refinery_util_pct") is not None:
        bits.append(f"炼厂开工 {meta['refinery_util_pct']:.1f}%")
    bits.append("含汽柴油/库欣/SPR 明细")

    open_attr = " open" if default_open else ""
    tbl = (
        "<table><tr><th>物理指标</th><th>频度 / 数据至</th><th>最新水平</th><th>边际变化</th><th>核验含义</th></tr>"
        + "".join(main_rows) + "</table>"
    )
    legend = (
        "<p class='note'><span class='en-fq en-fq-w'>周</span>滞后5天 · 配色按供需含义："
        "<span class='s6-dt-bull'>去库/需求与出口增长/收储=收紧绿</span> · "
        "<span class='s6-dt-bear'>累库/产与进口增长/抛储=偏松红</span>；"
        "海运油轮通行与港口挂靠直见 <a href='#s1'>§一</a>、<a href='#s2'>§二</a>。</p>"
    )
    html = (
        f"<details id='en-weekly'{open_attr}>"
        f"<summary>🛢️ 展开美国 EIA 周报实盘核验（{' · '.join(bits)}）</summary>"
        f"{tbl}{extra_html}{legend}</details>"
    )
    return html, meta
