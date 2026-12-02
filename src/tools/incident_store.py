"""事件存储:诊断流水(scratch/incidents.db,跨运行由 Release「snapshots」持久化)。

用途:
  - report 节点写入每次真实诊断结论与 token 计量;
  - 扫描层 24h 同错去重(seen_recent)与已知瞬时剧集去重(latest_for);
  - agent-day 7 日复发升级(recurrence)与日报统计(recent / stats);
  - classify 节点读取同模块历史诊断作为上下文(similar)。
离线回放(source 以 fixture 开头或带 replay_stdout)严禁落库。
"""
from pathlib import Path
import sqlite3
import threading
import time

from .. import config

_LOCK = threading.Lock()
_CONN: sqlite3.Connection | None = None
_CONN_PATH: Path | None = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  module TEXT NOT NULL,
  kind TEXT,
  source TEXT,
  error TEXT,
  hypothesis TEXT,
  verdict TEXT,
  llm TEXT,
  prompt_tokens INTEGER DEFAULT 0,
  completion_tokens INTEGER DEFAULT 0,
  total_tokens INTEGER DEFAULT 0,
  api_calls INTEGER DEFAULT 0,
  evidence_count INTEGER DEFAULT 0,
  report_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_incidents_module ON incidents(module);
CREATE INDEX IF NOT EXISTS idx_incidents_ts ON incidents(ts);
"""


def is_replay_incident(incident: dict) -> bool:
    """防污染守卫单一事实源：离线回放一律不进运维史、不落报告文件。"""
    src = incident.get("source") or ""
    return src.startswith("fixture") or incident.get("replay_stdout") is not None


def _conn() -> sqlite3.Connection:
    global _CONN, _CONN_PATH
    target_path = config.SCRATCH / "incidents.db"
    if _CONN is None or _CONN_PATH != target_path:
        if _CONN is not None:
            try:
                _CONN.close()
            except sqlite3.Error:
                pass
        config.ensure_dirs()
        _CONN = sqlite3.connect(target_path, check_same_thread=False)
        _CONN.row_factory = sqlite3.Row
        _CONN.executescript(_SCHEMA)
        _CONN.commit()
        _CONN_PATH = target_path
    return _CONN


def record(incident: dict, final: dict, report_path: str) -> int | None:
    """best-effort 落库；离线回放跳过，数据库异常返回 None。"""
    if is_replay_incident(incident):
        return None
    u = final.get("usage") or {}
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    mod = incident.get("module", "?")
    kind = incident.get("kind", "error")
    err = config.redact_secrets(incident.get("error") or "")[:200]
    hyp = final.get("hypothesis") or "-"
    verdict = final.get("verdict", "?")
    try:
        with _LOCK:
            conn = _conn()
            cur = conn.execute(
                "INSERT INTO incidents(ts,module,kind,source,error,hypothesis,"
                "verdict,llm,prompt_tokens,completion_tokens,total_tokens,"
                "api_calls,evidence_count,report_path) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts, mod, kind, incident.get("source") or "", err, hyp, verdict,
                 final.get("llm") or "rule",
                 u.get("prompt_tokens", 0), u.get("completion_tokens", 0),
                 u.get("total_tokens", 0), u.get("calls", 0),
                 len(final.get("evidence", [])), report_path),
            )
            conn.commit()
            return cur.lastrowid
    except sqlite3.Error:
        return None


def similar(module: str, limit: int = 3) -> list[dict]:
    """同模块最近诊断记录，喂给 classify 作经验上下文。"""
    with _LOCK:
        rows = _conn().execute(
            "SELECT ts,module,error,hypothesis,verdict FROM incidents "
            "WHERE module=? ORDER BY id DESC LIMIT ?", (module, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def latest_for(module: str, error: str, hours: int) -> dict | None:
    """窗口内该模块同错误（前缀匹配）最近一条记录的结论；无则 None。"""
    prefix = (error or "")[:80]
    with _LOCK:
        if not prefix:
            row = _conn().execute(
                "SELECT ts, verdict, hypothesis, llm FROM incidents "
                "WHERE module=? AND ts >= datetime('now', 'localtime', ?) "
                "AND COALESCE(error, '') = '' ORDER BY id DESC LIMIT 1",
                (module, f"-{hours} hours"),
            ).fetchone()
        else:
            row = _conn().execute(
                "SELECT ts, verdict, hypothesis, llm FROM incidents "
                "WHERE module=? AND ts >= datetime('now', 'localtime', ?) "
                "AND substr(COALESCE(error, ''), 1, ?) = ? ORDER BY id DESC LIMIT 1",
                (module, f"-{hours} hours", len(prefix), prefix),
            ).fetchone()
    return dict(row) if row else None


def seen_recent(module: str, error: str, hours: int = 24) -> bool:
    """窗口内是否已记录过同模块同错误（前缀匹配）——当日去重。"""
    return latest_for(module, error, hours) is not None


def recurrence(days: int = 7, min_count: int = 3) -> list[dict]:
    """复发检测（7 日内复发 ≥3 次升级），按最新一条非空 hypothesis 取分级。"""
    window = f"-{days} days"
    with _LOCK:
        rows = _conn().execute(
            "SELECT i.module, COUNT(*) AS count, MAX(i.ts) AS last, "
            "  COALESCE(("
            "    SELECT i2.hypothesis FROM incidents i2 "
            "    WHERE i2.module = i.module "
            "      AND i2.ts >= datetime('now', 'localtime', ?) "
            "      AND i2.hypothesis IS NOT NULL AND i2.hypothesis != '-' "
            "    ORDER BY i2.id DESC LIMIT 1"
            "  ), '?') AS hypothesis, "
            "  COUNT(DISTINCT date(i.ts)) AS active_days "
            "FROM incidents i "
            "WHERE i.ts >= datetime('now', 'localtime', ?) "
            "GROUP BY i.module HAVING count >= ? ORDER BY count DESC",
            (window, window, min_count),
        ).fetchall()
    return [dict(r) for r in rows]


def recent(limit: int = 20) -> list[dict]:
    with _LOCK:
        rows = _conn().execute(
            "SELECT id,ts,module,kind,hypothesis,verdict,llm,total_tokens,"
            "report_path FROM incidents ORDER BY id DESC LIMIT ?", (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def stats() -> dict:
    with _LOCK:
        conn = _conn()
        by_verdict = dict(conn.execute(
            "SELECT verdict, COUNT(*) FROM incidents GROUP BY verdict"
        ).fetchall())
        by_module = dict(conn.execute(
            "SELECT module, COUNT(*) FROM incidents GROUP BY module "
            "ORDER BY COUNT(*) DESC LIMIT 10"
        ).fetchall())
        row = conn.execute(
            "SELECT COUNT(*), SUM(total_tokens), SUM(api_calls) FROM incidents"
        ).fetchone()
    return {
        "total": row[0] or 0, "tokens": row[1] or 0, "api_calls": row[2] or 0,
        "by_verdict": by_verdict, "by_module": by_module,
    }
