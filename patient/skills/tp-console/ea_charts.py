"""纯标准库 SVG 图表生成器(零第三方依赖,控制台 §九 韩国·台湾·越南使用)。

提供 tenday_lines_chart:多序列时间比例折线图(暂/确双线、月度单线通用),
支持底纹带、末端期次标注、图例按 CJK 实宽推进及右轴刻度纵向避让。
"""
import html
from datetime import date as _date

W, H = 760, 230
PAD = {"l": 10, "r": 100, "t": 30, "b": 22}


def _fmt(v):
    if v is None:
        return "—"
    a = abs(v)
    if a >= 1e12:
        return f"{v / 1e12:.1f}T"
    if a >= 1e9:
        return f"{v / 1e9:.1f}B"
    if a >= 1e6:
        return f"{v / 1e6:.1f}M"
    if a >= 1e3:
        return f"{v / 1e3:.0f}k"
    return f"{v:.0f}"


def _short_date(d):
    """右端/最新点日期标签:日度去年份;月度序列保留 YYYY-MM。"""
    return d[5:10] if len(d) > 7 else d


def _tw(label, fs=12.5):
    """标签渲染宽度估算:CJK 全角 ~1em,拉丁/数字 ~0.62em(图例间距用)。"""
    return fs * sum(1.0 if ord(c) > 0x2E80 else 0.62 for c in label)


def _edge_label(d):
    """轴左缘日期标签:1 日起只标年-月,其余日度标全日期,月度串原样。"""
    if len(d) <= 7:
        return d
    return d[:7] if d[8:10] == "01" else d[:10]


def _numw(lab, fs=12.5):
    """数字类轴标签实宽(Helvetica 数字 0.556em、连字符 0.333em),用于缘标签与刻度避让。"""
    return fs * sum(0.556 if c.isdigit() else 0.333 if c == "-" else 0.62
                    for c in lab)


def _dord(d):
    """日期串→ordinal:日度 YYYY-MM-DD;月度 YYYY-MM 补 15 日。"""
    return _date.fromisoformat(
        d[:10] if len(d) > 7 else f"{d}-15").toordinal()


def _padr(w):
    return 100 if w >= 700 else 56


def _time_ticks(parts, X, x0, x1, w, R, h, edge_l=None, edge_r=None):
    """时间轴刻度:跨度长→年份竖线+年标签(按 1/2/5/10/20 年抽稀);跨度短→月份刻度。"""
    span_days = x1 - x0
    n_months = span_days / 30.4
    plot_w = w - PAD["l"] - R
    lo_b = PAD["l"] if edge_l is None else edge_l
    hi_b = w - R if edge_r is None else edge_r
    yt, yb = PAD["t"], h - PAD["b"]
    ticks = []
    if n_months > plot_w / 40:
        y0, y1 = _date.fromordinal(x0).year, _date.fromordinal(x1).year
        step = next(s for s in (1, 2, 5, 10, 20)
                    if plot_w * 365.25 * s / span_days >= 44)
        for yr in range(y0, y1 + 1):
            if yr % step:
                continue
            xo = _date(yr, 1, 1).toordinal()
            if x0 < xo < x1:
                ticks.append((xo, str(yr)))
    else:
        cur = _date.fromordinal(x0).replace(day=1)
        while cur.toordinal() < x1:
            xo = cur.toordinal()
            if xo > x0:
                lab = (f"{cur.year}-{cur.month:02d}" if cur.month == 1
                       else f"{cur.month:02d}")
                ticks.append((xo, lab))
            cur = _date(cur.year + (cur.month == 12),
                        1 if cur.month == 12 else cur.month + 1, 1)
    for xo, lab in ticks:
        px, half = X(xo), _numw(lab) / 2
        if px - half < lo_b or px + half > hi_b:
            continue
        parts.append(f'<line x1="{px:.1f}" y1="{yt}" '
                     f'x2="{px:.1f}" y2="{yb}" '
                     f'stroke="#f3f4f6" stroke-width="1"/>')
        parts.append(f'<text x="{px:.1f}" y="{h - 6}" font-size="12.5" '
                     f'fill="#9ca3af" text-anchor="middle">{lab}</text>')


def _ygrid(ylo, yhi, w=W, h=H, R=100):
    def Y(y):
        return PAD["t"] + (yhi - y) / (yhi - ylo) * (h - PAD["t"] - PAD["b"])

    parts = []
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3
        gy = Y(yv)
        parts.append(f'<line x1="{PAD["l"]}" y1="{gy:.1f}" '
                     f'x2="{w - R}" y2="{gy:.1f}" '
                     f'stroke="#e5e7eb" stroke-width="1"/>')
        parts.append(f'<text x="{w - R + 6}" y="{gy + 4:.1f}" '
                     f'font-size="12.5" fill="#6b7280">{_fmt(yv)}</text>')
    return Y, parts


def _tick_slots(h):
    """右轴四个刻度值的纵向占位区间,用于末端期次标注纵向避让。"""
    return [(PAD["t"] + (h - PAD["t"] - PAD["b"]) * i / 3 - 7.5,
             PAD["t"] + (h - PAD["t"] - PAD["b"]) * i / 3 + 8.5)
            for i in range(4)]


