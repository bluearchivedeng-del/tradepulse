"""研究图 ↔ 独立 CodeAgent 薄适配层（接法 A：挂成 gather 的普通工具 run_calc_task）。

核心边界：
  - ResearchState 零新增字段：失败签名、失败披露与委托计数全部复用现有 `tool_fingerprints`；
    `transform` 输出数据集复用现有 `evidence_datasets`。
  - 仅在 CodeAgent 返回 `status == "ok"` 时生成 1 条 EvidenceItem；失败绝不生成 E#，
    不向 ResearchState 或 gather 的 messages 泄露任何失败脚本。
  - 失败签名按 `(mode, sorted(inputs), expected)` 哈希（不含自由文本 goal），阻断主循环换措辞死磕。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

from .. import config
from ..codeagent import (
    AstSubprocessBackend,
    CodeAgentDeps,
    CodeBudget,
    CodeResult,
    DatasetRef,
    OutputSpec,
    SandboxBackend,
    calc_tool_schema,
    handle_calc_tool_call,
    resolve_default_backend,
)
from ..codeagent.fingerprint import code_hash
from ..llm.provider import new_usage
from . import safe_calc
from .schema import EvidenceItem

CALC_TOOL_NAME = "run_calc_task"
DEFAULT_MAX_CALC_TASKS = 4
DEFAULT_SYNTH_MAX_CALC_CALLS = 2
DEFAULT_CRITIC_MAX_CALC_CALLS = 1
DEFAULT_INPUTS_FAILURE_COOLDOWN = 2
_FP_PREFIX = f"{CALC_TOOL_NAME}:"
CRITIC_FP_PREFIX = "critic_calc:"
_INPUTS_FAIL_PREFIX = "calc_inputs_fail:"
_FAILED_PREFIX = "failed:"
_CACHEABLE_FAILURES = frozenset({
    "missing_data",
    "validation_failed",
    "execution_failed",
    "budget_exceeded",
})
_COOLDOWN_FAILURE_STATUSES = frozenset({
    "execution_failed",
    "budget_exceeded",
})
_EXCERPT_MAX_CHARS = 9_000


@dataclass
class ResearchCalcOutcome:
    """单次 run_calc_task 适配执行后的统一收口结构。"""

    ok: bool
    tool_reply: dict[str, Any]
    evidence: EvidenceItem | None = None
    new_dataset_rows: list[dict[str, Any]] | None = None
    usage: dict[str, int] = field(default_factory=new_usage)
    invoked_codeagent: bool = False
    fp_key: str = ""
    fp_value: str = ""
    extra_fps: dict[str, str] = field(default_factory=dict)
    step_summary: str = ""
    final_code: str = ""
    attempts: int = 0
    elapsed_s: float = 0.0
    is_error: bool = False
    code_result: CodeResult | None = None


def adapt_calc_backend(
    calc_backend: SandboxBackend | safe_calc.CalcBackend | None,
) -> SandboxBackend:
    """兼容新版 SandboxBackend 与旧版 safe_calc.CalcBackend；未传入时按 TPA_CALC_BACKEND 解析默认后端。"""
    if calc_backend is None:
        return resolve_default_backend()
    if isinstance(calc_backend, SandboxBackend):
        return calc_backend
    return AstSubprocessBackend(inner_backend=calc_backend)


def research_calc_tool_schema(backend: SandboxBackend) -> dict[str, Any]:
    """按当前沙盒后端能力动态生成研究图内部的 run_calc_task 工具 Schema。"""
    return calc_tool_schema(backend.capabilities(), tool_name=CALC_TOOL_NAME)


def _normalize_inputs(parsed_args: dict[str, Any]) -> list[str]:
    raw_inputs = parsed_args.get("inputs")
    if isinstance(raw_inputs, str):
        return sorted({x.strip() for x in raw_inputs.split(",") if x.strip()})
    if isinstance(raw_inputs, list):
        return sorted({str(x).strip() for x in raw_inputs if str(x or "").strip()})
    return []


def calc_inputs_fail_key(parsed_args: dict[str, Any]) -> str:
    """按排序后的 inputs 集合构造失败冷却键（复用 tool_fingerprints，ResearchState 零新增字段）。"""
    inputs = _normalize_inputs(parsed_args)
    if not inputs:
        return ""
    joined = ",".join(inputs)
    if len(joined) <= 64:
        return f"{_INPUTS_FAIL_PREFIX}{joined}"
    digest = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]
    return f"{_INPUTS_FAIL_PREFIX}sha:{digest}"


def get_inputs_failure_count(
    parsed_args: dict[str, Any],
    tool_fps: dict[str, str],
) -> tuple[str, int, str]:
    """返回 (inputs_fail_key, 累计结构性失败次数, 最近失败详情)。"""
    key = calc_inputs_fail_key(parsed_args)
    if not key:
        return "", 0, ""
    raw = str(tool_fps.get(key) or "").strip()
    if not raw:
        return key, 0, ""
    parts = raw.split(":", 1)
    try:
        cnt = max(0, int(parts[0]))
    except ValueError:
        cnt = 0
    detail = parts[1].strip() if len(parts) > 1 else ""
    return key, cnt, detail


def calc_request_fingerprint(
    parsed_args: dict[str, Any],
    *,
    prefix: str = _FP_PREFIX,
) -> str:
    """按 (mode, 排序后的 inputs, expected 规格) 生成防死磕签名（不含自由文本 goal）。

    当 expected 未声明任何字段且附带 seed_code 时，纳入 seed_code 哈希以区分同数据集上的不同临时脚本。
    """
    mode = str(parsed_args.get("mode") or "compute").strip().lower()
    inputs = _normalize_inputs(parsed_args)

    expected_canon: dict[str, Any]
    try:
        spec = OutputSpec.from_raw(parsed_args.get("expected"))
        expected_canon = spec.to_dict()
    except ValueError:
        expected_canon = {"raw": str(parsed_args.get("expected") or "")}

    sig_obj: dict[str, Any] = {
        "mode": mode,
        "inputs": inputs,
        "expected": expected_canon,
    }
    if not expected_canon.get("fields"):
        seed = str(parsed_args.get("seed_code") or "").strip()
        if seed:
            sig_obj["seed_hash"] = code_hash(seed)
        else:
            # 无 expected 也无 seed_code 时，退回到规整后的 goal 前 120 字避免误合并不相关计算
            sig_obj["goal_norm"] = " ".join(str(parsed_args.get("goal") or "").strip().lower().split())[:120]

    encoded = json.dumps(sig_obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{prefix}{hashlib.sha256(encoded.encode('utf-8')).hexdigest()[:16]}"


def lookup_calc_dedup(
    parsed_args: dict[str, Any],
    tool_fps: dict[str, str],
    *,
    prefix: str = _FP_PREFIX,
) -> tuple[str, str]:
    """返回 (fp_key, existing_ref)；未命中时 existing_ref 为空串。"""
    fp = calc_request_fingerprint(parsed_args, prefix=prefix)
    return fp, str(tool_fps.get(fp) or "")


def build_calc_dedup_reply(existing_ref: str) -> dict[str, Any]:
    """区分「历史成功 E# 复用」与「历史失败签名防死磕」两种短回复。"""
    if existing_ref.startswith(_FAILED_PREFIX):
        body = existing_ref[len(_FAILED_PREFIX):]
        parts = body.split(":", 1)
        prev_status = parts[0] if parts else "failed"
        prev_reason = parts[1] if len(parts) > 1 else ""
        return {
            "ok": False,
            "deduplicated": True,
            "previous_status": prev_status,
            "previous_failure": prev_reason,
            "note": (
                "相同输入数据集与输出规格的计算任务此前已失败，已拦截重复调用（未扣工具配额）。"
                "请先用 query_db 补查缺失数据（换用新 inputs）、调整 expected 规格，或在结论中如实披露局限。"
            ),
        }
    return {
        "ok": True,
        "deduplicated": True,
        "ref": existing_ref,
        "note": f"相同规格的计算任务已完成（见 {existing_ref}），请直接复用该证据编号，无需重复计算。",
    }


