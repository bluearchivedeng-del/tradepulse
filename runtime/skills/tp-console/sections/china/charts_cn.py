"""§九 中国海关板块专用纯标准库 SVG 图表（零第三方依赖，不改动全局 tp/charts.py）。

提供两类高信噪比图：
  1. `multiline_chart`：多序列月度趋势图（支持自定义色板、阴影窗、缺期虚线桥接与右端避让标注）；
  2. `vp_dual_axis_chart`：重点商品「实物量（左轴柱/面积）vs 隐含单价（右轴红线）」双轴全史图，
     一眼区分金额涨跌是需求量驱动还是价格波动驱动。
"""
from datetime import date as _date
import html as _html
from pathlib import Path

W, H = 760, 240
PAD = {"l": 12, "r": 106, "t": 34, "b": 24}


def _dord(ym: str) -> int:
    s = str(ym)
    if len(s) <= 7:
        return _date.fromisoformat(f"{s}-15").toordinal()
    return _date.fromisoformat(s[:10]).toordinal()


def _text_w(s: str, fs: float = 11.5) -> float:
    return sum(fs * (1.0 if ord(c) > 0x2E80 else 0.6) for c in s)


def _fmt_num(v: float) -> str:
    a = abs(v)
    if a >= 10000:
        return f"{v:,.0f}"
    if a >= 100:
        return f"{v:.0f}"
    if a >= 10:
        return f"{v:.1f}"
    return f"{v:.2f}"


def _write_svg(parts: list[str], out_path: Path) -> Path:
    parts.append("</svg>")
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(parts), encoding="utf-8")
    return p


def _split_segments(pts: list[tuple[str, float]], max_gap_days: int = 50):
    """按时间跨度切分连续段（跳过 2024-09/10 等官网缺页时不画实线误导，另返虚线桥接段）。"""
    if not pts:
        return [], []
    segs, bridges = [], []
    cur = [pts[0]]
    for prev, nxt in zip(pts, pts[1:]):
        if _dord(nxt[0]) - _dord(prev[0]) > max_gap_days:
            segs.append(cur)
            bridges.append((prev, nxt))
            cur = [nxt]
        else:
            cur.append(nxt)
    segs.append(cur)
    return segs, bridges


def _x_year_ticks(x0: int, x1: int, top_y: float, X, *, h: int = H, fs: float = 11.0):
    out = []
    y0, y1 = _date.fromordinal(x0).year, _date.fromordinal(x1).year
    for yr in range(y0, y1 + 1):
        xo = _date(yr, 1, 1).toordinal()
        if x0 + 25 < xo < x1 - 25:
            px = X(xo)
            out.append(
                f'<line x1="{px:.1f}" y1="{top_y:.1f}" x2="{px:.1f}" y2="{h - PAD["b"]}" '
                'stroke="#f1f5f9" stroke-width="1"/>'
            )
            out.append(
                f'<text x="{px:.1f}" y="{h - 6}" font-size="{fs}" '
                f'fill="#94a3b8" text-anchor="middle">{yr}</text>'
            )
    return out


