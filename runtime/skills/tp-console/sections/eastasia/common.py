"""§八 公共渲染内核：DB 边界统一转义、日期/格式工具与三国共用的环比增量矩阵。"""
import html as _html
import json
import statistics as _st

from tp import indicators, parse

# 矩阵行门槛:末月环比 |Δ| >= 3 亿$ 才进榜(榜内与淡出行同槛,其余并入"其余合计")
ROW_MIN = 3e8
_NW = 12


# ---- DB → HTML 边界统一转义(满足 tp-console XSS 安全红线)----
def _esc_json(o):
    if isinstance(o, str):
        return _html.escape(o, quote=True)
    if isinstance(o, list):
        return [_esc_json(x) for x in o]
    if isinstance(o, dict):
        return {_html.escape(str(k), quote=True): _esc_json(x) for k, x in o.items()}
    return o


def _esc_leaf(v):
    """文本列逐值 HTML 转义;JSON 列解析后逐叶子转义再序列化,保留结构可读性。"""
    if not isinstance(v, str):
        return v
    if v.lstrip()[:1] in ("{", "["):
        try:
            return json.dumps(_esc_json(json.loads(v)), ensure_ascii=False)
        except ValueError:
            pass
    return _html.escape(v, quote=True)


class _EscRows:
    __slots__ = ("_rows",)

    def __init__(self, rows):
        self._rows = [tuple(_esc_leaf(v) for v in r) for r in rows]

    def __iter__(self):
        return iter(self._rows)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _EscapedConn:
    __slots__ = ("_conn",)

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, *args):
        return _EscRows(self._conn.execute(sql, *args).fetchall())


# ---- 公共日期/格式/矩阵渲染工具 ----
_VERIFY_BADGE = {
    "verified": "✓",
    "semis_only": "△",
    "none": "·",
    "corrected": "✓*",
    "mismatch": "<b>✗</b>",
    "needs_review": "<b>✗</b>",
}


def _verify_cell(v):
    """将 korea_verify / tw_verify 裁决值映射为安全 HTML 徽章（未知值统一回退占位符）。"""
    return _VERIFY_BADGE.get(v, "<span class='note'>—</span>")


def _badge(label="实体"):
    return f'<span class="lay l-phy">{label}</span>'


def _f(v, dig=0, suffix=""):
    return indicators.fmt(v, dig, suffix)


def _fmt_eok(v):
    """百万美元值 → 亿美元字符串（None 安全兜底为 '—'）。"""
    return _f(v / 100.0, 1) if v is not None else "—"


def _top1_table(rows_html, *, imp=False, with_hs=False):
    """三国共用的「本月贡献第一」表格外壳。"""
    hs_cols = "<th>HS 商品</th><th>码</th>" if with_hs else ""
    return (
        "<p class='note' style='border-top:1px solid #e5e7eb;"
        "padding-top:4px;margin-bottom:2px'><b>本月贡献第一</b></p>"
        f"<table class='mtx' style='width:auto'><tr><th>品类</th>{hs_cols}"
        f"<th>环比Δ</th><th>{'本期进口' if imp else '本期出口'}</th>"
        f"<th>{'主要来源(亿$)' if imp else '主要去向(亿$)'}</th></tr>"
        + "".join(rows_html) + "</table>"
    )


def _selfyoy_split(rows):
    """升序自同比行列表 → (跌幅前3, 涨幅前3)。"""
    return [r for r in rows if r[0] < 0][:3], [r for r in reversed(rows) if r[0] > 0][:3]


def _pmm(ym, k=1):
    """'YYYY-MM' 往前推移 k 个月（复用 kernel.parse.shift_ym）。"""
    return parse.shift_ym(ym, -k)


def _mend(ym):
    """'YYYY-MM' → 月末日期串('YYYY-MM-DD'，复用 kernel.parse.month_end)。"""
    return parse.month_end(int(ym[:4]), int(ym[5:7]))


def _mx_last(series, tot):
    """②矩阵锚月 = min(总量, 品目序列) 最新月;任一侧为空取另一侧,双空返回 None。"""
    smax = max(
        (max(s) if isinstance(s, dict) else max(m for m, _ in s)
         for s in series.values() if s),
        default=None,
    )
    tmax = max(tot) if tot else None
    if smax and tmax:
        return min(tmax, smax)
    return tmax or smax


