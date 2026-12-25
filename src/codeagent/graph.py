"""CodeAgent 私有 5 节点 LangGraph 子图（checkpointer=False，零状态泄漏）。

流转拓扑：
  START -> prepare -> (invalid_input -> finalize | seed_code -> execute | else -> generate)
  generate -> (exec_python -> execute | abort_task/limit/error -> finalize | retry -> generate)
  execute  -> (ok -> validate | retry -> generate | limit/fail -> finalize)
  validate -> (ok -> finalize | retry -> generate | limit/fail -> finalize)
  finalize -> END
"""
from __future__ import annotations

import copy
import inspect
import json
import threading
import time
from typing import Any, Callable, TypedDict

from .. import config as app_config
from ..llm.provider import build_assistant_tool_message, merge_usage, new_usage
from ..observability import langfuse as _lf
from .abort_guard import check_abort_request
from .backend import (
    BackendCapabilities,
    ExecOutcome,
    SandboxBackend,
    resolve_default_backend,
)
from .contract import (
    SUPPORTED_MODES,
    CodeAgentDeps,
    CodeBudget,
    CodeResult,
    CodeStatus,
    CodeTask,
    DatasetRef,
    OutputSpec,
)
from .errors import enrich_exec_error
from .fingerprint import (
    ABORT_REJECTED_FINGERPRINT,
    NO_TOOL_CALL_FINGERPRINT,
    REPEAT_CODE_FINGERPRINT,
    code_hash,
    make_exec_fingerprint,
    make_validate_fingerprint,
    update_streak,
)
from .profile import (
    collect_input_columns,
    profile_datasets,
    sanitize_untrusted_text,
    sanitize_untrusted_value,
)
from .prompts import (
    build_system_prompt,
    build_tool_schemas,
    build_user_task_message,
)
from .trace import write_codeagent_trace
from .validate import validate_output

_GRAPH_LOCK = threading.Lock()
_COMPILED_GRAPH: Any = None


class _CodeAgentState(TypedDict, total=False):
    """严格私有于 src/codeagent/graph.py 的内部状态，绝不对外暴露或共享键。"""

    task: CodeTask
    budget: CodeBudget
    capabilities: BackendCapabilities
    raw_inputs: dict[str, list[dict[str, Any]]]
    input_columns: dict[str, list[str]]
    tool_schemas: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    attempts: int
    no_tool_streak: int
    last_code_hash: str
    last_fp: str
    fp_streak: int
    started_at: float
    deadline: float
    pending_code: str
    pending_note: str
    pending_tool_call_id: str
    pending_extra_tool_ids: list[tuple[str, str]]
    last_outcome: ExecOutcome | None
    attempt_log: list[dict[str, Any]]
    status: CodeStatus
    result: dict[str, Any] | None
    output_rows: list[dict[str, Any]] | None
    final_code: str
    method_note: str
    missing_fields: list[str]
    failure_reason: str
    usage: dict[str, int]
    next_step: str
    code_result: CodeResult


def _emit_event(
    deps: CodeAgentDeps,
    node: str,
    status: str,
    elapsed_s: float,
    detail: str = "",
) -> None:
    if not deps.on_event:
        return
    try:
        deps.on_event(
            {
                "node": node,
                "status": status,
                "elapsed_s": round(max(0.0, elapsed_s), 3),
                "detail": app_config.redact_secrets(detail)[:240],
            }
        )
    except Exception:  # noqa: BLE001
        pass


def _get_backend(deps: CodeAgentDeps) -> SandboxBackend:
    return deps.backend if deps.backend is not None else resolve_default_backend()


def _get_clock(deps: CodeAgentDeps) -> Callable[[], float]:
    return deps.clock if deps.clock is not None else time.monotonic


def _safe_capabilities(backend: SandboxBackend) -> BackendCapabilities:
    cap_fn = getattr(backend, "capabilities", None)
    if callable(cap_fn):
        cap = cap_fn()
        if isinstance(cap, BackendCapabilities):
            return cap
    return BackendCapabilities(
        name=str(getattr(backend, "name", "custom")),
        allows_import=False,
        functions=(),
    )


def _invoke_llm(
    llm_fn: Callable[..., dict[str, Any]],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    usage: dict[str, int],
    *,
    timeout_s: float,
) -> dict[str, Any]:
    """兼容支持 timeout_s 与仅接收 3 参 (messages, tools, usage) 的注入函数。"""
    accepts_timeout = False
    try:
        sig = inspect.signature(llm_fn)
        for p in sig.parameters.values():
            if p.kind == inspect.Parameter.VAR_KEYWORD or p.name == "timeout_s":
                accepts_timeout = True
                break
    except (TypeError, ValueError):
        accepts_timeout = False

    if accepts_timeout:
        return llm_fn(messages, tools, usage, timeout_s=timeout_s)
    return llm_fn(messages, tools, usage)


def _prune_messages(
    messages: list[dict[str, Any]],
    *,
    keep_recent_turns: int = 2,
) -> list[dict[str, Any]]:
    """保留 system + 初始 user + 最近 keep_recent_turns 轮完整交互，将更早失败压缩为摘要且不破坏 tool 配对。"""
    if len(messages) <= 2:
        return list(messages)

    head = list(messages[:2])
    tail = list(messages[2:])

    # 将 tail 拆分为完整交互组：assistant(+后续全部配对 tool) 或独立 user 消息
    groups: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(tail):
        msg = tail[i]
        role = msg.get("role")
        if role == "assistant":
            grp = [msg]
            i += 1
            while i < len(tail) and tail[i].get("role") == "tool":
                grp.append(tail[i])
                i += 1
            groups.append(grp)
        else:
            groups.append([msg])
            i += 1

    if len(groups) <= keep_recent_turns:
        return head + tail

    older = groups[:-keep_recent_turns]
    recent = groups[-keep_recent_turns:]

    summary_lines: list[str] = []
    for idx, grp in enumerate(older, 1):
        tool_errs: list[str] = []
        for m in grp:
            if m.get("role") == "tool":
                tool_errs.append(str(m.get("content") or "")[:180])
            elif m.get("role") == "user":
                tool_errs.append(str(m.get("content") or "")[:180])
        snippet = " | ".join(tool_errs) if tool_errs else "已跳过历史尝试"
        summary_lines.append(f"- 早期尝试 #{idx}: {snippet}")

    compacted_note = {
        "role": "user",
        "content": "[早期失败尝试压缩摘要（避免重复踩坑）]\n" + "\n".join(summary_lines),
    }
    flattened_recent = [m for grp in recent for m in grp]
    return head + [compacted_note] + flattened_recent


