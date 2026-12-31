"""§九 中国海关月报（供需与量价透视）纯静态 HTML 渲染器（零 JS、全字段 XSS 转义）。

分六大清晰子块（语义锚点 #china / #cn-*），首版保留完整冗余视图便于审视与后续瘦身：
  ① #cn-total  ：宏观供需总账 + SITC 初级/制成品二分 + 贸易循环 + 企业主体(含单月差分)
  ② #cn-mom    ：方向雷达——近12月环比增量矩阵（HS2品类 × 境外伙伴，出口&进口双侧 + 贡献第一拆解）
  ③ #cn-imp-vp ：进口侧实物需求与价格压力（18锚定品量价归因表[标纯价/含结构] + 双轴图 + 去噪价格雷达）
  ④ #cn-exp-vp ：出口侧供给定价权与内卷度（18锚定品量价归因表[含占出口同比增量份额 + 总量/算力链汇总行] + 双轴图 + 去噪价格雷达 + 无量重磅大类）
  ⑤ #cn-partner：外需版图双图(含拉美/非洲与近岸国) + 集团/六大洲/前15国(含顺逆差) + 3月滚动去向崩塌/激增榜
  ⑥ #cn-cross  ：4 张跨源实证互验卡（美豆/原油STEO/东亚镜像/TradeNow海运物量）+ 后台高维侧写折叠
"""
import html as _html
from pathlib import Path
import statistics as _st

from tp import indicators, parse

from .charts_cn import multiline_chart, vp_dual_axis_chart
from .data import _load_top_breakdown
from .labels import COMPUTE_CHAIN_CAPTION, hs2_cn, partner_cn

# 中国体量环比增量矩阵默认门槛（10 亿美元；空/小样本自动降级至 0 以兼容单测小库）
CN_ROW_MIN = 10e8
_NW = 12

CHINA_CSS = """
.cn-nav{display:flex;flex-wrap:wrap;gap:6px 12px;background:#f8fafc;border:1px solid #e2e8f0;
border-radius:6px;padding:8px 12px;margin:10px 0 16px;font-size:.86em}
.cn-nav a{color:#2563eb;text-decoration:none;white-space:nowrap}
.cn-nav a:hover{text-decoration:underline}
.cn-stat{margin:8px 0 12px;padding:8px 12px;border-left:4px solid #2563eb;
border-radius:0 5px 5px 0;background:#f0f7ff;color:#1e293b;font-size:.9em;line-height:1.55}
.cn-stat--alt{border-left-color:#0f766e;background:#f0fdfa}
.cn-stat--sitc{border-left-color:#7c3aed;background:#f5f3ff}
.cn-stat--warn{border-left-color:#d97706;background:#fffbeb}
.cn-stat b{color:#0f172a}
.cn-lbl{color:#1d4ed8;font-weight:700}
.cn-stat--alt .cn-lbl{color:#0f766e}
.cn-stat--sitc .cn-lbl{color:#6d28d9}
.cn-stat--warn .cn-lbl{color:#b45309}
.cn-tbl-wrap{overflow-x:auto;margin:6px 0 14px}
table.cn-vp{border-collapse:collapse;font-size:.83em;font-variant-numeric:tabular-nums;width:100%}
table.cn-vp th,table.cn-vp td{border:1px solid #cbd5e1;padding:4px 6px;text-align:right;white-space:nowrap}
table.cn-vp th{background:#f1f5f9;color:#1e293b;font-weight:700}
table.cn-vp th:first-child,table.cn-vp td:first-child{text-align:left}
table.cn-vp th:last-child,table.cn-vp td:last-child{text-align:left}
table.cn-vp tr.cn-grp td{background:#f8fafc;color:#475569;font-weight:700;text-align:left;
font-size:.9em;border-top:1.5px solid #94a3b8;padding:3px 6px}
table.cn-vp tr.cn-sum td{background:#fff;border-top:2px solid #64748b;font-weight:700}
table.cn-vp tr.cn-sum-chain td{border-top:1px dashed #94a3b8;font-weight:600}
/* 末列(份额)右对齐；分组行单元格同时是首末列，须排除以保持其左对齐 */
table.cn-vp.cn-vp-share th:last-child,table.cn-vp.cn-vp-share tr:not(.cn-grp) td:last-child{text-align:right}
/* 带份额列的出口表比内容栏宽：横向滚动看最右列时固定首列品名（折叠边框下粘性格右边框不随动，用阴影补一条） */
table.cn-vp.cn-vp-share th:first-child,table.cn-vp.cn-vp-share td:first-child{position:sticky;left:0;z-index:1;
background:#fff;box-shadow:1px 0 0 #cbd5e1}
table.cn-vp.cn-vp-share th:first-child{background:#f1f5f9;z-index:2}
table.cn-vp.cn-vp-share tr.cn-grp td:first-child{background:#f8fafc}
table.cn-vp.cn-vp-share tr.cn-sum td:first-child{background:#fff}
.cn-sub{display:block;font-size:.84em;color:#64748b;font-weight:400}
.cn-up{color:#dc2626;font-weight:600}
.cn-dn{color:#15803d;font-weight:600}
.cn-dim{color:#94a3b8}
.cn-pill{display:inline-block;padding:1px 6px;border-radius:4px;font-size:.84em;font-weight:700;white-space:nowrap}
.cn-q-hot{background:#fee2e2;color:#b91c1c;border:1px solid #fecaca}
.cn-q-warn{background:#fef3c7;color:#b45309;border:1px solid #fde68a}
.cn-q-cool{background:#dbeafe;color:#1d4ed8;border:1px solid #bfdbfe}
.cn-q-weak{background:#dcfce7;color:#166534;border:1px solid #bbf7d0}
.cn-q-shift{background:#ede9fe;color:#6d28d9;border:1px solid #ddd6fe}
.cn-q-neu{background:#f1f5f9;color:#475569;border:1px solid #e2e8f0}
.cn-shk{display:inline-block;padding:0 5px;border-radius:3px;font-size:.78em;font-weight:700;margin-left:4px;vertical-align:1px}
.cn-shk-up{background:#dc2626;color:#fff}
.cn-shk-dn{background:#15803d;color:#fff}
.cn-pk{display:inline-block;padding:0 4px;border-radius:3px;font-size:.76em;font-weight:600;margin-left:3px;vertical-align:1px}
.cn-pk-pure{background:#ecfdf5;color:#047857;border:1px solid #a7f3d0}
.cn-pk-mix{background:#f1f5f9;color:#475569;border:1px solid #cbd5e1}
.cn-pct{display:inline-block;padding:0 4px;border-radius:3px;font-size:.82em;font-weight:600;background:#f1f5f9;color:#475569}
.cn-pct-hi{background:#fee2e2;color:#b91c1c}
.cn-pct-lo{background:#dcfce7;color:#15803d}
.cn-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px;margin:8px 0 14px}
.cn-card{border:1px solid #cbd5e1;border-radius:6px;padding:9px 11px;background:#f8fafc;font-size:.87em;line-height:1.5}
.cn-card h4{margin:0 0 5px;font-size:.98em;color:#0f172a;border-bottom:1px solid #e2e8f0;padding-bottom:3px}
"""


def _esc(val) -> str:
    return _html.escape("" if val is None else str(val), quote=True)


def _fmt_eok(val_usd, digits=1, signed=False) -> str:
    if val_usd is None:
        return "—"
    v = val_usd / 1e8
    return f"{v:+,.{digits}f}" if signed else f"{v:,.{digits}f}"


def _fmt_bal_cell(bal_usd) -> str:
    if bal_usd is None:
        return "<td class='cn-dim'>—</td>"
    cls = "cn-up" if bal_usd > 0 else ("cn-dn" if bal_usd < 0 else "cn-dim")
    return f"<td><span class='{cls}'>{bal_usd / 1e8:+,.1f}</span></td>"


def _fmt_pct(v, digits=1) -> str:
    if v is None:
        return "—"
    cls = "cn-up" if v > 0.05 else ("cn-dn" if v < -0.05 else "cn-dim")
    return f"<span class='{cls}'>{v:+.{digits}f}%</span>"


def _fmt_pct_plain(v, digits=1) -> str:
    if v is None:
        return "—"
    return f"{v:+.{digits}f}%"


def _fmt_share(v) -> str:
    return f"{v:.1f}%" if v is not None else "—"


def _fmt_share_signed(v) -> str:
    """占总量同比增量的份额：带符号着色（红正绿负，同 _fmt_pct 口径），不可计者为 —。"""
    if v is None:
        return "<span class='cn-dim'>—</span>"
    cls = "cn-up" if v > 0.05 else ("cn-dn" if v < -0.05 else "cn-dim")
    return f"<span class='{cls}'>{v:+.1f}%</span>"


