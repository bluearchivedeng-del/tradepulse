"""事件存储与历史病历库:诊断流水 + 结构化病历(casebook) + 修复审计(repairs)。

全部落在 scratch/incidents.db（跨运行由 Release「snapshots」持久化）：
- report 节点写 incidents 流水并归并更新 casebook；
- agent-day 自愈沉淀把次日恢复的 observing 升级为 transient_no_fix；
- 自动修复/apply 写 repairs 流水并回写 casebook；
- 离线回放（source 以 fixture 开头或带 replay_stdout）严禁落库。
"""
from datetime import datetime, timedelta
from pathlib import Path
import re
import sqlite3
import threading
import time

from .. import config
from .casebook_export import DISPOSITION_LABELS as _DISPOSITION_LABELS, write_casebook_md

_LOCK = threading.Lock()
_CONN: sqlite3.Connection | None = None
_CONN_PATH: Path | None = None

_KEEP_CODES = frozenset({
    "301", "302", "304", "400", "401", "403", "404", "405", "408",
    "410", "412", "422", "429", "499", "500", "502", "503", "504",
})
_ISO_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[ t]\d{2}:\d{2}(?::\d{2})?)?\b")
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_HEX_RE = re.compile(r"\b[0-9a-f]{8,}\b")
_WS_RE = re.compile(r"\s+")

_FLAKY_PATTERNS: tuple[str, ...] = (
    "429", "too many requests", "rate limit", "quota exceeded",
    "timed out", "timeout", "connection reset", "connection aborted",
    "connection refused", "remote end closed", "temporarily unavailable",
    "temporary failure", "name resolution", "502", "503", "504",
    "bad gateway", "service unavailable", "gateway timeout",
    "eof occurred", "broken pipe", "token required",
)

_REPAIR_DISP_MAP = {
    "applied": "auto_fixed",
    "patch_pending": "patch_pending",
    "refused": "refused",
    "verify_failed": "needs_human",
    "canary_failed": "patch_pending",
    "gate3_failed": "patch_pending",
    "limit_reached": "patch_pending",
    "error": "needs_human",
}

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
  report_path TEXT,
  error_sig TEXT DEFAULT '',
  proposal TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_incidents_module ON incidents(module);
CREATE INDEX IF NOT EXISTS idx_incidents_ts ON incidents(ts);

CREATE TABLE IF NOT EXISTS casebook(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  module TEXT NOT NULL,
  error_sig TEXT NOT NULL,
  sample_error TEXT DEFAULT '',
  kind TEXT DEFAULT 'error',
  disposition TEXT NOT NULL DEFAULT 'needs_human',
  hypothesis TEXT DEFAULT '-',
  fix_proposal TEXT DEFAULT '',
  patch_diff TEXT DEFAULT '',
  code_note TEXT DEFAULT '',
  commit_sha TEXT DEFAULT '',
  occurrences INTEGER DEFAULT 1,
  active_days INTEGER DEFAULT 1,
  auto_resolved_count INTEGER DEFAULT 0,
  repair_attempts INTEGER DEFAULT 0,
  last_repair_status TEXT DEFAULT '',
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  last_seen_day TEXT NOT NULL,
  last_repaired_at TEXT DEFAULT '',
  UNIQUE(module, error_sig)
);
CREATE INDEX IF NOT EXISTS idx_casebook_module ON casebook(module);
CREATE INDEX IF NOT EXISTS idx_casebook_disp ON casebook(disposition);

CREATE TABLE IF NOT EXISTS repairs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  module TEXT NOT NULL,
  error_sig TEXT NOT NULL,
  trigger_source TEXT DEFAULT '',
  status TEXT NOT NULL,
  target TEXT DEFAULT '',
  patch_path TEXT DEFAULT '',
  patch_diff TEXT DEFAULT '',
  note TEXT DEFAULT '',
  commit_sha TEXT DEFAULT '',
  llm TEXT DEFAULT '',
  total_tokens INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_repairs_module ON repairs(module);
