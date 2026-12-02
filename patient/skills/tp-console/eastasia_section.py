#!/usr/bin/env python3
"""东亚外贸快源控制台渲染模块（§九：韩国·台湾·越南）。

对外暴露 EASTASIA_CSS 与 render_section(conn, cfg, charts_dir)，由 reality_console.py 调用。
"""
import calendar
from collections import defaultdict as _dd
import html as _html
import json
import re
import statistics as _st
import sys
from pathlib import Path

_CONSOLE_DIR = Path(__file__).resolve().parent
_PATIENT_ROOT = _CONSOLE_DIR.parent.parent
for _p in (str(_PATIENT_ROOT), str(_CONSOLE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ea_charts as charts  # noqa: E402
from tp import db, indicators, koreakcs, krzh, vietnam  # noqa: E402

CHARTS = db.REPO_ROOT / "reality_console" / "charts"

EASTASIA_CSS = """
.ea-nav{display:flex;flex-wrap:wrap;gap:6px 12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 12px;margin:10px 0 18px;font-size:.86em}
.ea-nav a{color:#2563eb;text-decoration:none;white-space:nowrap}
.ea-nav a:hover{text-decoration:underline}
.RED{color:#dc2626;font-weight:bold}
.dim{color:#94a3b8}
.mtx{border-collapse:collapse;font-variant-numeric:tabular-nums}
.mtx th,.mtx td{padding:5px 8px;text-align:right;white-space:nowrap}
.mtx th:first-child,.mtx td:first-child{text-align:left}
.mtx th:last-child,.mtx td:last-child{text-align:left}
.mtx tr.tot-row td{background:#f8fafc;border-bottom:1.5px solid #94a3b8;font-weight:600}
.mtx tr.rest-row td{border-top:1px solid #cbd5e1;color:#64748b}
.mtx th.cur,.mtx td.cur{border-left:1px solid #cbd5e1;border-right:1px solid #cbd5e1}
.mtx td.cur{font-weight:600}
.mtx td.dim{color:#94a3b8}
.cat-cell{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.tag-new{font-size:11px;color:#0369a1;background:#f0f9ff;border:1px solid #bae6fd;border-radius:3px;padding:0 4px;font-weight:500}
.tag-top{font-size:11px;color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;border-radius:3px;padding:0 4px;font-weight:500}
.flow-gate{margin:18px 0 6px;padding-top:6px;border-top:2px solid #f59e0b;color:#92400e;font-size:1em;font-weight:600;display:flex;align-items:center;gap:10px}
.flow-gate::after{content:"";flex:1;border-top:1px solid #fde68a}
.flow-gate-x{border-top-color:#2563eb;color:#1e3a8a}
.flow-gate-x::after{border-top-color:#93c5fd}
.tag-topn{font-size:11px;color:#15803d;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:3px;padding:0 4px;font-weight:500}
.tag-cnt{font-size:11px;color:#94a3b8}
.tag-fade{font-size:11px;color:#64748b}
.mtx tr.fade-sep td{text-align:left;font-size:11px;color:#64748b;background:#f8fafc;border-top:1px dashed #cbd5e1;padding:3px 8px}
.mtx tr.fade-row td{color:#64748b}
.neg{color:#15803d}
.lay{color:#fff;font-size:.72em;padding:2px 8px;border-radius:10px;font-weight:bold;margin-left:6px;white-space:nowrap;vertical-align:middle}
.l-phy{background:#16a34a}
"""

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
        return {k: _esc_json(x) for k, x in o.items()}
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
def _badge(label="实体"):
    return f'<span class="lay l-phy">{label}</span>'


def _f(v, dig=0, suffix=""):
    return indicators.fmt(v, dig, suffix)


def _pmm(ym, k=1):
    """'YYYY-MM' 往前推移 k 个月。"""
    t = int(ym[:4]) * 12 + int(ym[5:7]) - 1 - k
    return f"{t // 12}-{t % 12 + 1:02d}"


def _mend(ym):
    """'YYYY-MM' → 月末日期串('YYYY-MM-DD')。"""
    return f"{ym}-{calendar.monthrange(int(ym[:4]), int(ym[5:7]))[1]:02d}"


def _mx_last(series, tot):
    """②矩阵锚月 = min(总量, 品目序列) 最新月;任一侧为空取另一侧,双空返回 None。"""
    smax = max((max(s) for s in series.values() if s), default=None)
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
                    if pv:
                        h.append(t2[m] / pv - 1)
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
        momw[c] = [(dd.get(m) - (dd.get(_pmm(m, 1)) or 0))
                   if dd.get(m) is not None else None for m in mwin]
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

    tt6 = [(tot.get(m) - (tot.get(_pmm(m, 1)) or 0))
           if tot.get(m) is not None else None for m in mwin]
    rest = len(series) - len(shown)
    rest6 = [((tt6[i] if tt6[i] is not None else 0)
              - sum(v for v in (momw[c][i] for c in shown) if v is not None))
             for i in range(n_m)]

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
        f"<td class='cur'>{v / 1e8:+.1f}</td>" if i == n_m - 1
        else f"<td>{v / 1e8:+.1f}</td>" for i, v in enumerate(rest6))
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


# ---- 台湾 / 越南适配器 ----
_TW_CANON = {
    "Bicycles and Other Cycles; Including Delivery Tricycles":
    "Bicycles and Other Cycles; Including Delivery Tricycles, not Motorised",
}
_TW_SUB = (
    "Dynamic Random Access Memory",
    "Machines and Apparatus for the Manufacture of Semi",
)
_TW_ITEMS = (
    ("Machines and Apparatus for the Manufacture of Semiconductor", "└ 晶棒/晶圆制造设备(子项)"),
    ("Machines and Apparatus for Manufacturing, Measuring", "半导体/面板设备(母项)"),
    ("Dynamic Random Access Memory", "└ DRAM 存储器(IC 子项)"),
    ("Electronic Integrated Circuits", "IC·集成电路"),
    ("Discs, Solid-State", "SSD/固态存储"),
    ("Parts of Electronic Product Except Integrated Circuits", "电子零件(非 IC)"),
    ("Wafer (Chemical Elements)", "硅晶圆"),
    ("Automatic Data Processing Machines and Units Thereof", "计算机整机"),
    ("Parts and Accessories of the Machines of Heading", "计算机部件(SSD 板卡族)"),
    ("Telephones for Cellular", "手机"),
    ("Passenger Cars", "小客车"),
    ("Memories", "存储器"),
    ("Machines for the Reception, Conversion", "通信设备"),
    ("Liquefied Natural Gas", "液化天然气"),
    ("Diesel Fuel", "柴油"),
    ("Printed Circuits", "印刷电路板"),
    ("Parts of Articles of Heading no.8517", "手机零件(8517)"),
    ("Products of Iron or Non-Alloy Steel", "非合金钢材"),
    ("Electrical Capacitors and Resistors", "电容电阻"),
    ("Aircraft and Parts of Heading", "航空器及零件"),
    ("Solar Cell", "光伏电池"),
)


def _tw_name(k):
    """tw_item 英文标签 → 显示名(先 unescape 查字典/截断再转义,避免截断实体)。"""
    raw = _html.unescape(k)
    for lbl, cn in _TW_ITEMS:
        if raw.startswith(lbl):
            return _html.escape(cn.replace("(母项)", ""), quote=True)
    short = raw[:18] + "…" if len(raw) > 19 else raw
    return _html.escape(short, quote=True)


def _vn_cn(g):
    """vn_item_monthly 品名 → 中文(先 unescape 还原 '&' 查表,命中后转义输出)。"""
    cn = vietnam.GOODS_CN.get(_html.unescape(g))
    return _html.escape(cn, quote=True) if cn is not None else g


def _tw_series(conn, flow):
    series, tot = {}, {}
    for m, it, v in conn.execute(
            "SELECT month, item, value_usd FROM tw_item "
            "WHERE flow=? AND value_usd IS NOT NULL", (flow,)):
        if it == "Total":
            tot[m] = v
        else:
            raw = _html.unescape(it)
            if not raw.startswith(_TW_SUB):
                key = _html.escape(_TW_CANON.get(raw, raw), quote=True)
                series.setdefault(key, {})[m] = v
    return series, tot


def _tw_dest(conn, lm, flow="X"):
    chn, usa = {}, {}
    for it, p_, v in conn.execute(
            "SELECT item, partner, value_usd FROM tw_item_partner "
            "WHERE flow=? AND month=? AND partner IN ('CHN','USA') "
            "AND value_usd IS NOT NULL", (flow, lm)):
        if it == "Total":
            k = "全部品目合计"
        else:
            raw = _html.unescape(it)
            k = _tw_name(_html.escape(_TW_CANON.get(raw, raw), quote=True))
        (chn if p_ == "CHN" else usa)[k] = v
    return chn, usa


def _vn_series(conn, flow):
    series = {}
    for g, m, v in conn.execute(
            "SELECT goods, month, value_usd_m FROM vn_item_monthly "
            "WHERE flow=? AND dest='WORLD' AND value_usd_m IS NOT NULL",
            (flow,)):
        cn = _vn_cn(g)
        d = series.setdefault(cn, {})
        d[m] = d.get(m, 0.0) + v * 1e6
    col = "exp_total" if flow == "X" else "imp_total"
    tot = {m: v * 1e6 for m, v in conn.execute(
        f"SELECT date, {col} FROM partner_monthly "
        f"WHERE country='VN' AND {col} IS NOT NULL")}
    return series, tot


def _vn_dest(conn, lm, flow="X"):
    chn, usa = {}, {}
    for d_, g, v in conn.execute(
            "SELECT dest, goods, value_usd_m FROM vn_item_monthly "
            "WHERE flow=? AND month=? AND value_usd_m IS NOT NULL "
            "AND dest IN ('China, PR','United States')", (flow, lm)):
        cn = _vn_cn(g)
        target = chn if d_ == "China, PR" else usa
        target[cn] = target.get(cn, 0.0) + v * 1e6
    return chn, usa


def _dest_cell(chn, usa, key, imp=False):
    pre = "自" if imp else "对"
    a, b = chn.get(key), usa.get(key)
    if not a and not b:
        return "<span class='note'>—</span>"
    if (a or 0) and (b or 0):
        return f"{pre}大陆 {a / 1e8:.1f} · {pre}美 {b / 1e8:.1f}"
    return f"{pre}大陆 {a / 1e8:.1f}" if a else f"{pre}美 {b / 1e8:.1f}"


def _kr2_top(meta, chn, usa, nm, flow):
    momw = meta["momw"]
    rank = sorted((c for c in momw if momw[c][-1] is not None),
                  key=lambda c: -abs(momw[c][-1]))
    if not rank:
        return []
    imp = flow == "进口"
    c = rank[0]
    d = momw[c][-1]
    tag = f"<span class='{'tag-topn' if d < 0 else 'tag-top'}'>贡献第1</span>"
    cur = dict(meta["series"][c]).get(meta["last"])
    dest = _dest_cell(chn, usa, nm(c), imp)
    return [
        "<p class='note' style='border-top:1px solid #e5e7eb;"
        "padding-top:4px;margin-bottom:2px'><b>本月贡献第一</b></p>"
        "<table class='mtx' style='width:auto'>"
        f"<tr><th>品类</th><th>环比Δ</th><th>{'本期进口' if imp else '本期出口'}</th>"
        f"<th>{'主要来源(亿$)' if imp else '主要去向(亿$)'}</th></tr>"
        f"<tr><td style='text-align:left'><b>{nm(c)}</b> {tag}</td>"
        f"<td>{d / 1e8:+.1f}</td>"
        + (f"<td>{cur / 1e8:.1f}</td>" if cur is not None else "<td>—</td>")
        + f"<td style='text-align:left'>{dest}</td></tr></table>"
    ]


def _tw_selfyoy(conn, last):
    """台湾品类自同比榜(基数门槛=去年同月 ≥0.05 亿$,覆盖光伏等小基数反转)。"""
    lasty = f"{int(last[:4]) - 1}{last[4:]}"
    cur = {i: v for i, v in conn.execute(
        "SELECT item, value_usd FROM tw_item WHERE flow='X' AND month=? "
        "AND value_usd IS NOT NULL", (last,))}
    prev = {i: v for i, v in conn.execute(
        "SELECT item, value_usd FROM tw_item WHERE flow='X' AND month=? "
        "AND value_usd IS NOT NULL", (lasty,))}
    rows = sorted((100.0 * (cur[i] - prev[i]) / prev[i], i)
                  for i in set(cur) & set(prev)
                  if prev[i] >= 0.05e8 and i != "Total")
    dn3 = [r for r in rows if r[0] < 0][:3]
    up3 = [r for r in reversed(rows) if r[0] > 0][:3]
    if not dn3 and not up3:
        return []

    def _row(y, it, lab):
        tag = (f" <span class='{'tag-topn' if y < 0 else 'tag-top'}'>{lab}</span>"
               if lab else "")
        return (f"<tr><td style='text-align:left'>{_tw_name(it)}{tag}</td>"
                f"<td><span class='{'RED' if y > 0 else 'neg'}'>{y:+.0f}%</span></td>"
                f"<td>{cur[it] / 1e8:.2f}</td></tr>")

    srows = ([_row(y, it, "跌幅前3" if not k else "") for k, (y, it) in enumerate(dn3)]
             + [_row(y, it, "涨幅前3" if not k else "") for k, (y, it) in enumerate(up3)])
    return [
        f"<p class='note' style='border-top:1px solid #e5e7eb;"
        f"padding-top:4px;margin-bottom:2px'><b>品类自同比榜({last},较去年同月)</b></p>",
        "<table class='mtx' style='width:auto'>"
        "<tr><th>品目</th><th>自身同比</th><th>本期出口</th></tr>"
        + "".join(srows) + "</table>",
        "<p class='note' style='margin-top:2px'>按品目自身同比排序"
        "(贡献第一按金额);台湾品目基数小,门槛=去年同月≥0.05亿$,"
        "小品类月度波动大,深跌需连续月佐证。</p>",
    ]


_FAST_CFG = {
    "TW": dict(cname="台湾", series=_tw_series, dest=_tw_dest, nm=_tw_name,
               empty="⏳ 品目级待采集(skills/src-taiwanitem,端点判例见 tp-collect/collectors.md)。"),
    "VN": dict(cname="越南", series=_vn_series, dest=_vn_dest, nm=lambda k: k,
               empty="⏳ 品目级待采集(skills/src-vietnam 的 E04-E07 表,端点判例见 tp-collect/collectors.md)。"),
}


def _fast_country_section(conn, code, title, figp, anchor_id):
    """台/越整国板块(①总量表+月度双图 → ②出口/进口环比矩阵+贡献第一),单次查库不重复扫描。"""
    cfg = _FAST_CFG[code]
    rows = conn.execute(
        "SELECT date, exp_total, imp_total, extra FROM partner_monthly "
        "WHERE country=? ORDER BY date", (code,)).fetchall()
    out = [f"<h3 id='{anchor_id}'>{title}{_badge()}</h3>",
           "<h4>进出口变化 ①:总量</h4>"]
    sx, tx = cfg["series"](conn, "X")
    if not rows:
        out.append(f"<p class='note'>⏳ 待采集(采集器与端点判例见 tp-collect/collectors.md 的 "
                   f"{'src-vietnam' if code == 'VN' else 'src-taiwan'})。</p>")
    else:
        by_date = {r[0]: r for r in rows}

        def _basis_tag(r, is_newest):
            if code == "TW":
                return "初" if is_newest else "确"
            try:
                _bx = json.loads(r[3]).get("basis") if r[3] else None
            except ValueError:
                _bx = None
            return "初" if _bx == "fast" else "确"

        def _mom_cell(cur, prev):
            if prev is not None and prev and cur is not None:
                cls = " class='neg'" if cur < prev else ""
                return f"<td{cls}>{100.0 * (cur / prev - 1):+.1f}%</td>" if cur else "<td>—</td>"
            return "<td>—</td>"

        _vv = ({d: v for d, v in conn.execute("SELECT date, verdict FROM tw_verify")}
               if code == "TW" else {})
        out.append("<table><tr><th>期</th><th>口径</th><th>出口(亿$)</th>"
                   "<th>出口环比</th><th>进口(亿$)</th><th>进口环比</th>"
                   "<th>收支(亿$)</th><th>验</th></tr>")
        for r in rows[-7:][::-1]:
            _p = by_date.get(_pmm(r[0]))
            try:
                _exr = json.loads(r[3]) if r[3] else {}
            except ValueError:
                _exr = {}
            _br = _exr.get("balance")
            if _br is None and code == "VN" and r[1] is not None and r[2] is not None:
                _br = r[1] - r[2]
            vcell = {"verified": "✓", "none": "·", "mismatch": "<b>✗</b>"}.get(
                _vv.get(r[0]), "<span class='note'>—</span>")
            out.append(
                f"<tr><td>{r[0]}</td>"
                f"<td class='note'>全月·{_basis_tag(r, r is rows[-1])}</td>"
                f"<td>{_f(r[1] / 100.0, 1)}</td>"
                + _mom_cell(r[1], _p[1] if _p else None)
                + f"<td>{_f(r[2] / 100.0, 1)}</td>"
                + _mom_cell(r[2], _p[2] if _p else None)
                + (f"<td>{_f(_br / 100.0, 1)}</td>" if _br is not None else "<td>—</td>")
                + f"<td>{vcell}</td></tr>")
        out.append("</table>")

        _mx = _mx_last(sx, tx) if sx else rows[-1][0]
        _t0 = _pmm(_mx, 11)
        _shd = (f"{_t0}-01", _mend(_mx), f"② 环比矩阵覆盖的近 12 个月({_t0} 起)")
        for _lbl, _col, _fn in (("出口", 1, "exp"), ("进口", 2, "imp")):
            _pts = [(_mend(r[0]), r[_col] / 100.0) for r in rows if r[_col] is not None]
            if charts.tenday_lines_chart(
                    {_lbl: _pts}, f"{cfg['cname']}{_lbl}月度(亿美元)",
                    CHARTS / f"ea_{figp}_{_fn}_m.svg", shade=_shd,
                    legend=False, color="#2563eb"):
                out.append(f"<figure><img src='charts/ea_{figp}_{_fn}_m.svg' "
                           f"alt='{cfg['cname']}{_lbl}月度' loading='lazy'></figure>")

    if not tx:
        out.append(f"<p class='note'>{cfg['empty']}</p>")
        return out
    sm, tm = cfg["series"](conn, "M")
    out.append(_flow_gate())
    mx, metaX = _render_mom_matrix(sx, cfg["nm"], tx, "出口")
    out += mx
    out += _kr2_top(metaX, *cfg["dest"](conn, metaX["last"], "X"), cfg["nm"], "出口")
    if code == "TW":
        out += _tw_selfyoy(conn, metaX["last"])
    out.append(_flow_gate(imp=True))
    if tm:
        mi, metaM = _render_mom_matrix(sm, cfg["nm"], tm, "进口")
        out += mi
        out += _kr2_top(metaM, *cfg["dest"](conn, metaM["last"], "M"), cfg["nm"], "进口")
    else:
        out.append("<p class='note'>⏳ 进口侧品目级待采集。</p>")
    return out


# ---- §九 主入口 ----
def render_section(conn, cfg, charts_dir=None):
    global CHARTS
    if charts_dir is not None:
        CHARTS = Path(charts_dir)
    CHARTS.mkdir(parents=True, exist_ok=True)
    conn = _EscapedConn(conn)
    H = []
    A = H.append

    A("<h2 id='eastasia'>九、东亚外贸晴雨表（韩国·台湾·越南）</h2>")
    A("<p class='note'>以伙伴侧官方快源观察中国外贸（韩国关税厅旬报/MOTIE/KCS、台湾 MOF、越南 NSO）。"
      "指标渲染时现算不落库，只陈述事实与分位。</p>")
    A("<nav class='ea-nav'>"
      "<b>东亚快源：</b>"
      "<a href='#ea-kr'>九.1 韩国</a>"
      "<a href='#ea-tw'>九.2 台湾</a>"
      "<a href='#ea-vn'>九.3 越南</a>"
      "</nav>")

    # ---------- 九.1 韩国 ----------
    _SEG_LBL = {"P1": "上旬 1-10", "P2": "累计 1-20", "M": "全月"}
    A(f"<h3 id='ea-kr'>九.1、韩国外贸晴雨表{_badge()}</h3>")

    kf = conn.execute(
        "SELECT period, seg, basis, exp_usd, imp_usd, balance_usd FROM korea_flash "
        "ORDER BY period DESC,"
        " CASE seg WHEN 'M' THEN 3 WHEN 'P2' THEN 2 WHEN 'P1' THEN 1 ELSE 0 END DESC,"
        " CASE basis WHEN 'final' THEN 2 ELSE 1 END DESC LIMIT 60").fetchall()
    kv = {(r[0], r[1], r[2]): r[3] for r in conn.execute(
        "SELECT period, seg, basis, verdict FROM korea_verify")}

    def _vcell(key):
        v = kv.get(key)
        if not v or v == "unreachable":
            return "<span class='note'>—</span>"
        return {"verified": "✓", "semis_only": "△", "none": "·",
                "mismatch": "<b>✗</b>"}.get(v, v[:2])

    A("<h4>进出口变化 ①:总量</h4>")
    if not kf:
        A("<p class='note'>⏳ 旬报待采集(skills/src-koreacustoms)。</p>")
    else:
        _spos = {}
        for _r in kf:
            _k = (_r[1], _r[0][:7])
            if _k not in _spos or _r[2] == "final":
                _spos[_k] = _r

        def _mm_cell(r, idx):
            _b = _spos.get((r[1], _pmm(r[0][:7])))
            if not _b or not _b[idx] or r[idx] is None:
                return "<td><span class='note'>—</span></td>"
            pct = 100.0 * (r[idx] / _b[idx] - 1)
            cls = " class='neg'" if pct < 0 else ""
            return f"<td{cls}>{pct:+.1f}%</td>"

        _fin_pairs = {(r[0], r[1]) for r in kf if r[2] == "final"}
        _kf_show = [r for r in kf if r[2] == "final" or (r[0], r[1]) not in _fin_pairs]
        _cur = kf[0][0][:7]
        _cur_m = int(_cur[:4]) * 12 + int(_cur[5:7])
        _slim = [r for r in _kf_show
                 if r[0][:7] == _cur
                 or (_cur_m - (int(r[0][:4]) * 12 + int(r[0][5:7])) in (1, 2, 3, 4, 5, 6)
                     and r[1] == "M")]
        A("<table><tr><th>期</th><th>口径</th><th>出口(亿$)</th>"
          "<th>出口环比</th><th>进口(亿$)</th><th>进口环比</th>"
          "<th>收支(亿$)</th><th>验</th></tr>"
          + "".join(
              f"<tr><td>{r[0]}</td>"
              f"<td class='note'>{_SEG_LBL.get(r[1], r[1])}·{'暂' if r[2] == 'prelim' else '确'}</td>"
              f"<td>{_f(r[3] / 100.0, 1)}</td>{_mm_cell(r, 3)}"
              f"<td>{_f(r[4] / 100.0, 1)}</td>{_mm_cell(r, 4)}"
              f"<td>{_f(r[5] / 100.0, 1) if r[5] is not None else '—'}</td>"
              f"<td>{_vcell((r[0], r[1], r[2]))}</td></tr>"
              for r in _slim)
          + "</table>")

        m_pre = [(d, v) for d, v in conn.execute(
            "SELECT period, exp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='prelim' ORDER BY period") if v is not None]
        m_fin = [(d, v) for d, v in conn.execute(
            "SELECT period, exp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='final' ORDER BY period") if v is not None]
        _kmx_last = conn.execute(
            "SELECT MAX(month) FROM korea_kcs_item WHERE flow='X' AND lvl=3"
        ).fetchone()[0]
        _shade = None
        if _kmx_last and m_fin:
            _t0 = _pmm(_kmx_last, 11)
            _shade = (f"{_t0}-01", _mend(_kmx_last),
                      f"② 环比矩阵覆盖的近 12 个月({_t0} 起)")
        if charts.tenday_lines_chart(
                {"暂报": [(d, v / 100.0) for d, v in m_pre],
                 "确报": [(d, v / 100.0) for d, v in m_fin]},
                "韩国出口月度:暂报 vs 确报(亿美元)",
                CHARTS / "ea_kr_ksm.svg", shade=_shade):
            A("<figure><img src='charts/ea_kr_ksm.svg' "
              "alt='韩国出口月度暂报vs确报' loading='lazy'></figure>")

        m_pre_i = [(d, v) for d, v in conn.execute(
            "SELECT period, imp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='prelim' ORDER BY period") if v is not None]
        m_fin_i = [(d, v) for d, v in conn.execute(
            "SELECT period, imp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='final' ORDER BY period") if v is not None]
        if charts.tenday_lines_chart(
                {"暂报": [(d, v / 100.0) for d, v in m_pre_i],
                 "确报": [(d, v / 100.0) for d, v in m_fin_i]},
                "韩国进口月度:暂报 vs 确报(亿美元)",
                CHARTS / "ea_kr_ksm_imp.svg", shade=_shade):
            A("<figure><img src='charts/ea_kr_ksm_imp.svg' "
              "alt='韩国进口月度暂报vs确报' loading='lazy'></figure>")

    # —— 韩国 ② KCS 성질별 L3 出口/进口矩阵 + HS 分解 + 自同比榜 + 去向崩塌榜 ——
    _si, _si_name = _dd(list), {}
    for _c, _n, _m, _v in conn.execute(
            "SELECT code, name, month, usd FROM korea_kcs_item "
            "WHERE flow='X' AND lvl=3 AND usd IS NOT NULL ORDER BY code, month"):
        _si[_c].append((_m, _v))
        _si_name[_c] = _n

    if not _si:
        A("<p class='note'>⏳ 性质分类品目数据待采集(skills/src-koreakcs)。</p>")
    else:
        _tot = {}
        for _lst in _si.values():
            for _m, _v in _lst:
                _tot[_m] = _tot.get(_m, 0.0) + _v
        _tms = sorted(_tot)
        _last = _tms[-1]
        _pm1 = _pmm(_last, 1)
        _klasty = f"{int(_last[:4]) - 1}{_last[4:]}"

        def _cn(c):
            return krzh.item_cn(_si_name.get(c, c))

        A(_flow_gate())
        _mx_html, _meta_x = _render_mom_matrix(_si, _cn, _tot, "出口", tms=_tms)
        H.extend(_mx_html)
        _momw = _meta_x["momw"]

        # 8486 族在성질별归 43A00 半导体制造设备桶,故从 43300 通用机械剔除
        _si2hs = {}
        for _kr, _cn2, _sung, _hs in koreakcs.ITEMS:
            if _hs:
                for _sc in _sung:
                    _si2hs[_sc] = (
                        [h for h in _hs if not h.startswith("8486")]
                        if _sc == "43300" else list(_hs))

        _kmv2, _kmv2i = {}, {}
        for _h, _m2, _e2, _i2 in conn.execute(
                "SELECT hs, month, exp_usd, imp_usd FROM korea_kcs_monthly "
                "WHERE month IN (?, ?, ?)", (_last, _pm1, _klasty)):
            _kmv2[(_h, _m2)] = _e2
            _kmv2i[(_h, _m2)] = _i2

        _pd, _pdi = {}, {}
        for _h, _cy, _v in conn.execute(
                "SELECT hs, cnty_nm, exp_usd FROM korea_kcs_partner "
                "WHERE month=? AND exp_usd IS NOT NULL", (_last,)):
            _pd.setdefault(_h, []).append((_v, _cy))
        for _h, _cy, _v in conn.execute(
                "SELECT hs, cnty_nm, imp_usd FROM korea_kcs_partner "
                "WHERE month=? AND imp_usd IS NOT NULL", (_last,)):
            _pdi.setdefault(_h, []).append((_v, _cy))

        def _dest(h, imp=False):
            lst = (_pdi if imp else _pd).get(h)
            if not lst:
                return "<span class='note'>—</span>"
            return " · ".join(
                f"{krzh.item_cn(_cy)} {_v / 1e8:.1f}"
                for _v, _cy in sorted(lst, reverse=True)[:2])

        def _hs3(c, base_m, vals, cmap):
            _mv = []
            for _h in (cmap.get(c) or ()):
                _a, _b = vals.get((_h, _last)), vals.get((_h, base_m))
                if _a is not None and _b is not None and _a != _b:
                    _mv.append((_a - _b, _h, _a))
            _mv.sort(key=lambda t: abs(t[0]), reverse=True)
            return _mv[:3]

        def _top_tbl(momw, si_map, nm_fn, base_m, imp=False):
            _rank = sorted((c for c in momw if momw[c][-1] is not None),
                           key=lambda c: -abs(momw[c][-1]))
            if not _rank:
                return
            _vals, _cmap = (_kmv2i, koreakcs.M_SI2HS) if imp else (_kmv2, _si2hs)
            _top = _rank[0]
            _cls = "tag-top" if momw[_top][-1] >= 0 else "tag-topn"
            _tag = f"<span class='{_cls}'>贡献第1</span>"
            _mv = _hs3(_top, base_m, _vals, _cmap)
            _rows = []
            if not _mv:
                _cv = dict(si_map[_top]).get(_last)
                _rows.append(
                    f"<tr><td style='text-align:left'><b>{nm_fn(_top)}</b> {_tag}</td>"
                    f"<td>{momw[_top][-1] / 1e8:+.1f}</td>"
                    + (f"<td>{_cv / 1e8:.1f}</td>" if _cv is not None else "<td>—</td>")
                    + "<td class='note'>—</td></tr>")
            else:
                for _i2, (_d2, _h, _a2) in enumerate(_mv):
                    _cat = ("" if _i2 else
                            f"<td rowspan='{len(_mv)}' style='text-align:left'>"
                            f"<b>{nm_fn(_top)}</b> {_tag}</td>")
                    _rows.append(
                        f"<tr>{_cat}<td style='text-align:left'>{koreakcs.HS_CN.get(_h, _h)}</td>"
                        f"<td class='note'>{_h}</td><td>{_d2 / 1e8:+.1f}</td>"
                        f"<td>{_a2 / 1e8:.1f}</td>"
                        f"<td style='text-align:left'>{_dest(_h, imp)}</td></tr>")
            A("<p class='note' style='border-top:1px solid #e5e7eb;"
              "padding-top:4px;margin-bottom:2px'><b>本月贡献第一</b></p>"
              "<table class='mtx' style='width:auto'><tr><th>品类</th>"
              + ("<th>HS 商品</th><th>码</th>" if _mv else "")
              + f"<th>环比Δ</th><th>{'本期进口' if imp else '本期出口'}</th>"
              f"<th>{'主要来源(亿$)' if imp else '主要去向(亿$)'}</th></tr>"
              + "".join(_rows) + "</table>")

        _top_tbl(_momw, _si, _cn, _pm1)

        # 品类自同比榜(HS4 去年同月 >= 1 亿$)
        _h4c, _h4p = {}, {}
        for (_h, _m2), _v in _kmv2.items():
            if _v:
                if _m2 == _last:
                    _h4c[_h[:4]] = _h4c.get(_h[:4], 0.0) + _v
                elif _m2 == _klasty:
                    _h4p[_h[:4]] = _h4p.get(_h[:4], 0.0) + _v
        _sy = sorted(
            (100.0 * (_h4c[_h4] - _h4p[_h4]) / _h4p[_h4], _h4,
             _h4c[_h4], _h4c[_h4] - _h4p[_h4])
            for _h4 in set(_h4c) & set(_h4p) if _h4p[_h4] >= 1e8)
        _dn3 = [r for r in _sy if r[0] < 0][:3]
        _up3 = [r for r in reversed(_sy) if r[0] > 0][:3]
        if _dn3 or _up3:
            def _syrow(y, h4, cv, dv, lab):
                _t3 = (f" <span class='{'tag-top' if y > 0 else 'tag-topn'}'>{lab}</span>"
                       if lab else "")
                return (f"<tr><td style='text-align:left'>{koreakcs.HS_CN.get(h4, h4)}{_t3}</td>"
                        f"<td class='note'>{h4}</td>"
                        f"<td><span class='{'RED' if y > 0 else 'neg'}'>{y:+.0f}%</span></td>"
                        f"<td>{cv / 1e8:.1f}</td><td>{dv / 1e8:+.1f}</td></tr>")

            _srows = ([_syrow(*r, "跌幅前3" if not i else "") for i, r in enumerate(_dn3)]
                      + [_syrow(*r, "涨幅前3" if not i else "") for i, r in enumerate(_up3)])
            A(f"<p class='note' style='border-top:1px solid #e5e7eb;"
              f"padding-top:4px;margin-bottom:2px'><b>品类自同比榜({_last},较去年同月)</b></p>"
              "<table class='mtx' style='width:auto'>"
              "<tr><th>HS 商品</th><th>码</th><th>自身同比</th>"
              "<th>本期出口</th><th>同比Δ</th></tr>" + "".join(_srows) + "</table>")

        # 去向崩塌榜(HS4×目的国,去年同月 >= 0.5 亿$)
        _d2 = {}
        for _h4, _cy, _c, _p in conn.execute(
                "SELECT substr(hs,1,4), cnty_nm, "
                "SUM(CASE WHEN month=? THEN exp_usd ELSE 0 END), "
                "SUM(CASE WHEN month=? THEN exp_usd ELSE 0 END) "
                "FROM korea_kcs_partner WHERE month IN (?, ?) "
                "AND exp_usd IS NOT NULL GROUP BY 1, 2",
                (_last, _klasty, _last, _klasty)):
            if _c is not None and _p is not None and _p:
                _d2.setdefault(_h4, []).append((_c, _p, _cy))
        _excl = {r[1] for r in _dn3}
        _sy_tot = {r[1]: r[0] for r in _sy}
        _cand = []
        for _h4 in set(_h4c) & set(_h4p):
            if _h4 in _excl:
                continue
            worst = None
            for _c, _p, _cy in _d2.get(_h4, ()):
                if _p >= 0.5e8 and _c < _p and krzh.CAT_CN.get(_cy):
                    _y2 = 100.0 * (_c - _p) / _p
                    if worst is None or _y2 < worst[0]:
                        worst = (_y2, _cy, _c, _c - _p)
            if worst is not None:
                _cand.append((worst[0], _h4, worst[1], worst[2], worst[3]))
        _cand.sort()
        _dst3 = _cand[:3]
        if _dst3:
            def _dsrow(y, h4, cy, cv, dv, lab):
                _t4 = f" <span class='tag-topn'>{lab}</span>" if lab else ""
                _tv = _sy_tot.get(h4)
                if _tv is not None:
                    _tcls = "RED" if _tv > 0 else ("neg" if _tv < 0 else "note")
                    _tot_h = f"<span class='{_tcls}'>{_tv:+.0f}%</span>"
                else:
                    _tot_h = "—"
                return (f"<tr><td style='text-align:left'>{koreakcs.HS_CN.get(h4, h4)}{_t4}</td>"
                        f"<td class='note'>{h4}</td>"
                        f"<td style='text-align:left'>{krzh.item_cn(cy)}</td>"
                        f"<td><span class='neg'>{y:+.0f}%</span></td>"
                        f"<td>{cv / 1e8:.1f}</td><td>{dv / 1e8:+.1f}</td>"
                        f"<td>{_tot_h}</td></tr>")

            A(f"<p class='note' style='border-top:1px solid #e5e7eb;"
              f"padding-top:4px;margin-bottom:2px;margin-top:8px'>"
              f"<b>去向崩塌榜({_last},品类×目的国)</b></p>"
              "<table class='mtx' style='width:auto'>"
              "<tr><th>HS 商品</th><th>码</th><th>对(目的国)</th>"
              "<th>该去向同比</th><th>本期出口</th><th>同比Δ</th>"
              "<th>品类总额</th></tr>"
              + "".join(_dsrow(*r, "去向崩塌前3" if not i else "")
                        for i, r in enumerate(_dst3))
              + "</table>"
              "<p class='note' style='margin-top:2px'>上表按品类自身同比"
              "排序(贡献第一按金额,小基数品类被挤压/起飞时会沉底);下表按"
              "品类×目的国——总额被对冲腿掩盖的分市场挤压在此显形(对照列"
              "=品类总额同比)。基数门槛:上表去年同月≥1亿$、下表目的国"
              "≥0.5亿$。</p>")

        # 进口侧矩阵 + 本月贡献第一
        _siM, _siM_name = _dd(list), {}
        for _c, _n, _m, _v in conn.execute(
                "SELECT code, name, month, usd FROM korea_kcs_item "
                "WHERE flow='M' AND lvl=3 AND usd IS NOT NULL ORDER BY code, month"):
            _siM[_c].append((_m, _v))
            _siM_name[_c] = _n

        def _cnM(c):
            return krzh.item_cn(_siM_name.get(c, c))

        _totM = {}
        for _lst in _siM.values():
            for _m, _v in _lst:
                _totM[_m] = _totM.get(_m, 0.0) + _v
        A(_flow_gate(imp=True))
        if _totM:
            _mi_html, _meta_m = _render_mom_matrix(_siM, _cnM, _totM, "进口", tms=_tms)
            H.extend(_mi_html)
            _top_tbl(_meta_m["momw"], _siM, _cnM, _pm1, imp=True)
        else:
            A("<p class='note'>⏳ 进口侧品目级待采集。</p>")

        # ③ MOTIE 20 品目月内先行归因(KCS 月度未到窗口期显示)
        _mt_last = conn.execute(
            "SELECT MAX(month) FROM korea_motie WHERE kind='item'"
        ).fetchone()[0]
        if _mt_last and _mt_last > _last:
            _mi = [(n, v, y) for n, v, y in conn.execute(
                "SELECT name, value_usd, yoy FROM korea_motie "
                "WHERE month=? AND kind='item' AND value_usd IS NOT NULL",
                (_mt_last,))]
            _md = sorted(
                ((v - v / (1 + y / 100.0), n, v, y)
                 for n, v, y in _mi if y is not None and y > -100),
                reverse=True)
            _mdt = sum(d for d, *_ in _md)
            _cov = (_mi and _tot.get(_last)
                    and sum(v for _, v, _ in _mi) * 1e6 / _tot[_last]) or None
            _md_show = _md[:5] + (_md[-2:] if len(_md) > 7 else [])
            if _mdt:
                A(f"<h4>进出口变化 ③:月内先行归因(MOTIE 20 品目行,{_mt_last})</h4>"
                  "<table><tr><th>品目</th><th>出口(亿$/YoY)</th>"
                  "<th>Δ亿$</th><th>贡献率</th></tr>"
                  + "".join(
                      f"<tr><td>{krzh.item_cn(n)}</td>"
                      f"<td>{v / 100.0:.1f}<br><span class='note'>{indicators.fmt_yoy(y)}</span></td>"
                      f"<td>{d / 100.0:+.1f}</td><td>{d / _mdt:+.0%}</td></tr>"
                      for d, n, v, y in _md_show)
                  + "</table>"
                  "<p class='note'>注:MTI 产业分类≠海关分类,只作方向先行"
                  + (f",覆盖总量约 {_cov:.0%}" if _cov else "")
                  + ";KCS 月度约 12 日到后本块让位。</p>")

    # ---------- 九.2 台湾 · 九.3 越南 ----------
    for _code, _ttl, _figp, _aid in (
            ("TW", "九.2、台湾外贸晴雨表", "tw", "ea-tw"),
            ("VN", "九.3、越南外贸晴雨表", "vn", "ea-vn")):
        H.extend(_fast_country_section(conn, _code, _ttl, _figp, _aid))

    body = "".join(H)
    if krzh.HANGUL.search(body):
        body = re.sub(
            r"[^<>{}\"'=\n]*[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]"
            r"[^<>{}\"'=\n]*",
            lambda m: krzh.translate(m.group(0)), body)
        if krzh.HANGUL.search(body):
            print("[console][WARN] 东亚板块韩文兜底后仍有残字,请补 tp-console/krzh.py 词典")
    return body