def _fmt_qty(v) -> str:
    if v is None:
        return "—"
    a = abs(v)
    if a >= 1000:
        return f"{v:,.0f}"
    if a >= 10:
        return f"{v:,.1f}"
    return f"{v:,.2f}"


def _fmt_price(v) -> str:
    if v is None:
        return "—"
    a = abs(v)
    if a >= 1000:
        return f"{v:,.0f}"
    if a >= 10:
        return f"{v:,.1f}"
    return f"{v:,.2f}"


def _pct_pill(p) -> str:
    if p is None:
        return "<span class='cn-dim'>—</span>"
    cls = "cn-pct-hi" if p >= 80 else ("cn-pct-lo" if p <= 20 else "")
    return f"<span class='cn-pct {cls}'>{p:.0f}%</span>"


def _fmt_attr(dv, dv_q, dv_p) -> str:
    """格式化金额变动归因：总Δ (量Δ / 价Δ)，单位亿美元。"""
    if dv is None:
        return "<span class='cn-dim'>—</span>"
    cls = "cn-up" if dv > 0 else ("cn-dn" if dv < 0 else "cn-dim")
    head = f"<span class='{cls}'>{dv / 1e8:+.1f}亿</span>"
    if dv_q is None or dv_p is None:
        return head
    q_s = f"量{dv_q / 1e8:+.1f}"
    p_s = f"价{dv_p / 1e8:+.1f}"
    if abs(dv_p) >= abs(dv_q) * 1.5 and abs(dv_p) >= 0.5e8:
        p_s = f"<b>{p_s}</b>"
    elif abs(dv_q) >= abs(dv_p) * 1.5 and abs(dv_q) >= 0.5e8:
        q_s = f"<b>{q_s}</b>"
    return f"{head}<span class='cn-sub'>{q_s} / {p_s}</span>"


def _badge(label="实体") -> str:
    return f'<span class="lay l-phy">{_esc(label)}</span>'


def _flow_gate(title: str, *, imp: bool = False) -> str:
    cls = "flow-gate" if imp else "flow-gate flow-gate-x"
    return f"<div class='{cls}'>▍{_esc(title)}</div>"


# ==================== ② 缺期安全的中国版近 12 月环比增量矩阵 ====================

