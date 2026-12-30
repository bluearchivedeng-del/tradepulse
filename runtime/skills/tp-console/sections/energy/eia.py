"""§九 子模块：EIA STEO 全球/分国别产需历史与预测、跨月修订考古（纯物理原油版 WASDE，零盘面价格噪音）。

聚焦「预期差修订（年度 + 最细单月）+ 全史月度趋势 + 全球结构博弈 + 国别年度/逐月归因」：
  - STEO 跨月修订考古置顶（eia_steo_vintage：今明两年年度总账修订 + 近 12 个月全球总账逐月修订）；
  - 参考 §八 韩国 `tenday_lines_chart` 的 6 张按月全史至预测折线图
    （全球总账 4 张：产量 vs 消费 / 隐含供需差 / OPEC 剩余产能 / OECD 商业库存[附历史区间与可用天数注记]；
    全球结构博弈 2 张：非 OPEC vs OPEC 供给阵营 / 非 OECD vs OECD 需求重心；
    历史实盘作起点、右侧阴影标预测区、有跨月快照时叠画上月虚线）；
  - 3 组 16 项重点国家/阵营产需拆解：同时展示年度概览表与近 12 个月逐月明细表（双快照次行直出单月修订 Δ，
    单快照次行暂显月环比），底部折叠收纳近 24 个月完整逐月明细。
"""
from datetime import date as _date
from pathlib import Path
import re

from console_ui import _esc
from tp import charts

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


def _fmt_rev(v, *, side="balance", digits=2, strong_at=None):
    """修订格式化：side='balance' 负=收紧绿/正=过剩红；'supply' 负=减产收紧绿/正=增产转松红；'demand' 正=增需收紧绿/负=减需转松红。"""
    if v is None:
        return "—"
    eps = 0.5 * (10 ** -digits)
    if abs(v) < eps:
        zero = "0" if digits == 0 else f"{0.0:.{digits}f}"
        return f"<span class='s6-dt-0'>{zero}</span>"
    if side == "demand":
        cls = "s6-dt-bull" if v > 0 else "s6-dt-bear"
    else:
        cls = "s6-dt-neg" if v < 0 else "s6-dt-pos"
    txt = f"{v:+,.{digits}f}"
    if strong_at is not None and abs(v) >= strong_at:
        txt = f"<strong>{txt}</strong>"
    return f"<span class='{cls}'>{txt}</span>"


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


def _fmt_month_hdr(ym, fc_from):
    """紧凑月表头：26-09，预测月叠加淡蓝底色与「预测」标注。"""
    short = f"{ym[2:4]}-{ym[5:7]}"
    if ym >= fc_from:
        return f"<th class='en-m-fc'>{_esc(short)}<br><span class='note'>预测</span></th>"
    return f"<th>{_esc(short)}</th>"


def _render_monthly_cell(cur_v, delta_v, *, side, digits=2, strong_at=None, is_fc=False, signed_val=False):
    """逐月单元格：上行当月值，下行单月修订 Δ（或单快照月环比）。"""
    fc_cls = " en-m-fc" if is_fc else ""
    if cur_v is None:
        return f"<td class='en-m-na{fc_cls}'>—</td>"
    v_str = f"{cur_v:+,.{digits}f}" if signed_val else f"{cur_v:,.{digits}f}"
    d_html = ("<span class='s6-dt-0'>—</span>" if delta_v is None
              else _fmt_rev(delta_v, side=side, digits=digits, strong_at=strong_at))
    return f"<td class='{fc_cls.strip()}'><div class='en-m-v'>{v_str}</div><div class='en-m-d'>{d_html}</div></td>"


