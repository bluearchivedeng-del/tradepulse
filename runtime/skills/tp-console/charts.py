"""纯标准库 SVG 图表生成器（控制台 §一–§七 与 §八 东亚板块共用，零第三方依赖）。"""
import html
from datetime import date as _date, timedelta as _td
from pathlib import Path

from . import db

CHARTS_DIR = db.REPO_ROOT / "reality_console" / "charts"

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
    """格式化右端/最新点日期标签：日度省略年份（YYYY-MM-DD → MM-DD），月度保留 YYYY-MM。"""
    return d[5:10] if len(d) > 7 else d


def _edge_label(d):
    """轴左缘日期标签：1 日起只标年-月，其余日度标全日期，月度串原样。"""
    if len(d) <= 7:
        return d
    return d[:7] if d[8:10] == "01" else d[:10]


def _dord(d, month_day="01"):
    """日期串 → ordinal：日度 YYYY-MM-DD；月度 YYYY-MM 补 month_day 日。"""
    return _date.fromisoformat(
        d[:10] if len(d) > 7 else f"{d}-{month_day}").toordinal()


def _text_w(s, fs=12.5, latin=0.62):
    """估算标签渲染宽度（CJK 全角 ≈1em，拉丁/数字按比例），用于图例排位与避让。"""
    return sum(fs * (1.0 if ord(c) > 0x2E80 else latin) for c in s)


def _numw(lab, fs=12.5):
    """数字类轴标签实宽（Helvetica 数字 0.556em、连字符 0.333em），用于缘标签避让。"""
    return fs * sum(0.556 if c.isdigit() else 0.333 if c == "-" else 0.62
                    for c in lab)


def _ma(values, window):
    return [sum(values[max(0, i - window + 1):i + 1])
            / (i - max(0, i - window + 1) + 1)
            for i in range(len(values))]


def _svg_head(title, w=W, h=H, title_fs=13):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        f'<text x="{PAD["l"]}" y="17" font-size="{title_fs}" font-weight="bold" '
        f'fill="#111">{html.escape(title)}</text>',
    ]


def _y_grid(ylo, yhi, Y, *, w=W, r_pad=PAD["r"], fs=10, fmt_fn=None):
    fmt = fmt_fn or _fmt
    out = []
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3
        gy = Y(yv)
        out.append(f'<line x1="{PAD["l"]}" y1="{gy:.1f}" '
                   f'x2="{w - r_pad}" y2="{gy:.1f}" '
                   f'stroke="#e5e7eb" stroke-width="1"/>')
        out.append(f'<text x="{w - r_pad + 6}" y="{gy + 4:.1f}" '
                   f'font-size="{fs}" fill="#6b7280">{html.escape(fmt(yv))}</text>')
    return out


def _x_endpoints(x0, x1, first_lab, last_lab, X, *, h=H, fs=10):
    return [
        f'<text x="{X(xv):.1f}" y="{h - 6}" font-size="{fs}" '
        f'fill="#6b7280" text-anchor="{anchor}">{lab}</text>'
        for xv, lab, anchor in ((x0, first_lab, "start"), (x1, last_lab, "end"))
    ]


def _x_ticks(x0, x1, top_y, X, *, w=W, h=H, r_pad=PAD["r"], fs=10,
             allow_years=True, edge_l=None, edge_r=None):
    """时间轴刻度：跨度长按 1/2/5/10/20 年自适应抽稀，短区间标月份。"""
    span_days = max(1, x1 - x0)
    plot_w = w - PAD["l"] - r_pad
    lo_b = (PAD["l"] + 40) if edge_l is None else edge_l
    hi_b = (w - r_pad - 40) if edge_r is None else edge_r
    ticks = []
    if allow_years and span_days / 30.4 > plot_w / 40:
        y0, y1 = _date.fromordinal(x0).year, _date.fromordinal(x1).year
        step = next((s for s in (1, 2, 5, 10, 20)
                     if plot_w * 365.25 * s / span_days >= 44), 20)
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
    out = []
    for xo, lab in ticks:
        px = X(xo)
        half = _numw(lab, fs) / 2 if edge_l is not None else 0.0
        if px - half < lo_b or px + half > hi_b:
            continue
        out.append(f'<line x1="{px:.1f}" y1="{top_y}" '
                   f'x2="{px:.1f}" y2="{h - PAD["b"]}" '
                   f'stroke="#f3f4f6" stroke-width="1"/>')
        out.append(f'<text x="{px:.1f}" y="{h - 6}" font-size="{fs}" '
                   f'fill="#9ca3af" text-anchor="middle">{lab}</text>')
    return out