def multiline_chart(
    series_map: dict[str, list[tuple[str, float]]],
    title: str,
    out_path: Path,
    *,
    colors: tuple[str, ...] = ("#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed", "#0891b2"),
    shade: tuple[str, str, str] | None = None,
    unit: str = "",
    zero_line: bool = False,
    w: int = W,
    h: int = H,
) -> Path | None:
    """多序列月度折线图，带年份网格、缺期虚线桥接与右端防重叠标注。"""
    clean = {
        lbl: sorted((d, float(v)) for d, v in pts if v is not None)
        for lbl, pts in series_map.items()
    }
    clean = {k: v for k, v in clean.items() if len(v) >= 2}
    if not clean:
        return None

    all_p = [p for pts in clean.values() for p in pts]
    xs = [_dord(d) for d, _ in all_p]
    ys = [v for _, v in all_p]
    if zero_line:
        ys.append(0.0)
    x0, x1 = min(xs), max(xs)
    if x1 == x0:
        x1 = x0 + 30
    ylo, yhi = min(ys), max(ys)
    if yhi == ylo:
        yhi = ylo + 1.0
    pad_y = (yhi - ylo) * 0.08
    has_neg = min(ys) < 0.0
    ylo = (ylo - pad_y) if has_neg else max(0.0, ylo - pad_y)
    yhi = yhi + pad_y
    l_pad = 48
    t_pad = 44 if len(clean) > 1 else 32
    r_pad = PAD["r"]

    def X(xo: float) -> float:
        return l_pad + (xo - x0) / (x1 - x0) * (w - l_pad - r_pad)

    def Y(yv: float) -> float:
        return t_pad + (yhi - yv) / (yhi - ylo) * (h - t_pad - PAD["b"])

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        f'<text x="{PAD["l"]}" y="18" font-size="13.5" font-weight="bold" '
        f'fill="#0f172a">{_html.escape(title)}</text>',
    ]

    # 阴影高亮区（如近 12 月环比矩阵窗）
    if shade:
        sf, st, sl = shade
        xa, xb = max(X(_dord(sf)), l_pad), min(X(_dord(st)), w - r_pad)
        if xb > xa:
            parts.append(
                f'<rect x="{xa:.1f}" y="{t_pad}" width="{xb - xa:.1f}" '
                f'height="{h - t_pad - PAD["b"]}" fill="rgba(37,99,235,0.06)"/>'
            )
            parts.append(
                f'<line x1="{xa:.1f}" y1="{t_pad}" x2="{xa:.1f}" y2="{h - PAD["b"]}" '
                'stroke="#93c5fd" stroke-width="1" stroke-dasharray="4,3"/>'
            )
            if sl:
                parts.append(
                    f'<text x="{xa - 4:.1f}" y="{t_pad + 12}" font-size="10.5" '
                    f'fill="#2563eb" text-anchor="end">{_html.escape(sl)}</text>'
                )

    # Y 轴网格（刻度放左侧，右侧专留给各序列最新值标注，杜绝文字碰撞）
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3.0
        gy = Y(yv)
        parts.append(
            f'<line x1="{l_pad}" y1="{gy:.1f}" x2="{w - r_pad}" y2="{gy:.1f}" '
            'stroke="#e2e8f0" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{l_pad - 5}" y="{gy + 3.5:.1f}" font-size="10" '
            f'fill="#64748b" text-anchor="end">{_html.escape(_fmt_num(yv))}</text>'
        )
    if zero_line and ylo < 0 < yhi:
        zy = Y(0.0)
        parts.append(
            f'<line x1="{l_pad}" y1="{zy:.1f}" x2="{w - r_pad}" y2="{zy:.1f}" '
            'stroke="#64748b" stroke-width="1" stroke-dasharray="3,2"/>'
        )

    # X 轴年份刻度与首尾日期
    parts.extend(_x_year_ticks(x0, x1, t_pad, X, h=h))
    first_d = min(d for d, _ in all_p)[:7]
    last_d = max(d for d, _ in all_p)[:7]
    parts.append(
        f'<text x="{X(x0):.1f}" y="{h - 6}" font-size="10.5" fill="#64748b" text-anchor="start">{first_d}</text>'
    )
    parts.append(
        f'<text x="{X(x1):.1f}" y="{h - 6}" font-size="10.5" fill="#64748b" text-anchor="end">{last_d}</text>'
    )

    # 折线与图例
    lx = float(PAD["l"])
    ends = []
    for idx, (lbl, pts) in enumerate(clean.items()):
        col = colors[idx % len(colors)]
        segs, bridges = _split_segments(pts)
        for seg in segs:
            if len(seg) >= 2:
                d_str = " ".join(f"{X(_dord(d)):.1f},{Y(v):.1f}" for d, v in seg)
                parts.append(
                    f'<polyline points="{d_str}" fill="none" stroke="{col}" stroke-width="1.6"/>'
                )
        for a, b in bridges:
            parts.append(
                f'<line x1="{X(_dord(a[0])):.1f}" y1="{Y(a[1]):.1f}" '
                f'x2="{X(_dord(b[0])):.1f}" y2="{Y(b[1]):.1f}" '
                f'stroke="{col}" stroke-width="1" stroke-dasharray="3,3" opacity="0.55"/>'
            )
        ld, lv = pts[-1]
        ex, ey = X(_dord(ld)), Y(lv)
        parts.append(f'<circle cx="{ex:.1f}" cy="{ey:.1f}" r="2.8" fill="{col}"/>')
        end_txt = f"{lbl} {_fmt_num(lv)}{unit}" if len(clean) > 1 else f"{_fmt_num(lv)}{unit} ({ld[:7]})"
        ends.append((ey, ex, end_txt, col))
        if len(clean) > 1:
            parts.append(f'<rect x="{lx:.1f}" y="27" width="10" height="4" fill="{col}" rx="1"/>')
            parts.append(
                f'<text x="{lx + 14:.1f}" y="33" font-size="11" fill="#334155">{_html.escape(lbl)}</text>'
            )
            lx += 14 + _text_w(lbl, 11.0) + 14

    # 右端标注纵向防重叠（仅画于右侧空白区）
    ends.sort(key=lambda e: e[0])
    last_y = t_pad + 6.0
    max_y = h - PAD["b"] - 4.0
    for ey, ex, txt, col in ends:
        by = max(ey + 3.5, last_y)
        if by > max_y:
            by = max_y
        last_y = by + 13.0
        parts.append(
            f'<text x="{w - r_pad + 6:.1f}" y="{by:.1f}" font-size="10.5" '
            f'font-weight="600" fill="{col}">{_html.escape(txt)}</text>'
        )

    return _write_svg(parts, out_path)