def _append_paired_extras(
    messages: list[dict[str, Any]],
    extras: list[tuple[str, str]],
) -> None:
    for extra_id, extra_name in extras:
        messages.append(
            {
                "role": "tool",
                "tool_call_id": extra_id,
                "name": extra_name,
                "content": json.dumps(
                    {
                        "ok": False,
                        "skipped": True,
                        "note": "每轮仅执行首个有效工具调用，请逐次迭代",
                    },
                    ensure_ascii=False,
                ),
            }
        )


def _get_deps() -> CodeAgentDeps:
    from langgraph.config import get_config

    return get_config()["configurable"]["deps"]


def _node_prepare(state: _CodeAgentState) -> dict[str, Any]:
    deps = _get_deps()
    clock = _get_clock(deps)
    t0 = clock()
    task = state["task"]
    budget = task.budget or CodeBudget()
    backend = _get_backend(deps)
    cap = _safe_capabilities(backend)
    started_at = t0
    deadline = started_at + max(1.0, float(budget.wall_timeout_s))

    def _invalid(reason: str) -> dict[str, Any]:
        _emit_event(deps, "prepare", "invalid_input", clock() - t0, reason)
        return {
            "budget": budget,
            "capabilities": cap,
            "started_at": started_at,
            "deadline": deadline,
            "attempts": 0,
            "no_tool_streak": 0,
            "last_code_hash": "",
            "last_fp": "",
            "fp_streak": 0,
            "attempt_log": [],
            "usage": new_usage(),
            "status": "invalid_input",
            "failure_reason": reason,
            "next_step": "finalize",
        }

    goal = str(task.goal or "").strip()
    if not goal:
        return _invalid("计算任务缺少非空 goal 描述")

    if task.mode not in SUPPORTED_MODES:
        return _invalid(f"当前版本暂不支持计算模式: {task.mode!r}（仅支持 compute / transform）")

    if not isinstance(task.inputs, dict) or not task.inputs:
        return _invalid("计算任务缺少输入数据集（inputs 不能为空）")

    raw_inputs: dict[str, list[dict[str, Any]]] = {}
    normalized_refs: dict[str, DatasetRef] = {}
    non_empty_rows = 0
    for ds_name, ref in task.inputs.items():
        name_s = str(ds_name or "").strip()
        if not name_s:
            return _invalid("输入数据集名称不能为空")
        if isinstance(ref, DatasetRef):
            ds_ref = ref
        elif isinstance(ref, dict) and isinstance(ref.get("rows"), list):
            ds_ref = DatasetRef(rows=ref["rows"], provenance=str(ref.get("provenance") or ""))
        else:
            return _invalid(f"输入数据集 `{name_s}` 格式非法，须为 DatasetRef")
        if not isinstance(ds_ref.rows, list):
            return _invalid(f"输入数据集 `{name_s}` 的 rows 必须为列表")
        for idx, row in enumerate(ds_ref.rows):
            if not isinstance(row, dict):
                return _invalid(f"输入数据集 `{name_s}` 第 {idx} 行不是字典")
        non_empty_rows += len(ds_ref.rows)
        raw_inputs[name_s] = ds_ref.rows
        normalized_refs[name_s] = ds_ref

    if non_empty_rows == 0:
        return _invalid("所有输入数据集均为空（0 行），无法执行计算")

    if not isinstance(task.expected, OutputSpec):
        try:
            task = copy.copy(task)
            task.expected = OutputSpec.from_raw(task.expected)
        except ValueError as e:
            return _invalid(f"输出规格 expected 非法: {e}")

    profiles = profile_datasets(normalized_refs)
    input_columns = collect_input_columns(normalized_refs)
    tool_schemas = build_tool_schemas(cap)
    sys_prompt = build_system_prompt(cap, task.mode)
    user_msg = build_user_task_message(task, profiles)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_msg},
    ]

    seed = str(task.seed_code or "").strip()
    if seed:
        _emit_event(deps, "prepare", "fast_path", clock() - t0, f"使用 seed_code 快速通道 ({len(raw_inputs)} 份数据集)")
        return {
            "task": task,
            "budget": budget,
            "capabilities": cap,
            "raw_inputs": raw_inputs,
            "input_columns": input_columns,
            "tool_schemas": tool_schemas,
            "messages": messages,
            "attempts": 0,
            "no_tool_streak": 0,
            "last_code_hash": code_hash(seed),
            "last_fp": "",
            "fp_streak": 0,
            "started_at": started_at,
            "deadline": deadline,
            "pending_code": seed,
            "pending_note": "使用调用方提供的初稿脚本直接执行。",
            "pending_tool_call_id": "",
            "pending_extra_tool_ids": [],
            "last_outcome": None,
            "attempt_log": [],
            "usage": new_usage(),
            "next_step": "execute",
        }

    _emit_event(deps, "prepare", "ok", clock() - t0, f"已画像 {len(raw_inputs)} 份数据集，进入 generate")
    return {
        "task": task,
        "budget": budget,
        "capabilities": cap,
        "raw_inputs": raw_inputs,
        "input_columns": input_columns,
        "tool_schemas": tool_schemas,
        "messages": messages,
        "attempts": 0,
        "no_tool_streak": 0,
        "last_code_hash": "",
        "last_fp": "",
        "fp_streak": 0,
        "started_at": started_at,
        "deadline": deadline,
        "pending_code": "",
        "pending_note": "",
        "pending_tool_call_id": "",
        "pending_extra_tool_ids": [],
        "last_outcome": None,
        "attempt_log": [],
        "usage": new_usage(),
        "next_step": "generate",
    }