def _write_svg(parts, out_path):
    parts.append("</svg>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path


def _tick_slots(h, t_pad=PAD["t"]):
    """右轴四个刻度值的纵向占位区间，用于末端期次标注纵向避让。"""
    return [(t_pad + (h - t_pad - PAD["b"]) * i / 3 - 7.5,
             t_pad + (h - t_pad - PAD["b"]) * i / 3 + 8.5)
            for i in range(4)]


def _dodge(b, occ, up, dn, top, bot):
    """标注纵向避让：基准线 b 的标签盒 [b-up, b+dn] 与占位区间相交时单向推出。"""
    def hits(c):
        return [o for o in occ if o[0] < c + dn and c - up < o[1]]

    h_ = hits(b)
    if not h_:
        return b
    down = max(o[1] for o in h_) + up + 0.01
    above = min(o[0] for o in h_) - dn - 0.01
    if above - up >= top and (down + dn > bot or abs(above - b) <= abs(down - b)):
        b, go_up = above, True
    else:
        b, go_up = down, False
    while True:
        h_ = hits(b)
        if not h_:
            return b
        b = (min(o[0] for o in h_) - dn - 0.01 if go_up
             else max(o[1] for o in h_) + up + 0.01)


def _make_axes(xs, ys, *, w=W, h=H, t_pad=PAD["t"], r_pad=PAD["r"]):
    """计算带 6% 纵向留白的坐标范围与 (X, Y) 线性映射函数（三类折线图共用）。"""
    x0, x1 = min(xs), max(xs)
    if x1 == x0:
        x1 = x0 + 1
    ylo, yhi = min(ys), max(ys)
    if yhi == ylo:
        yhi = ylo + 1
    pad = (yhi - ylo) * 0.06
    ylo, yhi = ylo - pad, yhi + pad

    def X(x):
        return PAD["l"] + (x - x0) / (x1 - x0) * (w - PAD["l"] - r_pad)

    def Y(y):
        return t_pad + (yhi - y) / (yhi - ylo) * (h - t_pad - PAD["b"])

    return x0, x1, ylo, yhi, X, Y


def line_chart(series, title, out_path, ma_window=7, unit=""):
    """series: [(date_str, value)] 任意顺序；生成折线 + 均线 SVG。"""
    pts = sorted((d, v) for d, v in series if v is not None)
    if len(pts) < 2:
        return None
    xs = [_dord(d, "01") for d, _ in pts]
    ys = [v for _, v in pts]
    ma = _ma(ys, ma_window)
    x0, x1, ylo, yhi, X, Y = _make_axes(xs, ys + ma)

    path = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in zip(xs, ys))
    ma_path = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in zip(xs, ma))

    parts = _svg_head(title)
    parts.extend(_y_grid(ylo, yhi, Y))
    parts.extend(_x_endpoints(x0, x1, pts[0][0][:10], _short_date(pts[-1][0]), X))
    parts.extend(_x_ticks(x0, x1, PAD["t"], X, allow_years=True))
    parts.append(f'<polyline points="{path}" fill="none" stroke="#93c5fd" stroke-width="1"/>')
    parts.append(f'<polyline points="{ma_path}" fill="none" stroke="#2563eb" stroke-width="1.6"/>')
    lx, ly = X(xs[-1]), Y(ys[-1])
    parts.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3" fill="#dc2626"/>')
    parts.append(f'<text x="{lx + 6:.1f}" y="{ly - 6:.1f}" font-size="11" '
                 f'fill="#dc2626" font-weight="bold">'
                 f'{_fmt(ys[-1])}{html.escape(unit)} ({_short_date(pts[-1][0])})</text>')
    return _write_svg(parts, out_path)


