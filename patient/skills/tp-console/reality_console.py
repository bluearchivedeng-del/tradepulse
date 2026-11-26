#!/usr/bin/env python3
"""贸易现实控制台生成器：读取 SQLite 现役表，输出 reality_console/index.html、charts/*.svg 与 data/*.csv。"""
import csv
import html as _html
import json
import re
import sys
import datetime as _dtm
from datetime import date as _date, timedelta as _td
from pathlib import Path
from urllib.parse import urlparse as _urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from tp import charts, db, indicators, portwatch, report as _report  # noqa: E402

ROOT = db.REPO_ROOT / "reality_console"
CHARTS = ROOT / "charts"
DATA = ROOT / "data"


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

# FGIS 品种英文名到中文映射
FGIS_CN = {"SOYBEANS": "大豆", "CORN": "玉米", "WHEAT": "小麦",
           "SORGHUM": "高粱", "BARLEY": "大麦", "CANOLA": "油菜籽",
           "OATS": "燕麦", "FLAXSEED": "亚麻籽", "SUNFLOWER": "葵花籽",
           "MIXED": "混合谷"}


def _stats_note(rows=None, window=7, seasonal=False, unit="", st=None):
    s = st if st is not None else indicators.stats(rows, window=window, seasonal=seasonal)
    if not s.get("latest_date"):
        return "无数据"
    parts = [f"最新 {s['latest_date']} = {indicators.fmt(s['latest_value'], 1)}{unit}"]
    if s.get("pct") is not None:
        parts.append(f"分位 {s['pct']:.0f}%")
        parts.append(f"同比 {indicators.fmt_yoy(s.get('yoy'))}")
        parts.append(s.get("status", ""))
    else:
        parts.append(s.get("status", ""))
    return " ｜ ".join(parts)


def _reg(anoms, cat, title, st, fig_html, pri=0):
    """登记 🔴 极端序列供异常聚焦区复用（pri=0 为硬信号，pri=1 为矿煤混杂国降级）。"""
    status = st.get("status", "")
    if "🔴" in status:
        pct = st.get("pct")
        anoms.append({"pri": pri,
                      "dev": -abs((pct if pct is not None else 50) - 50),
                      "cat": cat, "title": title, "st": st, "fig": fig_html})


def _fig(rows, title, fname, note, zoom_cutoff=None, zoom_label=None,
         ma_window=7):
    """画主图 + 可选的近窗放大图(同一数据截尾,便于看清最近发生的事)。"""
    blocks = []
    p = CHARTS / fname
    if charts.line_chart(rows, title, p, unit=""):
        blocks.append(
            f"<figure><figcaption><b>{title}</b><br>"
            f"<span class='note'>{note}</span></figcaption>"
            f"<img src='charts/{p.name}' loading='lazy'></figure>")
    else:
        blocks.append(f"<figure><figcaption><b>{title}</b><br>"
                      f"<span class='note'>{note}(数据不足未绘图)</span>"
                      f"</figcaption></figure>")
    if zoom_cutoff:
        zrows = [(d, v) for d, v in rows if d >= zoom_cutoff]
        zname = fname.replace(".svg", "_zoom.svg")
        zp = CHARTS / zname
        if charts.line_chart(zrows, f"{title} · 近{zoom_label}", zp,
                             ma_window=ma_window, unit=""):
            blocks.append(
                f"<figure class='zoom'><figcaption><b>↑ 近{zoom_label}放大</b>"
                f"<br><span class='note'>同图截尾;标注同上图</span>"
                f"</figcaption><img src='charts/{zp.name}' loading='lazy'>"
                f"</figure>")
    return "".join(blocks)


def _psd_cons(d, my):
    """优先取官方 domestic_consumption，缺失（旧快照或食糖）时按总供给−出口−期末库存计算。"""
    v = d.get("domestic_consumption", {}).get(my)
    if v is not None:
        return v
    try:
        return d["total_supply"][my] - d["exports"][my] - d["ending_stocks"][my]
    except (KeyError, TypeError):
        return None


def _psd_stu_series(by_country):
    """PSD 品种的全球库销比年度序列:期末库存 ÷ 国内消费(总供给-出口-期末库存)。
    marketing_year 形如 '2026/27';返回 [(my, 库销比%), ...]。"""
    world = by_country.get("World", {})

    def _stu(d, my):
        try:
            cons = _psd_cons(d, my)
            if cons is not None and cons > 0:
                return 100.0 * d["ending_stocks"][my] / cons
        except (KeyError, TypeError):
            pass
        return None

    mys = sorted(set(world.get("ending_stocks", {}))
                 & set(world.get("total_supply", {}))
                 & set(world.get("exports", {})))
    w_out = [(my, _stu(world, my)) for my in mys]
    return [(my, v) for my, v in w_out if v is not None]


def _wasde_rel_avail(rel_date):
    """WASDE 发布日(美东 12:00)的北京数据可见日=次日凌晨起,故 +1 天。"""
    y, m, d = map(int, rel_date.split("-"))
    return (_date(y, m, d) + _td(days=1)).isoformat()


def _wasde_window(cfg, snap_dates):
    """按 config wasde_release_dates 计算最近一次 WASDE 修订锚定窗口（发布前基线 → 最新快照）。"""
    rel = sorted(cfg.get("wasde_release_dates") or [])
    if not rel or not snap_dates:
        return None
    last = snap_dates[-1]
    r_cur = max((r for r in rel if _wasde_rel_avail(r) <= last), default=None)
    base = (max((s for s in snap_dates
                 if s < _wasde_rel_avail(r_cur)), default=None)
            if r_cur else None)
    v0 = (max((r[:7] for r in rel if _wasde_rel_avail(r) <= base),
              default=None) if base else None)
    pending = min((r for r in rel if _wasde_rel_avail(r) > last), default=None)
    return {"r": r_cur, "base": base, "last": last, "v0": v0,
            "v1": r_cur[:7] if r_cur else None, "pending": pending}


def _delta_section(conn):
    """〇、本次运行动态：对比当前库与上一份非今日日备份，列出发生变动的章节与数据。"""
    import sqlite3 as _sq
    cur = conn.cursor()
    today = _dtm.datetime.now(_dtm.timezone.utc).strftime("%Y%m%d")
    cands = sorted(p for p in (db.REPO_ROOT / "data" / "backup").glob(
        "db-????????.gz") if p.stem[3:] != today)
    head = ("<section style='margin:14px 0;padding:10px 12px;"
            "background:#f0fdf4;border-left:4px solid #16a34a'>"
            "<h3 style='margin:0 0 6px'>〇、本次运行动态(相对上次备份 {})"
            "</h3><p class='note' style='margin:4px 0'>只列变动的节与数据,"
            "请至对应节阅读。</p>")
    if not cands:
        return head.format("—") + \
            "<p class='note'>backup/ 无历史日备份,无对比基准。</p></section>"
    base = cands[-1]
    base_day = f"{base.stem[3:7]}-{base.stem[7:9]}-{base.stem[9:11]}"

    def _snap(table, dcol):
        return cur.execute(
            f"SELECT COUNT(*), IFNULL(MAX({dcol}),'') FROM {table}").fetchone()

    # (表名, 日期列, 节号, 节名, 数据名)
    TABLES = [
        ("chokepoints_daily", "date", "一", "海峡日度通行", "海峡 AIS 通行"),
        ("ports_daily", "date", "二", "中国港口地域观察", "港口挂靠吞吐"),
        ("wto_monthly", "date", "三", "国别月度物量", "TradeNow 国别物量"),
        ("freight_daily", "date", "一", "海峡日度通行", "航贸运价指数"),
        ("news_event", "published", "七", "事件守望与乌主权债", "新闻事件"),
        ("psd_annual", "marketing_year", "六", "全球粮食供需与库存时钟",
         "PSD 年度数据"),
        ("psd_vintage", "snapshot_date", "六", "全球粮食供需与库存时钟",
         "PSD 快照"),
        ("circular_issue", "published", "六", "全球粮食供需与库存时钟",
         "官方报告 circular"),
        ("fgis_weekly", "week_end", "五", "对华粮食装船", "FGIS 出口检验"),
        ("esr_weekly", "week_end", "五", "对华粮食装船", "ESR 周度签约"),
        ("esr_daily", "published", "五", "对华粮食装船", "ESR 日度大单"),
        ("bond_daily", "date", "七", "事件守望与乌主权债", "乌主权债收盘价"),
    ]

    import gzip as _gz
    import shutil as _sh
    import tempfile as _tf
    tmp = _tf.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    attached = False
    try:
        with _gz.open(base, "rb") as f, open(tmp.name, "wb") as o:
            _sh.copyfileobj(f, o)
        conn.execute("ATTACH DATABASE ? AS oldv", (tmp.name,))
        attached = True

        changed = []
        for t, dcol, sec, sec_name, data in TABLES:
            new = _snap(t, dcol)
            try:
                old = _snap(f"oldv.{t}", dcol)
            except _sq.OperationalError:      # 老备份尚无该表
                old = (0, "")
            if new != old:
                changed.append((sec, sec_name, data))
        out = [head.format(base_day)]
        if any(d == "PSD 快照" for _, _, d in changed):
            try:
                n_upd = cur.execute(
                    "SELECT COUNT(*) FROM psd_vintage a "
                    "JOIN oldv.psd_vintage b ON"
                    "  a.commodity=b.commodity AND a.attribute=b.attribute"
                    " AND a.country=b.country"
                    " AND a.marketing_year=b.marketing_year"
                    " WHERE a.snapshot_date="
                    "  (SELECT MAX(snapshot_date) FROM psd_vintage)"
                    "   AND b.snapshot_date="
                    "  (SELECT MAX(snapshot_date) FROM oldv.psd_vintage)"
                    "   AND a.value IS NOT b.value").fetchone()[0]
                note = ("零修订" if n_upd == 0 else f"改数 {n_upd} 处")
                changed = [(s, n, d + f"({note})" if d == "PSD 快照" else d)
                           for s, n, d in changed]
            except _sq.OperationalError:
                pass
        if changed:
            sec_order = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8}
            by_sec = {}
            for sec, name, data in changed:
                by_sec.setdefault((sec, name), []).append(data)
            items = "".join(
                f"<li><b>第{sec}节（{name}）</b>：{'、'.join(datas)}</li>"
                for (sec, name), datas in sorted(
                    by_sec.items(), key=lambda kv: sec_order.get(kv[0][0], 99)
                )
            )
            out.append("<p style='margin:4px 0'>本次变动：</p>"
                       f"<ul style='margin:4px 0 0;padding-left:20px'>{items}</ul>")
        else:
            out.append("<p style='margin:4px 0'>各节均无数据变化。</p>")

        out.append("</section>")
        return "".join(out)
    except Exception as e:
        return head.format(base_day) + \
            f"<p class='note'>对比失败:{_esc(e)}</p></section>"
    finally:
        if attached:
            try:
                conn.execute("DETACH DATABASE oldv")
            except _sq.Error:
                pass
        import os as _os
        try:
            _os.unlink(tmp.name)
        except OSError:
            pass