def _node_generate(state: _CodeAgentState) -> dict[str, Any]:
    deps = _get_deps()
    clock = _get_clock(deps)
    t0 = clock()
    budget = state["budget"]
    usage = dict(state.get("usage") or new_usage())
    attempts = int(state.get("attempts") or 0)
    no_tool_streak = int(state.get("no_tool_streak") or 0)
    last_code_hash = str(state.get("last_code_hash") or "")
    last_fp = str(state.get("last_fp") or "")
    fp_streak = int(state.get("fp_streak") or 0)
    deadline = float(state["deadline"])
    messages = list(state.get("messages") or [])
    attempt_log = list(state.get("attempt_log") or [])
    input_columns = state.get("input_columns") or {}

    # 预算前置守门：尝试次数 / Token / 墙钟
    if attempts >= budget.max_attempts:
        reason = f"达到最大尝试上限 ({attempts}/{budget.max_attempts})"
        _emit_event(deps, "generate", "budget_exceeded", clock() - t0, reason)
        return {"status": "budget_exceeded", "failure_reason": reason, "next_step": "finalize"}

    if int(usage.get("total_tokens") or 0) >= budget.max_total_tokens:
        reason = f"子模块 Token 用量达到上限 ({usage.get('total_tokens', 0)}/{budget.max_total_tokens})"
        _emit_event(deps, "generate", "budget_exceeded", clock() - t0, reason)
        return {"status": "budget_exceeded", "failure_reason": reason, "next_step": "finalize"}

    remaining = deadline - clock()
    if remaining < budget.min_llm_remaining_s:
        reason = f"剩余墙钟时间不足 ({remaining:.1f}s < {budget.min_llm_remaining_s:.1f}s)，未发起新 LLM 调用"
        _emit_event(deps, "generate", "budget_exceeded", clock() - t0, reason)
        return {"status": "budget_exceeded", "failure_reason": reason, "next_step": "finalize"}

    llm_timeout = min(float(budget.llm_timeout_s), remaining)
    pruned = _prune_messages(messages, keep_recent_turns=2)
    step_usage = new_usage()

    try:
        assistant_msg = _invoke_llm(
            deps.llm_fn,
            pruned,
            state["tool_schemas"],
            step_usage,
            timeout_s=llm_timeout,
        )
    except Exception as e:  # noqa: BLE001
        merge_usage(usage, step_usage)
        reason = f"CodeAgent 模型调用异常: {type(e).__name__}: {e}"[:240]
        _emit_event(deps, "generate", "llm_error", clock() - t0, reason)
        return {
            "usage": usage,
            "status": "llm_error",
            "failure_reason": reason,
            "next_step": "finalize",
        }

    merge_usage(usage, step_usage)
    if not isinstance(assistant_msg, dict):
        reason = "CodeAgent 模型返回非字典结构"
        _emit_event(deps, "generate", "llm_error", clock() - t0, reason)
        return {
            "usage": usage,
            "status": "llm_error",
            "failure_reason": reason,
            "next_step": "finalize",
        }

    raw_tool_calls = assistant_msg.get("tool_calls")
    tool_calls = [tc for tc in raw_tool_calls if isinstance(tc, dict)] if isinstance(raw_tool_calls, list) else []

    # 1. 模型未调用任何工具
    if not tool_calls:
        attempts += 1
        no_tool_streak += 1
        last_fp, fp_streak = update_streak(last_fp, fp_streak, NO_TOOL_CALL_FINGERPRINT)
        content_s = str(assistant_msg.get("content") or "").strip()
        if content_s:
            messages.append({"role": "assistant", "content": content_s})
        messages.append(
            {
                "role": "user",
                "content": (
                    "协议纠正：禁止仅输出自然语言。请立刻调用 `exec_python(code, method_note)` 执行计算，"
                    "或在确实缺少必需字段时调用 `abort_task(reason, missing_fields)`。"
                ),
            }
        )
        attempt_log.append(
            {
                "stage": "generate",
                "ok": False,
                "fingerprint": NO_TOOL_CALL_FINGERPRINT,
                "error": "模型未调用任何工具",
            }
        )
        if no_tool_streak >= 2:
            reason = "模型连续 2 次未按协议调用 exec_python 或 abort_task"
            _emit_event(deps, "generate", "execution_failed", clock() - t0, reason)
            return {
                "messages": messages,
                "attempts": attempts,
                "no_tool_streak": no_tool_streak,
                "last_fp": last_fp,
                "fp_streak": fp_streak,
                "attempt_log": attempt_log,
                "usage": usage,
                "status": "execution_failed",
                "failure_reason": reason,
                "next_step": "finalize",
            }
        if attempts >= budget.max_attempts:
            reason = f"达到最大尝试上限 ({attempts}/{budget.max_attempts})，模型未发起代码执行"
            _emit_event(deps, "generate", "budget_exceeded", clock() - t0, reason)
            return {
                "messages": messages,
                "attempts": attempts,
                "no_tool_streak": no_tool_streak,
                "last_fp": last_fp,
                "fp_streak": fp_streak,
                "attempt_log": attempt_log,
                "usage": usage,
                "status": "budget_exceeded",
                "failure_reason": reason,
                "next_step": "finalize",
            }
        _emit_event(deps, "generate", "nudge", clock() - t0, "未调用工具，回灌协议纠正")
        return {
            "messages": messages,
            "attempts": attempts,
            "no_tool_streak": no_tool_streak,
            "last_fp": last_fp,
            "fp_streak": fp_streak,
            "attempt_log": attempt_log,
            "usage": usage,
            "next_step": "generate",
        }

    # 保留标准 assistant(tool_calls) 消息（若模型返回非空思考内容则同周期自适应保留 reasoning_content），确保与后续 role=tool 严格配对
    clean_assistant = build_assistant_tool_message(assistant_msg, tool_calls)
    messages.append(clean_assistant)

    primary_tc = tool_calls[0]
    tc_id = str(primary_tc.get("id") or f"call_{attempts + 1}")
    fn_obj = primary_tc.get("function") if isinstance(primary_tc.get("function"), dict) else {}
    t_name = str(fn_obj.get("name") or "").strip()
    raw_args = fn_obj.get("arguments")
    extras: list[tuple[str, str]] = [
        (
            str(tc.get("id") or f"call_extra_{idx}"),
            str((tc.get("function") or {}).get("name") or ""),
        )
        for idx, tc in enumerate(tool_calls[1:], 1)
    ]

    def _reject_tool_turn(
        *,
        stage: str,
        fp: str,
        err_msg: str,
        tool_name: str,
        reply_payload: dict[str, Any],
        event_retry_status: str,
        event_retry_detail: str = "",
        log_extra: dict[str, Any] | None = None,
        streak_reason: str = "",
        budget_reason: str = "",
    ) -> dict[str, Any]:
        nonlocal attempts, last_fp, fp_streak
        attempts += 1
        last_fp, fp_streak = update_streak(last_fp, fp_streak, fp)
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tc_id,
                "name": tool_name,
                "content": json.dumps(reply_payload, ensure_ascii=False),
            }
        )
        _append_paired_extras(messages, extras)
        entry: dict[str, Any] = {"stage": stage, "ok": False, "fingerprint": fp, "error": err_msg}
        if log_extra:
            entry.update(log_extra)
        attempt_log.append(entry)
        base_patch: dict[str, Any] = {
            "messages": messages,
            "attempts": attempts,
            "no_tool_streak": 0,
            "last_fp": last_fp,
            "fp_streak": fp_streak,
            "attempt_log": attempt_log,
            "usage": usage,
        }
        if fp_streak >= budget.max_same_error_streak:
            reason_f = streak_reason or err_msg
            _emit_event(deps, "generate", "execution_failed", clock() - t0, reason_f)
            return {**base_patch, "status": "execution_failed", "failure_reason": reason_f, "next_step": "finalize"}
        if attempts >= budget.max_attempts:
            reason_b = budget_reason or err_msg
            _emit_event(deps, "generate", "budget_exceeded", clock() - t0, reason_b)
            return {**base_patch, "status": "budget_exceeded", "failure_reason": reason_b, "next_step": "finalize"}
        _emit_event(deps, "generate", event_retry_status, clock() - t0, event_retry_detail or err_msg)
        return {**base_patch, "next_step": "generate"}

    parsed_args: dict[str, Any] = {}
    parse_err = ""
    if isinstance(raw_args, dict):
        parsed_args = raw_args
    elif isinstance(raw_args, str):
        try:
            obj = json.loads(raw_args) if raw_args.strip() else {}
            if isinstance(obj, dict):
                parsed_args = obj
            else:
                parse_err = "工具参数须为 JSON 对象"
        except ValueError as e:
            parse_err = f"工具参数 JSON 解析失败: {e}"
    else:
        parse_err = "工具参数格式非法"

    if parse_err:
        return _reject_tool_turn(
            stage="generate",
            fp=f"protocol:bad_args:{t_name or 'unknown'}",
            err_msg=parse_err,
            tool_name=t_name or "unknown",
            reply_payload={"ok": False, "error": parse_err},
            event_retry_status="bad_args",
        )

    # 2. abort_task：先过 0-Token 反作弊校验
    if t_name == "abort_task":
        check = check_abort_request(
            parsed_args.get("reason"),
            parsed_args.get("missing_fields"),
            input_columns,
        )
        if check.accepted:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "name": "abort_task",
                    "content": json.dumps(
                        {"ok": True, "accepted": True, "missing_fields": check.normalized_missing},
                        ensure_ascii=False,
                    ),
                }
            )
            _append_paired_extras(messages, extras)
            attempt_log.append(
                {
                    "stage": "abort_task",
                    "ok": True,
                    "error": f"确认缺数据退出: {check.reason} (missing={check.normalized_missing})",
                }
            )
            _emit_event(deps, "generate", "missing_data", clock() - t0, check.reason)
            return {
                "messages": messages,
                "attempt_log": attempt_log,
                "usage": usage,
                "status": "missing_data",
                "missing_fields": list(check.normalized_missing),
                "failure_reason": check.reason,
                "next_step": "finalize",
            }

        # 反作弊驳回
        return _reject_tool_turn(
            stage="abort_guard",
            fp=ABORT_REJECTED_FINGERPRINT,
            err_msg=check.reason,
            tool_name="abort_task",
            reply_payload={
                "ok": False,
                "rejected": True,
                "error": check.reason,
                "conflicting_columns": check.conflicting_columns,
                "available_columns": {ds: cols[:30] for ds, cols in input_columns.items()},
            },
            event_retry_status="abort_rejected",
        )

    # 3. 未知工具名拦截
    if t_name != "exec_python":
        err_u = f"不支持的工具 `{t_name}`，仅允许调用 `exec_python` 或 `abort_task`"
        return _reject_tool_turn(
            stage="generate",
            fp=f"protocol:unknown_tool:{t_name}",
            err_msg=err_u,
            tool_name=t_name or "unknown",
            reply_payload={"ok": False, "error": err_u},
            event_retry_status="unknown_tool",
        )

    # 4. exec_python：检查非空与重复提交拦截
    code = str(parsed_args.get("code") or "").strip()
    method_note = str(parsed_args.get("method_note") or "").strip()
    if not code:
        err_e = "exec_python 的 code 参数不能为空"
        return _reject_tool_turn(
            stage="code",
            fp="code:empty",
            err_msg=err_e,
            tool_name="exec_python",
            reply_payload={"ok": False, "error": err_e},
            event_retry_status="empty_code",
        )

    h = code_hash(code)
    if last_code_hash and h == last_code_hash:
        rep_err = "提交的代码与上一次完全相同，未重复执行；请根据错误做实质性修改，若缺数据请调用 abort_task"
        return _reject_tool_turn(
            stage="code",
            fp=REPEAT_CODE_FINGERPRINT,
            err_msg=rep_err,
            tool_name="exec_python",
            reply_payload={"ok": False, "stage": "code", "error": rep_err},
            event_retry_status="repeat_code",
            event_retry_detail="拦截重复代码，回流修改",
            log_extra={"code": code, "method_note": method_note},
            streak_reason=f"连续 {fp_streak + 1 if last_fp == REPEAT_CODE_FINGERPRINT else 1} 次重复提交相同代码，已熔断",
            budget_reason=f"达到最大尝试上限 ({attempts + 1}/{budget.max_attempts})，末次重复提交相同代码",
        )

    _emit_event(deps, "generate", "ok", clock() - t0, f"生成脚本 ({len(code)} 字)")
    return {
        "messages": messages,
        "no_tool_streak": 0,
        "last_code_hash": h,
        "pending_code": code,
        "pending_note": method_note,
        "pending_tool_call_id": tc_id,
        "pending_extra_tool_ids": extras,
        "usage": usage,
        "next_step": "execute",
    }