def dual_line_chart(sa, sb, labels, title, note, out_path, unit=""):
    """双序列对比折线图（主标题与源注/图例分行排布）。"""
    pa = [(d, _dord(d, "01"), v)
          for d, v in sorted((d, v) for d, v in sa if v is not None)]
    pb = [(d, _dord(d, "01"), v)
          for d, v in sorted((d, v) for d, v in sb if v is not None)]
    if len(pa) < 2 or len(pb) < 2:
        return None
    all_pts = pa + pb
    t0 = 46
    x0, x1, ylo, yhi, X, Y = _make_axes(
        [x for _, x, _ in all_pts], [v for _, _, v in all_pts], t_pad=t0)

    cols = ("#2563eb", "#7c3aed")
    parts = _svg_head(title)
    parts.append(f'<text x="{PAD["l"]}" y="32" font-size="10" fill="#6b7280">'
                 f'{html.escape(note)}</text>')
    xcur = PAD["l"] + _text_w(note, 10, 0.55) + 22
    for lab, col in zip(labels, cols):
        parts.append(f'<circle cx="{xcur:.0f}" cy="28.5" r="4" fill="{col}"/>'
                     f'<text x="{xcur + 8:.0f}" y="32" font-size="11" '
                     f'fill="#374151">{html.escape(lab)}</text>')
        xcur += 8 + _text_w(lab, 11, 0.55) + 24
    parts.extend(_y_grid(ylo, yhi, Y))
    first_d = min(pa[0][0], pb[0][0])
    last_d = max(pa[-1][0], pb[-1][0])
    parts.extend(_x_endpoints(x0, x1, first_d[:10], _short_date(last_d), X))
    parts.extend(_x_ticks(x0, x1, t0, X, allow_years=False))
    for pts, col in ((pa, cols[0]), (pb, cols[1])):
        path = " ".join(f"{X(xo):.1f},{Y(v):.1f}" for _, xo, v in pts)
        parts.append(f'<polyline points="{path}" fill="none" stroke="{col}" stroke-width="1.6"/>')
    marks = [[X(pts[-1][1]), Y(pts[-1][2]), Y(pts[-1][2]) - 6, col,
              f"{pts[-1][2]:.1f}{html.escape(unit)} ({_short_date(pts[-1][0])})"]
             for pts, col in ((pa, cols[0]), (pb, cols[1]))]
    occ = _tick_slots(H, t_pad=t0)
    for m in sorted(marks, key=lambda x: x[2]):
        ty = _dodge(m[2], occ, 10.0, 3.5, t0 + 4, H - PAD["b"] - 2.5)
        m[2] = ty
        occ.append((ty - 10.0, ty + 3.5))
    for mx_, my_, ty_, col, txt in marks:
        parts.append(f'<circle cx="{mx_:.1f}" cy="{my_:.1f}" r="3" fill="{col}"/>')
        parts.append(f'<text x="{mx_ + 6:.1f}" y="{ty_:.1f}" font-size="11" '
                     f'fill="{col}" font-weight="bold">{txt}</text>')
    return _write_svg(parts, out_path)


