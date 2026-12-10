"""只读 SQL 工具：仅允许单条 SELECT/WITH 查询，SQLite 以 URI mode=ro 打开生产库。"""
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote

from .. import config

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)


def ro_connect(path: Path) -> sqlite3.Connection:
    """只读连接单一构造点（URI mode=ro；freshness / orchestrator / cli check 共用）。"""
    uri = f"file:{quote(str(path), safe='/:')}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _strip_sql_comments(sql: str) -> str:
    """剥离块注释(/* ... */)与前导行注释(-- ...),避免带注释的合法 SELECT 被首词检查误拒。"""
    cleaned = _BLOCK_COMMENT_RE.sub(" ", sql)
    lines = [
        line for line in cleaned.strip().splitlines()
        if not line.strip().startswith("--")
    ]
    return "\n".join(lines).strip().rstrip(";").strip()


def query(sql: str, limit: int = 100) -> dict:
    """对生产库执行单条只读 SELECT/WITH 查询。"""
    s = _strip_sql_comments(sql)
    head = s.split(None, 1)[0].lower() if s else ""
    if head not in ("select", "with"):
        return {"ok": False, "error": "只读工具:仅允许 SELECT / WITH"}
    if ";" in s:
        return {"ok": False, "error": "禁止多语句"}

    live = config.live_db()
    if not live.exists():
        return {"ok": False, "error": f"生产库不存在: {live}"}
    conn = ro_connect(live)

    try:
        cur = conn.execute(s)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [list(r) for r in cur.fetchmany(limit)]
        return {"ok": True, "db": "live", "columns": cols, "rows": rows}
    except sqlite3.Error as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        conn.close()
