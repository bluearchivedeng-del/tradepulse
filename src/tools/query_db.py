"""只读 SQL:仅 SELECT/WITH,单语句,行数封顶,sqlite 以 ro 模式打开。

db="live"     生产库(只读挂载,URI mode=ro 双保险)
db="snapshot" 最近一次复现的快照库(比对"修复前"状态用)
"""
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote

from .. import config

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)


def ro_connect(path: Path) -> sqlite3.Connection:
    """只读连接单一构造点(URI mode=ro;freshness / cli check 共用)。"""
    uri = f"file:{quote(str(path), safe='/:')}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _latest_snapshot(module: str | None = None) -> Path | None:
    if not config.SCRATCH.exists():
        return None
    if module:
        safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in module)
        pattern = f"snap-{safe}-*.db"
    else:
        pattern = "snap-*.db"
    snaps = sorted(config.SCRATCH.glob(pattern), key=config.mtime_of)
    return snaps[-1] if snaps else None


def _strip_sql_comments(sql: str) -> str:
    """剥离块注释(/* ... */)与前导行注释(-- ...),避免带注释的合法 SELECT 被首词检查误拒。"""
    cleaned = _BLOCK_COMMENT_RE.sub(" ", sql)
    lines = [
        line for line in cleaned.strip().splitlines()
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
        conn = ro_connect(snap)
    else:
        live = config.live_db()
        if not live.exists():
            return {"ok": False, "error": f"生产库不存在: {live}"}
        conn = ro_connect(live)

    try:
        cur = conn.execute(s)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [list(r) for r in cur.fetchmany(limit)]
        return {"ok": True, "db": db, "columns": cols, "rows": rows}
    except sqlite3.Error as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        conn.close()
