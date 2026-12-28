#!/usr/bin/env python3
"""控制台 §〇 近期更新动态：库内多日流水记录、历史快照回填与纯 HTML 时间轴渲染。

设计目标（适配每 2–3 天查看一次的异步阅读习惯，且严格遵守禁脚本 CSP）：
  1. 以日期倒序作主轴，扫到上次看过的日期即可停止，不跨日混排；
  2. 同日内按信号强度分层：极端进出变化 > 月/旬/周报新期 > 日频例行（浅灰单行）；
  3. 无重磅变动的纯例行日压缩为紧凑单行；默认展开最近 5 天，第 6–14 天折叠；
  4. 按 run_date 主键幂等覆写（始终对比最近一份非当日备份），同日重跑零重复且满足 accept.sh。
"""
import argparse
from contextlib import contextmanager as _contextmanager
import datetime as _dtm
from datetime import date as _date, timedelta as _td
import gzip as _gz
import html as _html
import json
import os as _os
from pathlib import Path
import shutil as _sh
import sqlite3 as _sq
import sys
import tempfile as _tf

_CONSOLE_DIR = Path(__file__).resolve().parent
_RUNTIME_ROOT = _CONSOLE_DIR.parent.parent
for _p in (str(_RUNTIME_ROOT), str(_CONSOLE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tp import db, indicators  # noqa: E402

_RETENTION_DAYS = 30
_EXPAND_DAYS = 5
_DISPLAY_DAYS = 14
_WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_ALLOWED_ANCHORS = frozenset({
    "s1", "s2", "s3", "anomaly", "s5", "s6", "s7", "eastasia", "ea-kr", "ea-tw", "ea-tw-rev", "ea-vn",
    "energy", "s9", "s10",  # s9 保留兼容历史日志里的旧锚点(发布状态已顺延为 s10)
})

# (key, table, dcol, where_sql, tier, sec, anchor, label)
_WATCH_SPECS = (
    ("tradenow", "wto_monthly", "date", "WHERE series_id LIKE 'TN_%'", "monthly", "三", "s3", "TradeNow 国别物量"),
    ("psd_vintage", "psd_vintage", "snapshot_date", "", "monthly", "六", "s6", "USDA PSD/WASDE"),
    ("psd_annual", "psd_annual", "marketing_year", "", "monthly", "六", "s6", "USDA PSD/WASDE"),
    ("circular", "circular_issue", "published", "", "monthly", "六", "s6", "USDA 官方报告 circular"),
    ("fgis", "fgis_weekly", "week_end", "", "weekly", "五", "s5", "FGIS 出口检验"),
    ("esr", "esr_weekly", "week_end", "", "weekly", "五", "s5", "ESR 出口销售"),
    ("korea_flash", "korea_flash", "period", "", "weekly", "八", "ea-kr", "韩国关税厅旬报"),
    ("korea_kcs", "korea_kcs_monthly", "month", "", "monthly", "八", "ea-kr", "韩国 KCS 月度"),
    ("tw_monthly", "partner_monthly", "date", "WHERE country='TW'", "monthly", "八", "ea-tw", "台湾 MOF 月报"),
    ("tw_item", "tw_item", "month", "", "monthly", "八", "ea-tw", "台湾品目表"),
    ("twse", "tw_revenue_monthly", "year_month", "", "monthly", "八", "ea-tw-rev", "台股 TWSE 月营收"),
    ("vn_fast", "vn_fast_monthly", "month", "", "monthly", "八", "ea-vn", "越南 NSO 快报"),
    ("vn_monthly", "partner_monthly", "date", "WHERE country='VN'", "monthly", "八", "ea-vn", "越南 NSO 月报"),
    ("vn_item", "vn_item_monthly", "month", "", "monthly", "八", "ea-vn", "越南品目表"),
    ("eia_weekly", "eia_weekly", "week_end", "", "weekly", "九", "energy", "EIA 能源周报"),
    ("eia_steo", "eia_steo_vintage", "snapshot_date", "", "monthly", "九", "energy", "EIA STEO 能源平衡"),
    ("iea_omr", "oil_balance_snapshot", "report_month", "WHERE source='iea_omr'", "monthly", "九", "energy", "IEA 月报 OMR"),
    ("opec_momr", "oil_balance_snapshot", "report_month", "WHERE source='opec_momr'", "monthly", "九", "energy", "OPEC 月报 MOMR"),
    ("jodi", "jodi_stocks", "period", "", "monthly", "九", "energy", "JODI 全球月度库存"),
    ("paj", "paj_weekly", "week_end", "", "weekly", "九", "energy", "PAJ 日本石油周报"),
    ("chokepoints", "chokepoints_daily", "date", "", "routine", "一", "s1", "海峡通行"),
    ("ports", "ports_daily", "date", "", "routine", "二", "s2", "中国港口"),
    ("freight", "freight_daily", "date", "", "routine", "一", "s1", "航贸运价"),
    ("oilcurve", "oil_curve_daily", "date", "", "routine", "九", "energy", "原油期货期限结构"),
    ("ukrbonds", "bond_daily", "date", "", "routine", "七", "s7", "乌主权债"),
    ("news", "news_event", "published", "", "routine", "七", "s7", "新闻事件"),
)

_TIER_META = {
    "extreme_in": ("cl-tag-ext", "新晋极端"),
    "extreme_out": ("cl-tag-out", "解除极端"),
    "monthly": ("cl-tag-mon", "月报更新"),
    "weekly": ("cl-tag-wk", "周/旬报"),
}
_TIER_ORDER = {"extreme_in": 0, "extreme_out": 1, "monthly": 2, "weekly": 3}

CHANGELOG_CSS = (
    ".cl-box{margin:14px 0;padding:10px 14px;background:#f8fafc;border:1px solid #e2e8f0;"
    "border-left:4px solid #16a34a;border-radius:6px}"
    ".cl-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:baseline;gap:6px;margin:0 0 6px}"
    ".cl-head h3{margin:0;font-size:1.02em;color:#0f172a}"
    ".cl-day{padding:7px 0;border-top:1px dashed #cbd5e1}"
    ".cl-day:first-of-type{border-top:none;padding-top:2px}"
    ".cl-day-head{display:flex;align-items:center;gap:6px;"
    "font-weight:700;font-size:.92em;color:#0f172a;margin-bottom:4px}"
    ".cl-rel{font-size:.78em;font-weight:500;color:#475569;background:#e2e8f0;padding:1px 6px;border-radius:999px}"
    ".cl-rel-today{background:#dcfce7;color:#166534;font-weight:600}"
    ".cl-list{margin:2px 0 3px;padding:0;list-style:none}"
    ".cl-item{margin:3px 0;font-size:.89em;line-height:1.45;color:#1e293b}"
    ".cl-tag{display:inline-block;font-size:.76em;font-weight:700;padding:1px 6px;border-radius:4px;"
    "margin-right:6px;vertical-align:1px}"
    ".cl-tag-ext{background:#fee2e2;color:#b91c1c}"
    ".cl-tag-out{background:#dcfce7;color:#166534}"
    ".cl-tag-mon{background:#ede9fe;color:#6d28d9}"
    ".cl-tag-wk{background:#dbeafe;color:#1d4ed8}"
    ".cl-link{color:#1d4ed8;text-decoration:none;font-weight:600}"
    ".cl-link:hover{text-decoration:underline}"
    ".cl-routine{color:#64748b;font-size:.82em;margin:3px 0 0}"
    ".cl-token{color:#334155;font-size:.82em;margin:4px 0 0;line-height:1.45}"
    ".cl-token b{color:#0f172a}"
    ".cl-toksum{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;"
    "gap:8px;margin:4px 0 8px;padding:6px 10px;background:#fff;border:1px solid #e2e8f0;"
    "border-radius:5px;font-size:.82em;color:#334155}"
    ".cl-toksum b{color:#0f172a}"
    ".cl-toksvg{flex-shrink:0;display:block}"
    ".cl-brief{margin:5px 0 4px;padding:6px 10px;background:#fff;border:1px solid #bfdbfe;"
    "border-left:3px solid #2563eb;border-radius:4px;font-size:.86em;line-height:1.45;color:#1e293b}"
    ".cl-brief-head{color:#0f172a;margin-bottom:3px}"
    ".cl-brief-list{margin:2px 0 0;padding-left:16px}"
    ".cl-brief-list li{margin:2px 0}"
    ".cl-brief-caveat{margin-top:4px;font-size:.88em;color:#b45309}"
    ".cl-day-quiet{padding:4px 0;border-top:1px dashed #e2e8f0;color:#64748b;font-size:.83em}"
    ".cl-day-quiet:first-of-type{border-top:none}"
    ".cl-day-quiet b{color:#475569}"
    ".cl-more{margin:8px 0 0;padding:4px 10px;background:#fff;border:1px solid #e2e8f0;border-radius:5px}"
    ".cl-more summary{font-size:.86em;color:#334155}"
)


def _esc(val) -> str:
    return _html.escape("" if val is None else str(val), quote=True)


def _safe_anchor(anchor: str, *, default: str = "s1") -> str:
    return anchor if anchor in _ALLOWED_ANCHORS else default


def _short_series_title(title: str) -> str:
    s = str(title or "")
    for prefix in ("IMF ", "TradeNow · "):
        if s.startswith(prefix):
            return s[len(prefix):]
    return s


def compute_extremes(conn, cfg) -> list[str]:
    """轻量现算库内全部 🔴 极端序列标题（与 §一/§三 口径完全一致，不绘 SVG）。"""
    c = conn.cursor()
    found = []
    for cp in (cfg or {}).get("chokepoints", []):
        for metric, cn in (("n_tanker", "油轮"), ("n_dry_bulk", "干散货"), ("n_container", "集装箱")):
            try:
                rows = c.execute(
                    f"SELECT date, {metric} FROM chokepoints_daily "
                    f"WHERE portname=? AND {metric} IS NOT NULL",
                    (cp["name"],),
                ).fetchall()
            except _sq.OperationalError:
                continue
            if "🔴" in indicators.stats(rows).get("status", ""):
                found.append(f"IMF {cp['label']} · {cn}通行")
    for e in (cfg or {}).get("tradenow", []):
        try:
            rows = c.execute(
                "SELECT date, value FROM wto_monthly WHERE series_id=?", (e["id"],)
            ).fetchall()
        except _sq.OperationalError:
            continue
        if "🔴" in indicators.stats(rows, window=3, seasonal=True).get("status", ""):
            found.append(f"TradeNow · {e['label']}")
    return sorted(set(found))


def _snap_table(cur, table: str, dcol: str, where_sql: str, prefix: str = "") -> tuple[int, str]:
    try:
        row = cur.execute(
            f"SELECT COUNT(*), IFNULL(MAX({dcol}), '') FROM {prefix}{table} {where_sql}"
        ).fetchone()
        return (int(row[0] or 0), str(row[1] or "")) if row else (0, "")
    except _sq.OperationalError:
        return (0, "")


def _psd_revision_note(cur) -> str:
    try:
        n_upd = cur.execute(
            "SELECT COUNT(*) FROM psd_vintage a "
            "JOIN oldv.psd_vintage b ON a.commodity=b.commodity "
            "AND a.attribute=b.attribute AND a.country=b.country "
            "AND a.marketing_year=b.marketing_year "
            "WHERE a.snapshot_date=(SELECT MAX(snapshot_date) FROM psd_vintage) "
            "AND b.snapshot_date=(SELECT MAX(snapshot_date) FROM oldv.psd_vintage) "
            "AND a.value IS NOT b.value"
        ).fetchone()[0]
        return "零修订" if n_upd == 0 else f"改数 {n_upd} 处"
    except _sq.OperationalError:
        return ""


def _fact_detail(cur, key: str, latest: str, old_latest: str, new_n: int, old_n: int) -> str:
    """为高信号更新生成一句话核心事实摘要（无数据时优雅回退期次）。"""
    dn = new_n - old_n
    rev_tag = f"（修订 {dn:+d} 行）" if (latest and latest == old_latest and dn != 0) else ""
    try:
        if key == "fgis" and latest:
            row = cur.execute(
                "SELECT SUM(tons) FROM fgis_weekly "
                "WHERE week_end=? AND grain='SOYBEANS' AND destination='CHINA'",
                (latest,),
            ).fetchone()
            tons = row[0] if row and row[0] is not None else None
            if tons is not None and tons > 0:
                return f"至 {latest}{rev_tag}（对华大豆 {tons / 1e4:.1f} 万吨）"
        elif key == "esr" and latest:
            row = cur.execute(
                "SELECT net_sales, outstanding FROM esr_weekly "
                "WHERE week_end=? AND commodity_code=801 AND country_code=5700",
                (latest,),
            ).fetchone()
            if row and row[0] is not None:
                net_wt = row[0] / 1e4
                out_part = f"，在手 {row[1] / 1e4:.1f} 万吨" if row[1] is not None else ""
                return f"至 {latest}{rev_tag}（对华大豆净签约 {net_wt:+.1f} 万吨{out_part}）"
        elif key == "korea_flash" and latest:
            row = cur.execute(
                "SELECT period, seg, basis, exp_usd FROM korea_flash "
                "ORDER BY period DESC, CASE basis WHEN 'final' THEN 1 ELSE 0 END DESC LIMIT 1"
            ).fetchone()
            if row and row[3] is not None:
                seg_cn = {"P1": "上旬", "P2": "1-20日", "M": "全月"}.get(row[1], row[1] or "")
                b_cn = "确" if row[2] == "final" else "暂"
                return f"至 {row[0]}{rev_tag}（{seg_cn}·{b_cn}，出口 {row[3] / 100.0:,.1f} 亿$）"
        elif key == "tw_monthly" and latest:
            row = cur.execute(
                "SELECT exp_total FROM partner_monthly WHERE country='TW' AND date=?", (latest,)
            ).fetchone()
            if row and row[0] is not None:
                return f"至 {latest}{rev_tag}（出口 {row[0] / 100.0:,.1f} 亿$）"
        elif key == "twse" and latest:
            row = cur.execute(
                "SELECT COUNT(*) FROM tw_revenue_monthly WHERE year_month=?", (latest,)
            ).fetchone()
            if row and row[0]:
                return f"至 {latest}{rev_tag}（{int(row[0]):,} 家）"
        elif key == "vn_fast" and latest:
            row = cur.execute(
                "SELECT exp_b FROM vn_fast_monthly WHERE month=?", (latest,)
            ).fetchone()
            if row and row[0] is not None:
                return f"至 {latest}{rev_tag}（出口 {row[0] * 10.0:,.1f} 亿$）"
        elif key == "vn_monthly" and latest:
            row = cur.execute(
                "SELECT exp_total FROM partner_monthly WHERE country='VN' AND date=?", (latest,)
            ).fetchone()
            if row and row[0] is not None:
                return f"至 {latest}{rev_tag}（出口 {row[0] / 100.0:,.1f} 亿$）"
        elif key == "eia_weekly" and latest:
            row = cur.execute(
                "SELECT value FROM eia_weekly WHERE week_end=? AND series_id='WCESTUS1'", (latest,)
            ).fetchone()
            if row and row[0] is not None:
                return f"至 {latest}{rev_tag}（美国商业原油库存 {row[0] / 1e5:.2f} 亿桶）"
        elif key == "eia_steo" and latest:
            row = cur.execute(
                "SELECT AVG(CASE WHEN series_id='PAPR_WORLD' THEN value END) "
                "- AVG(CASE WHEN series_id='PATC_WORLD' THEN value END) FROM eia_steo_vintage "
                "WHERE snapshot_date=? AND series_id IN ('PAPR_WORLD','PATC_WORLD') AND period LIKE ?",
                (latest, latest[:4] + "-%"),
            ).fetchone()
            if row and row[0] is not None:
                return f"快照 {latest}{rev_tag}（{latest[:4]} 年隐含供需差 {row[0]:+.2f} 百万桶/日）"
        elif key in ("iea_omr", "opec_momr") and latest:
            row = cur.execute(
                "SELECT period, balance_mmbd FROM oil_balance_snapshot"
                " WHERE source=? AND report_month=? AND balance_mmbd IS NOT NULL"
                " ORDER BY period DESC LIMIT 1", (key, latest),
            ).fetchone()
            if row and row[1] is not None:
                return f"{latest} 期{rev_tag}（{row[0]} 年隐含平衡 {row[1]:+.1f} 百万桶/日）"
        elif key == "jodi" and latest:
            row = cur.execute(
                "SELECT value FROM jodi_stocks WHERE ref_area='SA' AND energy_product='CRUDEOIL'"
                " AND flow='CLOSTLV' AND period=? LIMIT 1", (latest,),
            ).fetchone()
            if row and row[0] is not None:
                return f"至 {latest}{rev_tag}（沙特原油库存 {row[0] / 1000.0:,.0f} 百万桶）"
        elif key == "paj" and latest:
            row = cur.execute(
                "SELECT value FROM paj_weekly WHERE series_id='CRUDE_STOCK_KL' AND week_end=? LIMIT 1",
                (latest,),
            ).fetchone()
            if row and row[0] is not None:
                return f"至 {latest}{rev_tag}（日本原油库存 {row[0] * 6.2898e-6:.1f} 百万桶）"
        elif key == "oilcurve" and latest:
            pts = cur.execute(
                "SELECT month, price FROM oil_curve_daily WHERE product='brent' AND date=? ORDER BY month",
                (latest,),
            ).fetchall()
            if pts:
                m1_ym, m1 = pts[0]
                y, m = int(m1_ym[:4]), int(m1_ym[5:7]) + 5
                m6_ym = f"{y + (m - 1) // 12:04d}-{(m - 1) % 12 + 1:02d}"
                m6 = dict(pts).get(m6_ym)
                if m6 is not None:
                    return f"至 {latest}{rev_tag}（布伦特 M1 {m1:.2f} / M1−M6 {m1 - m6:+.2f} $）"
                return f"至 {latest}{rev_tag}（布伦特 M1 {m1:.2f} $）"
    except _sq.OperationalError:
        pass
    return f"至 {latest}{rev_tag}" if latest else f"变更 {dn:+d} 行"


def _routine_detail(key: str, latest: str, new_n: int, old_n: int) -> str:
    dn = new_n - old_n
    if key == "news":
        if dn > 0:
            return f"+{dn} 条"
        return latest[5:10] if len(latest) >= 10 else "刷新"
    if len(latest) >= 10:
        return latest[5:10]
    return latest or "更新"


def _extract_old_extremes(old_conn, cfg) -> list[str] | None:
    """从旧库优先读取 console_changelog 已有极端快照，否则轻算旧库极端集。"""
    try:
        row = old_conn.execute(
            "SELECT extremes FROM console_changelog ORDER BY run_date DESC LIMIT 1"
        ).fetchone()
        if row and row[0]:
            data = json.loads(row[0])
            if isinstance(data, list):
                return sorted(set(str(x) for x in data))
    except (_sq.OperationalError, ValueError):
        pass
    return compute_extremes(old_conn, cfg)


@_contextmanager
def _extract_gz_db(gz_path: Path):
    """将 .gz 备份解压为临时只读 SQLite 文件并在退出时自动清理。"""
    tmp = _tf.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    try:
        with _gz.open(gz_path, "rb") as f, open(tmp.name, "wb") as o:
            _sh.copyfileobj(f, o)
        yield tmp.name
    finally:
        try:
            _os.unlink(tmp.name)
        except OSError:
            pass


def compute_day_entry(
    conn,
    base_gz_path: Path,
    cfg,
    run_date: str,
    *,
    today_extremes: list[str] | None = None,
    prev_extremes: list[str] | None = None,
) -> dict:
    """对比当前库与基准日备份 .gz，生成当日结构化更新条目。"""
    base_stem = base_gz_path.stem[3:]
    base_date = f"{base_stem[0:4]}-{base_stem[4:6]}-{base_stem[6:8]}"
    cur = conn.cursor()
    cur_extremes = (
        sorted(set(today_extremes))
        if today_extremes is not None
        else compute_extremes(conn, cfg)
    )

    attached = False
    with _extract_gz_db(base_gz_path) as tmp_path:
        try:
            base_ext = prev_extremes
            if base_ext is None:
                old_con = _sq.connect(f"file:{tmp_path}?mode=ro", uri=True)
                try:
                    base_ext = _extract_old_extremes(old_con, cfg)
                finally:
                    old_con.close()

            conn.execute("ATTACH DATABASE ? AS oldv", (tmp_path,))
            attached = True

            changed = {}
            for key, table, dcol, where_sql, tier, sec, anchor, label in _WATCH_SPECS:
                new_n, new_lat = _snap_table(cur, table, dcol, where_sql)
                old_n, old_lat = _snap_table(cur, table, dcol, where_sql, prefix="oldv.")
                if (new_n, new_lat) != (old_n, old_lat):
                    changed[key] = (tier, sec, anchor, label, new_n, old_n, new_lat, old_lat)

            highlights = []
            routines = []

            # 1. 极端序列进出变化（仅报新晋/解除，老面孔不刷屏）
            if base_ext is not None:
                entered = sorted(set(cur_extremes) - set(base_ext))
                exited = sorted(set(base_ext) - set(cur_extremes))
                if entered:
                    shown = "、".join(_short_series_title(t) for t in entered[:5])
                    if len(entered) > 5:
                        shown += f" 等 {len(entered)} 项"
                    highlights.append({
                        "tier": "extreme_in", "sec": "四", "anchor": "anomaly",
                        "label": "异常聚焦", "detail": f"新晋：{shown}",
                    })
                if exited:
                    shown = "、".join(_short_series_title(t) for t in exited[:5])
                    if len(exited) > 5:
                        shown += f" 等 {len(exited)} 项"
                    highlights.append({
                        "tier": "extreme_out", "sec": "四", "anchor": "anomaly",
                        "label": "异常聚焦", "detail": f"解除：{shown}",
                    })

            # 2. 合并关联腿，避免同一次发布拆成多条重复刷屏
            if "psd_vintage" in changed or "psd_annual" in changed:
                ref = changed.get("psd_vintage") or changed["psd_annual"]
                _, sec, anchor, label, _, _, new_lat, _ = ref
                note = _psd_revision_note(cur) if "psd_vintage" in changed else ""
                detail = f"快照 {new_lat}（{note}）" if note else f"更新至 {new_lat}"
                highlights.append({
                    "tier": "monthly", "sec": sec, "anchor": anchor,
                    "label": label, "detail": detail,
                })

            skip_keys = {"psd_vintage", "psd_annual"}
            # 越南快报同时补位 partner_monthly:VN 同月时合并展示
            if "vn_fast" in changed and "vn_monthly" in changed:
                if changed["vn_fast"][6] == changed["vn_monthly"][6]:
                    skip_keys.add("vn_monthly")
            # 台湾月报与品目同日同月发布时合并展示
            tw_with_items = (
                "tw_monthly" in changed and "tw_item" in changed
                and changed["tw_monthly"][6] == changed["tw_item"][6]
            )
            if tw_with_items:
                skip_keys.add("tw_item")

            for key, _table, _dcol, _where, tier, sec, anchor, label in _WATCH_SPECS:
                if key in skip_keys or key not in changed:
                    continue
                _, _, _, _, new_n, old_n, new_lat, old_lat = changed[key]
                if key == "eia_weekly" and new_lat == old_lat:
                    continue  # 仅历史回填、无新周落地:不算新闻,避免刷屏
                if tier == "routine":
                    routines.append({
                        "sec": sec, "anchor": anchor, "label": label,
                        "detail": _routine_detail(key, new_lat, new_n, old_n),
                    })
                else:
                    detail = _fact_detail(cur, key, new_lat, old_lat, new_n, old_n)
                    if key == "tw_monthly" and tw_with_items:
                        detail += "，含品目"
                    highlights.append({
                        "tier": tier, "sec": sec, "anchor": anchor,
                        "label": label, "detail": detail,
                    })

            highlights.sort(key=lambda h: (_TIER_ORDER.get(h["tier"], 9), h["sec"], h["label"]))
            return {
                "run_date": run_date,
                "base_date": base_date,
                "highlights": highlights,
                "routines": routines,
                "extremes": cur_extremes,
                "updated_at": _dtm.datetime.now(_dtm.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            }
        finally:
            if attached:
                try:
                    conn.execute("DETACH DATABASE oldv")
                except _sq.Error:
                    pass


def _as_nonneg_int(val) -> int:
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def _normalize_token_usage(raw) -> dict | None:
    """规范化当日 Action 全进程 Token 汇总，无效值返回 None。"""
    if not isinstance(raw, dict):
        return None
    p = _as_nonneg_int(raw.get("prompt_tokens"))
    c = _as_nonneg_int(raw.get("completion_tokens"))
    t = max(_as_nonneg_int(raw.get("total_tokens")), p + c)
    calls = _as_nonneg_int(raw.get("calls"))
    mode = str(raw.get("planner_mode") or "").strip()
    return {
        "prompt_tokens": p,
        "completion_tokens": c,
        "total_tokens": t,
        "calls": calls,
        "planner_mode": mode,
    }


def _normalize_daily_brief(raw) -> dict | None:
    """规范化当日 AI 跨源盘面速读，校验白名单锚点并过滤空条目。"""
    if not isinstance(raw, dict):
        return None
    headline = str(raw.get("headline") or "").replace("\n", " ").strip()[:100]
    raw_bullets = raw.get("bullets")
    bullets = []
    if isinstance(raw_bullets, list):
        for item in raw_bullets[:5]:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").replace("\n", " ").strip()[:200]
            if not text:
                continue
            topic = str(item.get("topic") or "跨源观察").replace("\n", " ").strip()[:24]
            anchor = _safe_anchor(str(item.get("anchor") or "anomaly").strip(), default="anomaly")
            bullets.append({"topic": topic, "anchor": anchor, "text": text})
    if not headline and not bullets:
        return None
    caveats = str(raw.get("caveats") or "").replace("\n", " ").strip()[:180]
    model = str(raw.get("model") or "").strip()[:64]
    raw_skills = raw.get("loaded_skills")
    skills = (
        [str(s).strip()[:40] for s in raw_skills[:6] if str(s).strip()]
        if isinstance(raw_skills, list)
        else []
    )
    out = {
        "headline": headline or (bullets[0]["text"][:45] if bullets else ""),
        "bullets": bullets,
        "caveats": caveats,
        "model": model,
        "loaded_skills": skills,
    }
    rd = str(raw.get("run_date") or "").strip()
    if rd:
        out["run_date"] = rd[:10]
    return out


def _ensure_table(conn) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS console_changelog("
        "  run_date   TEXT PRIMARY KEY,"
        "  base_date  TEXT,"
        "  highlights TEXT NOT NULL,"
        "  routines   TEXT NOT NULL,"
        "  extremes   TEXT NOT NULL,"
        "  updated_at TEXT NOT NULL)"
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(console_changelog)").fetchall()}
    if "token_usage" not in cols:
        conn.execute("ALTER TABLE console_changelog ADD COLUMN token_usage TEXT")
    if "daily_brief" not in cols:
        conn.execute("ALTER TABLE console_changelog ADD COLUMN daily_brief TEXT")


def upsert_entry(conn, entry: dict) -> bool:
    """幂等写入当日更新记录（含当日 Action Token 与 AI 盘面速读）并按 30 天窗口滚动清理；只读库自动跳过。"""
    try:
        _ensure_table(conn)
        tok = _normalize_token_usage(entry.get("token_usage"))
        tok_json = json.dumps(tok, ensure_ascii=False) if tok is not None else None
        brief = _normalize_daily_brief(entry.get("daily_brief"))
        brief_json = json.dumps(brief, ensure_ascii=False) if brief is not None else None
        conn.execute(
            "INSERT OR REPLACE INTO console_changelog"
            "(run_date, base_date, highlights, routines, extremes, updated_at, token_usage, daily_brief) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                entry["run_date"],
                entry.get("base_date"),
                json.dumps(entry.get("highlights", []), ensure_ascii=False),
                json.dumps(entry.get("routines", []), ensure_ascii=False),
                json.dumps(entry.get("extremes", []), ensure_ascii=False),
                entry.get("updated_at", ""),
                tok_json,
                brief_json,
            ),
        )
        cutoff = (_date.fromisoformat(entry["run_date"]) - _td(days=_RETENTION_DAYS)).isoformat()
        conn.execute("DELETE FROM console_changelog WHERE run_date < ?", (cutoff,))
        conn.commit()
        return True
    except _sq.OperationalError:
        return False


def load_entries(conn, *, limit: int = _DISPLAY_DAYS) -> list[dict]:
    """按日期倒序读取最近 N 天更新日志（兼容不含扩展列的历史只读库）。"""
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(console_changelog)").fetchall()}
        tok_expr = "token_usage" if "token_usage" in cols else "NULL"
        brief_expr = "daily_brief" if "daily_brief" in cols else "NULL"
        sql = (
            f"SELECT run_date, base_date, highlights, routines, extremes, updated_at, {tok_expr}, {brief_expr} "
            "FROM console_changelog ORDER BY run_date DESC LIMIT ?"
        )
        rows = conn.execute(sql, (limit,)).fetchall()
    except _sq.OperationalError:
        return []
    out = []
    for run_date, base_date, hi_s, rt_s, ext_s, upd, tok_s, brief_s in rows:
        try:
            hi = json.loads(hi_s) if hi_s else []
            rt = json.loads(rt_s) if rt_s else []
            ext = json.loads(ext_s) if ext_s else []
        except ValueError:
            hi, rt, ext = [], [], []
        tok = None
        if tok_s:
            try:
                tok = _normalize_token_usage(json.loads(tok_s))
            except ValueError:
                tok = None
        brief = None
        if brief_s:
            try:
                brief = _normalize_daily_brief(json.loads(brief_s))
            except ValueError:
                brief = None
        out.append({
            "run_date": str(run_date),
            "base_date": base_date,
            "highlights": hi if isinstance(hi, list) else [],
            "routines": rt if isinstance(rt, list) else [],
            "extremes": ext if isinstance(ext, list) else [],
            "updated_at": upd or "",
            "token_usage": tok,
            "daily_brief": brief,
        })
    return out


def _prev_day_extremes(conn, run_date: str) -> list[str] | None:
    try:
        row = conn.execute(
            "SELECT extremes FROM console_changelog WHERE run_date < ? "
            "ORDER BY run_date DESC LIMIT 1",
            (run_date,),
        ).fetchone()
        if row and row[0]:
            data = json.loads(row[0])
            if isinstance(data, list):
                return sorted(set(str(x) for x in data))
    except (_sq.OperationalError, ValueError):
        pass
    return None


def record_and_render(conn, cfg, *, today_extremes: list[str] | None = None,
                      backup_dir: Path | None = None, today: _date | None = None,
                      run_usage: dict | None = None, daily_brief: dict | None = None) -> str:
    """§〇 入口：对比最近一份非今日备份落库当日流水（附当日 Action Token 与 AI 盘面速读），并渲染近 14 天时间轴。"""
    today_d = today or _dtm.datetime.now(_dtm.timezone.utc).date()
    today_iso = today_d.isoformat()
    today_ymd = today_d.strftime("%Y%m%d")
    bdir = backup_dir if backup_dir is not None else (db.REPO_ROOT / "data" / "backup")
    cands = sorted(p for p in bdir.glob("db-????????.gz") if p.stem[3:] != today_ymd) if bdir.exists() else []
    norm_usage = _normalize_token_usage(run_usage)
    norm_brief = _normalize_daily_brief(daily_brief)

    live_entry = None
    if cands:
        prev_ext = _prev_day_extremes(conn, today_iso)
        try:
            live_entry = compute_day_entry(
                conn, cands[-1], cfg, today_iso,
                today_extremes=today_extremes, prev_extremes=prev_ext,
            )
            if norm_usage is not None:
                live_entry["token_usage"] = norm_usage
            if norm_brief is not None:
                live_entry["daily_brief"] = norm_brief
            upsert_entry(conn, live_entry)
        except Exception as e:  # noqa: BLE001 对比异常不拖垮整页
            return (
                "<section class='cl-box'>"
                "<div class='cl-head'><h3>〇、近期更新动态</h3></div>"
                f"<p class='note'>变更对比失败:{_esc(e)}</p></section>"
            )
    elif norm_usage is not None or norm_brief is not None:
        # 尚无历史日备份（如首跑）但已有本次 Action Token 或 AI 速读时，仍落库并展示当日记录
        live_entry = {
            "run_date": today_iso,
            "base_date": None,
            "highlights": [],
            "routines": [],
            "extremes": sorted(set(today_extremes or ())),
            "updated_at": _dtm.datetime.now(_dtm.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "token_usage": norm_usage,
            "daily_brief": norm_brief,
        }
        upsert_entry(conn, live_entry)

    entries = load_entries(conn, limit=_DISPLAY_DAYS)
    if live_entry is not None:
        by_day = {e["run_date"]: e for e in entries}
        by_day[live_entry["run_date"]] = live_entry
        entries = sorted(by_day.values(), key=lambda x: x["run_date"], reverse=True)[:_DISPLAY_DAYS]

    return render_timeline(entries, today=today_d)


def _day_label(run_date: str, today: _date) -> tuple[str, str, bool]:
    """返回 (MM-DD（周X）, 相对标签, 是否今日)。"""
    try:
        d = _date.fromisoformat(run_date[:10])
    except ValueError:
        return str(run_date), "", False
    wd = _WEEKDAY_CN[d.weekday()]
    diff = (today - d).days
    if diff == 0:
        rel, is_today = "今天", True
    elif diff == 1:
        rel, is_today = "昨天", False
    elif diff > 1:
        rel, is_today = f"{diff} 天前", False
    else:
        rel, is_today = "", False
    return f"{d.strftime('%m-%d')}（{wd}）", rel, is_today


def _render_token_line(token_usage: dict | None, *, tag: str = "p") -> str:
    """渲染当日独立换行的 Action Token 统计（全字段转义，无记录返回空串）。"""
    tok = _normalize_token_usage(token_usage)
    if tok is None:
        return ""
    p, c, t, calls = tok["prompt_tokens"], tok["completion_tokens"], tok["total_tokens"], tok["calls"]
    mode = _esc(tok["planner_mode"])
    if calls > 0:
        meta = f"LLM {calls} 次" + (f" · {mode}" if mode else "")
    else:
        meta = "未调用 LLM" + (f" · {mode}" if mode else " · 确定性模式")
    return (
        f"<{tag} class='cl-token'>⚡ Action Token：输入 <b>{p:,}</b>"
        f" ｜ 输出 <b>{c:,}</b> ｜ 合计 <b>{t:,}</b>"
        f" <span class='note'>（{meta}）</span></{tag}>"
    )


def _render_routine_links(rt: list[dict]) -> str:
    return " · ".join(
        f"<a class='cl-link' href='#{_safe_anchor(r.get('anchor', ''))}'>"
        f"{_esc(r.get('label', ''))}</a>({_esc(r.get('detail', ''))})"
        for r in rt
    )


def _render_brief_block(daily_brief: dict | None) -> str:
    """渲染当日 AI 跨源盘面速读卡片（全字段 HTML 转义 + 锚点白名单，零脚本）。"""
    brief = _normalize_daily_brief(daily_brief)
    if brief is None:
        return ""
    meta_parts = []
    if brief.get("model"):
        meta_parts.append(brief["model"])
    if brief.get("loaded_skills"):
        meta_parts.append("Skill: " + "/".join(brief["loaded_skills"]))
    meta_html = f" <span class='note'>（{_esc(' · '.join(meta_parts))}）</span>" if meta_parts else ""
    parts = [
        "<div class='cl-brief'>"
        f"<div class='cl-brief-head'>🤖 AI 跨源盘面速读：<b>{_esc(brief['headline'])}</b>{meta_html}</div>"
    ]
    bullets = brief.get("bullets") or []
    if bullets:
        lis = "".join(
            f"<li><a class='cl-link' href='#{_safe_anchor(b.get('anchor', ''), default='anomaly')}'>"
            f"{_esc(b.get('topic', ''))}</a>：{_esc(b.get('text', ''))}</li>"
            for b in bullets
        )
        parts.append(f"<ul class='cl-brief-list'>{lis}</ul>")
    if brief.get("caveats"):
        parts.append(f"<div class='cl-brief-caveat'>⚠️ {_esc(brief['caveats'])}</div>")
    parts.append("</div>")
    return "".join(parts)


def _render_token_trend(entries: list[dict]) -> str:
    """渲染近 14 日 Action Token 汇总与纯内联 SVG 堆叠微柱趋势图（零 JS，CSP 兼容）。"""
    pts = []
    for e in sorted(entries, key=lambda x: str(x.get("run_date") or "")):
        tok = _normalize_token_usage(e.get("token_usage"))
        if tok is not None:
            pts.append((str(e.get("run_date") or ""), tok))
    if not pts:
        return ""
    pts = pts[-_DISPLAY_DAYS:]
    n = len(pts)
    sum_p = sum(t["prompt_tokens"] for _, t in pts)
    sum_c = sum(t["completion_tokens"] for _, t in pts)
    sum_t = sum(t["total_tokens"] for _, t in pts)
    avg_t = round(sum_t / n)
    mx = max((t["total_tokens"] for _, t in pts), default=0)

    bar_w, gap, pad_x = 12, 4, 4
    w = max(96, pad_x * 2 + n * (bar_w + gap) - gap)
    h, base_y, max_h = 34, 30, 25
    els = [f"<line x1='0' y1='{base_y}' x2='{w}' y2='{base_y}' stroke='#cbd5e1' stroke-width='1'/>"]
    for i, (rd, tok) in enumerate(pts):
        x = pad_x + i * (bar_w + gap)
        p, c, tot = tok["prompt_tokens"], tok["completion_tokens"], tok["total_tokens"]
        tip = _esc(f"{rd}: 输入 {p:,} / 输出 {c:,} / 合计 {tot:,}")
        if mx <= 0 or tot <= 0:
            els.append(
                f"<rect x='{x}' y='{base_y - 2}' width='{bar_w}' height='2' fill='#cbd5e1' rx='1'>"
                f"<title>{tip}</title></rect>"
            )
            continue
        tot_h = max(3, int(round(tot / mx * max_h)))
        c_h = int(round(tot_h * (c / max(p + c, 1)))) if c > 0 else 0
        if c > 0 and c_h == 0 and tot_h >= 2:
            c_h = 1
        p_h = max(0, tot_h - c_h)
        els.append(f"<g><title>{tip}</title>")
        if p_h > 0:
            els.append(
                f"<rect x='{x}' y='{base_y - p_h}' width='{bar_w}' height='{p_h}' fill='#3b82f6' rx='1'/>"
            )
        if c_h > 0:
            els.append(
                f"<rect x='{x}' y='{base_y - p_h - c_h}' width='{bar_w}' height='{c_h}' fill='#f59e0b' rx='1'/>"
            )
        els.append("</g>")
    svg = (
        f"<svg class='cl-toksvg' width='{w}' height='{h}' viewBox='0 0 {w} {h}' "
        f"role='img' aria-label='近 {n} 日 Action Token 趋势'>{''.join(els)}</svg>"
    )
    return (
        "<div class='cl-toksum'>"
        f"<span>📊 近 <b>{n}</b> 日 Token 累计：输入 <b>{sum_p:,}</b>"
        f" ｜ 输出 <b>{sum_c:,}</b> ｜ 合计 <b>{sum_t:,}</b>"
        f" <span class='note'>（日均 {avg_t:,} · 蓝=输入 / 橙=输出）</span></span>"
        f"{svg}</div>"
    )


def _render_day(entry: dict, today: _date) -> str:
    date_txt, rel, is_today = _day_label(entry["run_date"], today)
    hi = entry.get("highlights") or []
    rt = entry.get("routines") or []
    brief_html = _render_brief_block(entry.get("daily_brief"))
    tok_html = _render_token_line(entry.get("token_usage"), tag="div" if not hi else "p")
    rel_cls = "cl-rel cl-rel-today" if is_today else "cl-rel"
    rel_html = f"<span class='{rel_cls}'>{_esc(rel)}</span>" if rel else ""

    if not hi:
        body = f"仅例行刷新：{_render_routine_links(rt)}" if rt else "各节无数据变动"
        return (
            f"<div class='cl-day-quiet'><div><b>{_esc(date_txt)}</b> {rel_html} · {body}</div>"
            f"{brief_html}{tok_html}</div>"
        )

    items = []
    for h in hi:
        cls, tag_txt = _TIER_META.get(h.get("tier", ""), ("cl-tag-wk", "更新"))
        sec = _esc(h.get("sec", ""))
        anchor = _safe_anchor(h.get("anchor", ""))
        label = _esc(h.get("label", ""))
        detail = _esc(h.get("detail", ""))
        sec_prefix = f"§{sec} " if sec else ""
        items.append(
            f"<li class='cl-item'><span class='cl-tag {cls}'>{tag_txt}</span>"
            f"<a class='cl-link' href='#{anchor}'>{sec_prefix}{label}</a>"
            f"：{detail}</li>"
        )
    out = [
        f"<div class='cl-day'><div class='cl-day-head'>{_esc(date_txt)} {rel_html}</div>"
        f"<ul class='cl-list'>{''.join(items)}</ul>"
    ]
    if brief_html:
        out.append(brief_html)
    if rt:
        out.append(f"<p class='cl-routine'>例行刷新：{_render_routine_links(rt)}</p>")
    if tok_html:
        out.append(tok_html)
    out.append("</div>")
    return "".join(out)


def render_timeline(entries: list[dict], *, today: _date | None = None,
                    expand_days: int = _EXPAND_DAYS) -> str:
    """渲染 §〇 近 14 天按日倒序分层时间轴（纯 HTML，零脚本）。"""
    today_d = today or _dtm.datetime.now(_dtm.timezone.utc).date()
    head = (
        "<section class='cl-box'>"
        "<div class='cl-head'><h3>〇、近期更新动态</h3>"
        "<span class='note'>按日倒序，向下扫到上次已读日期即可停；重磅置顶、日频例行弱化</span></div>"
    )
    if not entries:
        return (
            head
            + "<p class='note'>backup/ 无历史日备份，暂无法计算变更动态；次日运行后自动生成时间轴。</p>"
            + "</section>"
        )

    recent = entries[:expand_days]
    older = entries[expand_days:]
    parts = [head]
    trend_html = _render_token_trend(entries)
    if trend_html:
        parts.append(trend_html)
    parts.extend(_render_day(e, today_d) for e in recent)
    if older:
        n_ext = sum(
            1 for e in older for h in (e.get("highlights") or [])
            if h.get("tier") in ("extreme_in", "extreme_out")
        )
        n_rep = sum(
            1 for e in older for h in (e.get("highlights") or [])
            if h.get("tier") in ("monthly", "weekly")
        )
        lo_d = older[-1]["run_date"][5:10]
        hi_d = older[0]["run_date"][5:10]
        badges = []
        if n_rep:
            badges.append(f"{n_rep} 项月/周/旬报")
        if n_ext:
            badges.append(f"{n_ext} 项极端变化")
        meta = f"，含 {'、'.join(badges)}" if badges else "，均为例行刷新"
        parts.append(
            f"<details class='cl-more'><summary>展开更早 {len(older)} 天动态"
            f"（{_esc(lo_d)} ~ {_esc(hi_d)}{meta}）</summary>"
            + "".join(_render_day(e, today_d) for e in older)
            + "</details>"
        )
    parts.append("</section>")
    return "".join(parts)


def backfill_from_dir(conn, backup_dir: Path, cfg, *, max_days: int = _DISPLAY_DAYS) -> int:
    """从目录内连续的 db-YYYYMMDD.gz 快照回填历史 console_changelog（相邻日逐对 diff）。"""
    snaps = sorted(Path(backup_dir).glob("db-????????.gz"))
    if len(snaps) < 2:
        return 0
    if len(snaps) > max_days + 1:
        snaps = snaps[-(max_days + 1):]

    _ensure_table(conn)
    prev_ext = None
    written = 0
    for base_gz, cur_gz in zip(snaps[:-1], snaps[1:]):
        ymd = cur_gz.stem[3:]
        run_date = f"{ymd[0:4]}-{ymd[4:6]}-{ymd[6:8]}"
        with _extract_gz_db(cur_gz) as tmp_path:
            day_conn = _sq.connect(f"file:{tmp_path}?mode=ro", uri=True)
            try:
                entry = compute_day_entry(
                    day_conn, base_gz, cfg, run_date, prev_extremes=prev_ext
                )
            finally:
                day_conn.close()
            prev_ext = entry["extremes"]
            if upsert_entry(conn, entry):
                written += 1
    return written


def main():
    ap = argparse.ArgumentParser(description="回填控制台 §〇 近期更新动态（console_changelog）")
    ap.add_argument("--db", default=str(db.DB_PATH), help="目标 SQLite 库路径")
    ap.add_argument("--backfill-dir", required=True, help="包含连续 db-YYYYMMDD.gz 的目录")
    ap.add_argument("--only-if-empty", action="store_true",
                    help="仅当目标库 console_changelog 为空时执行回填（冷启动用）")
    ap.add_argument("--days", type=int, default=_DISPLAY_DAYS, help="最多回填最近天数")
    args = ap.parse_args()

    cfg = json.loads((db.REPO_ROOT / "config.json").read_text(encoding="utf-8"))
    conn = _sq.connect(args.db, timeout=30.0)
    try:
        _ensure_table(conn)
        if args.only_if_empty:
            n = conn.execute("SELECT COUNT(*) FROM console_changelog").fetchone()[0]
            if n > 0:
                print(f"[changelog] 已有 {n} 天流水记录，跳过冷启动回填")
                return
        n = backfill_from_dir(conn, Path(args.backfill_dir), cfg, max_days=args.days)
        print(f"[changelog] 已从历史快照回填 {n} 天更新流水")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
