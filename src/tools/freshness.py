"""表新鲜度观测与确定性超期检测。

读取现役表最新期号（含 partner_monthly 按 TW/VN 分片）并按 registry.CADENCE 判定是否超龄。
evaluate() 为纯函数（单测友好），collect() 仅以只读方式访问生产库。
"""
import datetime as _dt
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

from .. import config
from ..registry import CADENCE, TABLE_PARTITIONS

_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def _load_tp():
    """按只读挂载路径装载 runtime/tp（仅用于调用 kernel.table_freshness / FRESHNESS_TABLES）。"""
    tp_root_str = str(config.TP_ROOT)
    if tp_root_str not in sys.path:
        sys.path.insert(0, tp_root_str)
    import tp
    return tp


def table_date_columns(
    extra_date_cols: dict[str, str] | None = None,
) -> dict[str, str]:
    """返回各表对应的日期列名映射（合并 runtime/kernel FRESHNESS_TABLES 与附加日期列）。"""
    date_cols: dict[str, str] = dict(extra_date_cols or {})
    try:
        tp = _load_tp()
        for tbl, dcol in getattr(tp.db, "FRESHNESS_TABLES", ()):
            date_cols[str(tbl)] = str(dcol)
    except Exception:  # noqa: BLE001 无挂载时安全退回附加表集合
        pass
    return date_cols


def collect_table_stats(
    conn: sqlite3.Connection,
    *,
    extra_date_cols: dict[str, str] | None = None,
    existing: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """只读查询现役表（含 partner_monthly 分片）的最新日期与行数，兼容不完整测试库。"""
    from .query_db import existing_tables

    tables = existing if existing is not None else existing_tables(conn)
    date_cols = table_date_columns(extra_date_cols)

    out: dict[str, dict[str, Any]] = {}
    for tbl in sorted(tables):
        dcol = date_cols.get(tbl)
        if dcol:
            row = conn.execute(f'SELECT MAX("{dcol}"), COUNT(*) FROM "{tbl}"').fetchone()
            out[tbl] = {"latest": row[0] or "", "rows": int(row[1] or 0)}
        else:
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0]
            out[tbl] = {"latest": "", "rows": int(cnt or 0)}

    if "partner_monthly" in tables:
        by_cc = {
            cc: (mx or "", int(cnt or 0))
            for cc, mx, cnt in conn.execute(
                "SELECT country, MAX(date), COUNT(*) FROM partner_monthly GROUP BY country"
            ).fetchall()
        }
        for part_key, _, _ in TABLE_PARTITIONS.get("partner_monthly", ()):
            cc = part_key.split(":", 1)[1]
            latest, cnt = by_cc.get(cc, ("", 0))
            out[part_key] = {"latest": latest, "rows": cnt}
    return out


def collect(*, db_path: Path | None = None) -> dict[str, str]:
    """现役表最新值(kernel.table_freshness,只读连接),含共用表分片新鲜度（支持自定义 db_path）。"""
    from .query_db import ro_connect

    conn = ro_connect(db_path or config.live_db())
    try:
        tp = _load_tp()
        out = {t: info["latest"] for t, info in tp.db.table_freshness(conn).items()}
        if "partner_monthly" in out:
            by_cc = {
                cc: (mx or "")
                for cc, mx in conn.execute(
                    "SELECT country, MAX(date) FROM partner_monthly GROUP BY country"
                ).fetchall()
            }
            for part_key, _, _ in TABLE_PARTITIONS.get("partner_monthly", ()):
                cc = part_key.split(":", 1)[1]
                out[part_key] = by_cc.get(cc, "")
        return out
    finally:
        conn.close()


def _parse_date(latest: str) -> _dt.date | None:
    s = latest.strip()
    try:
        return _dt.datetime.strptime(s[:10], "%Y-%m-%d").date()
    except ValueError:
        pass
    m = _MONTH_RE.match(s)
    if m:   # 月度键:按月首日起算(容忍窗覆盖整月节奏)
        return _dt.date(int(m.group(1)), int(m.group(2)), 1)
    return None   # 营销年("2026/27")等非日历键 → 不评


def parse_latest_date(latest: str) -> _dt.date | None:
    """解析表最新期号字符串（YYYY-MM-DD / YYYY-MM），无法解析返回 None。"""
    return _parse_date(latest or "")


def evaluate_all(
    freshness: dict[str, str],
    today: _dt.date | None = None,
) -> dict[str, dict[str, Any]]:
    """纯函数：按 registry.CADENCE / TABLE_PARTITIONS 计算全部受控表的 age_days、max_age_days 与 stale 状态。"""
    today = today or _dt.date.today()
    checks: list[tuple[str, str, int]] = []
    for table, (module, max_age) in CADENCE.items():
        parts = TABLE_PARTITIONS.get(table)
        if parts and any(pk in freshness for pk, _, _ in parts):
            checks.extend(parts)
        else:
            checks.append((table, module, max_age))
    out: dict[str, dict[str, Any]] = {}
    for table, module, max_age in checks:
        latest = (freshness.get(table) or "").strip()
        if not latest:
            out[table] = {
                "module": module,
                "latest": "",
                "age_days": None,
                "max_age_days": max_age,
                "stale": True,
            }
            continue
        d = _parse_date(latest)
        age = (today - d).days if d is not None else None
        out[table] = {
            "module": module,
            "latest": latest,
            "age_days": age,
            "max_age_days": max_age,
            "stale": bool(age is not None and age > max_age),
        }
    return out


def evaluate(freshness: dict[str, str],
             today: _dt.date | None = None) -> list[dict]:
    """纯函数:表最新值 → 超龄发现列表。"""
    statuses = evaluate_all(freshness, today=today)
    out = []
    for table, st in statuses.items():
        if not st["stale"]:
            continue
        out.append({
            "module": st["module"],
            "table": table,
            "latest": st["latest"] or "(空/缺表)",
            "age": st["age_days"],
            "max_age": st["max_age_days"],
        })
    return out
