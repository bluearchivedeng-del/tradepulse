"""事件存储:诊断历史落 SQLite(scratch/incidents.db),跨运行可查询。

写入方=report 节点(单事件图尾部,两条路径——incident 与 supervisor worker
——都经过它);读方=`cli incidents`(人类)与未来的模式分析。
并发说明:supervisor 的 worker 在线程池里并行跑,写库必须持锁。
eval 防污染:source 以 fixture 开头或带 replay_stdout 的事件不落库(评测不是运维史)。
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
    """防污染守卫单一事实源:凡离线回放(fixture / batch-replay / apply-replay,
    特征=source 以 fixture 开头或携带 replay_stdout)一律不进运维史、不落报告文件。"""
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
        _CONN.executescript(_SCHEMA)
        _CONN.commit()
        _CONN_PATH = target_path
    return _CONN


def record(incident: dict, final: dict, report_path: str) -> int | None:
    """best-effort 落库;失败返回 None,不拖垮诊断。"""
    if is_replay_incident(incident):
        return None
    src = incident.get("source") or ""
    u = final.get("usage") or {}
    try:
        with _LOCK:
            conn = _conn()
            cur = conn.execute(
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
            conn.commit()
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
    """窗口内是否已记录过同模块同错误(前缀匹配)——当日去重:
    daily.log 旧错误行不轮转,同一错误一天内只应诊断/记录一次;跨日持续
    的问题由复发检测(7 日 ≥3 次)在第 3 天接住,不靠重复报警刷存在感。"""
    prefix = (error or "")[:80]
    with _LOCK:
        row = _conn().execute(
            "SELECT 1 FROM incidents WHERE module=? "
            "AND ts >= datetime('now', 'localtime', ?) "
            "AND substr(COALESCE(error, ''), 1, ?) = ? LIMIT 1",
            (module, f"-{hours} hours", len(prefix), prefix),
        ).fetchone()
    return row is not None


def latest_for(module: str, error: str, hours: int) -> dict | None:
    """窗口内该模块同错误(前缀匹配)最近一条记录的结论;无则 None。
    供瞬时形态剧集去重判断「上次这个错误怎么结的」(nodes.transient_episode_reported)。"""
    prefix = (error or "")[:80]
    with _LOCK:
        row = _conn().execute(
            "SELECT ts, verdict, hypothesis, llm FROM incidents "
            "WHERE module=? AND ts >= datetime('now', 'localtime', ?) "
            "AND substr(COALESCE(error, ''), 1, ?) = ? "
            "ORDER BY id DESC LIMIT 1",
            (module, f"-{hours} hours", len(prefix), prefix),
        ).fetchone()
    if row is None:
        return None
    return dict(zip(("ts", "verdict", "hypothesis", "llm"), row))


def latest_needs_human(module: str | None = None) -> dict | None:
    """最近一条 needs_human 事件(修复档 apply --latest 的选择器)。

    module 可选过滤;评测事件不在库内(source 以 fixture 开头的写入侧已拦,
    见 is_replay_incident),故只按 verdict 挑即可。返回行含 id/ts/module/
    kind/source/error,供 cmd_apply 重构 incident 入图。"""
    q = ("SELECT id, ts, module, kind, source, error FROM incidents "
         "WHERE verdict='needs_human'")
    args: list = []
    if module:
        q += " AND module=?"
        args.append(module)
    q += " ORDER BY id DESC LIMIT 1"
    with _LOCK:
        row = _conn().execute(q, args).fetchone()
    if row is None:
        return None
    return dict(zip(("id", "ts", "module", "kind", "source", "error"), row))


def recurrence(days: int = 7, min_count: int = 3) -> list[dict]:
    """复发检测(T 判例"7 日内复发 ≥3 次再升级"的代码兑现):
    返回窗口内事件数达标的模块及样本,agent-day 据此把惯犯写进 ATTENTION。

    算法修复:使用关联子查询按 ORDER BY id DESC LIMIT 1 取该模块最新一次诊断的
    hypothesis,替代原先 MAX(hypothesis) 的 ASCII 字典序比较(避免 'unknown' 因
    字母序大于 'T_transient' 而永远覆盖最新分级)。"""
    window = f"-{days} days"
    with _LOCK:
        rows = _conn().execute(
            "SELECT i.module, COUNT(*) AS n, MAX(i.ts) AS last, "
            "  COALESCE(("
            "    SELECT i2.hypothesis FROM incidents i2 "
            "    WHERE i2.module = i.module "
            "      AND i2.ts >= datetime('now', 'localtime', ?) "
            "      AND i2.hypothesis IS NOT NULL AND i2.hypothesis != '-' "
            "    ORDER BY i2.id DESC LIMIT 1"
            "  ), '?') AS hyp, "
            "  COUNT(DISTINCT date(i.ts)) AS active_days "
            "FROM incidents i "
            "WHERE i.ts >= datetime('now', 'localtime', ?) "
            "GROUP BY i.module HAVING n >= ? ORDER BY n DESC",
            (window, window, min_count),
        ).fetchall()
    return [
        {"module": r[0], "count": r[1], "last": r[2],
         "hypothesis": r[3], "active_days": r[4]}
        for r in rows
    ]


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
        conn = _conn()
        by_verdict = conn.execute(
            "SELECT verdict, COUNT(*) FROM incidents GROUP BY verdict").fetchall()
        by_module = conn.execute(
            "SELECT module, COUNT(*) FROM incidents GROUP BY module "
            "ORDER BY COUNT(*) DESC LIMIT 10").fetchall()
        tokens = conn.execute(
            "SELECT COUNT(*), SUM(total_tokens), SUM(api_calls) "
            "FROM incidents").fetchone()
    return {"total": tokens[0] or 0, "tokens": tokens[1] or 0,
            "api_calls": tokens[2] or 0,
            "by_verdict": dict(by_verdict), "by_module": dict(by_module)}
