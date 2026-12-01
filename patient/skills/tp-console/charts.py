"""纯标准库 SVG 图表生成器，输出至 reality_console/charts/*.svg。"""
import html
from datetime import date as _date, timedelta as _td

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
    """格式化右端最新点日期标签：日度省略年份（YYYY-MM-DD → MM-DD），月度保留 YYYY-MM。"""
    return d[5:10] if len(d) > 7 else d


def _ma(values, window):
    out = []
    for i in range(len(values)):
        lo = max(0, i - window + 1)
        seg = values[lo:i + 1]
        out.append(sum(seg) / len(seg))
    return out


def _svg_head(title):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
        f'<text x="{PAD["l"]}" y="17" font-size="13" font-weight="bold" '
        f'fill="#111">{html.escape(title)}</text>',
    ]


def _y_grid(ylo, yhi, Y):
    out = []
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3
        gy = Y(yv)
        out.append(f'<line x1="{PAD["l"]}" y1="{gy:.1f}" '
                   f'x2="{W - PAD["r"]}" y2="{gy:.1f}" '
                   f'stroke="#e5e7eb" stroke-width="1"/>')
        out.append(f'<text x="{W - PAD["r"] + 6}" y="{gy + 4:.1f}" '
                   f'font-size="10" fill="#6b7280">{_fmt(yv)}</text>')
    return out


def _x_endpoints(x0, x1, first_date, last_date, X):
    out = []
    for xv, lab in [(x0, first_date[:10]), (x1, _short_date(last_date))]:
        anchor = "start" if xv == x0 else "end"
        out.append(f'<text x="{X(xv):.1f}" y="{H - 6}" font-size="10" '
                   f'fill="#6b7280" text-anchor="{anchor}">{lab}</text>')
    return out


def _x_ticks(x0, x1, top_y, X, allow_years=True):
    lo_px, hi_px = PAD["l"] + 40, W - PAD["r"] - 40
    ticks = []
    if allow_years and (x1 - x0) >= 450:
        y0, y1 = _date.fromordinal(x0).year, _date.fromordinal(x1).year
        for yr in range(y0, y1 + 1):
            xo = _date(yr, 1, 1).toordinal()
            if x0 < xo < x1:
                ticks.append((xo, str(yr)))
    else:
        cur = _date.fromordinal(x0).replace(day=1)
        while cur.toordinal() < x1:
            xo = cur.toordinal()
            if xo > x0:
                lab = (f"{cur.year}-%02d" % cur.month if cur.month == 1
                       else f"{cur.month:02d}")
                ticks.append((xo, lab))
            cur = _date(cur.year + (cur.month == 12),
                        1 if cur.month == 12 else cur.month + 1, 1)
    out = []
    for xo, lab in ticks:
        px = X(xo)
        if not lo_px < px < hi_px:
            continue
        out.append(f'<line x1="{px:.1f}" y1="{top_y}" '
                   f'x2="{px:.1f}" y2="{H - PAD["b"]}" '
                   f'stroke="#f3f4f6" stroke-width="1"/>')
        out.append(f'<text x="{px:.1f}" y="{H - 6}" font-size="10" '
                   f'fill="#9ca3af" text-anchor="middle">{lab}</text>')
    return out


def _write_svg(parts, out_path):
    parts.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path


