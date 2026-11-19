"""纯标准库 SVG 图表生成器(零第三方依赖,GitHub/浏览器直接渲染)。

输出到 reality_console/charts/*.svg(2026-11-12 用户裁决产物归一:乌债图
随控制台自有图同目录,reports/ 周报时代目录整体退役);现仅生成§七 引用的
乌债日频图两张 ukr_bond_{full,6m}.svg(2026-11-11 用户裁决"仅保留日频",
周频 EAVEX 两张停生成;沿革:11-10 单张 3 月窗→周频全史+近窗一对→周+日
四张→今仅日频两张;命名=节区码 ukr(§七)+主体+变体,-d 日频后缀随周频
退役一并去除);line_chart/_query 等基础件保留——控制台自身 _fig 仍在用。
"""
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
    """右端/最新点日期标签:日度去年份(2026-10-16→10-16,年份由左端锚点与
    年/月刻度提供);月度序列保留 YYYY-MM(跨多年,去年份会歧义)。
    左端首日期始终带年份(见 line_chart),作整窗的时间锚。"""
    return d[5:10] if len(d) > 7 else d


def _ma(values, window):
    out = []
    for i in range(len(values)):
        lo = max(0, i - window + 1)
        seg = values[lo:i + 1]
        out.append(sum(seg) / len(seg))
    return out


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

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
        f'<text x="{PAD["l"]}" y="17" font-size="13" font-weight="bold" '
        f'fill="#111">{html.escape(title)}</text>',
    ]
    # 网格与 y 轴刻度
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3
        gy = Y(yv)
        parts.append(f'<line x1="{PAD["l"]}" y1="{gy:.1f}" '
                     f'x2="{W - PAD["r"]}" y2="{gy:.1f}" '
                     f'stroke="#e5e7eb" stroke-width="1"/>')
        parts.append(f'<text x="{W - PAD["r"] + 6}" y="{gy + 4:.1f}" '
                     f'font-size="10" fill="#6b7280">{_fmt(yv)}</text>')
    # x 轴首末日期
    # 左端带完整日期(年份锚点),右端去年份
    for xv, lab in [(x0, pts[0][0][:10]), (x1, _short_date(pts[-1][0]))]:
        anchor = "start" if xv == x0 else "end"
        parts.append(f'<text x="{X(xv):.1f}" y="{H - 6}" font-size="10" '
                     f'fill="#6b7280" '
                     f'text-anchor="{anchor}">{lab}</text>')
    # 中间时间刻度:长区间标年份(竖网格+年),短区间(<450 天,如近月放大图)
    # 标月份;太靠近首末日期标签的刻度自动避让
    span_days = x1 - x0
    lo_px, hi_px = PAD["l"] + 40, W - PAD["r"] - 40
    ticks = []
    if span_days >= 450:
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
                lab = f"{cur.year}-%02d" % cur.month if cur.month == 1 \
                    else f"{cur.month:02d}"
                ticks.append((xo, lab))
            cur = _date(cur.year + (cur.month == 12),
                        1 if cur.month == 12 else cur.month + 1, 1)
    for xo, lab in ticks:
        px = X(xo)
        if not lo_px < px < hi_px:
            continue
        parts.append(f'<line x1="{px:.1f}" y1="{PAD["t"]}" '
                     f'x2="{px:.1f}" y2="{H - PAD["b"]}" '
                     f'stroke="#f3f4f6" stroke-width="1"/>')
        parts.append(f'<text x="{px:.1f}" y="{H - 6}" font-size="10" '
                     f'fill="#9ca3af" text-anchor="middle">{lab}</text>')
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
    parts.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path


def _text_w(s, fs):
    """粗略文本宽度(CJK≈1em,其余≈0.55em)——仅用于行内图例排位,不苛求精确。"""
    return sum(fs * (1.0 if ord(c) > 0x2E80 else 0.55) for c in s)