def _node_execute(state: _CodeAgentState) -> dict[str, Any]:
    deps = _get_deps()
    clock = _get_clock(deps)
    t0 = clock()
    budget = state["budget"]
    deadline = float(state["deadline"])
    attempts = int(state.get("attempts") or 0)
    last_fp = str(state.get("last_fp") or "")
    fp_streak = int(state.get("fp_streak") or 0)
    messages = list(state.get("messages") or [])
    attempt_log = list(state.get("attempt_log") or [])
    code = str(state.get("pending_code") or "")
    method_note = str(state.get("pending_note") or "")
    tc_id = str(state.get("pending_tool_call_id") or "")
    extras = list(state.get("pending_extra_tool_ids") or [])

    remaining = deadline - clock()
    if remaining < budget.min_exec_remaining_s:
        reason = f"剩余墙钟时间不足 ({remaining:.2f}s < {budget.min_exec_remaining_s:.1f}s)，未启动沙盒执行"
        _emit_event(deps, "execute", "budget_exceeded", clock() - t0, reason)
        return {
            "status": "budget_exceeded",
            "failure_reason": reason,
            "next_step": "finalize",
        }

    exec_timeout = min(float(budget.exec_timeout_s), remaining)
    backend = _get_backend(deps)
    attempts += 1
    outcome = backend.execute(code, state["raw_inputs"], timeout_s=exec_timeout)

    log_entry: dict[str, Any] = {
        "stage": "execute",
        "ok": outcome.ok,
        "code": code,
        "method_note": method_note,
        "error": outcome.error_message,
        "error_lineno": outcome.error_lineno,
        "stdout": list(outcome.stdout),
        "elapsed_s": outcome.elapsed_s,
    }
    attempt_log.append(log_entry)

    if outcome.ok:
        _emit_event(deps, "execute", "ok", clock() - t0, f"第 {attempts} 次执行成功，进入 validate")
        return {
            "attempts": attempts,
            "last_outcome": outcome,
            "attempt_log": attempt_log,
            "next_step": "validate",
        }

    fp = make_exec_fingerprint(outcome)
    last_fp, fp_streak = update_streak(last_fp, fp_streak, fp)
    log_entry["fingerprint"] = fp
    enriched = enrich_exec_error(
        outcome,
        code=code,
        capabilities=state["capabilities"],
        input_columns=state.get("input_columns") or {},
    )
    enriched_json = json.dumps(enriched, ensure_ascii=False)

    if tc_id:
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tc_id,
                "name": "exec_python",
                "content": enriched_json,
            }
        )
        _append_paired_extras(messages, extras)
    else:
        messages.append(
            {
                "role": "user",
                "content": (
                    "调用方提供的初稿脚本（seed_code）执行失败，请你修复后调用 `exec_python` 重跑。\n"
                    f"初稿脚本：\n```python\n{code[:1500]}\n```\n"
                    f"执行报错：{enriched_json}"
                ),
            }
        )

    if fp_streak >= budget.max_same_error_streak:
        reason = f"同类执行错误连续 {fp_streak} 次熔断: {outcome.error_message[:140]}"
        _emit_event(deps, "execute", "execution_failed", clock() - t0, reason)
        return {
            "messages": messages,
            "attempts": attempts,
            "last_fp": last_fp,
            "fp_streak": fp_streak,
            "last_outcome": outcome,
            "attempt_log": attempt_log,
            "status": "execution_failed",
            "failure_reason": reason,
            "next_step": "finalize",
        }
    if attempts >= budget.max_attempts:
        reason = f"达到最大执行尝试上限 ({attempts}/{budget.max_attempts})，末次错误: {outcome.error_message[:140]}"
        _emit_event(deps, "execute", "budget_exceeded", clock() - t0, reason)
        return {
            "messages": messages,
            "attempts": attempts,
            "last_fp": last_fp,
            "fp_streak": fp_streak,
            "last_outcome": outcome,
            "attempt_log": attempt_log,
            "status": "budget_exceeded",
            "failure_reason": reason,
            "next_step": "finalize",
        }

    _emit_event(deps, "execute", "retry", clock() - t0, f"第 {attempts} 次执行报错 ({fp[:60]})，回流 generate")
    return {
        "messages": messages,
        "attempts": attempts,
        "last_fp": last_fp,
        "fp_streak": fp_streak,
        "last_outcome": outcome,
        "attempt_log": attempt_log,
        "next_step": "generate",
    }


