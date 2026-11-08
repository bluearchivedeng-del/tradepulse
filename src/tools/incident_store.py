"""事件存储:诊断历史落 SQLite(scratch/incidents.db),跨运行可查询。

写入方=report 节点(单事件图尾部,两条路径——incident 与 supervisor worker
——都经过它);读方=`cli incidents`(人类)与未来的模式分析。
并发说明:supervisor 的 worker 在线程池里并行跑,写库必须持锁。
eval 防污染:source 以 fixture 开头的事件不落库(评测不是运维史)。
"""
import sqlite3
import threading
import time

from .. import config

_LOCK = threading.Lock()
_CONN: sqlite3.Connection | None = None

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


def _conn() -> sqlite3.Connection:
    global _CONN
    if _CONN is None:
        config.ensure_dirs()
        _CONN = sqlite3.connect(config.SCRATCH / "incidents.db",
                                check_same_thread=False)
        _CONN.executescript(_SCHEMA)
        _CONN.commit()
    return _CONN


def record(incident: dict, final: dict, report_path: str) -> int | None:
    """best-effort 落库;失败返回 None,不拖垮诊断。

    防污染守卫:凡离线回放(fixture / batch-replay / --replay-fixture,
    特征=incident 携带 replay_stdout)一律不进运维史。"""
    src = (incident.get("source") or "")
    if src.startswith("fixture") or "replay_stdout" in incident:
        return None
    u = final.get("usage") or {}
    try:
        with _LOCK:
            cur = _conn().execute(
                "INSERT INTO incidents(ts,module,kind,source,error,hypothesis,"
                "verdict,llm,prompt_tokens,completion_tokens,total_tokens,"
                "api_calls,evidence_count,report_path) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (time.strftime("%Y-%m-%d %H:%M:%S"),
                 incident.get("module", "?"), incident.get("kind", "error"),
                 src, (incident.get("error") or "")[:200],
                 final.get("hypothesis") or "-", final.get("verdict", "?"),
                 final.get("llm") or "rule",
                 u.get("prompt_tokens", 0), u.get("completion_tokens", 0),
                 u.get("total_tokens", 0), u.get("calls", 0),
                 len(final.get("evidence", [])), report_path))
            _conn().commit()
            return cur.lastrowid
    except sqlite3.Error:
        return None


def similar(module: str, limit: int = 3) -> list[dict]:
    """相似案例检索(经验记忆的最简形态):同模块最近诊断,喂给 classify
    作上下文——"上次这个源怎么判的"。数据来自真实运维史,评测回放不入库
    (record 的防污染守卫),因此 replay 时此列表天然为空。"""
    with _LOCK:
        rows = _conn().execute(
            "SELECT ts,module,error,hypothesis,verdict FROM incidents "
            "WHERE module=? ORDER BY id DESC LIMIT ?", (module, limit)).fetchall()
    keys = ("ts", "module", "error", "hypothesis", "verdict")
    return [dict(zip(keys, r)) for r in rows]


def seen_recent(module: str, error: str, hours: int = 24) -> bool:
    """窗口内是否已记录过同模块同错误(前缀匹配)——doctor-day 的当日去重:
    daily.log 旧错误行不轮转,同一错误一天内只应诊断/记录一次;跨日持续
    的问题由复发检测(7 日 ≥3 次)在第 3 天接住,不靠重复报警刷存在感。"""
    prefix = (error or "")[:80]
    with _LOCK:
        rows = _conn().execute(
            "SELECT error FROM incidents WHERE module=? AND ts >= "
            "datetime('now', 'localtime', ?)", (module, f"-{hours} hours")).fetchall()
    return any((r[0] or "").startswith(prefix) for r in rows)


def recurrence(days: int = 7, min_count: int = 3) -> list[dict]:
    """复发检测(T 判例"7 日内复发 ≥3 次再升级"的代码兑现):
    返回窗口内事件数达标的模块及样本,doctor-day 据此把惯犯写进 ATTENTION。"""
    with _LOCK:
        rows = _conn().execute(
            "SELECT module, COUNT(*) n, MAX(ts) last, "
            "       MAX(COALESCE(NULLIF(hypothesis,'-'),'?')) hyp "
            "FROM incidents "
            "WHERE ts >= datetime('now', 'localtime', ?) "
            "GROUP BY module HAVING n >= ? ORDER BY n DESC",
            (f"-{days} days", min_count)).fetchall()
    return [{"module": r[0], "count": r[1], "last": r[2],
             "hypothesis": r[3]} for r in rows]


def recent(limit: int = 20) -> list[dict]:
    with _LOCK:
        rows = _conn().execute(
            "SELECT id,ts,module,kind,hypothesis,verdict,llm,total_tokens,"
            "report_path FROM incidents ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
    keys = ("id", "ts", "module", "kind", "hypothesis", "verdict",
            "llm", "total_tokens", "report_path")
    return [dict(zip(keys, r)) for r in rows]


def stats() -> dict:
    with _LOCK:
        by_verdict = _conn().execute(
            "SELECT verdict, COUNT(*) FROM incidents GROUP BY verdict").fetchall()
        by_module = _conn().execute(
            "SELECT module, COUNT(*) FROM incidents GROUP BY module "
            "ORDER BY COUNT(*) DESC LIMIT 10").fetchall()
        tokens = _conn().execute(
            "SELECT COUNT(*), SUM(total_tokens), SUM(api_calls) "
            "FROM incidents").fetchone()
    return {"total": tokens[0] or 0, "tokens": tokens[1] or 0,
            "api_calls": tokens[2] or 0,
            "by_verdict": dict(by_verdict), "by_module": dict(by_module)}