def _render_cn_mom_matrix(
    series: dict[str, dict[str, float]],
    name_fn,
    tot: dict[str, float],
    flow_lbl: str,
    issues: dict,
    *,
    row_min: float = CN_ROW_MIN,
    tot_label: str | None = None,
) -> tuple[list[str], dict]:
    """适配中国海关的近 12 月环比增量矩阵（沿用 §八 视觉语法，严格规避合并期与官网缺页）。"""
    combined, gaps = issues["combined"], issues["gaps"]
    tms = sorted(m for m in tot if m not in gaps)
    if not tms:
        return [], {"last": None, "top1": None}
    last = tms[-1]

    def _valid_pair(m: str) -> bool:
        pm = parse.shift_ym(m, -1)
        return m not in combined and pm not in combined and pm not in gaps

    out = []
    if _valid_pair(last):
        def _med_mm(mm: str, excl: str) -> float:
            h = []
            for m in tms:
                if m[5:7] == mm and m != excl and _valid_pair(m):
                    pv, cv = tot.get(parse.shift_ym(m, -1)), tot.get(m)
                    if pv and cv is not None:
                        h.append(cv / pv - 1.0)
            return _st.median(h) if len(h) >= 3 else 0.0

        pm1 = parse.shift_ym(last, -1)
        if tot.get(pm1) and tot.get(last) is not None:
            mom_t = 100.0 * (tot[last] / tot[pm1] - 1.0)
            med_cur = _med_mm(last[5:7], last)
            ex_cur = mom_t / 100.0 - med_cur
            old = "down" if ex_cur >= 0 else "up"
            run = 0
            for k in range(1, 24):
                mk = parse.shift_ym(last, -k)
                if not _valid_pair(mk):
                    break
                pvk, cvk = tot.get(parse.shift_ym(mk, -1)), tot.get(mk)
                if not pvk or cvk is None:
                    break
                ex_k = (cvk / pvk - 1.0) - _med_mm(mk[5:7], mk)
                if ("up" if ex_k >= 0 else "down") == old:
                    run += 1
                else:
                    break
            if run >= 3:
                dirw = "走强" if old == "up" else "走弱"
                neww = "转弱" if old == "up" else "转强"
                out.append(
                    f"<p class='warnline'>⚠ 拐点事实：扣除历史同月环比中位数(季节性)后，"
                    f"{_esc(flow_lbl)}总量连续 {run} 个月{dirw}，本月{neww}——"
                    f"本月环比 {indicators.fmt_yoy(mom_t)} vs 历史 {last[5:7]} 月环比中位数 "
                    f"{med_cur * 100:+.1f}%。下表回答「谁在减速、谁在接棒」。</p>"
                )

    mwin = tms[-_NW:]
    n_m = len(mwin)
    momw: dict[str, list[float | None]] = {}
    for k, mp in series.items():
        momw[k] = [
            (mp[m] - mp[parse.shift_ym(m, -1)])
            if (_valid_pair(m) and mp.get(m) is not None and mp.get(parse.shift_ym(m, -1)) is not None)
            else None
            for m in mwin
        ]

    eff_min = row_min
    latest_abs = [abs(momw[k][-1]) for k in momw if momw[k][-1] is not None]
    if latest_abs and max(latest_abs) < eff_min:
        eff_min = 0.0

    top_sets = [
        {k for _, k in sorted(
            ((abs(momw[k][i]), k) for k in momw if momw[k][i] is not None),
            reverse=True,
        )[:8]}
        for i in range(n_m)
    ]
    mrows = [
        k for _, k in sorted(
            ((abs(momw[k][-1]), k) for k in momw if momw[k][-1] is not None),
            reverse=True,
        )[:8]
        if abs(momw[k][-1]) >= eff_min
    ]
    mset = set(mrows)
    cntw = {k: sum(1 for s_ in top_sets if k in s_) for k in momw}
    prev_cnt = {k: sum(1 for s_ in top_sets[:-1] if k in s_) for k in momw}
    faded = sorted(
        (k for k in momw if k not in mset
         and prev_cnt[k] >= max(2, (n_m - 1) // 2 + 1)
         and momw[k][-1] is not None
         and abs(momw[k][-1]) >= eff_min * 0.5),
        key=lambda k: (-prev_cnt[k], -max((abs(v) for v in momw[k][:-1] if v is not None), default=0.0)),
    )[:3]
    shown = mrows + faded

    abs_vals = sorted(abs(v) for k in shown for v in momw[k] if v is not None)
    scale = (abs_vals[min(int(len(abs_vals) * 0.90), len(abs_vals) - 1)] or abs_vals[-1]) if abs_vals else 0.0

    def _mtxt(v):
        return f"{v / 1e8:+.1f}" if v is not None else "—"

    def _mcell(v, is_last=False):
        if v is None:
            return "<td class='cur'>—</td>" if is_last else "<td>—</td>"
        cls = []
        if v < 0:
            cls.append("neg")
        if abs(v) < 2e8:
            cls.append("dim")
        if is_last:
            cls.append("cur")
        heat = ""
        if scale and abs(v) >= 2e8:
            r = min(abs(v) / scale, 1.0)
            if r >= 0.20:
                a = 0.22 if r >= 0.80 else (0.14 if r >= 0.45 else 0.07)
                rgb = "22,163,74" if v < 0 else "220,38,38"
                heat = f" style='background:rgba({rgb},{a})'"
        ca = f" class='{' '.join(cls)}'" if cls else ""
        return f"<td{ca}{heat}>{_mtxt(v)}</td>"

    tt_row = [
        (tot[m] - tot[parse.shift_ym(m, -1)])
        if (_valid_pair(m) and tot.get(m) is not None and tot.get(parse.shift_ym(m, -1)) is not None)
        else None
        for m in mwin
    ]
    rest_cnt = max(0, len(series) - len(shown))
    rest_row = [
        (tt_row[i] - sum(v for v in (momw[k][i] for k in shown) if v is not None))
        if tt_row[i] is not None else None
        for i in range(n_m)
    ]

    headers, yr = [], None
    for i, m in enumerate(mwin):
        y, mm = m[2:4], m[5:7]
        lab = f"{y}-{mm}" if y != yr else mm
        yr = y
        headers.append(f"<th class='cur'>{_esc(lab)} ▼</th>" if i == n_m - 1 else f"<th>{_esc(lab)}</th>")

    def _row_html(k, faded_row=False):
        if faded_row:
            tag = f"<span class='tag-fade'>{prev_cnt[k]}/{n_m} 淡出</span>"
            tr_cls = " class='fade-row'"
        elif cntw[k] == 1:
            tag = "<span class='tag-new'>首入</span>"
            tr_cls = ""
        else:
            tag = f"<span class='tag-cnt'>{cntw[k]}/{n_m}</span>"
            tr_cls = ""
        cells = "".join(_mcell(v, is_last=(i == n_m - 1)) for i, v in enumerate(momw[k]))
        return f"<tr{tr_cls}><td><div class='cat-cell'><span>{_esc(name_fn(k))}</span>{tag}</div></td>{cells}</tr>"

    tot_cells = "".join(
        f"<td class='cur'>{_mtxt(v)}</td>" if i == n_m - 1 else f"<td>{_mtxt(v)}</td>"
        for i, v in enumerate(tt_row)
    )
    rest_cells = "".join(
        f"<td class='cur'>{_mtxt(v)}</td>" if i == n_m - 1 else f"<td>{_mtxt(v)}</td>"
        for i, v in enumerate(rest_row)
    )
    fade_block = ""
    if faded:
        fade_block = (
            f"<tr class='fade-sep'><td colspan='{n_m + 1}'>"
            f"本月淡出(前 {n_m - 1} 月高频进前 8)</td></tr>"
            + "".join(_row_html(k, faded_row=True) for k in faded)
        )

    eff_tot_lbl = tot_label or f"{flow_lbl}总量"
    out.append(
        "<div style='overflow-x:auto'><table class='mtx'>"
        "<tr><th>品类 / 伙伴(亿美元·环比Δ)</th>" + "".join(headers) + "</tr>"
        f"<tr class='tot-row'><td>{_esc(eff_tot_lbl)}</td>{tot_cells}</tr>"
        + "".join(_row_html(k) for k in mrows)
        + fade_block
        + f"<tr class='rest-row'><td>其余 {rest_cnt} 项合计</td>{rest_cells}</tr>"
        "</table></div>"
    )

    top1 = None
    if mrows:
        k0 = mrows[0]
        top1 = {
            "key": k0,
            "label": name_fn(k0),
            "mom_usd": momw[k0][-1],
            "cur_usd": series[k0].get(last),
        }
    return out, {"last": last, "top1": top1}


def _render_top1_box(top1: dict | None, breakdown: list[dict], *, flow_lbl: str, bd_title: str) -> str:
    if not top1 or top1["mom_usd"] is None:
        return ""
    d = top1["mom_usd"]
    cls = "tag-topn" if d < 0 else "tag-top"
    bd_txt = " · ".join(
        f"{_esc(x['label'])} {x['cur_usd'] / 1e8:.1f}"
        + (f"({x['mom_usd'] / 1e8:+.1f})" if x["mom_usd"] is not None else "")
        for x in breakdown
    ) or "<span class='note'>—</span>"
    return (
        "<table class='mtx' style='width:auto;margin-top:4px'>"
        f"<tr><th>本月{_esc(flow_lbl)}环比贡献第 1</th><th>环比Δ(亿$)</th>"
        f"<th>本期(亿$)</th><th>{_esc(bd_title)}(亿$·括号为环比Δ)</th></tr>"
        f"<tr><td style='text-align:left'><b>{_esc(top1['label'])}</b> "
        f"<span class='{cls}'>贡献第1</span></td>"
        f"<td>{d / 1e8:+.1f}</td>"
        f"<td>{_fmt_eok(top1['cur_usd'])}</td>"
        f"<td style='text-align:left'>{bd_txt}</td></tr></table>"
    )


# ==================== ① 总量脉冲、SITC 二分与贸易循环 ====================

def _render_total_block(snap: dict, charts_dir: Path) -> list[str]:
    out = ["<h3 id='cn-total'>九.1、供需总账与贸易循环（宏观底盘）</h3>"]
    totals = snap["totals"]
    issues = snap["issues"]
    latest = snap["latest"]

    if totals:
        by_m = {t["month"]: t for t in totals}
        out.append(
            "<div class='cn-tbl-wrap'><table><tr><th>期</th><th>出口(亿$)</th><th>出口环比</th>"
            "<th>出口同比</th><th>进口(亿$)</th><th>进口环比</th><th>进口同比</th>"
            "<th>顺差(亿$)</th><th>页数/注</th></tr>"
        )
        for t in totals[-7:][::-1]:
            m = t["month"]
            pm = by_m.get(parse.shift_ym(m, -1))
            mom_e = t["mom_exp"]
            if mom_e is None and pm and pm["exp_m"] and t["exp_m"] is not None:
                mom_e = 100.0 * (t["exp_m"] / pm["exp_m"] - 1.0)
            mom_i = t["mom_imp"]
            if mom_i is None and pm and pm["imp_m"] and t["imp_m"] is not None:
                mom_i = 100.0 * (t["imp_m"] / pm["imp_m"] - 1.0)
            iss = issues["by_month"].get(m)
            tag = (
                f"{iss['tables']}页" + ("·合并" if m in issues["combined"] else "")
                if iss else ("缺归档页" if m in issues["gaps"] else "—")
            )
            out.append(
                f"<tr><td><b>{_esc(m)}</b></td>"
                f"<td>{_fmt_eok((t['exp_m'] * 1e6) if t['exp_m'] is not None else None)}</td>"
                f"<td>{_fmt_pct(mom_e)}</td><td>{_fmt_pct(t['yoy_exp'])}</td>"
                f"<td>{_fmt_eok((t['imp_m'] * 1e6) if t['imp_m'] is not None else None)}</td>"
                f"<td>{_fmt_pct(mom_i)}</td><td>{_fmt_pct(t['yoy_imp'])}</td>"
                f"<td>{_fmt_eok((t['bal_m'] * 1e6) if t['bal_m'] is not None else None)}</td>"
                f"<td class='note'>{_esc(tag)}</td></tr>"
            )
        out.append("</table></div>")

        t0 = parse.shift_ym(latest, -11) if latest else None
        shade = (t0, latest, f"近12月({t0}起)") if (t0 and latest) else None
        exp_pts = [(t["month"], t["exp_m"] / 100.0) for t in totals if t["exp_m"] is not None]
        imp_pts = [(t["month"], t["imp_m"] / 100.0) for t in totals if t["imp_m"] is not None]
        bal_pts = [(t["month"], t["bal_m"] / 100.0) for t in totals if t["bal_m"] is not None]

        if multiline_chart(
            {"出口": exp_pts, "进口": imp_pts},
            "中国月度进出口总值：出口 vs 进口(亿美元，2019起)",
            charts_dir / "cnc_total_exp_imp.svg",
            colors=("#2563eb", "#dc2626"),
            shade=shade,
            unit="亿",
        ):
            out.append(
                "<figure><img src='charts/cnc_total_exp_imp.svg' "
                "alt='中国月度进出口总值' loading='lazy'></figure>"
            )
        if multiline_chart(
            {"贸易顺差": bal_pts},
            "中国月度贸易顺差(亿美元，2019起)",
            charts_dir / "cnc_trade_bal.svg",
            colors=("#059669",),
            shade=shade,
            unit="亿",
            zero_line=True,
        ):
            out.append(
                "<figure><img src='charts/cnc_trade_bal.svg' "
                "alt='中国月度贸易顺差' loading='lazy'></figure>"
            )

    # 高亮条 1：SITC G1 初级产品(原料) vs G2 工业制成品 宏观供需二分
    sitc = snap.get("sitc_l1") or {}
    g1, g2 = sitc.get("G1"), sitc.get("G2")
    if g1 and g2:
        out.append(
            f"<p class='cn-stat cn-stat--sitc'><span class='cn-lbl'>大宗原料 vs 工业制造二分（{_esc(latest)} · SITC）：</span>"
            f"进口——初级产品(大宗原料) <b>{_fmt_eok(g1['imp_usd'])}亿$</b>（占进口 {_fmt_share(g1['imp_share'])}，同比 {_fmt_pct(g1['yoy_imp'])}）"
            f" vs 工业制成品 <b>{_fmt_eok(g2['imp_usd'])}亿$</b>（占进口 {_fmt_share(g2['imp_share'])}，同比 {_fmt_pct(g2['yoy_imp'])}）；"
            f"工业制成品净顺差 <b>{_fmt_eok(g2['bal_usd'], signed=True)}亿$</b>"
            f"（初级产品净逆差 <b>{_fmt_eok(g1['bal_usd'], signed=True)}亿$</b>）。</p>"
        )

    # 高亮条 2：贸易方式循环（一般贸易 + 进料加工进口领先指标 + 保税物流蓄水池）
    rsum = snap["regime"].get("summary") or {}
    if rsum:
        bits = []
        if rsum.get("ordinary_exp_share") is not None:
            bits.append(
                f"一般贸易占出口 <b>{rsum['ordinary_exp_share']:.1f}%</b>"
                f"（同比 {_fmt_pct(rsum.get('ordinary_exp_yoy'))}）"
            )
        if rsum.get("processing_with_imp_mat_imp_yoy") is not None:
            bits.append(
                f"进料加工进口(出口领先单) <b>{_fmt_eok(rsum.get('processing_with_imp_mat_imp_usd'))}亿$</b>"
                f"（同比 {_fmt_pct(rsum.get('processing_with_imp_mat_imp_yoy'))}）"
            )
        if rsum.get("bonded_logistics_imp_yoy") is not None or rsum.get("warehouse_imp_yoy") is not None:
            sub_b = " / ".join(
                s for s in (
                    f"特殊区物流 {_fmt_pct(rsum.get('bonded_logistics_imp_yoy'))}"
                    if rsum.get("bonded_logistics_imp_yoy") is not None else "",
                    f"保税仓 {_fmt_pct(rsum.get('warehouse_imp_yoy'))}"
                    if rsum.get("warehouse_imp_yoy") is not None else "",
                ) if s
            )
            bits.append(f"保税蓄水池进口（占进口 {rsum.get('bonded_total_imp_share') or 0:.1f}%）：{sub_b}")
        if bits:
            out.append(
                f"<p class='cn-stat'><span class='cn-lbl'>贸易循环底盘（{_esc(latest)}）：</span>"
                + " ｜ ".join(bits) + "。</p>"
            )

    # 高亮条 3：微观企业主体（年初累计 YTD + 当月差分占比）
    ent = snap["enttype"]
    if ent:
        ebits = []
        for fl, fl_cn in (("exp", "出口"), ("imp", "进口")):
            d = ent.get(fl)
            if not d:
                continue
            if d["overflow"]:
                ebits.append(f"{fl_cn}主体：本期官方大额格溢出(###)，跳过求和防失真")
            else:
                md = d.get("m_diff")
                diff_txt = (
                    f"；当月差分占比：民企 {md['poe_share']:.1f}% / 外资 {md['fie_share']:.1f}% / 国企 {md['soe_share']:.1f}%"
                    if md else ""
                )
                ebits.append(
                    f"{fl_cn}累计：民企 <b>{d['poe_share']:.1f}%</b>({_fmt_pct(d['yoy_poe_ytd'])}) · "
                    f"外资 <b>{d['fie_share']:.1f}%</b>({_fmt_pct(d['yoy_fie_ytd'])}) · "
                    f"国企 <b>{d['soe_share']:.1f}%</b>({_fmt_pct(d['yoy_soe_ytd'])}){diff_txt}"
                )
        if ebits:
            out.append(
                f"<p class='cn-stat cn-stat--alt'><span class='cn-lbl'>微观供给主体（{_esc(latest)}）：</span>"
                + " ｜ ".join(ebits) + "。</p>"
            )

    reg_rows = snap["regime"].get("rows") or []
    if reg_rows:
        r_html = [
            f"<details><summary>📋 海关监管方式当月明细（{_esc(latest)}，前 8 项 · 含环比Δ与占比）</summary>"
            "<div class='cn-tbl-wrap'><table class='cn-vp'>"
            "<tr><th>监管方式</th><th>出口(亿$)</th><th>占比</th><th>出口环比Δ</th><th>出口同比</th>"
            "<th>进口(亿$)</th><th>占比</th><th>进口环比Δ</th><th>进口同比</th></tr>"
        ]
        for r in reg_rows[:8]:
            r_html.append(
                f"<tr><td>{_esc(r['cn'])}</td>"
                f"<td>{_fmt_eok(r['exp_usd'])}</td>"
                f"<td class='cn-dim'>{_fmt_share(r['exp_share'])}</td>"
                f"<td>{_fmt_eok(r['mom_exp_usd'], signed=True)}</td><td>{_fmt_pct(r['yoy_exp'])}</td>"
                f"<td>{_fmt_eok(r['imp_usd'])}</td>"
                f"<td class='cn-dim'>{_fmt_share(r['imp_share'])}</td>"
                f"<td>{_fmt_eok(r['mom_imp_usd'], signed=True)}</td><td>{_fmt_pct(r['yoy_imp'])}</td></tr>"
            )
        r_html.append("</table></div></details>")
        out.append("".join(r_html))

    return out


# ==================== ② 方向雷达：近 12 月环比增量矩阵 ====================

def _render_mom_block(snap: dict) -> list[str]:
    out = [
        "<h3 id='cn-mom'>九.2、方向雷达：近 12 月环比增量矩阵（谁在减速 · 谁在接棒）</h3>",
        "<p class='note'>沿用 §八 东亚矩阵口径（单位：亿美元；正红负绿，末月 |Δ| ≥ 10 亿进榜，其余并入「其余合计」；"
        "遇到官网合并期或 2024-09/10 缺页自动置空不误算）。同时给出 <b>HS2 品类</b> 与 <b>主要伙伴</b> 双维度。</p>",
    ]
    conn = snap["conn"]
    issues = snap["issues"]

    hs_es, hs_et, hs_en = snap["hs2_exp"]
    hs_is, hs_it, hs_in = snap["hs2_imp"]
    if hs_es and hs_et:
        out.append(_flow_gate("出口侧 · HS 两位章环比增量矩阵（全口径）", imp=False))
        mx, meta_x = _render_cn_mom_matrix(
            hs_es, lambda h: hs2_cn(h, hs_en.get(h, "")), hs_et, "出口", issues
        )
        out.extend(mx)
        if meta_x["top1"]:
            bd = _load_top_breakdown(conn, "exp", meta_x["last"], issues, by="hs", key=meta_x["top1"]["key"])
            out.append(_render_top1_box(meta_x["top1"], bd, flow_lbl="出口HS章", bd_title="主要去向伙伴"))

    if hs_is and hs_it:
        out.append(_flow_gate("进口侧 · HS 两位章环比增量矩阵（全口径）", imp=True))
        mi, meta_i = _render_cn_mom_matrix(
            hs_is, lambda h: hs2_cn(h, hs_in.get(h, "")), hs_it, "进口", issues
        )
        out.extend(mi)
        if meta_i["top1"]:
            bd = _load_top_breakdown(conn, "imp", meta_i["last"], issues, by="hs", key=meta_i["top1"]["key"])
            out.append(_render_top1_box(meta_i["top1"], bd, flow_lbl="进口HS章", bd_title="主要来源伙伴"))

    pe_s, pe_t = snap["partner_exp"]
    pi_s, pi_t = snap["partner_imp"]
    if pe_s and pe_t:
        out.append(_flow_gate("出口侧 · 主要贸易伙伴环比增量矩阵", imp=False))
        mxp, meta_xp = _render_cn_mom_matrix(pe_s, partner_cn, pe_t, "出口", issues)
        out.extend(mxp)
        if meta_xp["top1"]:
            bd = _load_top_breakdown(conn, "exp", meta_xp["last"], issues, by="partner", key=meta_xp["top1"]["key"])
            out.append(_render_top1_box(meta_xp["top1"], bd, flow_lbl="出口伙伴", bd_title="主要拉动 HS 章"))

    if pi_s and pi_t:
        out.append(_flow_gate("进口侧 · 境外贸易伙伴环比增量矩阵（不含约 7% 中国复进口）", imp=True))
        mip, meta_ip = _render_cn_mom_matrix(
            pi_s, partner_cn, pi_t, "境外伙伴进口", issues, tot_label="境外伙伴进口合计(不含复进口)"
        )
        out.extend(mip)
        if meta_ip["top1"]:
            bd = _load_top_breakdown(conn, "imp", meta_ip["last"], issues, by="partner", key=meta_ip["top1"]["key"])
            out.append(_render_top1_box(meta_ip["top1"], bd, flow_lbl="进口伙伴", bd_title="主要拉动 HS 章"))

    return out


# ==================== ③/④ 重点商品量价拆解 + 双轴图 + 去噪价格雷达 + 无量重磅大类 ====================

def _yoy_share_summary_rows(share: dict, flow_cn: str, latest: str) -> list[str]:
    """量价表表底汇总：总量（份额分母）与算力链小计；金额列对齐主表第 8 列起，份额列对齐末列。"""
    d_usd = share["total_delta_usd"]
    yoy = share.get("total_yoy")
    rows = [
        f"<tr class='cn-sum'><td colspan='7'>{flow_cn}总量（{_esc(latest)} "
        f"{_esc('1-2 月累计' if share['cum_mode'] else '当月')}，份额分母）</td>"
        f"<td><b>{_fmt_eok(share['total_usd'])}</b></td><td>{_fmt_attr(d_usd, None, None)}</td>"
        f"<td colspan='2' class='cn-dim'>{_esc('同比 ' + _fmt_pct_plain(yoy) if yoy is not None else '')}</td>"
        "<td><b>100%</b></td></tr>"
    ]
    if share.get("chain_n"):
        c_val, c_d = share.get("chain_val_usd"), share["chain_delta_usd"]
        c_yoy = (100.0 * c_d / (c_val - c_d)) if (c_val is not None and c_val - c_d) else None
        rows.append(
            f"<tr class='cn-sum cn-sum-chain'><td colspan='7'>其中：{_esc(COMPUTE_CHAIN_CAPTION)}</td>"
            f"<td><b>{_fmt_eok(c_val)}</b></td><td>{_fmt_attr(c_d, None, None)}</td>"
            f"<td colspan='2' class='cn-dim'>{_esc('同比 ' + _fmt_pct_plain(c_yoy) if c_yoy is not None else '')}</td>"
            f"<td><b>{_fmt_share_signed(100.0 * c_d / d_usd)}</b></td></tr>"
        )
    return rows


def _render_vp_table(rows: list[dict], *, flow: str, latest: str, yoy_share: dict | None = None) -> str:
    """锚定品量价表；yoy_share 给定时（出口侧）追加「占出口同比增量」列与表底总量/算力链汇总行。"""
    if not rows:
        return "<p class='note'>⏳ 重点商品量价数据待采集。</p>"
    any_cny = any(r.get("cny_smoothed") for r in rows)
    yoy_hdr = "1-2月累计Δ(量/价)" if any_cny else "同比Δ(量/价归因)"
    share = yoy_share or None
    flow_cn = "出口" if flow == "exp" else "进口"
    ncol = 12 if share else 11
    out = [
        "<div class='cn-tbl-wrap'>"
        f"<table class='cn-vp{' cn-vp-share' if share else ''}'>"
        f"<tr><th>宏观锚定品</th><th>当月实物量</th><th>量环比 / {'累计' if any_cny else ''}同比</th><th>量同月分位</th>"
        f"<th>隐含单价</th><th>价环比 / {'累计' if any_cny else ''}同比</th><th>价全史分位</th>"
        f"<th>金额(亿$)</th><th>{yoy_hdr}</th><th>环比Δ(量/价归因)</th>"
        "<th>供需量价状态</th>"
        + (f"<th>占{flow_cn}同比增量</th>" if share else "")
        + "</tr>"
    ]
    cur_grp = None
    for r in rows:
        if r["group"] != cur_grp:
            cur_grp = r["group"]
            out.append(f"<tr class='cn-grp'><td colspan='{ncol}'>▸ {_esc(cur_grp)}</td></tr>")
        shk = (
            f"<span class='cn-shk {_esc(r['shock_cls'])}'>{_esc(r['shock_label'])}</span>"
            if r["shock_label"] else ""
        )
        pk_tag = (
            "<span class='cn-pk cn-pk-pure' title='标准大宗品，均价近似纯市场价'>纯价</span>"
            if r.get("price_kind") == "pure"
            else "<span class='cn-pk cn-pk-mix' title='制成品均价含产品结构升级(Mix Shift)'>含结构</span>"
        )
        out.append(
            f"<tr><td><b>{_esc(r['label'])}</b>{shk}</td>"
            f"<td><b>{_esc(_fmt_qty(r['qty_disp']))}</b><span class='cn-sub'>{_esc(r['qty_unit'])}</span></td>"
            f"<td>{_fmt_pct(r['mom_qty'])}<span class='cn-sub'>同比 {_fmt_pct(r['yoy_qty'])}</span></td>"
            f"<td>{_pct_pill(r['qty_pct'])}</td>"
            f"<td><b>{_esc(_fmt_price(r['price_disp']))}</b>{pk_tag}<span class='cn-sub'>{_esc(r['price_unit'])}</span></td>"
            f"<td>{_fmt_pct(r['mom_price'])}<span class='cn-sub'>同比 {_fmt_pct(r['yoy_price'])}</span></td>"
            f"<td>{_pct_pill(r['price_pct'])}</td>"
            f"<td><b>{_fmt_eok(r['val_usd'])}</b><span class='cn-sub'>同比 {_fmt_pct_plain(r['yoy_val'])}</span></td>"
            f"<td>{_fmt_attr(r['dv_y'], r['dv_yq'], r['dv_yp'])}</td>"
            f"<td>{_fmt_attr(r['dv_m'], r['dv_mq'], r['dv_mp'])}</td>"
            f"<td><span class='cn-pill {_esc(r['quad_cls'])}'>{_esc(r['quad_label'])}</span>"
            f"<span class='cn-sub'>{_esc(r['quad_desc'])}</span></td>"
            + (f"<td>{_fmt_share_signed(share['shares'].get(r['key']))}</td>" if share else "")
            + "</tr>"
        )
    if share:
        out.extend(_yoy_share_summary_rows(share, flow_cn, latest))
    out.append("</table></div>")
    cny_tail = "；2 月同比已自动切为 1–2 月累计合并平滑口径以消除春节错位" if any_cny else ""
    out.append(
        f"<p class='note'>口径（{_esc(latest)}）：隐含单价 = 美元金额 ÷ 归一化实物量（历年单位如 T↔10000T、MN↔100MN 已统一）；"
        "单价旁 <span class='cn-pk cn-pk-pure'>纯价</span>=标准大宗均价(≈市场价)，"
        "<span class='cn-pk cn-pk-mix'>含结构</span>=制成品均价(含高端结构升级 Mix Shift)；"
        "金额变动精确恒等分解 ΔV = 量贡献 + 价贡献（中点法，粗体为主导因子）；"
        f"⚡/❄️ 标出 |价同比|≥30%(跌≥25%) 或 |价环比|≥15% 的巨幅价格波动{cny_tail}。</p>"
    )
    if share:
        out.append(
            f"<p class='note'>「占{flow_cn}同比增量」= 该品同比Δ ÷ {flow_cn}总量同比Δ"
            f"（{_esc(latest)} {_esc('1-2 月累计' if share['cum_mode'] else '当月')}：总量同比 "
            f"{_esc(_fmt_pct_plain(share.get('total_yoy')))}，即 {share['total_delta_usd'] / 1e8:+,.1f} 亿$），"
            f"红正绿负表示对总量增量的拉动方向；{_esc(COMPUTE_CHAIN_CAPTION)}为小计行，手机/平板显示模组不计入。</p>"
        )
    return "".join(out)


def _render_vp_charts(rows: list[dict], charts_dir: Path, *, flow_cn: str) -> list[str]:
    primary, folded = [], []
    for r in rows:
        slug = r.get("chart_slug")
        pts = r.get("chart_pts") or []
        if not slug or len(pts) < 4:
            continue
        fname = f"cnc_{slug}.svg"
        title = f"中国{flow_cn} · {r['label'].lstrip('└ ')}：实物量 vs 隐含单价(2019起)"
        if vp_dual_axis_chart(pts, title, f"实物量({r['qty_unit']})", f"隐含单价({r['price_unit']})", charts_dir / fname):
            fig = f"<figure><img src='charts/{fname}' alt='{_esc(title)}' loading='lazy'></figure>"
            (primary if r.get("chart_primary") else folded).append(fig)
    out = list(primary)
    if folded:
        out.append(
            f"<details><summary>📊 更多{flow_cn}锚定品量价双轴全史图（{len(folded)} 张）</summary>"
            + "".join(folded) + "</details>"
        )
    return out


def _render_price_radar(radar: dict, *, flow_cn: str, latest: str) -> list[str]:
    up, dn, mj = radar.get("up") or [], radar.get("down") or [], radar.get("mom_jump") or []
    if not (up or dn or mj):
        return []
    out = [
        f"<h4>全库动态扫描 · {flow_cn}极端价格波动雷达（{_esc(latest)}，月额 ≥ 1 亿美元）</h4>",
        "<p class='note'>自动扫描全量 650+ 重点商品，已剔除混装/偶发大单计件项（飞机/细分船型及单月 &lt;50 台）并做父子行去重，"
        "确保留下的多为真实行业涨价紧缺或通缩出清信号。</p>",
    ]

    def _tbl(items, title, mode):
        if not items:
            return ""
        h = [
            f"<p class='note' style='margin:6px 0 2px'><b>{_esc(title)}</b></p>"
            "<div class='cn-tbl-wrap'><table class='cn-vp'>"
            "<tr><th>商品</th><th>当月额(亿$)</th>"
            + ("<th>单价环比</th><th>量环比</th><th>环比Δ(量/价归因)</th><th>单价同比</th>"
               if mode == "mom"
               else "<th>单价同比</th><th>实物量同比</th><th>同比Δ(量/价归因)</th><th>单价环比</th>")
            + "<th>供需象限</th></tr>"
        ]
        for x in items:
            if mode == "mom":
                mid = (
                    f"<td><b>{_fmt_pct(x['mom_price'])}</b></td>"
                    f"<td>{_fmt_pct(x['mom_qty'])}</td>"
                    f"<td>{_fmt_attr(x['dv_m'], x['dv_mq'], x['dv_mp'])}</td>"
                    f"<td>{_fmt_pct(x['yoy_price'])}</td>"
                )
            else:
                mid = (
                    f"<td><b>{_fmt_pct(x['yoy_price'])}</b></td>"
                    f"<td>{_fmt_pct(x['yoy_qty'])}</td>"
                    f"<td>{_fmt_attr(x['dv_y'], x['dv_yq'], x['dv_yp'])}</td>"
                    f"<td>{_fmt_pct(x['mom_price'])}</td>"
                )
            h.append(
                f"<tr><td><b>{_esc(x['cn'])}</b></td>"
                f"<td>{_fmt_eok(x['val_usd'])}</td>"
                f"{mid}"
                f"<td><span class='cn-pill {_esc(x['quad_cls'])}'>{_esc(x['quad_label'])}</span></td></tr>"
            )
        h.append("</table></div>")
        return "".join(h)

    if up:
        out.append(_tbl(up, f"⚡ {flow_cn}单价同比暴涨 Top {len(up)}（≥ +20%）", "yoy"))
    if dn:
        out.append(_tbl(dn, f"❄️ {flow_cn}单价同比深跌 Top {len(dn)}（≤ -15%）", "yoy"))
    if mj:
        out.append(_tbl(mj, f"🔥 {flow_cn}当月单价环比急变 Top {len(mj)}（|环比| ≥ 15%，月额 ≥ 2 亿$）", "mom"))
    return out


def _render_value_only_block(rows: list[dict], latest: str) -> list[str]:
    if not rows:
        return []
    out = [
        f"<h4>补齐无数量列重磅大类（{_esc(latest)} · 纯金额同比/环比）</h4>",
        "<p class='note'>公报对纺织服装、塑料制品、汽配、基础有机化工、机电/高新总类及 HS71 黄金不列数量，单独补齐防漏盲区。</p>",
        "<div class='cn-tbl-wrap'><table class='cn-vp'>"
        "<tr><th>重磅大类</th><th>方向</th><th>当月额(亿$)</th><th>环比Δ(亿$)</th><th>环比%</th><th>同比%</th></tr>",
    ]
    for x in rows:
        fl_cn = "出口" if x["flow"] == "exp" else "进口"
        out.append(
            f"<tr><td><b>{_esc(x['label'])}</b></td>"
            f"<td class='cn-dim'>{fl_cn}</td>"
            f"<td><b>{_fmt_eok(x['val_usd'])}</b></td>"
            f"<td>{_fmt_eok(x['mom_usd'], signed=True)}</td>"
            f"<td>{_fmt_pct(x['mom_pct'])}</td>"
            f"<td>{_fmt_pct(x['yoy_val'])}</td></tr>"
        )
    out.append("</table></div>")
    return out


# ==================== ⑤ 外需地理版图与伙伴×HS2 去向崩塌/激增 ====================

def _render_partner_table(rows: list[dict], head_label: str) -> str:
    parts = [
        "<div class='cn-tbl-wrap'><table class='cn-vp'>"
        f"<tr><th>{_esc(head_label)}</th><th>出口(亿$)</th><th>占出口</th><th>出口同比</th>"
        "<th>进口(亿$)</th><th>占进口</th><th>进口同比</th><th>顺逆差(亿$)</th></tr>"
    ]
    for b in rows:
        parts.append(
            f"<tr><td><b>{_esc(b['cn'])}</b></td>"
            f"<td>{_fmt_eok(b['exp_usd'])}</td>"
            f"<td class='cn-dim'>{_fmt_share(b['exp_share'])}</td>"
            f"<td>{_fmt_pct(b['yoy_exp'])}</td>"
            f"<td>{_fmt_eok(b['imp_usd'])}</td>"
            f"<td class='cn-dim'>{_fmt_share(b['imp_share'])}</td>"
            f"<td>{_fmt_pct(b['yoy_imp'])}</td>"
            f"{_fmt_bal_cell(b.get('bal_usd'))}</tr>"
        )
    parts.append("</table></div>")
    return "".join(parts)


def _render_partner_block(snap: dict, charts_dir: Path) -> list[str]:
    latest = snap["latest"]
    out = ["<h3 id='cn-partner'>九.5、外需地理版图与「去向崩塌 / 异常激增」雷达</h3>"]
    blocs = snap["blocs"]

    t0 = parse.shift_ym(latest, -11) if latest else None
    shade = (t0, latest, f"近12月({t0}起)") if (t0 and latest) else None

    # 1. 核心贸易圈 + 新兴两极(拉美/非洲)月度出口走势图
    cs = blocs.get("chart_series") or {}
    if cs:
        if multiline_chart(
            cs,
            "中国核心外需与新兴版图月度出口(亿美元，2019起：东盟/欧盟/美国/拉美/非洲)",
            charts_dir / "cnc_blocs_exp.svg",
            colors=("#2563eb", "#7c3aed", "#dc2626", "#059669", "#d97706"),
            shade=shade,
            unit="亿",
        ):
            out.append(
                "<figure><img src='charts/cnc_blocs_exp.svg' "
                "alt='中国核心外需与新兴版图月度出口' loading='lazy'></figure>"
            )

    # 2. 亚太与近岸核心单国月度出口走势图（越南/韩国/日本/印度/墨西哥）
    es = blocs.get("emerging_series") or {}
    if es:
        if multiline_chart(
            es,
            "亚太与近岸枢纽单国月度出口(亿美元，2019起：越/韩/日/印/墨)",
            charts_dir / "cnc_emerging_exp.svg",
            colors=("#059669", "#2563eb", "#64748b", "#d97706", "#dc2626"),
            shade=shade,
            unit="亿",
        ):
            out.append(
                "<figure><img src='charts/cnc_emerging_exp.svg' "
                "alt='亚太与近岸枢纽单国月度出口' loading='lazy'></figure>"
            )

    # 3. 贸易集团 + 六大洲 + 前 15 伙伴（均带双边顺逆差列）
    bl = blocs.get("blocs") or []
    if bl:
        out.append(_render_partner_table(bl, f"贸易集团（{latest}）"))
    cont = blocs.get("continents") or []
    if cont:
        out.append(_render_partner_table(cont, f"六大洲（{latest}）"))
    tc = blocs.get("top_countries") or []
    if tc:
        out.append(
            f"<details><summary>🌏 前 {len(tc)} 大贸易伙伴当月快照（{_esc(latest)} · 含双边顺逆差）</summary>"
            + _render_partner_table(tc, "伙伴") + "</details>"
        )

    # 4. 伙伴 × HS2 分市场去向崩塌 & 异常激增榜（近 3 月滚动同比优先，剔除 HS88/89 偶发大单）
    def _collapse_tbl(col_obj: dict, items: list[dict], title: str, *, is_imp: bool, is_down: bool):
        if not items:
            return ""
        is_3m = col_obj.get("mode") == "3m"
        p_col = "自(来源国)" if is_imp else "对(目的国)"
        w_lbl = "近3月" if is_3m else "本期"
        v_col = f"{w_lbl}{'进口' if is_imp else '出口'}(亿$)"
        y_col = "近3月同比" if is_3m else "该伙伴同比"
        tag = "崩塌" if is_down else "激增"
        tcls = "tag-topn" if is_down else "tag-top"
        rows_h = []
        for idx, r in enumerate(items):
            badge = f" <span class='{tcls}'>{tag}前{len(items)}</span>" if idx == 0 else ""
            y1_cell = f"<td>{_fmt_pct(r.get('yoy_1m'))}</td>" if is_3m else ""
            rows_h.append(
                f"<tr><td><b>{_esc(r['hs_cn'])}</b>{badge}</td>"
                f"<td style='text-align:left'>{_esc(r['partner_cn'])}</td>"
                f"<td><b>{_fmt_pct(r['yoy'])}</b></td>"
                f"{y1_cell}"
                f"<td>{_fmt_eok(r['cur_usd'])}</td>"
                f"<td>{_fmt_eok(r['delta_usd'], signed=True)}</td>"
                f"<td>{_fmt_pct(r['hs_total_yoy'])}</td></tr>"
            )
        y1_th = "<th>当月同比</th>" if is_3m else ""
        return (
            f"<p class='note' style='margin:8px 0 2px'><b>{_esc(title)}</b></p>"
            "<div class='cn-tbl-wrap'><table class='cn-vp'>"
            f"<tr><th>HS 两位章</th><th style='text-align:left'>{p_col}</th>"
            f"<th>{y_col}</th>{y1_th}<th>{v_col}</th><th>同比Δ(亿$)</th>"
            f"<th>该章{w_lbl}总额同比(对照)</th></tr>"
            + "".join(rows_h) + "</table></div>"
        )

    ce, ci = snap["collapse_exp"], snap["collapse_imp"]
    if ce["down"] or ce["up"] or ci["down"] or ci["up"]:
        is_3m = ce.get("mode") == "3m" or ci.get("mode") == "3m"
        win_txt = (
            f"近 3 月滚动窗口（{'~'.join((ce['window_months'][0], ce['window_months'][-1]))}，去年同期 ≥ 5 亿美元）"
            if (is_3m and ce.get("window_months"))
            else f"{latest}（去年同月 ≥ 2 亿美元）"
        )
        out.append(
            f"<h4>伙伴 × HS2 分市场崩塌与异常激增榜（{_esc(win_txt)}）</h4>"
            "<p class='note'>从 78 万行伙伴×HS 明细中压出：已剔除 HS88(航空器)/HS89(船舶) 偶发大单交付章，单章最多占 2 行；"
            "优先用 3 个月滚动同比过滤单月脉冲噪声，揪出总额被对冲腿掩盖的真实断流与转口爆发。</p>"
        )
        out.append(_collapse_tbl(ce, ce["down"], "出口去向崩塌榜（对该国同比骤降 vs 章总额）", is_imp=False, is_down=True))
        out.append(_collapse_tbl(ce, ce["up"], "出口异常激增榜（对该国同比暴增 vs 章总额）", is_imp=False, is_down=False))
        out.append(_collapse_tbl(ci, ci["down"], "进口来源骤降榜（自该国同比骤降 vs 章总额）", is_imp=True, is_down=True))
        out.append(_collapse_tbl(ci, ci["up"], "进口来源激增榜（自该国同比暴增 vs 章总额）", is_imp=True, is_down=False))

    return out


# ==================== ⑥ 跨源物理互验 & 后台高维侧写折叠 ====================

def _render_cross_and_folds(snap: dict) -> list[str]:
    latest = snap["latest"]
    cross = snap["cross"]
    folds = snap["folds"]
    issues = snap["issues"]
    out = ["<h3 id='cn-cross'>九.6、跨源实证互验与后台高维侧写</h3>"]

    cards = []
    sb = cross.get("soybeans")
    if sb:
        us_txt = (
            f"同期美豆 FGIS 对华检验 <b>{sb['us_fgis_wt']:.1f} 万吨</b>"
            + (f"（占中国当月总进口 <b>{sb['us_share_pct']:.1f}%</b>）" if sb.get("us_share_pct") is not None else "")
            if sb.get("us_fgis_wt") is not None
            else "当月美豆 FGIS 对华检验为 0 或未入库"
        )
        esr_txt = (
            f" · ESR 对华月净签约 {sb['us_esr_net_wt']:+.1f} 万吨"
            if sb.get("us_esr_net_wt") is not None else ""
        )
        cards.append(
            "<div class='cn-card'><h4>🌾 粮食链互验（联动 §五 美豆）</h4>"
            f"<div>中国海关大豆总进口（{_esc(sb['month'])}）：<b>{_fmt_qty(sb['cn_total_imp_wt'])} 万吨</b>"
            f"（量同比 {_fmt_pct(sb['cn_yoy_qty'])} · 单价 <b>{_fmt_price(sb['cn_price_usd_t'])} $/吨</b>，"
            f"价同比 {_fmt_pct(sb['cn_yoy_price'])}）</div>"
            f"<div class='note'>{us_txt}{esr_txt}——对照可分辨美豆停流是「总需求收缩」还是「巴西来源替代」。</div></div>"
        )

    cr = cross.get("crude")
    if cr:
        steo_txt = (
            f"同期 EIA STEO 中国液态消费估值 <b>{cr['steo_patc_ch_mbd']:.2f} 百万桶/日</b>"
            f"（清关进口占消费比 <b>{100.0 * cr['cn_imp_mbd'] / cr['steo_patc_ch_mbd']:.1f}%</b>）"
            if cr.get("steo_patc_ch_mbd")
            else "本地库暂无同期 EIA STEO(PATC_CH) 对照"
        )
        cards.append(
            "<div class='cn-card'><h4>🛢️ 能源链互验（联动 原油供需）</h4>"
            f"<div>中国海关原油清关进口（{_esc(cr['month'])}）：<b>{_fmt_qty(cr['cn_imp_wt'])} 万吨</b>"
            f" ≈ <b>{cr['cn_imp_mbd']:.2f} 百万桶/日</b>（量同比 {_fmt_pct(cr['cn_yoy_qty'])} · "
            f"隐含到岸 <b>{cr['cn_price_usd_bbl']:.1f} $/桶</b>，价同比 {_fmt_pct(cr['cn_yoy_price'])}）</div>"
            f"<div class='note'>{steo_txt}——实体清关量与模型消费之差映照炼厂补库/去库。</div></div>"
        )

    tn = cross.get("tradenow_physical")
    if tn:
        t_bits = []
        if tn.get("exp_box"):
            t_bits.append(
                f"海运集装箱出口 <b>{tn['exp_box']['wt']:,.0f} 万吨</b>({_fmt_pct(tn['exp_box']['yoy'])})"
                + (f" vs 海关出口额 {_fmt_pct(tn['cn_yoy_exp'])}" if tn.get("cn_yoy_exp") is not None else "")
            )
        if tn.get("imp_dry") or tn.get("imp_box"):
            sub_i = " · ".join(
                s for s in (
                    f"干散货进口 {tn['imp_dry']['wt']:,.0f} 万吨({_fmt_pct(tn['imp_dry']['yoy'])})"
                    if tn.get("imp_dry") else "",
                    f"集装箱进口 {tn['imp_box']['wt']:,.0f} 万吨({_fmt_pct(tn['imp_box']['yoy'])})"
                    if tn.get("imp_box") else "",
                ) if s
            )
            t_bits.append(
                sub_i + (f" vs 海关进口额 {_fmt_pct(tn['cn_yoy_imp'])}" if tn.get("cn_yoy_imp") is not None else "")
            )
        cards.append(
            f"<div class='cn-card'><h4>🚢 海运物理物量互验（联动 §三 TradeNow · {_esc(tn['month'])}）</h4>"
            + "".join(f"<div>{b}</div>" for b in t_bits)
            + "<div class='note'>物理吨数同比与海关美元额同比的剪刀差 = 整体价格/高附加值结构效应 + 压港节奏差。</div></div>"
        )

    mirrors = cross.get("eastasia_mirrors") or []
    if mirrors:
        m_lines = []
        for mr in mirrors:
            imp_part = (
                f"中国报自{_esc(mr['label'])}进 <b>{mr['cn_imp_from_partner_eok']:.1f}亿</b> vs "
                f"{_esc(mr['label'])}报对华出 <b>{mr['partner_exp_to_cn_eok']:.1f}亿</b>"
                + (
                    f"（比值 <b>{mr['imp_ratio']:.2f}</b>"
                    + (f" / 12月中位 {mr['imp_ratio_med']:.2f}" if mr.get("imp_ratio_med") else "")
                    + "）"
                    if mr.get("imp_ratio") else ""
                )
                if (mr.get("cn_imp_from_partner_eok") is not None and mr.get("partner_exp_to_cn_eok") is not None)
                else ""
            )
            exp_part = (
                f"中国报对{_esc(mr['label'])}出 <b>{mr['cn_exp_to_partner_eok']:.1f}亿</b> vs "
                f"{_esc(mr['label'])}报自华进 <b>{mr['partner_imp_from_cn_eok']:.1f}亿</b>"
                + (
                    f"（比值 <b>{mr['exp_ratio']:.2f}</b>"
                    + (f" / 12月中位 {mr['exp_ratio_med']:.2f}" if mr.get("exp_ratio_med") else "")
                    + "）"
                    if mr.get("exp_ratio") else ""
                )
                if (mr.get("cn_exp_to_partner_eok") is not None and mr.get("partner_imp_from_cn_eok") is not None)
                else ""
            )
            m_lines.append("<div>" + "；".join(p for p in (imp_part, exp_part) if p) + "</div>")
        cards.append(
            "<div class='cn-card'><h4>🪞 东亚双边镜像差（联动 §八 台湾·越南）</h4>"
            + "".join(m_lines)
            + "<div class='note'>香港转口/保税区/FOB-CIF 导致常态镜像差，比值较 12 月中位突变是抢出口与转口绕道线索。</div></div>"
        )

    if cards:
        out.append("<div class='cn-cards'>" + "".join(cards) + "</div>")

    provs = folds.get("provinces") or []
    if provs:
        p_rows = [
            f"<tr><td><b>{_esc(p['cn'])}</b></td><td>{_fmt_eok(p['exp_usd'])}</td>"
            f"<td class='cn-dim'>{_fmt_share(p['exp_share'])}</td>"
            f"<td>{_fmt_pct(p['yoy_exp'])}</td><td>{_fmt_eok(p['imp_usd'])}</td>"
            f"<td class='cn-dim'>{_fmt_share(p['imp_share'])}</td>"
            f"<td>{_fmt_pct(p['yoy_imp'])}</td></tr>"
            for p in provs
        ]
        out.append(
            f"<details><summary>🏭 重点省区外贸 Top {len(provs)}（{_esc(latest)} · 经营单位所在地，同步留存 summary.json）</summary>"
            "<div class='cn-tbl-wrap'><table class='cn-vp'>"
            "<tr><th>省区</th><th>出口(亿$)</th><th>占出口</th><th>出口同比</th>"
            "<th>进口(亿$)</th><th>占进口</th><th>进口同比</th></tr>"
            + "".join(p_rows) + "</table></div></details>"
        )

    cr_top = folds.get("commodity_regime") or []
    if cr_top:
        c_rows = [
            f"<tr><td>{_esc('出口' if x['flow'] == 'exp' else '进口')}</td>"
            f"<td style='text-align:left'><b>{_esc(x['cn'])}</b></td>"
            f"<td>{_fmt_eok(x['tot_ytd_usd'])}</td>"
            f"<td>{x['ordinary_pct']:.1f}%</td><td>{x['processing_pct']:.1f}%</td>"
            f"<td>{x['bonded_pct']:.1f}%</td></tr>"
            for x in cr_top
        ]
        out.append(
            f"<details><summary>⚙️ 重点商品 × 监管方式结构（{_esc(latest)} 年初累计 · 一般贸易 vs 加工 vs 保税）</summary>"
            "<div class='cn-tbl-wrap'><table class='cn-vp'>"
            "<tr><th>方向</th><th style='text-align:left'>商品</th><th>累计额(亿$)</th>"
            "<th>一般贸易</th><th>加工贸易</th><th>保税物流</th></tr>"
            + "".join(c_rows) + "</table></div></details>"
        )

    ann = folds.get("annual") or []
    if ann:
        a_rows = [
            f"<tr><td><b>{a['year']}</b></td>"
            f"<td>{_fmt_eok((a['exp_m'] * 1e6) if a['exp_m'] is not None else None)}</td>"
            f"<td>{_fmt_pct(a['yoy_exp'])}</td>"
            f"<td>{_fmt_eok((a['imp_m'] * 1e6) if a['imp_m'] is not None else None)}</td>"
            f"<td>{_fmt_pct(a['yoy_imp'])}</td>"
            f"<td>{_fmt_eok((a['bal_m'] * 1e6) if a['bal_m'] is not None else None)}</td></tr>"
            for a in ann
        ]
        out.append(
            "<details><summary>📜 年度总值近 10 年参照（表 1A · 1981 起全史见库与 viz/）</summary>"
            "<div class='cn-tbl-wrap'><table class='cn-vp'>"
            "<tr><th>年份</th><th>出口(亿$)</th><th>出口同比</th><th>进口(亿$)</th><th>进口同比</th><th>顺差(亿$)</th></tr>"
            + "".join(a_rows) + "</table></div></details>"
        )

    comb_s = "、".join(sorted(issues["combined"])) or "无"
    gap_s = "、".join(sorted(issues["gaps"])) or "无"
    out.append(
        "<p class='note'>数据与口径透明披露：全节金额为 GACC 英文公报美元原值（不做汇率换算）；"
        f"合并期：{_esc(comb_s)}（1–2月合并）；官方归档缺页：{_esc(gap_s)}（已跳过不估算）；"
        "全量 19 张公报表（含 42 关区、700+ 地名园区、特殊监管区域、650+ 重点商品全史）保留在 SQLite 与 "
        "<code>runtime/skills/src-china/viz/</code> 本地浏览器及 <code>summary.json</code> 供研究 Agent 深度调用。</p>"
    )
    return out


# ==================== 总入口 ====================

def render_china_html(snap: dict, charts_dir: Path) -> str:
    """渲染独立章节 #china HTML 字符串（空库返回待采集提示）。"""
    H = [
        f"<h2 id='china'>九、中国海关月报（供需与量价透视）{_badge()}</h2>",
    ]
    if not snap.get("has_data"):
        H.append(
            "<p class='note'>⏳ 中国海关月报待采集（<code>runtime/skills/src-china/bulletin.py</code>，"
            "按月采集 GACC 英文网 19 张公报表，自 2019-01 起）。</p>"
        )
        return "\n".join(H)

    latest = snap["latest"]
    first = snap["first"]
    iss = snap["issues"]["by_month"].get(latest) or {}
    pub = iss.get("published")
    H.append(
        f"<p class='note'>数据来源：中国海关总署(GACC)英文网统计月报（19 张公报表 · 美元原值）。"
        f"数据窗口：<b>{_esc(first)}</b> 至 <b>{_esc(latest)}</b>（共 {len(snap['issues']['issues'])} 期"
        + (f"，本期发布日 {_esc(pub)}" if pub else "")
        + "）。核心视角：<b>环比增量看方向 + 实物量×隐含单价分清需求驱动与价格冲击</b>。</p>"
    )
    if latest and latest[5:7] in ("01", "02") and latest not in snap["issues"]["combined"]:
        cny_msg = (
            "当前为 2 月份：锚定品同比与量/价归因已自动切换为 1–2 月累计合并口径以平滑春节错位；单月环比仍保留原始读数。"
            if latest.endswith("-02")
            else "当前为 1 月份：受春节公历日期移动影响，单月同比/环比波动放大，建议待 2 月发布后结合 1–2 月累计同比研判。"
        )
        H.append(f"<p class='cn-stat cn-stat--warn'><span class='cn-lbl'>春节平滑提示：</span>{_esc(cny_msg)}</p>")

    H.append(
        "<nav class='cn-nav'>"
        "<b>中国海关：</b>"
        "<a href='#cn-total'>九.1 总账与循环</a>"
        "<a href='#cn-mom'>九.2 环比增量矩阵</a>"
        "<a href='#cn-imp-vp'>九.3 进口量价(上游需求)</a>"
        "<a href='#cn-exp-vp'>九.4 出口量价(供给定价)</a>"
        "<a href='#cn-partner'>九.5 外需与去向崩塌</a>"
        "<a href='#cn-cross'>九.6 跨源互验与侧写</a>"
        "</nav>"
    )

    H.extend(_render_total_block(snap, charts_dir))
    H.extend(_render_mom_block(snap))

    H.append("<h3 id='cn-imp-vp'>九.3、进口侧：中国对全球上游的「实物需求 vs 价格压力」</h3>")
    H.append(_render_vp_table(snap["imp_anchors"], flow="imp", latest=latest))
    H.extend(_render_vp_charts(snap["imp_anchors"], charts_dir, flow_cn="进口"))
    H.extend(_render_price_radar(snap["imp_radar"], flow_cn="进口", latest=latest))

    H.append("<h3 id='cn-exp-vp'>九.4、出口侧：中国制造对全球的「供给定价权与内卷度」</h3>")
    H.append(_render_vp_table(snap["exp_anchors"], flow="exp", latest=latest,
                              yoy_share=snap.get("exp_yoy_share")))
    H.extend(_render_vp_charts(snap["exp_anchors"], charts_dir, flow_cn="出口"))
    H.extend(_render_price_radar(snap["exp_radar"], flow_cn="出口", latest=latest))
    H.extend(_render_value_only_block(snap.get("value_only") or [], latest))

    H.extend(_render_partner_block(snap, charts_dir))
    H.extend(_render_cross_and_folds(snap))
    return "\n".join(H)