def _node_validate(state: _CodeAgentState) -> dict[str, Any]:
    deps = _get_deps()
    clock = _get_clock(deps)
    t0 = clock()
    task = state["task"]
    budget = state["budget"]
    attempts = int(state.get("attempts") or 0)
    last_fp = str(state.get("last_fp") or "")
    fp_streak = int(state.get("fp_streak") or 0)
    messages = list(state.get("messages") or [])
    attempt_log = list(state.get("attempt_log") or [])
    outcome = state.get("last_outcome")
    code = str(state.get("pending_code") or "")
    method_note = str(state.get("pending_note") or "")
    tc_id = str(state.get("pending_tool_call_id") or "")
    extras = list(state.get("pending_extra_tool_ids") or [])

    raw_result = outcome.result if outcome is not None else None
    val = validate_output(raw_result, task)

    if val.ok:
        if attempt_log:
            attempt_log[-1]["validation"] = "ok"
        _emit_event(deps, "validate", "ok", clock() - t0, f"确定性校验通过（第 {attempts} 次尝试）")
        return {
            "attempt_log": attempt_log,
            "status": "ok",
            "result": raw_result,
            "output_rows": val.output_rows,
            "final_code": code,
            "method_note": method_note,
            "failure_reason": "",
            "next_step": "finalize",
        }

    fp = make_validate_fingerprint(val.issues)
    last_fp, fp_streak = update_streak(last_fp, fp_streak, fp)
    issues_dicts = [i.to_dict() for i in val.issues]
    if attempt_log:
        attempt_log[-1]["stage"] = "validate"
        attempt_log[-1]["ok"] = False
        attempt_log[-1]["fingerprint"] = fp
        attempt_log[-1]["validation_issues"] = issues_dicts

    feedback_obj = {
        "ok": False,
        "stage": "validate",
        "issues": issues_dicts,
        "got_keys": list(raw_result.keys())[:30] if isinstance(raw_result, dict) else [],
        "hint": "请逐条修复上述校验失败字段后重新调用 exec_python；仅 result 变量会被校验。",
    }
    feedback_json = json.dumps(feedback_obj, ensure_ascii=False)
    if tc_id:
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tc_id,
                "name": "exec_python",
                "content": feedback_json,
            }
        )
        _append_paired_extras(messages, extras)
    else:
        messages.append(
            {
                "role": "user",
                "content": (
                    "调用方提供的初稿脚本（seed_code）虽运行成功，但结果未通过输出契约校验，请修复后调用 `exec_python`。\n"
                    f"初稿脚本：\n```python\n{code[:1500]}\n```\n"
                    f"校验失败明细：{feedback_json}"
                ),
            }
        )

    first_msg = val.issues[0].message if val.issues else "输出未满足契约"
    if fp_streak >= budget.max_same_error_streak:
        reason = f"同类输出校验错误连续 {fp_streak} 次熔断: {first_msg[:140]}"
        _emit_event(deps, "validate", "validation_failed", clock() - t0, reason)
        return {
            "messages": messages,
            "last_fp": last_fp,
            "fp_streak": fp_streak,
            "attempt_log": attempt_log,
            "status": "validation_failed",
            "failure_reason": reason,
            "next_step": "finalize",
        }
    if attempts >= budget.max_attempts:
        reason = f"达到最大尝试上限 ({attempts}/{budget.max_attempts})，输出未通过校验: {first_msg[:140]}"
        _emit_event(deps, "validate", "validation_failed", clock() - t0, reason)
        return {
            "messages": messages,
            "last_fp": last_fp,
            "fp_streak": fp_streak,
            "attempt_log": attempt_log,
            "status": "validation_failed",
            "failure_reason": reason,
            "next_step": "finalize",
        }

    _emit_event(deps, "validate", "retry", clock() - t0, f"校验未通过 ({fp[:60]})，回流 generate")
    return {
        "messages": messages,
        "last_fp": last_fp,
        "fp_streak": fp_streak,
        "attempt_log": attempt_log,
        "next_step": "generate",
    }


