"""贸易现实控制台公共样式、常量与基础渲染/导出辅助函数。"""
import csv
import datetime as _dtm
from datetime import date as _date, timedelta as _td
import gzip as _gz
import html as _html
import os as _os
import re
import shutil as _sh
import sqlite3 as _sq
import tempfile as _tf
from urllib.parse import urlparse as _urlparse

from tp import charts, db, indicators

ROOT = db.REPO_ROOT / "reality_console"
CHARTS = ROOT / "charts"
DATA = ROOT / "data"

_IMF_START = "2019-01-01"
_WT = 1e4  # 吨 → 万吨

# FGIS 品种英文名到中文映射
FGIS_CN = {
    "SOYBEANS": "大豆", "CORN": "玉米", "WHEAT": "小麦",
    "SORGHUM": "高粱", "BARLEY": "大麦", "CANOLA": "油菜籽",
    "OATS": "燕麦", "FLAXSEED": "亚麻籽", "SUNFLOWER": "葵花籽",
    "MIXED": "混合谷",
}

_FREIGHT_META = (
    ("BDTI", "原油轮运价指数 BDTI",
     "波罗的海原油轮即期运价加权(点);与海峡油轮通行并读的运价对照——通行塌而本值极端高≈真实断流/绕行"),
    ("BCTI", "成品油轮运价指数 BCTI", "成品油(汽油/柴油等白油)轮即期运价加权(点)"),
    ("BSI", "超灵便型干散船运价指数 BSI", "粮食海运主力船型之一(点);粮运研判优先本列与 BCI"),
    ("BCI", "好望角型干散船运价指数 BCI", "大宗干散(铁矿/煤炭为主兼粮食,点);读数多由矿煤驱动"),
    ("BDI", "干散货综合运价指数 BDI", "全船型加权(点);含铁矿权重大,粮价运价研判勿单独依赖"),
)

_REGION_KEY = {
    "环渤海": "bohai", "长三角": "yangtze", "东南沿海": "seast",
    "珠三角": "prd", "西南沿海": "swest",
}

_TN_DRY_MIXED = frozenset({"CHN", "BRA", "AUS", "IDN", "RUS", "JPN", "KOR", "IND"})

_GRAN_B = (
    ("United States", "美国", "玉米·大豆"), ("Brazil", "巴西", "大豆·食糖"),
    ("Argentina", "阿根廷", "大豆·玉米"), ("European Union", "欧盟", "小麦主产"),
    ("Russia", "俄罗斯", "小麦出口锚"), ("Ukraine", "乌克兰", "小麦·玉米"),
    ("Australia", "澳大利亚", "小麦出口"),
)
_GRAN_C = (("India", "印度", "政策市"), ("China", "中国", "国储池"))
_GRAN_D = (
    ("Indonesia", "印尼", "棕榈主产", frozenset({"palmoil", "rice", "sugar"})),
    ("Malaysia", "马来西亚", "棕榈主产", frozenset({"palmoil"})),
)

_ATTR_CN = {"production": "产量", "ending_stocks": "库存", "imports": "进口", "exports": "出口"}
_CTY_CN = {
    "World": "世界", "China": "中国", "United States": "美国", "Brazil": "巴西",
    "India": "印度", "European Union": "欧盟", "Russia": "俄罗斯", "Ukraine": "乌克兰",
    "Australia": "澳大利亚", "Argentina": "阿根廷", "Indonesia": "印尼", "Malaysia": "马来西亚",
    "Thailand": "泰国", "Vietnam": "越南", "Pakistan": "巴基斯坦", "Turkey": "土耳其",
    "Mexico": "墨西哥", "Canada": "加拿大", "Japan": "日本", "South Korea": "韩国",
    "Egypt": "埃及", "Iran": "伊朗", "Nigeria": "尼日利亚", "Bangladesh": "孟加拉国",
    "Philippines": "菲律宾", "Algeria": "阿尔及利亚",
}
_CIR_CN = {
    "grain": "谷物业(麦/玉米/稻米/大麦)",
    "oilseeds": "油籽业(大豆/棕榈油)",
    "sugar": "食糖(半年刊)",
}