def line_chart(series, title, out_path, ma_window=7, unit=""):
    """series: [(date_str, value)] 任意顺序;生成折线+均线 SVG。"""
    pts = sorted((d, v) for d, v in series if v is not None)
    if len(pts) < 2:
        return None
    xs = [_date.fromisoformat(d[:10] if len(d) > 7 else f"{d}-01").toordinal()
          for d, _ in pts]
    ys = [v for _, v in pts]
    ma = _ma(ys, ma_window)

    x0, x1 = min(xs), max(xs)
    if x1 == x0:
        x1 = x0 + 1
    ylo, yhi = min(min(ys), min(ma)), max(max(ys), max(ma))
    if yhi == ylo:
        yhi = ylo + 1
    pad = (yhi - ylo) * 0.06
    ylo, yhi = ylo - pad, yhi + pad

    def X(x):
        return PAD["l"] + (x - x0) / (x1 - x0) * (W - PAD["l"] - PAD["r"])

    def Y(y):
        return PAD["t"] + (yhi - y) / (yhi - ylo) * (H - PAD["t"] - PAD["b"])

    path = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in zip(xs, ys))
    ma_path = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in zip(xs, ma))

    parts = _svg_head(title)
    parts.extend(_y_grid(ylo, yhi, Y))
    # x 轴首末日期:左端带完整日期(年份锚点),右端去年份
    parts.extend(_x_endpoints(x0, x1, pts[0][0], pts[-1][0], X))
    # 中间时间刻度:长区间标年份,短区间(<450 天)标月份
    parts.extend(_x_ticks(x0, x1, PAD["t"], X, allow_years=True))
    # 主线 + 均线
    parts.append(f'<polyline points="{path}" fill="none" stroke="#93c5fd" '
                 f'stroke-width="1"/>')
    parts.append(f'<polyline points="{ma_path}" fill="none" stroke="#2563eb" '
                 f'stroke-width="1.6"/>')
    # 最新点标注
    lx, ly = X(xs[-1]), Y(ys[-1])
    parts.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3" fill="#dc2626"/>')
    parts.append(f'<text x="{lx + 6:.1f}" y="{ly - 6:.1f}" font-size="11" '
                 f'fill="#dc2626" font-weight="bold">'
                 f'{_fmt(ys[-1])}{html.escape(unit)} ({_short_date(pts[-1][0])})'
                 f'</text>')
    return _write_svg(parts, out_path)


def _text_w(s, fs):
    """粗略文本宽度(CJK≈1em,其余≈0.55em)——仅用于行内图例排位,不苛求精确。"""
    return sum(fs * (1.0 if ord(c) > 0x2E80 else 0.55) for c in s)


