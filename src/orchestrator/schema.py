"""LangGraph 技能编排的数据契约、状态定义、跨 Skill Hook 插槽与规划 JSON 校验。"""
from __future__ import annotations

from dataclasses import dataclass
import operator
from typing import Annotated, Any, Callable, Literal, TypedDict

# only = --only 定向模式（手工调试：仅执行指定采集器，跳过规划器与护栏）
PlannerMode = Literal["llm", "deterministic", "llm_fallback", "only"]


class SkillMenuItem(TypedDict):
    """喂给规划模型与确定性护栏的单条 Skill 菜单项。"""

    module: str
    skill_dir: str
    description: str
    host_group: str
    cadence: str
    release_hint: str
    latest_by_table: dict[str, str]
    table_ages: dict[str, str]
    age_days: int | None
    max_age_days: int
    overdue: bool
    failed_recently: bool
    pending_extract: int
    extract_source: str


class SkipEntry(TypedDict):
    module: str
    reason: str


class PlanDecision(TypedDict):
    selected: list[str]
    skipped: list[SkipEntry]
    guardrail_added: list[SkipEntry]
    extract_only: list[str]
    planner_mode: PlannerMode
    summary: str


class SkillRunResult(TypedDict, total=False):
    module: str
    host_group: str
    ok: bool
    exit_code: int
    duration_s: float
    started_at: str
    ended_at: str
    t_start_s: float
    t_end_s: float
    tail: str
    silent_failure: str | None
    used_proxy: bool
    extract_source: str
    extract_ran: bool
    extract_ok: bool
    extract_summary: str
    extract_duration_s: float
    extract_updates: int
    extract_needs_review: int
    extract_items: list[dict[str, Any]]
    extract_only: bool


class HookResult(TypedDict, total=False):
    name: str
    requires: list[str]
    ran: bool
    ok: bool
    summary: str
    detail: str
    error: str
    started_at: str
    ended_at: str
    duration_s: float
    early_triggered: bool


@dataclass(frozen=True)
class PostHook:
    """通用跨 Skill 联动插槽。

    当 ``requires`` 内全部 skill 均在本轮执行完成（且在 ``require_all_ok=True`` 时全部成功），
    编排器自动调用 ``handler(results_by_module, context)``，便于后续按需挂载任意 LLM 交叉分析节点。
    """

    name: str
    requires: tuple[str, ...]
    description: str
    handler: Callable[[dict[str, SkillRunResult], dict[str, Any]], HookResult]
    require_all_ok: bool = True


class OrchestratorState(TypedDict, total=False):
    run_id: str                                                 # 单次运行 ID（关联局部汇聚协调器）
    today: str                                                  # YYYY-MM-DD（可注入便于单测与 --date 预演）
    weekday: str                                                # Monday .. Sunday
    dry_run: bool
    use_llm_plan: bool
    run_extract: bool
    run_brief: bool
    only_modules: list[str]                                     # --only 定向白名单（非空时跳过规划器与护栏）
    menu: list[SkillMenuItem]
    wasde_dates: list[str]
    steo_dates: list[str]                                        # STEO 发布日历（EIA 节律与护栏）
    plan: PlanDecision
    lane_results: Annotated[list[SkillRunResult], operator.add]
    hook_results: Annotated[list[HookResult], operator.add]
    failures: list[dict[str, Any]]
    stale_tables: list[dict[str, Any]]
    usage: dict[str, int]
    report: str
    report_path: str
    errors_path: str
    trace_report: str
    trace_path: str


def validate_plan_output(out: Any, valid_modules: set[str]) -> str:
    """校验模型输出的选单 JSON：返回空串表示合法，否则返回具体错误供自愈重试。"""
    if not isinstance(out, dict):
        return "输出不是 JSON 对象"

    raw_selected = out.get("selected")
    if not isinstance(raw_selected, list) or not all(isinstance(x, str) for x in raw_selected):
        return "selected 必须为字符串列表"

    raw_skipped = out.get("skipped")
    if not isinstance(raw_skipped, list):
        return "skipped 必须为列表"

    summary = out.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return "缺 summary（须为非空一句话摘要）"

    seen_selected: set[str] = set()
    for mod in raw_selected:
        if mod not in valid_modules:
            return f"selected 含未知模块: {mod!r}"
        if mod in seen_selected:
            return f"selected 含重复模块: {mod!r}"
        seen_selected.add(mod)

    seen_skipped: set[str] = set()
    for item in raw_skipped:
        if not isinstance(item, dict):
            return "skipped 项必须为对象 {module, reason}"
        mod = item.get("module")
        reason = item.get("reason")
        if not isinstance(mod, str) or mod not in valid_modules:
            return f"skipped 含未知模块: {mod!r}"
        if not isinstance(reason, str) or not reason.strip():
            return f"skipped.{mod} 缺非空 reason"
        if mod in seen_skipped:
            return f"skipped 含重复模块: {mod!r}"
        if mod in seen_selected:
            return f"模块 {mod!r} 同时出现在 selected 与 skipped"
        seen_skipped.add(mod)

    missing = sorted(valid_modules - (seen_selected | seen_skipped))
    if missing:
        return f"菜单遗漏未决模块(须明确归入 selected 或 skipped): {','.join(missing)}"
    return ""
