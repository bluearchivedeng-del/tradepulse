"""通用挂载助手：供任意 LangGraph / Agent 将 CodeAgent 包装为普通 Tool 调用。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .backend import DEFAULT_BACKEND, BackendCapabilities
from .contract import (
    CodeAgentDeps,
    CodeBudget,
    CodeResult,
    CodeStatus,
    CodeTask,
    DatasetRef,
    OutputSpec,
)
from .graph import run_code_task

DatasetResolver = Callable[[list[str]], tuple[dict[str, DatasetRef], list[str]]]


@dataclass
class ToolCallOutcome:
    """handle_calc_tool_call 的统一返回：给模型的精简 tool_reply + 给调用方的 CodeResult。"""

    tool_reply: dict[str, Any]
    code_result: CodeResult | None = None
    resolved_inputs: list[str] = field(default_factory=list)
    error: str = ""


def _hint_for_status(status: CodeStatus, missing_fields: list[str]) -> str:
    if status == "missing_data":
        mf = ", ".join(missing_fields) if missing_fields else "缺失字段"
        return f"输入缺少所需数据（{mf}），请先补查对应数据后再用新数据集调用。"
    if status == "validation_failed":
        return "脚本运行未报错但结果未满足 expected 契约，请检查期望字段名、单位或取值范围后调整重试。"
    if status == "budget_exceeded":
        return "子计算模块已达尝试/Token/时间上限，请拆分任务或缩小计算范围，或在结论中如实说明局限。"
    if status == "llm_error":
        return "子计算模块模型调用临时失败，可稍后重试一次或在结论中说明局限。"
    if status == "invalid_input":
        return "任务输入参数或数据集非法，请核对 inputs 名称与 expected 格式。"
    return "计算脚本反复报错未能收敛，请改用 SQL 聚合、拆小任务，或在结论中如实披露局限。"


def calc_tool_schema(
    capabilities: BackendCapabilities | None = None,
    *,
    tool_name: str = "run_calc_task",
) -> dict[str, Any]:
    """生成 OpenAI 兼容的通用计算工具 Schema（任意图可直接挂入工具列表）。"""
    cap = capabilities or DEFAULT_BACKEND.capabilities()
    if cap.allows_import:
        pkgs = ", ".join(cap.namespaces.get("installed_packages", ())) or "numpy, pandas, scipy, sklearn, statsmodels"
        op_hint = f"完整 Python 与科学计算栈（{pkgs}）及预置贸易统计算子"
        seed_desc = (
            "可选：简单计算的 Python 初稿（一次校验通过即零额外 LLM 往返，失败再自动进入 CodeAgent 修复循环）。"
            "通过 `datasets['E1']`（切勿写 `inputs['E1']`）读取输入，可 import 预装科学计算库，"
            "最终结果 dict 必须赋给 `result`。复杂建模/统计建议留空交给 CodeAgent 编写。"
        )
    else:
        op_hint = ", ".join(
            f for f in cap.functions
            if f in ("pct_change", "ratio", "cagr", "percentile_rank", "quantile", "zscore", "corr", "ols_slope", "mean", "median", "stdev")
        ) or "基础 Python 数值统计"
        seed_desc = (
            "可选：简单计算的 Python 初稿（一次校验通过即零额外 LLM 往返，失败再自动进入 CodeAgent 修复循环）。"
            "若填写须严格遵守：禁止 import，通过 `datasets['E1']`（切勿写 `inputs['E1']`）读取输入，"
            "集合交集用 `.intersection()` 不用 `&`，`zscore(...)` 返回单个 float、`ols_slope(...)` 返回 `{'slope','intercept'}`，"
            "最终结果 dict 必须赋给 `result`。复杂统计建议留空交给 CodeAgent 编写。"
        )
    return {
        "type": "function",
        "function": {
            "name": tool_name,
            "description": (
                "委托独立隔离的 CodeAgent（在无密钥、无网络沙盒中写 Python 并自动校验自愈）完成数值计算或数据变换。"
                "通过 `inputs` 引用已获取的数据集名称实现零手工抄数，内部试错不污染当前上下文，仅返回校验通过的结构化结果、最终脚本与口径说明。"
                f" 当前后端 `{cap.name}` 支持：{op_hint}。"
                "简单计算可附 `seed_code` 初稿走快速通道（一次通过则零额外模型调用）。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {
                        "type": "string",
                        "description": "清晰的计算目标与口径说明（时间窗口、分组维度、同比/环比、单位等）。",
                    },
                    "inputs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "需注入沙盒的数据集标识列表（例如 ['E1', 'E3']），严禁手工抄数。",
                    },
                    "expected": {
                        "type": "object",
                        "description": (
                            "期望输出字段规格，例如 {'fields': [{'name': 'mom_pct', 'type': 'number', 'unit': '%'}]} "
                            "或简写 {'mom_pct': 'number'}。"
                        ),
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["compute", "transform"],
                        "description": "compute 输出汇总指标字典（默认）；transform 输出结构化行表 result['rows'] 供后续链式引用。",
                    },
                    "notes": {
                        "type": "string",
                        "description": "可选：来自领域方法论的单位、滞后或口径提醒。",
                    },
                    "seed_code": {
                        "type": "string",
                        "description": seed_desc,
                    },
                    "output_name": {
                        "type": "string",
                        "description": "可选：transform 模式下输出数据集的语义名称。",
                    },
                },
                "required": ["goal", "inputs"],
            },
        },
    }


def handle_calc_tool_call(
    args: dict[str, Any],
    resolver: DatasetResolver,
    deps: CodeAgentDeps,
    *,
    budget: CodeBudget | None = None,
    task_id: str = "",
) -> ToolCallOutcome:
    """将工具调用参数组装为 CodeTask、解析输入、执行 CodeAgent 并返回结构化 tool_reply。"""
    if not isinstance(args, dict):
        err = "工具参数必须为 JSON 对象"
        return ToolCallOutcome(
            tool_reply={"ok": False, "status": "invalid_input", "failure_reason": err, "hint": _hint_for_status("invalid_input", [])},
            error=err,
        )

    goal = str(args.get("goal") or "").strip()
    raw_inputs = args.get("inputs")
    if isinstance(raw_inputs, str):
        input_names = [x.strip() for x in raw_inputs.split(",") if x.strip()]
    elif isinstance(raw_inputs, list):
        input_names = [str(x).strip() for x in raw_inputs if str(x or "").strip()]
    else:
        input_names = []

    if not goal:
        err = "缺少必填参数 goal"
        return ToolCallOutcome(
            tool_reply={"ok": False, "status": "invalid_input", "failure_reason": err, "hint": _hint_for_status("invalid_input", [])},
            error=err,
        )
    if not input_names:
        err = "缺少必填参数 inputs（须至少指定 1 个数据集标识）"
        return ToolCallOutcome(
            tool_reply={"ok": False, "status": "invalid_input", "failure_reason": err, "hint": _hint_for_status("invalid_input", [])},
            error=err,
        )

    resolved, missing = resolver(input_names)
    if missing:
        err = f"引用的输入数据集不存在或无结构化行: {', '.join(missing)}"
        return ToolCallOutcome(
            tool_reply={
                "ok": False,
                "status": "invalid_input",
                "failure_reason": err,
                "missing_inputs": missing,
                "hint": "请检查数据集编号（仅已成功查出结构化行的数据集可供计算引用）。",
            },
            resolved_inputs=list(resolved.keys()),
            error=err,
        )

    try:
        expected = OutputSpec.from_raw(args.get("expected"))
    except ValueError as e:
        err = f"expected 参数格式非法: {e}"
        return ToolCallOutcome(
            tool_reply={"ok": False, "status": "invalid_input", "failure_reason": err, "hint": _hint_for_status("invalid_input", [])},
            resolved_inputs=list(resolved.keys()),
            error=err,
        )

    eff_budget = budget
    if eff_budget is None and deps.backend is not None:
        cap_fn = getattr(deps.backend, "capabilities", None)
        if callable(cap_fn):
            cap_obj = cap_fn()
            raw_to = (getattr(cap_obj, "limits", None) or {}).get("default_timeout_s")
            if isinstance(raw_to, (int, float)) and raw_to > 0 and float(raw_to) != CodeBudget.exec_timeout_s:
                eff_budget = CodeBudget(exec_timeout_s=float(raw_to))

    mode = str(args.get("mode") or "compute").strip().lower()
    task = CodeTask(
        goal=goal,
        mode=mode,  # type: ignore[arg-type]
        inputs=resolved,
        expected=expected,
        notes=str(args.get("notes") or "").strip(),
        seed_code=str(args.get("seed_code") or "").strip() or None,
        output_name=str(args.get("output_name") or "").strip(),
        budget=eff_budget,
        task_id=task_id,
    )

    res = run_code_task(task, deps)
    if res.ok:
        reply: dict[str, Any] = {
            "ok": True,
            "status": "ok",
            "result": res.result,
            "method_note": res.method_note,
            "attempts": res.attempts,
        }
        if res.output_rows is not None:
            reply["output_row_count"] = len(res.output_rows)
        return ToolCallOutcome(
            tool_reply=reply,
            code_result=res,
            resolved_inputs=list(resolved.keys()),
        )

    fail_reply: dict[str, Any] = {
        "ok": False,
        "status": res.status,
        "failure_reason": res.failure_reason,
        "attempts": res.attempts,
        "hint": _hint_for_status(res.status, res.missing_fields),
    }
    if res.missing_fields:
        fail_reply["missing_fields"] = res.missing_fields
    return ToolCallOutcome(
        tool_reply=fail_reply,
        code_result=res,
        resolved_inputs=list(resolved.keys()),
        error=res.failure_reason,
    )