def count_calc_tasks(tool_fps: dict[str, str], *, prefix: str = _FP_PREFIX) -> int:
    """从现有 tool_fingerprints 统计已执行过的独立计算任务数（ResearchState 零新增字段）。"""
    return sum(1 for k in tool_fps if str(k).startswith(prefix))


def extract_calc_failures(tool_fps: dict[str, str]) -> list[str]:
    """从现有 tool_fingerprints 提取未完成的计算任务一行摘要，供 Critic 与 finalize 披露。"""
    out: list[str] = []
    seen: set[str] = set()
    for k, v in tool_fps.items():
        if not str(k).startswith(_FP_PREFIX):
            continue
        vs = str(v or "")
        if not vs.startswith(_FAILED_PREFIX):
            continue
        body = vs[len(_FAILED_PREFIX):]
        parts = body.split(":", 1)
        st = parts[0].strip() if parts else "failed"
        reason = parts[1].strip() if len(parts) > 1 else "计算未完成"
        line = config.redact_secrets(f"[{st}] {reason}")[:180]
        if line not in seen:
            seen.add(line)
            out.append(line)
    return out


def execute_research_calc_task(
    *,
    parsed_args: dict[str, Any],
    round_no: int,
    next_eid: str,
    evidence_datasets: dict[str, list[dict[str, Any]]],
    existing_evidences: list[EvidenceItem],
    tool_fps: dict[str, str],
    deps: CodeAgentDeps,
    max_calc_tasks: int = DEFAULT_MAX_CALC_TASKS,
    max_inputs_failures: int = DEFAULT_INPUTS_FAILURE_COOLDOWN,
    calc_budget: CodeBudget | None = None,
    task_id: str = "",
    create_evidence: bool = True,
    fp_prefix: str = _FP_PREFIX,
) -> ResearchCalcOutcome:
    """在任意研究图节点工具分发处执行一次 run_calc_task，严格隔离失败过程与 ResearchState。

    create_evidence=True（gather / synthesize）：成功时生成 1 条 EvidenceItem 并支持 transform 链式注册；
    create_evidence=False（critic_audit 独立验算）：仅回传精简核验结果，不新增 E#、不污染证据池。
    """
    t0 = time.monotonic()
    fp_key = calc_request_fingerprint(parsed_args, prefix=fp_prefix)

    # 同数据集跨节点/跨轮结构性失败冷却护栏（防 gather/synthesize/critic 接力死磕超出沙盒能力的重计算）
    inputs_fail_key, inputs_fail_cnt, last_fail_detail = get_inputs_failure_count(parsed_args, tool_fps)
    if inputs_fail_key and inputs_fail_cnt >= max(1, int(max_inputs_failures)):
        err_msg = (
            f"数据集 {', '.join(_normalize_inputs(parsed_args))} 的计算任务此前已连续失败 {inputs_fail_cnt} 次"
            f"（最近: {config.redact_secrets(last_fail_detail)[:100]}），已触发同数据集失败冷却拦截，不再重复启动 CodeAgent"
        )
        return ResearchCalcOutcome(
            ok=False,
            is_error=True,
            invoked_codeagent=False,
            tool_reply={
                "ok": False,
                "status": "budget_exceeded",
                "cooldown_blocked": True,
                "failure_reason": err_msg,
                "hint": (
                    "同批输入数据集上的复杂计算已多次触及当前沙盒能力或执行上限，请停止换字段/换节点重试；"
                    "改用 SQL 聚合、先用 query_db 缩小样本，或在结论中如实披露计算局限。"
                ),
            },
            step_summary=f"冷却拦截: {err_msg[:110]}",
            elapsed_s=round(time.monotonic() - t0, 3),
        )

    # 独立的单次研究计算委托次数上限保护
    if count_calc_tasks(tool_fps, prefix=fp_prefix) >= max(1, int(max_calc_tasks)):
        err_msg = f"已达本轮研究计算任务委托上限 ({max_calc_tasks} 次)，不再启动 CodeAgent"
        return ResearchCalcOutcome(
            ok=False,
            is_error=True,
            tool_reply={
                "ok": False,
                "status": "budget_exceeded",
                "failure_reason": err_msg,
                "hint": "请直接复用已有计算证据、改用 SQL 聚合，或在结论中如实披露局限。",
            },
            step_summary=f"拦截: {err_msg}",
            elapsed_s=round(time.monotonic() - t0, 3),
        )

    ev_by_id = {str(e.get("id") or ""): e for e in existing_evidences if e.get("id")}

    def _resolver(names: list[str]) -> tuple[dict[str, DatasetRef], list[str]]:
        resolved: dict[str, DatasetRef] = {}
        missing: list[str] = []
        for name in names:
            rows = evidence_datasets.get(name)
            if not isinstance(rows, list) or len(rows) == 0:
                missing.append(name)
                continue
            ref_ev = ev_by_id.get(name)
            prov_parts: list[str] = []
            if ref_ev:
                tbls = ", ".join(ref_ev.get("tables") or ())
                if tbls:
                    prov_parts.append(f"tables={tbls}")
                if ref_ev.get("as_of_date"):
                    prov_parts.append(f"as_of={ref_ev['as_of_date']}")
            resolved[name] = DatasetRef(rows=rows, provenance="; ".join(prov_parts))
        return resolved, missing

    outcome = handle_calc_tool_call(
        parsed_args,
        _resolver,
        deps,
        budget=calc_budget,
        task_id=task_id or f"r{round_no}_{next_eid}",
    )
    elapsed = round(time.monotonic() - t0, 3)
    cr = outcome.code_result

    # 适配层前置参数/数据集拦截（未唤醒 CodeAgent）
    if cr is None:
        return ResearchCalcOutcome(
            ok=False,
            is_error=True,
            invoked_codeagent=False,
            tool_reply=outcome.tool_reply,
            step_summary=f"参数拦截: {config.redact_secrets(outcome.error)[:100]}",
            elapsed_s=elapsed,
        )

    # CodeAgent 执行失败：绝不生成 E#、绝不回传失败脚本，仅记失败指纹与同数据集失败冷却计数防死磕
    if not cr.ok:
        fp_val = ""
        extra_fps: dict[str, str] = {}
        short_reason = config.redact_secrets(cr.failure_reason).replace("\n", " ").strip()[:120]
        if cr.status in _CACHEABLE_FAILURES:
            fp_val = f"{_FAILED_PREFIX}{cr.status}:{short_reason or '计算未完成'}"
        if cr.status in _COOLDOWN_FAILURE_STATUSES and inputs_fail_key:
            extra_fps[inputs_fail_key] = f"{inputs_fail_cnt + 1}:{cr.status}:{short_reason or '计算未完成'}"
        summary = config.redact_secrets(
            f"CodeAgent 未完成 [{cr.status}] ({cr.attempts} 次执行): {cr.failure_reason}"
        )[:140]
        return ResearchCalcOutcome(
            ok=False,
            is_error=True,
            invoked_codeagent=True,
            tool_reply=outcome.tool_reply,
            evidence=None,
            new_dataset_rows=None,
            usage=dict(cr.usage),
            fp_key=fp_key,
            fp_value=fp_val,
            extra_fps=extra_fps,
            step_summary=summary,
            final_code="",
            attempts=cr.attempts,
            elapsed_s=elapsed,
            code_result=cr,
        )

    # CodeAgent 校验通过
    result_dict = cr.result if isinstance(cr.result, dict) else {}
    goal_s = config.redact_secrets(str(parsed_args.get("goal") or "").strip())[:300]
    safe_final_code = config.redact_secrets(cr.final_code)

    if not create_evidence:
        verify_summary = config.redact_secrets(
            f"CodeAgent 独立核验完成 ({cr.attempts} 次尝试, {len(result_dict)} 项指标): {cr.method_note or goal_s}"
        )[:180]
        return ResearchCalcOutcome(
            ok=True,
            is_error=False,
            invoked_codeagent=True,
            tool_reply=dict(outcome.tool_reply),
            evidence=None,
            new_dataset_rows=None,
            usage=dict(cr.usage),
            fp_key=fp_key,
            fp_value="verified:ok",
            step_summary=verify_summary,
            final_code=safe_final_code,
            attempts=cr.attempts,
            elapsed_s=elapsed,
            code_result=cr,
        )

    # create_evidence=True：生成且仅生成 1 条精炼 EvidenceItem
    inherited_tables: list[str] = []
    inherited_dates: list[str] = []
    ref_eids = list(outcome.resolved_inputs)
    for ref in ref_eids:
        ref_ev = ev_by_id.get(ref)
        if not ref_ev:
            continue
        for t in ref_ev.get("tables") or ():
            if t not in inherited_tables:
                inherited_tables.append(t)
        if ref_ev.get("as_of_date"):
            inherited_dates.append(str(ref_ev["as_of_date"]))

    as_of = max(inherited_dates) if inherited_dates else ""
    columns = [str(k) for k in result_dict.keys()]
    row_count = len(cr.output_rows) if cr.output_rows is not None else len(result_dict)

    calc_excerpt_obj: dict[str, Any] = {"result": result_dict}
    if cr.method_note:
        calc_excerpt_obj["method_note"] = cr.method_note
    if ref_eids:
        calc_excerpt_obj["referenced_evidences"] = ref_eids
    if cr.output_rows is not None:
        calc_excerpt_obj["output_row_count"] = len(cr.output_rows)

    compact_excerpt = config.redact_secrets(json.dumps(calc_excerpt_obj, ensure_ascii=False))
    if len(compact_excerpt) > _EXCERPT_MAX_CHARS:
        compact_excerpt = compact_excerpt[:_EXCERPT_MAX_CHARS] + "...[truncated]"

    safe_args = {
        "goal": goal_s,
        "mode": str(parsed_args.get("mode") or "compute").strip().lower(),
        "inputs": ref_eids,
    }
    if cr.method_note:
        safe_args["method_note"] = cr.method_note

    if cr.output_rows is not None:
        ev_summary = f"CodeAgent 变换完成 ({cr.attempts} 次尝试, {len(cr.output_rows)} 行): {cr.method_note or goal_s}"
    else:
        ev_summary = f"CodeAgent 计算完成 ({cr.attempts} 次尝试, {len(result_dict)} 项指标): {cr.method_note or goal_s}"
    ev_summary = config.redact_secrets(ev_summary)[:180]

    ev = EvidenceItem(
        id=next_eid,
        round=round_no,
        tool=CALC_TOOL_NAME,
        query=safe_final_code,
        arguments=safe_args,
        tables=inherited_tables,
        as_of_date=as_of,
        row_count=row_count,
        columns=columns,
        summary=ev_summary,
        rows_excerpt=compact_excerpt,
        is_truncated_profile=False,
        is_error=False,
        elapsed_s=elapsed,
    )

    reply_with_eid = dict(outcome.tool_reply)
    reply_with_eid["evidence_id"] = next_eid
    reply_with_eid["as_of_date"] = as_of
    if cr.output_rows is not None:
        reply_with_eid["dataset_registered_as"] = next_eid

    return ResearchCalcOutcome(
        ok=True,
        is_error=False,
        invoked_codeagent=True,
        tool_reply=reply_with_eid,
        evidence=ev,
        new_dataset_rows=cr.output_rows,
        usage=dict(cr.usage),
        fp_key=fp_key,
        fp_value=next_eid,
        step_summary=ev_summary,
        final_code=safe_final_code,
        attempts=cr.attempts,
        elapsed_s=elapsed,
        code_result=cr,
    )