def tenday_lines_chart(series_map, title, out_path, w=W, h=H,
                       shade=None, legend=True, color=None, *,
                       colors=None, y_fmt=None, end_fmt=None,
                       ref_lines=None, y_include=None,
                       ghost_series=None, ghost_note=None):
    """多序列时间比例折线图（§八 东亚板块暂/确双线、月度单线与 §九 STEO 月度图共用）。

    ghost_series: 可选 [(pts, stroke_color), ...]，以虚线叠画在主实线下方（用于 STEO 上月快照修订对比），
    横轴严格锚定主序列范围（越界点自动裁剪），纵轴自动纳入防裁切。
    """
    allp = [(d, v) for s in series_map.values() for d, v in s if v is not None]
    if len(allp) < 4:
        return None
    r_pad = PAD["r"] if w >= 700 else 56
    xs = [_dord(d, "15") for d, _ in allp]
    x_min, x_max = min(xs), max(xs)
    ghosts = []
    ghost_ys = []
    for g_pts, g_col in (ghost_series or ()):
        kept = sorted((d, v) for d, v in g_pts
                      if v is not None and x_min <= _dord(d, "15") <= x_max)
        if len(kept) >= 2:
            ghosts.append((kept, g_col))
            ghost_ys.extend(v for _, v in kept)
    ys = [v for _, v in allp] + ghost_ys + list(y_include or ())
    x0, x1, ylo, yhi, X, Y = _make_axes(xs, ys, w=w, h=h, r_pad=r_pad)

    parts = _svg_head(title, w=w, h=h, title_fs=14)
    parts.extend(_y_grid(ylo, yhi, Y, w=w, r_pad=r_pad, fs=12.5, fmt_fn=y_fmt))
    lab0 = _edge_label(min(allp, key=lambda p: p[0])[0])
    lab1 = _short_date(max(allp, key=lambda p: p[0])[0])
    parts.extend(_x_endpoints(x0, x1, lab0, lab1, X, h=h, fs=12.5))
    parts.extend(_x_ticks(
        x0, x1, PAD["t"], X, w=w, h=h, r_pad=r_pad, fs=12.5,
        edge_l=X(x0) + _numw(lab0) + 6, edge_r=X(x1) - _numw(lab1) - 6))
    legend_end = PAD["l"]
    if legend:
        legend_end = PAD["l"] + 4 + sum(
            16 + _text_w(lb) + 16
            for lb, s in series_map.items() if any(v is not None for _, v in s))
        if ghosts and ghost_note:
            legend_end += 18 + _text_w(ghost_note) + 12
    if shade:
        sf, st, sl = shade
        xa, xb = X(_dord(sf, "15")), X(_dord(st, "15"))
        if xb > xa:
            parts.append(f'<rect x="{xa:.1f}" y="24" width="{xb - xa:.1f}"'
                         f' height="{h - 34}" fill="rgba(37,99,235,0.07)"/>')
            parts.append(f'<line x1="{xa:.1f}" y1="24" x2="{xa:.1f}"'
                         f' y2="{h - 10}" stroke="#93c5fd"'
                         ' stroke-width="1" stroke-dasharray="4,3"/>')
            if sl:
                sl_w = _text_w(sl, 11.5)
                if not legend or xa - 4 - sl_w >= legend_end + 6:
                    sx, sy, s_anc = xa - 4, 36, "end"
                elif xb - xa >= sl_w + 8:
                    sx, sy, s_anc = xa + 4, 36, "start"
                else:
                    sx, sy, s_anc = xa - 4, 48, "end"
                parts.append(f'<text x="{sx:.1f}" y="{sy}"'
                             f' font-size="11.5" fill="#2563eb" text-anchor="{s_anc}">'
                             f'{html.escape(sl)}</text>')
    for rv, rcol, rlab in (ref_lines or ()):
        if ylo <= rv <= yhi:
            ry = Y(rv)
            parts.append(f'<line x1="{PAD["l"]}" y1="{ry:.1f}" '
                         f'x2="{w - r_pad}" y2="{ry:.1f}" '
                         f'stroke="{rcol}" stroke-width="1" stroke-dasharray="4,3"/>')
            if rlab:
                ly_ref = ry + 11 if ry < PAD["t"] + 16 else ry - 3
                parts.append(f'<text x="{PAD["l"] + 4}" y="{ly_ref:.1f}" '
                             f'font-size="10" fill="{rcol}">{html.escape(rlab)}</text>')
    for g_pts, g_col in ghosts:
        g_path = " ".join(f"{X(_dord(d, '15')):.1f},{Y(v):.1f}" for d, v in g_pts)
        parts.append(f'<polyline points="{g_path}" fill="none" stroke="{g_col}" '
                     'stroke-width="1.2" stroke-dasharray="4,3"/>')
    pal = tuple(colors) if colors else ("#93c5fd", "#2563eb", "#1e3a8a", "#f59e0b", "#10b981")
    lx = PAD["l"] + 4
    ends = []
    for i, (label, s) in enumerate(series_map.items()):
        pts = sorted((d, v) for d, v in s if v is not None)
        if not pts:
            continue
        c = color or pal[i % len(pal)]
        path = " ".join(f"{X(_dord(d, '15')):.1f},{Y(v):.1f}" for d, v in pts)
        parts.append(f'<polyline points="{path}" fill="none" stroke="{c}" stroke-width="1.3"/>')
        parts.append(f'<circle cx="{X(_dord(pts[-1][0], "15")):.1f}"'
                     f' cy="{Y(pts[-1][1]):.1f}" r="2.6" fill="{c}"/>')
        end_txt = end_fmt(pts[-1][0], pts[-1][1]) if end_fmt else pts[-1][0][:7]
        ends.append((Y(pts[-1][1]), X(_dord(pts[-1][0], "15")), end_txt, c))
        if legend:
            parts.append(f'<rect x="{lx}" y="24" width="12" height="5" fill="{c}"/>')
            parts.append(f'<text x="{lx + 16}" y="33" font-size="12.5" '
                         f'fill="#374151">{html.escape(label)}</text>')
            lx += 16 + _text_w(label) + 16
    if legend and ghosts and ghost_note:
        parts.append(f'<line x1="{lx}" y1="27" x2="{lx + 14}" y2="27" '
                     'stroke="#9ca3af" stroke-width="1.4" stroke-dasharray="4,3"/>')
        parts.append(f'<text x="{lx + 18}" y="33" font-size="12" '
                     f'fill="#6b7280">{html.escape(ghost_note)}</text>')
    ends.sort(key=lambda e: e[0])
    occ, py = _tick_slots(h), None
    for ey, ex, txt, c in ends:
        if py is not None and ey < py + 12:
            ey = py + 12
        py = ey
        by = ey + 4
        if ex + _text_w(txt, 11.5) > w - r_pad:
            by = _dodge(by, occ, 10, 2.5, PAD["t"] + 4, h - PAD["b"] - 2.5)
            occ.append((by - 10, by + 2.5))
        parts.append(f'<text x="{ex + 6:.1f}" y="{by:.1f}" '
                     f'font-size="11.5" font-weight="600" fill="{c}">{html.escape(txt)}</text>')
    return _write_svg(parts, out_path)