def dual_line_chart(sa, sb, labels, title, note, out_path, unit="", dots=True):
    """双序列对比折线(成对判读:乌债 2029/2035 期限结构)。

    周频稀疏源默认逐点圆点(dots=True)让采样节奏自明(每周一点位,
    不是日频连续行情),不画均线——十几个点的窗口里均线会伪造连续性;
    日频源(~550 点)传 dots=False,圆点密度成噪声带改为纯折线。
    头部两行:主标题 + 源注/图例行(单行会与长标题重叠,2026-11-02 判例)。
    """
    pa = sorted((d, v) for d, v in sa if v is not None)
    pb = sorted((d, v) for d, v in sb if v is not None)
    if len(pa) < 2 or len(pb) < 2:
        return None
    xs = [_date.fromisoformat(d[:10]).toordinal() for d, _ in pa + pb]
    ys = [v for _, v in pa + pb]
    x0, x1 = min(xs), max(xs)
    ylo, yhi = min(ys), max(ys)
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
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
        f'<text x="{PAD["l"]}" y="17" font-size="13" font-weight="bold" '
        f'fill="#111">{html.escape(title)}</text>',
        f'<text x="{PAD["l"]}" y="32" font-size="10" fill="#6b7280">'
        f'{html.escape(note)}</text>',
    ]
    # 图例:源注同一行、其右侧依次排开(与主标题分行,避免重叠)
    xcur = PAD["l"] + _text_w(note, 10) + 22
    for lab, col in zip(labels, cols):
        parts.append(f'<circle cx="{xcur:.0f}" cy="28.5" r="4" fill="{col}"/>'
                     f'<text x="{xcur + 8:.0f}" y="32" font-size="11" '
                     f'fill="#374151">{html.escape(lab)}</text>')
        xcur += 8 + _text_w(lab, 11) + 24
    # 网格与 y 轴刻度
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3
        gy = Y(yv)
        parts.append(f'<line x1="{PAD["l"]}" y1="{gy:.1f}" '
                     f'x2="{W - PAD["r"]}" y2="{gy:.1f}" '
                     f'stroke="#e5e7eb" stroke-width="1"/>')
        parts.append(f'<text x="{W - PAD["r"] + 6}" y="{gy + 4:.1f}" '
                     f'font-size="10" fill="#6b7280">{_fmt(yv)}</text>')
    # x 轴首末日期(左端带年份锚点)
    all_pts = sorted(pa + pb)
    for xv, lab in [(x0, all_pts[0][0][:10]),
                    (x1, _short_date(all_pts[-1][0]))]:
        anchor = "start" if xv == x0 else "end"
        parts.append(f'<text x="{X(xv):.1f}" y="{H - 6}" font-size="10" '
                     f'fill="#6b7280" '
                     f'text-anchor="{anchor}">{lab}</text>')
    # 月刻度(近月窗口 span<450 天)
    lo_px, hi_px = PAD["l"] + 40, W - PAD["r"] - 40
    cur = _date.fromordinal(x0).replace(day=1)
    while cur.toordinal() < x1:
        xo = cur.toordinal()
        if xo > x0:
            lab = (f"{cur.year}-%02d" % cur.month if cur.month == 1
                   else f"{cur.month:02d}")
            px = X(xo)
            if lo_px < px < hi_px:
                parts.append(f'<line x1="{px:.1f}" y1="{t0}" '
                             f'x2="{px:.1f}" y2="{H - PAD["b"]}" '
                             f'stroke="#f3f4f6" stroke-width="1"/>')
                parts.append(f'<text x="{px:.1f}" y="{H - 6}" font-size="10" '
                             f'fill="#9ca3af" '
                             f'text-anchor="middle">{lab}</text>')
        cur = _date(cur.year + (cur.month == 12),
                    1 if cur.month == 12 else cur.month + 1, 1)
    # 双线 + 逐点圆点(周频节奏可见;日频 dots=False)
    for pts, col in ((pa, cols[0]), (pb, cols[1])):
        path = " ".join(f"{X(_date.fromisoformat(d[:10]).toordinal()):.1f},"
                        f"{Y(v):.1f}" for d, v in pts)
        parts.append(f'<polyline points="{path}" fill="none" stroke="{col}" '
                     f'stroke-width="1.6"/>')
        if dots:
            for d, v in pts:
                parts.append(f'<circle cx="{X(_date.fromisoformat(d[:10]).toordinal()):.1f}" '
                             f'cy="{Y(v):.1f}" r="2.2" fill="{col}"/>')
    # 最新点标注(两标签过近时下移避让)
    marks = []
    for pts, col in ((pa, cols[0]), (pb, cols[1])):
        d, v = pts[-1]
        marks.append([X(_date.fromisoformat(d[:10]).toordinal()), Y(v), col,
                      f"{v:.1f}{html.escape(unit)} ({_short_date(d)})"])
    if abs(marks[0][1] - marks[1][1]) < 13:
        marks[1 if marks[0][1] < marks[1][1] else 0][1] += 15
    for mx_, my_, col, txt in marks:
        parts.append(f'<circle cx="{mx_:.1f}" cy="{my_:.1f}" r="3" fill="{col}"/>')
        parts.append(f'<text x="{mx_ + 6:.1f}" y="{my_ - 6:.1f}" font-size="11" '
                     f'fill="{col}" font-weight="bold">{txt}</text>')
    parts.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path


def _query(conn, sql, params=()):
    return [(r[0], r[1]) for r in conn.execute(sql, params).fetchall()]


def generate(conn, cfg):
    """刷新控制台§七 所需的乌债日频双线图两张(reality_console/charts/)。

    日频两张=Markets Insider 交易所日收盘(ukr_bond_{full,6m}.svg,
    纯折线,D 后缀序列,2024-09 上市起)——2026-11-11 用户裁决"仅保留日频":
    周频 EAVEX 两张(bond_ukr-full/6m.svg,2026-11-10 曾裁决周与日并留)
    随之退役出页面并停止生成,EAVEX 周报采集保留为 YTM 档案(展示零消费,
    详 docs 模块七)。日频腿未跑/未配时静默跳过(不报错)。
    沿革:2026-11-10 早前同日裁决改单张 3 月窗为周频全史+近窗一对;
    2026-11-02 瘦身(原 64 张图表族随周报引擎退役,git 可考);
    2026-11-12 产物归一迁出 reports/ 并去 -d 后缀。
    """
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
