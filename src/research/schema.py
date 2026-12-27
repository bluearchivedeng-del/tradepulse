"""LangGraph 研究循环图（Cyclic Research Graph）的数据契约、状态 Reducer 与 JSON 校验器。

上下文隔离策略（对应 5 个核心节点）：
  1. plan_and_route   仅见轻量 Skill 目录元数据、表新鲜度与控制台极端摘要（不含 SKILL.md 正文与原始工具结果）。
  2. gather_evidence  持有按需去重加载的 SKILL.md 正文与当前待查 sub_questions，调用固定只读数据工具产出 EvidenceItem。
  3. synthesize       仅读结构化 evidences 证据池、相关表滞后与校验告警（剥离冗余 SKILL.md SQL 模板与工具噪点）。
  4. critic_audit     前置 0-Token 确定性规则校验 + LLM 审计（仅见问题、草稿、结构化 evidences 与相关告警）。
  5. finalize         确定性组装最终研报、E1/E2... 证据溯源附录及熔断局限性声明。
"""
from __future__ import annotations

import json
import operator
from typing import Annotated, Any, Literal, TypedDict

CriticVerdict = Literal["pass", "revise"]

DEFAULT_MAX_ROUNDS = 2
MAX_ROUNDS_CEILING = 4
DEFAULT_MAX_GATHER_STEPS = 4


class EvidenceItem(TypedDict, total=False):
    """证据池中的单条结构化实证记录（结论须通过 E1/E2... 编号引用）。"""

    id: str
    round: int
    tool: str
    sub_question: str
    query: str
    arguments: dict[str, Any]
    tables: list[str]
    as_of_date: str
    row_count: int | None
    columns: list[str]
    summary: str
    rows_excerpt: str
    is_truncated_profile: bool
    is_error: bool
    elapsed_s: float


class CriticResult(TypedDict, total=False):
    """critic_audit 节点的混合审校结果（确定性硬规则 + LLM Critic）。"""

    round: int
    verdict: CriticVerdict
    feedback: list[str]
    deterministic_issues: list[str]
    llm_issues: list[str]
    checked_rules: list[str]
    summary: str


class NodeTraceItem(TypedDict, total=False):
    """单次节点执行的可观测轨迹条目。"""

    round: int
    node: str
    elapsed_s: float
    summary: str
    usage: dict[str, int]


def merge_evidences(
    left: list[EvidenceItem] | None,
    right: list[EvidenceItem] | None,
) -> list[EvidenceItem]:
    """按证据编号 E1/E2... 去重合并证据池，保留先后顺序。"""
    merged: list[EvidenceItem] = list(left or ())
    idx_by_id = {str(item.get("id") or ""): i for i, item in enumerate(merged) if item.get("id")}
    for item in right or ():
        eid = str(item.get("id") or "")
        if eid and eid in idx_by_id:
            merged[idx_by_id[eid]] = item
        else:
            if eid:
                idx_by_id[eid] = len(merged)
            merged.append(item)
    return merged


def merge_skill_cache(
    left: dict[str, str] | None,
    right: dict[str, str] | None,
) -> dict[str, str]:
    """合并已按需加载的 Skill 正文缓存（跨轮次去重复用）。"""
    out: dict[str, str] = dict(left or {})
    if right:
        out.update(right)
    return out


def merge_dict(
    left: dict[str, Any] | None,
    right: dict[str, Any] | None,
) -> dict[str, Any]:
    """合并轻量键值索引（供 tool_fingerprints / result_fingerprints 使用，满足纯函数 Reducer）。"""
    out: dict[str, Any] = dict(left or {})
    if right:
        out.update(right)
    return out