def build_calc_step_record(
    *,
    step_label: str,
    round_no: int,
    node_name: str,
    calc_out: ResearchCalcOutcome,
    parsed_args: dict[str, Any],
    reply_chars: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """构造脱敏后的 step 轨迹记录（严格不含失败脚本），并返回 (step_rec, safe_args)。"""
    if calc_out.ok:
        if calc_out.evidence is not None:
            safe_args = dict(calc_out.evidence.get("arguments") or {})
            eid = str(calc_out.evidence.get("id") or "")
            row_cnt = calc_out.evidence.get("row_count")
        else:
            safe_args = {
                "goal": config.redact_secrets(str(parsed_args.get("goal") or "").strip())[:160],
                "inputs": list(parsed_args.get("inputs") or [])
                if isinstance(parsed_args.get("inputs"), list)
                else [],
            }
            eid = ""
            row_cnt = None
        rec: dict[str, Any] = {
            "step": step_label,
            "round": round_no,
            "node": node_name,
            "evidence_id": eid,
            "tool": CALC_TOOL_NAME,
            "arguments": safe_args,
            "final_code": calc_out.final_code,
            "is_error": False,
            "elapsed_s": calc_out.elapsed_s,
            "result_chars": reply_chars,
            "result_summary": calc_out.step_summary,
        }
        if row_cnt is not None:
            rec["row_count"] = row_cnt
        return rec, safe_args

    safe_fail_args = {
        "goal": config.redact_secrets(str(parsed_args.get("goal") or "").strip())[:160],
        "inputs": list(parsed_args.get("inputs") or [])
        if isinstance(parsed_args.get("inputs"), list)
        else [],
    }
    return {
        "step": step_label,
        "round": round_no,
        "node": node_name,
        "evidence_id": "",
        "tool": CALC_TOOL_NAME,
        "arguments": safe_fail_args,
        "is_error": True,
        "elapsed_s": calc_out.elapsed_s,
        "result_chars": reply_chars,
        "result_summary": calc_out.step_summary,
    }, safe_fail_args