def _node_finalize(state: _CodeAgentState) -> dict[str, Any]:
    deps = _get_deps()
    clock = _get_clock(deps)
    t0 = clock()
    task = state["task"]
    status: CodeStatus = state.get("status") or "execution_failed"
    attempts = int(state.get("attempts") or 0)
    started_at = float(state.get("started_at") or t0)
    elapsed_s = round(max(0.0, clock() - started_at), 3)
    usage = dict(state.get("usage") or new_usage())
    attempt_log = list(state.get("attempt_log") or [])
    raw_failure = str(state.get("failure_reason") or "")

    trace_path_str: str | None = None
    try:
        tpath = write_codeagent_trace(
            trace_dir=deps.trace_dir,
            write_enabled=deps.write_trace,
            task_id=task.task_id or "calc",
            goal=str(task.goal or ""),
            mode=str(task.mode or "compute"),
            status=status,
            attempts=attempts,
            elapsed_s=elapsed_s,
            usage=usage,
            failure_reason=raw_failure,
            attempt_log=attempt_log,
        )
        if tpath is not None:
            trace_path_str = str(tpath)
    except Exception:  # noqa: BLE001
        trace_path_str = None

    if status == "ok":
        safe_result = sanitize_untrusted_value(state.get("result"), max_chars=20_000, key_max_chars=200)
        safe_rows = (
            sanitize_untrusted_value(state.get("output_rows"), max_chars=20_000, key_max_chars=200)
            if state.get("output_rows") is not None
            else None
        )
        safe_code = app_config.redact_secrets(str(state.get("final_code") or ""))
        safe_note = sanitize_untrusted_text(state.get("method_note") or "", max_chars=500)
        code_result = CodeResult(
            status="ok",
            result=safe_result if isinstance(safe_result, dict) else None,
            output_rows=safe_rows if isinstance(safe_rows, list) else None,
            final_code=safe_code,
            method_note=safe_note,
            missing_fields=[],
            failure_reason="",
            attempts=attempts,
            elapsed_s=elapsed_s,
            usage=usage,
            trace_path=trace_path_str,
        )
    else:
        # 硬隔离约束：任何非 ok 状态绝不携带失败脚本、中间结果或模型思考
        safe_missing = [
            sanitize_untrusted_text(x, max_chars=120)
            for x in (state.get("missing_fields") or [])
            if str(x or "").strip()
        ]
        safe_reason = sanitize_untrusted_text(raw_failure or f"计算未完成 ({status})", max_chars=300)
        code_result = CodeResult(
            status=status,
            result=None,
            output_rows=None,
            final_code="",
            method_note="",
            missing_fields=safe_missing,
            failure_reason=safe_reason,
            attempts=attempts,
            elapsed_s=elapsed_s,
            usage=usage,
            trace_path=trace_path_str,
        )

    _emit_event(deps, "finalize", status, clock() - t0, f"结束 status={status}, attempts={attempts}")
    # 主动清空私有过程数据，减少残留引用
    return {
        "messages": [],
        "attempt_log": [],
        "pending_code": "",
        "pending_note": "",
        "last_outcome": None,
        "code_result": code_result,
    }


