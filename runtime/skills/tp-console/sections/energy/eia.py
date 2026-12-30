"""§九 子模块：EIA STEO 全球/分国别产需历史与预测、跨月修订考古（图表直出，不重复图中可见结论）。

极简图表优先范式（控制台零国别大表、零重复 KPI/口号、小微调静音；全量数据保留在后台库与 summary.json 供研究 Agent 消费）：
  - 有跨月快照时置顶 STEO 跨月修订（eia_steo_vintage：2 行年度总账修订 + 1 行主要变动国家/单月最大修订点名）；无跨月基线时不渲染修订区；
  - 参考 §八 韩国 `tenday_lines_chart` 的 7 张按月全史至预测折线图
    （全球总账 4 张：产量 vs 消费 / 隐含供需差[附年均注记] / OPEC 剩余产能 / OECD 商业库存[附可用天数与历史分位注记]；
    全球结构博弈 3 张：非 OPEC vs OPEC 供给阵营 / 非 OECD vs OECD 需求重心 / 中国液态燃料消费[附年度同比/占比/修订注记]；
    历史实盘作起点、右侧阴影标预测区、有跨月快照时叠画上月虚线）；
  - 1 行「供需增量天平」（供给增量 vs 需求增量 → 净收紧/转松）；分国别 16 项统计继续写入 summary.json 供研究 Agent 消费。
"""
from datetime import date as _date
from pathlib import Path
import re

from console_ui import _esc
from tp import charts, indicators

# STEO 核心国家/阵营产需序列（全部单位为 million barrels per day；用于顶部大变动点名与 summary.json 供研究 Agent 消费）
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


# ---- 公共配色与格式化辅助 ----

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


def _shift_ym(ym, delta):
    y, m = int(ym[:4]), int(ym[5:7]) + delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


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


def _steo_month_window(steo, snaps, today, *, back=4, ahead=7, sids=None):
    """选取滚动连续月窗（默认过去 4 个实盘月 + 当月 + 未来 7 个预测月，共 12 个月）并返回 (months, fc_from)。"""
    fc_from = (snaps[-1] if snaps else today.isoformat())[:7]
    keys = sids if sids is not None else tuple(steo)
    all_months = sorted({p for sid in keys for p in (steo.get(sid) or ())})
    if not all_months:
        return [], fc_from
    all_set = set(all_months)
    ideal = [_shift_ym(fc_from, k) for k in range(-back, ahead + 1)]
    picked = [m for m in ideal if m in all_set]
    want = min(len(all_months), back + ahead + 1)
    if len(picked) < want:
        cands = [m for m in all_months if m <= ideal[-1]]
        picked = cands[-want:] if len(cands) >= want else all_months[:want]
    return picked, fc_from