def seasonal_band_chart(rows, title, out_path, *, years=5, unit="", div=1.0, w=W, h=270):
    """周度季节性带图（§九 能源库存时钟）：过去 years 个完整日历年同周 min–max 灰带 + 中位虚线
    + 去年细线 + 今年实线（末端标注最新值）。

    rows: [(YYYY-MM-DD 周五, value)] 任意顺序；按 ISO 周对齐各年（X 轴=ISO 年内日序）。
    div: 刻度换算除数（石油 千桶→亿桶 传 1e5，天然气 Bcf 传 1.0），unit 为换算后单位。
    无完整历史年或今年观测 < 4 点时返回 None（调用方须保证 1:1 引用，避免孤儿 SVG）。
    """
    pts = sorted((d, v) for d, v in rows if v is not None and len(str(d)) == 10)
    if len(pts) < 4:
        return None
    by_year = {}
    for d, v in pts:
        dt = _date.fromisoformat(d)
        iso_y, iso_w, _ = dt.isocalendar()
        by_year.setdefault(iso_y, []).append((dt, iso_w, v))
    cur_year = max(by_year)
    hist_years = [y for y in range(cur_year - years, cur_year) if y in by_year]
    if not hist_years or len(by_year.get(cur_year, [])) < 4:
        return None

    def _fmt_val(v):
        return f"{v / div:,.2f}" if div != 1 else f"{v:,.0f}"

    def _x(dt):
        return (dt - _date(dt.isocalendar()[0], 1, 1)).days

    # 按周号对齐历史年: 每周取 min / max / median 与该周的平均横坐标
    hist = {}
    for y in hist_years:
        for dt, wk, v in by_year[y]:
            hist.setdefault(wk, []).append((_x(dt), v))
    band = []
    for wk in sorted(hist):
        xs, vs = [p[0] for p in hist[wk]], [p[1] for p in hist[wk]]
        srt = sorted(vs)
        band.append((sum(xs) / len(xs), srt[0], srt[-1],
                     (srt[len(srt) // 2] if len(srt) % 2 else (srt[len(srt) // 2 - 1] + srt[len(srt) // 2]) / 2)))

    cur_pts = [(_x(dt), v) for dt, _w, v in by_year[cur_year]]
    last_pts = [(_x(dt), v) for dt, _w, v in by_year.get(cur_year - 1, [])]
    all_v = [v for _x_, v in cur_pts + last_pts] + [b for _x, lo, hi, b in band for b in (lo, hi)]
    x0, x1, ylo, yhi, X, Y = _make_axes([p[0] for p in cur_pts + last_pts] + [b[0] for b in band], all_v,
                                        w=w, h=h, t_pad=44)
    t0 = 44

    def _path(seq):
        return " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in seq)

    parts = _svg_head(title, w=w, h=h, title_fs=13)
    # 图例（灰带 / 中位虚线 / 去年细线 / 今年实线）
    n_hist = min(len(hist_years), years)
    legend = ((f"{n_hist} 年区间", "#e5e7eb", None), (f"{n_hist} 年中位", "#6b7280", "dash"),
              (f"{cur_year - 1}", "#9ca3af", "line"), (f"{cur_year}", "#2563eb", "bold"))
    lx = PAD["l"]
    for lab, col, kind in legend:
        if kind == "dash":
            parts.append(f'<line x1="{lx}" y1="30" x2="{lx + 14}" y2="30" stroke="{col}" stroke-width="1.4" '
                         'stroke-dasharray="4,3"/>')
        elif kind == "line":
            parts.append(f'<line x1="{lx}" y1="30" x2="{lx + 14}" y2="30" stroke="{col}" stroke-width="1"/>')
        elif kind == "bold":
            parts.append(f'<line x1="{lx}" y1="30" x2="{lx + 14}" y2="30" stroke="{col}" stroke-width="2.2"/>')
        else:
            parts.append(f'<rect x="{lx}" y="26" width="14" height="8" fill="{col}"/>')
        parts.append(f'<text x="{lx + 18:.0f}" y="33.5" font-size="11" fill="#374151">{html.escape(lab)}</text>')
        lx += 18 + _text_w(lab, 11, 0.55) + 18
    # 纵轴网格:刻度按 div 换算(石油 亿桶 / 天然气 Bcf),与右端最新值标注同口径
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3
        gy = Y(yv)
        parts.append(f'<line x1="{PAD["l"]}" y1="{gy:.1f}" x2="{w - PAD["r"]}" y2="{gy:.1f}" '
                     'stroke="#e5e7eb" stroke-width="1"/>')
        parts.append(f'<text x="{w - PAD["r"] + 6}" y="{gy + 4:.1f}" font-size="10" fill="#6b7280">'
                     f'{_fmt_val(yv)}</text>')
    parts.append(f'<text x="{w - PAD["r"] + 6}" y="{t0 - 3}" font-size="10" fill="#6b7280">'
                 f'{html.escape(unit)}</text>')
    for m in range(1, 13):
        mx = X(_x(_date(cur_year, m, 1)))
        parts.append(f'<line x1="{mx:.1f}" y1="{t0}" x2="{mx:.1f}" y2="{h - PAD["b"]}" '
                     'stroke="#f3f4f6" stroke-width="1"/>')
        parts.append(f'<text x="{mx:.1f}" y="{h - 6}" font-size="10" fill="#9ca3af" '
                     f'text-anchor="middle">{m}月</text>')
    # 灰带（上沿正向 + 下沿反向闭合）
    upper = [(bx, hi) for bx, _lo, hi, _md in band]
    lower = [(bx, lo) for bx, lo, _hi, _md in reversed(band)]
    parts.append(f'<polygon points="{_path(upper + lower)}" fill="#e5e7eb" stroke="none"/>')
    parts.append(f'<polyline points="{_path([(bx, md) for bx, _lo, _hi, md in band])}" fill="none" '
                 'stroke="#6b7280" stroke-width="1.4" stroke-dasharray="4,3"/>')
    if len(last_pts) >= 2:
        parts.append(f'<polyline points="{_path(last_pts)}" fill="none" stroke="#9ca3af" stroke-width="1"/>')
    parts.append(f'<polyline points="{_path(cur_pts)}" fill="none" stroke="#2563eb" stroke-width="2.2"/>')
    lx_, ly_ = X(cur_pts[-1][0]), Y(cur_pts[-1][1])
    last_dt = by_year[cur_year][-1][0]
    parts.append(f'<circle cx="{lx_:.1f}" cy="{ly_:.1f}" r="3.2" fill="#dc2626"/>')
    ty = _dodge(ly_ - 6, _tick_slots(h, t_pad=t0), 10.0, 3.5, t0 + 4, h - PAD["b"] - 2.5)
    parts.append(f'<text x="{lx_ + 6:.1f}" y="{ty:.1f}" font-size="11" fill="#dc2626" font-weight="bold">'
                 f'{_fmt_val(cur_pts[-1][1])}{html.escape(unit)} ({last_dt.strftime("%m-%d")})</text>')
    return _write_svg(parts, out_path)


def generate(conn, charts_dir=None):
    """生成控制台 §七 乌主权债日频双线图（ukr_bond_full.svg / ukr_bond_6m.svg）。"""
    out_dir = Path(charts_dir) if charts_dir is not None else CHARTS_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    mx = conn.execute("SELECT MAX(date) FROM bond_daily").fetchone()
    if not (mx and mx[0]):
        return None
    cut = (_date.fromisoformat(mx[0][:10]) - _td(days=183)).isoformat()
    labels = ("2029 动量闸", "2035 长端弹性")
    duo = {
        sid: [(r[0], r[1]) for r in conn.execute(
            "SELECT date, price FROM bond_daily "
            "WHERE series_id=? AND price IS NOT NULL ORDER BY date", (sid,))]
        for sid in ("UKRBOND_2029D", "UKRBOND_2035D")
    }
    if not any(duo.values()):
        return None
    note = "交易所日收盘"
    out = dual_line_chart(
        duo["UKRBOND_2029D"], duo["UKRBOND_2035D"], labels,
        "乌主权债·日频全史:2029 vs 2035(美分/美元面值)",
        note, out_dir / "ukr_bond_full.svg", unit="¢")
    dual_line_chart(
        [p for p in duo["UKRBOND_2029D"] if p[0] >= cut],
        [p for p in duo["UKRBOND_2035D"] if p[0] >= cut], labels,
        "乌主权债·日频近6月:2029 vs 2035(美分/美元面值)",
        note, out_dir / "ukr_bond_6m.svg", unit="¢")
    return out