def _route_step(state: _CodeAgentState) -> str:
    return str(state.get("next_step") or "finalize")


def _codeagent_span_input(node_name: str, state: _CodeAgentState) -> tuple[str, dict[str, Any]]:
    attempts = int(state.get("attempts") or 0)
    if node_name == "prepare":
        task = state.get("task")
        raw_inputs = getattr(task, "inputs", None) or {}
        in_summary = {
            str(k): (
                len(v.rows)
                if isinstance(v, DatasetRef)
                else (len(v.get("rows") or ()) if isinstance(v, dict) else 0)
            )
            for k, v in (raw_inputs.items() if isinstance(raw_inputs, dict) else ())
        }
        return (
            "codeagent.prepare",
            {
                "task_id": getattr(task, "task_id", ""),
                "mode": getattr(task, "mode", ""),
                "goal": getattr(task, "goal", ""),
                "inputs": in_summary,
                "has_seed_code": bool(str(getattr(task, "seed_code", "") or "").strip()),
            },
        )
    if node_name == "generate":
        return (
            f"codeagent.generate#{attempts + 1}",
            {
                "attempts": attempts,
                "no_tool_streak": int(state.get("no_tool_streak") or 0),
                "last_fp": str(state.get("last_fp") or ""),
                "fp_streak": int(state.get("fp_streak") or 0),
                "messages_count": len(state.get("messages") or ()),
                "usage": dict(state.get("usage") or {}),
            },
        )
    if node_name == "execute":
        return (
            f"codeagent.execute#{attempts + 1}",
            {
                "code": str(state.get("pending_code") or ""),
                "method_note": str(state.get("pending_note") or ""),
                "datasets": {k: len(v) for k, v in (state.get("raw_inputs") or {}).items()},
            },
        )
    if node_name == "validate":
        outcome = state.get("last_outcome")
        raw_res = outcome.result if outcome is not None else None
        task = state.get("task")
        expected = getattr(task, "expected", None)
        return (
            f"codeagent.validate#{attempts}",
            {
                "result_keys": list(raw_res.keys())[:30] if isinstance(raw_res, dict) else None,
                "expected": expected.to_dict() if isinstance(expected, OutputSpec) else expected,
            },
        )
    return (
        "codeagent.finalize",
        {
            "status": state.get("status") or "",
            "attempts": attempts,
            "failure_reason": str(state.get("failure_reason") or ""),
        },
    )


def _codeagent_span_output(
    node_name: str,
    delta: dict[str, Any],
) -> tuple[dict[str, Any], str, str | None]:
    level = "DEFAULT"
    status_msg: str | None = None
    if node_name == "prepare":
        out: dict[str, Any] = {
            "next_step": delta.get("next_step"),
            "status": delta.get("status"),
            "input_columns": delta.get("input_columns"),
            "failure_reason": delta.get("failure_reason"),
        }
        if delta.get("status") == "invalid_input":
            level = "WARNING"
            status_msg = str(delta.get("failure_reason") or "")
        return {k: v for k, v in out.items() if v is not None}, level, status_msg

    if node_name == "generate":
        log_tail = (delta.get("attempt_log") or [])[-1:]
        out = {
            "next_step": delta.get("next_step"),
            "status": delta.get("status"),
            "pending_code": delta.get("pending_code") or None,
            "pending_note": delta.get("pending_note") or None,
            "last_fp": delta.get("last_fp") or None,
            "fp_streak": delta.get("fp_streak"),
            "missing_fields": delta.get("missing_fields"),
            "failure_reason": delta.get("failure_reason"),
            "usage": delta.get("usage"),
        }
        if log_tail and not log_tail[0].get("ok"):
            out["last_attempt"] = {
                k: log_tail[0].get(k)
                for k in ("stage", "fingerprint", "error", "code")
                if log_tail[0].get(k)
            }
            level = "WARNING"
        if delta.get("status") in ("llm_error", "execution_failed", "budget_exceeded"):
            level = "ERROR"
            status_msg = str(delta.get("failure_reason") or "")
        return {k: v for k, v in out.items() if v is not None}, level, status_msg

    if node_name == "execute":
        outcome = delta.get("last_outcome")
        out = {
            "next_step": delta.get("next_step"),
            "attempts": delta.get("attempts"),
            "status": delta.get("status"),
            "last_fp": delta.get("last_fp") or None,
            "fp_streak": delta.get("fp_streak"),
            "failure_reason": delta.get("failure_reason"),
        }
        if isinstance(outcome, ExecOutcome):
            out["exec_ok"] = outcome.ok
            out["backend"] = outcome.backend
            out["elapsed_s"] = outcome.elapsed_s
            if outcome.ok:
                out["result"] = outcome.result
            else:
                out["error_type"] = outcome.error_type
                out["error_message"] = outcome.error_message
                out["error_lineno"] = outcome.error_lineno
                level = "ERROR" if delta.get("next_step") == "finalize" else "WARNING"
                status_msg = outcome.error_message[:300]
            if outcome.stdout:
                out["stdout"] = outcome.stdout
        elif delta.get("status"):
            level = "ERROR"
            status_msg = str(delta.get("failure_reason") or "")
        return {k: v for k, v in out.items() if v is not None}, level, status_msg

    if node_name == "validate":
        log_tail = (delta.get("attempt_log") or [])[-1:]
        issues = log_tail[0].get("validation_issues") if log_tail else None
        out = {
            "next_step": delta.get("next_step"),
            "status": delta.get("status"),
            "last_fp": delta.get("last_fp") or None,
            "issues": issues,
            "failure_reason": delta.get("failure_reason"),
        }
        if delta.get("status") != "ok":
            level = "ERROR" if delta.get("next_step") == "finalize" else "WARNING"
            status_msg = str(delta.get("failure_reason") or (issues[0].get("message") if issues else "")) or None
        return {k: v for k, v in out.items() if v is not None}, level, status_msg

    cr = delta.get("code_result")
    if isinstance(cr, CodeResult):
        out = {
            "status": cr.status,
            "attempts": cr.attempts,
            "elapsed_s": cr.elapsed_s,
            "usage": cr.usage,
            "trace_path": cr.trace_path,
            "failure_reason": cr.failure_reason or None,
            "missing_fields": cr.missing_fields or None,
        }
        if not cr.ok:
            level = "WARNING" if cr.status == "missing_data" else "ERROR"
            status_msg = cr.failure_reason or cr.status
        return {k: v for k, v in out.items() if v is not None}, level, status_msg
    return {}, level, status_msg