def _render_revision_movers_note(cur_steo, prev_steo, months, vavg_fn, s0, s1, this_year, next_year,
                                 *, min_country_rev=0.10, min_month_bal_rev=0.15):
    """镜像 WASDE 滚动修订：小微调静音，1 行点名本期大幅修订的国家/阵营与单月最大供需差变动，并返回 (html, monthly_bal_rev)。"""
    cp, cc = cur_steo.get("PAPR_WORLD") or {}, cur_steo.get("PATC_WORLD") or {}
    pp, pc = prev_steo.get("PAPR_WORLD") or {}, prev_steo.get("PATC_WORLD") or {}
    bal_rev_m = {}
    for m in months:
        c_b = _diff(cp.get(m), cc.get(m))
        p_b = _diff(pp.get(m), pc.get(m))
        db = _diff(c_b, p_b)
        if db is not None:
            bal_rev_m[m] = round(db, 3)

    # 扫描重点国家/阵营（排除总盘子重复项，聚焦核心归因主体；单国无全年预测时看窗口内最大单月修订）
    skip_agg = {"PAPR_OPEC", "PAPR_NONOPEC", "PATC_OECD", "PATC_NON_OECD"}
    sup_movers, dem_movers = [], []
    for sid, name, side, _grp, _role in _STEO_COUNTRY_DRIVERS:
        if sid in skip_agg:
            continue
        best = None
        for yy in (str(this_year), str(next_year)):
            r = _diff(vavg_fn(sid, s1, yy), vavg_fn(sid, s0, yy))
            if r is not None and (best is None or abs(r) > abs(best[1])):
                best = (f"{yy}年", r)
        if best is None:
            # 仅发历史实盘月（如沙特/伊朗）：取窗口内单月最大回溯修订
            c_mp, p_mp = cur_steo.get(sid) or {}, prev_steo.get(sid) or {}
            for m in months:
                r = _diff(c_mp.get(m), p_mp.get(m))
                if r is not None and (best is None or abs(r) > abs(best[1])):
                    best = (m[2:], r)
        if best is not None and abs(best[1]) >= min_country_rev:
            short_nm = name.replace("液态燃料", "").replace("原油", "").replace("产量", "").replace("消费", "").strip()
            (sup_movers if side == "supply" else dem_movers).append((abs(best[1]), short_nm, best[0], best[1], side))

    sup_movers.sort(reverse=True)
    dem_movers.sort(reverse=True)
    parts = []
    if sup_movers:
        items = "、".join(
            f"{_esc(nm)}({tag} {_fmt_rev(val, side='supply')})"
            for _, nm, tag, val, _ in sup_movers[:3]
        )
        parts.append(f"供给——{items}")
    if dem_movers:
        items = "、".join(
            f"{_esc(nm)}({tag} {_fmt_rev(val, side='demand')})"
            for _, nm, tag, val, _ in dem_movers[:3]
        )
        parts.append(f"需求——{items}")

    if bal_rev_m:
        peak_m, peak_v = max(bal_rev_m.items(), key=lambda kv: abs(kv[1]))
        if abs(peak_v) >= min_month_bal_rev:
            parts.append(f"单月最大供需差修订 {_esc(peak_m[2:])}({_fmt_rev(peak_v, side='balance')})")

    if not parts:
        html = (
            "<p id='en-steo-movers' class='note'>本期分国别与单月均为微调"
            f"（&lt; {min_country_rev:.2f} 百万桶/日），无显著结构变动。</p>"
        )
    else:
        html = (
            f"<p id='en-steo-movers' class='en-stat en-stat--movers'>"
            f"<span class='en-lbl'>本期主要变动来源：</span>{'；'.join(parts)}。</p>"
        )
    return html, bal_rev_m


# ---- STEO 全球/分国别供需预测与修订考古（镜像 §六 WASDE） ----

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


