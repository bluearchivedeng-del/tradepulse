"""研究引擎共享数据结构、工具摘要与报告落盘辅助。

原单循环基线引擎（`ResearchSession` / `loop`）已在里程碑 3 实盘 V2 A/B 评测（`graph` 5 胜 0 负 1 平）
验收后正式退休，当前统一由 `src/research/graph.py` 的 LangGraph 5 节点研究循环图承接全部问答。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import time
from typing import Any

from .. import config
from ..llm.provider import new_usage

_ROW_COUNT_RE = re.compile(r'"row_count"\s*:\s*(\d+)')
DEFAULT_MAX_TOKENS = 12288
DEFAULT_MAX_TOOL_CALLS = 12


@dataclass
class ResearchTurnResult:
    """单轮交互式研究的结构化结果。"""

    question: str
    answer: str
    ok: bool = True
    error: str = ""
    steps: list[dict[str, Any]] = field(default_factory=list)
    loaded_skills: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=new_usage)
    report_path: str = ""
    finish_reason: str = ""
    recovered_from_truncation: bool = False
    recovered_from_disconnect: bool = False
    elapsed_s: float = 0.0
    engine: str = "graph"
    rounds: int = 1
    evidences: list[dict[str, Any]] = field(default_factory=list)
    critic_history: list[dict[str, Any]] = field(default_factory=list)
    node_traces: list[dict[str, Any]] = field(default_factory=list)
    circuit_breaker: str = ""


def _parse_tool_args(raw_args: Any) -> tuple[dict[str, Any], str]:
    if isinstance(raw_args, dict):
        return raw_args, ""
    if not isinstance(raw_args, str) or not raw_args.strip():
        return {}, ""
    try:
        parsed = json.loads(raw_args)
    except ValueError as e:
        return {}, f"工具参数 JSON 解析失败: {e}"
    if not isinstance(parsed, dict):
        return {}, "工具参数必须为 JSON 对象"
    return parsed, ""


def _summarize_tool_result(
    tool_name: str,
    tool_text: str,
    is_err: bool,
) -> tuple[str, int | None]:
    """从脱敏后的工具返回文本中提炼紧凑可观测摘要与可选行数（兼容截断场景）。"""
    truncated_text = tool_text.endswith("...[truncated]")
    data: dict[str, Any] | None = None
    if not truncated_text:
        try:
            parsed = json.loads(tool_text)
            if isinstance(parsed, dict):
                data = parsed
        except ValueError:
            data = None

    if is_err:
        err_msg = str(data.get("error") or "") if data else tool_text
        err_clean = config.redact_secrets(err_msg).replace("\n", " ").strip()[:120]
        return f"ERROR: {err_clean or '工具返回失败'}", None

    if data is None:
        row_count: int | None = None
        if tool_name == "query_db":
            m = _ROW_COUNT_RE.search(tool_text)
            if m:
                row_count = int(m.group(1))
        suffix = f" ({row_count} 行, 结果已截断)" if row_count is not None else f" (结果已截断, {len(tool_text)} 字符)"
        return f"OK{suffix}", row_count

    if tool_name == "query_db":
        rows = data.get("rows")
        row_count = int(data.get("row_count", len(rows) if isinstance(rows, list) else 0))
        cols = data.get("columns") if isinstance(data.get("columns"), list) else []
        trunc_tag = " (已截断)" if data.get("truncated") else ""
        col_tag = f", 列={','.join(str(c) for c in cols[:6])}" if cols else ""
        return f"{row_count} 行{trunc_tag}{col_tag}", row_count

    if tool_name == "search_skills":
        hits = [
            str(item.get("name") or "")
            for item in (data.get("results") or ())
            if isinstance(item, dict) and item.get("name")
        ]
        return f"命中 {len(hits)} 个" + (f": {', '.join(hits[:5])}" if hits else ""), len(hits)

    if tool_name == "load_skill":
        sk_name = str(data.get("name") or "")
        body_len = len(str(data.get("content") or ""))
        return f"已加载 {sk_name} ({body_len} 字符)", None

    if tool_name == "search_texts":
        counts = data.get("counts") if isinstance(data.get("counts"), dict) else {}
        parts = [f"{k}={v}" for k, v in counts.items()]
        total = sum(int(v or 0) for v in counts.values()) if counts else 0
        return (", ".join(parts) if parts else "0 条"), total

    if tool_name == "get_data_catalog":
        n_tbl = len(data.get("tables") or {})
        n_stale = len(data.get("stale_alerts") or [])
        return f"{n_tbl} 表, 超期告警 {n_stale} 项", n_tbl

    if tool_name == "get_console_snapshot":
        has_sum = "有" if data.get("summary") is not None else "无"
        n_flags = len(data.get("verify_flags") or [])
        n_cl = len(data.get("recent_changelog") or [])
        return f"summary={has_sum}, 校验告警 {n_flags} 条, changelog {n_cl} 天", None

    if tool_name == "run_calc_task":
        res_val = data.get("result")
        steps_n = data.get("attempts")
        steps_tag = f" ({steps_n} 次尝试)" if isinstance(steps_n, int) else ""
        if isinstance(res_val, dict):
            return f"沙盒计算完成{steps_tag}: {len(res_val)} 项指标", len(res_val)
        if isinstance(res_val, list):
            return f"沙盒计算完成{steps_tag}: {len(res_val)} 条结果", len(res_val)
        return f"沙盒计算完成{steps_tag}", None

    return f"OK ({len(tool_text)} 字符)", None


def save_research_report(
    result: ResearchTurnResult,
    *,
    reports_dir: Path | None = None,
) -> Path:
    """将研究问答与完整可观测轨迹脱敏落盘至 scratch/reports/research-YYYYMMDD-HHMMSS.md。"""
    target_dir = reports_dir or config.reports_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    path = target_dir / f"research-{stamp}.md"
    seq = 1
    while path.exists():
        path = target_dir / f"research-{stamp}-{seq}.md"
        seq += 1

    if result.ok:
        rec_tags: list[str] = []
        if result.recovered_from_disconnect:
            rec_tags.append("断流自愈")
        if result.recovered_from_truncation:
            rec_tags.append("截断自愈")
        status_label = f"OK ({'+'.join(rec_tags)})" if rec_tags else "OK"
    else:
        status_label = f"FAILED ({config.redact_secrets(result.error)})"
    finish_s = result.finish_reason or "-"

    lines = [
        f"# tradepulse 贸易研究简报 ({time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())})",
        "",
        f"## 研究问题\n\n{config.redact_secrets(result.question)}",
        "",
        f"## 研究结论\n\n{config.redact_secrets(result.answer) or '(无有效正文)'}",
        "",
        "## 调用轨迹与用量",
        "",
        f"- **运行状态**: {status_label}（`engine={result.engine}`，`finish_reason={finish_s}`）",
        f"- **已动态加载 Skill**: {', '.join(result.loaded_skills) if result.loaded_skills else '(无)'}",
        f"- **工具调用次数**: {len(result.steps)} | **反思轮次**: {result.rounds} | **总耗时**: {result.elapsed_s:.2f}s"
        + (f" | **安全熔断**: `{result.circuit_breaker}`" if result.circuit_breaker else ""),
        (
            f"- **Token 用量**: prompt={result.usage.get('prompt_tokens', 0)}, "
            f"completion={result.usage.get('completion_tokens', 0)}, "
            f"total={result.usage.get('total_tokens', 0)}, calls={result.usage.get('calls', 0)}"
        ),
    ]
    if result.node_traces:
        lines += [
            "",
            "### 节点流转轨迹",
            "",
            "| 轮次 | 节点 | 耗时(s) | Token | 摘要 |",
            "|---|---|---|---|---|",
        ]
        for nt in result.node_traces:
            rnd = nt.get("round", "-")
            node = str(nt.get("node") or "?")
            el_v = nt.get("elapsed_s")
            el_s = f"{float(el_v):.2f}" if isinstance(el_v, (int, float)) else "-"
            u_nt = nt.get("usage") if isinstance(nt.get("usage"), dict) else {}
            tok_s = str(int(u_nt.get("total_tokens") or 0))
            nsum = config.redact_secrets(str(nt.get("summary") or "-")).replace("|", "\\|").replace("\n", " ")[:140]
            lines.append(f"| R{rnd} | `{node}` | {el_s} | {tok_s} | {nsum} |")
    if result.critic_history:
        lines += [
            "",
            "### 审校记录（Critic Audit）",
            "",
            "| 轮次 | 判定 | 确定性规则检出 | 审校结论与反馈 |",
            "|---|---|---|---|",
        ]
        for cr in result.critic_history:
            rnd = cr.get("round", "-")
            verd = str(cr.get("verdict") or "-")
            det_n = len(cr.get("deterministic_issues") or ())
            fb_items = [config.redact_secrets(str(x)) for x in (cr.get("feedback") or ())]
            summ_c = config.redact_secrets(str(cr.get("summary") or ""))
            detail_c = summ_c + (f"；反馈：{' / '.join(fb_items)}" if fb_items else "")
            detail_c = detail_c.replace("|", "\\|").replace("\n", " ")[:220]
            lines.append(f"| R{rnd} | `{verd}` | {det_n} 项 | {detail_c or '-'} |")
    if result.steps:
        lines += [
            "",
            "| # | 步次 | 原子工具 | 耗时(s) | 结果摘要 | 参数摘要 | 状态 |",
            "|---|---|---|---|---|---|---|",
        ]
        for i, st in enumerate(result.steps, 1):
            step_no = st.get("step", "-")
            elapsed_v = st.get("elapsed_s")
            elapsed_s = f"{float(elapsed_v):.2f}" if isinstance(elapsed_v, (int, float)) else "-"
            res_sum = config.redact_secrets(str(st.get("result_summary") or "-"))
            res_sum = res_sum.replace("|", "\\|").replace("\n", " ")[:120]
            arg_s = config.redact_secrets(json.dumps(st.get("arguments") or {}, ensure_ascii=False))
            arg_s = arg_s.replace("|", "\\|").replace("\n", " ")[:120]
            status = "ERROR" if st.get("is_error") else "OK"
            lines.append(
                f"| {i} | {step_no} | `{st.get('tool', '?')}` | {elapsed_s} | {res_sum} | `{arg_s}` | {status} |"
            )

        detail_lines: list[str] = []
        for i, st in enumerate(result.steps, 1):
            tool_name = str(st.get("tool") or "")
            args_dict = st.get("arguments") if isinstance(st.get("arguments"), dict) else {}
            elapsed_v = st.get("elapsed_s")
            elapsed_tag = f"{float(elapsed_v):.2f}s" if isinstance(elapsed_v, (int, float)) else "-"
            res_sum = config.redact_secrets(str(st.get("result_summary") or "-"))
            status = "ERROR" if st.get("is_error") else "OK"
            eid_tag = f"[{st['evidence_id']}] " if st.get("evidence_id") else ""
            if tool_name == "query_db":
                sql = str(args_dict.get("sql") or "").strip()
                detail_lines += [
                    f"#### #{i} {eid_tag}`query_db`（耗时 {elapsed_tag} ｜ {res_sum} ｜ {status}）",
                    "",
                    config.md_code_block(sql or "(空 SQL)", "sql", redact=True),
                    "",
                ]
            elif tool_name == "search_texts":
                q_str = config.redact_secrets(json.dumps(args_dict, ensure_ascii=False))
                detail_lines += [
                    f"#### #{i} {eid_tag}`search_texts`（耗时 {elapsed_tag} ｜ {res_sum} ｜ {status}）",
                    "",
                    f"- 参数：`{q_str}`",
                    "",
                ]
            elif tool_name == "run_calc_task":
                code = str(st.get("final_code") or "").strip()
                purpose = config.redact_secrets(str(args_dict.get("goal") or "").strip())
                note = config.redact_secrets(str(args_dict.get("method_note") or "").strip())
                meta_lines: list[str] = []
                if purpose:
                    meta_lines.append(f"- 目标：{purpose}")
                if note:
                    meta_lines.append(f"- 口径：{note}")
                if meta_lines:
                    meta_lines.append("")
                block_lines = [config.md_code_block(code, "python", redact=True), ""] if code else []
                detail_lines += [
                    f"#### #{i} {eid_tag}`{tool_name}`（耗时 {elapsed_tag} ｜ {res_sum} ｜ {status}）",
                    "",
                    *meta_lines,
                    *block_lines,
                ]
        if detail_lines:
            lines += ["", "### SQL、文本检索与沙盒计算明细", ""] + detail_lines
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def _build_disconnect_recovery_prompt(
    partial_content: str,
    partial_reasoning: str,
    *,
    allow_tools: bool,
) -> str:
    """构造流式断连/超时的单次自愈提示（仅注入脱敏截断后的半成品草稿，不改思考强度）。"""
    safe_content = config.redact_secrets(partial_content).strip()
    safe_reasoning = config.redact_secrets(partial_reasoning).strip()
    if allow_tools:
        base = "上一轮请求因网络超时或流式中断未能完成。"
        if safe_reasoning:
            return (
                f"{base}以下为中断前已产生的部分思考草稿（仅供参考，无需重复推演）：\n\n"
                f"{safe_reasoning[-2000:]}\n\n"
                "请承接上述思路，优先调用只读查数工具获取实证数据后再回答。"
            )
        return f"{base}请重新执行并优先调用只读查数工具查证后再回答。"

    base = "上一轮请求因网络超时或流式中断未能完成（此前已查到的全部工具数据均已完整保留）。"
    if safe_content:
        return (
            f"{base}以下为中断前已生成的部分正文，请直接承接并精简输出完整最终中文研究结论（不再调用工具）：\n\n"
            f"{safe_content[-3000:]}"
        )
    if safe_reasoning:
        return (
            f"{base}以下为中断前你已完成的部分思考草稿，无需从头重复推演，"
            "请直接据此结合上述工具数据，精简输出完整最终中文研究结论（不再调用工具）：\n\n"
            f"{safe_reasoning[-2000:]}"
        )
    return f"{base}请直接基于上述已查证的工具数据，精简输出完整最终中文研究结论（不再调用工具）。"