def _wrap_codeagent_node(
    node_name: str,
    fn: Callable[[_CodeAgentState], dict[str, Any]],
) -> Callable[[_CodeAgentState], dict[str, Any]]:
    def _traced(state: _CodeAgentState) -> dict[str, Any]:
        if not _lf.is_tracing_active():
            return fn(state)
        span_name, in_slice = _codeagent_span_input(node_name, state)
        obs_type = "tool" if node_name == "execute" else "chain"
        with _lf.span_scope(span_name, input=in_slice, observation_type=obs_type) as sp:
            delta = fn(state)
            out_slice, lvl, st_msg = _codeagent_span_output(node_name, delta)
            sp.update(output=out_slice, level=lvl, status_message=st_msg)
            return delta

    return _traced


def _get_compiled_graph() -> Any:
    """延迟编译不可变、无检查点的私有 StateGraph（线程安全，可并发 invoke）。"""
    global _COMPILED_GRAPH
    if _COMPILED_GRAPH is not None:
        return _COMPILED_GRAPH
    with _GRAPH_LOCK:
        if _COMPILED_GRAPH is not None:
            return _COMPILED_GRAPH
        from langgraph.graph import END, START, StateGraph

        g = StateGraph(_CodeAgentState)
        g.add_node("prepare", _wrap_codeagent_node("prepare", _node_prepare))
        g.add_node("generate", _wrap_codeagent_node("generate", _node_generate))
        g.add_node("execute", _wrap_codeagent_node("execute", _node_execute))
        g.add_node("validate", _wrap_codeagent_node("validate", _node_validate))
        g.add_node("finalize", _wrap_codeagent_node("finalize", _node_finalize))

        g.add_edge(START, "prepare")
        g.add_conditional_edges("prepare", _route_step, ["generate", "execute", "finalize"])
        g.add_conditional_edges("generate", _route_step, ["generate", "execute", "finalize"])
        g.add_conditional_edges("execute", _route_step, ["validate", "generate", "finalize"])
        g.add_conditional_edges("validate", _route_step, ["generate", "finalize"])
        g.add_edge("finalize", END)

        # 硬隔离红线：checkpointer=False 防止未来父图启用检查点时将私有试错状态写入父图存储
        _COMPILED_GRAPH = g.compile(checkpointer=False)
        return _COMPILED_GRAPH


def run_code_task(task: CodeTask, deps: CodeAgentDeps) -> CodeResult:
    """CodeAgent 唯一对外执行入口（绝不向外抛业务异常，严格返回精简 CodeResult）。"""
    clock = _get_clock(deps)
    t0 = clock()
    budget = task.budget or CodeBudget()
    compiled = _get_compiled_graph()

    def _run_body() -> CodeResult:
        try:
            final_state = compiled.invoke(
                {"task": task},
                config={
                    "configurable": {"deps": deps},
                    "recursion_limit": max(10, int(budget.recursion_limit)),
                },
            )
            res = final_state.get("code_result")
            if isinstance(res, CodeResult):
                return res
            return CodeResult(
                status="execution_failed",
                failure_reason="CodeAgent 内部未返回结构化结果",
                elapsed_s=round(max(0.0, clock() - t0), 3),
            )
        except Exception as e:  # noqa: BLE001
            ename = type(e).__name__
            status: CodeStatus = "budget_exceeded" if "Recursion" in ename else "execution_failed"
            return CodeResult(
                status=status,
                failure_reason=sanitize_untrusted_text(f"CodeAgent 异常中止 ({ename}: {e})", max_chars=260),
                elapsed_s=round(max(0.0, clock() - t0), 3),
            )

    if not _lf.is_enabled():
        return _run_body()

    inputs_summary = {
        str(k): (
            len(v.rows)
            if isinstance(v, DatasetRef)
            else (len(v.get("rows") or ()) if isinstance(v, dict) else 0)
        )
        for k, v in (task.inputs.items() if isinstance(task.inputs, dict) else ())
    }
    lf_input = {
        "task_id": task.task_id,
        "mode": task.mode,
        "goal": task.goal,
        "inputs": inputs_summary,
        "expected": task.expected.to_dict() if isinstance(task.expected, OutputSpec) else task.expected,
        "has_seed_code": bool(str(task.seed_code or "").strip()),
    }
    lf_meta = {
        "max_attempts": budget.max_attempts,
        "exec_timeout_s": budget.exec_timeout_s,
        "wall_timeout_s": budget.wall_timeout_s,
    }
    scope_cm = (
        _lf.span_scope("codeagent.run_code_task", input=lf_input, metadata=lf_meta, observation_type="agent")
        if _lf.is_tracing_active()
        else _lf.trace_scope(
            "codeagent.run_code_task",
            input=lf_input,
            metadata=lf_meta,
            tags=["codeagent", f"mode:{task.mode}"],
            observation_type="agent",
        )
    )
    with scope_cm as obs:
        res = _run_body()
        out_payload = {
            "status": res.status,
            "attempts": res.attempts,
            "elapsed_s": res.elapsed_s,
            "usage": res.usage,
            "result": res.result,
            "output_rows_count": len(res.output_rows) if res.output_rows is not None else None,
            "final_code": res.final_code or None,
            "method_note": res.method_note or None,
            "missing_fields": res.missing_fields or None,
            "failure_reason": res.failure_reason or None,
        }
        if isinstance(obs, _lf.SpanHandle):
            lvl = "DEFAULT" if res.ok else ("WARNING" if res.status == "missing_data" else "ERROR")
            obs.update(output=out_payload, level=lvl, status_message=res.failure_reason or None)
        else:
            obs.update(output=out_payload, metadata={"status": res.status, "attempts": res.attempts})
        return res