def dual_line_chart(sa, sb, labels, title, note, out_path, unit="", dots=True):
    """双序列对比折线图（主标题与源注/图例分行排布，dots 控制是否绘制逐点圆点）。"""
    pa = [(d, _date.fromisoformat(d[:10]).toordinal(), v)
          for d, v in sorted((d, v) for d, v in sa if v is not None)]
    pb = [(d, _date.fromisoformat(d[:10]).toordinal(), v)
          for d, v in sorted((d, v) for d, v in sb if v is not None)]
    if len(pa) < 2 or len(pb) < 2:
        return None
    all_pts = pa + pb
    x0 = min(x for _, x, _ in all_pts)
    x1 = max(x for _, x, _ in all_pts)
    if x1 == x0:
        x1 = x0 + 1
    ylo = min(v for _, _, v in all_pts)
    yhi = max(v for _, _, v in all_pts)
    if yhi == ylo:
        yhi = ylo + 1
    pad = (yhi - ylo) * 0.06
    ylo, yhi = ylo - pad, yhi + pad
    t0 = 46  # 顶部留白=两行头部(主标题 17 + 源注/图例 32),绘图区自 t0 起

    def X(x):
        return PAD["l"] + (x - x0) / (x1 - x0) * (W - PAD["l"] - PAD["r"])

    def Y(y):
        return t0 + (yhi - y) / (yhi - ylo) * (H - t0 - PAD["b"])

    cols = ("#2563eb", "#7c3aed")
    parts = _svg_head(title)
    parts.append(f'<text x="{PAD["l"]}" y="32" font-size="10" fill="#6b7280">'
                 f'{html.escape(note)}</text>')
    # 图例:源注同一行、其右侧依次排开(与主标题分行,避免重叠)
    xcur = PAD["l"] + _text_w(note, 10) + 22
    for lab, col in zip(labels, cols):
        parts.append(f'<circle cx="{xcur:.0f}" cy="28.5" r="4" fill="{col}"/>'
                     f'<text x="{xcur + 8:.0f}" y="32" font-size="11" '
                     f'fill="#374151">{html.escape(lab)}</text>')
        xcur += 8 + _text_w(lab, 11) + 24
    parts.extend(_y_grid(ylo, yhi, Y))
    # x 轴首末日期(左端带年份锚点)
    first_d = min(pa[0][0], pb[0][0])
    last_d = max(pa[-1][0], pb[-1][0])
    parts.extend(_x_endpoints(x0, x1, first_d, last_d, X))
    # 月刻度
    parts.extend(_x_ticks(x0, x1, t0, X, allow_years=False))
    # 双线 + 逐点圆点(周频节奏可见;日频 dots=False)
    for pts, col in ((pa, cols[0]), (pb, cols[1])):
        path = " ".join(f"{X(xo):.1f},{Y(v):.1f}" for _, xo, v in pts)
        parts.append(f'<polyline points="{path}" fill="none" stroke="{col}" '
                     f'stroke-width="1.6"/>')
        if dots:
            for _, xo, v in pts:
                parts.append(f'<circle cx="{X(xo):.1f}" '
                             f'cy="{Y(v):.1f}" r="2.2" fill="{col}"/>')
    # 最新点标注(两标签过近时下移避让)
    marks = []
    for pts, col in ((pa, cols[0]), (pb, cols[1])):
        d, xo, v = pts[-1]
        marks.append([X(xo), Y(v), col,
                      f"{v:.1f}{html.escape(unit)} ({_short_date(d)})"])
    if abs(marks[0][1] - marks[1][1]) < 13:
        marks[1 if marks[0][1] < marks[1][1] else 0][1] += 15
    for mx_, my_, col, txt in marks:
        parts.append(f'<circle cx="{mx_:.1f}" cy="{my_:.1f}" r="3" fill="{col}"/>')
        parts.append(f'<text x="{mx_ + 6:.1f}" y="{my_ - 6:.1f}" font-size="11" '
                     f'fill="{col}" font-weight="bold">{txt}</text>')
    return _write_svg(parts, out_path)


def _query(conn, sql, params=()):
    return [(r[0], r[1]) for r in conn.execute(sql, params).fetchall()]


def generate(conn, cfg):
    """生成控制台 §七 乌主权债日频双线图（ukr_bond_full.svg / ukr_bond_6m.svg）。"""
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    mx = conn.execute("SELECT MAX(date) FROM bond_daily").fetchone()
    if not (mx and mx[0]):
        return None
    latest = _date.fromisoformat(mx[0][:10])
    cut = (latest - _td(days=183)).isoformat()
    labels = ("2029 动量闸", "2035 长端弹性")
    duo_d = {sid: _query(conn, "SELECT date, price FROM bond_daily "
                               "WHERE series_id=? AND price IS NOT NULL "
                               "ORDER BY date", (sid,))
             for sid in ("UKRBOND_2029D", "UKRBOND_2035D")}
    if not any(pts for pts in duo_d.values()):
        return None
    note_d = "交易所日收盘"
    out = dual_line_chart(
        duo_d["UKRBOND_2029D"], duo_d["UKRBOND_2035D"], labels,
        "乌主权债·日频全史:2029 vs 2035(美分/美元面值)",
        note_d, CHARTS_DIR / "ukr_bond_full.svg", unit="¢", dots=False)
    dual_line_chart(
        [p for p in duo_d["UKRBOND_2029D"] if p[0] >= cut],
        [p for p in duo_d["UKRBOND_2035D"] if p[0] >= cut], labels,
        "乌主权债·日频近6月:2029 vs 2035(美分/美元面值)",
        note_d, CHARTS_DIR / "ukr_bond_6m.svg", unit="¢", dots=False)
    return out
