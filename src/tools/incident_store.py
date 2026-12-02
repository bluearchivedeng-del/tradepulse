"""事件存储与历史病历库:诊断流水 + 结构化病历(casebook) + 修复审计(repairs),
全部落在 scratch/incidents.db(跨运行由 Release「snapshots」持久化)。

写入方:
  - report 节点:每次真实诊断落 incidents 流水并归并更新 casebook 病历;
  - agent-day 自愈沉淀:前日处于 observing(疑似瞬时/429/网络波动)且今日健康恢复的
    模块,自动升级为 transient_no_fix(证实无需改码),后续同错在容忍窗内零成本短路;
  - 自动修复/apply:记入 repairs 流水并同步回写 casebook(auto_fixed / patch_pending /
    refused / needs_human)。
读方:
  - `cli incidents` / `cli casebook` 与导出的 `scratch/casebook.md`(给人看);
  - `classify` / `propose` / `code_edit`(病历反哺 AI:随着时间推移,病历越积越多,
    需修的 bug 越来越少)。
并发说明:supervisor 的 worker 在线程池里并行跑,写库必须持锁。
eval 防污染:source 以 fixture 开头或带 replay_stdout 的事件绝不落库(评测不是运维史)。
"""
from datetime import datetime, timedelta
from pathlib import Path
import re
import sqlite3
import threading
import time

from .. import config

_LOCK = threading.Lock()
_CONN: sqlite3.Connection | None = None
_CONN_PATH: Path | None = None

# 保留有区分意义的 HTTP 状态码,将其余动态数字(计数/秒数/端口/偏移量/ID)归一化为 <N>
_KEEP_CODES = {
    "301", "302", "304", "400", "401", "403", "404", "405", "408",
    "410", "412", "422", "429", "499", "500", "502", "503", "504",
}
_ISO_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[ t]\d{2}:\d{2}(?::\d{2})?)?\b")
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_HEX_RE = re.compile(r"\b[0-9a-f]{8,}\b")
_WS_RE = re.compile(r"\s+")

# 疑似瞬时/限流/网络波动模式(首次遇到记入 observing,不立刻改码;
# 次日自愈则自动归档为 transient_no_fix,跨日持续复现或表超窗才升级为强 bug)
_FLAKY_PATTERNS: tuple[str, ...] = (
    "429",
    "too many requests",
    "rate limit",
    "quota exceeded",
    "timed out",
    "timeout",
    "connection reset",
    "connection aborted",
    "connection refused",
    "remote end closed",
    "temporarily unavailable",
    "temporary failure",
    "name resolution",
    "502",
    "503",
    "504",
    "bad gateway",
    "service unavailable",
    "gateway timeout",
    "eof occurred",
    "broken pipe",
    "token required",
)

