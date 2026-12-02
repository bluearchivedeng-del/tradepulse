#!/usr/bin/env python3
"""贸易现实控制台生成器：读取 SQLite 现役表，输出 reality_console/index.html、charts/*.svg 与 data/*.csv。"""
import csv
import datetime as _dtm
from datetime import date as _date, timedelta as _td
import gzip as _gz
import html as _html
import json
import os as _os
from pathlib import Path
import re
import shutil as _sh
import sqlite3 as _sq
import sys
import tempfile as _tf
from urllib.parse import urlparse as _urlparse

_CONSOLE_DIR = Path(__file__).resolve().parent
_PATIENT_ROOT = _CONSOLE_DIR.parent.parent
for _p in (str(_PATIENT_ROOT), str(_CONSOLE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import eastasia_section as _eastasia  # noqa: E402
from tp import charts, db, indicators, portwatch  # noqa: E402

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
    ("korea_flash", "period", "九", "东亚外贸晴雨表", "韩国旬报"),
    ("korea_motie", "month", "九", "东亚外贸晴雨表", "韩国 MOTIE 月报"),
    ("korea_kcs_monthly", "month", "九", "东亚外贸晴雨表", "韩国 KCS 月度"),
    ("partner_monthly", "date", "九", "东亚外贸晴雨表", "台/越月度进出口"),
    ("tw_item", "month", "九", "东亚外贸晴雨表", "台湾品目级"),
    ("vn_item_monthly", "month", "九", "东亚外贸晴雨表", "越南品目表"),
    ("vn_fast_monthly", "month", "九", "东亚外贸晴雨表", "越南快报"),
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


# ---- 公共转义、安全外链、统计与迷你图辅助件 ----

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


# ---- PSD 公共计算辅助件 ----

def _psd_cons(d, my):
    """优先取官方 domestic_consumption，缺失时按总供给−出口−期末库存计算。"""
    v = d.get("domestic_consumption", {}).get(my)
    if v is not None:
        return v
    try:
        return d["total_supply"][my] - d["exports"][my] - d["ending_stocks"][my]
    except (KeyError, TypeError):
        return None


def _psd_stu_series(by_country):
    """PSD 品种全球库销比年度序列：期末库存 ÷ 国内消费，返回 [(my, 库销比%), ...]。"""
    world = by_country.get("World", {})
    mys = sorted(set(world.get("ending_stocks", {}))
                 & set(world.get("total_supply", {}))
                 & set(world.get("exports", {})))
    out = []
    for my in mys:
        cons = _psd_cons(world, my)
        st = world["ending_stocks"].get(my)
        if cons is not None and cons > 0 and st is not None:
            out.append((my, 100.0 * st / cons))
    return out


def _wasde_rel_avail(rel_date):
    """WASDE 发布日(美东 12:00)的北京数据可见日=次日凌晨起,故 +1 天。"""
    y, m, d = map(int, rel_date.split("-"))
    return (_date(y, m, d) + _td(days=1)).isoformat()


def _wasde_window(cfg, snap_dates):
    """按 config wasde_release_dates 计算最近一次 WASDE 修订锚定窗口。"""
    rel = sorted(cfg.get("wasde_release_dates") or [])
    if not rel or not snap_dates:
        return None
    last = snap_dates[-1]
    r_cur = max((r for r in rel if _wasde_rel_avail(r) <= last), default=None)
    base = (max((s for s in snap_dates if s < _wasde_rel_avail(r_cur)), default=None)
            if r_cur else None)
    v0 = (max((r[:7] for r in rel if _wasde_rel_avail(r) <= base), default=None)
          if base else None)
    pending = min((r for r in rel if _wasde_rel_avail(r) > last), default=None)
    return {"r": r_cur, "base": base, "last": last, "v0": v0,
            "v1": r_cur[:7] if r_cur else None, "pending": pending}


# ---- 〇、本次运行动态 ----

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


def _render_chokepoints_and_freight(c, cfg, cp_min, cp_edge, zoom6, anomalies):
    """§一、海峡日度通行与航贸运价参考。"""
    out = [
        "<h2 id='s1'>一、海峡日度通行</h2>"
        "<p class='note'>通行读数与下方航贸运价并读:通行塌而运价平稳≈AIS 遥测失真;"
        "通行塌而运价极端高≈真实断流/绕行。</p>",
        "<p class='note'>数据来源:IMF PortWatch。</p>"
        f"<p class='note'>数据窗口:{cp_min} 至 {cp_edge}。</p>",
    ]
    for cp in cfg["chokepoints"]:
        chips, figs = [], []
        for metric, cn in (("n_tanker", "油轮"), ("n_dry_bulk", "干散货"), ("n_container", "集装箱")):
            rows = c.execute(
                f"SELECT date, {metric} FROM chokepoints_daily "
                f"WHERE portname=? AND {metric} IS NOT NULL", (cp["name"],)).fetchall()
            st = indicators.stats(rows)
            chips.append(f"{cn} {st.get('status', '')}")
            t = f"{cp['label']} · {cn}通行"
            fig = _fig(rows, t, f"cp_{cp['name'].split()[0].lower()}_{metric}.svg",
                       _stats_note(unit=" 艘/日", st=st), zoom_cutoff=zoom6, zoom_label="6月")
            figs.append(fig)
            _reg(anomalies, "海峡通行", f"IMF {cp['label']} · {cn}通行", st, fig)
        out.append(f"<h3 class='grp'>{cp['label']} <span class='note'>{' ｜ '.join(chips)}</span></h3>")
        out.append(f"<details><summary>📊 {cp['label']}图表(干散货/油轮/集装箱 × 全史+近6月)</summary>"
                   + "".join(figs) + "</details>")

    fr_chips, fr_figs = [], []
    for fid, ftile, fnote in _FREIGHT_META:
        frows = c.execute(
            "SELECT date, value FROM freight_daily WHERE index_id=? AND value IS NOT NULL "
            "AND date>=? ORDER BY date", (fid, _IMF_START)).fetchall()
        fst = indicators.stats(frows)
        fr_chips.append(f"{fid} {fst.get('status', '')}")
        if frows:
            fnote = f"{_IMF_START} 起(与海峡 AIS 同窗);最新 {frows[-1][1]:.0f}({frows[-1][0]})。" + fnote
        fr_figs.append(_fig(frows, f"航贸运价 · {ftile}", f"fr_{fid.lower()}.svg",
                            fnote, zoom_cutoff=zoom6, zoom_label="6月"))
    out.append(f"<h3 class='grp'>航贸运价参考 <span class='note'>{' ｜ '.join(fr_chips)}</span></h3>")
    out.append("<p class='note'>数据来源:新浪财经宏观库(波罗的海指数族转载);指数点口径,7 日均线;"
               "图窗 2019 起(与海峡 AIS 同基期),全史数据见 data/freight_daily.csv。</p>"
               "<details><summary>📊 航贸运价图表(油轮双指数+干散三兄弟 × 2019起+近6月)</summary>"
               + "".join(fr_figs) + "</details>")
    return out


def _render_ports(conn, c, cfg, today, pt_min, pt_edge, zoom6):
    """§二、中国港口地域观察。"""
    cn_ports = [p for p in cfg["ports"] if p.get("region")]
    by_region = {}
    for p in cn_ports:
        by_region.setdefault(p["region"], []).append(p)
    if not conn.execute("SELECT COUNT(*) FROM ports_meta").fetchone()[0]:
        try:
            portwatch.collect_ports_meta(conn)
        except Exception:  # noqa: BLE001 离线或空库渲染时不因静态表拉取失败而崩溃
            pass
    cov = conn.execute(
        "SELECT COUNT(*), SUM(share_country_maritime_import), "
        "SUM(share_country_maritime_export) FROM ports_meta WHERE portid IN "
        f"({','.join('?' * len(cn_ports))})", [p["id"] for p in cn_ports]).fetchone()
    out = [
        "<h2 id='s2'>二、中国港口地域观察</h2>"
        "<p>干散货吞吐与集装箱挂靠按五沿海区域聚合(国内沿海转运 + 跨境贸易)。</p>"
        "<p class='note'>数据来源:IMF PortWatch。</p>"
        f"<p class='note'>数据窗口:{pt_min} 至 {pt_edge}。</p>"
        f"<p class='note'>监控覆盖:{cov[0]} 港,占中国海运进口 "
        f"{indicators.fmt(cov[1], 1, '%')} / 出口 "
        f"{indicators.fmt(cov[2], 1, '%')}(IMF 静态份额)。</p>",
    ]
    prof_since = (today - _td(days=365)).isoformat()
    reg_list = []
    for region, plist in by_region.items():
        ids = [p["id"] for p in plist]
        fm = ",".join("?" * len(ids))
        rows_d, rows_b, rows_c = [], [], []
        for d, vd, vb, vc in c.execute(
                "SELECT date, "
                "SUM(CASE WHEN exports_dry_bulk IS NOT NULL THEN exports_dry_bulk + imports_dry_bulk END), "
                "SUM(CASE WHEN portcalls_container IS NOT NULL THEN portcalls_container END), "
                "SUM(CASE WHEN portcalls IS NOT NULL THEN portcalls END) "
                f"FROM ports_daily WHERE portid IN ({fm}) GROUP BY date", (*ids,)):
            if vd is not None:
                rows_d.append((d, vd))
            if vb is not None:
                rows_b.append((d, vb))
            if vc is not None:
                rows_c.append((d, vc))
        reg_list.append((region, plist, rows_d, rows_b, rows_c,
                         indicators.stats(rows_d, seasonal=True),
                         indicators.stats(rows_b, seasonal=True),
                         indicators.stats(rows_c, seasonal=True)))
    reg_list.sort(key=lambda x: -abs((x[5].get("pct") or 50) - 50))
    for region, plist, rows_d, rows_b, rows_c, st_d, st_b, st_c in reg_list:
        key = _REGION_KEY.get(region, "unloc")
        out.append(f"<h3 class='grp'>{region} <span class='note'>"
                   f"{len(plist)} 港 ｜ 干散货吞吐 {st_d.get('status', '⏳回填中')}"
                   f" ｜ 集装箱 {st_b.get('status', '⏳回填中')}"
                   f" ｜ 总挂靠 {st_c.get('status', '⏳回填中')}</span></h3>")
        ids = [p["id"] for p in plist]
        fm = ",".join("?" * len(ids))
        pr = c.execute(
            f"SELECT SUM(portcalls), SUM(portcalls_container), "
            f"SUM(portcalls_dry_bulk), SUM(portcalls_tanker) FROM ports_daily "
            f"WHERE portid IN ({fm}) AND date>=? AND portcalls IS NOT NULL",
            (*ids, prof_since)).fetchone()
        if pr and pr[0]:
            ng = sum(1 for q in plist if q.get("grain"))
            pd_ = round(100 * (pr[2] or 0) / pr[0])
            pb_ = round(100 * (pr[1] or 0) / pr[0])
            pt_ = round(100 * (pr[3] or 0) / pr[0])
            out.append(
                "<p class='note'>挂靠构成(近12月):干散货船 "
                f"{pd_}% · 集装箱船 {pb_}% · 油轮 {pt_}% · "
                f"其他 {100 - pd_ - pb_ - pt_}%(滚装/杂货等)"
                + (f" · 🌾 核心粮港 {ng}" if ng else "") + "</p>")
        fig_d = _fig(rows_d, f"中国{region} · 干散货吞吐({len(plist)} 港合计)",
                     f"cn_{key}_dry.svg",
                     "国内沿海转运 + 跨境贸易 ｜ " + _stats_note(unit=" 吨/日", st=st_d),
                     zoom_cutoff=zoom6, zoom_label="6月")
        fig_b = _fig(rows_b, f"中国{region} · 集装箱挂靠({len(plist)} 港合计)",
                     f"cn_{key}_box.svg",
                     "区域监控港集装箱船挂靠合计(船次,非箱量) ｜ " + _stats_note(unit=" 艘/日", st=st_b),
                     zoom_cutoff=zoom6, zoom_label="6月")
        by_port = {p["id"]: ([], [], []) for p in plist}
        for pid, d, pc, ed, idr, pcb in c.execute(
                "SELECT portid, date, portcalls, exports_dry_bulk, "
                "imports_dry_bulk, portcalls_container FROM ports_daily "
                f"WHERE portid IN ({fm})", (*ids,)):
            bp = by_port[pid]
            if pc is not None:
                bp[0].append((d, pc))
            if ed is not None and idr is not None:
                bp[1].append((d, ed + idr))
            if pcb is not None:
                bp[2].append((d, pcb))
        tbl = ["<table><tr><th>港口</th><th>角色</th><th>挂靠分位</th>"
               "<th>干散货分位</th><th>集装箱分位</th></tr>"]
        for p in sorted(plist, key=lambda q: (not q.get("grain"), q["label"])):
            cells = []
            for rr in by_port[p["id"]]:
                s = indicators.stats(rr, seasonal=True)
                cells.append(f"{indicators.fmt(s.get('pct'), 0, '%')} {s.get('status', '')}"
                             if s.get("pct") is not None else "⏳回填中")
            tbl.append(f"<tr><td>{'🌾 ' if p.get('grain') else ''}{p['label']}({p['name']})</td>"
                       f"<td>{p.get('role', '—')}</td>"
                       f"<td>{cells[0]}</td><td>{cells[1]}</td><td>{cells[2]}</td></tr>")
        tbl.append("</table>")
        out.append("<details><summary>📊 图表与分港明细(干散货/集装箱 × 全史+近6月;分港三分位表)</summary>"
                   + fig_d + fig_b + "".join(tbl) + "</details>")
    return out


def _render_tradenow(c, cfg, tn_min, tn_max, zoom6m, anomalies):
    """§三、国别月度物量（TradeNow）。"""
    out = [
        "<h2 id='s3'>三、国别月度物量</h2>"
        "<p class='note'>数据来源:IMF PortWatch。</p>"
        f"<p class='note'>数据窗口:{tn_min} 至 {tn_max}。</p>",
    ]
    tn_figs = []
    for e in cfg.get("tradenow", []):
        rows = c.execute("SELECT date, value FROM wto_monthly WHERE series_id=?", (e["id"],)).fetchall()
        s = indicators.stats(rows, window=3, seasonal=True)
        t = f"TradeNow · {e['label']}"
        fig = _fig(rows, t, f"tn_{e['id']}.svg", _stats_note(unit=" 吨/月", st=s),
                   zoom_cutoff=zoom6m, zoom_label="6月", ma_window=3)
        tn_figs.append((t, s, fig))
        mixed = e.get("iso3") in _TN_DRY_MIXED and "_dry" in e.get("metric", "")
        _reg(anomalies, "国家信号·贸易量", t, s, fig, pri=1 if mixed else 0)
    wt = lambda v: indicators.fmt(v / _WT, 1) if v is not None else "—"  # noqa: E731
    tbl = ["<table><tr><th>序列</th><th>最新月</th><th>月度(万吨)</th>"
           "<th>近3月均(万吨)</th><th>同月分位</th><th>同比</th><th>状态</th></tr>"]
    for t, s, _ in sorted(tn_figs, key=lambda x: -abs((x[1].get("pct") or 50) - 50)):
        tbl.append(
            f"<tr><td>{t.replace('TradeNow · ', '')}</td>"
            f"<td>{s.get('latest_date') or '—'}</td>"
            f"<td>{wt(s.get('latest_value'))}</td><td>{wt(s.get('mean7'))}</td>"
            f"<td>{indicators.fmt(s.get('pct'), 0, '%')}</td>"
            f"<td>{indicators.fmt_yoy(s.get('yoy'))}</td>"
            f"<td>{s.get('status', '—')}</td></tr>")
    tbl.append("</table>")
    out.append("".join(tbl))
    out.append(f"<details><summary>📊 {len(tn_figs)} 张序列图(全史曲线 + 近 6 个月放大,蓝粗线为 3 月均线)</summary>"
               + "".join(fig for _, _, fig in tn_figs) + "</details>")
    return out


def _render_anomalies(cp_min, cp_edge, tn_min, tn_max, anomalies):
    """§四、异常聚焦。"""
    def _nature(st):
        yoy = st.get("yoy")
        if yoy is None:
            return "—"
        return f"⚡ 同比大{'增' if yoy > 0 else '减'}" if abs(yoy) >= 10 else "趋势延续"

    anomalies.sort(key=lambda a: (a["pri"], 0 if abs(a["st"].get("yoy") or 0) >= 10 else 1, a["dev"]))
    tn_anoms = [a for a in anomalies if a["cat"].startswith("国家信号")]
    cp_anoms = [a for a in anomalies if a["cat"] == "海峡通行"]
    out = [
        "<h2 id='anomaly'>四、异常聚焦</h2>"
        "<p class='note'>数据来源:§一/§三 注册的极端序列(仅🔴,生成时现算)。</p>"
        f"<p class='note'>数据窗口:海峡 {cp_min} 至 {cp_edge} · 物量 {tn_min} 至 {tn_max}。</p>",
        "<table><tr><th>类别</th><th>状态</th><th>趋势性质</th><th>序列</th>"
        "<th>最新日</th><th>分位</th><th>同比</th></tr>",
    ]
    for a in tn_anoms + cp_anoms:
        st = a["st"]
        out.append(
            f"<tr><td>{a['cat']}</td><td>{st.get('status', '')}</td>"
            f"<td>{_nature(st)}</td><td>{a['title']}</td>"
            f"<td>{st.get('latest_date') or '—'}</td>"
            f"<td>{indicators.fmt(st.get('pct'), 0, '%')}</td>"
            f"<td>{indicators.fmt_yoy(st.get('yoy'))}</td></tr>")
    out.append("</table>")
    for a in tn_anoms + cp_anoms:
        out.append(f"<details><summary>{a['st'].get('status', '')} {a['cat']} ｜ {a['title']}</summary>"
                   + a["fig"] + "</details>")
    return out, tn_anoms, cp_anoms


def _esr_season_pct(c, cc):
    """营销年 9/1 至最新周的对华累计净签约在历史同进度累计中的中秩分位(int | None)。"""
    g = c.execute("SELECT market_year, week_end FROM esr_weekly ORDER BY week_end DESC LIMIT 1").fetchone()
    if not g:
        return None
    my_cur, w_cur = g
    elapsed = (_date.fromisoformat(w_cur) - _date.fromisoformat(f"{my_cur - 1}-09-01")).days

    def _cum(m):
        end = (_date.fromisoformat(f"{m - 1}-09-01") + _td(days=elapsed)).isoformat()
        return c.execute(
            "SELECT COALESCE(SUM(net_sales),0) FROM esr_weekly WHERE commodity_code=? "
            "AND country_code=5700 AND market_year=? AND week_end<=?", (cc, m, end)).fetchone()[0], end

    dist = []
    for (m,) in c.execute(
            "SELECT DISTINCT market_year FROM esr_weekly WHERE commodity_code=? AND market_year<? "
            "ORDER BY market_year", (cc, my_cur)).fetchall():
        s, end = _cum(m)
        mx = c.execute("SELECT MAX(week_end) FROM esr_weekly WHERE commodity_code=? AND market_year=?",
                       (cc, m)).fetchone()[0]
        if mx and mx >= end:
            dist.append(s)
    if len(dist) < 3:
        return None
    cur_s = _cum(my_cur)[0]
    pct = 100.0 * (sum(1 for v in dist if v < cur_s) + 0.5 * sum(1 for v in dist if v == cur_s)) / len(dist)
    return round(pct)


def _esr_win4(c, cc):
    """近 4 周对华净签约历史同窗分位（day-of-season 中心化 28 天窗、中秩分位与量级门槛）。"""
    rows = c.execute(
        "SELECT market_year, week_end, net_sales FROM esr_weekly WHERE commodity_code=? "
        "AND country_code=5700 ORDER BY week_end", (cc,)).fetchall()
    g = c.execute("SELECT market_year, week_end FROM esr_weekly ORDER BY week_end DESC LIMIT 1").fetchone()
    if not g:
        return None
    my_cur, w_cur = g
    start_of = lambda m: _date.fromisoformat(f"{m - 1}-09-01")  # noqa: E731
    D = (_date.fromisoformat(w_cur) - start_of(my_cur)).days
    n_gw = c.execute(
        "SELECT COUNT(DISTINCT week_end) FROM esr_weekly WHERE market_year=? AND week_end<=?",
        (my_cur, w_cur)).fetchone()[0]
    if D < 21 or n_gw < 4:
        return None

    def _win(m, dlo, dhi):
        return [v or 0 for my, w, v in rows if my == m and dlo < (_date.fromisoformat(w) - start_of(m)).days <= dhi]

    s_cur = sum(_win(my_cur, D - 28, D))
    gate = {801: 25e4, 401: 15e4, 701: 6e4}.get(cc, 0)
    base = []
    for (m,) in c.execute(
            "SELECT DISTINCT market_year FROM esr_weekly WHERE commodity_code=? AND market_year<? "
            "ORDER BY market_year", (cc, my_cur)).fetchall():
        mx = c.execute("SELECT MAX(week_end) FROM esr_weekly WHERE market_year=?", (m,)).fetchone()[0]
        if mx and (_date.fromisoformat(mx) - start_of(m)).days >= D:
            dh = min(D, 361)
            base.append(sum(_win(m, dh - 25, dh + 3)))
    if len(base) < 3:
        return None
    pct = 100.0 * (sum(1 for s in base if s < s_cur) + 0.5 * sum(1 for s in base if s == s_cur)) / len(base)
    if s_cur < 0:
        word = "净洗船"
    elif s_cur == 0:
        word = "零签约"
    elif s_cur < gate:
        word = "零星采购"
    else:
        word = "偏高" if pct >= 70 else "偏低" if pct <= 30 else "正常"
    top = s_cur > max(base) and s_cur >= gate
    return dict(sum=s_cur, pct=pct, word=word, top=top)


def _render_china_grain(c, zoom6):
    """§五、对华粮食装船（ESR 签约 × FGIS 检验，聚焦大豆）。"""
    fgis_by_grain = {}
    for w, g, t in c.execute(
            "SELECT week_end, grain, tons FROM fgis_weekly WHERE destination LIKE 'CHINA%' ORDER BY week_end"):
        fgis_by_grain.setdefault(g, []).append((w, t))
    fgis_max = max((s[-1][0] for s in fgis_by_grain.values()), default=None)
    esr_lo, esr_hi = c.execute("SELECT MIN(week_end), MAX(week_end) FROM esr_weekly").fetchone()
    fg_lo, fg_hi = c.execute("SELECT MIN(week_end), MAX(week_end) FROM fgis_weekly").fetchone()
    out = [
        "<h2 id='s5'>五、对华粮食装船</h2>"
        "<p class='note'>数据来源:USDA FAS(ESR 出口销售周报)+ USDA FGIS(出口检验)。</p>"
        f"<p class='note'>数据窗口:签约 {_esc(esr_lo or '—')} 至 {_esc(esr_hi or '—')}"
        f" · 检验 {_esc(fg_lo or '—')} 至 {_esc(fg_hi or '—')}。</p>",
    ]

    radar_spec = ((801, "SOYBEANS", "大豆"),)
    esr_grid = [w for (w,) in c.execute("SELECT DISTINCT week_end FROM esr_weekly ORDER BY week_end")]
    radar_info = {}  # cn -> {light, since, fric, fbad, net4}
    for cc, g, cn in radar_spec:
        net = dict(c.execute(
            "SELECT week_end, net_sales FROM esr_weekly WHERE commodity_code=? AND country_code=5700",
            (cc,)).fetchall())

        def _fric(t):
            return not any(
                0 <= (_date.fromisoformat(t) - _date.fromisoformat(w)).days <= 28 and v and v > 0
                for w, v in net.items())

        w_now = esr_grid[-1] if esr_grid else None
        fric_now = bool(w_now) and _fric(w_now)
        since = None
        if fric_now:
            i = len(esr_grid) - 1
            while i >= 0 and _fric(esr_grid[i]):
                since = esr_grid[i]
                i -= 1
        weeks4 = set(esr_grid[-4:])
        net4 = sum(v for w, v in net.items() if w in weeks4 and v)
        frows = fgis_by_grain.get(g) or []
        fp = indicators.stats(frows, window=4).get("pct") if frows else None
        f_stale = bool(fgis_max and frows and (_date.fromisoformat(fgis_max) - _date.fromisoformat(frows[-1][0])).days > 70)
        f_bad = f_stale or (fp is not None and fp <= 15)
        if fric_now and since and (_date.fromisoformat(w_now) - _date.fromisoformat(since)).days >= 84:
            light = "🟠 停买持续"
        elif fric_now and f_bad:
            light = "🔴 摩擦信号"
        elif fric_now or f_bad:
            light = "🟡 单腿异常"
        else:
            light = "🟢 正常"
        radar_info[cn] = dict(light=light, since=since or "?", fric=fric_now, fbad=f_bad, net4=net4)

    fgis_figs = []
    for g, rows in sorted(fgis_by_grain.items()):
        if g != "SOYBEANS":
            continue
        s = indicators.stats(rows, window=4)
        w4 = rows[-4:]
        ly4 = sum(
            next((t for x, t in rows
                  if abs(_date.fromisoformat(x).toordinal() - (_date.fromisoformat(w).toordinal() - 364)) <= 14), 0.0)
            for w, _ in w4)
        cur4 = sum(t for _, t in w4)
        yoy = 100.0 * (cur4 - ly4) / ly4 if ly4 else None
        yoy_tag = ""
        if yoy is None and ly4 == 0 and len(rows) >= 9:
            pq = sum(t for _, t in rows[-13:-9])
            if pq >= 1000 and cur4 < 0.2 * pq:
                yoy = 100.0 * (cur4 - pq) / pq
                yoy_tag = "(较3个月前)"
        cn = FGIS_CN.get(g, g)
        note = f"最新 {s['latest_date']} = {indicators.fmt(s['latest_value'])} 吨/周"
        if s.get("pct") is not None:
            note += f" ｜ 分位 {s['pct']:.0f}%"
        note += f" ｜ 同比(近4周vs去年同窗) {indicators.fmt_yoy(yoy)}{yoy_tag} ｜ {s.get('status', '')}"
        dead = bool(fgis_max and (_date.fromisoformat(fgis_max) - _date.fromisoformat(rows[-1][0])).days > 70)
        t = (f"FGIS 对华周检 · {cn}"
             + (f"【⛔ 停流 止于 {rows[-1][0]}】" if dead
                else f"【{(s.get('status') or '').strip()} · {indicators.fmt(s.get('pct'), 0, '%')}】"))
        fig = _fig(rows, t, f"fgis_{g.lower()}.svg", note, zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)
        w4_keys = [w for w, _ in w4]
        tot4 = c.execute(
            f"SELECT SUM(tons) FROM fgis_weekly WHERE grain=? AND week_end IN ({','.join('?' * len(w4_keys))})",
            (g, *w4_keys)).fetchone()[0]
        share = 100.0 * cur4 / tot4 if tot4 else None
        fgis_figs.append((g, cn, s, share, fig))

    esr_figs, esr_data = [], {}
    for cc, fg_name, cn in radar_spec:
        hist = c.execute(
            "SELECT week_end, net_sales, outstanding FROM esr_weekly "
            "WHERE commodity_code=? AND country_code=5700 ORDER BY week_end", (cc,)).fetchall()
        if not hist:
            ever = c.execute(
                "SELECT 1 FROM esr_weekly WHERE commodity_code=? AND country_code=5700 AND market_year >= ? LIMIT 1",
                (cc, _date.today().year - 1)).fetchone()
            if ever:
                esr_data[fg_name] = dict(
                    cc=cc, cn=cn, ns=0, net4=0, out=0, ns8=[],
                    season_pct=_esr_season_pct(c, cc), win4=None)
            continue
        w, ns, out_v = hist[-1]
        unk = c.execute(
            "SELECT outstanding FROM esr_weekly WHERE commodity_code=? AND country_code=9990 AND week_end=?",
            (cc, w)).fetchone()
        unk_out = unk[0] if unk else 0
        net4 = sum(v or 0 for _, v, _ in hist[-4:])
        esr_data[fg_name] = dict(
            cc=cc, cn=cn, ns=ns or 0, net4=net4, out=out_v or 0,
            ns8=[(d, v or 0) for d, v, _ in hist[-8:]],
            season_pct=_esr_season_pct(c, cc), win4=_esr_win4(c, cc))
        if len(hist) > 30:
            otag = "【枯竭·停买】" if not out_v else f"【在手 {indicators.fmt(out_v)} 吨】"
            esr_figs.append((fg_name, _fig(
                [(d, o) for d, _, o in hist],
                f"ESR 未装船在手 · {cn}{otag}", f"esr_out_{fg_name.lower()}.svg",
                f"已签约未装船的在手订单——采购意愿的领先库存;最新 {w} = {indicators.fmt(out_v)} 吨"
                f"(未知目的地另有 {indicators.fmt(unk_out)})",
                zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)))
            ntag = ("【🚱 洗船周】" if (ns or 0) < 0 else
                    "【⚡ 尖峰周】" if net4 > 0 and (ns or 0) >= net4 else "")
            esr_figs.append((fg_name, _fig(
                [(d, n) for d, n, _ in hist],
                f"ESR 当周净签约 · {cn}(负值=洗船){ntag}", f"esr_ns_{fg_name.lower()}.svg",
                f"签约−取消的净额:正=新采购节奏,负=洗船/撤单;最新 {w} = {indicators.fmt(ns)} 吨",
                zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)))

    fg_by_g = {f[0]: f for f in fgis_figs}

    def _row_key(kv):
        f = fg_by_g.get(kv[0])
        return f[2].get("pct") if f and f[2].get("pct") is not None else 50

    ordered = sorted(esr_data.items(), key=_row_key)

    # L0: 横幅
    parts, alert = [], False
    for _, e in ordered:
        ri = radar_info.get(e["cn"], {})
        lite = ri.get("light", "")
        if "停买持续" in lite:
            parts.append(f"{e['cn']}结构性停买(自 {ri.get('since', '?')})")
        elif "摩擦" in lite:
            parts.append(f"🔴 {e['cn']}摩擦信号")
            alert = True
        elif (e["ns"] or 0) < 0:
            parts.append(f"{e['cn']}洗船 {e['ns'] / _WT:+.1f} 万吨")
        elif "正常" in lite and ri.get("net4"):
            parts.append(f"{e['cn']}采购正常(近4周 {ri['net4'] / _WT:+,.0f} 万吨)")
    banner_cls = "s6-banner--alert" if alert else ("s6-banner--surge" if not parts else "")
    out.append(
        f'<div class="s6-banner {banner_cls}">'
        f'<div class="s6-verdict"><span>⚡ 3秒结论:</span>'
        f'<span>{";".join(parts) or "全部正常"}</span></div></div>')

    # L1: 双腿矩阵
    mtx = ["<table><tr><th>品种 / 判定</th><th>周净签约(近8周微柱)</th>"
           "<th>在手未装 / 同季分位</th><th>物理装船(检验腿)</th><th>传导诊断</th></tr>"]
    for g, e in ordered:
        cn = e["cn"]
        ri = radar_info.get(cn, {})
        lite = ri.get("light", "—")
        pillc = ("cancel" if "摩擦" in lite else "struct" if "停买" in lite else
                 "warn" if "单腿" in lite or (e["ns"] or 0) < 0 else "ok")
        ps = e["season_pct"]
        f = fg_by_g.get(g)
        if f:
            fp = f[2].get("pct")
            last_fg = f[2].get("latest_value") or 0
            share = f[3]
            fg8 = [t for _, t in (fgis_by_grain.get(g) or [])[-8:]]
        else:
            fp, last_fg, share, fg8 = None, 0, None, []
        fric, fbad = ri.get("fric"), ri.get("fbad")
        chain = ('<span class="s6-pill s6-pill--cancel">双腿停流</span>' if (fric and fbad) else
                 '<span class="s6-pill s6-pill--warn">签约断流</span>' if fric else
                 '<span class="s6-pill s6-pill--warn">存量消耗</span>' if fbad else
                 '<span class="s6-pill s6-pill--ok">双腿顺畅</span>')
        ns8 = [v / _WT for _, v in e["ns8"]]
        ns_cls = "s6-neg" if (e["ns"] or 0) < 0 else ("s6-pos" if (e["ns"] or 0) > 0 else "s6-zero")
        w4 = e.get("win4")
        if w4 and w4["sum"] > 0:
            w4note = (f"<span class='note'>近4周净 {w4['sum'] / _WT:+,.1f} 万吨 · "
                      f"同窗 {w4['pct']:.0f}%·{w4['word']}"
                      + ("⚡同窗最高" if w4["top"] else "") + "</span>")
        elif w4:
            w4note = f"<span class='note'>近4周净 {w4['sum'] / _WT:+,.1f} 万吨·{w4['word']}</span>"
        else:
            w4note = f"<span class='note'>近4周净 {e['net4'] / _WT:+,.1f} 万吨</span>"
        pbar = (f"<br><span class='note'>同季 {ps}%<span class='s6-pbar'>"
                f"<i class='{'low' if ps <= 30 else 'high' if ps >= 70 else ''}' style='width:{ps}%;'></i>"
                f"</span></span>" if ps is not None else "<br><span class='note'>—</span>")
        mtx.append(
            f"<tr><td><b>{cn}</b><br><span class='s6-pill s6-pill--{pillc}'>{lite}</span></td>"
            f"<td><div class='s6-flex'><b class='{ns_cls}'>{e['ns'] / _WT:+,.1f}</b>"
            f"{_s6_spark(ns8)}</div>{w4note}</td>"
            f"<td class='s6-flex' style='display:block'>{e['out'] / _WT:,.1f} 万吨{pbar}</td>"
            f"<td><div class='s6-flex'><div><b>{last_fg / _WT:,.1f}</b> 万吨/周<br>"
            f"<span class='note'>4周分位 {f'{fp:.0f}%' if fp is not None else '—'} ｜ 占美 "
            f"{f'{share:.0f}%' if share is not None else '—'}</span></div>"
            f"{_spark_line(fg8)}</div></td>"
            f"<td>{chain}</td></tr>")
    mtx.append("</table>")
    out.append("".join(mtx))

    # L2 抽屉 1: 近 12 周全链对齐
    wk_rows = []
    for g, e in ordered:
        cc = e["cc"]
        wk = c.execute(
            "SELECT week_end, net_sales, outstanding, nextmy_outstanding FROM esr_weekly "
            "WHERE commodity_code=? AND country_code=5700 ORDER BY week_end DESC LIMIT 12", (cc,)).fetchall()
        wk_u = dict(c.execute(
            "SELECT week_end, net_sales FROM esr_weekly WHERE commodity_code=? AND country_code=9990", (cc,)))
        fg_d = dict(fgis_by_grain.get(g) or [])
        for w_end, ns, out_v, nmo in sorted(wk, reverse=True):
            wk_rows.append(
                f"<tr><td class='note'>{w_end}</td><td><b>{e['cn']}</b></td>"
                f"<td class='{'s6-neg' if (ns or 0) < 0 else 's6-pos' if ns else 's6-zero'}'>{(ns or 0) / _WT:+,.1f}</td>"
                f"<td class='note'>{(wk_u.get(w_end) or 0) / _WT:+,.1f}</td>"
                f"<td>{(out_v or 0) / _WT:,.1f}</td>"
                f"<td class='note'>{(nmo or 0) / _WT:,.1f}</td>"
                f"<td>{(fg_d.get(w_end) or 0) / _WT:,.1f}</td></tr>")
    if wk_rows:
        out.append(
            "<details><summary>📅 近 12 周全链对齐明细(周净签约×在手×FGIS 装船,按周并排跨源印证)</summary>"
            "<table><tr><th>周结束</th><th>品种</th><th>对华周净签约</th><th>未知周净</th>"
            "<th>在手未装</th><th>新季预售</th><th>FGIS 装船</th></tr>" + "".join(wk_rows) + "</table></details>")

    # L2 抽屉 2: 指标计算口径
    out.append(
        "<details><summary>🧭 指标计算口径</summary><ul>"
        "<li><b>状态胶囊</b>:签约腿异常=近 4 个发布周对华无正净签约;"
        "检验腿异常=FGIS 对华 4 周分位 ≤15% 或停流(>10 周无检验)——"
        "双腿 🔴 摩擦 / 单腿 🟡 / 无 🟢 / 红段 ≥12 周 🟠 停买持续。</li>"
        "<li><b>周净签约同窗分位</b>:近 4 周对华净签约(day-of-season 锚定 28 天窗,零活动周计 0)"
        "在历史各季同窗分布中的分位(中秩,并列计半)——≥70% 偏高 / 30-70 正常 / ≤30% 偏低 / "
        "⚡=严格破同窗纪录;4 周合计 <25 万吨=零星采购,不触发偏高。</li>"
        "<li><b>在手同季分位</b>:本季累计净签约在历史各季同进度累计的分布中的分位。</li>"
        "</ul></details>")

    # L2 抽屉 3: 序列图
    fig_order = [
        f[0] for f in sorted(
            (f for f in fgis_figs if f[0] in esr_data),
            key=lambda x: x[2].get("pct") if x[2].get("pct") is not None else 50)
    ]
    all_figs = []
    for g in fig_order:
        all_figs.append(fg_by_g[g][4])
        all_figs.extend(fig for fg_g, fig in esr_figs if fg_g == g)
    if all_figs:
        tagline = " · ".join(
            f"{esr_data[g]['cn']} {radar_info.get(esr_data[g]['cn'], {}).get('light', '—')}"
            for g in fig_order if g in esr_data)
        out.append(
            f"<details><summary>📊 {len(all_figs)} 张对华采购序列图"
            f"(异常在前,标题带状态;检验/在手/净签约 × 全史+近 6 月放大,4 周均线)——{tagline}</summary>"
            + "".join(all_figs) + "</details>")
    return out, esr_hi, fg_hi


def _render_psd(c, cfg, today):
    """§六、全球粮食供需与库存时钟（USDA PSD + WASDE 修订考古 + 滚动修订 + FAS circular）。"""
    def _load_cache(snap):
        cache = {}
        q = (c.execute("SELECT commodity, country, attribute, marketing_year, value "
                       "FROM psd_vintage WHERE snapshot_date=?", (snap,)) if snap
             else c.execute("SELECT commodity, country, attribute, marketing_year, value FROM psd_annual"))
        for com, ct, attr, my, val in q:
            cache.setdefault(com, {}).setdefault(ct, {}).setdefault(attr, {})[my] = val
        return cache

    def _s7_lit(pct, d, pct_only):
        if pct is None or (not pct_only and not (d is not None and d <= -0.3)):
            return None
        return "red" if pct <= 15 else ("org" if pct <= 35 else None)

    def _s7_cell(m, d, pct, pct_only, mid=""):
        if d is not None and abs(d) < 0.05:
            d = 0.0
        lit = _s7_lit(pct, d, pct_only)
        if m is None:
            return "<td class='s7-na'>—</td>"
        cls = f" s7-cell-{lit}" if lit else ""
        ptg = (f"<span class='s7-ptg{f' s7-ptg-{lit}' if lit else ''}'>分位{pct:.0f}%</span>"
               if pct is not None else "")
        bar = dtxt = ""
        if d is not None:
            if d < 0:
                bar = f"<div class='s7-bar-neg' style='width:{min(-d * 24.0, 48.0):.0f}%'></div>"
                tc = "s7-dt-neg"
            elif d > 0:
                bar = f"<div class='s7-bar-pos' style='width:{min(d * 24.0, 48.0):.0f}%'></div>"
                tc = "s7-dt-pos"
            else:
                tc = "s7-dt-0"
            dtxt = f"<span class='s7-dt {tc}'>{d:+.1f}月</span>"
        return (f"<td class='s7-cell{cls}'><div class='s7-top'><span class='s7-val'>{m:.1f}"
                f"<span class='s7-unit'>月</span></span>{ptg}</div>{mid}"
                f"<div class='s7-bar-row'><div class='s7-track'><div class='s7-zero'></div>"
                f"{bar}</div>{dtxt}</div></td>")

    def _psd_view(snap):
        cache = _load_cache(snap)

        def _pd(com, attr, ct="World"):
            return cache.get(com, {}).get(ct, {}).get(attr, {})

        def _excn_series(com):
            ts_d, st_d = _pd(com, "total_supply"), _pd(com, "ending_stocks")
            ts_cn, st_cn = _pd(com, "total_supply", "China"), _pd(com, "ending_stocks", "China")
            out_s = []
            for my in sorted(set(st_d) & set(ts_d)):
                try:
                    num = st_d[my] - st_cn.get(my, 0)
                    den = (ts_d[my] - ts_cn.get(my, 0)) - num
                    if den > 0 and num:
                        out_s.append((my, 12.0 * num / den))
                except TypeError:
                    pass
            return out_s

        def _mo_series(com, ct):
            ct_d = cache.get(com, {}).get(ct, {})
            st_d = ct_d.get("ending_stocks", {})
            if not st_d:
                return []
            if ct == "World":
                out_m = []
                for my in sorted(st_d):
                    cons = _psd_cons(ct_d, my)
                    if st_d[my] is not None and cons is not None and cons > 0:
                        out_m.append((my, 12.0 * st_d[my] / cons))
                return out_m
            ts_d = ct_d.get("total_supply", {})
            return [(my, 12.0 * st_d[my] / (ts_d[my] - st_d[my]))
                    for my in sorted(set(st_d) & set(ts_d))
                    if None not in (st_d[my], ts_d[my]) and ts_d[my] - st_d[my] > 0]

        psd_items = []
        for e in cfg.get("psd", []):
            wser = _psd_stu_series(cache.get(e["id"], {}))
            if not wser:
                continue
            my = wser[-1][0]
            excn_pairs = _excn_series(e["id"])
            excn_hist = [v for _, v in excn_pairs]
            excn_m = dict(excn_pairs).get(my)
            psd_items.append({
                "id": e["id"], "name": e["name"], "my": my, "wser": wser,
                "excn": excn_m, "excn_hist": excn_hist,
                "excn_pct": (indicators.percentile_of(excn_m, excn_hist)
                             if excn_m and len(excn_hist) >= 6 else None),
            })
        psd_my = max((it["my"] for it in psd_items), default=None)
        psd_first = min((it["wser"][0][0] for it in psd_items), default="—")
        by_id = {it["id"]: it for it in psd_items}
        cols = [e["id"] for e in cfg.get("psd", []) if e["id"] in by_id]
        cn_of = {x: by_id[x]["name"] for x in cols}

        def _render_cell(pairs, pct_only, spark=False):
            if not pairs:
                return _s7_cell(None, None, None, pct_only)
            ms = [v for _, v in pairs]
            m, d = ms[-1], (ms[-1] - ms[-2] if len(ms) > 1 else None)
            pct = indicators.percentile_of(m, ms[:-1]) if len(ms) >= 6 else None
            mid = ""
            if spark and len(ms) >= 4:
                lit = _s7_lit(pct, d, True)
                col = ("#dc2626" if lit == "red" else "#d97706" if lit == "org"
                       else "#10b981" if (pct is not None and pct >= 80) else "#64748b")
                mid = f"<div class='s7-spark'>{_spark_line(ms, w=100, h=24, stroke=col, dot=True)}</div>"
            return _s7_cell(m, d, pct, pct_only, mid)

        def _excn_cell(x):
            it = by_id[x]
            m, hist, pct = it["excn"], it["excn_hist"], it["excn_pct"]
            if m is None or not hist:
                return _s7_cell(None, None, None, True)
            return _s7_cell(m, (hist[-1] - hist[-2] if len(hist) > 1 else None), pct, True)

        mtx = [
            "<div class='s7-wrap'><table class='s7'><tr><th style='width:158px'>视角 / 粮仓</th>"
            + "".join(f"<th>{cn_of[x]}<br><span class='note'>{psd_my} 季末结转</span></th>" for x in cols)
            + "</tr><tr><td class='s7-cty s7-cty-world'>🌍 世界<span class='s7-badge'>仅消费分母</span></td>",
            *(_render_cell(_mo_series(x, "World"), True, spark=True) for x in cols),
            "</tr><tr><td class='s7-cty s7-cty-agg'>全球(除中国)<span class='s7-badge'>可贸易</span></td>",
            *(_excn_cell(x) for x in cols),
            f"</tr><tr class='s7-grp'><td colspan='{1 + len(cols)}'>▼ 主要可贸易粮仓(分母=国内消费+出口)</td></tr>",
        ]
        for code, cn, badge in _GRAN_B:
            mtx.append(f"<tr><td class='s7-cty'>{cn}<span class='s7-badge'>{badge}</span></td>"
                       + "".join(_render_cell(_mo_series(x, code), False) for x in cols) + "</tr>")
        mtx.append(f"<tr class='s7-grp'><td colspan='{1 + len(cols)}'>▼ 政策市与战略缓冲池"
                   "(库存哲学不同于商业粮仓:受出口管制/收储政策主导,高库存≠国际可贸易余量)</td></tr>")
        for code, cn, badge in _GRAN_C:
            mtx.append(f"<tr><td class='s7-cty s7-cty-pol'>{cn}<span class='s7-badge'>{badge}</span></td>"
                       + "".join(_render_cell(_mo_series(x, code), False) for x in cols) + "</tr>")
        mtx.append(f"<tr class='s7-grp'><td colspan='{1 + len(cols)}'>▼ 棕榈油主产国(出口政策市;热带纯进口列已静音)</td></tr>")
        for code, cn, badge, allow in _GRAN_D:
            mtx.append(f"<tr><td class='s7-cty'>{cn}<span class='s7-badge'>{badge}</span></td>"
                       + "".join(_render_cell(_mo_series(x, code), False) if x in allow
                                 else "<td class='s7-na'>—</td>" for x in cols) + "</tr>")
        mtx.append("</table></div>")
        return psd_items, psd_my, psd_first, "".join(mtx)

    snap_dates = [r[0] for r in c.execute("SELECT DISTINCT snapshot_date FROM psd_vintage ORDER BY snapshot_date")]
    win = _wasde_window(cfg, snap_dates) if snap_dates else None
    sync = None
    if win and win["base"] and win["r"]:
        a_cur = _wasde_rel_avail(win["r"])
        a_next = _wasde_rel_avail(win["pending"]) if win["pending"] else None
        for s in snap_dates:
            if s < a_cur:
                continue
            if a_next and s >= a_next:
                break
            if c.execute(
                    "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity AND b.attribute=a.attribute "
                    "AND b.country=a.country AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.value <> b.value", (win["base"], s)).fetchone()[0]:
                sync = s
                break

    psd_live = _psd_view(None) if sync else None
    psd_items, psd_my, psd_first, mtx_html = _psd_view(sync)
    pend_n = (c.execute(
        "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
        "ON b.snapshot_date=? AND b.commodity=a.commodity AND b.attribute=a.attribute "
        "AND b.country=a.country AND b.marketing_year=a.marketing_year "
        "WHERE a.snapshot_date=? AND a.marketing_year=? "
        "AND a.value <> b.value AND ABS(a.value - b.value) >= ABS(b.value) * 0.001",
        (win["last"], sync, psd_my)).fetchone()[0] if (sync and win and psd_my) else 0)

    out = [
        "<h2 id='s6'>六、全球粮食供需与库存时钟</h2>"
        "<p class='note'>数据来源:USDA PSD。</p>"
        f"<p class='note'>数据窗口:{psd_first} 至 {psd_my} 营销年(WASDE 月度修订)。</p>",
        mtx_html,
        f"<p class='note'>各列={psd_my or '—'} 营销年季末结转——季末日期随国家而异,"
        "南半球(巴/阿/澳)错约半年,勿与北半球行比水平。"
        "格内:主数=<b>可撑月数</b>,「分位%」=自身历史分位,微柱=较上年增减"
        "(左<b>绿</b>=变薄·利多/右<b>红</b>=变厚·利空);红/橙格=分位告警,"
        "正常格静默,非主产格「—」。🌍世界行折线=全窗走势,分母=全球国内消费;"
        "「全球(除中国)」=剔国储后的可贸易缓冲。</p>",
    ]
    if sync and win:
        out.append(f"<p class='note'>本矩阵锚={win['v1']} 月 WASDE 定稿快照({sync});"
                   "其后的 PSD 滚动修订见下方对应节。</p>")

    # WASDE 修订考古
    if snap_dates:
        if win and win["base"]:
            v0l = f"{win['v0']} 月 WASDE" if win["v0"] else "归档前基线"
            out.append(f"<h3>WASDE 修订考古:{v0l} → {win['v1']} 月 WASDE 改了什么</h3>")
        elif win:
            out.append(f"<h3>WASDE 修订考古:待 {win['pending']} WASDE 开窗</h3>")
        else:
            out.append("<h3>WASDE 修订考古:待配置发布日历</h3>")
    if win and win["base"]:
        d0, d1 = win["base"], sync
        if d1 is None:
            out.append(
                f"<p class='note'>⏸ <b>月度修订幅度表:待数据</b>——<b>{win['v1']} 月 WASDE</b> "
                f"已于 {win['r']} 发布,发布前基线 {d0} 之后尚未检测到数值变更快照:PSD 接口随发布更新偶有延后"
                "(数小时至数日),每日 collect 检测到变更即追加当日快照,数值入档当天本表自动出现。</p>")
        else:
            v_cache = {d0: _load_cache(d0), d1: _load_cache(d1)}

            def _vat(cid, ct, attr, sd):
                return v_cache[sd].get(cid, {}).get(ct, {}).get(attr, {}).get(psd_my)

            def _dpct(a_, b_):
                return (100.0 * (b_ - a_) / a_) if (a_ is not None and b_ is not None and a_) else None

            def _rv(v, unit="", cap=3):
                if v is None:
                    return "—"
                for p in range(1, cap + 1):
                    if round(abs(v), p) >= 10 ** -p:
                        return f"{v:+.{p}f}{unit}"
                return "持平"

            def _mo_at(cid, ct, sd):
                ct_d = v_cache[sd].get(cid, {}).get(ct, {})
                st_ = ct_d.get("ending_stocks", {}).get(psd_my)
                cons_ = _psd_cons(ct_d, psd_my)
                return (12.0 * st_ / cons_) if (st_ is not None and cons_ is not None and cons_ > 0) else None

            rv_rows = ["<table><tr><th>品种</th><th>产量修订</th><th>期末库存修订</th>"
                       "<th>可撑月数修订</th><th>解读</th></tr>"]
            for cid, nm, ct in ([(it["id"], it["name"], "World") for it in psd_items]
                                + [("rice", "稻米(印度)", "India"), ("wheat", "小麦(印度)", "India")]):
                dp = _dpct(_vat(cid, ct, "production", d0), _vat(cid, ct, "production", d1))
                ds = _dpct(_vat(cid, ct, "ending_stocks", d0), _vat(cid, ct, "ending_stocks", d1))
                m0v, m1v = _mo_at(cid, ct, d0), _mo_at(cid, ct, d1)
                dm = (m1v - m0v) if (m0v is not None and m1v is not None) else None
                notes = []
                if ds is not None and abs(ds) >= 3:
                    notes.append("⚠️ 库存大修订")
                if dp is not None and abs(dp) >= 1:
                    notes.append("⚠️ 产量大修订")
                if ds is not None and abs(ds) < 1 and (dp is None or abs(dp) < 0.3):
                    notes.append("基本持平")
                rv_rows.append(
                    f"<tr><td>{nm}</td><td>{_rv(dp, '%')}</td><td>{_rv(ds, '%')}</td>"
                    f"<td>{_rv(dm, ' 月', cap=2)}</td><td class='note'>{'，'.join(notes) or '—'}</td></tr>")
            rv_rows.append("</table>")
            out.append("".join(rv_rows))
    elif snap_dates:
        if win is None:
            out.append("<p class='note'>⏸ <b>月度修订幅度表:待命</b>——config 缺 wasde_release_dates"
                       "(USDA 官方发布日历;每年 12 月补充次年日程)。</p>")
        else:
            if win["pending"]:
                stat = "已发布、待 PSD 数值入档" if win["pending"] <= today.isoformat() else "待发布"
                pend = f"下一版 {win['pending']} WASDE({stat})"
                nb = max((s for s in snap_dates if s < _wasde_rel_avail(win["pending"])), default=None)
            else:
                pend, nb = "日历已尽——请补次年发布日程(USDA 每年 12 月)", None
            out.append(
                f"<p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照({snap_dates[0]}→{snap_dates[-1]})"
                f"均在最近一次发布之后,无发布前基线可比;{pend}"
                + (f",发布前基线 {nb} 已在档" if nb else "")
                + "。数值变更快照入档当天本表自动出现;窗口锚定官方发布日历。</p>")

    # PSD 滚动修订
    if win and win["r"]:
        if not sync:
            out.append(f"<p class='note'>⏸ <b>PSD 滚动修订:待数据</b>——{win['v1']} 月 WASDE 定稿值尚未在 PSD 入库"
                       "(同步延后数小时至数日),定稿锚建立后本表自动出现。</p>")
        else:
            ptail = f"(待 {win['pending'][:7]} 月 WASDE 验证)" if win["pending"] else ""
            out.append(f"<h3>PSD 滚动修订:依据当前 PSD,较 {win['v1']} 月 WASDE 定稿{ptail}</h3>")
            com_cn = {it["id"]: it["name"] for it in psd_items}
            batches = []
            ss = [s for s in snap_dates if sync < s <= win["last"]]
            for idx, s in enumerate(ss):
                sp = sync if idx == 0 else ss[idx - 1]
                movers = c.execute(
                    "SELECT a.commodity, a.country, a.attribute, 100.0*(a.value-b.value)/b.value AS pct "
                    "FROM psd_vintage a JOIN psd_vintage b ON b.snapshot_date=? AND b.commodity=a.commodity "
                    "AND b.attribute=a.attribute AND b.country=a.country AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.marketing_year=? "
                    "AND a.attribute IN ('production','ending_stocks','imports','exports') AND b.value <> 0 "
                    "AND ABS(a.value-b.value) >= ABS(b.value)*(CASE WHEN a.country='World' THEN 0.03 ELSE 0.10 END) "
                    "ORDER BY (a.country<>'World'), ABS(a.value-b.value)/ABS(b.value) DESC LIMIT 12",
                    (sp, s, psd_my)).fetchall()
                n_all = c.execute(
                    "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity AND b.attribute=a.attribute "
                    "AND b.country=a.country AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.value <> b.value", (sp, s)).fetchone()[0]
                if movers:
                    by_com = {}
                    for com, ct, at, _ in movers:
                        by_com.setdefault(com, {}).setdefault(_CTY_CN.get(ct, ct), []).append(_ATTR_CN.get(at, at))
                    parts = [
                        f"{com_cn.get(k, k)}——" + "、".join(f"{ct}({'/'.join(ats)})" for ct, ats in v.items())
                        for k, v in by_com.items()]
                    batches.append(f"📄 {s}:" + ";".join(parts))
                elif n_all:
                    batches.append(f"📄 {s} 批次:仅历史营销年微调({n_all} 行)")
            out.append(f"<p class='note'>{'<br>'.join(batches)}</p>" if batches
                       else "<p class='note'>📋 当前 PSD 与定稿一致,无滚动修订。</p>")
            if psd_live and pend_n:
                out.append("<p class='note'>下表=同一矩阵,数据源切换为当前 PSD(数据库最新状态,含未发布修订):</p>")
                out.append(psd_live[3])
    else:
        out.append(f"<p class='note'>📅 WASDE 修订轨迹归档已启用(现有快照 {len(snap_dates)} 份)——"
                   "每月首采与数值变更自动追加;自第二份起此处显示<b>「月度修订幅度表」</b>。</p>")

    # USDA 官方报告（FAS circular）
    cir_all = c.execute("SELECT series, published FROM circular_issue ORDER BY published DESC, series").fetchall()
    out.append("<h3>USDA 官方报告(FAS circular)</h3>")
    if cir_all:
        cir_cut = (today - _td(days=7)).isoformat()
        latest = {}
        for s_, pub in cir_all:
            latest.setdefault(s_, pub)
        cir_rows = sorted(latest.items(), key=lambda kv: (kv[1] >= cir_cut, kv[1]), reverse=True)
        out.append("<table><tr><th>发布</th><th>系列</th><th>原文</th></tr>")
        for s_, pub in cir_rows:
            s_safe = re.sub(r"[^A-Za-z0-9_-]", "", str(s_))
            out.append(
                f"<tr><td class='note'>{_esc(pub)}{' 🆕' if pub >= cir_cut else ''}</td>"
                f"<td>{_esc(_CIR_CN.get(s_, s_))}</td>"
                f"<td><a href='https://apps.fas.usda.gov/psdonline/circulars/{s_safe}.pdf' "
                "target='_blank' rel='noopener noreferrer'>源站 PDF</a></td></tr>")
        out.append("</table><p class='note'>🆕=近 7 日新刊;每系列常驻一行最新刊;链接直达源站当前期"
                   "(同名 URL 每期覆盖,历史期不存档)。节奏:月刊族随每月 WASDE(10-12 日),糖报 5/11 月半年刊。</p>")
    else:
        out.append("<p class='note'>circular 归档待采集(src-usda collect_circulars)。</p>")
    return out, snap_dates, cir_all


def _ukr_bonds_table(conn):
    """生成乌克兰主权债（2029/2035）交易所日收盘与近 4 周涨跌 HTML 表格。"""
    rows = []
    for sid, label in (("UKRBOND_2029D", "2029"), ("UKRBOND_2035D", "2035")):
        hist = conn.execute(
            "SELECT date, price FROM bond_daily WHERE series_id=? AND price IS NOT NULL ORDER BY date",
            (sid,)).fetchall()
        if len(hist) < 2:
            continue
        d, price = hist[-1]
        tgt = (_date.fromisoformat(d) - _td(days=28)).isoformat()
        cands = [r for r in hist if r[0] <= tgt]
        base = cands[-1][1] if cands else hist[0][1]
        chg4w = (100.0 * (price - base) / base) if base else None
        rows.append(f"<tr><td>乌债 {label}</td><td>{d}</td><td>{price:.1f}</td>"
                    f"<td>{indicators.fmt_yoy(chg4w)}</td></tr>")
    if not rows:
        return ""
    return "<table><tr><th>债券</th><th>最新收盘</th><th>价格(美分)</th><th>近4周</th></tr>" + "".join(rows) + "</table>"


def _render_news_and_bonds(conn, c, cfg, today):
    """§七、事件守望与乌主权债。"""
    try:
        nw_days = int((cfg.get("newswatch") or {}).get("days", 30))
    except (TypeError, ValueError):
        nw_days = 30
    nw_since = (today - _td(days=nw_days)).isoformat()
    nw_rows = c.execute(
        "SELECT published, title, title_cn, publisher, link FROM news_event "
        "WHERE published >= ? ORDER BY published DESC", (nw_since + "T00:00",)).fetchall()
    out = ["<h2 id='s7'>七、事件守望与乌主权债</h2>"]
    if nw_rows:
        out.append("<table><tr><th>时间</th><th>事件(点击标题读原文)</th><th>来源</th></tr>")
        for pub, title, title_cn, publisher, link in nw_rows:
            t_show = (title_cn or "").split(" - ")[0] or (title or "").split(" - ")[0]
            out.append(
                f"<tr><td class='note'>{_esc((pub or '')[5:10])}</td>"
                f"<td><a href='{_esc(_safe_url(link))}' target='_blank' rel='noopener noreferrer'>"
                f"{_esc(t_show)}</a></td><td class='note'>{_esc(publisher)}</td></tr>")
        out.append("</table>")
    else:
        out.append("<p>数据待积累:需要 config newswatch 配置并运行一次采集;窗口内无白名单事件时自动收起。</p>")

    charts.generate(conn, charts_dir=CHARTS)
    bond_tbl = _ukr_bonds_table(conn)
    out.append("<h3>乌主权债</h3>")
    out.append(bond_tbl or "<p class='note'>乌债数据待采集(src-ukrbonds MI 日频腿)。</p>")
    for slug, cap in (("ukr_bond_full", "全史 2024-09 上市起"), ("ukr_bond_6m", "近6月")):
        if (CHARTS / f"{slug}.svg").exists():
            out.append(
                f"<figure><img src='charts/{slug}.svg' loading='lazy' alt='乌主权债 2029/2035 价格·{cap}'>"
                f"<figcaption>乌主权债 2029/2035 价格·{cap}</figcaption></figure>")
    return out


def _render_freshness_clock(c, today, cp_max, pt_max, tn_max, fg_hi, esr_hi, snap_dates, cir_all):
    """§八、生成时钟与数据源发布状态。"""
    def _mx(sql):
        try:
            r = c.execute(sql).fetchone()
            return str(r[0]) if r and r[0] else None
        except Exception:  # noqa: BLE001
            return None

    def _d9(s):
        try:
            return _date.fromisoformat((s or "")[:10])
        except ValueError:
            return None

    def _lag(actual, ok, wait, wait_txt="待发布"):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        lag = (today - a).days
        return "✅ 已更新" if lag <= ok else (f"⏳ {wait_txt}" if lag <= wait else "⚠️ 滞后(查采集)")

    def _last_dow(dow):
        d = today - _td(days=1)
        return d - _td(days=(d.weekday() - dow) % 7)

    def _weekly(actual, exp_dow, grace_txt):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        exp = _last_dow(exp_dow)
        return "✅ 已更新" if a >= exp else (f"⏳ {grace_txt}" if a >= exp - _td(days=7) else "⚠️ 滞后(查采集)")

    def _monthly(actual, back_ok):
        try:
            a = _date(int(actual[:4]), int(actual[5:7]), 1)
        except (ValueError, TypeError):
            return "⚠️ 无数据"
        if a >= _month_floor(today, back_ok):
            return "✅ 已更新"
        return "⏳ 待发布" if a >= _month_floor(today, back_ok + 1) else "⚠️ 滞后(查采集)"

    def _psd_stat(actual):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        if a >= _month_floor(today, 0):
            return "✅ 已更新"
        if 10 <= today.day <= 12:
            return "⏳ WASDE 窗口(10-12 日),待发布"
        if today.day >= 13:
            return "⚠️ 滞后(查采集)"
        return "✅ 已更新" if a >= _month_floor(today, 1) else "⚠️ 滞后(查采集)"

    def _fgis_stat(actual):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        exp = _last_dow(0) - _td(days=4)
        return "✅ 已更新" if a >= exp else ("⏳ 待周一覆盖更新" if a >= exp - _td(days=7) else "⚠️ 滞后(查采集)")

    psd_max = snap_dates[-1] if snap_dates else None
    cir_max = cir_all[0][1] if cir_all else None
    nw_max = _mx("SELECT MAX(published) FROM news_event")
    bd_max = _mx("SELECT MAX(date) FROM bond_daily WHERE series_id LIKE '%D'")
    fr_max = _mx("SELECT MAX(date) FROM freight_daily")
    kf_max = _mx("SELECT MAX(period) FROM korea_flash")
    mt_max = _mx("SELECT MAX(month) FROM korea_motie")
    kc_max = _mx("SELECT MAX(month) FROM korea_kcs_monthly")
    tw_max = _mx("SELECT MAX(date) FROM partner_monthly WHERE country='TW'")
    twi_max = _mx("SELECT MAX(month) FROM tw_item")
    vn_max = _mx("SELECT MAX(date) FROM partner_monthly WHERE country='VN'")
    vnf_max = _mx("SELECT MAX(month) FROM vn_fast_monthly")
    vi_max = _mx("SELECT MAX(month) FROM vn_item_monthly")

    src_rows = (
        ("IMF PortWatch · 海峡通行", "日度发布,滞后 8-10 天", cp_max, _lag(cp_max, 11, 15), "§一"),
        ("IMF PortWatch · 港口活动", "日度,滞后 8-10 天(港口层常再慢 1-2 天)", pt_max, _lag(pt_max, 13, 17), "§二"),
        ("IMF PortWatch · 港口静态属性", "静态全量,空表或回填时刷新", None, "✅ 静态", "§二"),
        ("IMF TradeNow · 国别物量", "月度:M 月数据约 M+1 月下旬发布", tn_max, _monthly(tn_max, 2), "§三"),
        ("USDA FGIS · 出口检验周报", "周度:数据周四截止,周一覆盖更新,滞后约 4 天", fg_hi, _fgis_stat(fg_hi), "§五"),
        ("USDA FAS · 出口销售周报(ESR)", "周度:周四 08:30 ET(北京 21:30)当日可得",
         esr_hi, _weekly(esr_hi, 3, "待发布/待采集(周四)"), "§五"),
        ("USDA PSD · 供需平衡(WASDE)", "月度:10-12 日发布;数值变更日追加快照", psd_max, _psd_stat(psd_max), "§六"),
        ("USDA FAS · 官方报告 circular", "月刊族随 WASDE 日出品;糖报 5/11 月半年刊(稀疏属正常)",
         cir_max, _lag(cir_max, 40, 46, "半年刊/月刊间隔"), "§六"),
        ("Google News · 政策哨兵", "日度(受限网络需代理)", nw_max, _lag(nw_max, 1, 2), "§七"),
        ("Markets Insider · 乌债日频收盘", "日度:交易日收盘(周末/美债假日跳空属正常;受限网络需代理)",
         bd_max, _lag(bd_max, 1, 4, "周末/假日窗"), "§七"),
        ("新浪财经 · 航贸运价指数(波罗的海族转载)", "工作日发布,当日可得(直连免 Key)",
         fr_max, _lag(fr_max, 1, 4, "周末/假日窗"), "§一"),
        ("韩国关税厅 · 旬报快报", "旬度:1-10/1-20/全月,段后 1-2 天(直连)", kf_max, _lag(kf_max, 12, 22), "§九"),
        ("韩国 MOTIE · 月报结构", "月度:次月 1-2 日发布上月(直连)", mt_max, _monthly(mt_max, 1), "§九"),
        ("韩国 KCS · HS6/品目/国别月度", "月度:T+6 周,2-3 月回刷上年修订(直连免 Key)", kc_max, _monthly(kc_max, 2), "§九"),
        ("台湾 MOF · 月度进出口", "月度:7-8 日发布上月(受限网络需代理)", tw_max, _monthly(tw_max, 1), "§九"),
        ("台湾 MOF · 品目级(Table 6-9)", "月度:随月度新闻稿同步发布(受限网络需代理)", twi_max, _monthly(twi_max, 1), "§九"),
        ("越南 NSO · 月度进出口(E 表/快报补位)", "月度:月末发初步值,次月修订覆盖(直连)", vn_max, _monthly(vn_max, 1), "§九"),
        ("越南 NSO · 越语站快报(M+6)", "月度:次月约 6 日发布上月(直连)", vnf_max, _monthly(vnf_max, 1), "§九"),
        ("越南 NSO · 品目表(E04-E07)", "月度:较总量表滞后约 1 个月(直连)", vi_max, _monthly(vi_max, 2), "§九"),
    )
    return [
        "<h2 id='s8'>八、生成时钟与数据源发布状态</h2>"
        "<table><tr><th>数据源</th><th>发布节奏</th><th>数据至</th><th>状态</th><th>消费节区</th></tr>"
        + "".join(
            f"<tr><td>{n}</td><td class='note'>{r}</td><td class='note'>{(v or '—')[:10]}</td>"
            f"<td>{st}</td><td class='note'>{sec}</td></tr>"
            for n, r, v, st, sec in src_rows)
        + "</table>"
        "<p class='note'>状态口径:✅ 已更新=数据至落在发布节奏预期内;"
        "⏳=落后但仍在节奏窗口内(等待发布/覆盖更新/正常稀疏,如每月 10-12 日 WASDE 窗口);"
        "⚠️ 滞后=超出节奏窗口——采集失败或上游断流,按 tp-collect 排查。"
        "发布节奏为 USDA/IMF 长年惯例而非官方实时日程,节假日挪期会使 ⏳ 偶现,连续 ⚠️ 才是故障。</p>",
    ]


# ---- 主构建入口 ----

def build(conn, cfg):
    today = _date.today()
    tn_max = conn.execute("SELECT MAX(date) FROM wto_monthly WHERE series_id LIKE 'TN_%'").fetchone()[0]
    tn_min = conn.execute("SELECT MIN(date) FROM wto_monthly WHERE series_id LIKE 'TN_%'").fetchone()[0] or "2019-01"
    cp_max, cp_min = conn.execute("SELECT MAX(date), MIN(date) FROM chokepoints_daily").fetchone()
    pt_max, pt_min = conn.execute("SELECT MAX(date), MIN(date) FROM ports_daily").fetchone()
    cp_edge, pt_edge = cp_max or today.isoformat(), pt_max or today.isoformat()
    cp_min, pt_min = cp_min or _IMF_START, pt_min or _IMF_START
    zoom6 = (today - _td(days=183)).isoformat()
    zoom6m = _month_floor(today, 6).strftime("%Y-%m")

    ROOT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(exist_ok=True)
    DATA.mkdir(exist_ok=True)
    c = conn.cursor()
    anomalies = []

    html = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<meta name='color-scheme' content='light'>"
        "<meta http-equiv='Content-Security-Policy' "
        "content=\"default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline';\">"
        "<title>贸易现实控制台</title><style>" + CONSOLE_CSS + _eastasia.EASTASIA_CSS + "</style></head><body>"
        "<h1>贸易现实控制台</h1>",
        f"<p>生成时间(UTC):{_dtm.datetime.now(_dtm.timezone.utc):%Y-%m-%d %H:%M}</p>",
        "<nav class='topnav' aria-label='章节目录'>"
        "<a href='#s1'>一、海峡与运价</a><a href='#s2'>二、中国港口</a>"
        "<a href='#s3'>三、国别物量</a><a href='#anomaly'>四、异常聚焦</a>"
        "<a href='#s5'>五、对华粮食</a><a href='#s6'>六、全球供需</a>"
        "<a href='#s7'>七、事件与乌债</a><a href='#s8'>八、发布状态</a>"
        "<a href='#eastasia'>九、东亚晴雨表</a>"
        "<a class='tn-sub' href='#ea-kr'>九.1 韩</a>"
        "<a class='tn-sub' href='#ea-tw'>九.2 台</a>"
        "<a class='tn-sub' href='#ea-vn'>九.3 越</a></nav>",
    ]
    idx_after_overview = len(html)

    html.extend(_export_csvs(c))
    html.extend(_render_chokepoints_and_freight(c, cfg, cp_min, cp_edge, zoom6, anomalies))
    html.extend(_render_ports(conn, c, cfg, today, pt_min, pt_edge, zoom6))
    html.extend(_render_tradenow(c, cfg, tn_min, tn_max, zoom6m, anomalies))
    anom_html, tn_anoms, cp_anoms = _render_anomalies(cp_min, cp_edge, tn_min, tn_max, anomalies)
    html.extend(anom_html)
    grain_html, esr_hi, fg_hi = _render_china_grain(c, zoom6)
    html.extend(grain_html)
    psd_html, snap_dates, cir_all = _render_psd(c, cfg, today)
    html.extend(psd_html)
    html.extend(_render_news_and_bonds(conn, c, cfg, today))
    html.extend(_render_freshness_clock(c, today, cp_max, pt_max, tn_max, fg_hi, esr_hi, snap_dates, cir_all))

    try:
        html.append(_eastasia.render_section(conn, cfg, CHARTS))
    except Exception as e:  # noqa: BLE001 §九 为独立大板块：半份数据/上游改版不得拖垮其余八节
        print(f"[reality-console][WARN] §九 东亚板块渲染异常,已降级为提示: {type(e).__name__}: {e}")
        html.append(
            "<h2 id='eastasia'>九、东亚外贸晴雨表（韩国·台湾·越南）</h2>"
            f"<p class='warnline'>⚠️ 东亚板块本次渲染失败({type(e).__name__}),"
            "其余节区不受影响;按 tp-collect 排查后重新生成。</p>")

    html.append("</body></html>")
    html.insert(
        idx_after_overview,
        f"<p class='warnline'>⚠️ <b>异常聚焦:</b>国家贸易量极端 {len(tn_anoms)} 项"
        f" ｜ 海峡极端 {len(cp_anoms)} 项 ——<a href='#anomaly'>直达「四、异常聚焦」</a></p>")
    html.insert(idx_after_overview + 1, _delta_section(conn))

    (ROOT / "index.html").write_text("\n".join(html), encoding="utf-8")
    n_svg = len(list(CHARTS.glob("*.svg")))
    print(f"[reality-console] index.html + {n_svg} 张图 + {len(list(DATA.glob('*.csv')))} 个 CSV → {ROOT}")


if __name__ == "__main__":
    cfg = json.load(open(db.REPO_ROOT / "config.json", encoding="utf-8"))
    conn = db.connect()
    try:
        build(conn, cfg)
    finally:
        conn.close()
