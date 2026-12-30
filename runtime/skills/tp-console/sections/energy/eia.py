"""§九 子模块：EIA STEO 全球/分国别产需历史与预测、跨月修订考古（主屏主角，镜像 §六 WASDE）
+ 美国 EIA 周报纯物理核验（整体收入底部折叠区，零干扰主屏）。

纯物理范式（零金融价格噪音、零滞后下游联动）：
  - ① 主屏（聚焦「预期差修订 + 全史月度趋势 + 国别归因」）：
    STEO 跨月修订考古表置顶（eia_steo_vintage）+ 参考 §八 韩国 `tenday_lines_chart` 的 4 张按月全史至预测折线图
    （产量 vs 消费 / 隐含供需差 / OPEC 剩余产能 / OECD 商业库存，历史实盘作起点、右侧阴影标预测区、有跨月快照时叠画上月虚线）
    + 重点国家/阵营（美/俄/OPEC/非OPEC 产量，美/中/印 消费）拆解与分国别逐季明细折叠；
  - ② 折叠核验（美国周报全球锚，去除库欣/汽柴油/炼厂开工等本土短线噪音）：
    仅保留商业原油可用天数(剔 SPR)、原油产量、原油净进口(进−出)与 SPR 政策阀 4 项，用于在 STEO 月报间隙高频核验预测是否兑现。
"""
from datetime import date as _date, timedelta as _td
from pathlib import Path
import re

from console_ui import _esc
from tp import charts, indicators

_YEARS = 5

