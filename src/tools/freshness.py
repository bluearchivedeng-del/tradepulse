"""表新鲜度观测与确定性超期检测。

读取现役表最新期号（含 partner_monthly 按 TW/VN 分片）并按 registry.CADENCE 判定是否超龄。
evaluate() 为纯函数（单测友好），collect() 仅以只读方式访问生产库。
"""
import datetime as _dt
import re
import sys

from .. import config
from ..registry import CADENCE, TABLE_PARTITIONS

_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def _load_tp():
    """按只读挂载路径装载 runtime/tp（仅用于调用 kernel.table_freshness）。"""
    tp_root_str = str(config.TP_ROOT)
    if tp_root_str not in sys.path:
        sys.path.insert(0, tp_root_str)
    import tp
    return tp


def collect() -> dict[str, str]:
    """现役表最新值(kernel.table_freshness,只读连接),含共用表分片新鲜度。"""
    from .query_db import ro_connect
    conn = ro_connect(config.live_db())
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


def evaluate(freshness: dict[str, str],
             today: _dt.date | None = None) -> list[dict]:
    """纯函数:表最新值 → 超龄发现列表。"""
    today = today or _dt.date.today()
    out = []
    checks: list[tuple[str, str, int]] = []
    for table, (module, max_age) in CADENCE.items():
        parts = TABLE_PARTITIONS.get(table)
        if parts and any(pk in freshness for pk, _, _ in parts):
            checks.extend(parts)
        else:
            checks.append((table, module, max_age))
    for table, module, max_age in checks:
        latest = (freshness.get(table) or "").strip()
        if not latest:
            out.append({"module": module, "table": table, "latest": "(空/缺表)",
                        "age": None, "max_age": max_age})
            continue
        d = _parse_date(latest)
        if d is None:
            continue
        age = (today - d).days
        if age > max_age:
            out.append({"module": module, "table": table, "latest": latest,
                        "age": age, "max_age": max_age})
    return out