_DISPOSITION_LABELS = {
    "auto_fixed": "已自动修复",
    "transient_no_fix": "瞬时/波动(无需改码)",
    "observing": "观察中(疑似波动)",
    "patch_pending": "补丁待人审",
    "refused": "已拒绝改码(环境/数据类)",
    "blind_spot": "站点边界(盲区)",
    "needs_human": "待人工排查",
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
    """将原始错误文本归一化为稳定的错误指纹(用于同类 bug 聚合为同一份病历)。

    保留关键 HTTP 状态码(如 400/403/404/429/499/502/503/504),
    将其余日期时间、长 hex、计数/秒数等动态数字归一为 <N>。纯函数。"""
    low = (error or "").strip().lower()
    if not low:
        return "(empty)"
    s = _ISO_TS_RE.sub("<date>", low)
    s = _HEX_RE.sub("<hex>", s)
    s = _NUM_RE.sub(lambda m: m.group(0) if m.group(0) in _KEEP_CODES else "<n>", s)
    s = _WS_RE.sub(" ", s).strip()
    return s[:100]


def is_flaky_error(error: str) -> bool:
    """错误文本是否属于常见瞬时/限流/网络波动形态(429/超时/5xx/连接断开等)。"""
    low = (error or "").lower()
    return any(p in low for p in _FLAKY_PATTERNS)


def is_replay_incident(incident: dict) -> bool:
    """防污染守卫单一事实源:凡离线回放(fixture / batch-replay / apply-replay,
    特征=source 以 fixture 开头或携带 replay_stdout)一律不进运维史、不落报告文件。"""
    src = incident.get("source") or ""
    return src.startswith("fixture") or incident.get("replay_stdout") is not None


def _migrate(conn: sqlite3.Connection) -> None:
    """幂等升级老版 incidents.db(补新列不丢历史数据)。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(incidents)")}
    if "error_sig" not in cols:
        conn.execute("ALTER TABLE incidents ADD COLUMN error_sig TEXT DEFAULT ''")
    if "proposal" not in cols:
        conn.execute("ALTER TABLE incidents ADD COLUMN proposal TEXT DEFAULT ''")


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
        _migrate(_CONN)
        _CONN.commit()
        _CONN_PATH = target_path
    return _CONN


def _decide_disposition(
    *,
    prev: str | None,
    verdict: str,
    hypothesis: str,
    error: str,
    kind: str,
    active_days: int,
) -> str:
    """根据本次诊断结果与历史状态决定病历定性。"""
    if verdict == "diagnosed" and hypothesis == "T_transient":
        return "transient_no_fix"
    if verdict == "diagnosed":
        # 停采误报等规则关闭事件:若已有更具体定性则保留,否则记为无需改码
        return prev or "transient_no_fix"
    if verdict == "blind_spot":
        return "blind_spot"
    # verdict == needs_human
    if kind == "error" and is_flaky_error(error) and active_days < 2:
        # 首次遇到 429/超时/5xx/连接波动:先观察次日是否自愈,不立刻改码
        return "observing"
    return "needs_human"


def _upsert_casebook(
    conn: sqlite3.Connection,
    *,
    ts: str,
    module: str,
    kind: str,
    error: str,
    sig: str,
    hypothesis: str,
    verdict: str,
    proposal: str,
) -> None:
    """将一次真实诊断归并到 (module, error_sig) 病历中。"""
    day = ts[:10]
    row = conn.execute(
        "SELECT id, disposition, occurrences, active_days, auto_resolved_count, "
        "last_seen_day, fix_proposal, hypothesis "
        "FROM casebook WHERE module=? AND error_sig=?",
        (module, sig),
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
            "first_seen,last_seen,last_seen_day) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (module, sig, error[:200], kind, disp, hypothesis, proposal[:2000],
             1, 1, resolved_delta, ts, ts, day),
        )
        return

    (cid, prev_disp, occ, active_days, auto_res, last_day, prev_prop, prev_hyp) = row
    new_occ = occ + 1
    new_days = active_days + (1 if day != last_day else 0)
    new_res = auto_res + resolved_delta
    new_hyp = hypothesis if hypothesis and hypothesis != "-" else prev_hyp
    new_prop = proposal[:2000] if proposal else prev_prop
    new_disp = _decide_disposition(
        prev=prev_disp, verdict=verdict, hypothesis=hypothesis,
        error=error, kind=kind, active_days=new_days,
    )
    # 若曾标为 auto_fixed 但如今再次 needs_human 复现,重新打开以便重查
    if prev_disp == "auto_fixed" and verdict == "needs_human":
        new_disp = "observing" if (kind == "error" and is_flaky_error(error) and new_days < 2) else "needs_human"

    conn.execute(
        "UPDATE casebook SET sample_error=?, kind=?, disposition=?, hypothesis=?, "
        "fix_proposal=?, occurrences=?, active_days=?, auto_resolved_count=?, "
        "last_seen=?, last_seen_day=? WHERE id=?",
        (error[:200], kind, new_disp, new_hyp, new_prop,
         new_occ, new_days, new_res, ts, day, cid),
    )


def record(incident: dict, final: dict, report_path: str) -> int | None:
    """best-effort 落库(同时更新 incidents 流水与 casebook 病历);失败返回 None。"""
    if is_replay_incident(incident):
        return None
    src = incident.get("source") or ""
    u = final.get("usage") or {}
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    mod = incident.get("module", "?")
    kind = incident.get("kind", "error")
    err = config.redact_secrets((incident.get("error") or ""))[:200]
    sig = error_signature(err)
    hyp = final.get("hypothesis") or "-"
    verdict = final.get("verdict", "?")
    proposal = config.redact_secrets((final.get("fix_proposal") or ""))[:2000]
    try:
        with _LOCK:
            conn = _conn()
            cur = conn.execute(
                "INSERT INTO incidents(ts,module,kind,source,error,hypothesis,"
                "verdict,llm,prompt_tokens,completion_tokens,total_tokens,"
                "api_calls,evidence_count,report_path,error_sig,proposal) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts, mod, kind, src, err, hyp, verdict,
                 final.get("llm") or "rule",
                 u.get("prompt_tokens", 0), u.get("completion_tokens", 0),
                 u.get("total_tokens", 0), u.get("calls", 0),
                 len(final.get("evidence", [])), report_path, sig, proposal))
            _upsert_casebook(
                conn, ts=ts, module=mod, kind=kind, error=err, sig=sig,
                hypothesis=hyp, verdict=verdict, proposal=proposal,
            )
            conn.commit()
            return cur.lastrowid
    except sqlite3.Error:
        return None


def _case_row_to_dict(row) -> dict:
    keys = (
        "id", "module", "error_sig", "sample_error", "kind", "disposition",
        "hypothesis", "fix_proposal", "patch_diff", "code_note", "commit_sha",
        "occurrences", "active_days", "auto_resolved_count", "repair_attempts",
        "last_repair_status", "first_seen", "last_seen", "last_seen_day",
        "last_repaired_at",
    )
    return dict(zip(keys, row))


_CASE_SELECT = (
    "SELECT id,module,error_sig,sample_error,kind,disposition,hypothesis,"
    "fix_proposal,patch_diff,code_note,commit_sha,occurrences,active_days,"
    "auto_resolved_count,repair_attempts,last_repair_status,first_seen,"
    "last_seen,last_seen_day,last_repaired_at FROM casebook"
)


def lookup_case(module: str, error: str) -> dict | None:
    """按 (module, 归一化错误指纹) 精确查询历史病历;无则 None。"""
    sig = error_signature(error)
    with _LOCK:
        row = _conn().execute(
            f"{_CASE_SELECT} WHERE module=? AND error_sig=?", (module, sig)
        ).fetchone()
    return _case_row_to_dict(row) if row else None


def casebook_for_module(module: str, limit: int = 5) -> list[dict]:
    """查询该模块的历史病历摘要(喂给 classify/propose/code_edit 作经验上下文)。"""
    with _LOCK:
        rows = _conn().execute(
            f"{_CASE_SELECT} WHERE module=? ORDER BY last_seen DESC LIMIT ?",
            (module, limit),
        ).fetchall()
    out = []
    for r in rows:
        d = _case_row_to_dict(r)
        out.append({
            "id": d["id"],
            "error_sig": d["error_sig"],
            "disposition": d["disposition"],
            "hypothesis": d["hypothesis"],
            "occurrences": d["occurrences"],
            "active_days": d["active_days"],
            "auto_resolved_count": d["auto_resolved_count"],
            "last_repair_status": d["last_repair_status"],
            "fix_proposal": d["fix_proposal"][:300],
            "code_note": d["code_note"][:200],
            "last_seen": d["last_seen"],
        })
    return out


def list_cases(module: str | None = None, limit: int = 100) -> list[dict]:
    """列出病历库条目(最近活跃优先)。"""
    q = _CASE_SELECT
    args: list = []
    if module:
        q += " WHERE module=?"
        args.append(module)
    q += " ORDER BY last_seen DESC, id DESC LIMIT ?"
    args.append(limit)
    with _LOCK:
        rows = _conn().execute(q, args).fetchall()
    return [_case_row_to_dict(r) for r in rows]


def mark_recovered_cases(
    *,
    error_modules_today: set[str],
    healthy_modules: set[str],
    today: str | None = None,
) -> list[dict]:
    """自愈沉淀机制:检查昨日及之前处于 observing 的疑似波动病历——
    若今日该模块采集无错且各表新鲜,自动升级为 transient_no_fix(证实无需改码)。
    返回本次自动沉淀的病历列表。"""
    today_str = today or time.strftime("%Y-%m-%d")
    recovered: list[dict] = []
    with _LOCK:
        conn = _conn()
        rows = conn.execute(
            f"{_CASE_SELECT} WHERE disposition='observing' AND last_seen_day < ?",
            (today_str,),
        ).fetchall()
        for r in rows:
            c = _case_row_to_dict(r)
            mod = c["module"]
            if mod in error_modules_today or mod not in healthy_modules:
                continue
            note = (
                f"[病历自愈证实 {today_str}] 后续采集日无报错且表数据保持新鲜,"
                "确认为瞬时/限流波动,无需修改代码。"
            )
            prop = (c["fix_proposal"] + "\n" + note).strip() if c["fix_proposal"] else note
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


def record_repair(
    *,
    module: str,
    error: str,
    status: str,
    trigger_source: str = "agent-day",
    target: str = "",
    patch_path: str = "",
    patch_diff: str = "",
    note: str = "",
    commit_sha: str = "",
    llm: str = "",
    total_tokens: int = 0,
    error_sig: str | None = None,
    increment_attempts: bool = True,
) -> int | None:
    """记录一次修复尝试并同步更新对应病历。

    status: applied | patch_pending | refused | verify_failed | canary_failed
            | gate3_failed | limit_reached | error"""
    error = config.redact_secrets(error or "")
    patch_diff = config.redact_secrets(patch_diff or "")
    note = config.redact_secrets(note or "")
    sig = error_sig or error_signature(error)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    day = ts[:10]
    disp_map = {
        "applied": "auto_fixed",
        "patch_pending": "patch_pending",
        "refused": "refused",
        "verify_failed": "patch_pending",
        "canary_failed": "patch_pending",
        "gate3_failed": "patch_pending",
        "limit_reached": "patch_pending",
        "error": "needs_human",
    }
    new_disp = disp_map.get(status, "needs_human")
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
            row = conn.execute(
                "SELECT id FROM casebook WHERE module=? AND error_sig=?",
                (module, sig),
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO casebook(module,error_sig,sample_error,kind,"
                    "disposition,patch_diff,code_note,commit_sha,repair_attempts,"
                    "last_repair_status,first_seen,last_seen,last_seen_day,last_repaired_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (module, sig, error[:200], "error", new_disp,
                     patch_diff[:4000], note[:1000], commit_sha, delta, status,
                     ts, ts, day, ts),
                )
            else:
                conn.execute(
                    "UPDATE casebook SET disposition=?, "
                    "patch_diff=CASE WHEN ?!='' THEN ? ELSE patch_diff END, "
                    "code_note=CASE WHEN ?!='' THEN ? ELSE code_note END, "
                    "commit_sha=CASE WHEN ?!='' THEN ? ELSE commit_sha END, "
                    "repair_attempts=repair_attempts+?, last_repair_status=?, "
                    "last_repaired_at=? WHERE id=?",
                    (new_disp,
                     patch_diff, patch_diff[:4000],
                     note, note[:1000],
                     commit_sha, commit_sha,
                     delta, status, ts, row[0]),
                )
            conn.commit()
            return cur.lastrowid
    except sqlite3.Error:
        return None


def mark_repair_applied(
    module: str,
    error_sig: str,
    *,
    commit_sha: str,
    patch_diff: str = "",
    note: str = "",
) -> bool:
    """CI 闸三闸四通过并推送 [auto-repair] 提交后,回写病历为 auto_fixed。"""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    with _LOCK:
        conn = _conn()
        cur = conn.execute(
            "UPDATE casebook SET disposition='auto_fixed', "
            "last_repair_status='applied', commit_sha=?, last_repaired_at=?, "
            "patch_diff=CASE WHEN ?!='' THEN ? ELSE patch_diff END, "
            "code_note=CASE WHEN ?!='' THEN ? ELSE code_note END "
            "WHERE module=? AND error_sig=?",
            (commit_sha, ts,
             patch_diff, patch_diff[:4000],
             note, note[:1000],
             module, error_sig),
        )
        conn.execute(
            "INSERT INTO repairs(ts,module,error_sig,trigger_source,status,"
            "patch_diff,note,commit_sha) VALUES(?,?,?,?,?,?,?,?)",
            (ts, module, error_sig, "ci-gate", "applied",
             patch_diff[:4000], note[:1000], commit_sha),
        )
        conn.commit()
        return cur.rowcount > 0


def in_repair_cooldown(case: dict | None, *, hours: int = 72, now: datetime | None = None) -> bool:
    """该病历近期是否已尝试过自动修复(防修不好或被拒绝的 bug 每日反复烧 token)。"""
    if not case:
        return False
    last_ts = (case.get("last_repaired_at") or "").strip()
    if not last_ts:
        return False
    try:
        dt = datetime.strptime(last_ts[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    ref = now or datetime.now()
    return (ref - dt) < timedelta(hours=hours)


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
        "total": row[0] or 0,
        "occurrences": row[1] or 0,
        "auto_resolved": row[2] or 0,
        "repair_attempts": row[3] or 0,
        "by_disposition": by_disp,
    }


def export_casebook_md(path: Path | None = None) -> Path:
    """将结构化病历库导出为人类可读 Markdown(默认 scratch/casebook.md,随 Release 持久)。"""
    dest = path or config.casebook_md()
    cases = list_cases(limit=200)
    st = casebook_stats()
    bd = st["by_disposition"]
    lines = [
        "# tradepulse 历史病历与修复方案库（Casebook）",
        "",
        f"- 更新时间: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
        f"- 病历总数: **{st['total']}** 份（累计事件 {st['occurrences']} 次 | "
        f"瞬时/自愈免修 {st['auto_resolved']} 次 | 自动修复尝试 {st['repair_attempts']} 次）",
        f"- 定性分布: 已自动修复 **{bd.get('auto_fixed', 0)}** | "
        f"瞬时无需改码 **{bd.get('transient_no_fix', 0)}** | "
        f"观察中 **{bd.get('observing', 0)}** | "
        f"补丁待人审 **{bd.get('patch_pending', 0)}** | "
        f"拒绝改码 **{bd.get('refused', 0)}** | "
        f"盲区 **{bd.get('blind_spot', 0)}** | "
        f"待人工 **{bd.get('needs_human', 0)}**",
        "",
        "> 说明：本病历库由诊断与自动修复闭环持续自动维护。瞬时波动（如 429/超时/网络抖动）"
        "在次日自愈后会自动归档为「瞬时无需改码」，后续同错在容忍窗内零成本短路；"
        "强 bug 的修复方案与补丁 diff 随时间累积并反哺后续诊断与改码。",
        "",
    ]
    if not cases:
        lines.append("（尚无真实历史病历记录）")
    else:
        lines += [
            "## 总览表",
            "",
            "| # | 模块 | 定性 | 分级 | 出现/活跃天/自愈 | 修复状态 | 错误指纹 | 最近出现 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for c in cases:
            label = _DISPOSITION_LABELS.get(c["disposition"], c["disposition"])
            sig_short = c["error_sig"].replace("|", "\\|")[:60]
            rep_s = c["last_repair_status"] or "-"
            if c["commit_sha"]:
                rep_s += f" (`{c['commit_sha'][:7]}`)"
            lines.append(
                f"| #{c['id']} | `{c['module']}` | {label} | `{c['hypothesis']}` | "
                f"{c['occurrences']} / {c['active_days']}d / {c['auto_resolved_count']} | "
                f"{rep_s} | `{sig_short}` | {c['last_seen']} |"
            )
        lines += ["", "## 病历详情", ""]
        for c in cases:
            label = _DISPOSITION_LABELS.get(c["disposition"], c["disposition"])
            sig_clean = (c["error_sig"] or "").replace("`", "'").replace("\n", " ")
            sample_clean = (c["sample_error"] or "").replace("`", "'").replace("\n", " ")
            lines += [
                f"### 病历 #{c['id']} · `{c['module']}` · {label}",
                "",
                f"- **错误指纹**: `{sig_clean}`",
                f"- **原始报错样本**: `{sample_clean}`",
                f"- **类型 / 分级**: `{c['kind']}` / `{c['hypothesis']}`",
                f"- **频次**: 首见 {c['first_seen']} · 最近 {c['last_seen']} · "
                f"累计 {c['occurrences']} 次（跨 {c['active_days']} 天，自愈 {c['auto_resolved_count']} 次）",
            ]
            if c["repair_attempts"] or c["last_repair_status"]:
                commit_part = f" · 提交 `{c['commit_sha'][:7]}`" if c["commit_sha"] else ""
                lines.append(
                    f"- **修复记录**: 尝试 {c['repair_attempts']} 次 · "
                    f"状态 `{c['last_repair_status'] or '-'}`"
                    f"（{c['last_repaired_at'] or '-'}）{commit_part}"
                )
            if c["fix_proposal"]:
                lines += ["", "#### 诊断与修复方案", "", c["fix_proposal"]]
            if c["code_note"]:
                lines += ["", f"**改码说明**: {c['code_note']}"]
            if c["patch_diff"]:
                body = c["patch_diff"].rstrip()
                longest = max((len(m.group(0)) for m in re.finditer(r"`+", body)), default=0)
                fence = "`" * max(3, longest + 1)
                lines += ["", "#### 补丁 Diff", "", f"{fence}diff", body, fence]
            lines.append("")

    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return dest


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
        if not prefix:
            row = _conn().execute(
                "SELECT 1 FROM incidents WHERE module=? "
                "AND ts >= datetime('now', 'localtime', ?) "
                "AND COALESCE(error, '') = '' LIMIT 1",
                (module, f"-{hours} hours"),
            ).fetchone()
        else:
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
        if not prefix:
            row = _conn().execute(
                "SELECT ts, verdict, hypothesis, llm FROM incidents "
                "WHERE module=? AND ts >= datetime('now', 'localtime', ?) "
                "AND COALESCE(error, '') = '' "
                "ORDER BY id DESC LIMIT 1",
                (module, f"-{hours} hours"),
            ).fetchone()
        else:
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
