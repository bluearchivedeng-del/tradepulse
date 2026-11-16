"""只读 SQL:仅 SELECT/WITH,单语句,行数封顶,sqlite 以 ro 模式打开。

db="live"     生产库(只读挂载,URI mode=ro 双保险)
db="snapshot" 最近一次复现的快照库(比对"修复前"状态用)
"""
from pathlib import Path
import sqlite3

from .. import config


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def _latest_snapshot(module: str | None = None) -> Path | None:
    if not config.SCRATCH.exists():
        return None
    pattern = f"snap-{module}-*.db" if module else "snap-*.db"
    snaps = sorted(config.SCRATCH.glob(pattern))
    return snaps[-1] if snaps else None


def _strip_sql_comments(sql: str) -> str:
    """剥离前导行注释(-- ...),避免带注释的合法 SELECT 被首词检查误拒。"""
    lines = [
        line for line in sql.strip().splitlines()
        if not line.strip().startswith("--")
    ]
    return "\n".join(lines).strip().rstrip(";").strip()


def query(sql: str, db: str = "live", limit: int = 100,
          module: str | None = None) -> dict:
    s = _strip_sql_comments(sql)
    head = s.split(None, 1)[0].lower() if s else ""
    if head not in ("select", "with"):
        return {"ok": False, "error": "只读工具:仅允许 SELECT / WITH"}
    if ";" in s:
        return {"ok": False, "error": "禁止多语句"}

    if db == "snapshot":
        snap = _latest_snapshot(module=module)
        if snap is None:
            return {"ok": False, "error": "无可用快照(先跑一次复现)"}
        conn = _ro(snap)
    else:
        live = config.TP_ROOT / "data" / "trade_pulse.db"
        if not live.exists():
            return {"ok": False, "error": f"生产库不存在: {live}"}
        conn = _ro(live)

    try:
        cur = conn.execute(s)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [list(r) for r in cur.fetchmany(limit)]
        return {"ok": True, "db": db, "columns": cols, "rows": rows}
    except sqlite3.Error as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        conn.close()
