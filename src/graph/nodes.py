"""LangGraph 单事件诊断节点与条件边路由器（对应 tp-collect 剧本第 0~3 步）。

六个纯函数节点：
  ingest          第 0 步 定位断源（停采/未知/瞬时短路）
  step_reproduce  第 1 步 单跑复现（快照库 + 0-token 自愈快结）
  classify        第 2 步 修复阶梯分级（LLM 决策点 ①）
  investigate     分级定向取证（确定性基线探针 + 受限只读 ReAct 循环）
  propose         起草修复方案（LLM 决策点 ② + 红线否决重写循环）
  step_report     第 3 步 结案报告落盘 + 诊断史/病历库记账
"""
import datetime
import json
import re
import time

from .. import config
from ..llm.provider import make_llm
from ..registry import LEG_ENDPOINTS
from ..tools import http_probe, incident_store, query_db, read_runbook, run_one
from . import guardrails, shortcuts
from .state import HYPOTHESES

MAX_PROPOSE_RETRIES = 2   # 方案被护栏打回后的重写预算（共最多 3 稿）

# 兼容导出（探针工具与瞬时规则已分别收口至 http_probe.py 与 shortcuts.py）
_PORTWATCH_ARCGIS_BASE = http_probe.PORTWATCH_ARCGIS_BASE
_detail_probe_urls = http_probe.detail_probe_urls
_summarize_probe_body = http_probe.summarize_probe_body
_probe_status_note = http_probe.probe_status_note
transient_close = shortcuts.transient_close
casebook_transient_close = shortcuts.casebook_transient_close
post_reproduce_transient_close = shortcuts.post_reproduce_transient_close
_module_fresh_enough = shortcuts.module_fresh_enough

_SOURCE_CONTEXT_HYPOTHESES = frozenset({"A_endpoint", "B_config", "C_parser"})
_INVESTIGATE_SOURCE_HYPOTHESES = _SOURCE_CONTEXT_HYPOTHESES | frozenset({"unknown"})
_FRESHNESS_SPLIT_RE = run_one._FRESHNESS_SPLIT_RE


def transient_episode_reported(incident: dict) -> bool:
    """扫描层瞬时剧集去重（动态透传本模块 _module_fresh_enough 以支持单测注入）。"""
    return shortcuts.transient_episode_reported(incident, fresh_fn=_module_fresh_enough)


def _current_time_context(incident: dict) -> str:
    """返回诊断参考时间（离线 replay 不注入非确定性系统时钟）。"""
    if incident_store.is_replay_incident(incident):
        return str(incident.get("ts") or "").strip()
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d (%A) %H:%M UTC")


def _reproduce_status_line(rep: dict | None, *, include_exit: bool = True) -> str:
    if rep is None:
        return "未执行(规则短路:ingest 阶段已定论)"
    if bool(rep.get("ok", False)):
        return "单跑采集通过(exit=0, 原报错未复现/已恢复)" if include_exit else "单跑采集通过(原报错未复现/已恢复)"
    return (
        f"单跑采集仍报错(exit={rep.get('exit_code', '?')}, 故障稳定复现)"
        if include_exit
        else "单跑采集仍报错(故障复现)"
    )


def _trim_reproduce_tail(tail: str, kind: str, rep_ok: bool = False, limit: int = 1800) -> str:
    """裁剪复现输出尾：error 类优先剥离末尾各表新鲜度摘要，data_quality 保留新鲜度表。"""
    del rep_ok
    raw = tail or ""
    if kind == "error":
        body = _FRESHNESS_SPLIT_RE.split(raw, maxsplit=1)[0].rstrip()
        if body:
            return body[-limit:]
    return raw[-limit:]


def _has_silent_degradation(tail: str) -> str | None:
    """检查单跑采集输出（剔除末尾新鲜度段）是否暗藏静默 0 写入或吞错标记。"""
    return run_one.detect_silent_failure(tail, include_zero_write=True)