_CSV_EXPORTS = (
    ("chokepoints_daily", "*", "chokepoints_daily.csv", "", " ORDER BY date, portid"),
    ("ports_daily", "*", "ports_daily.csv", "", " ORDER BY date, portid"),
    ("wto_monthly", "series_id, date, value", "tradenow_monthly.csv",
     " WHERE series_id LIKE 'TN_%'", " ORDER BY series_id, date"),
    ("fgis_weekly", "*", "fgis_weekly.csv", "", " ORDER BY week_end, grain, destination"),
    ("esr_weekly", "*", "esr_weekly.csv", "", " ORDER BY week_end, commodity_code, country_code"),
    ("psd_annual", "*", "psd_annual.csv", "", " ORDER BY commodity, attribute, country, marketing_year"),
    ("psd_vintage", "*", "psd_vintage.csv", "",
     " ORDER BY snapshot_date, commodity, attribute, country, marketing_year"),
    ("circular_issue", "*", "circular_issue.csv", "", " ORDER BY series, published"),
    ("news_event", "*", "news_events.csv", "", " ORDER BY eventid"),
    ("freight_daily", "*", "freight_daily.csv", "", " ORDER BY index_id, date"),
)

_DELTA_TABLES = (
    ("chokepoints_daily", "date", "一", "海峡日度通行", "海峡 AIS 通行"),
    ("ports_daily", "date", "二", "中国港口地域观察", "港口挂靠吞吐"),
    ("wto_monthly", "date", "三", "国别月度物量", "TradeNow 国别物量"),
    ("freight_daily", "date", "一", "海峡日度通行", "航贸运价指数"),
    ("news_event", "published", "七", "事件守望与乌主权债", "新闻事件"),
    ("psd_annual", "marketing_year", "六", "全球粮食供需与库存时钟", "PSD 年度数据"),
    ("psd_vintage", "snapshot_date", "六", "全球粮食供需与库存时钟", "PSD 快照"),
    ("circular_issue", "published", "六", "全球粮食供需与库存时钟", "官方报告 circular"),
    ("fgis_weekly", "week_end", "五", "对华粮食装船", "FGIS 出口检验"),
    ("esr_weekly", "week_end", "五", "对华粮食装船", "ESR 周度签约"),
    ("bond_daily", "date", "七", "事件守望与乌主权债", "乌主权债收盘价"),
    ("korea_flash", "period", "八", "东亚外贸晴雨表", "韩国旬报"),
    ("korea_motie", "month", "八", "东亚外贸晴雨表", "韩国 MOTIE 月报"),
    ("korea_kcs_monthly", "month", "八", "东亚外贸晴雨表", "韩国 KCS 月度"),
    ("partner_monthly", "date", "八", "东亚外贸晴雨表", "台/越月度进出口"),
    ("tw_item", "month", "八", "东亚外贸晴雨表", "台湾品目级"),
    ("vn_item_monthly", "month", "八", "东亚外贸晴雨表", "越南品目表"),
    ("vn_fast_monthly", "month", "八", "东亚外贸晴雨表", "越南快报"),
)