def build(conn, cfg):
    today = _dtm.date.today()
    tn_max = conn.execute("SELECT MAX(date) FROM wto_monthly "
                          "WHERE series_id LIKE 'TN_%'").fetchone()[0]
    tn_min = (conn.execute("SELECT MIN(date) FROM wto_monthly "
                           "WHERE series_id LIKE 'TN_%'").fetchone()[0]
              or "2019-01")
    _cp_max, cp_min = conn.execute(
        "SELECT MAX(date), MIN(date) FROM chokepoints_daily").fetchone()
    _pt_max, pt_min = conn.execute(
        "SELECT MAX(date), MIN(date) FROM ports_daily").fetchone()
    cp_edge = _cp_max or today.isoformat()
    pt_edge = _pt_max or today.isoformat()
    cp_min = cp_min or _report._IMF_START
    pt_min = pt_min or _report._IMF_START
    zoom6 = (today - _dtm.timedelta(days=183)).isoformat()      # 日度序列放大窗
    m6 = today.replace(day=1)
    for _ in range(6):
        m6 = (m6 - _dtm.timedelta(days=1)).replace(day=1)
    zoom6m = m6.strftime("%Y-%m")                               # 月度序列近 6 月窗(三)
    anomalies = []
    idx_after_overview = None
    ROOT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(exist_ok=True)
    DATA.mkdir(exist_ok=True)
    c = conn.cursor()
    def _s6_spark(vals, width=76, height=26):
        """近 N 周净签约正负双向微柱:正=红柱向上(红涨),负=洗船绿柱向下,
        零=灰点;最新周加粗。vals 单位万吨(方案核心视觉:量感+方向)。"""
        n = len(vals)
        if not n:
            return ""
        mx = max([v for v in vals if v > 0], default=1.0) or 1.0
        mn = abs(min([v for v in vals if v < 0], default=0.0))
        if mn == 0 and max(vals) == 0:
            y0 = height // 2
        elif mn == 0:
            y0 = height - 4
        else:
            r = max(0.32, min(0.65, mn / (mx + mn)))
            y0 = int(height * (1.0 - r))
        up, dn = max(y0 - 2, 4), max(height - y0 - 2, 4)
        step = width // n
        bw = max(step - 3, 4)
        el = [f'<line x1="0" y1="{y0}" x2="{width}" y2="{y0}" '
              'stroke="#cbd5e1" stroke-width="1" stroke-dasharray="2,1"/>']
        for i, v in enumerate(vals):
            x = i * step + 2
            last = i == n - 1
            if v > 0:  # 净买入红柱向上
                h = max(2, int(v / mx * up))
                c = ("#b91c1c" if last else
                     "#ef4444" if v > mx * 0.6 else "#fca5a5")
                el.append(f'<rect x="{x}" y="{y0 - h}" width="{bw + (1 if last else 0)}"'
                          f' height="{h}" fill="{c}" rx="1"/>')
            elif v < 0:  # 绿跌:洗船/解约绿柱向下
                h = max(4, int(abs(v) / max(mn, 1e-9) * dn))
                c = "#15803d" if last else "#4ade80"
                el.append(f'<rect x="{x}" y="{y0}" width="{bw + (1 if last else 0)}"'
                          f' height="{h}" fill="{c}" rx="1"/>')
            else:
                el.append(f'<circle cx="{x + bw // 2}" cy="{y0}" '
                          f'r="{2.5 if last else 1.8}" '
                          f'fill="{"#94a3b8" if last else "#cbd5e1"}"/>')
        seq = ", ".join(f"{v:+.1f}" if v else "0" for v in vals)
        tip = (f"近 {n} 周对华净签约(万吨):[{seq}]"
               "&#10;红柱向上=净买入,绿柱向下=洗船/解约,灰点=零签约"
               "(红涨绿跌)")
        return (f'<svg width="{width}" height="{height}" '
                f'viewBox="0 0 {width} {height}" '
                f'style="flex-shrink:0;cursor:help;" title="{tip}">'
                + "".join(el) + "</svg>")

    def _s6_line(vals, w=48, h=20):
        """近 N 周检验装船微折线(方向感)"""
        if len(vals) < 2:
            return ""
        lo, hi = min(vals), max(vals)
        rng = (hi - lo) or 1.0
        pts = " ".join(
            f"{2 + i * (w - 4) / (len(vals) - 1):.0f},"
            f"{h - 2 - (v - lo) / rng * (h - 4):.0f}"
            for i, v in enumerate(vals))
        return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
                f'<polyline fill="none" stroke="#0284c7" '
                f'stroke-width="1.8" points="{pts}"/></svg>')

    html = ["<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='color-scheme' content='light'>"
            "<meta http-equiv='Content-Security-Policy' "
            "content=\"default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline';\">"
            "<title>贸易现实控制台</title><style>"
            ":root{color-scheme:light}"
            "body{font-family:sans-serif;margin:24px;max-width:900px;"
            "background:#fff;color:#111}"
            "h1{border-bottom:3px solid #2563eb;padding-bottom:6px}"
            "h2{border-bottom:2px solid #93c5fd;padding-bottom:4px;margin-top:36px}"
            "figure{margin:0 0 22px}img{width:100%;border:1px solid #eee}"
            ".note{color:#555;font-size:.85em}"
            "table{border-collapse:collapse;font-size:.9em;margin:8px 0}"
            "td,th{border:1px solid #ccc;padding:3px 8px}"
            ".num{text-align:right;font-variant-numeric:tabular-nums;"
            "white-space:nowrap}"
            ".zoom{margin-left:28px;border-left:3px solid #dbeafe;padding-left:10px}.zoom img{border-color:#dbeafe}.warnline{background:#fef2f2;border-left:4px solid #dc2626;padding:8px 12px}h3{margin-bottom:4px}"
            ".grp{font-size:1.18em;margin:30px 0 10px;padding:6px 10px;"
            "background:#eff6ff;border-left:5px solid #2563eb}"
            "details{border:1px solid #e5e7eb;border-radius:6px;"
            "padding:4px 12px;margin:6px 0 16px;background:#fafafa}"
            "summary{cursor:pointer;font-weight:bold;color:#374151}"
            "details[open] summary{color:#2563eb}"
            # §五 组件样式
            ".s6-banner{display:flex;flex-wrap:wrap;justify-content:space-between;"
            "align-items:center;gap:8px;padding:8px 12px;border-radius:4px;"
            "margin:10px 0;border-left:4px solid #10b981;background:#f8fafc}"
            ".s6-banner--surge{border-left-color:#0284c7;background:#f0f9ff}"
            ".s6-banner--alert{border-left-color:#dc2626;background:#fef2f2}"
            ".s6-verdict{font-weight:700;font-size:.95em}"
            ".s6-flash{display:flex;align-items:center;gap:6px;flex-wrap:wrap;"
            "font-size:.85em}"
            ".s6-pill{display:inline-flex;align-items:center;gap:4px;"
            "padding:2px 7px;border-radius:3px;font-size:.82em;font-weight:600;"
            "cursor:help;white-space:nowrap}"
            ".s6-pill--mega{background:#fee2e2;color:#991b1b;"
            "border:1px solid #fca5a5}"
            ".s6-pill--norm{background:#e0f2fe;color:#075985;"
            "border:1px solid #bae6fd}"
            ".s6-pill--cancel{background:#dcfce7;color:#166534;"
            "border:1px solid #86efac;font-weight:700}"
            ".s6-pill--struct{background:#ffedd5;color:#9a3412;"
            "border:1px solid #fed7aa}"
            ".s6-pill--warn{background:#fef9c3;color:#854d0e;"
            "border:1px solid #fde047}"
            ".s6-pill--ok{background:#f1f5f9;color:#334155;"
            "border:1px solid #cbd5e1}"
            ".s6-neg{color:#16a34a;font-weight:800;background:#f0fdf4;"
            "padding:0 3px;border-radius:2px}"
            ".s6-pos{color:#dc2626}.s6-zero{color:#94a3b8}"
            ".s6-pbar{display:inline-block;width:56px;height:6px;"
            "background:#e2e8f0;border-radius:3px;overflow:hidden;"
            "vertical-align:middle;margin-left:4px}"
            ".s6-pbar i{display:block;height:100%;background:#0284c7}"
            ".s6-pbar i.low{background:#ef4444}.s6-pbar i.high{background:#16a34a}"
            ".s6-flex{display:flex;align-items:center;"
            "justify-content:space-between;gap:8px}"
            # §六 库存时钟矩阵样式
            ".s7-wrap{overflow-x:auto}"
            "table.s7{border-collapse:separate;border-spacing:3px;"
            "font-size:.88em;min-width:800px;table-layout:fixed;margin:8px 0}"
            "table.s7 th{background:#f1f5f9;border:1px solid #e2e8f0;"
            "border-radius:4px;padding:5px 6px;text-align:left}"
            "table.s7 td{border-radius:5px}"
            ".s7-grp td{font-size:.78em;font-weight:700;color:#64748b;"
            "padding:4px 4px 1px;border-bottom:1px solid #e2e8f0;"
            "background:transparent}"
            ".s7-cty{background:#f8fafc;border:1px solid #e2e8f0;font-weight:600;"
            "vertical-align:middle;padding:5px 8px}"
            ".s7-cty-world{background:#0f172a;color:#f8fafc}"
            ".s7-cty-agg{background:#eff6ff;color:#1d4ed8}"
            ".s7-cty-pol{background:#f5f3ff;color:#3730a3;"
            "border-left:3px solid #6366f1}"
            ".s7-badge{display:inline-block;font-size:.72em;font-weight:500;"
            "padding:0 4px;border-radius:3px;margin-left:3px;"
            "background:#e0f2fe;color:#0369a1}"
            ".s7-cell{background:#fff;border:1px solid #e2e8f0;padding:5px 7px;"
            "vertical-align:top}"
            ".s7-cell-red{background:#fef2f2;border:1.5px solid #ef4444}"
            ".s7-cell-org{background:#fffbeb;border:1.5px solid #f59e0b}"
            ".s7-na{background:#fafafa;border:1px dashed #e2e8f0;color:#cbd5e1;"
            "text-align:center;vertical-align:middle}"
            ".s7-top{display:flex;justify-content:space-between;"
            "align-items:baseline}"
            ".s7-val{font-size:1.05em;font-weight:700;color:#0f172a}"
            ".s7-cell-red .s7-val{color:#b91c1c}"
            ".s7-cell-org .s7-val{color:#b45309}"
            ".s7-unit{font-size:.72em;font-weight:400;color:#64748b;"
            "margin-left:1px}"
            ".s7-ptg{font-size:.72em;font-weight:600;color:#64748b;"
            "background:#f1f5f9;padding:0 4px;border-radius:3px}"
            ".s7-ptg-red{background:#dc2626;color:#fff}"
            ".s7-ptg-org{background:#d97706;color:#fff}"
            ".s7-bar-row{display:flex;align-items:center;gap:5px;margin-top:3px}"
            ".s7-track{position:relative;flex:1;height:5px;background:#f1f5f9;"
            "border-radius:2px;overflow:hidden}"
            ".s7-zero{position:absolute;left:50%;top:0;bottom:0;width:1px;"
            "background:#94a3b8}"
            ".s7-bar-neg{position:absolute;right:50%;top:0;bottom:0;"
            "background:#10b981}"
            ".s7-bar-pos{position:absolute;left:50%;top:0;bottom:0;"
            "background:#ef4444}"
            ".s7-dt{font-size:.72em;font-weight:600;min-width:32px;text-align:right}"
            ".s7-dt-neg{color:#059669}.s7-dt-pos{color:#dc2626}"
            ".s7-dt-0{color:#94a3b8}"
            ".s7-spark{margin:3px 0 1px;padding-top:2px;"
            "border-top:1px dashed #e2e8f0}"
            ".s7-spark svg{width:100%;height:22px;display:block}"
            "table.s7 th:first-child,table.s7 td.s7-cty{position:sticky;"
            "left:0;z-index:2}"
            "</style></head><body>"
            "<h1>贸易现实控制台</h1>",
            f"<p>生成时间(UTC):{_dtm.datetime.now(_dtm.timezone.utc):%Y-%m-%d %H:%M}</p>"]

    idx_after_overview = len(html)

    # 导出 11 张现役表 CSV（按主键排序保证输出确定性）
    for table, cols, fname, wcond, order in [
            ("chokepoints_daily", "*", "chokepoints_daily.csv", "",
             " ORDER BY date, portid"),
            ("ports_daily", "*", "ports_daily.csv", "",
             " ORDER BY date, portid"),
            ("wto_monthly", "series_id, date, value", "tradenow_monthly.csv",
             " WHERE series_id LIKE 'TN_%'", " ORDER BY series_id, date"),
            ("fgis_weekly", "*", "fgis_weekly.csv", "",
             " ORDER BY week_end, grain, destination"),
            ("esr_weekly", "*", "esr_weekly.csv", "",
             " ORDER BY week_end, commodity_code, country_code"),
            ("esr_daily", "*", "esr_daily.csv", "",
             " ORDER BY published, slug, commodity, dest"),
            ("psd_annual", "*", "psd_annual.csv", "",
             " ORDER BY commodity, attribute, country, marketing_year"),
            ("psd_vintage", "*", "psd_vintage.csv", "",
             " ORDER BY snapshot_date, commodity, attribute, country, "
             "marketing_year"),
            ("circular_issue", "*", "circular_issue.csv", "",
             " ORDER BY series, published"),
            ("news_event", "*", "news_events.csv", "", " ORDER BY eventid"),
            ("freight_daily", "*", "freight_daily.csv", "",
             " ORDER BY index_id, date")]:
        rows = c.execute(f"SELECT {cols} FROM {table}{wcond}{order}").fetchall()
        colnames = [d[0] for d in c.description]
        with open(DATA / fname, "w", newline="", encoding="utf-8") as f:
            wcsv = csv.writer(f)
            wcsv.writerow(colnames)
            wcsv.writerows(rows)
        html.append(f"<!-- {fname}: {len(rows)} 行 -->")

    # ============ 一、海峡日度通行与航贸运价参考 ============
    tanker_cache = {}
    for cp in cfg["chokepoints"]:
        rows0 = c.execute("SELECT date, n_tanker FROM chokepoints_daily "
                          "WHERE portname=? AND n_tanker IS NOT NULL",
                          (cp["name"],)).fetchall()
        st0 = indicators.stats(rows0)
        tanker_cache[cp["name"]] = (rows0, st0)
    html.append("<h2>一、海峡日度通行</h2>"
                "<p class='note'>通行读数与下方航贸运价并读:通行塌而运价"
                "平稳≈AIS 遥测失真;通行塌而运价极端高≈真实断流/绕行。</p>")
    html.append("<p class='note'>数据来源:IMF PortWatch。</p>"
                f"<p class='note'>数据窗口:{cp_min} 至 {cp_edge}。</p>")
    for cp in cfg["chokepoints"]:
        chips, figs = [], []
        for metric, cn in [("n_tanker", "油轮"), ("n_dry_bulk", "干散货"),
                           ("n_container", "集装箱")]:
            if metric == "n_tanker":
                rows, st = tanker_cache[cp["name"]]
            else:
                rows = c.execute(f"SELECT date, {metric} FROM chokepoints_daily "
                                 f"WHERE portname=? AND {metric} IS NOT NULL",
                                 (cp["name"],)).fetchall()
                st = indicators.stats(rows)
            chips.append(f"{cn} {st.get('status', '')}")
            note = _stats_note(unit=" 艘/日", st=st)
            t = f"{cp['label']} · {cn}通行"
            fig = _fig(rows, t, f"cp_{cp['name'].split()[0].lower()}_{metric}.svg",
                       note, zoom_cutoff=zoom6, zoom_label="6月")
            figs.append(fig)
            _reg(anomalies, "海峡通行",
                 f"IMF {cp['label']} · {cn}通行", st, fig)
        html.append(f"<h3 class='grp'>{cp['label']} "
                    f"<span class='note'>{' ｜ '.join(chips)}</span></h3>")
        html.append(f"<details><summary>📊 {cp['label']}图表"
                    "(干散货/油轮/集装箱 × 全史+近6月)</summary>"
                    + "".join(figs) + "</details>")

    # 航贸运价参考（2019 起图窗，与海峡 AIS 同基期并读）
    _FREIGHT = [
        ("BDTI", "原油轮运价指数 BDTI",
         "波罗的海原油轮即期运价加权(点);与海峡油轮通行并读的运价"
         "对照——通行塌而本值极端高≈真实断流/绕行"),
        ("BCTI", "成品油轮运价指数 BCTI",
         "成品油(汽油/柴油等白油)轮即期运价加权(点)"),
        ("BSI", "超灵便型干散船运价指数 BSI",
         "粮食海运主力船型之一(点);粮运研判优先本列与 BCI"),
        ("BCI", "好望角型干散船运价指数 BCI",
         "大宗干散(铁矿/煤炭为主兼粮食,点);读数多由矿煤驱动"),
        ("BDI", "干散货综合运价指数 BDI",
         "全船型加权(点);含铁矿权重大,粮价运价研判勿单独依赖"),
    ]
    fr_chips, fr_figs = [], []
    for fid, ftile, fnote in _FREIGHT:
        frows = c.execute("SELECT date, value FROM freight_daily "
                          "WHERE index_id=? AND value IS NOT NULL "
                          "AND date>=? ORDER BY date",
                          (fid, _report._IMF_START)).fetchall()
        fst = indicators.stats(frows)
        fr_chips.append(f"{fid} {fst.get('status', '')}")
        if frows:
            fnote = (f"{_report._IMF_START} 起(与海峡 AIS 同窗);最新 "
                     f"{frows[-1][1]:.0f}({frows[-1][0]})。" + fnote)
        fr_figs.append(_fig(frows, f"航贸运价 · {ftile}",
                            f"fr_{fid.lower()}.svg", fnote,
                            zoom_cutoff=zoom6, zoom_label="6月"))
    html.append("<h3 class='grp'>航贸运价参考 "
                f"<span class='note'>{' ｜ '.join(fr_chips)}</span></h3>")
    html.append("<p class='note'>数据来源:新浪财经宏观库(波罗的海指数"
                "族转载);指数点口径,7 日均线;图窗 2019 起(与海峡 AIS "
                "同基期),全史数据见 data/freight_daily.csv。</p>"
                "<details><summary>📊 航贸运价图表"
                "(油轮双指数+干散三兄弟 × 2019起+近6月)</summary>"
                + "".join(fr_figs) + "</details>")

    # ============ 二、中国港口地域观察 ============
    cn_ports = [p for p in cfg["ports"] if p.get("region")]
    by_region = {}
    for p in cn_ports:
        by_region.setdefault(p["region"], []).append(p)
    _REGION_KEY = {"环渤海": "bohai", "长三角": "yangtze", "东南沿海": "seast",
                   "珠三角": "prd", "西南沿海": "swest", "待标注": "unloc"}
    if not conn.execute("SELECT COUNT(*) FROM ports_meta").fetchone()[0]:
        try:
            portwatch.collect_ports_meta(conn)
        except Exception:  # noqa: BLE001 离线或空库渲染时不因静态表拉取失败而崩溃
            pass
    _cov = conn.execute(
        "SELECT COUNT(*), SUM(share_country_maritime_import), "
        "SUM(share_country_maritime_export) FROM ports_meta WHERE portid IN "
        f"({','.join('?' * len(cn_ports))})",
        [p["id"] for p in cn_ports]).fetchone()
    html.append("<h2>二、中国港口地域观察</h2>"
                "<p>干散货吞吐与集装箱挂靠按五沿海区域聚合"
                "(国内沿海转运 + 跨境贸易)。</p>"
                "<p class='note'>数据来源:IMF PortWatch。</p>"
                f"<p class='note'>数据窗口:{pt_min} 至 {pt_edge}。</p>"
                f"<p class='note'>监控覆盖:{_cov[0]} 港,占中国海运进口 "
                f"{indicators.fmt(_cov[1], 1, '%')} / 出口 "
                f"{indicators.fmt(_cov[2], 1, '%')}(IMF 静态份额)。</p>")
    _prof_since = (today - _dtm.timedelta(days=365)).isoformat()
    reg_list = []
    for region, plist in by_region.items():
        ids = [p["id"] for p in plist]
        fm = ",".join("?" * len(ids))
        rows_d, rows_b, rows_c = [], [], []
        for d, vd, vb, vc in c.execute(
                "SELECT date, "
                "SUM(CASE WHEN exports_dry_bulk IS NOT NULL "
                "    THEN exports_dry_bulk + imports_dry_bulk END), "
                "SUM(CASE WHEN portcalls_container IS NOT NULL "
                "    THEN portcalls_container END), "
                "SUM(CASE WHEN portcalls IS NOT NULL THEN portcalls END) "
                f"FROM ports_daily WHERE portid IN ({fm}) GROUP BY date",
                (*ids,)):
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
    for (region, plist, rows_d, rows_b, rows_c,
         st_d, st_b, st_c) in reg_list:
        key = _REGION_KEY.get(region, "unloc")
        html.append(f"<h3 class='grp'>{region} <span class='note'>"
                    f"{len(plist)} 港 ｜ 干散货吞吐 {st_d.get('status', '⏳回填中')}"
                    f" ｜ 集装箱 {st_b.get('status', '⏳回填中')}"
                    f" ｜ 总挂靠 {st_c.get('status', '⏳回填中')}</span></h3>")
        # 近 12 月区域船型挂靠构成画像
        ids = [p["id"] for p in plist]
        fm = ",".join("?" * len(ids))
        pr = c.execute(
            f"SELECT SUM(portcalls), SUM(portcalls_container), "
            f"SUM(portcalls_dry_bulk), SUM(portcalls_tanker) FROM ports_daily "
            f"WHERE portid IN ({fm}) AND date>=? AND portcalls IS NOT NULL",
            (*ids, _prof_since)).fetchone()
        if pr and pr[0]:
            ng = sum(1 for q in plist if q.get("grain"))
            _pd = round(100 * (pr[2] or 0) / pr[0])
            _pb = round(100 * (pr[1] or 0) / pr[0])
            _pt = round(100 * (pr[3] or 0) / pr[0])
            html.append(
                "<p class='note'>挂靠构成(近12月):干散货船 "
                f"{_pd}% · 集装箱船 {_pb}% · 油轮 {_pt}% · "
                f"其他 {100 - _pd - _pb - _pt}%(滚装/杂货等)"
                + (f" · 🌾 核心粮港 {ng}" if ng else "")
                + "</p>")
        fig_d = _fig(rows_d, f"中国{region} · 干散货吞吐({len(plist)} 港合计)",
                     f"cn_{key}_dry.svg",
                     "国内沿海转运 + 跨境贸易 ｜ "
                     + _stats_note(unit=" 吨/日", st=st_d),
                     zoom_cutoff=zoom6, zoom_label="6月")
        fig_b = _fig(rows_b, f"中国{region} · 集装箱挂靠({len(plist)} 港合计)",
                     f"cn_{key}_box.svg",
                     "区域监控港集装箱船挂靠合计(船次,非箱量) ｜ "
                     + _stats_note(unit=" 艘/日", st=st_b),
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
                cells.append(f"{indicators.fmt(s.get('pct'), 0, '%')} "
                             f"{s.get('status', '')}"
                             if s.get("pct") is not None else "⏳回填中")
            tbl.append(f"<tr><td>{'🌾 ' if p.get('grain') else ''}"
                       f"{p['label']}({p['name']})</td>"
                       f"<td>{p.get('role', '—')}</td>"
                       f"<td>{cells[0]}</td><td>{cells[1]}</td><td>{cells[2]}</td></tr>")
        tbl.append("</table>")
        html.append("<details><summary>📊 图表与分港明细(干散货/集装箱 × "
                    "全史+近6月;分港三分位表)</summary>"
                    + fig_d + fig_b + "".join(tbl) + "</details>")

    # ============ 三、国别月度物量（TradeNow） ============
    html.append("<h2>三、国别月度物量</h2>"
                "<p class='note'>数据来源:IMF PortWatch。</p>"
                f"<p class='note'>数据窗口:{tn_min} 至 {tn_max}。</p>")
    tn_figs = []
    # 矿煤主导型干散货国家在 §四 注册时降级排序（pri=1）
    _TN_DRY_MIXED = {"CHN", "BRA", "AUS", "IDN", "RUS", "JPN", "KOR", "IND"}
    for e in cfg.get("tradenow", []):
        rows = c.execute("SELECT date, value FROM wto_monthly WHERE series_id=?",
                         (e["id"],)).fetchall()
        s = indicators.stats(rows, window=3, seasonal=True)
        note = _stats_note(unit=" 吨/月", st=s)
        t = f"TradeNow · {e['label']}"
        fig = _fig(rows, t, f"tn_{e['id']}.svg", note,
                   zoom_cutoff=zoom6m, zoom_label="6月", ma_window=3)
        tn_figs.append((t, s, fig))
        mixed = (e.get("iso3") in _TN_DRY_MIXED
                 and "_dry" in e.get("metric", ""))
        _reg(anomalies, "国家信号·贸易量", t, s, fig, pri=1 if mixed else 0)
    _wt = lambda v: indicators.fmt(v / 1e4, 1) if v is not None else "—"  # noqa: E731
    tn_tbl = ["<table><tr><th>序列</th><th>最新月</th><th>月度(万吨)</th>"
              "<th>近3月均(万吨)</th><th>同月分位</th><th>同比</th>"
              "<th>状态</th></tr>"]
    for t, s, _ in sorted(tn_figs,
                          key=lambda x: -abs((x[1].get("pct") or 50) - 50)):
        tn_tbl.append(
            f"<tr><td>{t.replace('TradeNow · ', '')}</td>"
            f"<td>{s.get('latest_date') or '—'}</td>"
            f"<td>{_wt(s.get('latest_value'))}</td>"
            f"<td>{_wt(s.get('mean7'))}</td>"
            f"<td>{indicators.fmt(s.get('pct'), 0, '%')}</td>"
            f"<td>{indicators.fmt_yoy(s.get('yoy'))}</td>"
            f"<td>{s.get('status', '—')}</td></tr>")
    tn_tbl.append("</table>")
    html.append("".join(tn_tbl))
    html.append(f"<details><summary>📊 {len(tn_figs)} 张序列图"
                "(全史曲线 + 近 6 个月放大,蓝粗线为 3 月均线)</summary>"
                + "".join(fig for _, _, fig in tn_figs) + "</details>")

    # ============ 四、异常聚焦 ============
    _is_new = lambda st: abs(st.get("yoy") or 0) >= 10  # noqa: E731

    def _nature(st):
        yoy = st.get("yoy")
        if yoy is None:
            return "—"
        if abs(yoy) >= 10:
            return f"⚡ 同比大{'增' if yoy > 0 else '减'}"
        return "趋势延续"

    anomalies.sort(key=lambda a: (a["pri"], 0 if _is_new(a["st"]) else 1,
                                  a["dev"]))

    def _row(cat, t, st):
        return (f"<tr><td>{cat}</td><td>{st.get('status', '')}</td>"
                f"<td>{_nature(st)}</td>"
                f"<td>{t}</td><td>{st.get('latest_date') or '—'}</td>"
                f"<td>{indicators.fmt(st.get('pct'), 0, '%')}</td>"
                f"<td>{indicators.fmt_yoy(st.get('yoy'))}</td></tr>")

    tn_anoms = [a for a in anomalies if a["cat"].startswith("国家信号")]
    cp_anoms = [a for a in anomalies if a["cat"] == "海峡通行"]
    html.append("<h2 id='anomaly'>四、异常聚焦</h2>"
                "<p class='note'>数据来源:§一/§三 注册的极端序列"
                "(仅🔴,生成时现算)。</p>"
                f"<p class='note'>数据窗口:海峡 {cp_min} 至 {cp_edge}"
                f" · 物量 {tn_min} 至 {tn_max}。</p>")
    html.append("<table><tr><th>类别</th><th>状态</th><th>趋势性质</th><th>序列</th>"
                "<th>最新日</th><th>分位</th><th>同比</th></tr>")
    for a in tn_anoms + cp_anoms:
        html.append(_row(a["cat"], a["title"], a["st"]))
    html.append("</table>")
    for a in tn_anoms + cp_anoms:
        st = a["st"].get("status", "")
        html.append(
            f"<details><summary>{st} {a['cat']} ｜ {a['title']}"
            "</summary>" + a["fig"] + "</details>")

    # ============ 五、对华粮食装船 ============
    fgis_by_grain = {}
    for w, g, t in c.execute(
            "SELECT week_end, grain, tons FROM fgis_weekly "
            "WHERE destination LIKE 'CHINA%' "
            "ORDER BY week_end"):
        fgis_by_grain.setdefault(g, []).append((w, t))
    fgis_max = max((s[-1][0] for s in fgis_by_grain.values()), default=None)
    _PSD_GRAIN = {"SOYBEANS": "soybean", "CORN": "corn", "WHEAT": "wheat"}
    _esr_lo, _esr_hi = c.execute(
        "SELECT MIN(week_end), MAX(week_end) FROM esr_weekly").fetchone()
    _fg_lo, _fg_hi = c.execute(
        "SELECT MIN(week_end), MAX(week_end) FROM fgis_weekly").fetchone()
    _ed_lo, _ed_hi = c.execute(
        "SELECT MIN(published), MAX(published) FROM esr_daily").fetchone()
    html.append("<h2>五、对华粮食装船</h2>"
                "<p class='note'>数据来源:USDA FAS(ESR 出口销售周报 + "
                "日度大单公告)+ USDA FGIS(出口检验)。</p>"
                f"<p class='note'>数据窗口:签约 {_esc(_esr_lo or '—')} 至 {_esc(_esr_hi or '—')}"
                f" · 检验 {_esc(_fg_lo or '—')} 至 {_esc(_fg_hi or '—')}"
                f" · 大单 {_esc((_ed_lo or '—')[:10])} 至 {_esc((_ed_hi or '—')[:10])}。</p>")

    # 对华采购双腿异常雷达（签约腿 + 检验腿）
    _RADAR = ((801, "SOYBEANS", "大豆"),)
    _esr_grid = [w for (w,) in c.execute(
        "SELECT DISTINCT week_end FROM esr_weekly ORDER BY week_end")]
    radar_light = {}
    radar_tip = {}
    radar_diag = {}
    for cc, g, cn in _RADAR:
        net = dict(c.execute(
            "SELECT week_end, net_sales FROM esr_weekly WHERE commodity_code=? "
            "AND country_code=5700", (cc,)).fetchall())
        # 当前签约状态与摩擦段起点(沿全局 ESR 周历回走)
        def _fric(t):
            pos = [v for w, v in net.items()
                   if 0 <= (_date.fromisoformat(t)
                            - _date.fromisoformat(w)).days <= 28
                   and v and v > 0]
            return not pos
        w_now = _esr_grid[-1] if _esr_grid else None
        fric_now = bool(w_now) and _fric(w_now)
        since = None
        if fric_now:
            i = len(_esr_grid) - 1
            while i >= 0 and _fric(_esr_grid[i]):
                since = _esr_grid[i]
                i -= 1
        weeks4 = _esr_grid[-4:]
        net4 = sum(v for w, v in net.items() if w in weeks4 and v)
        last_net = net.get(w_now)
        # 检验腿:对华 4 周分位(同主表口径)+ 停流判定
        frows = fgis_by_grain.get(g) or []
        fs = indicators.stats(frows, window=4) if frows else {}
        fp = fs.get("pct")
        f_stale = (fgis_max and frows
                   and (_date.fromisoformat(fgis_max)
                        - _date.fromisoformat(frows[-1][0])).days > 70)
        # 未知目的在手激增(周环比 +≥50% 且 +≥10 万吨)
        unk = dict(c.execute(
            "SELECT week_end, outstanding FROM esr_weekly WHERE "
            "commodity_code=? AND country_code=9990", (cc,)).fetchall())
        u_mark = ""
        if w_now and unk.get(w_now) is not None:
            prev_u = [unk[w] for w in _esr_grid[:-1] if unk.get(w) is not None]
            if prev_u:
                du = unk[w_now] - prev_u[-1]
                if du >= 100000 and unk[w_now] >= 1.5 * prev_u[-1]:
                    u_mark = "、未知在手激增"
        f_bad = f_stale or (fp is not None and fp <= 15)
        if fric_now and (since and (_date.fromisoformat(w_now)
                                    - _date.fromisoformat(since)).days >= 84):
            light = "🟠 停买持续"
            note = f"对华无正签约 ≥12 周(自 {since})"
        elif fric_now and f_bad:
            light = "🔴 摩擦信号"
            note = "签约 4 周无正净 × 检验塌缩(双腿确认)"
        elif fric_now or f_bad:
            light = "🟡 单腿异常"
            note = ("签约腿:4 周无正净签约" if fric_now
                    else "检验腿:对华分位塌缩" + ("(停流)" if f_stale else ""))
        else:
            light = "🟢 正常"
            note = ""
        marks = (("洗船周" if (last_net or 0) < 0 else
                  "尖峰周" if (last_net or 0) > 0 and net4 and last_net >= net4
                  else "") + u_mark).lstrip("、")
        tip = ("摩擦判定:签约腿=近 4 个 ESR 发布周对华无任何正净签约;"
               "检验腿=FGIS 对华 4 周分位≤15% 或停流;双红=摩擦,单红=关注;"
               "红段≥12 周改判停买持续(结构性,非新事件)。")
        radar_tip[cn] = tip
        radar_diag[cn] = dict(fric=fric_now, fbad=f_bad, net4=net4,
                              last=last_net, fp=fp, stale=f_stale)
        radar_light[cn] = light + ((
            f"<br><span class='note'>{' · '.join(x for x in (note, marks) if x)}"
            f"</span>") if (note or marks) else "")

    # 营销年累计检验进度（对比近 5 个营销年同周均值）
    _MY_START_M = {"WHEAT": 6, "CORN": 9, "SOYBEANS": 9}

    def _my_start(my):
        return f"{my[:4]}-{_MY_START_M[g]:02d}-01"

    def _cum_tons(grain, start, cutoff):
        return c.execute(
            "SELECT COALESCE(SUM(tons),0) FROM fgis_weekly WHERE grain=? "
            "AND week_end>? AND week_end<=?", (grain, start, cutoff)
        ).fetchone()[0]

    def _pace_cell(psd_id):
        exp_d = {my: v for my, v in c.execute(
            "SELECT marketing_year, value FROM psd_annual WHERE commodity=? "
            "AND attribute='exports' AND country='United States'",
            (psd_id,)).fetchall() if v}
        if not exp_d or g not in _MY_START_M or not fgis_max:
            return "—"
        my_cur = max(exp_d)
        st_cur = _my_start(my_cur)
        if st_cur > fgis_max:  # 营销年尚未开始(如 6 月起的小麦在 5 月)
            return "—"
        elapsed = (_date.fromisoformat(fgis_max)
                   - _date.fromisoformat(st_cur)).days
        # psd_annual 为千吨，换算为吨与 FGIS 对齐
        cur_pct = (100.0 * _cum_tons(g, st_cur, fgis_max)
                   / (exp_d[my_cur] * 1000.0)) if exp_d[my_cur] else None
        if cur_pct is None:
            return "—"
        hist = []
        for my in sorted(exp_d)[-6:-1]:
            st = _my_start(my)
            cutoff = (_date.fromisoformat(st)
                      + _td(days=elapsed)).isoformat()
            if exp_d[my] and cutoff >= st:
                hist.append(100.0 * _cum_tons(g, st, cutoff)
                            / (exp_d[my] * 1000.0))
        dpp = (cur_pct - sum(hist) / len(hist)) if len(hist) >= 3 else None
        tip = (f"营销年累计检验(全目的地)÷USDA 全年出口预估,较近 {len(hist)} "
               f"个营销年同周均值的偏差;正=快于常态,负=落后(下月 WASDE 或"
               f"被迫下调出口);海运检验口径不含内陆铁路/集装箱流,绝对值天然"
               f"<100%(玉米约八成)——看 Δpp 斜率")
        return (f"<span title='{tip}'>{cur_pct:.0f}%"
                + (f"<br><span class='note'>{dpp:+.0f}pp</span>"
                   if dpp is not None else "") + "</span>")

    fgis_figs = []
    for g, rows in sorted(fgis_by_grain.items()):
        if g != "SOYBEANS":
            continue
        s = indicators.stats(rows, window=4)
        # 同比：近 4 观测周合计 vs 去年同窗合计
        w4 = rows[-4:]
        ly4 = sum(
            next((t for x, t in rows
                  if abs(_date.fromisoformat(x).toordinal()
                         - (_date.fromisoformat(w).toordinal() - 364)) <= 14),
                 0.0)
            for w, _ in w4)
        cur4 = sum(t for _, t in w4)
        yoy = 100.0 * (cur4 - ly4) / ly4 if ly4 else None
        # 去年同窗恰为零(如高粱 2025 低产年)时,同比退化为与"3 个月前"
        # 的 4 周窗比较——年内骤停要有显式标记,不能因分母为零而静默 "—"
        yoy_tag = ""
        if yoy is None and ly4 == 0 and len(rows) >= 9:
            pq = sum(t for _, t in rows[-13:-9])
            if pq >= 1000 and cur4 < 0.2 * pq:
                yoy = 100.0 * (cur4 - pq) / pq
                yoy_tag = "(较3个月前)"
        cn = FGIS_CN.get(g, g)
        # 图注手工拼(同比与上表同口径:近 4 观测周 vs 去年同窗)
        note = (f"最新 {s['latest_date']} = "
                f"{indicators.fmt(s['latest_value'])} 吨/周")
        if s.get("pct") is not None:
            note += f" ｜ 分位 {s['pct']:.0f}%"
        note += (f" ｜ 同比(近4周vs去年同窗) {indicators.fmt_yoy(yoy)}{yoy_tag}"
                 f" ｜ {s.get('status', '')}")
        _dead = (fgis_max
                 and (_date.fromisoformat(fgis_max)
                      - _date.fromisoformat(rows[-1][0])).days > 70)
        t = (f"FGIS 对华周检 · {cn}"
             + (f"【⛔ 停流 止于 {rows[-1][0]}】" if _dead else
                f"【{(s.get('status') or '').strip()} · "
                f"{indicators.fmt(s.get('pct'), 0, '%')}】"))
        fig = _fig(rows, t, f"fgis_{g.lower()}.svg", note,
                   zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)
        # 中国占美国出口比(近 4 个对华观测周,与"近4周均"同窗):
        # 对华爆买/缺位时分辨"中国的事还是全球的事"的关键一格
        w4 = [w for w, _ in rows[-4:]]
        marks4 = ",".join("?" * len(w4))
        tot4 = c.execute(
            f"SELECT SUM(tons) FROM fgis_weekly WHERE grain=? "
            f"AND week_end IN ({marks4})", (g, *w4)).fetchone()[0]
        chn4 = sum(t for _, t in rows[-4:])
        share = 100.0 * chn4 / tot4 if tot4 else None
        pace_cell = _pace_cell(_PSD_GRAIN.get(g))
        fgis_figs.append((g, cn, s, yoy, yoy_tag, share, pace_cell, fig))

    _ESR_COM = {801: ("大豆", "SOYBEANS")}

    # 对华 + 未知目的地总承诺进度（对比近 5 个营销年同周均值）
    def _esr_commit_cell(cc, psd_id):
        if not psd_id:
            return "—"
        _pk = lambda m: f"{m - 1}/{str(m)[2:]}"  # noqa: E731
        exp_d = {my: v for my, v in c.execute(
            "SELECT marketing_year, value FROM psd_annual WHERE commodity=? "
            "AND attribute='exports' AND country='United States'",
            (psd_id,)).fetchall() if v}
        if not exp_d:
            return "—"
        my_cur = c.execute("SELECT MAX(market_year) FROM esr_weekly "
                           "WHERE commodity_code=?", (cc,)).fetchone()[0]
        if my_cur is None or _pk(my_cur) not in exp_d:
            return "—"
        w_cur = c.execute(
            "SELECT MAX(week_end) FROM esr_weekly WHERE commodity_code=? "
            "AND market_year=?", (cc, my_cur)).fetchone()[0]
        if not w_cur:
            return "—"

        def _commit(my, week):
            tot = 0.0
            for pc in (5700, 9990):
                r = c.execute(
                    "SELECT accum_exports, outstanding FROM esr_weekly "
                    "WHERE commodity_code=? AND country_code=? AND "
                    "market_year=? AND week_end=?",
                    (cc, pc, my, week)).fetchone()
                if r:
                    tot += (r[0] or 0) + (r[1] or 0)
            return tot

        cur_pct = 100.0 * _commit(my_cur, w_cur) / (exp_d[_pk(my_cur)] * 1000.0)
        elapsed = (_date.fromisoformat(w_cur)
                   - _date.fromisoformat(f"{my_cur - 1}-09-01")).days
        hist = []
        for m in range(my_cur - 5, my_cur):
            if _pk(m) not in exp_d or not exp_d[_pk(m)]:
                continue
            tgt = (_date.fromisoformat(f"{m - 1}-09-01")
                   + _td(days=elapsed)).isoformat()
            wk = c.execute(
                "SELECT week_end FROM esr_weekly WHERE commodity_code=? AND "
                "market_year=? ORDER BY ABS(julianday(week_end)-julianday(?)) "
                "LIMIT 1", (cc, m, tgt)).fetchone()
            if wk:
                hist.append(100.0 * _commit(m, wk[0])
                            / (exp_d[_pk(m)] * 1000.0))
        dpp = (cur_pct - sum(hist) / len(hist)) if len(hist) >= 3 else None
        tip = (f"(累计装船+未装船在手)对华与未知目的地合计÷USDA 全年出口"
               f"预估,小字=较近 {len(hist)} 个营销年同周均值 Δpp;合同口径"
               f"领先 FGIS 船到港 4-6 周;仅对华+未知两腿(非全目的地),"
               f"绝对值≈中国系占比——看 Δpp 才是进度信号")
        return (f"<span title='{tip}'>{cur_pct:.0f}%"
                + (f"<br><span class='note'>{dpp:+.0f}pp</span>"
                   if dpp is not None else "") + "</span>")

    # 营销年累计净签约与装船同季分位（全局发布钟锚定，中秩分位）
    def _esr_season_cell(cc):
        g = c.execute("SELECT market_year, week_end FROM esr_weekly "
                      "ORDER BY week_end DESC LIMIT 1").fetchone()
        if not g:
            return "—"
        my_cur, w_cur = g
        elapsed = (_date.fromisoformat(w_cur)
                   - _date.fromisoformat(f"{my_cur - 1}-09-01")).days

        def _cum(m, col):
            end = (_date.fromisoformat(f"{m - 1}-09-01")
                   + _td(days=elapsed)).isoformat()
            return c.execute(
                f"SELECT COALESCE(SUM({col}),0) FROM esr_weekly WHERE "
                "commodity_code=? AND country_code=5700 AND market_year=? "
                "AND week_end<=?", (cc, m, end)).fetchone()[0], end

        base = []
        for m, in c.execute(
                "SELECT DISTINCT market_year FROM esr_weekly WHERE "
                "commodity_code=? AND market_year<? ORDER BY market_year",
                (cc, my_cur)).fetchall():
            s, end = _cum(m, "net_sales")
            mx = c.execute(
                "SELECT MAX(week_end) FROM esr_weekly WHERE "
                "commodity_code=? AND market_year=?", (cc, m)).fetchone()[0]
            if mx and mx >= end:
                base.append((s, _cum(m, "weekly_exports")[0]))
        if len(base) < 3:
            return "—"
        cur_s = _cum(my_cur, "net_sales")[0]
        cur_e = _cum(my_cur, "weekly_exports")[0]

        def _pct(cur, idx):
            dist = [b[idx] for b in base]
            return 100.0 * (sum(1 for v in dist if v < cur)
                            + 0.5 * sum(1 for v in dist if v == cur)) / len(dist)

        def _word(cur, pct):
            if cur == 0:
                return "零·停买"
            return "偏高" if pct >= 70 else "偏低" if pct <= 30 else "正常"

        ps, pe = _pct(cur_s, 0), _pct(cur_e, 1)
        tip = (f"营销年 9/1 至最新周({w_cur})的对华累计净签约(主行)/累计装船"
               f"(小字),在库内 {len(base)} 个历史季同窗累计中的分位——本季"
               f"采购/装船快慢定位:≥70% 偏高、30-70% 正常、≤30% 偏低、"
               f"零=本季停买;对华口径(未知目的另列)")
        return (f"<span title='{tip}'>{ps:.0f}%·{_word(cur_s, ps)}"
                f"<br><span class='note'>装 {pe:.0f}%·{_word(cur_e, pe)}"
                "</span></span>")

    def _esr_win4_cell(cc):
        """近 4 周对华净签约历史同窗分位（day-of-season 中心化 28 天窗、中秩分位与量级门槛）。"""
        rows = c.execute(
            "SELECT market_year, week_end, net_sales FROM esr_weekly WHERE "
            "commodity_code=? AND country_code=5700 ORDER BY week_end",
            (cc,)).fetchall()
        g = c.execute("SELECT market_year, week_end FROM esr_weekly "
                      "ORDER BY week_end DESC LIMIT 1").fetchone()
        if not g:
            return None
        my_cur, w_cur = g
        _start = lambda m: _date.fromisoformat(f"{m - 1}-09-01")  # noqa: E731
        D = (_date.fromisoformat(w_cur) - _start(my_cur)).days

        def _win(m, dlo, dhi):
            return [v or 0 for my, w, v in rows if my == m and
                    dlo < (_date.fromisoformat(w) - _start(m)).days <= dhi]

        n_gw = c.execute(
            "SELECT COUNT(DISTINCT week_end) FROM esr_weekly "
            "WHERE market_year=? AND week_end<=?",
            (my_cur, w_cur)).fetchone()[0]
        if D < 21 or n_gw < 4:
            return None
        wv = _win(my_cur, D - 28, D)
        s_cur = sum(wv)
        wk_cur = sum(v for my, w, v in rows if my == my_cur and
                     (_date.fromisoformat(w) - _start(my_cur)).days == D)
        _GATE = {801: 25e4, 401: 15e4, 701: 6e4}  # 量级门槛(吨/4周)
        base = []
        for (m,) in c.execute(
                "SELECT DISTINCT market_year FROM esr_weekly WHERE "
                "commodity_code=? AND market_year<? ORDER BY market_year",
                (cc, my_cur)).fetchall():
            mx = c.execute(
                "SELECT MAX(week_end) FROM esr_weekly WHERE "
                "market_year=?", (m,)).fetchone()[0]
            if (mx and (_date.fromisoformat(mx) - _start(m)).days >= D):
                dh = min(D, 361)
                hv = _win(m, dh - 25, dh + 3)
                wk_h = sum(v for my, w, v in rows if my == m and
                           dh - 4 < (_date.fromisoformat(w) - _start(m)).days
                           <= dh + 3)
                base.append((m, sum(hv), wk_h))
        if len(base) < 3:
            return None
        n_less = sum(1 for _, s, _ in base if s < s_cur)
        n_equal = sum(1 for _, s, _ in base if s == s_cur)
        pct = 100.0 * (n_less + 0.5 * n_equal) / len(base)
        if s_cur < 0:
            word = "净洗船"
        elif s_cur == 0:
            word = "零签约"
        elif s_cur < _GATE.get(cc, 0):
            word = "零星采购"
        else:
            word = ("偏高" if pct >= 70 else "偏低" if pct <= 30 else "正常")
        top = bool(base) and s_cur > max(s for _, s, _ in base) \
            and s_cur >= _GATE.get(cc, 0)
        if wk_cur > 0:
            rank = 1 + sum(1 for _, _, wkh in base if wkh > wk_cur)
            tie = any(wkh == wk_cur for _, _, wkh in base)
            rank_txt = f"{'并列' if tie else ''}第 {rank}/{len(base) + 1}"
        else:
            rank_txt = None
        hist_txt = " | ".join(
            f"{m - 1}/{str(m)[2:]}:{s / 1e4:+,.0f}" for m, s, _ in base)
        act = sorted(s for _, s, _ in base if s > 0)
        vs_med = (f",≈常态季同窗中位 {s_cur / act[len(act) // 2]:.2f}×"
                  if len(act) >= 3 else "")
        if s_cur <= 0:
            # 零签约/净洗船:分位与当周排名在 0 值处无意义(大量并列 0),
            # 只给判词+历年同窗,防"0 万吨排第 1"式误导
            tip = (f"近4周对华净签约 {s_cur / 1e4:+,.1f} 万吨"
                   f"({word};洗船/停买判定看雷达与微柱)。\n"
                   f"历年同窗(万吨):{hist_txt}")
        else:
            if rank_txt:
                wk_txt = f"当周 {wk_cur / 1e4:+,.1f} 万吨为历季同周{rank_txt}"
            else:
                wk_txt = (f"当周 {wk_cur / 1e4:+,.1f} 万吨"
                          f"({'净洗船' if wk_cur < 0 else '零签约'},不计排名)")
            tip = (f"近4周对华净签约 {s_cur / 1e4:+,.1f} 万吨,在各历史季同窗"
                   f"(day-of-season 锚定,零活动周计 0)分布中的分位 {pct:.0f}%"
                   f"(≥70 偏高/30-70 正常/≤30 偏低;中秩,并列计半)"
                   f"{vs_med};{wk_txt}。\n历年同窗(万吨):"
                   f"{hist_txt}")
        return dict(sum=s_cur, pct=pct, word=word, top=top,
                    rank=rank_txt, nseason=len(base) + 1, tip=tip)

    esr_figs, esr_data = [], {}

    def _unk_net(cc, w):
        r = c.execute("SELECT net_sales FROM esr_weekly WHERE commodity_code=?"
                      " AND country_code=9990 AND week_end=?", (cc, w)).fetchone()
        return r[0] if r else None
    for cc, (cn, fg_name) in _ESR_COM.items():
        commit_cell = _esr_commit_cell(cc, _PSD_GRAIN.get(fg_name))
        hist = c.execute(
            "SELECT week_end, net_sales, outstanding, nextmy_outstanding "
            "FROM esr_weekly WHERE commodity_code=? AND country_code=5700 "
            "ORDER BY week_end", (cc,)).fetchall()
        if not hist:
            # 本作物年零签约≠无数据:历史有流而当前为零,显式给零行
            ever = c.execute(
                "SELECT 1 FROM esr_weekly WHERE commodity_code=? AND "
                "country_code=5700 AND market_year >= ? LIMIT 1",
                (cc, _date.today().year - 1)).fetchone()
            if ever:
                w = c.execute("SELECT MAX(week_end) FROM esr_weekly").fetchone()[0]
                esr_data[fg_name] = dict(
                    cn=cn, w=w, ns=0, net4=0, out=0, unk=(0, 0), nmo=0,
                    cover="—", commit=commit_cell,
                    season=_esr_season_cell(cc), zero=True,
                    win4=None)
            continue
        w, ns, out, nmo = hist[-1]
        unk = c.execute(
            "SELECT outstanding, nextmy_outstanding FROM esr_weekly "
            "WHERE commodity_code=? AND country_code=9990 AND week_end=?",
            (cc, w)).fetchone() or (0, 0)
        # 前方覆盖 = 对华在手签约 ÷ 近4周对华检验速度(检验停则无分母)
        fg_rows = fgis_by_grain.get(fg_name) or []
        m4 = (sum(t for _, t in fg_rows[-4:]) / 4) if len(fg_rows) >= 4 else None
        cover = (f"{out / m4:.0f} 周" if m4 and out else
                 "检验停" if out else "—")
        net4 = sum(v or 0 for _, v, _, _ in hist[-4:])
        esr_data[fg_name] = dict(
            cn=cn, w=w, ns=ns or 0, net4=net4, out=out or 0, unk=unk,
            nmo=(nmo or 0) + (unk[1] or 0), cover=cover,
            commit=commit_cell, season=_esr_season_cell(cc), zero=False,
            ns8=[(d, v or 0) for d, v, _, _ in hist[-8:]],
            unk_net=_unk_net(cc, w), win4=_esr_win4_cell(cc))
        if len(hist) > 30:
            _otag = ("【枯竭·停买】" if not out else
                     f"【在手 {indicators.fmt(out)} 吨】")
            esr_figs.append((fg_name, _fig(
                [(d, o) for d, _, o, _ in hist],
                f"ESR 未装船在手 · {cn}{_otag}",
                f"esr_out_{fg_name.lower()}.svg",
                "已签约未装船的在手订单——采购意愿的领先库存;"
                f"最新 {w} = {indicators.fmt(out)} 吨(未知目的地另有 "
                f"{indicators.fmt(unk[0])})",
                zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)))
            _ntag = ("【🚱 洗船周】" if (ns or 0) < 0 else
                     "【⚡ 尖峰周】" if net4 > 0 and (ns or 0) >= net4 else "")
            esr_figs.append((fg_name, _fig(
                [(d, n) for d, n, _, _ in hist],
                f"ESR 当周净签约 · {cn}(负值=洗船){_ntag}",
                f"esr_ns_{fg_name.lower()}.svg",
                "签约−取消的净额:正=新采购节奏,负=洗船/撤单;"
                f"最新 {w} = {indicators.fmt(ns)} 吨",
                zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)))
    # §五 L0/L1/L2 展示组装
    _fg_by_g = {f[0]: f for f in fgis_figs}

    def _row_key(kv):
        f = _fg_by_g.get(kv[0])
        return f[2].get("pct") if f and f[2].get("pct") is not None else 50

    _WT = 1e4  # 吨→万吨

    _ed_max = _ed_hi

    # ---- L0:横幅(一句话判定 + 近7天日度大单胶囊条)----
    _ed7 = c.execute(
        "SELECT published, commodity, tons, dest FROM esr_daily WHERE "
        "published >= date(?, '-6 day') AND (dest LIKE 'China%' OR "
        "dest LIKE 'unknown%') ORDER BY tons DESC",
        (_ed_max,)).fetchall() if _ed_max else []
    _cn7 = [r for r in _ed7 if "china" in (r[3] or "").lower()]

    def _ed_burst(com=None):
        """日度大单聚类突发判定：当前 7 天对华条数超历史同季（±10 天窗）最大 7 天条数且 ≥3 条。"""
        if not _ed_max:
            return None
        anchor = _date.fromisoformat(_ed_max)

        def _q(w_lo, w_hi, y=None):
            sql = ("SELECT published, tons FROM esr_daily WHERE "
                   "dest LIKE 'China%' AND published BETWEEN ? AND ?")
            args = [w_lo, w_hi]
            if com:
                sql += " AND commodity=?"
                args.append(com)
            if y:
                sql += " AND substr(published,1,4)=?"
                args.append(str(y))
            return c.execute(sql, args).fetchall()

        cur = _q((anchor - _td(days=6)).isoformat(), _ed_max)
        cur_n, cur_t = len(cur), sum(t or 0 for _, t in cur)
        base_max, base_txt = 0, []
        for (y,) in c.execute(
                "SELECT DISTINCT substr(published,1,4) FROM esr_daily WHERE "
                "dest LIKE 'China%' ORDER BY 1").fetchall():
            if int(y) == anchor.year:
                continue
            try:
                mid = _date(int(y), anchor.month, anchor.day)
            except ValueError:  # 02-29 公告日:退化到 03-01 同季窗
                mid = _date(int(y), 3, 1)
            ev = _q((mid - _td(days=10)).isoformat(),
                    (mid + _td(days=10)).isoformat(), y)
            mx = 0
            for i, (p, _) in enumerate(ev):
                d0 = _date.fromisoformat(p)
                mx = max(mx, sum(1 for p2, _ in ev[i:]
                                 if 0 <= (_date.fromisoformat(p2) - d0).days
                                 <= 6))
            base_max = max(base_max, mx)
            base_txt.append(f"{y}年最佳7天 {mx} 条")
        return dict(n=cur_n, tons=cur_t, base_max=base_max,
                    base="、".join(base_txt),
                    burst=cur_n > base_max and cur_n >= 3)

    _burst_all = _ed_burst()
    _ED_CN6 = {"soybeans": "大豆", "corn": "玉米", "wheat": "小麦",
               "sorghum": "高粱", "soybean oil": "豆油",
               "soybean meal": "豆粕", "rice": "稻米"}
    _CN2ED = {v: k for k, v in _ED_CN6.items()}
    _parts, _alert, _surge = [], False, False
    for g, e in sorted(esr_data.items(), key=_row_key):
        d = radar_diag.get(e["cn"], {})
        lite = radar_light.get(e["cn"], "").split("<")[0]
        if "停买持续" in lite:
            since = (re.search(r"自 ([\d-]+)",
                               radar_light.get(e["cn"], "")) or [None, "?"])[1]
            _parts.append(f"{e['cn']}结构性停买(自 {since})")
        elif "摩擦" in lite:
            _parts.append(f"🔴 {e['cn']}摩擦信号")
            _alert = True
        elif (e["ns"] or 0) < 0:
            _parts.append(f"{e['cn']}洗船 {e['ns'] / _WT:+.1f} 万吨")
        elif "正常" in lite and d.get("net4"):
            _parts.append(f"{e['cn']}采购正常(近4周 {d['net4'] / _WT:+,.0f} 万吨)")
    if _cn7 and max(r[2] for r in _cn7) >= 500000:
        _surge = True
    if _burst_all and _burst_all["burst"]:
        _surge = True
    _pills = []
    for pub, com, tons, dest in _ed7[:6]:
        tons_v = tons or 0
        mega = tons_v >= 500000
        flag = "🇨🇳" if "china" in (dest or "").lower() else "❓"
        pub_s = _esc((pub or "")[5:])
        com_s = _esc(_ED_CN6.get(com, com))
        _pills.append(
            f'<span class="s6-pill s6-pill--{"mega" if mega else "norm"}">'
            f'{"🔥 " if mega else ""}{pub_s} '
            f'{com_s} {flag}{tons_v / _WT:+.1f}万吨</span>')
    _banner_cls = ("s6-banner--alert" if _alert else
                   "s6-banner--surge" if _surge or (not _parts) else "")
    _cn7_txt = (f"对华 {len(_cn7)} 条共 "
                f"{sum(r[2] for r in _cn7) / _WT:,.1f} 万吨"
                if _cn7 else "无对华/未知大单")
    if _burst_all and _burst_all["burst"]:
        _cn7_txt += (f" ⚡聚类突发(7天 {_burst_all['n']} 条 > "
                     f"近3年同季基线 {_burst_all['base_max']} 条)")
    html.append(
        f'<div class="s6-banner {_banner_cls}">'
        f'<div class="s6-verdict"><span>⚡ 3秒结论:</span>'
        f'<span title="按规则自动拼装(阈值见下方'
        f'口径抽屉)">{";".join(_parts) or "全部正常"}</span></div>'
        f'<div class="s6-flash">'
        f'<span class="note" title="USDA 24h 强制申报通道(单笔≥10万吨),'
        f'比周报最多快 6 天;洗船/解约不走此通道——看周净签约负值">'
        f'📡 近7日大单({_cn7_txt}):</span>' + "".join(_pills) + "</div></div>")

    # ---- L1:三品种双腿矩阵 ----
    _mtx = ["<table><tr><th>品种 / 判定</th>"
            "<th title='FAS 日度公告(近7天,单日≥10万吨次日公告);❓未知目的"
            "地常为中国隐蔽买盘;小字=对华7天条数 vs 近3年同季(±10天窗)任意"
            "7天最大条数,超基线且≥3条=⚡聚类突发'>日度突发(近7天)</th>"
            "<th title='ESR 周度净签约(net_sales);负值=洗船/解约(唯一法律"
            "强制直接信号);微柱绿柱向下=洗船、红柱向上=采购、灰点=零签约;"
            "小字=近4周净的历史同季同窗分位(day-of-season 锚定)——回答"
            "“最近几周签约是否正常”'>周净签约(近8周微柱)</th>"
            "<th title='未装船在手合同(outstanding);小字=本季累计签约的"
            "历史同季分位(进度条);悬停见年度进度(检验/承诺口径)'"
            ">在手未装 / 同季分位</th>"
            "<th title='FGIS 物理装船(检验腿);分位≤15%或停流=异常;"
            "悬停见同比与美国产量'>物理装船(检验腿)</th>"
            "<th title='签约领先装船4-8周,双腿交叉识别买而不运/存量耗尽'"
            ">传导诊断</th></tr>"]
    for g, e in sorted(esr_data.items(), key=_row_key):
        cn = e["cn"]
        d = radar_diag.get(cn, {})
        f = _fg_by_g.get(g)
        lite = radar_light.get(cn, "—").split("<")[0]
        _pillc = ("cancel" if "摩擦" in lite else
                  "struct" if "停买" in lite else
                  "warn" if "单腿" in lite or (e["ns"] or 0) < 0 else "ok")
        # col2 日度
        _d_cn = sum(r[2] for r in _cn7 if _ED_CN6.get(r[1]) == cn)
        _d_unk = sum(r[2] for r in _ed7
                     if "unknown" in (r[3] or "").lower()
                     and _ED_CN6.get(r[1]) == cn)
        _b = _ed_burst(_CN2ED.get(cn))
        _bnote = ""
        if _b and not (_b["n"] == 0 and _b["base_max"] == 0):
            # 双零(本季与历季同季均无对华大单)=通道无信息量,不显示
            _bflag = ("⚡聚类突发" if _b["burst"] else "")
            _bnote = (f"<br><span class='note' title='聚类基线=近3年同季"
                      f"(公告日±10天窗)内任意滚动7天的对华公告最大条数"
                      f"({_b['base']});⚡=当前7天 {_b['n']} 条超基线 "
                      f"{_b['base_max']} 且≥3条;洗船/取消不走此通道'>"
                      f"对华7天 {_b['n']} 条 ｜ 同季基线 "
                      f"{_b['base_max']} 条{_bflag}</span>")
        # col4 同季分位
        _se = re.search(r">(\d+)%·", e["season"] or "")
        _ps = int(_se.group(1)) if _se else None
        # col5 检验
        if f:
            st, share, yoy, pace = (f[2], f[5], f[3], f[6])
            fp = st.get("pct")
            last_fg = st.get("latest_value") or 0
            fg8 = [t for _, t in (fgis_by_grain.get(g) or [])[-8:]]
        else:
            fp, last_fg, fg8, share, yoy, pace = None, 0, [], None, None, "—"
        _tip5 = (f"FGIS 检验:当周 {last_fg:,.0f} 吨,4周分位 "
                 f"{fp:.0f}%\n中国占比 {share:.0f}%(全期基线见节首)"
                 if fp is not None else "FGIS 无对华流")
        if yoy is not None:
            _tip5 += f"\n同比(4周vs去年同窗) {yoy:+.0f}%"
        _clean = lambda x: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x or "")).strip()  # noqa: E731
        _tip4 = (f"在手 {e['out']:,.0f} 吨(未知另有 {e['unk'][0]:,.0f});"
                 f"\n够装 {e['cover']}\n年度进度:检验口径 {_clean(pace)} / "
                 f"承诺口径 {_clean(e['commit'])} "
                 "(各÷USDA 全年出口预估,Δpp=较 5 年同周)")
        _fric, _fbad = d.get("fric"), d.get("fbad")
        if _fric and _fbad:
            _chain = ('<span class="s6-pill s6-pill--cancel">双腿停流</span>')
        elif _fric:
            _chain = ('<span class="s6-pill s6-pill--warn">签约断流</span>')
        elif _fbad:
            _chain = ('<span class="s6-pill s6-pill--warn">存量消耗</span>')
        else:
            _chain = ('<span class="s6-pill s6-pill--ok">双腿顺畅</span>')
        ns8 = [v / _WT for _, v in e["ns8"]]
        ns_cls = ("s6-neg" if (e["ns"] or 0) < 0 else
                  "s6-pos" if (e["ns"] or 0) > 0 else "s6-zero")
        _w4 = e.get("win4")
        if _w4 and _w4["sum"] > 0:
            _w4note = (f"<span class='note' title=\"{_w4['tip']}\">"
                       f"近4周净 {_w4['sum'] / _WT:+,.1f} 万吨 · "
                       f"同窗 {_w4['pct']:.0f}%·{_w4['word']}"
                       + ("⚡同窗最高" if _w4["top"] else "")
                       + "</span>")
        elif _w4:
            _w4note = (f"<span class='note' title=\"{_w4['tip']}\">"
                       f"近4周净 {_w4['sum'] / _WT:+,.1f} 万吨·"
                       f"{_w4['word']}</span>")
        else:
            _w4note = f"<span class='note'>近4周净 {e['net4'] / _WT:+,.1f} 万吨</span>"
        _mtx.append(
            f"<tr><td><b>{cn}</b><br>"
            f'<span class="s6-pill s6-pill--{_pillc}" title="{radar_tip.get(cn, "")}">'
            f"{lite}</span></td>"
            f'<td><span title="近7天日度公告:对华 {_d_cn / _WT:,.1f} 万吨'
            f'、未知 {_d_unk / _WT:,.1f} 万吨(≥10万吨/条)">'
            f'<b class="{"s6-pos" if _d_cn else "s6-zero"}">'
            f"{(_d_cn + _d_unk) / _WT:+,.1f} 万吨</b></span><br>"
            f"<span class='note'>🇨🇳 {_d_cn / _WT:,.1f} ｜ ❓ "
            f"{_d_unk / _WT:,.1f}</span>{_bnote}</td>"
            f'<td><div class="s6-flex" title="最新周 {e["w"]} 对华净 '
            f'{e["ns"]:,.0f} 吨;未知净 {e["unk_net"] or 0:,.0f} 吨">'
            f'<b class="{ns_cls}">{e["ns"] / _WT:+,.1f}</b>'
            + _s6_spark(ns8) + "</div>" + _w4note + "</td>"
            f'<td class="s6-flex" style="display:block" title="{_tip4}">'
            f"{e['out'] / _WT:,.1f} 万吨"
            + (f"<br><span class='note'>同季 {_ps}%"
               f'<span class="s6-pbar"><i class="'
               f'{"low" if _ps <= 30 else "high" if _ps >= 70 else ""}"'
               f' style="width:{_ps}%;"></i></span></span>' if _ps is not None
               else "<br><span class='note'>—</span>")
            + "</td>"
            f'<td><div class="s6-flex" title="{_tip5}">'
            f"<div><b>{last_fg / _WT:,.1f}</b> 万吨/周<br>"
            f"<span class='note'>4周分位 {f'{fp:.0f}%' if fp is not None else '—'} ｜ 占美 "
            f"{f'{share:.0f}%' if share is not None else '—'}</span></div>"
            + _s6_line(fg8) + "</div></td>"
            f"<td>{_chain}</td></tr>")
    _mtx.append("</table>")
    html.append("".join(_mtx))

    # ---- L2 抽屉 1:近 12 周全链对齐(日度大单×周签约×装船,跨源印证)----
    _wk_rows = []
    for g, e in sorted(esr_data.items(), key=_row_key):
        cc = dict((v, k) for k, v, in _ESR_COM.items()).get(e["cn"]) or \
            {"大豆": 801, "玉米": 401, "高粱": 701}[e["cn"]]
        wk = c.execute(
            "SELECT week_end, net_sales, outstanding, nextmy_outstanding "
            "FROM esr_weekly WHERE commodity_code=? AND country_code=5700 "
            "ORDER BY week_end DESC LIMIT 12", (cc,)).fetchall()
        wk_u = {d: v for d, v in c.execute(
            "SELECT week_end, net_sales FROM esr_weekly WHERE "
            "commodity_code=? AND country_code=9990", (cc,))}
        fg_d = dict(fgis_by_grain.get(g) or [])
        for w_end, ns, out, nmo in sorted(wk, reverse=True):
            wk_lo = (_date.fromisoformat(w_end) - _td(days=6)).isoformat()
            # esr_daily.commodity 存储小写品种名，按 _CN2ED 映射匹配
            dd = c.execute(
                "SELECT SUM(CASE WHEN dest LIKE 'China%' THEN tons ELSE 0 END),"
                " SUM(CASE WHEN dest LIKE 'unknown%' THEN tons ELSE 0 END) "
                "FROM esr_daily WHERE published BETWEEN ? AND ? AND "
                "commodity=?", (wk_lo, w_end, _CN2ED.get(e["cn"], g))).fetchone()
            dcn, dunk = (dd[0] or 0) / _WT, (dd[1] or 0) / _WT
            _wk_rows.append(
                f"<tr><td class='note'>{w_end}</td><td><b>{e['cn']}</b></td>"
                f"<td class='{'s6-pos' if dcn else ''}'>"
                f"{dcn + dunk:+,.1f}</td>"
                f"<td class='{'s6-neg' if (ns or 0) < 0 else 's6-pos' if ns else 's6-zero'}'>"
                f"{(ns or 0) / _WT:+,.1f}</td>"
                f"<td class='note'>{(wk_u.get(w_end) or 0) / _WT:+,.1f}</td>"
                f"<td>{(out or 0) / _WT:,.1f}</td>"
                f"<td class='note'>{(nmo or 0) / _WT:,.1f}</td>"
                f"<td>{(fg_d.get(w_end) or 0) / _WT:,.1f}</td></tr>")
    if _wk_rows:
        html.append(
            "<details><summary>📅 近 12 周全链对齐明细(日度大单×周净签约×"
            "在手×FGIS 装船,按周并排跨源印证)</summary>"
            "<table><tr><th>周结束</th><th>品种</th>"
            "<th>日度大单(万吨,对华+未知)</th><th>对华周净签约</th>"
            "<th>未知周净</th><th>在手未装</th><th>新季预售</th>"
            "<th>FGIS 装船</th></tr>" + "".join(_wk_rows) + "</table>"
            + "</details>")

    # ---- L2 抽屉 2:指标计算口径 ----
    html.append(
        "<details><summary>🧭 指标计算口径</summary>"
        "<ul>"
        "<li><b>状态胶囊</b>:签约腿异常=近 4 个发布周对华无正净签约;"
        "检验腿异常=FGIS 对华 4 周分位 ≤15% 或停流(>10 周无检验)——"
        "双腿 🔴 摩擦 / 单腿 🟡 / 无 🟢 / 红段 ≥12 周 🟠 停买持续。</li>"
        "<li><b>日度突发</b>:近 7 天对华+未知目的地公告,单条 ≥50 万吨"
        "标 🔥;⚡聚类突发=7 天条数 > 各历史年同季(公告日 ±10 天窗)任意"
        "7 天最大条数,且 ≥3 条。</li>"
        "<li><b>周净签约同窗分位</b>:近 4 周对华净签约(day-of-season "
        "锚定 28 天窗,零活动周计 0)在历史各季同窗分布中的分位(中秩,"
        "并列计半)——≥70% 偏高 / 30-70 正常 / ≤30% 偏低 / ⚡=严格破"
        "同窗纪录;4 周合计 <25 万吨=零星采购,不触发偏高。</li>"
        "<li><b>在手同季分位</b>:本季累计净签约在历史各季同进度累计的"
        "分布中的分位。</li>"
        "<li><b>年度进度</b>(在手格悬停):(累计检验 或 累计装船+在手,"
        "对华+未知两腿)÷ USDA 全年出口预估,较近 5 营销年同周 Δpp。</li>"
        "</ul></details>")

    # ---- L2 抽屉 3:序列图(既有,异常在前+状态标注)----
    _fig_order = []
    for g, *_ in sorted(
            (f for f in fgis_figs if f[0] in esr_data),
            key=lambda x: (x[2].get("pct") if x[2].get("pct") is not None
                           else 50)):
        _fig_order.append(g)
    _all_figs = []
    for g in _fig_order:
        _all_figs.append(next(fig for *_, fig in
                              (f for f in fgis_figs if f[0] == g)))
        for _, fig in (f for f in esr_figs if f[0] == g):
            _all_figs.append(fig)
    for *_, fig in (f for f in fgis_figs if f[0] not in esr_data):
        _all_figs.append(fig)
    if _all_figs:
        _tagline = " · ".join(
            f"{esr_data[g]['cn']} "
            f"{(radar_light.get(esr_data[g]['cn']) or '—').split('<')[0]}"
            for g in _fig_order if g in esr_data)
        html.append(
            f"<details><summary>📊 {len(_all_figs)} 张对华采购序列图"
            "(异常在前,标题带状态;检验/在手/净签约 × 全史+近 6 月放大,"
            f"4 周均线)——{_tagline}</summary>"
            + "".join(_all_figs) + "</details>")

    # ============ 六、全球粮食供需与库存时钟（USDA PSD） ============
    # PSD 内存视图缓存（单次 SQL 整表载入）
    _psd_cache: list[dict] = [{}]

    def _load_psd_cache(snap):
        cache = {}
        if snap:
            q = c.execute(
                "SELECT commodity, country, attribute, marketing_year, value "
                "FROM psd_vintage WHERE snapshot_date=?", (snap,))
        else:
            q = c.execute(
                "SELECT commodity, country, attribute, marketing_year, value "
                "FROM psd_annual")
        for com, ct, attr, my, val in q:
            cache.setdefault(com, {}).setdefault(ct, {}).setdefault(attr, {})[my] = val
        return cache

    def _psd_dict(commodity, attr, country="World"):
        return _psd_cache[0].get(commodity, {}).get(country, {}).get(attr, {})

    def _cons_dict(commodity, country="World"):
        """国内消费字典：优先官方 domestic_consumption，缺失时按总供给−出口−期末库存计算。"""
        off = _psd_dict(commodity, "domestic_consumption", country)
        if off:
            return {my: v for my, v in off.items() if v is not None and v > 0}
        ts = _psd_dict(commodity, "total_supply", country)
        ex = _psd_dict(commodity, "exports", country)
        st = _psd_dict(commodity, "ending_stocks", country)
        out = {}
        for my in set(ts) & set(ex) & set(st):
            if None in (ts[my], ex[my], st[my]):
                continue
            val = ts[my] - ex[my] - st[my]
            if val > 0:
                out[my] = val
        return out

    def _excn_series(commodity):
        """全球(除中国)可撑月数的全窗历史序列。"""
        ts_d = _psd_dict(commodity, "total_supply")
        st_d = _psd_dict(commodity, "ending_stocks")
        ts_cn = _psd_dict(commodity, "total_supply", "China")
        st_cn = _psd_dict(commodity, "ending_stocks", "China")
        out = []
        for my_ in sorted(set(st_d) & set(ts_d)):
            try:
                den = ((ts_d[my_] - ts_cn.get(my_, 0))
                       - (st_d[my_] - st_cn.get(my_, 0)))
                v = (12.0 * (st_d[my_] - st_cn.get(my_, 0)) / den) if den > 0 else None
            except (TypeError, KeyError):
                v = None
            if v:
                out.append(v)
        return out

    snap_dates = [r[0] for r in c.execute(
        "SELECT DISTINCT snapshot_date FROM psd_vintage "
        "ORDER BY snapshot_date")]
    win = _wasde_window(cfg, snap_dates) if snap_dates else None

    # 发布同步快照：WASDE 可见日后首份数值异于发布前基线的快照（限定在下次发布前）
    sync = None
    if win and win["base"] and win["r"]:
        _a_cur = _wasde_rel_avail(win["r"])
        _a_next = (_wasde_rel_avail(win["pending"])
                   if win["pending"] else None)
        for s in snap_dates:
            if s < _a_cur:
                continue
            if _a_next and s >= _a_next:
                break
            if c.execute(
                    "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity "
                    "AND b.attribute=a.attribute AND b.country=a.country "
                    "AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.value <> b.value",
                    (win["base"], s)).fetchone()[0]:
                sync = s
                break

    def _psd_view(snap):
        """计算 §六 库存时钟矩阵（snap=None 取 psd_annual 现值，否则取指定 psd_vintage 快照）。"""
        _old = _psd_cache[0]
        _psd_cache[0] = _load_psd_cache(snap)
        try:
            psd_items = []
            for e in cfg.get("psd", []):
                wser = _psd_stu_series(_psd_cache[0].get(e["id"], {}))
                if not wser:
                    continue
                my, _ = wser[-1]
                st_d = _psd_dict(e["id"], "ending_stocks")
                ts_d = _psd_dict(e["id"], "total_supply")
                ts_cn = _psd_dict(e["id"], "total_supply", "China").get(my)
                s_cn = _psd_dict(e["id"], "ending_stocks", "China").get(my)
                excn_m = None
                if (None not in (st_d.get(my), ts_d.get(my), s_cn, ts_cn)
                        and (ts_d.get(my) - ts_cn) - (st_d.get(my) - s_cn) > 0):
                    excn_m = 12.0 * (st_d.get(my) - s_cn) / (
                        (ts_d.get(my) - ts_cn) - (st_d.get(my) - s_cn))
                _excn_hist = _excn_series(e["id"])
                psd_items.append({
                    "id": e["id"], "name": e["name"], "my": my,
                    "wser": wser, "excn": excn_m, "excn_hist": _excn_hist,
                    "excn_pct": (indicators.percentile_of(excn_m, _excn_hist)
                                 if excn_m and len(_excn_hist) >= 6 else None),
                })
            psd_my = max((it["my"] for it in psd_items), default=None)
            psd_first = min((it["wser"][0][0] for it in psd_items), default="—")

            by_id = {it["id"]: it for it in psd_items}
            _cols = [e["id"] for e in cfg.get("psd", []) if e["id"] in by_id]
            _cn_of = {x: by_id[x]["name"] for x in _cols}

            def _mo_series(commodity, country):
                """(品种, 国家) 结转可撑月数历史序列（世界÷国内消费，国家÷总消失）。"""
                st_d = _psd_dict(commodity, "ending_stocks", country)
                if not st_d:
                    return []
                if country == "World":
                    den_d = _cons_dict(commodity, country)
                else:
                    ts_d = _psd_dict(commodity, "total_supply", country)
                    den_d = {my: ts_d[my] - v for my, v in st_d.items()
                             if my in ts_d and ts_d[my] is not None and v is not None
                             and ts_d[my] - v > 0}
                return [(my, 12.0 * st_d[my] / den_d[my])
                        for my in sorted(set(st_d) & set(den_d))
                        if st_d[my] is not None and den_d[my] is not None and den_d[my] > 0]

            def _s7_lit(pct, d, pct_only):
                """点灯:世界/合计行(pct_only)分位即点;国家行须再较上年降≥0.3 月。"""
                if pct is None:
                    return None
                if not pct_only and not (d is not None and d <= -0.3):
                    return None
                if pct <= 15:
                    return "red"
                if pct <= 35:
                    return "org"
                return None

            def _s7_cell(m, d, pct, pct_only, mid="", label=""):
                """渲染库存时钟单个单元格（可撑月数 + 历史分位角标 + 较上年 Δ 微柱，量程 ±2.0 月）。"""
                if d is not None and abs(d) < 0.05:
                    d = 0.0
                lit = _s7_lit(pct, d, pct_only)
                if m is None:
                    return "<td class='s7-na'>—</td>"
                cls = f" s7-cell-{lit}" if lit else ""
                ptg = ""
                if pct is not None:
                    pc = f" s7-ptg-{lit}" if lit else ""
                    ptg = f"<span class='s7-ptg{pc}'>分位{pct:.0f}%</span>"
                bar = dtxt = ""
                if d is not None:
                    if d < 0:
                        w = min(-d * 24.0, 48.0)
                        bar = f"<div class='s7-bar-neg' style='width:{w:.0f}%'></div>"
                        tc = "s7-dt-neg"
                    elif d > 0:
                        w = min(d * 24.0, 48.0)
                        bar = f"<div class='s7-bar-pos' style='width:{w:.0f}%'></div>"
                        tc = "s7-dt-pos"
                    else:
                        tc = "s7-dt-0"
                    dtxt = f"<span class='s7-dt {tc}'>{d:+.1f}月</span>"
                return (f"<td class='s7-cell{cls}'>"
                        f"<div class='s7-top'><span class='s7-val'>{m:.1f}"
                        f"<span class='s7-unit'>月</span></span>{ptg}</div>{mid}"
                        f"<div class='s7-bar-row'><div class='s7-track'>"
                        f"<div class='s7-zero'></div>{bar}</div>{dtxt}</div></td>")

            def _s7_spark(pairs, lit, pct):
                """世界行火花线:全窗可撑月迷你曲线(点亮=红/橙;分位≥80=绿=偏厚;
                其余灰),端点圆点=当季位置。"""
                if len(pairs) < 4:
                    return ""
                vs = [v for _, v in pairs]
                lo, hi = min(vs), max(vs)
                span = max(hi - lo, 1e-6)
                pts = " ".join(
                    f"{i * 100.0 / (len(vs) - 1):.1f},"
                    f"{21.0 - (v - lo) / span * 18.0:.1f}"
                    for i, v in enumerate(vs))
                ly = 21.0 - (vs[-1] - lo) / span * 18.0
                col = ("#dc2626" if lit == "red" else "#d97706" if lit == "org"
                       else "#10b981" if (pct is not None and pct >= 80) else "#64748b")
                return (f"<div class='s7-spark'><svg viewBox='0 0 100 24'>"
                        f"<polyline fill='none' stroke='{col}' stroke-width='1.6' "
                        f"points='{pts}'/><circle cx='100' cy='{ly:.1f}' r='2.4' "
                        f"fill='{col}'/></svg></div>")

            def _s7_world_cell(x):
                pairs = _mo_series(x, "World")
                if not pairs:
                    return _s7_cell(None, None, None, True)
                ms = [v for _, v in pairs]
                m = ms[-1]
                d = ms[-1] - ms[-2] if len(ms) > 1 else None
                pct = indicators.percentile_of(m, ms[:-1]) if len(ms) >= 6 else None
                lit = _s7_lit(pct, d, True)
                return _s7_cell(m, d, pct, True,
                                _s7_spark(pairs, lit, pct), f"世界·{_cn_of[x]}")

            def _s7_excn_cell(x):
                it = by_id[x]
                m, hist, pct = it["excn"], it["excn_hist"], it["excn_pct"]
                if m is None or not hist:
                    return _s7_cell(None, None, None, True)
                d = hist[-1] - hist[-2] if len(hist) > 1 else None
                return _s7_cell(m, d, pct, True, "", f"除中国·{_cn_of[x]}")

            def _s7_cty_cell(x, country, cn):
                pairs = _mo_series(x, country)
                if not pairs:
                    return _s7_cell(None, None, None, False)
                ms = [v for _, v in pairs]
                m = ms[-1]
                d = ms[-1] - ms[-2] if len(ms) > 1 else None
                pct = indicators.percentile_of(m, ms[:-1]) if len(ms) >= 6 else None
                return _s7_cell(m, d, pct, False, "", f"{cn}·{_cn_of[x]}")

            _GRAN_B = [("United States", "美国", "玉米·大豆"),
                       ("Brazil", "巴西", "大豆·食糖"),
                       ("Argentina", "阿根廷", "大豆·玉米"),
                       ("European Union", "欧盟", "小麦主产"),
                       ("Russia", "俄罗斯", "小麦出口锚"),
                       ("Ukraine", "乌克兰", "小麦·玉米"),
                       ("Australia", "澳大利亚", "小麦出口")]
            _GRAN_C = [("India", "印度", "政策市"),
                       ("China", "中国", "国储池")]

            _mtx = ["<div class='s7-wrap'><table class='s7'>"
                    "<tr><th style='width:158px'>视角 / 粮仓</th>"
                    + "".join(
                        f"<th>{_cn_of[x]}<br><span class='note'>{psd_my} 季末结转"
                        "</span></th>" for x in _cols)
                    + "</tr>",
                    "<tr><td class='s7-cty s7-cty-world'>🌍 世界"
                    "<span class='s7-badge'>仅消费分母</span></td>"]
            for x in _cols:
                _mtx.append(_s7_world_cell(x))
            _mtx.append("</tr><tr>"
                        "<td class='s7-cty s7-cty-agg'>全球(除中国)"
                        "<span class='s7-badge'>可贸易</span></td>")
            for x in _cols:
                _mtx.append(_s7_excn_cell(x))
            _mtx.append("</tr>"
                        f"<tr class='s7-grp'><td colspan='{1 + len(_cols)}'>▼ 主要可贸易"
                        "粮仓(分母=国内消费+出口)</td></tr>")
            for code, cn, badge in _GRAN_B:
                _mtx.append(f"<tr><td class='s7-cty'>{cn}"
                            + (f"<span class='s7-badge'>{badge}</span>" if badge else "")
                            + "</td>")
                for x in _cols:
                    _mtx.append(_s7_cty_cell(x, code, cn))
                _mtx.append("</tr>")
            _mtx.append(f"<tr class='s7-grp'><td colspan='{1 + len(_cols)}'>▼ 政策市与战略缓冲池"
                        "(库存哲学不同于商业粮仓:受出口管制/收储政策主导,"
                        "高库存≠国际可贸易余量)</td></tr>")
            for code, cn, badge in _GRAN_C:
                _mtx.append(f"<tr><td class='s7-cty s7-cty-pol'>{cn}"
                            + (f"<span class='s7-badge'>{badge}</span>" if badge else "")
                            + "</td>")
                for x in _cols:
                    _mtx.append(_s7_cty_cell(x, code, cn))
                _mtx.append("</tr>")
            # 棕榈油主产国组（仅展示主产与政策市相关品种，纯进口列静音）
            _GRAN_D = [("Indonesia", "印尼", "棕榈主产",
                        {"palmoil", "rice", "sugar"}),
                       ("Malaysia", "马来西亚", "棕榈主产", {"palmoil"})]
            _mtx.append(f"<tr class='s7-grp'><td colspan='{1 + len(_cols)}'>▼ 棕榈油"
                        "主产国(出口政策市;热带纯进口列已静音)</td></tr>")
            for code, cn, badge, allow in _GRAN_D:
                _mtx.append(f"<tr><td class='s7-cty'>{cn}"
                            + (f"<span class='s7-badge'>{badge}</span>" if badge else "")
                            + "</td>")
                for x in _cols:
                    if x in allow:
                        _mtx.append(_s7_cty_cell(x, code, cn))
                    else:
                        _mtx.append("<td class='s7-na'>—</td>")
                _mtx.append("</tr>")
            _mtx.append("</table></div>")

            return (psd_items, psd_my, psd_first, "".join(_mtx))
        finally:
            _psd_cache[0] = _old

    # 主矩阵锚定最近 WASDE 定稿快照（无同步快照时回退现值），并统计当季实质待决行数
    _psd_live = _psd_view(None) if sync else None
    psd_items, psd_my, psd_first, _mtx_html = _psd_view(sync)
    _pend_n = (c.execute(
        "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
        "ON b.snapshot_date=? AND b.commodity=a.commodity "
        "AND b.attribute=a.attribute AND b.country=a.country "
        "AND b.marketing_year=a.marketing_year "
        "WHERE a.snapshot_date=? AND a.marketing_year=? "
        "AND a.value <> b.value AND ABS(a.value - b.value) >= ABS(b.value) * 0.001",
        (win["last"], sync, psd_my)).fetchone()[0]
        if (sync and win and psd_my) else 0)

    html.append("<h2>六、全球粮食供需与库存时钟</h2>"
                "<p class='note'>数据来源:USDA PSD。</p>"
                f"<p class='note'>数据窗口:{psd_first} 至 {psd_my} 营销年"
                "(WASDE 月度修订)。</p>")
    html.append(_mtx_html)
    html.append(
        "<p class='note'>各列=" + (psd_my or "—") + " 营销年季末结转——季末"
        "日期随国家而异,南半球(巴/阿/澳)错约半年,勿与北半球行比水平。"
        "格内:主数=<b>可撑月数</b>,「分位%」=自身历史分位,微柱=较上年增减"
        "(左<b>绿</b>=变薄·利多/右<b>红</b>=变厚·利空);红/橙格=分位告警,"
        "正常格静默,非主产格「—」。🌍世界行折线=全窗走势,分母=全球国内消费;"
        "「全球(除中国)」=剔国储后的可贸易缓冲。</p>")
    if sync and win:
        html.append(
            f"<p class='note'>本矩阵锚={win['v1']} 月 WASDE "
            f"定稿快照({sync});其后的 PSD 滚动修订见下方对应节。</p>")

    # WASDE 修订考古
    if snap_dates:
        if win and win["base"]:
            _v0l = f"{win['v0']} 月 WASDE" if win["v0"] else "归档前基线"
            _sum = f"{_v0l} → {win['v1']} 月 WASDE 改了什么"
        elif win:
            _sum = f"待 {win['pending']} WASDE 开窗"
        else:
            _sum = "待配置发布日历"
        html.append("<h3>WASDE 修订考古:" + _sum + "</h3>")
    if win and win["base"]:
        d0, d1 = win["base"], sync
        v1 = win["v1"]
        if d1 is None:
            # 已发布但数据未到:出说明不出全 0 表(零差异≠无修订——发布
            # 已过,只欠 PSD 接口把新数放出来;或该版确无修订)
            html.append(
                "<p class='note'>⏸ <b>月度修订幅度表:待数据</b>——"
                f"<b>{v1} 月 WASDE</b> 已于 {win['r']} 发布,发布前基线 "
                f"{d0} 之后尚未检测到数值变更快照:PSD 接口随发布更新偶"
                "有延后(数小时至数日),每日 collect 检测到变更即追加当日"
                "快照,数值入档当天本表自动出现。</p>")
        else:
            def _vint_at(cid, ct, attr, sd):
                r_ = c.execute(
                    "SELECT value FROM psd_vintage WHERE commodity=? AND "
                    "country=? AND attribute=? AND marketing_year=? AND "
                    "snapshot_date=?",
                    (cid, ct, attr, psd_my, sd)).fetchone()
                return r_[0] if r_ else None

            def _dpct(fn):
                a_, b_ = fn(d0), fn(d1)
                if a_ is None or b_ is None or not a_:
                    return None
                return 100.0 * (b_ - a_) / a_

            def _rv(v, unit="", cap=3):
                """修订量自适应小数位格式化（非零小值自动加深位数，零值显示「持平」）。"""
                if v is None:
                    return "—"
                for p in range(1, cap + 1):
                    if round(abs(v), p) >= 10 ** -p:
                        return f"{v:+.{p}f}{unit}"
                return "持平"

            rv_rows = [f"<table><tr><th>品种</th><th>产量修订</th>"
                       "<th>期末库存修订</th><th>可撑月数修订</th><th>解读</th></tr>"]
            for cid, nm, ct in ([(it["id"], it["name"], "World") for it in psd_items]
                                + [("rice", "稻米(印度)", "India"),
                                   ("wheat", "小麦(印度)", "India")]):
                dp = _dpct(lambda sd, _c=cid, _t=ct:
                           _vint_at(_c, _t, "production", sd))
                ds = _dpct(lambda sd, _c=cid, _t=ct:
                           _vint_at(_c, _t, "ending_stocks", sd))

                def _mo(sd, _c=cid, _t=ct):
                    st_ = _vint_at(_c, _t, "ending_stocks", sd)
                    if st_ is None:
                        return None
                    cons_ = _vint_at(_c, _t, "domestic_consumption", sd)
                    if cons_ is None:
                        ts_ = _vint_at(_c, _t, "total_supply", sd)
                        ex_ = _vint_at(_c, _t, "exports", sd)
                        if None in (ts_, ex_):
                            return None
                        cons_ = ts_ - ex_ - st_
                    return 12.0 * st_ / cons_ if cons_ > 0 else None

                m0v, m1v = _mo(d0), _mo(d1)
                dm = (m1v - m0v
                      if m0v is not None and m1v is not None else None)
                parts = []
                if ds is not None and abs(ds) >= 3:
                    parts.append("⚠️ 库存大修订")
                if dp is not None and abs(dp) >= 1:
                    parts.append("⚠️ 产量大修订")
                if ds is not None and abs(ds) < 1 and (dp is None or abs(dp) < 0.3):
                    parts.append("基本持平")
                rv_rows.append(
                    f"<tr><td>{nm}</td>"
                    + f"<td>{_rv(dp, unit='%')}</td>"
                    f"<td>{_rv(ds, unit='%')}</td>"
                    f"<td>{_rv(dm, unit=' 月', cap=2)}</td>"
                    f"<td class='note'>{'，'.join(parts) or '—'}</td></tr>")
            rv_rows.append("</table>")
            html.append("".join(rv_rows))
    elif snap_dates:
        if win is None:
            html.append(
                "<p class='note'>⏸ <b>月度修订幅度表:待命</b>——config 缺 "
                "wasde_release_dates(USDA 官方发布日历;每年 12 月补充次年日程)。</p>")
        else:
            if win["pending"]:
                _stat = ("已发布、待 PSD 数值入档"
                         if win["pending"] <= _dtm.date.today().isoformat()
                         else "待发布")
                _pend = f"下一版 {win['pending']} WASDE({_stat})"
                _nb = max((s for s in snap_dates
                           if s < _wasde_rel_avail(win["pending"])),
                          default=None)
            else:
                _pend = "日历已尽——请补次年发布日程(USDA 每年 12 月)"
                _nb = None
            html.append(
                "<p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照"
                f"({snap_dates[0]}→{snap_dates[-1]})均在最近一次发布之后,"
                "无发布前基线可比;" + _pend
                + (f",发布前基线 {_nb} 已在档" if _nb else "")
                + "。数值变更快照入档当天本表自动出现;窗口锚定官方发布日历。</p>")

    # PSD 滚动修订（最近 WASDE 定稿快照 → 当前 PSD 现值）
    if win and win["r"]:
        _a0 = sync
        if not _a0:
            html.append(
                "<p class='note'>⏸ <b>PSD 滚动修订:待数据</b>——"
                f"{win['v1']} 月 WASDE 定稿值尚未在 PSD 入库(同步延后"
                "数小时至数日),定稿锚建立后本表自动出现。</p>")
        if _a0:
            _ptail = (f"(待 {win['pending'][:7]} 月 WASDE 验证)"
                      if win["pending"] else "")
            html.append(f"<h3>PSD 滚动修订:依据当前 PSD,较 {win['v1']} 月 "
                        f"WASDE 定稿{_ptail}</h3>")

            # 逐批次列出自最近 WASDE 同步之后的间期 PSD 实质修订
            _ATTR_CN = {"production": "产量", "ending_stocks": "库存",
                        "imports": "进口", "exports": "出口"}
            _CTY_CN = {"World": "世界", "China": "中国",
                       "United States": "美国", "Brazil": "巴西",
                       "India": "印度", "European Union": "欧盟",
                       "Russia": "俄罗斯", "Ukraine": "乌克兰",
                       "Australia": "澳大利亚", "Argentina": "阿根廷",
                       "Indonesia": "印尼", "Malaysia": "马来西亚",
                       "Thailand": "泰国", "Vietnam": "越南",
                       "Pakistan": "巴基斯坦", "Turkey": "土耳其",
                       "Mexico": "墨西哥", "Canada": "加拿大",
                       "Japan": "日本", "South Korea": "韩国",
                       "Egypt": "埃及", "Iran": "伊朗",
                       "Nigeria": "尼日利亚", "Bangladesh": "孟加拉国",
                       "Philippines": "菲律宾", "Algeria": "阿尔及利亚"}
            _com_cn = {it["id"]: it["name"] for it in psd_items}
            _batches = []
            _ss = [s for s in snap_dates if sync < s <= win["last"]]
            for _i, s in enumerate(_ss):
                sp = sync if _i == 0 else _ss[_i - 1]
                movers = c.execute(
                    "SELECT a.commodity, a.country, a.attribute, "
                    "100.0*(a.value-b.value)/b.value AS pct "
                    "FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity "
                    "AND b.attribute=a.attribute AND b.country=a.country "
                    "AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.marketing_year=? "
                    "AND a.attribute IN ('production','ending_stocks',"
                    "'imports','exports') AND b.value <> 0 "
                    "AND ABS(a.value-b.value) >= ABS(b.value)*"
                    "(CASE WHEN a.country='World' THEN 0.03 ELSE 0.10 END) "
                    "ORDER BY (a.country<>'World'), "
                    "ABS(a.value-b.value)/ABS(b.value) DESC LIMIT 12",
                    (sp, s, psd_my)).fetchall()
                n_all = c.execute(
                    "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity "
                    "AND b.attribute=a.attribute AND b.country=a.country "
                    "AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.value <> b.value",
                    (sp, s)).fetchone()[0]
                if movers:
                    by_com = {}
                    for com, ct, at, pct in movers:
                        by_com.setdefault(com, {}).setdefault(
                            _CTY_CN.get(ct, ct), []).append(
                            _ATTR_CN.get(at, at))
                    parts = [
                        f"{_com_cn.get(k, k)}——"
                        + "、".join(f"{ct}({'/'.join(ats)})"
                                   for ct, ats in v.items())
                        for k, v in by_com.items()]
                    _batches.append(f"📄 {s}:" + ";".join(parts))
                elif n_all:
                    _batches.append(
                        f"📄 {s} 批次:仅历史营销年微调({n_all} 行)")
            if _batches:
                html.append("<p class='note'>"
                            + "<br>".join(_batches) + "</p>")
            else:
                html.append(
                    "<p class='note'>📋 当前 PSD 与定稿一致,无滚动修订。</p>")
            if _psd_live and _pend_n:
                html.append(
                    "<p class='note'>下表=同一矩阵,数据源切换为当前 PSD"
                    "(数据库最新状态,含未发布修订):</p>")
                html.append(_psd_live[3])
    else:
        html.append("<p class='note'>📅 WASDE 修订轨迹归档已启用"
                    f"(现有快照 {len(snap_dates)} 份)——每月首采与数值变更自动"
                    "追加;自第二份起此处显示<b>「月度修订幅度表」</b>。</p>")

    # USDA 官方报告（FAS circular 外链列表）
    _CIR_CN = {"grain": "谷物业(麦/玉米/稻米/大麦)",
               "oilseeds": "油籽业(大豆/棕榈油)", "sugar": "食糖(半年刊)"}
    _cir_all = c.execute(
        "SELECT series, published FROM circular_issue "
        "ORDER BY published DESC, series").fetchall()
    html.append("<h3>USDA 官方报告(FAS circular)</h3>")
    if _cir_all:
        _cir_cut = (today - _td(days=7)).isoformat()
        _latest = {}
        for _s, _pub in _cir_all:   # published 倒序 → 首见即该系列最新
            _latest.setdefault(_s, _pub)
        _cir_rows = sorted(_latest.items(),
                           key=lambda kv: (kv[1] >= _cir_cut, kv[1]),
                           reverse=True)
        html.append("<table><tr><th>发布</th><th>系列</th><th>原文</th></tr>")
        for _s, _pub in _cir_rows:
            _mark = " 🆕" if _pub >= _cir_cut else ""
            _s_safe = re.sub(r"[^A-Za-z0-9_-]", "", str(_s))
            html.append(
                f"<tr><td class='note'>{_esc(_pub)}{_mark}</td>"
                f"<td>{_esc(_CIR_CN.get(_s, _s))}</td>"
                f"<td><a href='https://apps.fas.usda.gov/psdonline/"
                f"circulars/{_s_safe}.pdf' target='_blank' "
                "rel='noopener noreferrer'>源站 PDF</a></td></tr>")
        html.append("</table>")
        html.append(
            "<p class='note'>🆕=近 7 日新刊;每系列常驻一行最新刊;链接直达"
            "源站当前期(同名 URL 每期覆盖,历史期不存档)。节奏:月刊族随"
            "每月 WASDE(10-12 日),糖报 5/11 月半年刊。</p>")
    else:
        html.append(
            "<p class='note'>circular 归档待采集(src-usda "
            "collect_circulars)。</p>")

    # ============ 七、事件守望与乌主权债 ============
    try:
        _nw_days = int((cfg.get("newswatch") or {}).get("days", 30))
    except (TypeError, ValueError):
        _nw_days = 30
    _nw_since = (today - _td(days=_nw_days)).isoformat()
    _nw_rows = c.execute(
        "SELECT published, title, title_cn, publisher, link "
        "FROM news_event WHERE published >= ? ORDER BY published DESC",
        (_nw_since + "T00:00",)).fetchall()
    if _nw_rows:
        html.append(
            "<h2>七、事件守望与乌主权债</h2>"
            "<table><tr><th>时间</th><th>事件(点击标题读原文)</th>"
            "<th>来源</th></tr>")
        for pub, title, title_cn, publisher, link in _nw_rows:
            t_cn = (title_cn or "").split(" - ")[0]
            t_orig = (title or "").split(" - ")[0]
            t_show = t_cn or t_orig          # 中文优先,翻译失败回退英文
            href = _esc(_safe_url(link))
            html.append(
                f"<tr><td class='note'>{_esc((pub or '')[5:10])}</td>"
                f"<td><a href='{href}' target='_blank' rel='noopener noreferrer'>"
                f"{_esc(t_show)}</a></td>"
                f"<td class='note'>{_esc(publisher)}</td></tr>")
        html.append("</table>")
    else:
        html.append(
            "<h2>七、事件守望与乌主权债</h2>"
            "<p>数据待积累:需要 config newswatch 配置并运行一次采集;窗口内无白名单事件时自动收起。</p>")

    charts.generate(conn, cfg)
    _bond_tbl = _report._ukr_bonds_table(conn)
    html.append("<h3>乌主权债</h3>")
    if _bond_tbl:
        html.append(_bond_tbl)
    else:
        html.append("<p class='note'>乌债数据待采集(src-ukrbonds MI 日频腿)。</p>")
    for _slug, _cap in (
            ("ukr_bond_full", "全史 2024-09 上市起"),
            ("ukr_bond_6m", "近6月")):
        if (CHARTS / f"{_slug}.svg").exists():
            html.append(
                f"<figure><img src='charts/{_slug}.svg' "
                f"loading='lazy' alt='乌主权债 2029/2035 价格·{_cap}'>"
                f"<figcaption>乌主权债 2029/2035 价格·{_cap}</figcaption></figure>")

    # ============ 八、生成时钟与数据源发布状态 ============
    def _mx2(sql):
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

    def _lag_stat(actual, ok, wait, wait_txt="待发布"):
        """✅=数据至落在发布节奏预期内;⏳=落后但仍在节奏窗口(等待发布/
        覆盖更新/正常稀疏);⚠️=超出窗口——采集失败或上游断流,按
        tp-collect 技能排查。ok/wait=容差天数,按各源节奏设定。"""
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        lag = (today - a).days
        if lag <= ok:
            return "✅ 已更新"
        if lag <= wait:
            return f"⏳ {wait_txt}"
        return "⚠️ 滞后(查采集)"

    def _last_dow(dow, back=1):
        """最近一个发布时刻已过的指定星期(dow:0=周一/3=周四);back=1
        即严格早于今天(当日发布未到点不计,如 ESR 周四北京 21:30)。"""
        d = today - _td(days=back)
        return d - _td(days=(d.weekday() - dow) % 7)

    def _weekly_stat(actual, exp_dow, grace_txt):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        exp = _last_dow(exp_dow)
        if a >= exp:
            return "✅ 已更新"
        if a >= exp - _td(days=7):
            return f"⏳ {grace_txt}"
        return "⚠️ 滞后(查采集)"

    def _month_floor(back):
        y, m = today.year, today.month - back
        while m <= 0:
            m += 12
            y -= 1
        return _date(y, m, 1)

    def _month_of(v):
        try:
            return _date(int(v[:4]), int(v[5:7]), 1)
        except (ValueError, TypeError):
            return None

    def _monthly_stat(actual, back_ok):
        a = _month_of(actual)
        if a is None:
            return "⚠️ 无数据"
        if a >= _month_floor(back_ok):
            return "✅ 已更新"
        if a >= _month_floor(back_ok + 1):
            return "⏳ 待发布"
        return "⚠️ 滞后(查采集)"

    def _psd_stat(actual):
        """PSD 专用:本月 WASDE(10-12 日)发布后应有本月快照;窗口内未见
        本月变更快照=⏳(正常等待);月中(≥13 日)仍无本月快照=⚠️。"""
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        if a >= _month_floor(0):
            return "✅ 已更新"
        if 10 <= today.day <= 12:
            return "⏳ WASDE 窗口(10-12 日),待发布"
        if today.day >= 13:
            return "⚠️ 滞后(查采集)"
        return "✅ 已更新" if a >= _month_floor(1) else "⚠️ 滞后(查采集)"

    def _fgis_stat(actual):
        """FGIS 专用:新周数据(周四截止)由其后的周一覆盖更新带入——
        预期=最近一个已过周一所覆盖的那个周四,而非最近的周四。"""
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        exp = _last_dow(0, 1) - _td(days=4)
        if a >= exp:
            return "✅ 已更新"
        if a >= exp - _td(days=7):
            return "⏳ 待周一覆盖更新"
        return "⚠️ 滞后(查采集)"

    _tn_max = tn_max
    _fg_max = _fg_hi
    _esr_max = _esr_hi
    _psd_max = snap_dates[-1] if snap_dates else None
    _cir_max = _cir_all[0][1] if _cir_all else None
    _nw_max = _mx2("SELECT MAX(published) FROM news_event")
    _bd_d_max = _mx2("SELECT MAX(date) FROM bond_daily "
                     "WHERE series_id LIKE '%D'")
    _fr_max = _mx2("SELECT MAX(date) FROM freight_daily")
    src_rows = [
        ("IMF PortWatch · 海峡通行", "日度发布,滞后 8-10 天",
         _cp_max, _lag_stat(_cp_max, 11, 15), "§一"),
        ("IMF PortWatch · 港口活动", "日度,滞后 8-10 天(港口层常再慢 1-2 天)",
         _pt_max, _lag_stat(_pt_max, 13, 17), "§二"),
        ("IMF PortWatch · 港口静态属性", "静态全量,随每日 collect 刷新",
         None, "✅ 静态", "§二"),
        ("IMF TradeNow · 国别物量", "月度:M 月数据约 M+1 月下旬发布",
         _tn_max, _monthly_stat(_tn_max, 2), "§三"),
        ("USDA FGIS · 出口检验周报", "周度:数据周四截止,周一覆盖更新,滞后约 4 天",
         _fg_max, _fgis_stat(_fg_max), "§五"),
        ("USDA FAS · 出口销售周报(ESR)", "周度:周四 08:30 ET(北京 21:30)当日可得",
         _esr_max, _weekly_stat(_esr_max, 3, "待发布/待采集(周四)"), "§五"),
        ("USDA FAS · 日度大单公告", "逐日:单日 ≥10 万吨次日公告(稀疏属正常)",
         _ed_max, _lag_stat(_ed_max, 7, 14, "稀疏窗(或无大单)"), "§五"),
        ("USDA PSD · 供需平衡(WASDE)", "月度:10-12 日发布;数值变更日追加快照",
         _psd_max, _psd_stat(_psd_max), "§六"),
        ("USDA FAS · 官方报告 circular", "月刊族随 WASDE 日出品;糖报 5/11 月半年刊(稀疏属正常)",
         _cir_max, _lag_stat(_cir_max, 40, 46, "半年刊/月刊间隔"), "§六"),
        ("Google News · 政策哨兵", "日度(受限网络需代理)",
         _nw_max, _lag_stat(_nw_max, 1, 2), "§七"),
        ("Markets Insider · 乌债日频收盘", "日度:交易日收盘(周末/美债假日跳空属正常;受限网络需代理)",
         _bd_d_max, _lag_stat(_bd_d_max, 1, 4, "周末/假日窗"), "§七"),
        ("新浪财经 · 航贸运价指数(波罗的海族转载)", "工作日发布,当日可得(直连免 Key)",
         _fr_max, _lag_stat(_fr_max, 1, 4, "周末/假日窗"), "§一"),
    ]
    html.append(
        "<h2>八、生成时钟与数据源发布状态</h2>"
        "<table><tr><th>数据源</th><th>发布节奏</th><th>数据至</th>"
        "<th>状态</th><th>消费节区</th></tr>"
        + "".join(f"<tr><td>{n}</td><td class='note'>{r}</td>"
                  f"<td class='note'>{(v or '—')[:10]}</td><td>{st}</td>"
                  f"<td class='note'>{sec}</td></tr>"
                  for n, r, v, st, sec in src_rows)
        + "</table>"
        "<p class='note'>状态口径:✅ 已更新=数据至落在发布节奏预期内;"
        "⏳=落后但仍在节奏窗口内(等待发布/覆盖更新/正常稀疏,如每月 10-12 日"
        " WASDE 窗口);⚠️ 滞后=超出节奏窗口——采集失败或上游断流,按"
        " tp-collect 排查。发布节奏为 USDA/IMF 长年惯例而非官方实时"
        "日程,节假日挪期会使 ⏳ 偶现,连续 ⚠️ 才是故障。</p>")

    html.append("</body></html>")
    html.insert(idx_after_overview,
                f"<p class='warnline'>⚠️ <b>异常聚焦:</b>"
                f"国家贸易量极端 {len(tn_anoms)} 项"
                + f" ｜ 海峡极端 {len(cp_anoms)} 项 ——"
                f"<a href='#anomaly'>直达文末「四、异常聚焦」</a></p>")
    html.insert(idx_after_overview + 1, _delta_section(conn))

    # 剥离元素 title 悬停属性与 cursor:help（不影响 <title> 标签）
    page = "\n".join(html)
    page = re.sub(r'\s+title="[^"]*"', "", page)
    page = re.sub(r"\s+title='[^']*'", "", page)
    page = page.replace("cursor:help;", "").replace("cursor:help", "")
    (ROOT / "index.html").write_text(page, encoding="utf-8")
    n_svg = len(list(CHARTS.glob("*.svg")))
    print(f"[reality-console] index.html + {n_svg} 张图 + "
          f"{len(list(DATA.glob('*.csv')))} 个 CSV → {ROOT}")


if __name__ == "__main__":
    cfg = json.load(open(db.REPO_ROOT / "config.json", encoding="utf-8"))
    conn = db.connect()
    try:
        build(conn, cfg)
    finally:
        conn.close()
