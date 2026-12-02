"""纯标准库 SVG 图表生成器(零第三方依赖)。

在用图型两款(控制台 §六 韩/台/越使用):
- line_chart:单序列折线+可选均线,缺口断线,右端值标注;
- tenday_lines_chart:多序列时间比例折线(暂/确双线、月度单线通用),
  支持底纹带/末端期次标注/图例按 CJK 实宽推进/右轴刻度纵向避让。
模块级细节与判例以本文件各函数 docstring 为准。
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
    """标签渲染宽度估算:CJK 全角 ~1em,拉丁/数字 ~0.62em(图例间距用;
    2026-11-13 判例:旧 7.2px/字符按拉丁估宽,中文标签被低估 ~30%
    导致图例互相重叠)。"""
    return fs * sum(1.0 if ord(c) > 0x2E80 else 0.62 for c in label)


def _edge_label(d):
    """轴左缘日期标签:1 日起只标年-月(与月份刻度"1 月带年份"同款;
    2026-11-25 用户裁决〇节左缘统一 2019-01),其余日度标全日期,
    月度串(YYYY-MM)原样。"""
    if len(d) <= 7:
        return d
    return d[:7] if d[8:10] == "01" else d[:10]


def _numw(lab, fs=12.5):
    """数字类轴标签实宽(Helvetica 数字 0.556em、连字符 0.333em;其余
    拉丁同 _tw)。缘标签与刻度的互斥判定用实宽——_tw 是图例间距的宽估
    (数字 0.62em),拿来排他会多让掉并未相撞的刻度(2026-11-25 判例:
    kr_ksm 左缘 2018-12-31 与 2020 实际留白 7px 却被让掉)。"""
    return fs * sum(0.556 if c.isdigit() else 0.333 if c == "-" else 0.62
                    for c in lab)


def _ma(values, window):
    out = []
    for i in range(len(values)):
        lo = max(0, i - window + 1)
        seg = values[lo:i + 1]
        out.append(sum(seg) / len(seg))
    return out


def _gap_segments(pts, gap_days=None):
    """按缺口切段:相邻两点日历间隔 > gap_days 即断开(gap_days=None=整条
    一段)。散点史(航交所页面的 Wayback 快照周度,一年仅 1~19 张)不得用
    直线连过数月空白——那等于凭空插值(2026-11-25)。"""
    if not gap_days or len(pts) < 2:
        return [pts]
    out, seg, prev = [], [], None
    for d, v in pts:
        if prev is not None and _dord(d) - prev > gap_days:
            out.append(seg)
            seg = []
        seg.append((d, v))
        prev = _dord(d)
    out.append(seg)
    return out
def _dord(d):
    """日期串→ordinal:日度 YYYY-MM-DD;月度 YYYY-MM 补 15 日;
    年度 YYYY(Comtrade 年度表)补 1 月 1 日。"""
    if len(d) == 4:
        return _date.fromisoformat(f"{d}-01-01").toordinal()
    return _date.fromisoformat(
        d[:10] if len(d) > 7 else f"{d}-15").toordinal()


def _padr(w):
    """右轴标签留白:窄图(半宽设计稿)缩到 56,宽图 100。"""
    return 100 if w >= 700 else 56


def _time_ticks(parts, X, x0, x1, w, R, h, edge_l=None, edge_r=None,
                y_top=None, y_bot=None):
    """时间轴刻度(2026-11-08 用户需求补横坐标):跨度长→年份竖线+
    年标签;跨度短且标签摆得下(≥40px/格)→月份刻度(1 月带年份)。
    与 line_chart 原内联逻辑同源,供三个旬度图型共用。
    edge_l/edge_r=左右缘日期标签的右端/左端像素,刻度标签盒不得越过
    (调用方按标签实宽 _numw 传入;2026-11-25 判例:旧版固定让 38px,
    左缘全日期 10 字符仍撞首个年份)。年标签间距 <44px 时按 1/2/5/10
    年抽稀并对齐倍数年(同日判例:全史图 BDI 1988 起逐年全画,17px
    间距两两互压,单图 37 处)。"""
    span_days = x1 - x0
    n_months = span_days / 30.4
    plot_w = w - PAD["l"] - R
    lo_b = PAD["l"] if edge_l is None else edge_l
    hi_b = w - R if edge_r is None else edge_r
    yt = PAD["t"] if y_top is None else y_top
    yb = (h - PAD["b"]) if y_bot is None else y_bot
    ticks = []
    if n_months > plot_w / 40:  # 年份刻度
        y0, y1 = _date.fromordinal(x0).year, _date.fromordinal(x1).year
        step = next(s for s in (1, 2, 5, 10, 20)
                    if plot_w * 365.25 * s / span_days >= 44)
        for yr in range(y0, y1 + 1):
            if yr % step:
                continue
            xo = _date(yr, 1, 1).toordinal()
            if x0 < xo < x1:
                ticks.append((xo, str(yr)))
    else:  # 月份刻度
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
        px, half = X(xo), _numw(lab) / 2
        if px - half < lo_b or px + half > hi_b:
            continue
        parts.append(f'<line x1="{px:.1f}" y1="{yt}" '
                     f'x2="{px:.1f}" y2="{yb}" '
                     f'stroke="#f3f4f6" stroke-width="1"/>')
        parts.append(f'<text x="{px:.1f}" y="{h - 6}" font-size="12.5" '
                     f'fill="#9ca3af" text-anchor="middle">{lab}</text>')
def line_chart(series, title, out_path, ma_window=7, unit="", w=W, h=H,
               gap_days=None, fmt=None):
    """series: [(date_str, value)] 任意顺序;生成折线+均线 SVG。
    gap_days=N:相邻两点隔 >N 天即断线、均线在缺口处重置(散点史用;
    缺省 None=整条连线,既有调用方输出逐字节不变)。ma_window=0 不画
    均线(散点史上的 7 期均无意义,2026-11-25)。fmt=刻度与末端值的数值
    格式(缺省 _fmt 取整 k;千位量程下改传一位小数版,免得图内两个同标"2k")。"""
    fmt = fmt or _fmt
    pts = sorted((d, v) for d, v in series if v is not None)
    if len(pts) < 2:
        return None
    xs = [_dord(d) for d, _ in pts]
    ys = [v for _, v in pts]
    if ma_window <= 0:
        ma = ys                            # 不画均线(散点史上无意义)
    elif gap_days:
        ma, start = [], 0
        for i in range(len(ys)):
            if i and xs[i] - xs[i - 1] > gap_days:
                start = i
            seg = ys[start:i + 1]
            ma.append(sum(seg[-ma_window:]) / len(seg[-ma_window:]))
    else:
        ma = _ma(ys, ma_window)
    cuts = ([0] + [i for i in range(1, len(pts))
                   if gap_days and xs[i] - xs[i - 1] > gap_days]
            + [len(pts)])

    x0, x1 = min(xs), max(xs)
    ylo, yhi = min(min(ys), min(ma)), max(max(ys), max(ma))
    if yhi == ylo:
        yhi = ylo + 1
    pad = (yhi - ylo) * 0.06
    ylo, yhi = ylo - pad, yhi + pad
    R = _padr(w)

    def X(x):
        return PAD["l"] + (x - x0) / (x1 - x0) * (w - PAD["l"] - R)

    def Y(y):
        return PAD["t"] + (yhi - y) / (yhi - ylo) * (h - PAD["t"] - PAD["b"])

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
        f'<text x="{PAD["l"]}" y="17" font-size="14" font-weight="bold" '
        f'fill="#111">{html.escape(title)}</text>',
    ]
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3
        gy = Y(yv)
        parts.append(f'<line x1="{PAD["l"]}" y1="{gy:.1f}" '
                     f'x2="{w - R}" y2="{gy:.1f}" '
                     f'stroke="#e5e7eb" stroke-width="1"/>')
        parts.append(f'<text x="{w - R + 6}" y="{gy + 4:.1f}" '
                     f'font-size="12.5" fill="#6b7280">{fmt(yv)}</text>')
    _lab0, _lab1 = _edge_label(pts[0][0]), _short_date(pts[-1][0])
    for xv, lab, anchor in ((x0, _lab0, "start"), (x1, _lab1, "end")):
        parts.append(f'<text x="{X(xv):.1f}" y="{h - 6}" font-size="12.5" '
                     f'fill="#6b7280" '
                     f'text-anchor="{anchor}">{lab}</text>')
    _time_ticks(parts, X, x0, x1, w, R, h,
                edge_l=X(x0) + _numw(_lab0) + 6, edge_r=X(x1) - _numw(_lab1) - 6)
    for a, b in zip(cuts, cuts[1:]):      # 缺口处断线(gap_days=None=一段)
        path = " ".join(f"{X(xs[i]):.1f},{Y(ys[i]):.1f}"
                        for i in range(a, b))
        ma_path = " ".join(f"{X(xs[i]):.1f},{Y(ma[i]):.1f}"
                           for i in range(a, b))
        parts.append(f'<polyline points="{path}" fill="none" stroke="#93c5fd" '
                     f'stroke-width="1"/>')
        if ma_window > 0:
            parts.append(f'<polyline points="{ma_path}" fill="none" '
                         f'stroke="#2563eb" stroke-width="1.6"/>')
    lx, ly = X(xs[-1]), Y(ys[-1])
    parts.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3" fill="#dc2626"/>')
    _txt = f'{fmt(ys[-1])}{html.escape(unit)} ({_short_date(pts[-1][0])})'
    _by = ly - 6
    if lx + 6 + _tw(_txt) > w - 4:  # 超出右边界→改置末点左侧避裁切(加白描边防压线)
        _by = max(PAD["t"] + 12, min(h - PAD["b"] - 4, ly - 6))
        parts.append(f'<text x="{lx - 6:.1f}" y="{_by:.1f}" font-size="12.5" '
                     f'fill="#dc2626" font-weight="bold" text-anchor="end" '
                     f'paint-order="stroke" stroke="#fff" stroke-width="3">'
                     f'{_txt}</text>')
    else:
        if lx + 6 + _tw(_txt) > w - R:  # 伸进右轴刻度列→避让刻度值(2026-11-25)
            _by = _dodge(_by, _tick_slots(h), 10, 2.5, PAD["t"] + 10,
                         h - PAD["b"] + 2.5)
        parts.append(f'<text x="{lx + 6:.1f}" y="{_by:.1f}" font-size="12.5" '
                     f'fill="#dc2626" font-weight="bold">'
                     f'{_txt}'
                     f'</text>')
    parts.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path

def _svg_head(title, w, h, indent=0):
    """SVG 头+标题。indent>0=内容整体右移,外框仍取 w(子图左缩进:
    调用方按 w-indent 绘图,末尾补 </g>;2026-11-25 用户裁决"近 6 月
    子图左边往右缩进一点,看得出哪个是子图")。"""
    head = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" font-family="Helvetica,Arial,sans-serif">',
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>',
    ]
    if indent:
        head.append(f'<g transform="translate({indent},0)">')
    return head + [
        f'<text x="{PAD["l"]}" y="17" font-size="14" font-weight="bold" '
        f'fill="#111">{html.escape(title)}</text>',
    ]