CONSOLE_CSS = (
    ":root{color-scheme:light}"
    "body{font-family:sans-serif;margin:24px;max-width:900px;background:#fff;color:#111}"
    "h1{border-bottom:3px solid #2563eb;padding-bottom:6px}"
    "h2{border-bottom:2px solid #93c5fd;padding-bottom:4px;margin-top:36px}"
    "h3{margin-bottom:4px}"
    "figure{margin:0 0 22px}img{width:100%;border:1px solid #eee}"
    ".note{color:#555;font-size:.85em}"
    "table{border-collapse:collapse;font-size:.9em;margin:8px 0}"
    "td,th{border:1px solid #ccc;padding:3px 8px}"
    ".zoom{margin-left:28px;border-left:3px solid #dbeafe;padding-left:10px}"
    ".zoom img{border-color:#dbeafe}"
    ".warnline{background:#fef2f2;border-left:4px solid #dc2626;padding:8px 12px}"
    ".grp{font-size:1.18em;margin:30px 0 10px;padding:6px 10px;"
    "background:#eff6ff;border-left:5px solid #2563eb}"
    "details{border:1px solid #e5e7eb;border-radius:6px;padding:4px 12px;margin:6px 0 16px;background:#fafafa}"
    "summary{cursor:pointer;font-weight:bold;color:#374151}"
    "details[open] summary{color:#2563eb}"
    # §五 组件样式
    ".s6-banner{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;"
    "gap:8px;padding:8px 12px;border-radius:4px;margin:10px 0;border-left:4px solid #10b981;background:#f8fafc}"
    ".s6-banner--surge{border-left-color:#0284c7;background:#f0f9ff}"
    ".s6-banner--alert{border-left-color:#dc2626;background:#fef2f2}"
    ".s6-verdict{font-weight:700;font-size:.95em}"
    ".s6-pill{display:inline-flex;align-items:center;gap:4px;padding:2px 7px;border-radius:3px;"
    "font-size:.82em;font-weight:600;white-space:nowrap}"
    ".s6-pill--cancel{background:#dcfce7;color:#166534;border:1px solid #86efac;font-weight:700}"
    ".s6-pill--struct{background:#ffedd5;color:#9a3412;border:1px solid #fed7aa}"
    ".s6-pill--warn{background:#fef9c3;color:#854d0e;border:1px solid #fde047}"
    ".s6-pill--ok{background:#f1f5f9;color:#334155;border:1px solid #cbd5e1}"
    ".s6-neg{color:#16a34a;font-weight:800;background:#f0fdf4;padding:0 3px;border-radius:2px}"
    ".s6-pos{color:#dc2626}.s6-zero{color:#94a3b8}"
    ".s6-pbar{display:inline-block;width:56px;height:6px;background:#e2e8f0;border-radius:3px;"
    "overflow:hidden;vertical-align:middle;margin-left:4px}"
    ".s6-pbar i{display:block;height:100%;background:#0284c7}"
    ".s6-pbar i.low{background:#ef4444}.s6-pbar i.high{background:#16a34a}"
    ".s6-flex{display:flex;align-items:center;justify-content:space-between;gap:8px}"
    # §六 库存时钟矩阵样式
    ".s7-wrap{overflow-x:auto}"
    "table.s7{border-collapse:separate;border-spacing:3px;font-size:.88em;min-width:800px;"
    "table-layout:fixed;margin:8px 0}"
    "table.s7 th{background:#f1f5f9;border:1px solid #e2e8f0;border-radius:4px;padding:5px 6px;text-align:left}"
    "table.s7 td{border-radius:5px}"
    ".s7-grp td{font-size:.78em;font-weight:700;color:#64748b;padding:4px 4px 1px;"
    "border-bottom:1px solid #e2e8f0;background:transparent}"
    ".s7-cty{background:#f8fafc;border:1px solid #e2e8f0;font-weight:600;vertical-align:middle;padding:5px 8px}"
    ".s7-cty-world{background:#0f172a;color:#f8fafc}"
    ".s7-cty-agg{background:#eff6ff;color:#1d4ed8}"
    ".s7-cty-pol{background:#f5f3ff;color:#3730a3;border-left:3px solid #6366f1}"
    ".s7-badge{display:inline-block;font-size:.72em;font-weight:500;padding:0 4px;border-radius:3px;"
    "margin-left:3px;background:#e0f2fe;color:#0369a1}"
    ".s7-cell{background:#fff;border:1px solid #e2e8f0;padding:5px 7px;vertical-align:top}"
    ".s7-cell-red{background:#fef2f2;border:1.5px solid #ef4444}"
    ".s7-cell-org{background:#fffbeb;border:1.5px solid #f59e0b}"
    ".s7-na{background:#fafafa;border:1px dashed #e2e8f0;color:#cbd5e1;text-align:center;vertical-align:middle}"
    ".s7-top{display:flex;justify-content:space-between;align-items:baseline}"
    ".s7-val{font-size:1.05em;font-weight:700;color:#0f172a}"
    ".s7-cell-red .s7-val{color:#b91c1c}.s7-cell-org .s7-val{color:#b45309}"
    ".s7-unit{font-size:.72em;font-weight:400;color:#64748b;margin-left:1px}"
    ".s7-ptg{font-size:.72em;font-weight:600;color:#64748b;background:#f1f5f9;padding:0 4px;border-radius:3px}"
    ".s7-ptg-red{background:#dc2626;color:#fff}.s7-ptg-org{background:#d97706;color:#fff}"
    ".s7-bar-row{display:flex;align-items:center;gap:5px;margin-top:3px}"
    ".s7-track{position:relative;flex:1;height:5px;background:#f1f5f9;border-radius:2px;overflow:hidden}"
    ".s7-zero{position:absolute;left:50%;top:0;bottom:0;width:1px;background:#94a3b8}"
    ".s7-bar-neg{position:absolute;right:50%;top:0;bottom:0;background:#10b981}"
    ".s7-bar-pos{position:absolute;left:50%;top:0;bottom:0;background:#ef4444}"
    ".s7-dt{font-size:.72em;font-weight:600;min-width:32px;text-align:right}"
    ".s7-dt-neg{color:#059669}.s7-dt-pos{color:#dc2626}.s7-dt-0{color:#94a3b8}"
    ".s7-spark{margin:3px 0 1px;padding-top:2px;border-top:1px dashed #e2e8f0}"
    ".s7-spark svg{width:100%;height:22px;display:block}"
    "table.s7 th:first-child,table.s7 td.s7-cty{position:sticky;left:0;z-index:2}"
    ".topnav{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 12px;padding:8px 10px;"
    "background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;font-size:.86em}"
    ".topnav a{color:#1d4ed8;text-decoration:none;padding:2px 7px;border-radius:4px;"
    "background:#eff6ff;white-space:nowrap}"
    ".topnav a:hover{background:#dbeafe}"
    ".topnav .tn-sub{background:#f1f5f9;color:#334155}"
)