def _render_global_monthly_rev_table(months, fc_from, cur_steo, prev_steo):
    """全球总账逐月修订明细表（最细单月视角：最新值 + 较上期单月修订 Δ），并返回 (html, monthly_bal_rev_map)。"""
    if not months:
        return "", {}
    cp, cc = cur_steo.get("PAPR_WORLD") or {}, cur_steo.get("PATC_WORLD") or {}
    pp, pc = prev_steo.get("PAPR_WORLD") or {}, prev_steo.get("PATC_WORLD") or {}
    c_bal = {m: cp[m] - cc[m] for m in set(cp) & set(cc)}
    p_bal = {m: pp[m] - pc[m] for m in set(pp) & set(pc)}

    specs = (
        ("全球液态产量 (百万桶/日)", cp, pp, "supply", 2, 0.15, False),
        ("全球液态消费 (百万桶/日)", cc, pc, "demand", 2, 0.15, False),
        ("隐含供需差 产−需 (百万桶/日)", c_bal, p_bal, "balance", 2, 0.15, True),
        ("OPEC 剩余产能 (百万桶/日)", cur_steo.get("COPS_OPEC") or {}, prev_steo.get("COPS_OPEC") or {},
         "balance", 2, 0.15, False),
        ("OECD 商业库存 (百万桶)", cur_steo.get("PASC_OECD_T3") or {}, prev_steo.get("PASC_OECD_T3") or {},
         "balance", 0, 15.0, False),
    )
    rows = []
    for label, cur_mp, prev_mp, side, digits, strong_at, signed_val in specs:
        if not any(m in cur_mp for m in months):
            continue
        tds = "".join(
            _render_monthly_cell(
                cur_mp.get(m), _diff(cur_mp.get(m), prev_mp.get(m)),
                side=side, digits=digits, strong_at=strong_at, is_fc=(m >= fc_from), signed_val=signed_val,
            )
            for m in months
        )
        rows.append(f"<tr><td><b>{_esc(label)}</b></td>{tds}</tr>")
    if not rows:
        return "", {}
    hdr = "<tr><th>全球总账逐月（上:本期 / 下:较上期修订）</th>" + "".join(
        _fmt_month_hdr(m, fc_from) for m in months) + "</tr>"
    bal_rev = {
        m: round(d, 3) for m in months
        if (d := _diff(c_bal.get(m), p_bal.get(m))) is not None
    }
    html = (
        "<div class='en-m-wrap'><table id='en-steo-rev-m' class='en-m'>"
        f"{hdr}{''.join(rows)}</table></div>"
    )
    return html, bal_rev