def _dodge(b, occ, up, dn, top, bot):
    """标注纵向避让:基准线 b 的标签盒 [b-up, b+dn] 与占位区间相交时单向推出。"""
    def hits(c):
        return [o for o in occ if o[0] < c + dn and c - up < o[1]]

    _h = hits(b)
    if not _h:
        return b
    down = max(o[1] for o in _h) + up + 0.01
    above = min(o[0] for o in _h) - dn - 0.01
    if above - up >= top and (down + dn > bot or abs(above - b) <= abs(down - b)):
        b, go_up = above, True
    else:
        b, go_up = down, False
    while True:
        _h = hits(b)
        if not _h:
            return b
        b = (min(o[0] for o in _h) - dn - 0.01 if go_up
             else max(o[1] for o in _h) + up + 0.01)


def tenday_lines_chart(series_map, title, out_path, w=W, h=H,
                       shade=None, legend=True, color=None):
    """多序列时间比例折线图(series_map={标签: [('YYYY-MM-DD', v)]})。

    shade=(d_from, d_to, label): 浅蓝底纹带+左缘虚线+标签(标矩阵覆盖窗口);
    legend=False 不画图例; color 指定单线颜色。
    """
    allp = [(d, v) for s in series_map.values() for d, v in s if v is not None]
    if len(allp) < 4:
        return None
    R = _padr(w)
    xs = [_dord(d) for d, _ in allp]
    ys = [v for _, v in allp]
    x0, x1 = min(xs), max(xs)
    _d0 = min(allp, key=lambda p: p[0])[0]
    ylo, yhi = min(ys), max(ys)
    if yhi == ylo:
        yhi = ylo + 1
    pad = (yhi - ylo) * 0.06
    ylo, yhi = ylo - pad, yhi + pad

    def X(x):
        return PAD["l"] + (x - x0) / (x1 - x0) * (w - PAD["l"] - R)

    Y, yparts = _ygrid(ylo, yhi, w=w, h=h, R=R)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        f'<text x="{PAD["l"]}" y="17" font-size="14" font-weight="bold" '
        f'fill="#111">{html.escape(title)}</text>',
    ] + yparts
    _lab0 = _edge_label(_d0)
    _lab1 = _short_date(max(allp, key=lambda p: p[0])[0])
    for xv, lab, anchor in ((x0, _lab0, "start"), (x1, _lab1, "end")):
        parts.append(f'<text x="{X(xv):.1f}" y="{h - 6}" font-size="12.5" '
                     f'fill="#6b7280" text-anchor="{anchor}">{lab}</text>')
    _time_ticks(parts, X, x0, x1, w, R, h,
                edge_l=X(x0) + _numw(_lab0) + 6, edge_r=X(x1) - _numw(_lab1) - 6)
    if shade:
        _sf, _st, _sl = shade
        _xa, _xb = X(_dord(_sf)), X(_dord(_st))
        if _xb > _xa:
            parts.append(f'<rect x="{_xa:.1f}" y="24" width="{_xb - _xa:.1f}"'
                         f' height="{h - 34}" fill="rgba(37,99,235,0.07)"/>')
            parts.append(f'<line x1="{_xa:.1f}" y1="24" x2="{_xa:.1f}"'
                         f' y2="{h - 10}" stroke="#93c5fd"'
                         ' stroke-width="1" stroke-dasharray="4,3"/>')
            if _sl:
                parts.append(f'<text x="{_xa - 4:.1f}" y="36"'
                             ' font-size="11.5" fill="#2563eb" '
                             'text-anchor="end">'
                             f'{html.escape(_sl)}</text>')
    _PAL = ["#93c5fd", "#2563eb", "#1e3a8a", "#f59e0b", "#10b981"]
    lx = PAD["l"] + 4
    _ends = []
    for i, (label, s) in enumerate(series_map.items()):
        pts = sorted((d, v) for d, v in s if v is not None)
        if not pts:
            continue
        c = color or _PAL[i % len(_PAL)]
        path = " ".join(f"{X(_dord(d)):.1f},{Y(v):.1f}" for d, v in pts)
        parts.append(f'<polyline points="{path}" fill="none" stroke="{c}" '
                     f'stroke-width="1.3"/>')
        parts.append(f'<circle cx="{X(_dord(pts[-1][0])):.1f}"'
                     f' cy="{Y(pts[-1][1]):.1f}" r="2.6" fill="{c}"/>')
        _ends.append((Y(pts[-1][1]), X(_dord(pts[-1][0])), pts[-1][0][:7], c))
        if legend:
            parts.append(f'<rect x="{lx}" y="24" width="12" height="5" '
                         f'fill="{c}"/>')
            parts.append(f'<text x="{lx + 16}" y="33" font-size="12.5" '
                         f'fill="#374151">{html.escape(label)}</text>')
            lx += 16 + _tw(label) + 16
    _ends.sort(key=lambda e: e[0])
    _occ, _py = _tick_slots(h), None
    for _ey, _ex, _txt, _c in _ends:
        if _py is not None and _ey < _py + 12:
            _ey = _py + 12
        _py = _ey
        _by = _ey + 4
        if _ex + _tw(_txt, 11.5) > w - R:
            _by = _dodge(_by, _occ, 10, 2.5, PAD["t"] + 4, h - PAD["b"] - 2.5)
            _occ.append((_by - 10, _by + 2.5))
        parts.append(f'<text x="{_ex + 6:.1f}" y="{_by:.1f}" '
                     f'font-size="11.5" font-weight="600" fill="{_c}">'
                     f'{_txt}</text>')
    parts.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path