def vp_dual_axis_chart(
    pts: list[tuple[str, float, float]],
    title: str,
    qty_label: str,
    price_label: str,
    out_path: Path,
    *,
    w: int = W,
    h: int = 232,
) -> Path | None:
    """重点商品量价双轴全史图：左轴蓝柱=月度实物量，右轴红线=隐含单价。

    pts: [(month, qty_disp, price_disp), ...] 按月升序。
    """
    valid = sorted((m, float(q), float(p)) for m, q, p in pts if q is not None and p is not None and q > 0 and p > 0)
    if len(valid) < 4:
        return None

    l_pad, r_pad, t_pad, b_pad = 54, 62, 42, 24
    xs = [_dord(m) for m, _, _ in valid]
    qs = [q for _, q, _ in valid]
    ps = [p for _, _, p in valid]
    x0, x1 = min(xs), max(xs)
    if x1 == x0:
        x1 = x0 + 30

    q_lo = 0.0
    q_hi = max(qs) * 1.12 or 1.0
    p_lo, p_hi = min(ps), max(ps)
    if p_hi == p_lo:
        p_hi = p_lo + 1.0
    p_pad = (p_hi - p_lo) * 0.10
    p_lo, p_hi = max(0.0, p_lo - p_pad), p_hi + p_pad

    plot_w = w - l_pad - r_pad
    plot_h = h - t_pad - b_pad

    def X(xo: float) -> float:
        return l_pad + (xo - x0) / (x1 - x0) * plot_w

    def YQ(qv: float) -> float:
        return t_pad + (q_hi - qv) / (q_hi - q_lo) * plot_h

    def YP(pv: float) -> float:
        return t_pad + (p_hi - pv) / (p_hi - p_lo) * plot_h

    lm, lq, lp = valid[-1]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        f'<text x="12" y="18" font-size="13.5" font-weight="bold" fill="#0f172a">{_html.escape(title)}</text>',
        # 图例 + 最新读数
        '<rect x="12" y="26" width="10" height="8" fill="#93c5fd" stroke="#3b82f6" stroke-width="0.8" rx="1"/>',
        f'<text x="26" y="34" font-size="11" fill="#1d4ed8">'
        f'{_html.escape(qty_label)}(左轴) 最新 {_html.escape(_fmt_num(lq))}</text>',
        '<line x1="255" y1="30" x2="270" y2="30" stroke="#dc2626" stroke-width="2"/>',
        f'<text x="275" y="34" font-size="11" fill="#b91c1c" font-weight="600">'
        f'{_html.escape(price_label)}(右轴) 最新 {_html.escape(_fmt_num(lp))} ({_html.escape(lm)})</text>',
    ]

    # 水平网格 + 左/右轴刻度
    for i in range(4):
        frac = i / 3.0
        gy = t_pad + plot_h * (1.0 - frac)
        qv = q_lo + (q_hi - q_lo) * frac
        pv = p_lo + (p_hi - p_lo) * frac
        parts.append(
            f'<line x1="{l_pad}" y1="{gy:.1f}" x2="{w - r_pad}" y2="{gy:.1f}" '
            'stroke="#e2e8f0" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{l_pad - 5}" y="{gy + 3.5:.1f}" font-size="10" fill="#2563eb" '
            f'text-anchor="end">{_html.escape(_fmt_num(qv))}</text>'
        )
        parts.append(
            f'<text x="{w - r_pad + 5}" y="{gy + 3.5:.1f}" font-size="10" fill="#dc2626" '
            f'text-anchor="start">{_html.escape(_fmt_num(pv))}</text>'
        )

    # 年份竖线与首尾日期
    parts.extend(_x_year_ticks(x0, x1, t_pad, X, h=h, fs=10.5))
    parts.append(f'<text x="{l_pad}" y="{h - 6}" font-size="10" fill="#64748b">{valid[0][0]}</text>')
    parts.append(
        f'<text x="{w - r_pad}" y="{h - 6}" font-size="10" fill="#64748b" text-anchor="end">{lm}</text>'
    )

    # 左轴实物量柱状图（自动适配柱宽，最新月加深）
    bw = max(2.2, min(7.0, plot_w / max(len(valid), 12) * 0.65))
    base_y = t_pad + plot_h
    for i, (m, q, _p) in enumerate(valid):
        cx = X(_dord(m))
        ty = YQ(q)
        bh = max(1.0, base_y - ty)
        fill = "#2563eb" if i == len(valid) - 1 else "#bfdbfe"
        stroke = "#1d4ed8" if i == len(valid) - 1 else "#93c5fd"
        parts.append(
            f'<rect x="{cx - bw / 2:.1f}" y="{ty:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="0.5"/>'
        )

    # 右轴隐含单价折线（按缺期切分，缺期虚线桥接）
    p_pts = [(m, p) for m, _, p in valid]
    segs, bridges = _split_segments(p_pts)
    for seg in segs:
        if len(seg) >= 2:
            d_str = " ".join(f"{X(_dord(m)):.1f},{YP(p):.1f}" for m, p in seg)
            parts.append(f'<polyline points="{d_str}" fill="none" stroke="#dc2626" stroke-width="1.8"/>')
    for a, b in bridges:
        parts.append(
            f'<line x1="{X(_dord(a[0])):.1f}" y1="{YP(a[1]):.1f}" '
            f'x2="{X(_dord(b[0])):.1f}" y2="{YP(b[1]):.1f}" '
            'stroke="#dc2626" stroke-width="1.1" stroke-dasharray="3,3" opacity="0.6"/>'
        )
    lx, ly = X(_dord(lm)), YP(lp)
    parts.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.2" fill="#dc2626" stroke="#fff" stroke-width="1"/>')

    return _write_svg(parts, out_path)