def _render_country_monthly_table(present_drivers, months, fc_from, steo, cur_steo, prev_steo, *, has_rev, table_id=None):
    """3 组 16 项重点国家/阵营逐月表：双快照时次行显示较上期单月修订 Δ；单快照时次行暂显月环比。"""
    if not present_drivers or not months:
        return ""
    colspan = 1 + len(months)
    sub_lbl = "上:当月值 / 下:较上期修订" if has_rev else "上:当月值 / 下:月环比"
    hdr = f"<tr><th>国家 / 阵营（百万桶/日 · {sub_lbl}）</th>" + "".join(
        _fmt_month_hdr(m, fc_from) for m in months) + "</tr>"
    rows = []
    for grp_key, grp_label in _STEO_DRIVER_GROUPS:
        grp_items = [it for it in present_drivers if it[3] == grp_key]
        if not grp_items:
            continue
        rows.append(f"<tr class='s6-grp'><td colspan='{colspan}'>{grp_label}</td></tr>")
        for sid, name, side, _grp, _role in grp_items:
            base_mp = steo.get(sid) or {}
            cur_mp = (cur_steo.get(sid) or {}) if has_rev else base_mp
            prev_mp = (prev_steo.get(sid) or {}) if has_rev else {}
            tds = []
            for m in months:
                if has_rev:
                    cv = cur_mp.get(m) if m in cur_mp else base_mp.get(m)
                    dv = _diff(cur_mp.get(m), prev_mp.get(m))
                else:
                    cv = base_mp.get(m)
                    dv = _diff(cv, base_mp.get(_shift_ym(m, -1)))
                tds.append(_render_monthly_cell(
                    cv, dv, side=side, digits=2, strong_at=0.15, is_fc=(m >= fc_from),
                ))
            rows.append(f"<tr><td><b>{_esc(name)}</b></td>{''.join(tds)}</tr>")
    tid = f" id='{table_id}'" if table_id else ""
    return f"<div class='en-m-wrap'><table{tid} class='en-m'>{hdr}{''.join(rows)}</table></div>"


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
    """全球原油供需预测与跨月修订考古（EIA STEO · 原油版 WASDE）：
      1. 跨月修订考古表置顶直出（第一时间抓取今明两年供需差的上修/下修预期差）；
      2. 6 张按月全史至预测折线图直出（全球总账 4 张 + 全球结构博弈 2 张，有跨月快照时叠画上月虚线对比修订）；
      3. 3 组 16 项重点国家/阵营产需拆解直出 + 分国别逐季完整明细收入折叠块。"""
    out = ["<h3 id='en-steo'>全球原油供需预测与跨月修订考古（EIA STEO · 原油版 WASDE）</h3>"]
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

    # 加载最近两期跨月快照（同时支撑：年度/逐月修订考古 + 6 张月度图上月虚线叠画 + 国别年度与逐月修订）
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

    # 1. STEO 跨月修订考古（置顶主屏：同时呈现年度总账修订 + 近 12 个月最细逐月修订）
    meta["steo_rev_balance_mmbd"] = {}
    if not s1 or not s0:
        out.append(
            f"<p class='note'>⏸ <b>STEO 跨月修订考古:待命</b>——现有快照 {len(snaps)} 份"
            + (f"（{_esc(snaps[0])}→{_esc(snaps[-1])}）" if snaps else "")
            + "，尚无跨月基线可比；自第二份跨月快照起自动对比年度及逐月修订，并在下方月度图叠画上月虚线。</p>")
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
        g_months, g_fc_from = _steo_month_window(
            cur_steo or steo, snaps, today, back=4, ahead=7,
            sids=("PAPR_WORLD", "PATC_WORLD", "COPS_OPEC", "PASC_OECD_T3"),
        )
        gm_html, bal_rev_m = _render_global_monthly_rev_table(g_months, g_fc_from, cur_steo, prev_steo)
        if bal_rev_m:
            meta["steo_rev_monthly_balance_mmbd"] = bal_rev_m
        if gm_html:
            rv_rows.append(gm_html)
            rv_rows.append(
                "<p class='note'>上表为最细单月修订（过去 4 个实盘月 + 未来 8 个预测月；"
                "单月变动 ≥ 0.15 百万桶/日或 OECD 库存 ≥ 15 百万桶加粗标注）。</p>")
        out.append("".join(rv_rows))

    # 2. 6 张按月全史至预测折线图（含上月快照虚线叠画 + OECD 历史区间注记）
    out.extend(_render_steo_charts(
        steo, snaps, today, charts_dir,
        prev_steo=prev_steo, prev_snap=s0, oecd_range_note=oecd_range_note,
    ))

    # 3. 重点国家/阵营产需驱动与修订拆解（主屏同时展示年度概览 + 近 12 个月逐月明细；底部折叠近 24 个月全月明细）
    present_drivers = [
        item for item in _STEO_COUNTRY_DRIVERS
        if steo.get(item[0])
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
                role_txt = role
                if v0 is None and v1 is None:
                    mp_s = steo.get(sid) or {}
                    if mp_s:
                        lm, lv = max(mp_s.items())
                        rec["latest_actual_month"] = lm
                        rec["latest_actual"] = round(lv, 2)
                        role_txt = f"{role}（仅实盘月 · 最新 {lm}: {lv:,.2f}，见下方逐月表）"
                if rec:
                    countries_meta[sid] = rec
                d_rows.append(
                    f"<tr><td><b>{_esc(name)}</b></td>"
                    f"<td>{'—' if v0 is None else f'{v0:,.2f}'}</td>"
                    f"<td>{'—' if v1 is None else f'{v1:,.2f}'}</td>"
                    f"<td>{_signed_price(yoy_d, side, 2)}</td>"
                    f"{rev_tds}<td class='note'>{_esc(role_txt)}</td></tr>")
        if countries_meta:
            meta["steo_countries"] = countries_meta
        out.append(
            "<h4 id='en-steo-drivers'>重点国家/阵营产需拆解（年度概览 + 逐月精细修订）</h4>"
            f"<table>{d_head}{''.join(d_rows)}</table>")

        # 同屏直出：近 12 个月逐月明细（4 个实盘月 + 8 个预测月；双快照显示单月修订 Δ，单快照暂显月环比）
        drv_sids = tuple(item[0] for item in present_drivers)
        m12, m_fc_from = _steo_month_window(steo, snaps, today, back=4, ahead=7, sids=drv_sids)
        if m12:
            m12_note = (
                f"近 {len(m12)} 个月逐月明细与最细单月修订（{_esc(m12[0])} 至 {_esc(m12[-1])} · "
                f"次行=较 {_esc(s0)} 单月修订 Δ，|Δ|≥0.15 加粗；沙特/伊朗官方仅发实盘月）。"
                if has_rev else
                f"近 {len(m12)} 个月逐月明细（{_esc(m12[0])} 至 {_esc(m12[-1])} · "
                "当前仅 1 份快照，次行暂展示月环比；下期跨月快照落地后自动切为单月修订 Δ；沙特/伊朗官方仅发实盘月）。"
            )
            out.append(f"<p class='note'>{m12_note}</p>")
            out.append(_render_country_monthly_table(
                present_drivers, m12, m_fc_from, steo, cur_steo, prev_steo,
                has_rev=has_rev, table_id="en-steo-drivers-m",
            ))

        # 折叠明细：近 24 个月完整逐月产需与修订明细（零信息损失）
        m24, m24_fc_from = _steo_month_window(steo, snaps, today, back=11, ahead=12, sids=drv_sids)
        if m24:
            m24_tbl = _render_country_monthly_table(
                present_drivers, m24, m24_fc_from, steo, cur_steo, prev_steo, has_rev=has_rev,
            )
            sub_desc = "含逐月修订 Δ" if has_rev else "含月环比"
            out.append(
                f"<details><summary>📊 展开分国别完整逐月产需明细（{_esc(m24[0])} 至 {_esc(m24[-1])}，共 {len(m24)} 个月 · {sub_desc}）</summary>"
                f"{m24_tbl}</details>")

    return "".join(out), meta