def _ygrid(ylo, yhi, fmt=None, w=W, h=H, R=100):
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
                     f'font-size="12.5" fill="#6b7280">'
                     f'{(fmt or _fmt)(yv)}</text>')
    return Y, parts
def _tick_slots(h):
    """右轴四个刻度值的纵向占位(基准线=网格线+4,12.5px 字;几何与
    _ygrid 同源,两侧各留 1.5px 呼吸)——右缘标注与其同列(x=w-R+6),
    纵向避让用。"""
    return [(PAD["t"] + (h - PAD["t"] - PAD["b"]) * i / 3 - 7.5,
             PAD["t"] + (h - PAD["t"] - PAD["b"]) * i / 3 + 8.5)
            for i in range(4)]


def _dodge(b, occ, up, dn, top, bot):
    """标注纵向避让:基准线 b 的标签盒 [b-up, b+dn] 与已占区间 occ 相交
    时,推到最近的不相交方向(越出 [top, bot] 的方向不选);选定方向后
    单向推进,途中再遇占位继续让开(单向=保证终止)。
    eps=浮点余量:贴边不算相交,但 (lo-dn)+dn 可能比 lo 大一个舍入
    误差,零余量时同一区间反复判交而位置不变=死循环(2026-11-25 实测
    美国腿图组卡死,欧盟腿恰为精确值未现)。"""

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
        b = min(o[0] for o in _h) - dn - 0.01 if go_up \
            else max(o[1] for o in _h) + up + 0.01
