"""§八.2/八.3 台湾·越南板块：品目适配器与整国渲染（总量表 + 环比矩阵 + 贡献第一）。"""
import html as _html
import json

from tp import charts, krzh

from .common import _badge, _f, _flow_gate, _mend, _mx_last, _pmm, _render_mom_matrix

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
    cn = krzh.VN_GOODS_CN.get(_html.unescape(g))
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
               empty="⏳ 品目级待采集(skills/src-taiwan/items.py,端点判例见 tp-collect/collectors.md)。"),
    "VN": dict(cname="越南", series=_vn_series, dest=_vn_dest, nm=lambda k: k,
               empty="⏳ 品目级待采集(skills/src-vietnam 的 E04-E07 表,端点判例见 tp-collect/collectors.md)。"),
}


def _fast_country_section(conn, code, title, figp, anchor_id, charts_dir):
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
            vcell = {"verified": "✓", "none": "·", "corrected": "✓*",
                     "mismatch": "<b>✗</b>"}.get(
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
                    charts_dir / f"ea_{figp}_{_fn}_m.svg", shade=_shd,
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


def render_tw_vn(conn, charts_dir):
    """八.2 台湾 · 八.3 越南整国板块,返回拼接后的片段列表。"""
    H = []
    for _code, _ttl, _figp, _aid in (
            ("TW", "八.2、台湾外贸晴雨表", "tw", "ea-tw"),
            ("VN", "八.3、越南外贸晴雨表", "vn", "ea-vn")):
        H.extend(_fast_country_section(conn, _code, _ttl, _figp, _aid, charts_dir))
    return H