def _render_steo_charts(steo, snaps, today, charts_dir, *,
                        prev_steo=None, prev_snap=None, bal_note="", oecd_note="", china_note=""):
    """参考 §八 韩国月度折线图范式（charts.tenday_lines_chart + shade 预测高亮）：
    1. 全球总账 4 张月度图（产量 vs 消费 / 隐含供需差 / OPEC 剩余产能 / OECD 商业库存）；
    2. 全球结构博弈 3 张月度图（非 OPEC vs OPEC 供给阵营 / 非 OECD vs OECD 需求重心 / 中国液态燃料消费）；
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
        if _emit(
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
        ) and bal_note:
            out.append(bal_note)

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
        ) and oecd_note:
            out.append(oecd_note)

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

    # 中国独立月度消费图（独立纵轴保留全分辨率，避免并入 45-60 区间被压扁，同时叠画上月修订虚线）
    china_c_pts = sorted((steo.get("PATC_CH") or {}).items())
    china_drawn = False
    if china_c_pts:
        p_ch_pts = sorted((psteo.get("PATC_CH") or {}).items())
        has_g = bool(p_ch_pts and prev_ym)
        china_drawn = _emit(
            "eia_steo_china_demand.svg",
            "STEO 中国液态燃料消费月度(百万桶/日)",
            {(f"最新({cur_ym})" if has_g else "中国消费"): china_c_pts},
            "STEO 中国液态燃料消费月度(百万桶/日)",
            target=bloc_out,
            legend=has_g,
            color="#dc2626",
            y_fmt=lambda v: f"{v:.1f}",
            end_fmt=lambda _d, v: f"{v:.2f}",
            ghost_series=([(p_ch_pts, "#9ca3af")] if has_g else None),
            ghost_note=(f"上月({prev_ym})" if has_g else None),
        )
        if china_drawn and china_note:
            bloc_out.append(china_note)

    if bloc_out:
        hd_suffix = "（含中国）" if china_drawn else ""
        out.append(f"<h4 id='en-steo-blocs'>全球结构博弈：供给阵营与需求重心{hd_suffix}</h4>")
        out.extend(bloc_out)

    return out


def _render_steo(c, steo, snaps, today, charts_dir=None):
    """EIA STEO 渲染（图表直出，图中可读信息不再重复文字叙述）：
      1. 仅在具备跨月快照时置顶 STEO 跨月修订（2 行年度总账 + 1 行主要变动来源点名，微调静音）；
      2. 7 张按月全史至预测折线图（全球总账 4 张 + 全球结构博弈 3 张[含中国消费]，仅在图下附图中不可直读的 1 行指标）；
      3. 1 行「供需增量天平」；分国别 16 项与历史年度基线全量写入 summary.json 供研究 Agent 消费。"""
    out = []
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
    # OECD 商业库存相对往年历史实盘月的分位（排除当年防自稀释，镜像 §六 WASDE 历史分位时钟）
    oecd_mp = steo.get("PASC_OECD_T3") or {}
    oecd_hist_m = [v for p, v in oecd_mp.items() if p < f"{this_year:04d}-01"]
    if cur_col and cur_col["oecd"] is not None and len(oecd_hist_m) >= 12:
        meta["steo_oecd_pct"] = round(indicators.percentile_of(cur_col["oecd"], oecd_hist_m), 0)

    # 历史年度基线仍写入 summary.json 供研究 Agent 消费；OECD 图下只留图中看不出的可用天数与历史分位
    hist_cols = _steo_history_years(steo, today)
    if hist_cols:
        meta["steo_history_annual"] = {
            col["label"]: {
                k: (round(col[k], 2) if k != "oecd" else round(col[k], 1))
                for k in ("prod", "cons", "bal", "opec_spare", "oecd")
                if col[k] is not None
            }
            for col in hist_cols
        }

    bal_bits = []
    if cur_col and cur_col["bal"] is not None:
        bal_bits.append(f"{this_year} 年 {_fmt_rev(cur_col['bal'], side='balance')}")
    if nxt_col and nxt_col["bal"] is not None:
        bal_bits.append(f"{next_year} 年 {_fmt_rev(nxt_col['bal'], side='balance')}")
    bal_note = (
        f"<p id='en-steo-bal-note' class='en-stat'><span class='en-lbl'>年均供需差：</span>"
        f"{' → '.join(bal_bits)} 百万桶/日</p>"
        if bal_bits else ""
    )

    oecd_note_bits = []
    if meta.get("steo_oecd_days") is not None:
        d_txt = f"<span class='en-lbl'>OECD 可用天数：</span>{this_year} 年 <b>{meta['steo_oecd_days']:.1f} 天</b>"
        if meta.get("steo_oecd_next_days") is not None:
            d_txt += f" → {next_year} 年 <b>{meta['steo_oecd_next_days']:.1f} 天</b>"
        oecd_note_bits.append(d_txt)
    oecd_cls = "en-stat"
    pct_v = meta.get("steo_oecd_pct")
    if pct_v is not None:
        if pct_v <= 25:
            pill_cls, oecd_cls = "en-pill--low", "en-stat en-stat--tight"
        elif pct_v >= 75:
            pill_cls, oecd_cls = "en-pill--high", "en-stat en-stat--loose"
        else:
            pill_cls = "en-pill--mid"
        oecd_note_bits.append(f"<span class='en-pill {pill_cls}'>历史分位 <b>{pct_v:.0f}%</b></span>")
    oecd_note = (f"<p id='en-steo-oecd-note' class='{oecd_cls}'>{' · '.join(oecd_note_bits)}</p>"
                 if oecd_note_bits else "")

    # 加载最近两期跨月快照（同时支撑：年度修订 + 大变动点名 + 7 张月度图上月虚线叠画）
    s1 = snaps[-1] if snaps else None
    s0 = next((s for s in reversed(snaps[:-1]) if s[:7] != s1[:7]), None) if s1 else None
    series_map = {}
    cur_steo = {}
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
                    if snap_s == s1:
                        cur_steo.setdefault(sid_s, {})[pm] = fv
                    elif snap_s == s0:
                        prev_steo.setdefault(sid_s, {})[pm] = fv
        except Exception:  # noqa: BLE001
            series_map = {}
            cur_steo = {}
            prev_steo = {}

    def _vavg(sid, snap, yy):
        vals = series_map.get((sid, snap, yy)) or []
        return sum(vals) / len(vals) if len(vals) == 12 else None

    def _vbal(snap, yy):
        p, c_ = _vavg("PAPR_WORLD", snap, yy), _vavg("PATC_WORLD", snap, yy)
        return (p - c_) if (p is not None and c_ is not None) else None

    # 1. STEO 跨月修订（仅在具备跨月快照时展示；无跨月基线时不渲染修订区）
    meta["steo_rev_balance_mmbd"] = {}
    if s1 and s0:
        rv_rows = [
            f"<h4 id='en-steo-rev'>STEO 跨月修订（{_esc(s0)} → {_esc(s1)}，百万桶/日）</h4>",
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
        g_months, _g_fc = _steo_month_window(cur_steo or steo, snaps, today, back=4, ahead=7)
        movers_html, bal_rev_m = _render_revision_movers_note(
            cur_steo, prev_steo, g_months, _vavg, s0, s1, this_year, next_year,
        )
        if bal_rev_m:
            meta["steo_rev_monthly_balance_mmbd"] = bal_rev_m
        rv_rows.append(movers_html)
        out.append("".join(rv_rows))

    # 2. 7 张按月全史至预测折线图（仅在图下附图中不可直读的 1 行指标）
    ch_cur = cur_col["drivers"].get("PATC_CH") if cur_col else None
    ch_nxt = nxt_col["drivers"].get("PATC_CH") if nxt_col else None
    ch_note_bits = []
    if ch_cur is not None and ch_nxt is not None:
        ch_note_bits.append(
            f"{this_year} 年 <b>{ch_cur:.2f}</b> → {next_year} 年 <b>{ch_nxt:.2f}</b> 百万桶/日"
            f"（同比 {_signed_price(ch_nxt - ch_cur, 'demand', 2)}）"
        )
    elif ch_cur is not None:
        ch_note_bits.append(f"{this_year} 年 <b>{ch_cur:.2f}</b> 百万桶/日")
    elif ch_nxt is not None:
        ch_note_bits.append(f"{next_year} 年 <b>{ch_nxt:.2f}</b> 百万桶/日")
    ref_col = cur_col if (cur_col and ch_cur is not None) else nxt_col
    ref_ch = ch_cur if (cur_col and ch_cur is not None) else ch_nxt
    if ref_col and ref_ch is not None:
        sh_bits = []
        if ref_col.get("cons"):
            sh_bits.append(f"占全球 <b>{ref_ch / ref_col['cons'] * 100:.1f}%</b>")
        ref_ne = ref_col["drivers"].get("PATC_NON_OECD")
        if ref_ne:
            sh_bits.append(f"非 OECD <b>{ref_ch / ref_ne * 100:.1f}%</b>")
        if sh_bits:
            ch_note_bits.append(" / ".join(sh_bits))
    if s1 and s0:
        r_ch0 = _diff(_vavg("PATC_CH", s1, str(this_year)), _vavg("PATC_CH", s0, str(this_year)))
        r_ch1 = _diff(_vavg("PATC_CH", s1, str(next_year)), _vavg("PATC_CH", s0, str(next_year)))
        rev_bits = [
            f"{yy} 年 {_fmt_rev(rv, side='demand')}"
            for yy, rv in ((this_year, r_ch0), (next_year, r_ch1)) if rv is not None
        ]
        if rev_bits:
            ch_note_bits.append("跨月修订 " + " / ".join(rev_bits))
    china_note = (
        f"<p id='en-steo-china-note' class='en-stat'><span class='en-lbl'>中国年均消费：</span>"
        f"{' · '.join(ch_note_bits)}</p>"
        if ch_note_bits else ""
    )

    out.extend(_render_steo_charts(
        steo, snaps, today, charts_dir,
        prev_steo=prev_steo, prev_snap=s0, bal_note=bal_note, oecd_note=oecd_note, china_note=china_note,
    ))

    # 3. 1 行「供需增量天平」+ 分国别结构化数据落盘 summary.json（供研究 Agent 消费，控制台不再铺国别大表）
    d_prod_w = _diff(nxt_col["prod"] if nxt_col else None, cur_col["prod"] if cur_col else None)
    d_cons_w = _diff(nxt_col["cons"] if nxt_col else None, cur_col["cons"] if cur_col else None)
    d_net_w = _diff(d_prod_w, d_cons_w)
    if d_prod_w is not None and d_cons_w is not None and d_net_w is not None:
        d_opec = _diff(nxt_col["drivers"].get("PAPR_OPEC"), cur_col["drivers"].get("PAPR_OPEC"))
        d_nonopec = _diff(nxt_col["drivers"].get("PAPR_NONOPEC"), cur_col["drivers"].get("PAPR_NONOPEC"))
        d_nonoecd = _diff(nxt_col["drivers"].get("PATC_NON_OECD"), cur_col["drivers"].get("PATC_NON_OECD"))
        d_oecd_c = _diff(nxt_col["drivers"].get("PATC_OECD"), cur_col["drivers"].get("PATC_OECD"))
        d_ch = _diff(ch_nxt, ch_cur)
        sup_sub = " / ".join(b for b in (
            f"OPEC {d_opec:+.2f}" if d_opec is not None else "",
            f"非OPEC {d_nonopec:+.2f}" if d_nonopec is not None else "",
        ) if b)
        dem_core = " / ".join(b for b in (
            f"非OECD {d_nonoecd:+.2f}" if d_nonoecd is not None else "",
            f"OECD {d_oecd_c:+.2f}" if d_oecd_c is not None else "",
        ) if b)
        dem_sub = " · ".join(b for b in (dem_core, f"其中中国 {d_ch:+.2f}" if d_ch is not None else "") if b)
        sup_txt = f"供给 {_signed_price(d_prod_w, 'supply', 2)}" + (f"（{_esc(sup_sub)}）" if sup_sub else "")
        dem_txt = f"需求 {_signed_price(d_cons_w, 'demand', 2)}" + (f"（{_esc(dem_sub)}）" if dem_sub else "")
        net_lbl, scale_mod = (
            ("净收紧", " en-stat--tight") if d_net_w < -0.15 else
            ("净转松", " en-stat--loose") if d_net_w > 0.15 else
            ("基本平衡", "")
        )
        out.append(
            f"<p id='en-steo-scale' class='en-stat en-stat--scale{scale_mod}'>⚖️ "
            f"<span class='en-lbl'>{next_year} 年供需增量天平：</span>"
            f"{sup_txt} vs {dem_txt} → <b>{net_lbl} {_fmt_rev(d_net_w, side='balance')}</b> 百万桶/日</p>")

    has_rev = bool(s1 and s0)
    countries_meta = {}
    for sid, _name, _side, _grp, _role in _STEO_COUNTRY_DRIVERS:
        if not steo.get(sid):
            continue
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
        if has_rev:
            r0 = _diff(_vavg(sid, s1, str(this_year)), _vavg(sid, s0, str(this_year)))
            r1 = _diff(_vavg(sid, s1, str(next_year)), _vavg(sid, s0, str(next_year)))
            if r0 is not None:
                rec[f"rev_{this_year}"] = round(r0, 2)
            if r1 is not None:
                rec[f"rev_{next_year}"] = round(r1, 2)
        if v0 is None and v1 is None:
            mp_s = steo.get(sid) or {}
            if mp_s:
                lm, lv = max(mp_s.items())
                rec["latest_actual_month"] = lm
                rec["latest_actual"] = round(lv, 2)
        if rec:
            countries_meta[sid] = rec
    if countries_meta:
        meta["steo_countries"] = countries_meta

    return "".join(out), meta