def tenday_lines_chart(series_map, title, out_path, unit="", w=W, h=H,
                       shade=None, marks=None, legend=True, color=None,
                       x_floor=None, indent=0, gap_days=None, fmt=None,
                       colors=None, vline=None):
    """多序列旬度折线:series_map={标签:[('YYYY-MM-DD', v)]}(期末日为 x,
    时间比例轴);各序列独立配色+末端点,图例。
    shade=(d_from, d_to, label):浅蓝底纹带+左缘虚线+标签(标窗口起点)。
    marks={标签:{日期:'up'/'down'}}:异常点套圈+⚡(红=大增/绿=大减,
    二十三裁旬度异常检测用)。
    legend=False 不画图例;color=覆盖线色(两者供台/越单序列月度图:
    标签与标题重复故不画图例,单线取韩国确报主线同色,2026-11-24)。
    x_floor='YYYY-MM-DD' 轴地板:数据首点晚于地板时轴自地板起、左缘
    标签取地板(〇节图组统一 2019-01-01→标签 2019-01,2026-11-25 用户
    裁决;首点早于地板则不生效)。indent=子图左缩进像素(见 _svg_head)。
    gap_days=N:相邻两点隔 >N 天即断线(散点史不连线过空白,见
    _gap_segments;缺省 None=整条连线,既有调用方输出逐字节不变)。
    fmt=右轴刻度格式函数(缺省 _fmt 取整 k——千位量程下图内会出现两个
    同标"2k"的刻度;〇节图组传一位小数版)。
    colors=[色]:按序列序覆盖线色(缺省=None 用内置调色板;color 优先);
    vline=(日期, 标签):该日画竖虚线+带白边的标签(〇节季节性对照标春节,
    2026-11-26)。两者缺省不画,既有调用方输出逐字节不变。"""
    allp = [(d, v) for s in series_map.values() for d, v in s if v is not None]
    if len(allp) < 4:
        return None
    R = _padr(w)
    _W, w = w, w - indent   # 外框宽(与主图等宽、右缘对齐)vs 绘图宽
    xs = [_dord(d) for d, _ in allp]
    ys = [v for _, v in allp]
    x0, x1 = min(xs), max(xs)
    # 左缘标签必须取时序最早点(allp[0] 是序列插入序——2026-11-24 EU
    # 图组首序列 EC 2024-10 起致标签错标 2024-10-29 而轴实为 2019,
    # 韩国板块双序列同起点一直掩盖此 bug)
    _d0 = min(allp, key=lambda p: p[0])[0]
    if x_floor and _dord(x_floor) < x0:
        x0, _d0 = _dord(x_floor), x_floor
    ylo, yhi = min(ys), max(ys)
    if yhi == ylo:
        yhi = ylo + 1
    pad = (yhi - ylo) * 0.06
    ylo, yhi = ylo - pad, yhi + pad

    def X(x):
        return PAD["l"] + (x - x0) / (x1 - x0) * (w - PAD["l"] - R)

    Y, parts = _ygrid(ylo, yhi, fmt=fmt, w=w, h=h, R=R)
    parts = _svg_head(title, _W, h, indent) + parts
    _lab0, _lab1 = _edge_label(_d0), _short_date(max(allp, key=lambda p: p[0])[0])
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
                # 右对齐放虚线左侧:窗口起点近图右缘时,左起排会撞
                # 右侧 y 轴刻度与序列末端标注(kr_ksm 实测"1k"重叠)
                parts.append(f'<text x="{_xa - 4:.1f}" y="36"'
                             ' font-size="11.5" fill="#2563eb" '
                             'text-anchor="end">'
                             f'{html.escape(_sl)}</text>')
    _PAL = ["#93c5fd", "#2563eb", "#1e3a8a", "#f59e0b", "#10b981"]
    lx = PAD["l"] + 4
    _ends = []   # (y, x, 'YYYY-MM·值', color) 末端标注,画线后统一落笔
    for i, (label, s) in enumerate(series_map.items()):
        pts = sorted((d, v) for d, v in s if v is not None)
        if not pts:
            continue
        c = (color or (colors[i] if colors and i < len(colors) else None)
             or _PAL[i % len(_PAL)])
        for seg in _gap_segments(pts, gap_days):   # 缺口处断线
            path = " ".join(f"{X(_dord(d)):.1f},{Y(v):.1f}" for d, v in seg)
            parts.append(f'<polyline points="{path}" fill="none" stroke="{c}" '
                         f'stroke-width="1.3"/>')
        if marks and marks.get(label):
            for d, v in pts:
                if d[:10] not in marks[label]:
                    continue
                up = marks[label][d[:10]] == "up"
                col = "#b91c1c" if up else "#15803d"
                x, y = X(_dord(d)), Y(v)
                parts.append(
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.2" '
                    f'fill="none" stroke="{col}" stroke-width="1.6"/>')
                parts.append(
                    f'<text x="{x:.1f}" y="{y - 7:.1f}" font-size="11" '
                    f'fill="{col}" text-anchor="middle">⚡</text>')
        parts.append(f'<circle cx="{X(_dord(pts[-1][0])):.1f}"'
                     f' cy="{Y(pts[-1][1]):.1f}" r="2.6" fill="{c}"/>')
        _ends.append((Y(pts[-1][1]), X(_dord(pts[-1][0])),
                      pts[-1][0][:7], c))
        if legend:
            parts.append(f'<rect x="{lx}" y="24" width="12" height="5" '
                         f'fill="{c}"/>')
            parts.append(f'<text x="{lx + 16}" y="33" font-size="12.5" '
                         f'fill="#374151">{html.escape(label)}</text>')
            lx += 16 + _tw(label) + 16
    if vline and series_map:
        # 标注日竖虚线+白边标签(标在绘图区垂直中部,避开顶部图例与右轴刻度)
        _vx, _vl = vline
        try:
            _vxo = _dord(_vx[:10])
        except (ValueError, TypeError):
            _vxo = None
        if _vxo is not None and x0 <= _vxo <= x1:
            _px = X(_vxo)
            _py = PAD["t"] + (h - PAD["b"] - PAD["t"]) / 2
            parts.append(f'<line x1="{_px:.1f}" y1="{PAD["t"]}" x2="{_px:.1f}" '
                         f'y2="{h - PAD["b"]}" stroke="#dc2626" '
                         'stroke-width="1" stroke-dasharray="5,4"/>')
            parts.append(f'<text x="{_px + 5:.1f}" y="{_py + 4:.1f}" '
                         'font-size="12" fill="#b91c1c" font-weight="600" '
                         'paint-order="stroke" stroke="#fff" stroke-width="3">'
                         f'{html.escape(str(_vl))}</text>')
    # 末端期次标注(2026-11-13 用户需求:末点是哪期要直接可读,不依赖
    # 悬停;同日二裁:仅年-月,不标金额);多线末端相邻时向下错位防重叠。
    # 伸进右轴刻度列的标注另与四个刻度值纵向避让(2026-11-25 判例:欧盟
    # 腿三条线同收 2026-11,最上一条正压"3k"糊成一团)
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
    if indent:
        parts.append("</g>")
    parts.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return out_path