def merge_table_context(
    left: dict[str, Any] | None,
    right: dict[str, Any] | None,
) -> dict[str, Any]:
    """按子字典合并已预取的表结构、样例行、码表映射与台股标注覆盖状态（跨轮次/跨批次增量补充并折叠重复大码表）。"""
    out: dict[str, Any] = {
        "schemas": {},
        "sample_rows": {},
        "code_maps": {},
    }
    raw_codes: dict[str, Any] = {}
    twse_status: dict[str, Any] | None = None
    for src in (left, right):
        if not isinstance(src, dict):
            continue
        for key in ("schemas", "sample_rows"):
            sub = src.get(key)
            if isinstance(sub, dict):
                out[key].update(sub)
        sub_codes = src.get("code_maps")
        if isinstance(sub_codes, dict):
            raw_codes.update(sub_codes)
        if isinstance(src.get("twse_label_status"), dict) and src["twse_label_status"]:
            twse_status = dict(src["twse_label_status"])

    seen_canon: dict[str, str] = {}
    for tbl, val in raw_codes.items():
        if isinstance(val, dict) and set(val.keys()) == {"same_as"}:
            out["code_maps"][tbl] = val
            continue
        sig = json.dumps(val, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        first_tbl = seen_canon.get(sig)
        if first_tbl and first_tbl != tbl:
            out["code_maps"][tbl] = {"same_as": first_tbl}
        else:
            seen_canon[sig] = tbl
            out["code_maps"][tbl] = val
    if twse_status:
        out["twse_label_status"] = twse_status
    return out


def merge_unique_str_list(
    left: list[str] | None,
    right: list[str] | None,
) -> list[str]:
    """保序去重追加字符串列表（供 loaded_skill_order / all_sub_questions 使用）。"""
    out: list[str] = list(left or ())
    seen = set(out)
    for item in right or ():
        s = str(item or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def merge_usage_totals(
    left: dict[str, int] | None,
    right: dict[str, int] | None,
) -> dict[str, int]:
    """累加跨节点 Token 与调用次数（返回新字典，满足 LangGraph Reducer 纯函数约定）。"""
    out = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "calls": 0,
    }
    cached_total = 0
    for src in (left, right):
        if not src:
            continue
        p = int(src.get("prompt_tokens") or 0)
        c = int(src.get("completion_tokens") or 0)
        t = int(src.get("total_tokens") or 0)
        if t == 0 and (p or c):
            t = p + c
        out["prompt_tokens"] += p
        out["completion_tokens"] += c
        out["total_tokens"] += t
        out["calls"] += int(src.get("calls") or 0)
        cached_total += max(0, int(src.get("cached_tokens") or 0))
    if cached_total > 0:
        out["cached_tokens"] = cached_total
    return out


class ResearchState(TypedDict, total=False):
    """LangGraph 有状态研究循环图的完整状态定义。"""

    # 原始问题与预算配置
    question: str
    round: int
    max_rounds: int
    max_tool_calls: int
    tool_calls_used: int

    # 规划路由与按需去重 Skill 缓存（上下文隔离；plan_thinking 仅原样留档模型真实思考链，无思考则为空串，下游不读取）
    sub_questions: list[str]
    all_sub_questions: Annotated[list[str], merge_unique_str_list]
    plan_thinking: str
    skill_catalog: list[dict[str, Any]]
    loaded_skills: Annotated[dict[str, str], merge_skill_cache]
    loaded_skill_order: Annotated[list[str], merge_unique_str_list]

    # 确定性只读环境元数据（0 Token 预取，跨节点按需裁剪喂入）
    table_freshness: dict[str, str]
    table_freshness_meta: dict[str, dict[str, Any]]
    stale_alerts: list[dict[str, Any]]
    verify_flags: list[dict[str, Any]]
    console_extremes: list[str]
    prefetched_table_context: Annotated[dict[str, Any], merge_table_context]

    # 全生命周期 0-Token 去重索引、沙盒计算数据集与查证交接便签
    tool_fingerprints: Annotated[dict[str, str], merge_dict]
    result_fingerprints: Annotated[dict[str, str], merge_dict]
    seen_text_keys: Annotated[list[str], merge_unique_str_list]
    evidence_datasets: Annotated[dict[str, list[dict[str, Any]]], merge_dict]
    gather_notes: str

    # 结构化证据池与全流程可观测轨迹
    evidences: Annotated[list[EvidenceItem], merge_evidences]
    steps: Annotated[list[dict[str, Any]], operator.add]
    node_traces: Annotated[list[NodeTraceItem], operator.add]

    # 综合起草、混合审校与终稿输出
    draft_answer: str
    critic_verdict: CriticVerdict
    critic_feedback: list[str]
    critic_result: CriticResult
    critic_history: Annotated[list[CriticResult], operator.add]
    circuit_breaker: str
    final_answer: str

    # 执行状态、自愈标记与累计用量
    ok: bool
    error: str
    finish_reason: str
    recovered_from_truncation: bool
    recovered_from_disconnect: bool
    usage: Annotated[dict[str, int], merge_usage_totals]


def validate_research_plan(out: Any, valid_skills: set[str]) -> str:
    """校验 plan_and_route 输出 JSON：返回空串表示合法，否则返回具体错误供自愈重试。

    不要求模型在 JSON 中输出事后 `rationale` 字段；思考模型的真实思考过程由 LLM 层
    从 `reasoning_content` / `reasoning` / `<think>` 自动原样捕获。
    """
    if not isinstance(out, dict):
        return "输出不是 JSON 对象"

    raw_sq = out.get("sub_questions")
    if not isinstance(raw_sq, list) or not raw_sq:
        return "sub_questions 必须为非空字符串列表（1~5 条）"
    if len(raw_sq) > 5:
        return "sub_questions 最多允许 5 条，请合并聚焦"
    for idx, item in enumerate(raw_sq):
        if not isinstance(item, str) or not item.strip():
            return f"sub_questions[{idx}] 必须为非空字符串"

    raw_skills = out.get("selected_skills")
    if raw_skills is None:
        raw_skills = []
    if not isinstance(raw_skills, list) or not all(isinstance(x, str) for x in raw_skills):
        return "selected_skills 必须为字符串列表"
    if len(raw_skills) > 3:
        return "selected_skills 最多选择 3 个（推荐 1~2 个最核心 Skill）"
    if valid_skills:
        unknown = [s for s in raw_skills if s.strip() and s.strip() not in valid_skills]
        if unknown:
            return f"selected_skills 含目录外未知 Skill: {', '.join(unknown)}"

    return ""


def validate_critic_output(out: Any) -> str:
    """校验 critic_audit LLM 输出 JSON：返回空串表示合法，否则返回具体错误供自愈重试。"""
    if not isinstance(out, dict):
        return "输出不是 JSON 对象"

    verdict = str(out.get("verdict") or "").strip().lower()
    if verdict not in ("pass", "revise"):
        return f"verdict 必须为 'pass' 或 'revise'，实得 {out.get('verdict')!r}"

    raw_fb = out.get("feedback")
    if raw_fb is None:
        raw_fb = []
    if not isinstance(raw_fb, list) or not all(isinstance(x, str) for x in raw_fb):
        return "feedback 必须为字符串列表"
    cleaned_fb = [x.strip() for x in raw_fb if x.strip()]
    if verdict == "revise" and not cleaned_fb:
        return "verdict 为 'revise' 时 feedback 须至少包含 1 条可执行补查/修正建议"

    summary = out.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return "缺 summary（须为非空一句话审校结论）"
    return ""
