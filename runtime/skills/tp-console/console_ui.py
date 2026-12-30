"""贸易现实控制台公共样式、常量与基础渲染/导出辅助函数。"""
import csv
from datetime import date as _date
import html as _html
from urllib.parse import urlparse as _urlparse

from tp import charts, db, indicators

ROOT = db.REPO_ROOT / "reality_console"
CHARTS = ROOT / "charts"
DATA = ROOT / "data"

_IMF_START = "2019-01-01"
_WT = 1e4  # 吨 → 万吨

_CSV_EXPORTS = (
    ("chokepoints_daily", "*", "chokepoints_daily.csv", "", " ORDER BY date, portid"),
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
    # §九 能源时钟:STEO 不可回补版本快照
    ("eia_steo_vintage", "*", "eia_steo_vintage.csv", "", " ORDER BY snapshot_date, series_id, period"),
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
    ".s5-banner{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;"
    "gap:8px;padding:8px 12px;border-radius:4px;margin:10px 0;border-left:4px solid #10b981;background:#f8fafc}"
    ".s5-banner--surge{border-left-color:#0284c7;background:#f0f9ff}"
    ".s5-banner--alert{border-left-color:#dc2626;background:#fef2f2}"
    ".s5-verdict{font-weight:700;font-size:.95em}"
    ".s5-pill{display:inline-flex;align-items:center;gap:4px;padding:2px 7px;border-radius:3px;"
    "font-size:.82em;font-weight:600;white-space:nowrap}"
    ".s5-pill--cancel{background:#dcfce7;color:#166534;border:1px solid #86efac;font-weight:700}"
    ".s5-pill--struct{background:#ffedd5;color:#9a3412;border:1px solid #fed7aa}"
    ".s5-pill--warn{background:#fef9c3;color:#854d0e;border:1px solid #fde047}"
    ".s5-pill--ok{background:#f1f5f9;color:#334155;border:1px solid #cbd5e1}"
    ".s5-neg{color:#16a34a;font-weight:800;background:#f0fdf4;padding:0 3px;border-radius:2px}"
    ".s5-pos{color:#dc2626}.s5-zero{color:#94a3b8}"
    ".s5-pbar{display:inline-block;width:56px;height:6px;background:#e2e8f0;border-radius:3px;"
    "overflow:hidden;vertical-align:middle;margin-left:4px}"
    ".s5-pbar i{display:block;height:100%;background:#0284c7}"
    ".s5-pbar i.low{background:#ef4444}.s5-pbar i.high{background:#16a34a}"
    ".s5-flex{display:flex;align-items:center;justify-content:space-between;gap:8px}"
    # §六 库存时钟矩阵样式
    ".s6-wrap{overflow-x:auto}"
    "table.s6{border-collapse:separate;border-spacing:3px;font-size:.88em;min-width:800px;"
    "table-layout:fixed;margin:8px 0}"
    "table.s6 th{background:#f1f5f9;border:1px solid #e2e8f0;border-radius:4px;padding:5px 6px;text-align:left}"
    "table.s6 td{border-radius:5px}"
    ".s6-grp td{font-size:.78em;font-weight:700;color:#64748b;padding:4px 4px 1px;"
    "border-bottom:1px solid #e2e8f0;background:transparent}"
    ".s6-cty{background:#f8fafc;border:1px solid #e2e8f0;font-weight:600;vertical-align:middle;padding:5px 8px}"
    ".s6-cty-world{background:#0f172a;color:#f8fafc}"
    ".s6-cty-agg{background:#eff6ff;color:#1d4ed8}"
    ".s6-cty-pol{background:#f5f3ff;color:#3730a3;border-left:3px solid #6366f1}"
    ".s6-badge{display:inline-block;font-size:.72em;font-weight:500;padding:0 4px;border-radius:3px;"
    "margin-left:3px;background:#e0f2fe;color:#0369a1}"
    ".s6-cell{background:#fff;border:1px solid #e2e8f0;padding:5px 7px;vertical-align:top}"
    ".s6-cell-red{background:#fef2f2;border:1.5px solid #ef4444}"
    ".s6-cell-org{background:#fffbeb;border:1.5px solid #f59e0b}"
    ".s6-cell-grn{background:#f0fdf4;border:1.5px solid #22c55e}"
    ".s6-na{background:#fafafa;border:1px dashed #e2e8f0;color:#cbd5e1;text-align:center;vertical-align:middle}"
    ".s6-top{display:flex;justify-content:space-between;align-items:baseline}"
    ".s6-val{font-size:1.05em;font-weight:700;color:#0f172a}"
    ".s6-cell-red .s6-val{color:#b91c1c}.s6-cell-org .s6-val{color:#b45309}"
    ".s6-cell-grn .s6-val{color:#15803d}"
    ".s6-unit{font-size:.72em;font-weight:400;color:#64748b;margin-left:1px}"
    ".s6-ptg{font-size:.72em;font-weight:600;color:#64748b;background:#f1f5f9;padding:0 4px;border-radius:3px}"
    ".s6-ptg-red{background:#dc2626;color:#fff}.s6-ptg-org{background:#d97706;color:#fff}"
    ".s6-ptg-grn{background:#16a34a;color:#fff}"
    ".s6-bar-row{display:flex;align-items:center;gap:5px;margin-top:3px}"
    ".s6-track{position:relative;flex:1;height:5px;background:#f1f5f9;border-radius:2px;overflow:hidden}"
    ".s6-zero{position:absolute;left:50%;top:0;bottom:0;width:1px;background:#94a3b8}"
    ".s6-bar-neg{position:absolute;right:50%;top:0;bottom:0;background:#10b981}"
    ".s6-bar-pos{position:absolute;left:50%;top:0;bottom:0;background:#ef4444}"
    ".s6-dt{font-size:.72em;font-weight:600;min-width:32px;text-align:right}"
    ".s6-dt-neg{color:#059669}.s6-dt-pos{color:#dc2626}.s6-dt-0{color:#94a3b8}"
    ".s6-dt-bull{color:#059669}.s6-dt-bear{color:#dc2626}"
    # §九 顶部宏观原油 KPI 速览条
    ".en-kpi-row{display:grid;grid-template-columns:repeat(auto-fit,minmax(155px,1fr));gap:8px;margin:10px 0 14px}"
    ".en-kpi{background:#f8fafc;border:1px solid #e2e8f0;border-left:4px solid #2563eb;border-radius:6px;padding:7px 10px}"
    ".en-kpi--alert{background:#fef2f2;border-left-color:#dc2626}"
    ".en-kpi--warn{background:#fffbeb;border-left-color:#d97706}"
    ".en-kpi--cool{background:#f0fdf4;border-left-color:#16a34a}"
    ".en-kpi--bull{background:#f0fdf4;border-left-color:#059669}"
    ".en-kpi--bear{background:#fef2f2;border-left-color:#dc2626}"
    ".en-kpi-k{font-size:.74em;color:#64748b;font-weight:600}"
    ".en-kpi-v{font-size:1.15em;font-weight:700;color:#0f172a;margin:2px 0}"
    ".en-kpi-s{font-size:.76em;color:#475569}"
    ".en-m-wrap{overflow-x:auto;margin:6px 0 12px}"
    "table.en-m{border-collapse:collapse;font-size:.82em;margin:0;width:100%;font-variant-numeric:tabular-nums}"
    "table.en-m th,table.en-m td{border:1px solid #cbd5e1;padding:3px 5px;text-align:right;white-space:nowrap}"
    "table.en-m th:first-child,table.en-m td:first-child{text-align:left;position:sticky;left:0;z-index:2;"
    "background:#fff;min-width:128px;border-right:2px solid #cbd5e1}"
    "table.en-m th{background:#f1f5f9;text-align:center;font-weight:600}"
    "table.en-m th:first-child{background:#f1f5f9}"
    "table.en-m th.en-m-fc{background:#eff6ff;color:#1d4ed8}"
    "table.en-m td.en-m-fc{background:#f8fbff}"
    "table.en-m td.en-m-na{text-align:center;color:#94a3b8}"
    "table.en-m tr.s6-grp td{text-align:left;background:#f8fafc;position:static}"
    ".en-m-v{font-weight:600;color:#0f172a;line-height:1.2}"
    ".en-m-d{font-size:.86em;line-height:1.15}"
    ".s6-spark{margin:3px 0 1px;padding-top:2px;border-top:1px dashed #e2e8f0}"
    ".s6-spark svg{width:100%;height:22px;display:block}"
    "table.s6 th:first-child,table.s6 td.s6-cty{position:sticky;left:0;z-index:2}"
    ".topnav{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0 12px;padding:8px 10px;"
    "background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;font-size:.86em}"
    ".topnav a{color:#1d4ed8;text-decoration:none;padding:2px 7px;border-radius:4px;"
    "background:#eff6ff;white-space:nowrap}"
    ".topnav a:hover{background:#dbeafe}"
    ".topnav .tn-sub{background:#f1f5f9;color:#334155}"
    # 移动端响应式适配（纯 CSS，零脚本）
    "@media (max-width:680px){"
    "body{margin:12px 10px;font-size:15px}"
    "h1{font-size:1.35em}h2{font-size:1.15em;margin-top:24px}"
    "table{display:block;overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:100%}"
    "table.s6,table.en-m{display:table}"
    ".topnav{gap:4px;padding:6px 8px;font-size:.82em}"
    ".zoom{margin-left:10px;padding-left:6px}"
    ".cl-box{padding:8px 10px}"
    ".cl-toksum{flex-direction:column;align-items:flex-start}}"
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


def _stats_note(st, unit=""):
    if not st or not st.get("latest_date"):
        return "无数据"
    parts = [f"最新 {st['latest_date']} = {indicators.fmt(st['latest_value'], 1)}{unit}"]
    if st.get("pct") is not None:
        parts.append(f"分位 {st['pct']:.0f}%")
        parts.append(f"同比 {indicators.fmt_yoy(st.get('yoy'))}")
    parts.append(st.get("status", ""))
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
    if charts.line_chart(rows, title, p, ma_window=ma_window):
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


# ---- CSV 导出 ----

def _export_csvs(c):
    """按 `_CSV_EXPORTS` 导出现役表 CSV（按主键排序保证输出确定性）。"""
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