"""


def error_signature(error: str) -> str:
    """将原始错误文本归一化为稳定错误指纹（保留关键 HTTP 状态码，其余动态数字归一为 <n>）。"""
    low = (error or "").strip().lower()
    if not low:
        return "(empty)"
    s = _ISO_TS_RE.sub("<date>", low)
    s = _HEX_RE.sub("<hex>", s)
    s = _NUM_RE.sub(lambda m: m.group(0) if m.group(0) in _KEEP_CODES else "<n>", s)
    return _WS_RE.sub(" ", s).strip()[:100]


def is_flaky_error(error: str) -> bool:
    """错误文本是否属于常见瞬时/限流/网络波动形态。"""
    low = (error or "").lower()
    return any(p in low for p in _FLAKY_PATTERNS)


def is_replay_incident(incident: dict) -> bool:
    """防污染守卫单一事实源：离线回放一律不进运维史、不落报告文件。"""
    src = incident.get("source") or ""
    return src.startswith("fixture") or incident.get("replay_stdout") is not None


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(incidents)")}
    for col in ("error_sig", "proposal"):
        if col not in cols:
            conn.execute(f"ALTER TABLE incidents ADD COLUMN {col} TEXT DEFAULT ''")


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
        _migrate(_CONN)
        _CONN.commit()
        _CONN_PATH = target_path
    return _CONN


def _decide_disposition(
    *, prev: str | None, verdict: str, hypothesis: str,
    error: str, kind: str, active_days: int,
) -> str:
    if verdict == "diagnosed" and hypothesis == "T_transient":
        return "transient_no_fix"
    if verdict == "diagnosed":
        return prev or "transient_no_fix"
    if verdict == "blind_spot":
        return "blind_spot"
    if kind == "error" and is_flaky_error(error) and active_days < 2:
        return "observing"
    return "needs_human"


def _upsert_casebook(
    conn: sqlite3.Connection, *, ts: str, module: str, kind: str,
    error: str, sig: str, hypothesis: str, verdict: str, proposal: str,
) -> None:
    day = ts[:10]
    row = conn.execute(
        "SELECT id, disposition, occurrences, active_days, auto_resolved_count, "
        "last_seen_day, fix_proposal, hypothesis FROM casebook "
        "WHERE module=? AND error_sig=?", (module, sig),
    ).fetchone()
    resolved_delta = 1 if (verdict == "diagnosed" and hypothesis == "T_transient") else 0
    if row is None:
        disp = _decide_disposition(
            prev=None, verdict=verdict, hypothesis=hypothesis,
            error=error, kind=kind, active_days=1,
        )
        conn.execute(
            "INSERT INTO casebook(module,error_sig,sample_error,kind,disposition,"
            "hypothesis,fix_proposal,occurrences,active_days,auto_resolved_count,"
            "first_seen,last_seen,last_seen_day) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (module, sig, error[:200], kind, disp, hypothesis, proposal[:2000],
             1, 1, resolved_delta, ts, ts, day),
        )
        return

    new_days = row["active_days"] + (1 if day != row["last_seen_day"] else 0)
    new_hyp = hypothesis if hypothesis and hypothesis != "-" else row["hypothesis"]
    new_prop = proposal[:2000] if proposal else row["fix_proposal"]
    new_disp = _decide_disposition(
        prev=row["disposition"], verdict=verdict, hypothesis=hypothesis,
        error=error, kind=kind, active_days=new_days,
    )
    if row["disposition"] == "auto_fixed" and verdict == "needs_human":
        new_disp = "observing" if (kind == "error" and is_flaky_error(error) and new_days < 2) else "needs_human"

    conn.execute(
        "UPDATE casebook SET sample_error=?, kind=?, disposition=?, hypothesis=?, "
        "fix_proposal=?, occurrences=?, active_days=?, auto_resolved_count=?, "
        "last_seen=?, last_seen_day=? WHERE id=?",
        (error[:200], kind, new_disp, new_hyp, new_prop,
         row["occurrences"] + 1, new_days, row["auto_resolved_count"] + resolved_delta,
         ts, day, row["id"]),
    )


def record(incident: dict, final: dict, report_path: str) -> int | None:
    """best-effort 落库（同步更新 incidents 流水与 casebook 病历）；失败返回 None。"""
    if is_replay_incident(incident):
        return None
    u = final.get("usage") or {}
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    mod = incident.get("module", "?")
    kind = incident.get("kind", "error")
    err = config.redact_secrets(incident.get("error") or "")[:200]
    sig = error_signature(err)
    hyp = final.get("hypothesis") or "-"
    verdict = final.get("verdict", "?")
    proposal = config.redact_secrets(final.get("fix_proposal") or "")[:2000]
    try:
        with _LOCK:
            conn = _conn()
            cur = conn.execute(
                "INSERT INTO incidents(ts,module,kind,source,error,hypothesis,"
                "verdict,llm,prompt_tokens,completion_tokens,total_tokens,"
                "api_calls,evidence_count,report_path,error_sig,proposal) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts, mod, kind, incident.get("source") or "", err, hyp, verdict,
                 final.get("llm") or "rule",
                 u.get("prompt_tokens", 0), u.get("completion_tokens", 0),
                 u.get("total_tokens", 0), u.get("calls", 0),
                 len(final.get("evidence", [])), report_path, sig, proposal),
            )
            _upsert_casebook(
                conn, ts=ts, module=mod, kind=kind, error=err, sig=sig,
                hypothesis=hyp, verdict=verdict, proposal=proposal,
            )
            conn.commit()
            return cur.lastrowid
    except sqlite3.Error:
        return None


def lookup_case(module: str, error: str) -> dict | None:
    """按 (module, 归一化错误指纹) 精确查询历史病历；无则 None。"""
    sig = error_signature(error)
    with _LOCK:
        row = _conn().execute(
            "SELECT * FROM casebook WHERE module=? AND error_sig=?", (module, sig)
        ).fetchone()
    return dict(row) if row else None


def casebook_for_module(module: str, limit: int = 5) -> list[dict]:
    """查询该模块的历史病历摘要（喂给 classify/propose/code_edit 作经验上下文）。"""
    with _LOCK:
        rows = _conn().execute(
            "SELECT * FROM casebook WHERE module=? ORDER BY last_seen DESC LIMIT ?",
            (module, limit),
        ).fetchall()
    return [
        {
            "id": r["id"], "error_sig": r["error_sig"], "disposition": r["disposition"],
            "hypothesis": r["hypothesis"], "occurrences": r["occurrences"],
            "active_days": r["active_days"], "auto_resolved_count": r["auto_resolved_count"],
            "last_repair_status": r["last_repair_status"],
            "fix_proposal": r["fix_proposal"][:300], "code_note": r["code_note"][:200],
            "last_seen": r["last_seen"],
        }
        for r in rows
    ]


def list_cases(module: str | None = None, limit: int = 100) -> list[dict]:
    """列出病历库条目（最近活跃优先）。"""
    q = "SELECT * FROM casebook"
    args: list = []
    if module:
        q += " WHERE module=?"
        args.append(module)
    q += " ORDER BY last_seen DESC, id DESC LIMIT ?"
    args.append(limit)
    with _LOCK:
        rows = _conn().execute(q, args).fetchall()
    return [dict(r) for r in rows]


def mark_recovered_cases(
    *, error_modules_today: set[str], healthy_modules: set[str], today: str | None = None,
) -> list[dict]:
    """自愈沉淀：昨日及之前处于 observing 的疑似波动若今日无报错且表新鲜，升级 transient_no_fix。"""
    today_str = today or time.strftime("%Y-%m-%d")
    recovered: list[dict] = []
    with _LOCK:
        conn = _conn()
        rows = conn.execute(
            "SELECT * FROM casebook WHERE disposition='observing' AND last_seen_day < ?",
            (today_str,),
        ).fetchall()
        for r in rows:
            c = dict(r)
            mod = c["module"]
            if mod in error_modules_today or mod not in healthy_modules:
                continue
            note = (
                f"[病历自愈证实 {today_str}] 后续采集日无报错且表数据保持新鲜,"
                "确认为瞬时/限流波动,无需修改代码。"
            )
            prop = f"{c['fix_proposal']}\n{note}".strip() if c["fix_proposal"] else note
            conn.execute(
                "UPDATE casebook SET disposition='transient_no_fix', "
                "auto_resolved_count=auto_resolved_count+1, fix_proposal=? WHERE id=?",
                (prop[:2000], c["id"]),
            )
            c["disposition"] = "transient_no_fix"
            c["auto_resolved_count"] += 1
            recovered.append(c)
        if recovered:
            conn.commit()
    return recovered


def _update_casebook_repair(
    conn: sqlite3.Connection, *, where_sql: str, where_args: tuple,
    disposition: str, status: str, ts: str, delta: int,
    patch_diff: str, note: str, commit_sha: str,
) -> int:
    cur = conn.execute(
        f"UPDATE casebook SET disposition=?, "
        f"patch_diff=CASE WHEN ?!='' THEN ? ELSE patch_diff END, "
        f"code_note=CASE WHEN ?!='' THEN ? ELSE code_note END, "
        f"commit_sha=CASE WHEN ?!='' THEN ? ELSE commit_sha END, "
        f"repair_attempts=repair_attempts+?, last_repair_status=?, "
        f"last_repaired_at=? WHERE {where_sql}",
        (disposition, patch_diff, patch_diff[:4000], note, note[:1000],
         commit_sha, commit_sha, delta, status, ts, *where_args),
    )
    return cur.rowcount


def record_repair(
    *, module: str, error: str, status: str, trigger_source: str = "agent-day",
    target: str = "", patch_path: str = "", patch_diff: str = "", note: str = "",
    commit_sha: str = "", llm: str = "", total_tokens: int = 0,
    error_sig: str | None = None, increment_attempts: bool = True,
) -> int | None:
    """记录一次修复尝试并同步更新对应病历。"""
    error = config.redact_secrets(error or "")
    patch_diff = config.redact_secrets(patch_diff or "")
    note = config.redact_secrets(note or "")
    sig = error_sig or error_signature(error)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    new_disp = _REPAIR_DISP_MAP.get(status, "needs_human")
    delta = 1 if increment_attempts else 0
    try:
        with _LOCK:
            conn = _conn()
            cur = conn.execute(
                "INSERT INTO repairs(ts,module,error_sig,trigger_source,status,"
                "target,patch_path,patch_diff,note,commit_sha,llm,total_tokens) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts, module, sig, trigger_source, status, target, patch_path,
                 patch_diff[:4000], note[:1000], commit_sha, llm, total_tokens),
            )
            updated = _update_casebook_repair(
                conn, where_sql="module=? AND error_sig=?", where_args=(module, sig),
                disposition=new_disp, status=status, ts=ts, delta=delta,
                patch_diff=patch_diff, note=note, commit_sha=commit_sha,
            )
            if not updated:
                conn.execute(
                    "INSERT INTO casebook(module,error_sig,sample_error,kind,"
                    "disposition,patch_diff,code_note,commit_sha,repair_attempts,"
                    "last_repair_status,first_seen,last_seen,last_seen_day,last_repaired_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (module, sig, error[:200], "error", new_disp,
                     patch_diff[:4000], note[:1000], commit_sha, delta, status,
                     ts, ts, ts[:10], ts),
                )
            conn.commit()
            return cur.lastrowid
    except sqlite3.Error:
        return None


def mark_repair_applied(
    module: str, error_sig: str, *, commit_sha: str, patch_diff: str = "", note: str = "",
) -> bool:
    """CI 闸三闸四通过并推送 [auto-repair] 提交后，回写病历为 auto_fixed。"""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    patch_diff = config.redact_secrets(patch_diff or "")
    note = config.redact_secrets(note or "")
    with _LOCK:
        conn = _conn()
        updated = _update_casebook_repair(
            conn, where_sql="module=? AND error_sig=?", where_args=(module, error_sig),
            disposition="auto_fixed", status="applied", ts=ts, delta=0,
            patch_diff=patch_diff, note=note, commit_sha=commit_sha,
        )
        conn.execute(
            "INSERT INTO repairs(ts,module,error_sig,trigger_source,status,"
            "patch_diff,note,commit_sha) VALUES(?,?,?,?,?,?,?,?)",
            (ts, module, error_sig, "ci-gate", "applied",
             patch_diff[:4000], note[:1000], commit_sha),
        )
        conn.commit()
        return updated > 0


def in_repair_cooldown(
    case: dict | None, *, hours: int = 72, now: datetime | None = None,
) -> bool:
    """该病历近期是否已尝试过自动修复（防修不好或被拒绝的 bug 每日反复烧 token）。"""
    last_ts = ((case or {}).get("last_repaired_at") or "").strip()
    if not last_ts:
        return False
    try:
        dt = datetime.strptime(last_ts[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return ((now or datetime.now()) - dt) < timedelta(hours=hours)


def casebook_stats() -> dict:
    with _LOCK:
        conn = _conn()
        by_disp = dict(conn.execute(
            "SELECT disposition, COUNT(*) FROM casebook GROUP BY disposition"
        ).fetchall())
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(occurrences),0), "
            "COALESCE(SUM(auto_resolved_count),0), COALESCE(SUM(repair_attempts),0) "
            "FROM casebook"
        ).fetchone()
    return {
        "total": row[0] or 0, "occurrences": row[1] or 0,
        "auto_resolved": row[2] or 0, "repair_attempts": row[3] or 0,
        "by_disposition": by_disp,
    }


def export_casebook_md(path: Path | None = None) -> Path:
    """将结构化病历库导出为人类可读 Markdown（默认 scratch/casebook.md）。"""
    return write_casebook_md(list_cases(limit=200), casebook_stats(), path=path)


def similar(module: str, limit: int = 3) -> list[dict]:
    """同模块最近诊断记录，喂给 classify 作上下文。"""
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


def latest_needs_human(module: str | None = None) -> dict | None:
    """最近一条 needs_human 事件（修复档 apply --latest 的选择器）。"""
    q = "SELECT id, ts, module, kind, source, error FROM incidents WHERE verdict='needs_human'"
    args: list = []
    if module:
        q += " AND module=?"
        args.append(module)
    q += " ORDER BY id DESC LIMIT 1"
    with _LOCK:
        row = _conn().execute(q, args).fetchone()
    return dict(row) if row else None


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
