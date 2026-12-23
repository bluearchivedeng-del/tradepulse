"""只读 SQL 工具：仅允许单条 SELECT/WITH 查询，SQLite 以 URI mode=ro 打开生产库（含超时与截断保护）。"""
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import quote

from .. import config

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_SQL_LEXER_STRIP_RE = re.compile(
    r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`[^`]*`|\[[^\]]*\]|/\*.*?\*/|--[^\n]*",
    re.S,
)
_WRITE_KEYWORDS_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex)\b",
    re.IGNORECASE,
)


def ro_connect(path: Path) -> sqlite3.Connection:
    """只读连接单一构造点（URI mode=ro；freshness / orchestrator / research / cli check 共用）。"""
    uri = f"file:{quote(str(path), safe='/:')}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def existing_tables(conn: sqlite3.Connection) -> set[str]:
    """返回数据库内全部现有用户表名集合（供 freshness / menu / mcp 共用）。"""
    return {
        str(r[0])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if r and r[0] and not str(r[0]).startswith("sqlite_")
    }


def existing_views(conn: sqlite3.Connection) -> set[str]:
    """返回数据库内全部只读视图名集合（供 get_data_catalog 展示与列结构探测使用）。"""
    return {
        str(r[0])
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'").fetchall()
        if r and r[0] and not str(r[0]).startswith("sqlite_")
    }


def _strip_sql_comments(sql: str) -> str:
    """剥离块注释(/* ... */)与前导行注释(-- ...),避免带注释的合法 SELECT 被首词检查误拒。"""
    cleaned = _BLOCK_COMMENT_RE.sub(" ", sql)
    lines = [
        line for line in cleaned.strip().splitlines()
        if not line.strip().startswith("--")
    ]
    return "\n".join(lines).strip().rstrip(";").strip()


def _truncate_cell(val, max_cell_chars: int | None):
    if max_cell_chars is None or not isinstance(val, str) or len(val) <= max_cell_chars:
        return val
    return val[: max(1, max_cell_chars - 14)] + " ...[truncated]"


def query(
    sql: str,
    limit: int = 100,
    *,
    db_path: Path | None = None,
    timeout_s: float = 5.0,
    max_cell_chars: int | None = None,
) -> dict:
    """对生产库执行单条只读 SELECT/WITH 查询（支持超时中断与单格截断）。"""
    s = _strip_sql_comments(sql)
    head = s.split(None, 1)[0].lower() if s else ""
    if head not in ("select", "with"):
        return {"ok": False, "error": "只读工具:仅允许 SELECT / WITH"}
    if ";" in s:
        return {"ok": False, "error": "禁止多语句"}
    # 按词法单遍剥除字面量、引号标识符与行内/块注释后再核验写关键字，既允许合法行尾注释，也防止引号含 -- 绕过
    scrubbed = _SQL_LEXER_STRIP_RE.sub(" ", s)
    if _WRITE_KEYWORDS_RE.search(scrubbed):
        return {"ok": False, "error": "只读工具:检测到非只读 SQL 关键字"}

    eff_limit = max(1, min(int(limit), 500))
    live = db_path or config.live_db()
    if not live.exists():
        return {"ok": False, "error": f"生产库不存在: {live}"}
    conn = ro_connect(live)

    try:
        if timeout_s and timeout_s > 0:
            deadline = time.monotonic() + float(timeout_s)
            conn.set_progress_handler(
                lambda: 1 if time.monotonic() > deadline else 0,
                1000,
            )
        cur = conn.execute(s)
        cols = [d[0] for d in cur.description] if cur.description else []
        raw_rows = cur.fetchmany(eff_limit + 1)
        truncated = len(raw_rows) > eff_limit
        rows = [
            [_truncate_cell(cell, max_cell_chars) for cell in r]
            for r in raw_rows[:eff_limit]
        ]
        out: dict = {"ok": True, "columns": cols, "rows": rows}
        if truncated:
            out["truncated"] = True
            out["limit"] = eff_limit
        return out
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e).lower():
            return {"ok": False, "error": f"查询超时(>{timeout_s:.1f}s)，请缩小时间范围或增加过滤条件"}
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    except sqlite3.Error as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        try:
            conn.set_progress_handler(None, 0)
        except sqlite3.Error:
            pass
        conn.close()