def _baseline_investigate(inc: dict, hyp: str, *, react_active: bool) -> list[str]:
    """第 0 步确定性基线取证（零模型成本）：白名单探针 / 元数据摘要 / 现役表清单。"""
    mod = inc["module"]
    leg = inc.get("leg") or ""
    probes = inc.get("replay_probes", {})
    url = LEG_ENDPOINTS.get(leg) or http_probe.ENDPOINTS.get(mod)
    ev: list[str] = []

    if hyp in ("A_endpoint", "E_dead", "D_spa") and url:
        r = http_probe.probe(url, replay=probes.get(url))
        if r.get("status") is not None:
            ev.append(
                f"[探针] {url} → HTTP {r['status']}"
                + _probe_status_note(url, r["status"])
            )
            if hyp == "A_endpoint" and r["status"] < 400:
                is_replay = incident_store.is_replay_incident(inc)
                detail_ran = False
                for label, durl in _detail_probe_urls(mod, inc.get("error", "")):
                    if is_replay and durl not in probes:
                        continue
                    dr = http_probe.probe(durl, replay=probes.get(durl), max_body=16384)
                    detail_ran = True
                    safe_du = config.redact_url(durl)
                    if dr.get("status") is not None:
                        summary = _summarize_probe_body(dr.get("body_head", ""))
                        ev.append(
                            f"[探针·元数据] {label} ({safe_du}) → HTTP {dr['status']}"
                            + (f" | {summary}" if summary else "")
                        )
                    else:
                        ev.append(
                            f"[探针·元数据] {label} ({safe_du}) → {dr.get('error', '无响应')}"
                        )
                if not detail_ran:
                    ev.append("[探针] 根主机可达(仅证实域名存活,"
                              "具体路径/参数仍需对照分层元数据或 docstring 判例排查)")
        else:
            ev.append(f"[探针] {url} → {r.get('error', '无响应')}(连接层故障,支持瞬时/网络侧判断)")
    elif hyp == "B_config" and url:
        r = http_probe.probe(url, replay=probes.get(url))
        if r.get("status") == 403:
            ev.append(f"[探针] {url} 直连 403——符合『同意墙』判例形态"
                      "(market FRO/ukrbonds MI:直连 403、代理下偶发 429),支持代理腿未生效判断")
        else:
            ev.append("[取证] 配置级:对照 config.json 对应节与 docstring 声明的"
                      " id/行号/列名(只读比对,修改需人审)")
    elif hyp == "T_transient":
        ev.append("[取证] 瞬时故障无需深查:单跑已恢复即闭环")
    elif hyp == "C_parser":
        q = query_db.query(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        if q.get("ok"):
            ev.append("[取证] 库内表现符合解析级形态(请求可达但落表异常):"
                      f"现役表 {', '.join(r[0] for r in q['rows'][:30])}")
    elif not react_active:
        ev.append("[取证] 未知形态:证据已收拢,转人工")
    return ev


def _run_react_action(action: str, args: dict, reason: str, mod: str, step_no: int) -> str:
    """执行单步受限只读取证动作（全部走既有白名单/只读安全边界）。"""
    why = (reason or "").strip()[:80]
    if action == "http_probe":
        target_url = str(args.get("url") or "").strip()
        pr = http_probe.probe(target_url, max_body=16384)
        safe_u = config.redact_url(target_url)
        if pr.get("status") is not None:
            loc = f" Location={config.redact_url(pr['location'])}" if pr.get("location") else ""
            summary = _summarize_probe_body(pr.get("body_head", ""))
            tail = f" | {summary}" if summary else ""
            return f"[取证·探针#{step_no}] {safe_u} → HTTP {pr['status']}{loc}{tail} ({why})"
        return f"[取证·探针#{step_no}] {safe_u} → {pr.get('error', '无响应')} ({why})"

    if action == "query_db":
        sql = str(args.get("sql") or "").strip()
        db_name = str(args.get("db") or "live")
        qr = query_db.query(sql, db=db_name, limit=20, module=mod)
        sql_brief = re.sub(r"\s+", " ", sql)[:140]
        if qr.get("ok"):
            rows = qr.get("rows", [])
            preview = config.redact_secrets(
                json.dumps({"cols": qr.get("columns", []), "rows": rows[:8]}, ensure_ascii=False)
            )
            if len(preview) > 500:
                preview = preview[:500] + "..."
            return f"[取证·SQL#{step_no}] ({db_name}) {sql_brief} → {len(rows)}行 {preview} ({why})"
        return f"[取证·SQL#{step_no}] ({db_name}) 拒绝/失败: {qr.get('error', '')} ({why})"

    if action == "read_config":
        sec = str(args.get("section") or "").strip()
        cr = read_runbook.read_config_section(sec, max_chars=1200)
        if cr.get("ok"):
            if "keys" in cr:
                body = f"keys={cr['keys']}"
            else:
                cnt = f"(共{cr['count']}项) " if "count" in cr else ""
                body = cnt + re.sub(r"\s+", " ", cr.get("content", ""))[:500]
            return f"[取证·配置#{step_no}] config.{sec or 'keys'} → {body} ({why})"
        return f"[取证·配置#{step_no}] config.{sec} → {cr.get('error', '')} ({why})"

    return f"[取证·跳过#{step_no}] 未知动作 {action!r}"


def _format_report_md(state: dict, ts: str) -> str:
    inc = state["incident"]
    u = state.get("usage")
    if u:
        token_line = (f"prompt {u['prompt_tokens']} / completion {u['completion_tokens']}"
                      f" / total {u['total_tokens']}(api {u['calls']} 次)")
        if config.PRICE_IN_MTOK or config.PRICE_OUT_MTOK:
            cost = (u["prompt_tokens"] / 1e6 * config.PRICE_IN_MTOK
                    + u["completion_tokens"] / 1e6 * config.PRICE_OUT_MTOK)
            token_line += f" ≈ {cost:.4f}"
    else:
        token_line = "未触模型(规则短路)"
    lines = [
        f"# 断源诊断报告 · {inc.get('module')}",
        f"- 生成: {ts} | 模型: {state.get('llm') or 'rule'} | 模式: {config.mode()}",
        f"- token: {token_line}",
        f"- 事件来源: {inc.get('source')} | 错误: {inc.get('error', '')}",
        "",
        f"## 结论: {state.get('verdict', '?')} "
        f"(假设分级: {state.get('hypothesis') or '—(规则短路)'})",
        "",
        f"- 复现: {_reproduce_status_line(state.get('reproduce'), include_exit=False)}",
        "",
        "## 证据链",
        *[f"{i + 1}. {e}" for i, e in enumerate(state.get("evidence", []))],
        "",
        "## 修复方案",
        state.get("fix_proposal", "(无)"),
    ]
    return config.redact_secrets("\n".join(lines))


def make_nodes(llm=None):
    llm = llm or make_llm()

    def ingest(state):
        inc = dict(state["incident"])
        known = read_runbook.known_modules()
        mod = inc.get("module")
        if mod in read_runbook.retired_modules():
            return {
                "verdict": "diagnosed",
                "fix_proposal": (f"{mod} 属停采模块(collectors.md 停采档案,"
                                 "数据已清库)——daily.log 历史行误报,无需修复;"
                                 "若日志滚动过慢,建议加 logrotate。"),
                "evidence": [f"[定位] {mod} 不在现役装载表,命中停采档案"],
            }
        if mod not in known:
            return {
                "verdict": "needs_human",
                "fix_proposal": f"未知采集器 {mod!r}。现役可跑模块: {' '.join(known)}",
                "evidence": [f"[定位] 未知模块 {mod!r},不在现役装载表"],
            }
        if hit := shortcuts.try_ingest_transient_close(inc, fresh_fn=_module_fresh_enough):
            return hit
        return {"incident": inc, "steps": 0, "max_steps": config.MAX_STEPS, "llm": llm.name}

    def reproduce(state):
        inc = state["incident"]
        r = run_one.run_collector(
            inc["module"], replay_stdout=inc.get("replay_stdout"), leg=inc.get("leg"),
        )
        dur = f", {r['duration_s']}s" if r.get("duration_s") else ""
        ev = [f"[复现·{'replay' if r['replayed'] else 'live'}] "
              f"{_reproduce_status_line(r, include_exit=False)}(exit={r['exit_code']}{dur})"]
        if not r["ok"]:
            ev.append("[复现·输出尾]\n" + r["tail"][-1200:])
        elif degrade := _has_silent_degradation(r.get("tail", "")):
            ev.append(f"[复现·静默异常告警] {degrade}，放行完整诊断")
        if fast_close := post_reproduce_transient_close(inc, r):
            return {
                "reproduce": r,
                "hypothesis": fast_close["hypothesis"],
                "verdict": fast_close["verdict"],
                "llm": fast_close["llm"],
                "fix_proposal": fast_close["fix_proposal"],
                "evidence": ev + fast_close["evidence"],
            }
        return {"reproduce": r, "evidence": ev}

    def classify(state):
        inc, rep = state["incident"], state.get("reproduce", {})
        past, cases = [], []
        if not incident_store.is_replay_incident(inc):
            try:
                past = incident_store.similar(inc["module"])
                cases = incident_store.casebook_for_module(inc["module"])
            except Exception:  # noqa: BLE001——经验记忆是增益不是依赖
                pass
        rep_ok = bool(rep.get("ok", False))
        kind = inc.get("kind", "error")
        payload = {
            "kind": kind,
            "module": inc["module"],
            "error": inc.get("error", ""),
            "reproduce_ok": rep_ok,
            "reproduce_status": _reproduce_status_line(rep),
            "reproduce_tail": _trim_reproduce_tail(rep.get("tail", ""), kind, rep_ok, 1800),
            "runbook_row": read_runbook.collectors_row(inc["module"]),
            "docstring": read_runbook.docstring(inc["module"], max_chars=1200),
            "past_incidents": past,
            "casebook_matches": cases,
        }
        if now_ctx := _current_time_context(inc):
            payload["current_time"] = now_ctx
        d = llm.decide("classify", payload)
        hyp = d.get("hypothesis", "unknown")
        if hyp not in HYPOTHESES:
            hyp = "unknown"
        return {
            "hypothesis": hyp,
            "evidence": [f"[分级] {hyp} —— {d.get('rationale', '')}"],
            "usage": dict(llm.usage),
        }

    def investigate(state):
        inc = state["incident"]
        hyp = state.get("hypothesis", "unknown")
        mod = inc["module"]
        steps = state.get("steps", 0)
        is_replay = incident_store.is_replay_incident(inc)
        react_active = (
            not is_replay
            and bool(getattr(llm, "supports_investigate", False))
            and config.react_investigate_enabled()
            and hyp != "T_transient"
        )
        ev = _baseline_investigate(inc, hyp, react_active=react_active) if steps == 0 else []
        if not react_active:
            return {"evidence": ev, "steps": steps + 1, "investigate_done": True}

        budget = max(1, min(state.get("max_steps", config.MAX_STEPS), config.INVESTIGATE_MAX_STEPS))
        if steps >= budget:
            return {"evidence": ev, "steps": steps, "investigate_done": True}

        rep = state.get("reproduce") or {}
        rep_ok = bool(rep.get("ok"))
        kind = inc.get("kind", "error")
        inv_payload: dict = {
            "module": mod,
            "kind": kind,
            "error": inc.get("error", ""),
            "hypothesis": hyp,
            "reproduce_ok": rep_ok,
            "reproduce_status": _reproduce_status_line(rep),
            "reproduce_tail": _trim_reproduce_tail(rep.get("tail") or "", kind, rep_ok, 1500),
            "evidence": (list(state.get("evidence", [])) + ev)[-12:],
            "runbook_row": read_runbook.collectors_row(mod),
            "allowed_hosts": sorted(http_probe.allowed_hosts()),
            "step": steps + 1,
            "max_steps": budget,
        }
        if now_ctx := _current_time_context(inc):
            inv_payload["current_time"] = now_ctx
        if mod in ("portwatch", "tradenow"):
            inv_payload["endpoint_base"] = _PORTWATCH_ARCGIS_BASE
        if hyp in _INVESTIGATE_SOURCE_HYPOTHESES:
            if src_text := read_runbook.collector_source(mod):
                inv_payload["collector_source"] = config.redact_secrets(src_text)

        try:
            d = llm.decide("investigate", inv_payload)
        except Exception as e:  # noqa: BLE001 自主取证失败优雅降级
            ev.append(f"[取证·降级] 自主取证跳过({type(e).__name__}),沿用已有证据进入方案阶段")
            return {"evidence": ev, "steps": steps + 1, "investigate_done": True, "usage": dict(llm.usage)}

        action = d.get("action", "done")
        args = d.get("args") if isinstance(d.get("args"), dict) else {}
        reason = str(d.get("reason") or "").strip()

        if action == "done":
            summary = str(args.get("summary") or reason or "证据已充分").strip()[:240]
            ev.append(f"[取证·收敛] {summary}")
            return {"evidence": ev, "steps": steps + 1, "investigate_done": True, "usage": dict(llm.usage)}

        sig = f"{action}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"
        if sig in set(state.get("investigate_actions", [])):
            ev.append(f"[取证·收敛] 跳过重复动作({action}),沿用已有证据进入方案阶段")
            return {"evidence": ev, "steps": steps + 1, "investigate_done": True, "usage": dict(llm.usage)}

        ev.append(_run_react_action(action, args, reason, mod, steps + 1))
        return {
            "evidence": ev,
            "steps": steps + 1,
            "investigate_done": (steps + 1) >= budget,
            "investigate_actions": [sig],
            "usage": dict(llm.usage),
        }

    def propose(state):
        inc = state["incident"]
        hyp = state.get("hypothesis", "unknown")
        rep = state.get("reproduce") or {}
        is_replay = incident_store.is_replay_incident(inc)

        # P2 降本提速：活事件 + error + 单跑通过 + classify 定性 T_transient → 确定性模板结案
        if (
            not is_replay
            and inc.get("kind", "error") == "error"
            and hyp == "T_transient"
            and bool(rep.get("ok"))
        ):
            mod = inc["module"]
            dur = f", {rep['duration_s']}s" if rep.get("duration_s") else ""
            cls_reason = next(
                (e for e in reversed(state.get("evidence", [])) if e.startswith("[分级] ")), "",
            )
            proposal = (
                f"瞬时故障已自愈，无需修改代码：{mod} 单跑采集已通过(exit=0{dur})，"
                "原报错未复现。维持现状，由日常增量重叠窗兜底；"
                "事件已记入诊断史，若 7 日内同类故障复发 ≥3 次或对应表超出新鲜度容忍窗，"
                "将自动触发复发/哨兵升级排查。"
            )
            if cls_reason and not guardrails.veto(cls_reason)[0]:
                proposal += f"\n分级依据：{cls_reason}"
            return {
                "fix_proposal": proposal,
                "verdict": "diagnosed",
                "propose_regen": False,
                "evidence": [f"[方案·确定性结案] {proposal[:500]}"],
                "usage": dict(llm.usage),
            }

        attempts = state.get("propose_attempts", 0)
        cases = []
        if not is_replay:
            try:
                cases = incident_store.casebook_for_module(inc["module"])
            except Exception:  # noqa: BLE001
                pass
        payload = {
            "module": inc["module"],
            "error": inc.get("error", ""),
            "hypothesis": hyp,
            "evidence": state.get("evidence", [])[-14:],
            "runbook_row": read_runbook.collectors_row(inc["module"]),
            "casebook_matches": cases,
            "veto_feedback": state.get("veto_feedback", []),
        }
        if now_ctx := _current_time_context(inc):
            payload["current_time"] = now_ctx
        if hyp in _SOURCE_CONTEXT_HYPOTHESES:
            if src_text := read_runbook.collector_source(inc["module"]):
                payload["collector_source"] = config.redact_secrets(src_text)
        d = llm.decide("propose", payload)
        proposal = d.get("proposal", "")
        verdict = d.get("verdict", "needs_human")
        hit, why = guardrails.veto(proposal)
        if hit:
            feedback = "; ".join(why)
            if attempts < MAX_PROPOSE_RETRIES:
                return {
                    "propose_attempts": attempts + 1,
                    "propose_regen": True,
                    "veto_feedback": [f"[第{attempts + 1}稿否决] {feedback}"],
                    "evidence": [f"[护栏] 第{attempts + 1}稿命中红线,打回重写: {feedback}"],
                }
            proposal = proposal + "\n\n[护栏否决·重写预算耗尽] " + feedback
            verdict = "needs_human"
        return {
            "fix_proposal": proposal,
            "verdict": verdict,
            "propose_regen": False,
            "evidence": [f"[方案·第{attempts + 1}稿] {proposal[:500]}"],
            "usage": dict(llm.usage),
        }

    def report(state):
        inc = state["incident"]
        now = time.localtime()
        text = _format_report_md(state, time.strftime("%Y-%m-%d %H:%M:%S", now))
        report_path = None
        if not incident_store.is_replay_incident(inc):
            try:
                config.ensure_dirs()
                safe_mod = config.safe_slug(inc.get("module"), "unknown")
                stamp = time.strftime("%Y%m%d-%H%M%S", now)
                rdir = config.reports_dir()
                path = rdir / f"{stamp}-{safe_mod}.md"
                seq = 1
                while path.exists():
                    path = rdir / f"{stamp}-{safe_mod}-{seq}.md"
                    seq += 1
                path.write_text(text, encoding="utf-8")
                report_path = path
            except OSError:
                pass
        try:
            incident_store.record(
                incident=inc, final=state,
                report_path=str(report_path) if report_path else "",
            )
        except Exception:  # noqa: BLE001——存储故障不拖垮诊断本体
            pass
        return {"report": text, "evidence": [f"[报告] 已生成 {report_path or '(仅 stdout)'}"]}

    return {
        "ingest": ingest, "step_reproduce": reproduce, "classify": classify,
        "investigate": investigate, "propose": propose, "step_report": report,
    }


def route_after_ingest(state) -> str:
    return "step_report" if state.get("verdict") else "step_reproduce"


def route_after_reproduce(state) -> str:
    return "step_report" if state.get("verdict") else "classify"


def route_after_investigate(state) -> str:
    budget = min(state.get("max_steps", config.MAX_STEPS), config.INVESTIGATE_MAX_STEPS)
    if not state.get("investigate_done") and state.get("steps", 0) < budget:
        return "investigate"
    return "propose"


def route_after_propose(state) -> str:
    return "propose" if state.get("propose_regen") else "step_report"