# STEO 核心国家/阵营产需拆解（全部单位为 million barrels per day；group 划分 3 组结构，side 决定同比/修订配色语义）
_STEO_DRIVER_GROUPS = (
    ("opec_pol", "▼ 供给端 · OPEC+ 与政治弹性核心（增产=偏松红 · 减产=收紧绿）"),
    ("nonopec", "▼ 供给端 · 非 OPEC 与美洲硬增量（增产=偏松红 · 减产=收紧绿）"),
    ("demand", "▼ 需求端 · 发达 vs 新兴与四巨头（增需=收紧绿 · 减需=转松红）"),
)
_STEO_COUNTRY_DRIVERS = (
    ("PAPR_OPEC", "OPEC 液态总产量", "supply", "opec_pol", "OPEC 总盘(原油+NGL，与非OPEC相加=全球)"),
    ("COPR_OPEC", "OPEC 原油产量", "supply", "opec_pol", "卡特尔原油配额执行口径"),
    ("COPR_SA", "沙特原油产量", "supply", "opec_pol", "OPEC+ 操盘手与剩余产能主体"),
    ("COPR_IR", "伊朗原油产量", "supply", "opec_pol", "制裁开关·中东地缘敏感变量"),
    ("PAPR_RS", "俄罗斯液态燃料产量", "supply", "opec_pol", "制裁与 OPEC+ 关键变量"),
    ("PAPR_NONOPEC", "非 OPEC 总产量", "supply", "nonopec", "市场化供给总盘(美/加/巴/圭为主力)"),
    ("PAPR_US", "美国液态燃料产量", "supply", "nonopec", "页岩油+NGL 全球第一边际供给"),
    ("PAPR_CA", "加拿大液态燃料产量", "supply", "nonopec", "油砂与管输稳健增量"),
    ("PAPR_BR", "巴西液态燃料产量", "supply", "nonopec", "深水盐下海上硬投产"),
    ("PAPR_GY", "圭亚那液态燃料产量", "supply", "nonopec", "Stabroek 海上高增速新极"),
    ("PATC_OECD", "OECD 发达经济体消费", "demand", "demand", "欧美日韩成熟需求盘(亦作 OECD 可用天数分母)"),
    ("PATC_NON_OECD", "非 OECD 新兴市场消费", "demand", "demand", "全球增量核心发动机"),
    ("PATC_US", "美国液态燃料消费", "demand", "demand", "全球最大单一消费国"),
    ("PATC_OECD_EUROPE", "OECD 欧洲消费", "demand", "demand", "欧洲工业与交通需求锚"),
    ("PATC_CH", "中国液态燃料消费", "demand", "demand", "核心增量与炼化开工锚"),
    ("PATC_IN", "印度液态燃料消费", "demand", "demand", "新兴市场最大增速引擎"),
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
    oecd_cons = steo.get("PATC_OECD", {})
    cols = []
    for label, months in periods:
        p, c_ = _avg_over(prod, months), _avg_over(cons, months)
        oc_val = oecd.get(months[-1])
        oc_c = _avg_over(oecd_cons, months)
        drv = {sid: _avg_over(steo.get(sid, {}), months) for sid, *_ in _STEO_COUNTRY_DRIVERS}
        cols.append({
            "label": label, "months": months, "prod": p, "cons": c_,
            "bal": (p - c_) if (p is not None and c_ is not None) else None,
            "oecd": oc_val,                        # 期末口径:严格取该期最后一个月,缺月不出数
            "oecd_days": (oc_val / oc_c) if (oc_val is not None and oc_c) else None,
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


def _render_steo_charts(steo, snaps, today, charts_dir, *, prev_steo=None, prev_snap=None, oecd_range_note=""):
    """参考 §八 韩国月度折线图范式（charts.tenday_lines_chart + shade 预测高亮）：
    1. 全球总账 4 张月度图（产量 vs 消费 / 隐含供需差 / OPEC 剩余产能 / OECD 商业库存）；
    2. 全球结构博弈 2 张月度图（非 OPEC vs OPEC 供给阵营 / 非 OECD vs OECD 需求重心）；
    若存在跨月旧快照 prev_steo，则全部以虚线叠画在主实线下方，肉眼直抓修订预期差。"""
    if charts_dir is None:
        return []
    charts_root = Path(charts_dir)
    fc_from = (snaps[-1] if snaps else today.isoformat())[:7]
    cur_ym = (snaps[-1] if snaps else today.isoformat())[:7]
    prev_ym = prev_snap[:7] if prev_snap else None
    psteo = prev_steo or {}

    prod_mp = steo.get("PAPR_WORLD") or {}
    cons_mp = steo.get("PATC_WORLD") or {}
    spare_mp = steo.get("COPS_OPEC") or {}
    oecd_mp = steo.get("PASC_OECD_T3") or {}
    nonopec_mp = steo.get("PAPR_NONOPEC") or {}
    opec_tot_mp = steo.get("PAPR_OPEC") or {}
    opec_crude_mp = steo.get("COPR_OPEC") or {}
    oecd_c_mp = steo.get("PATC_OECD") or {}
    nonoecd_c_mp = steo.get("PATC_NON_OECD") or {}

    prod_pts = sorted(prod_mp.items())
    cons_pts = sorted(cons_mp.items())
    bal_pts = [(m, prod_mp[m] - cons_mp[m]) for m in sorted(set(prod_mp) & set(cons_mp))]
    spare_pts = sorted(spare_mp.items())
    oecd_pts = sorted(oecd_mp.items())

    p_prod_mp = psteo.get("PAPR_WORLD") or {}
    p_cons_mp = psteo.get("PATC_WORLD") or {}
    p_prod_pts = sorted(p_prod_mp.items())
    p_cons_pts = sorted(p_cons_mp.items())
    p_bal_pts = [(m, p_prod_mp[m] - p_cons_mp[m]) for m in sorted(set(p_prod_mp) & set(p_cons_mp))]
    p_spare_pts = sorted((psteo.get("COPS_OPEC") or {}).items())
    p_oecd_pts = sorted((psteo.get("PASC_OECD_T3") or {}).items())

    out = []

    def _emit(fname, alt, series_map, title, target=None, **kw):
        months = sorted({m for pts in series_map.values() for m, _v in pts})
        shade = _steo_forecast_shade(months, fc_from)
        if charts.tenday_lines_chart(series_map, title, charts_root / fname, shade=shade, **kw):
            (out if target is None else target).append(
                f"<figure><img src='charts/{fname}' alt='{_esc(alt)}' loading='lazy'></figure>")
            return True
        return False

    sd_map = {k: v for k, v in (("全球产量", prod_pts), ("全球消费", cons_pts)) if v}
    if sd_map:
        sd_ghosts = [(pts, col) for pts, col in ((p_prod_pts, "#93c5fd"), (p_cons_pts, "#fca5a5")) if pts]
        _emit(
            "eia_steo_supply_demand.svg",
            "STEO 全球液态燃料月度：产量 vs 消费",
            sd_map,
            "STEO 全球液态燃料月度：产量 vs 消费(百万桶/日)",
            colors=("#2563eb", "#dc2626"),
            y_fmt=lambda v: f"{v:.1f}",
            end_fmt=lambda _d, v: f"{v:.1f}",
            ghost_series=sd_ghosts or None,
            ghost_note=(f"虚线=上月({prev_ym})" if (sd_ghosts and prev_ym) else None),
        )

    if bal_pts:
        has_g = bool(p_bal_pts and prev_ym)
        _emit(
            "eia_steo_balance.svg",
            "STEO 全球隐含供需差月度(产−需)",
            {(f"最新({cur_ym})" if has_g else "隐含供需差(产−需)"): bal_pts},
            "STEO 全球隐含供需差月度：产−需(百万桶/日，负=去库/正=累库)",
            legend=has_g,
            color="#2563eb",
            y_fmt=lambda v: f"{v:+.1f}",
            end_fmt=lambda _d, v: f"{v:+.2f}",
            ref_lines=((0.0, "#64748b", "0 平衡"),),
            y_include=(0.0,),
            ghost_series=([(p_bal_pts, "#9ca3af")] if has_g else None),
            ghost_note=(f"上月({prev_ym})" if has_g else None),
        )

    if spare_pts:
        has_g = bool(p_spare_pts and prev_ym)
        _emit(
            "eia_steo_opec_spare.svg",
            "STEO OPEC 剩余产能月度(安全垫)",
            {(f"最新({cur_ym})" if has_g else "OPEC 剩余产能"): spare_pts},
            "STEO OPEC 剩余产能月度：安全垫(百万桶/日)",
            legend=has_g,
            color="#2563eb",
            y_fmt=lambda v: f"{v:.1f}",
            end_fmt=lambda _d, v: f"{v:.2f}",
            ref_lines=((2.0, "#dc2626", "2.0 警戒"), (3.5, "#16a34a", "3.5 缓冲")),
            y_include=(0.0, 2.0),
            ghost_series=([(p_spare_pts, "#9ca3af")] if has_g else None),
            ghost_note=(f"上月({prev_ym})" if has_g else None),
        )

    if oecd_pts:
        has_g = bool(p_oecd_pts and prev_ym)
        if _emit(
            "eia_steo_oecd_stocks.svg",
            "STEO OECD 商业石油库存月度(期末,百万桶)",
            {(f"最新({cur_ym})" if has_g else "OECD 商业库存"): oecd_pts},
            "STEO OECD 商业石油库存月度(期末,百万桶)",
            legend=has_g,
            color="#2563eb",
            y_fmt=lambda v: f"{v:,.0f}",
            end_fmt=lambda _d, v: f"{v:,.0f}",
            ghost_series=([(p_oecd_pts, "#9ca3af")] if has_g else None),
            ghost_note=(f"上月({prev_ym})" if has_g else None),
        ) and oecd_range_note:
            out.append(oecd_range_note)

    # 全球结构博弈 2 张月度图（供给阵营：非 OPEC vs OPEC；需求重心：非 OECD vs OECD）
    bloc_out = []
    opec_use_sid, opec_lbl, opec_pts = (
        ("PAPR_OPEC", "OPEC 总产量", sorted(opec_tot_mp.items()))
        if opec_tot_mp else ("COPR_OPEC", "OPEC 原油", sorted(opec_crude_mp.items()))
    )
    nonopec_pts = sorted(nonopec_mp.items())
    if nonopec_pts and opec_pts:
        p_no_pts = sorted((psteo.get("PAPR_NONOPEC") or {}).items())
        p_op_pts = sorted((psteo.get(opec_use_sid) or {}).items())
        sb_ghosts = [(pts, col) for pts, col in ((p_no_pts, "#93c5fd"), (p_op_pts, "#fcd34d")) if pts]
        _emit(
            "eia_steo_supply_blocs.svg",
            f"STEO 全球供给格局月度：非 OPEC vs {opec_lbl}",
            {"非 OPEC 产量": nonopec_pts, opec_lbl: opec_pts},
            f"STEO 全球供给格局月度：非 OPEC vs {opec_lbl}(百万桶/日)",
            target=bloc_out,
            colors=("#2563eb", "#d97706"),
            y_fmt=lambda v: f"{v:.0f}",
            end_fmt=lambda _d, v: f"{v:.1f}",
            ghost_series=sb_ghosts or None,
            ghost_note=(f"虚线=上月({prev_ym})" if (sb_ghosts and prev_ym) else None),
        )

    nonoecd_c_pts = sorted(nonoecd_c_mp.items())
    oecd_c_pts = sorted(oecd_c_mp.items())
    if nonoecd_c_pts and oecd_c_pts:
        p_ne_pts = sorted((psteo.get("PATC_NON_OECD") or {}).items())
        p_oe_pts = sorted((psteo.get("PATC_OECD") or {}).items())
        db_ghosts = [(pts, col) for pts, col in ((p_ne_pts, "#6ee7b7"), (p_oe_pts, "#c4b5fd")) if pts]
        _emit(
            "eia_steo_demand_blocs.svg",
            "STEO 全球需求格局月度：非 OECD(新兴) vs OECD(发达)",
            {"非 OECD(新兴)": nonoecd_c_pts, "OECD(发达)": oecd_c_pts},
            "STEO 全球需求格局月度：非 OECD(新兴) vs OECD(发达)(百万桶/日)",
            target=bloc_out,
            colors=("#059669", "#7c3aed"),
            y_fmt=lambda v: f"{v:.0f}",
            end_fmt=lambda _d, v: f"{v:.1f}",
            ghost_series=db_ghosts or None,
            ghost_note=(f"虚线=上月({prev_ym})" if (db_ghosts and prev_ym) else None),
        )

    if bloc_out:
        out.append("<h4 id='en-steo-blocs'>全球结构博弈：供给阵营与需求重心</h4>")
        out.extend(bloc_out)

    return out


def _render_steo(c, steo, snaps, today, charts_dir=None):
    """① 全球原油供需预测与跨月修订考古（EIA STEO · 原油版 WASDE）：
      1. 跨月修订考古表置顶直出（第一时间抓取今明两年供需差的上修/下修预期差）；
      2. 月度全史至预测折线图直出（产量 vs 消费 / 隐含供需差 / OPEC 剩余产能 / OECD 商业库存，
         有跨月快照时叠画上月虚线对比修订）；
      3. 重点国家/阵营产需拆解直出 + 分国别逐季完整明细收入折叠块。"""
    out = ["<h3 id='en-steo'>① 全球原油供需预测与跨月修订考古（EIA STEO · 原油版 WASDE）</h3>"]
    meta = {"steo_latest_snapshot": snaps[-1] if snaps else None}
    cols = _steo_periods(steo, snaps, today)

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
    if cur_col and cur_col["oecd_days"] is not None:
        meta["steo_oecd_days"] = round(cur_col["oecd_days"], 1)
    if nxt_col and nxt_col["oecd_days"] is not None:
        meta["steo_oecd_next_days"] = round(nxt_col["oecd_days"], 1)

    # 历史年度基线仍写入 summary.json 供研究 Agent 消费，页面只留 1 行 OECD 历史高低点 + 可用天数参考坐标
    hist_cols = _steo_history_years(steo, today)
    oecd_note_bits = []
    if hist_cols:
        oecd_hist = [(col["label"], col["oecd"]) for col in hist_cols if col["oecd"] is not None]
        if len(oecd_hist) >= 2:
            lo_lbl, lo_v = min(oecd_hist, key=lambda x: x[1])
            hi_lbl, hi_v = max(oecd_hist, key=lambda x: x[1])
            oecd_note_bits.append(
                f"历史年末 OECD 商业库存区间：{_esc(lo_lbl)}低点 <b>{lo_v:,.0f}</b> ～ "
                f"{_esc(hi_lbl)}高点 <b>{hi_v:,.0f}</b> 百万桶")
        meta["steo_history_annual"] = {
            col["label"]: {
                k: (round(col[k], 2) if k != "oecd" else round(col[k], 1))
                for k in ("prod", "cons", "bal", "opec_spare", "oecd")
                if col[k] is not None
            }
            for col in hist_cols
        }
    if meta.get("steo_oecd_days") is not None:
        d_txt = f"OECD 可用天数：{this_year} 年 <b>{meta['steo_oecd_days']:.1f} 天</b>"
        if meta.get("steo_oecd_next_days") is not None:
            d_txt += f" → {next_year} 年 <b>{meta['steo_oecd_next_days']:.1f} 天</b>"
        oecd_note_bits.append(d_txt)
    oecd_range_note = f"<p class='note'>{' · '.join(oecd_note_bits)}。</p>" if oecd_note_bits else ""

    # 加载最近两期跨月快照（同时支撑：置顶修订考古表 + 4 张月度图上月虚线叠画 + 国别修订列）
    s1 = snaps[-1] if snaps else None
    s0 = next((s for s in reversed(snaps[:-1]) if s[:7] != s1[:7]), None) if s1 else None
    series_map = {}
    prev_steo = {}
    if s1 and s0:
        try:
            for sid, snap, p, v in c.execute(
                    "SELECT series_id, snapshot_date, period, value FROM eia_steo_vintage "
                    "WHERE snapshot_date IN (?, ?) AND value IS NOT NULL", (s0, s1)):
                pm = _iso_month(p)
                if pm:
                    fv = float(v)
                    sid_s, snap_s = str(sid), str(snap)
                    series_map.setdefault((sid_s, snap_s, pm[:4]), []).append(fv)
                    if snap_s == s0:
                        prev_steo.setdefault(sid_s, {})[pm] = fv
        except Exception:  # noqa: BLE001
            series_map = {}
            prev_steo = {}

    def _vavg(sid, snap, yy):
        vals = series_map.get((sid, snap, yy)) or []
        return sum(vals) / len(vals) if len(vals) == 12 else None

    def _vbal(snap, yy):
        p, c_ = _vavg("PAPR_WORLD", snap, yy), _vavg("PATC_WORLD", snap, yy)
        return (p - c_) if (p is not None and c_ is not None) else None

    # 1. STEO 跨月修订考古（置顶主屏，抓预期差）
    meta["steo_rev_balance_mmbd"] = {}
    if not s1 or not s0:
        out.append(
            f"<p class='note'>⏸ <b>STEO 跨月修订考古:待命</b>——现有快照 {len(snaps)} 份"
            + (f"（{_esc(snaps[0])}→{_esc(snaps[-1])}）" if snaps else "")
            + "，尚无跨月基线可比；自第二份跨月快照起自动对比每月修订并在下方月度图叠画上月虚线。</p>")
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

    # 2. 4 张按月全史至预测折线图（含上月快照虚线叠画 + OECD 历史区间注记）
    out.extend(_render_steo_charts(
        steo, snaps, today, charts_dir,
        prev_steo=prev_steo, prev_snap=s0, oecd_range_note=oecd_range_note,
    ))

    # 3. 重点国家/阵营产需驱动与修订拆解（主屏直出，一眼定位谁在扩产/减产/拉动需求）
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
        for grp_key, grp_label in _STEO_DRIVER_GROUPS:
            grp_items = [it for it in present_drivers if it[3] == grp_key]
            if not grp_items:
                continue
            d_rows.append(f"<tr class='s6-grp'><td colspan='{colspan}'>{grp_label}</td></tr>")
            for sid, name, side, _grp, role in grp_items:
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
        q_head = "<tr><th>国家 / 阵营（百万桶/日）</th>" + "".join(
            f"<th>{_esc(col['label'])}{'<br><span class=\'note\'>预测</span>' if col['forecast'] else ''}</th>"
            for col in cols) + "</tr>"
        q_rows = [
            f"<tr><td>{_esc(name)}</td>"
            + "".join(
                f"<td>{'—' if (v := col['drivers'].get(sid)) is None else f'{v:,.2f}'}</td>"
                for col in cols)
            + "</tr>"
            for sid, name, _side, _grp, _role in present_drivers
        ]
        out.append(
            "<details><summary>📊 展开分国别逐季产需明细（最近 4 季度 + 当年/次年）</summary>"
            f"<table>{q_head}{''.join(q_rows)}</table></details>")

    return "".join(out), meta


# ---- ② 美国 EIA 周报全球锚核验（整体收入底部折叠区：去除库欣/汽柴油/炼厂开工等本土短线噪音） ----

def _collect_us_weekly_rows(weekly):
    """返回 (main_rows, meta)。
    仅保留 4 项能映射全球宏观的纯原油物理核验锚：商业原油可用天数(剔 SPR) / 原油产量 / 原油净进口(进−出) / SPR 政策阀。"""
    if not weekly:
        return [], {}

    main_rows = []
    meta = {}
    wk_all = [d for sid in ("WCESTUS1", "WCSSTUS1", "WCRRIUS2", "WCRFPUS2", "WCRIMUS2", "WCREXUS2")
              for d, _v in (weekly.get(sid) or ())]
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

    # 4. 美国战略储备(SPR)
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

    return main_rows, meta


def _render_us_weekly_fold(weekly, *, default_open=False):
    """② 美国 EIA 周报全球锚核验（整体收入底部唯一折叠区，主屏零干扰）。
    只留商业原油(剔 SPR)/原油产量/原油净进口/SPR 4 项全球宏观核验锚（已去除库欣、汽柴油与炼厂开工等美国本土短线噪音）。"""
    main_rows, meta = _collect_us_weekly_rows(weekly)
    if not main_rows:
        return "", meta

    bits = []
    if meta.get("weekly_as_of"):
        bits.append(f"截至 {_esc(meta['weekly_as_of'])}")
    if meta.get("crude_ex_spr_days") is not None:
        p5 = f" / 5年分位 {meta['crude_pct_5y']:.0f}%" if meta.get("crude_pct_5y") is not None else ""
        bits.append(f"商业原油 {meta['crude_ex_spr_days']:.1f} 天{p5}")
    if meta.get("crude_prod_mmbd") is not None:
        bits.append(f"产量 {meta['crude_prod_mmbd']:.2f} 百万桶/日")
    bits.append("含净进口 / SPR 政策阀")

    open_attr = " open" if default_open else ""
    tbl = (
        "<table><tr><th>全球锚物理指标</th><th>频度 / 数据至</th><th>最新水平</th><th>边际变化</th><th>核验含义</th></tr>"
        + "".join(main_rows) + "</table>"
    )
    legend = (
        "<p class='note'><span class='en-fq en-fq-w'>周</span>滞后5天（仅保留映射全球宏观的 4 项原油锚，作 STEO 月报间隙核验）· "
        "配色按供需含义：<span class='s6-dt-bull'>去库/出口增长/收储=收紧绿</span> · "
        "<span class='s6-dt-bear'>累库/产与进口增长/抛储=偏松红</span>；"
        "海运油轮通行与港口挂靠直见 <a href='#s1'>§一</a>、<a href='#s2'>§二</a>。</p>"
    )
    html = (
        f"<details id='en-weekly'{open_attr}>"
        f"<summary>🛢️ 展开美国 EIA 周报全球锚核验（{' · '.join(bits)}）</summary>"
        f"{tbl}{legend}</details>"
    )
    return html, meta