def _esc(val):
    """HTML 文本与属性安全转义，阻断外部数据源注入的存储型 XSS。"""
    return _html.escape("" if val is None else str(val), quote=True)


def _safe_url(raw):
    """仅放行 http/https 外链，阻断 javascript:/data: 等伪协议注入。"""
    s = ("" if raw is None else str(raw)).strip()
    if not s or any(ch.isspace() for ch in s):
        return "#"
    try:
        p = _urlparse(s)
    except ValueError:
        return "#"
    return s if p.scheme in ("http", "https") and p.netloc else "#"


def _month_floor(today, back):
    t = today.year * 12 + today.month - 1 - back
    return _date(t // 12, t % 12 + 1, 1)


def _stats_note(rows=None, window=7, seasonal=False, unit="", st=None):
    s = st if st is not None else indicators.stats(rows, window=window, seasonal=seasonal)
    if not s.get("latest_date"):
        return "无数据"
    parts = [f"最新 {s['latest_date']} = {indicators.fmt(s['latest_value'], 1)}{unit}"]
    if s.get("pct") is not None:
        parts.append(f"分位 {s['pct']:.0f}%")
        parts.append(f"同比 {indicators.fmt_yoy(s.get('yoy'))}")
    parts.append(s.get("status", ""))
    return " ｜ ".join(parts)


def _reg(anoms, cat, title, st, fig_html, pri=0):
    """登记 🔴 极端序列供异常聚焦区复用（pri=0 为硬信号，pri=1 为矿煤混杂国降级）。"""
    if "🔴" in st.get("status", ""):
        pct = st.get("pct")
        anoms.append({
            "pri": pri,
            "dev": -abs((pct if pct is not None else 50) - 50),
            "cat": cat, "title": title, "st": st, "fig": fig_html,
        })


def _fig(rows, title, fname, note, zoom_cutoff=None, zoom_label=None, ma_window=7):
    """画主图 + 可选的近窗放大图(同一数据截尾)。"""
    blocks = []
    p = CHARTS / fname
    if charts.line_chart(rows, title, p):
        blocks.append(
            f"<figure><figcaption><b>{title}</b><br>"
            f"<span class='note'>{note}</span></figcaption>"
            f"<img src='charts/{p.name}' loading='lazy'></figure>")
    else:
        blocks.append(
            f"<figure><figcaption><b>{title}</b><br>"
            f"<span class='note'>{note}(数据不足未绘图)</span></figcaption></figure>")
    if zoom_cutoff:
        zrows = [(d, v) for d, v in rows if d >= zoom_cutoff]
        zp = CHARTS / fname.replace(".svg", "_zoom.svg")
        if charts.line_chart(zrows, f"{title} · 近{zoom_label}", zp, ma_window=ma_window):
            blocks.append(
                f"<figure class='zoom'><figcaption><b>↑ 近{zoom_label}放大</b>"
                f"<br><span class='note'>同图截尾;标注同上图</span>"
                f"</figcaption><img src='charts/{zp.name}' loading='lazy'></figure>")
    return "".join(blocks)


def _s6_spark(vals, width=76, height=26):
    """近 N 周净签约正负双向微柱：正=红柱向上(红涨)，负=洗船绿柱向下，零=灰点。"""
    n = len(vals)
    if not n:
        return ""
    mx = max((v for v in vals if v > 0), default=1.0) or 1.0
    mn = abs(min((v for v in vals if v < 0), default=0.0))
    if mn == 0 and max(vals) == 0:
        y0 = height // 2
    elif mn == 0:
        y0 = height - 4
    else:
        y0 = int(height * (1.0 - max(0.32, min(0.65, mn / (mx + mn)))))
    up, dn = max(y0 - 2, 4), max(height - y0 - 2, 4)
    step = width // n
    bw = max(step - 3, 4)
    el = [f'<line x1="0" y1="{y0}" x2="{width}" y2="{y0}" '
          'stroke="#cbd5e1" stroke-width="1" stroke-dasharray="2,1"/>']
    for i, v in enumerate(vals):
        x = i * step + 2
        last = i == n - 1
        if v > 0:
            h = max(2, int(v / mx * up))
            col = "#b91c1c" if last else ("#ef4444" if v > mx * 0.6 else "#fca5a5")
            el.append(f'<rect x="{x}" y="{y0 - h}" width="{bw + (1 if last else 0)}"'
                      f' height="{h}" fill="{col}" rx="1"/>')
        elif v < 0:
            h = max(4, int(abs(v) / max(mn, 1e-9) * dn))
            col = "#15803d" if last else "#4ade80"
            el.append(f'<rect x="{x}" y="{y0}" width="{bw + (1 if last else 0)}"'
                      f' height="{h}" fill="{col}" rx="1"/>')
        else:
            el.append(f'<circle cx="{x + bw // 2}" cy="{y0}" '
                      f'r="{2.5 if last else 1.8}" '
                      f'fill="{"#94a3b8" if last else "#cbd5e1"}"/>')
    return (f'<svg width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" style="flex-shrink:0;">'
            + "".join(el) + "</svg>")


def _spark_line(vals, w=48, h=20, stroke="#0284c7", dot=False):
    """通用迷你折线 SVG（§五 FGIS 装船与 §六 世界行走势共用）。"""
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    span = max(hi - lo, 1e-6)
    pad_x = 0.0 if dot else 2.0
    pad_y = 3.0 if dot else 2.0
    pts = " ".join(
        f"{pad_x + i * (w - 2 * pad_x) / (len(vals) - 1):.1f},"
        f"{h - pad_y - (v - lo) / span * (h - 2 * pad_y):.1f}"
        for i, v in enumerate(vals))
    tail = ""
    if dot:
        ly = h - pad_y - (vals[-1] - lo) / span * (h - 2 * pad_y)
        tail = f"<circle cx='{w}' cy='{ly:.1f}' r='2.4' fill='{stroke}'/>"
    dims = "" if dot else f" width='{w}' height='{h}'"
    return (f"<svg{dims} viewBox='0 0 {w} {h}'>"
            f"<polyline fill='none' stroke='{stroke}' stroke-width='{'1.6' if dot else '1.8'}' "
            f"points='{pts}'/>{tail}</svg>")


def _delta_section(conn):
    """〇、本次运行动态：对比当前库与上一份非今日日备份，列出发生变动的章节与数据。"""
    cur = conn.cursor()
    today = _dtm.datetime.now(_dtm.timezone.utc).strftime("%Y%m%d")
    cands = sorted(p for p in (db.REPO_ROOT / "data" / "backup").glob("db-????????.gz")
                   if p.stem[3:] != today)
    head = ("<section style='margin:14px 0;padding:10px 12px;"
            "background:#f0fdf4;border-left:4px solid #16a34a'>"
            "<h3 style='margin:0 0 6px'>〇、本次运行动态(相对上次备份 {})"
            "</h3><p class='note' style='margin:4px 0'>只列变动的节与数据,"
            "请至对应节阅读。</p>")
    if not cands:
        return head.format("—") + "<p class='note'>backup/ 无历史日备份,无对比基准。</p></section>"
    base = cands[-1]
    base_day = f"{base.stem[3:7]}-{base.stem[7:9]}-{base.stem[9:11]}"

    def _snap(table, dcol):
        return cur.execute(f"SELECT COUNT(*), IFNULL(MAX({dcol}),'') FROM {table}").fetchone()

    tmp = _tf.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    attached = False
    try:
        with _gz.open(base, "rb") as f, open(tmp.name, "wb") as o:
            _sh.copyfileobj(f, o)
        conn.execute("ATTACH DATABASE ? AS oldv", (tmp.name,))
        attached = True
        changed = []
        for t, dcol, sec, sec_name, data in _DELTA_TABLES:
            new = _snap(t, dcol)
            try:
                old = _snap(f"oldv.{t}", dcol)
            except _sq.OperationalError:
                old = (0, "")
            if new != old:
                changed.append((sec, sec_name, data))
        out = [head.format(base_day)]
        if any(d == "PSD 快照" for _, _, d in changed):
            try:
                n_upd = cur.execute(
                    "SELECT COUNT(*) FROM psd_vintage a "
                    "JOIN oldv.psd_vintage b ON a.commodity=b.commodity "
                    "AND a.attribute=b.attribute AND a.country=b.country "
                    "AND a.marketing_year=b.marketing_year "
                    "WHERE a.snapshot_date=(SELECT MAX(snapshot_date) FROM psd_vintage) "
                    "AND b.snapshot_date=(SELECT MAX(snapshot_date) FROM oldv.psd_vintage) "
                    "AND a.value IS NOT b.value").fetchone()[0]
                note = "零修订" if n_upd == 0 else f"改数 {n_upd} 处"
                changed = [(s, n, d + f"({note})" if d == "PSD 快照" else d)
                           for s, n, d in changed]
            except _sq.OperationalError:
                pass
        if changed:
            sec_order = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
            by_sec = {}
            for sec, name, data in changed:
                by_sec.setdefault((sec, name), []).append(data)
            items = "".join(
                f"<li><b>第{sec}节（{name}）</b>：{'、'.join(datas)}</li>"
                for (sec, name), datas in sorted(
                    by_sec.items(), key=lambda kv: sec_order.get(kv[0][0], 99)))
            out.append("<p style='margin:4px 0'>本次变动：</p>"
                       f"<ul style='margin:4px 0 0;padding-left:20px'>{items}</ul>")
        else:
            out.append("<p style='margin:4px 0'>各节均无数据变化。</p>")
        out.append("</section>")
        return "".join(out)
    except Exception as e:  # noqa: BLE001
        return head.format(base_day) + f"<p class='note'>对比失败:{_esc(e)}</p></section>"
    finally:
        if attached:
            try:
                conn.execute("DETACH DATABASE oldv")
            except _sq.Error:
                pass
        try:
            _os.unlink(tmp.name)
        except OSError:
            pass


# ---- CSV 导出与各章节渲染器 ----

def _export_csvs(c):
    """导出 10 张现役表 CSV（按主键排序保证输出确定性）。"""
    comments = []
    for table, cols, fname, wcond, order in _CSV_EXPORTS:
        rows = c.execute(f"SELECT {cols} FROM {table}{wcond}{order}").fetchall()
        colnames = [d[0] for d in c.description]
        with open(DATA / fname, "w", newline="", encoding="utf-8") as f:
            wcsv = csv.writer(f)
            wcsv.writerow(colnames)
            wcsv.writerows(rows)
        comments.append(f"<!-- {fname}: {len(rows)} 行 -->")
    return comments