def _flow_gate(imp=False):
    return (f"<div class='flow-gate{'' if imp else ' flow-gate-x'}'>"
            f"▍{'进口侧' if imp else '出口侧'}</div>")


def _render_mom_matrix(series, name_fn, tot, flow, *, tms=None):
    """三国共用②环比增量矩阵(韩国/台湾/越南出口与进口侧同构)。

    series 支持 {key: {month: val}} 或 {key: [(month, val), ...]}。
    返回 (html_fragments, meta={"last", "momw", "series"})。
    """
    if tms is None:
        last = _mx_last(series, tot)
        tms = [m for m in sorted(tot) if last and m <= last]
    else:
        last = tms[-1] if tms else None
    if not tms or not last:
        return [], {"last": last, "momw": {}, "series": series}

    pm1 = _pmm(last, 1)

    def _flip_of(t2):
        def med_mm(mm, excl=None):
            h = []
            for i in range(13, len(tms)):
                m = tms[i]
                if m[5:] == mm and m != excl:
                    pv = t2.get(_pmm(m, 1))
                    cv = t2.get(m)
                    if pv and cv is not None:
                        h.append(cv / pv - 1)
            return _st.median(h) if len(h) >= 3 else 0.0

        mom_t = (100.0 * (t2[last] / t2[pm1] - 1)
                 if t2.get(last) is not None and t2.get(pm1) else None)
        if mom_t is None:
            return None, None
        med_cur = med_mm(last[5:], excl=last)
        ex_cur = mom_t / 100.0 - med_cur
        old = "down" if ex_cur >= 0 else "up"
        run = 0
        for k in range(1, 24):
            m = _pmm(last, k)
            if t2.get(m) is None:
                break
            pv = t2.get(_pmm(m, 1))
            if not pv:
                break
            ex_m = (t2[m] / pv - 1) - med_mm(m[5:], excl=m)
            if ("up" if ex_m >= 0 else "down") == old:
                run += 1
            else:
                break
        return ((run, old, ex_cur, med_cur) if run >= 3 else None), mom_t

    out = []
    flip, mom_t = _flip_of(tot)
    if flip:
        dirw = "走强" if flip[1] == "up" else "走弱"
        neww = "转弱" if flip[1] == "up" else "转强"
        out.append(f"<p class='warnline'>⚠ 拐点事实:扣除历史同月环比中位数"
                   f"(季节性)后,{flow}总量连续 {flip[0]} 个月{dirw},本月"
                   f"{neww}——本月环比 {indicators.fmt_yoy(mom_t)} vs "
                   f"历史 {last[5:]} 月环比中位数 {flip[3] * 100:+.1f}"
                   "%。下表回答'谁在减速、谁在接棒'。</p>")

    mwin = tms[-_NW:]
    n_m = len(mwin)
    momw = {}
    for c, lst in series.items():
        dd = lst if isinstance(lst, dict) else dict(lst)
        momw[c] = [
            (dd[m] - dd[_pmm(m, 1)])
            if (dd.get(m) is not None and dd.get(_pmm(m, 1)) is not None) else None
            for m in mwin
        ]
    top_sets = [{c for _, c in sorted(
        ((abs(momw[c][i]), c) for c in momw if momw[c][i] is not None),
        reverse=True)[:8]} for i in range(n_m)]
    mrows = [c for _, c in sorted(
        ((abs(momw[c][-1]), c) for c in momw if momw[c][-1] is not None),
        reverse=True)[:8]
        if abs(momw[c][-1]) >= ROW_MIN]
    mset = set(mrows)
    cntw = {c: sum(1 for s_ in top_sets if c in s_) for c in momw}
    prev_cnt = {c: sum(1 for s_ in top_sets[:-1] if c in s_) for c in momw}
    faded = sorted(
        (c for c in momw if c not in mset
         and prev_cnt[c] >= (n_m - 1) // 2 + 1
         and momw[c][-1] is not None
         and abs(momw[c][-1]) >= ROW_MIN),
        key=lambda c: (-prev_cnt[c],
                       -max((abs(v) for v in momw[c][:-1] if v is not None),
                            default=0)))[:3]
    shown = mrows + faded

    abs_vals = sorted(abs(v) for c in shown for v in momw[c] if v is not None)
    scale = (abs_vals[min(int(len(abs_vals) * 0.90), len(abs_vals) - 1)]
             or abs_vals[-1]) if abs_vals else 0

    def mtxt(v):
        return f"{v / 1e8:+.1f}" if v is not None else "—"

    def mcell(v, is_last=False):
        if v is None:
            return "<td class='cur'>—</td>" if is_last else "<td>—</td>"
        cls = []
        if v < 0:
            cls.append("neg")
        if abs(v) < 1e8:
            cls.append("dim")
        if is_last:
            cls.append("cur")
        heat = ""
        if scale and abs(v) >= 1e8:
            r = min(abs(v) / scale, 1.0)
            if r >= 0.20:
                a = 0.22 if r >= 0.80 else (0.14 if r >= 0.45 else 0.07)
                rgb = "22,163,74" if v < 0 else "220,38,38"
                heat = f" style='background:rgba({rgb},{a})'"
        ca = f" class='{' '.join(cls)}'" if cls else ""
        return f"<td{ca}{heat}>{mtxt(v)}</td>"

    tt6 = [
        (tot[m] - tot[_pmm(m, 1)])
        if (tot.get(m) is not None and tot.get(_pmm(m, 1)) is not None) else None
        for m in mwin
    ]
    rest = len(series) - len(shown)
    rest6 = [
        (tt6[i] - sum(v for v in (momw[c][i] for c in shown) if v is not None))
        if tt6[i] is not None else None
        for i in range(n_m)
    ]

    headers, yr = [], None
    for i, m in enumerate(mwin):
        y, mm = m[2:4], m[5:]
        lab = f"{y}-{mm}" if y != yr else mm
        yr = y
        headers.append(f"<th class='cur'>{lab} ▼</th>" if i == n_m - 1
                       else f"<th>{lab}</th>")

    def row_html(c, faded_row=False):
        if faded_row:
            tag = f"<span class='tag-fade'>{prev_cnt[c]}/{n_m} 淡出</span>"
            tr_cls = " class='fade-row'"
        elif cntw[c] == 1:
            tag = "<span class='tag-new'>首入</span>"
            tr_cls = ""
        else:
            tag = f"<span class='tag-cnt'>{cntw[c]}/{n_m}</span>"
            tr_cls = ""
        cells = "".join(mcell(v, is_last=(i == n_m - 1))
                        for i, v in enumerate(momw[c]))
        return (f"<tr{tr_cls}><td><div class='cat-cell'>"
                f"<span>{name_fn(c)}</span>{tag}</div></td>{cells}</tr>")

    tot_cells = "".join(
        f"<td class='cur'>{mtxt(v)}</td>" if i == n_m - 1
        else f"<td>{mtxt(v)}</td>" for i, v in enumerate(tt6))
    rest_cells = "".join(
        f"<td class='cur'>{mtxt(v)}</td>" if i == n_m - 1
        else f"<td>{mtxt(v)}</td>" for i, v in enumerate(rest6))
    fade_block = ""
    if faded:
        fade_block = (
            f"<tr class='fade-sep'><td colspan='{n_m + 1}'>"
            f"本月淡出(前 {n_m - 1} 月 ≥{(n_m - 1) // 2 + 1} 次进前 8,"
            "按在榜次数排)</td></tr>"
            + "".join(row_html(c, faded_row=True) for c in faded))

    out.append(
        "<div style='overflow-x:auto'><table class='mtx'>"
        "<tr><th>品类</th>" + "".join(headers) + "</tr>"
        f"<tr class='tot-row'><td>{flow}总量</td>{tot_cells}</tr>"
        + "".join(row_html(c) for c in mrows)
        + fade_block
        + f"<tr class='rest-row'><td>其余 {rest} 类合计</td>{rest_cells}</tr>"
        "</table></div>")
    return out, {"last": last, "momw": momw, "series": series}
