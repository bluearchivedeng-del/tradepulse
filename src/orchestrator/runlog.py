"""编排运行全过程内存缓冲、固定顺序串行留档与摘要报告渲染器。

设计目标：
  1. 并发期间零交替写入：各并发通道、即时提取与早触发 Hook 同步写入线程安全内存缓存；
  2. 固定顺序串行落盘：收口按固定 HOST_GROUPS 序与 Hook 注册序一次性串行渲染完整留档
     （scratch/reports/orchestrate-trace-YYYYMMDD-HHMMSS.md）与简洁日报摘要
     （scratch/reports/orchestrate-YYYYMMDD.md）；
  3. 完整留痕与全量脱敏：完整保留主 Agent 输入菜单、原始 JSON 决策、护栏拉回、耗时/字符/
     Token 吞吐、并发时间线与逐篇提取明细，全程经 config.redact_secrets 脱敏。
"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
import threading
import time
from typing import Any

from .. import config
from ..registry import HOST_GROUPS
from .schema import HookResult, OrchestratorState, PlanDecision, SkillMenuItem, SkillRunResult


def _fenced(text: str, lang: str = "") -> str:
    safe = config.redact_secrets(text or "")
    fence = config.md_fence(safe)
    body = safe if safe.endswith("\n") else safe + "\n"
    return f"{fence}{lang}\n{body}{fence}"


def utc_hms(ts: float | None = None) -> str:
    return time.strftime("%H:%M:%S UTC", time.gmtime(ts if ts is not None else time.time()))


def _utc_full(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(ts if ts is not None else time.time()))


def _usage_line(u: dict[str, int] | None) -> str:
    u = u or {}
    if not u.get("calls"):
        return "0 token（确定性规划）"
    return (
        f"prompt {u.get('prompt_tokens', 0)} / completion {u.get('completion_tokens', 0)}"
        f" / total {u.get('total_tokens', 0)} (api {u.get('calls', 0)} 次)"
    )


def canonical_lane_order(results: list[SkillRunResult]) -> list[SkillRunResult]:
    """将并发回传的 lane_results 排为固定顺序：先按 HOST_GROUPS/模块序，再按 extract_only 字典序。"""
    mod_rank = {m: i for i, m in enumerate(m for grp in HOST_GROUPS.values() for m in grp)}
    return sorted(
        results,
        key=lambda r: (
            (1, 0, str(r.get("extract_source") or r.get("module") or ""))
            if r.get("extract_only")
            else (0, mod_rank.get(str(r.get("module") or ""), 9999), str(r.get("module") or ""))
        ),
    )


def format_summary_report(
    state: OrchestratorState,
    ts: str,
    backend_label: str,
    *,
    ordered_lanes: list[SkillRunResult],
    trace_path: str = "",
    errors_path: str = "",
) -> str:
    """按固定主机组序渲染简洁编排日报摘要（写入 orchestrate-YYYYMMDD.md 与终端输出）。"""
    today_s = state.get("today") or _dt.date.today().isoformat()
    plan = state.get("plan") or {}
    selected, skipped = plan.get("selected") or [], plan.get("skipped") or []
    guardrails, ext_only = plan.get("guardrail_added") or [], plan.get("extract_only") or []
    dry_tag = "（DRY-RUN 预演，未执行采集）" if state.get("dry_run") else ""

    lines = [
        f"# tradepulse LangGraph 编排运行摘要 · {today_s} ({state.get('weekday') or ''}){dry_tag}",
        f"- 生成: {ts} | 执行后端: `{backend_label}` | 规划模式: `{plan.get('planner_mode', '?')}` | LLM 开销: {_usage_line(state.get('usage'))}",
        f"- 调度摘要: {plan.get('summary') or '-'}",
        f"- 选中 ({len(selected)}): {', '.join(selected) if selected else '(无)'}",
    ]
    if trace_path:
        lines.append(f"- 完整运行留档（固定序串行）: `{Path(trace_path).name}`")
    if errors_path:
        lines.append(f"- 错误与超期详情（原始现场）: `{Path(errors_path).name}`")
    lines += [
        "",
        f"## 跳过项 ({len(skipped)})",
        *([f"- **{s['module']}**: {s['reason']}" for s in skipped] or ["- 无"]),
    ]
    if guardrails:
        lines += ["", f"## 安全护栏拉回 ({len(guardrails)})", *[f"- **{g['module']}**: {g['reason']}" for g in guardrails]]
    if ext_only:
        lines += ["", f"## 存量待提公告补跑 ({len(ext_only)})", *[f"- `{src}`（源采集已跳过，仅执行增量语义提取）" for src in ext_only]]
    if ordered_lanes:
        ok_n = sum(1 for r in ordered_lanes if r.get("ok"))
        lines += ["", f"## 执行结果（固定主机组序 · 成功 {ok_n} / 失败 {len(ordered_lanes) - ok_n}）"]
        for r in ordered_lanes:
            mark = "OK" if r.get("ok") else "FAIL"
            dur = f"{r['duration_s']:.1f}s" if "duration_s" in r else "-"
            proxy = " [proxy]" if r.get("used_proxy") else ""
            ext = (
                f" → tp-extract({r.get('extract_source')})={'OK' if r.get('extract_ok') else 'FAIL'}: {r.get('extract_summary', '')}"
                if r.get("extract_ran") else ""
            )
            silent = f" | 静默异常: {r['silent_failure']}" if r.get("silent_failure") else ""
            lines.append(f"- [{mark}] **{r.get('module')}** ({r.get('host_group')}, {dur}){proxy}{silent}{ext}")
    if hooks := (state.get("hook_results") or []):
        lines += ["", f"## 跨 Skill PostHook ({len(hooks)})"]
        for hr in hooks:
            st = "SKIP" if not hr.get("ran") else ("OK" if hr.get("ok") else "FAIL")
            early = " ⚡早触发" if hr.get("early_triggered") else ""
            lines.append(f"- [{st}] **{hr.get('name')}**{early} (requires={','.join(hr.get('requires') or [])}): {hr.get('summary') or hr.get('error') or ''}")
    if failures := (state.get("failures") or []):
        lines += ["", f"## 运行失败 ({len(failures)}，原始错误已落盘供直接排查)"]
        for item in failures:
            stage = item.get("stage") or "collect"
            code_s = f" exit={item['exit_code']}" if "exit_code" in item and item["exit_code"] is not None else ""
            proxy_s = " [proxy]" if item.get("used_proxy") else ""
            streak_s = f" (连续第 {item['consecutive_failures']} 次)" if int(item.get("consecutive_failures") or 0) >= 2 else ""
            err_s = config.redact_secrets(str(item.get("error") or ""))[:200]
            lines.append(f"- **{item['module']}** [{stage}{code_s}]{proxy_s}{streak_s}: {err_s}")
    if stale := (state.get("stale_tables") or []):
        lines += ["", f"## 表龄期超期提醒 ({len(stale)}，确定性新鲜度检查)"]
        for f in stale:
            age_s = f"{f['age']}d" if f.get("age") is not None else "无数据"
            lines.append(f"- **{f['module']}** · `{f['table']}`: 最新 `{f['latest']}`（{age_s} / 上限 {f['max_age']}d）")
    return config.redact_secrets("\n".join(lines))


def format_errors_report(
    *,
    today: str,
    ts: str,
    failures: list[dict[str, Any]],
    stale_tables: list[dict[str, Any]],
    trace_path: str = "",
) -> str:
    """渲染纯确定性的原始错误与表龄期超期报告（写入 ERRORS-YYYYMMDD.md，供人工直接 debug）。"""
    lines = [
        f"# tradepulse 运行失败与超期记录 · {today}",
        f"- 生成: {ts} | 运行失败: {len(failures)} 项 | 表龄期超期: {len(stale_tables)} 项",
    ]
    if trace_path:
        lines.append(f"- 完整运行留档: `{Path(trace_path).name}`")

    if failures:
        lines += ["", f"## 运行失败详情（共 {len(failures)} 项，原始输出已脱敏）"]
        for idx, item in enumerate(failures, 1):
            stage = item.get("stage") or "collect"
            meta_parts = [f"阶段: `{stage}`"]
            if "exit_code" in item and item["exit_code"] is not None:
                meta_parts.append(f"退出码: `{item['exit_code']}`")
            if item.get("used_proxy"):
                meta_parts.append("代理: 是")
            if int(item.get("consecutive_failures") or 0) >= 1:
                meta_parts.append(f"连续失败: {item['consecutive_failures']} 次")
            lines += [
                "",
                f"### {idx}. `{item['module']}`",
                f"- {' | '.join(meta_parts)}",
                f"- 摘要: {config.redact_secrets(str(item.get('error') or '执行失败'))}",
            ]
            if item.get("silent_failure"):
                lines.append(f"- 静默异常标记: `{config.redact_secrets(str(item['silent_failure']))}`")
            tail = config.redact_secrets(str(item.get("tail") or "")).strip()
            if tail:
                lines += ["", _fenced(tail[-2500:], "text")]

    if stale_tables:
        lines += [
            "",
            f"## 表龄期超期提醒（共 {len(stale_tables)} 项）",
            "",
            "| 模块 | 数据表 | 最新期号 | 当前龄期 | 容忍上限 |",
            "|---|---|---|---|---|",
        ]
        for f in stale_tables:
            age_s = f"{f['age']} 天" if f.get("age") is not None else "无数据"
            lines.append(
                f"| `{f['module']}` | `{f['table']}` | `{f['latest']}` | {age_s} | ≤{f['max_age']} 天 |"
            )

    return config.redact_secrets("\n".join(lines)) + "\n"


class RunRecorder:
    """单次 LangGraph 编排运行的结构化内存缓存（线程安全，收口一次性固定序串行渲染）。"""

    def __init__(self, run_id: str, *, today: str, weekday: str, backend_label: str, dry_run: bool) -> None:
        self.run_id, self.today, self.weekday = run_id, today, weekday
        self.backend_label, self.dry_run = backend_label, dry_run
        self._lock = threading.Lock()
        self._t0, self._started_wall = time.monotonic(), time.time()
        self._menu: list[SkillMenuItem] = []
        self._wasde_dates: list[str] = []
        self._planner_input: dict[str, Any] | None = None
        self._planner_raw: dict[str, Any] | None = None
        self._planner_elapsed_s = 0.0
        self._planner_usage: dict[str, int] = {}
        self._extract_usage: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}
        self._plan: PlanDecision | None = None
        self._timeline: list[dict[str, Any]] = []
        self._lanes: dict[str, SkillRunResult] = {}
        self._hooks: dict[str, HookResult] = {}
        self._hook_order: list[str] = []

    def rel_s(self) -> float:
        return round(time.monotonic() - self._t0, 2)

    def _add_event(self, name: str, t_start: float, t_end: float, status: str, detail: str) -> None:
        self._timeline.append({"name": name, "t_start": round(t_start, 2), "t_end": round(t_end, 2), "status": status, "detail": detail})

    def record_observe(self, menu: list[SkillMenuItem], wasde_dates: list[str]) -> None:
        with self._lock:
            self._menu, self._wasde_dates = list(menu), list(wasde_dates)
            self._add_event("observe_context", 0.0, self.rel_s(), "OK", f"加载 {len(menu)} 个 Skill 菜单项")

    def record_plan(
        self, plan: PlanDecision, *, planner_input: dict[str, Any] | None,
        planner_raw_output: dict[str, Any] | None, usage: dict[str, int], t_start: float, t_end: float,
    ) -> None:
        with self._lock:
            self._plan = dict(plan)  # type: ignore[assignment]
            self._planner_input, self._planner_raw = planner_input, planner_raw_output
            self._planner_usage = dict(usage or {})
            self._planner_elapsed_s = round(max(0.0, t_end - t_start), 2)
            ga = plan.get("guardrail_added") or []
            detail = f"选中 {len(plan.get('selected') or [])} / 跳过 {len(plan.get('skipped') or [])}" + (f" / 护栏拉回 {len(ga)}" if ga else "")
            self._add_event(f"select_skills({plan.get('planner_mode', '?')})", t_start, t_end, "OK", detail)

    def set_hook_order(self, names: list[str]) -> None:
        with self._lock:
            self._hook_order = list(names)

    def record_lane_result(self, result: SkillRunResult) -> None:
        key = f"extract:{result.get('extract_source')}" if result.get("extract_only") else str(result.get("module") or "?")
        t_s, t_e = float(result.get("t_start_s", 0.0)), float(result.get("t_end_s", self.rel_s()))
        st = "OK" if result.get("ok") else "FAIL"
        with self._lock:
            self._lanes[key] = dict(result)  # type: ignore[assignment]
            if result.get("extract_only"):
                self._add_event(f"extract_only:{result.get('extract_source')}", t_s, t_e, st, str(result.get("extract_summary") or ""))
            else:
                ext = f" + 即时提取({result.get('extract_source')}): {result.get('extract_summary', '')}" if result.get("extract_ran") else ""
                self._add_event(f"{result.get('module')} [{result.get('host_group')}]", t_s, t_e, st, f"exit={result.get('exit_code')} tail={len(result.get('tail') or '')}字{ext}")

    def add_extract_usage(self, usage: dict[str, int] | None) -> None:
        if not usage:
            return
        with self._lock:
            for k in ("prompt_tokens", "completion_tokens", "total_tokens", "calls"):
                self._extract_usage[k] = self._extract_usage.get(k, 0) + int(usage.get(k, 0))

    def record_hook_result(self, hr: HookResult, *, t_start: float | None = None, t_end: float | None = None) -> None:
        name = str(hr.get("name") or "?")
        with self._lock:
            self._hooks[name] = dict(hr)  # type: ignore[assignment]
            if name not in self._hook_order:
                self._hook_order.append(name)
            if hr.get("ran"):
                early = " ⚡早触发" if hr.get("early_triggered") else ""
                self._add_event(
                    f"hook:{name}{early}",
                    t_start if t_start is not None else 0.0,
                    t_end if t_end is not None else self.rel_s(),
                    "OK" if hr.get("ok") else "FAIL",
                    str(hr.get("summary") or hr.get("error") or ""),
                )

    def render_markdown(
        self,
        *,
        failures: list[dict[str, Any]],
        total_usage: dict[str, int],
        stale_tables: list[dict[str, Any]] | None = None,
    ) -> str:
        """按固定确定性顺序一次性串行渲染完整运行留档（全量脱敏）。"""
        ended_wall, total_wall_s = time.time(), round(time.monotonic() - self._t0, 2)
        with self._lock:
            menu, wasde, plan = list(self._menu), list(self._wasde_dates), dict(self._plan or {})
            p_in, p_raw, p_u, p_el = self._planner_input, self._planner_raw, dict(self._planner_usage), self._planner_elapsed_s
            ext_u = dict(self._extract_usage)
            ordered_lanes = canonical_lane_order(list(self._lanes.values()))
            ordered_hooks = [self._hooks[n] for n in self._hook_order if n in self._hooks]
            timeline = sorted(self._timeline, key=lambda e: (e["t_start"], e["t_end"], e["name"]))

        skill_lanes = [r for r in ordered_lanes if not r.get("extract_only")]
        sum_dur = round(sum(float(r.get("duration_s", 0.0)) for r in skill_lanes), 2)
        wall_lanes = round(max(float(r.get("t_end_s", 0.0)) for r in ordered_lanes) - min(float(r.get("t_start_s", 0.0)) for r in ordered_lanes), 2) if ordered_lanes else 0.0
        speedup = f"（并发加速 {sum_dur / wall_lanes:.2f}x）" if wall_lanes > 0.05 and sum_dur > wall_lanes else ""
        ext_runs = [r for r in ordered_lanes if r.get("extract_ran")]
        ext_proc = sum(len(r.get("extract_items") or []) or (1 if r.get("extract_updates") else 0) for r in ext_runs)

        wasde_shown: list[str] = []
        if isinstance(p_in, dict) and isinstance(p_in.get("wasde_release_dates"), list):
            wasde_shown = [str(d) for d in p_in["wasde_release_dates"]][-12:]
        elif wasde:
            yr = self.today[:4]
            prev_yr = str(int(yr) - 1) if yr.isdigit() else ""
            filtered = [d for d in wasde if d[:4] in (yr, prev_yr)]
            wasde_shown = (filtered or wasde)[-12:]

        lines: list[str] = [
            f"# tradepulse LangGraph 完整运行留档 · {self.today} ({self.weekday})" + ("（DRY-RUN）" if self.dry_run else ""),
            "",
            "> 本文件由编排器在内存缓冲后**按固定确定性顺序一次性串行落盘**，保证并行通道与早触发 Hook 日志互不交替；全部密钥与凭据已脱敏。",
            "",
            "## § 0. 运行总览与吞吐统计",
            "",
            f"- **Run ID**: `{self.run_id}` | **后端**: `{self.backend_label}` | **规划模式**: `{plan.get('planner_mode', '?')}`",
            f"- **起止时间**: {_utc_full(self._started_wall)} → {_utc_full(ended_wall)}（总墙钟 **{total_wall_s:.2f}s**）",
            f"- **技能调度**: 菜单 {len(menu)} → 选中 {len(plan.get('selected') or [])} / 跳过 {len(plan.get('skipped') or [])} / 护栏拉回 {len(plan.get('guardrail_added') or [])} / 存量待提 {len(plan.get('extract_only') or [])}",
            f"- **执行吞吐**: 成功 {sum(1 for r in ordered_lanes if r.get('ok'))} / 失败 {sum(1 for r in ordered_lanes if not r.get('ok'))} | 累计耗时 {sum_dur:.2f}s / 并发墙钟 {wall_lanes:.2f}s{speedup} | 日志吞吐 {sum(len(r.get('tail') or '') for r in skill_lanes)} 字",
            f"- **语义提取吞吐**: 触发 {len(ext_runs)} 源 | 处理 {ext_proc} 篇 | 写入 {sum(int(r.get('extract_updates', 0)) for r in ext_runs)} 项 | 待审 {sum(int(r.get('extract_needs_review', 0)) for r in ext_runs)} 篇",
            f"- **PostHook**: 注册 {len(ordered_hooks)} / 执行 {sum(1 for h in ordered_hooks if h.get('ran'))}（早触发 {sum(1 for h in ordered_hooks if h.get('ran') and h.get('early_triggered'))}）",
            f"- **LLM Token**: total={total_usage.get('total_tokens', 0)} (prompt={total_usage.get('prompt_tokens', 0)} / completion={total_usage.get('completion_tokens', 0)}, api={total_usage.get('calls', 0)} 次) — 规划 {p_u.get('total_tokens', 0)} tok ({p_u.get('calls', 0)} 次), 提取 {ext_u.get('total_tokens', 0)} tok ({ext_u.get('calls', 0)} 次)",
            "", "---", "",
            "## § 1. 主 Agent 输入（Skill 菜单与环境上下文）",
            "",
            f"- **参考日期**: `{self.today}` ({self.weekday}) | **WASDE 近 12 期**: `{', '.join(wasde_shown) if wasde_shown else '(未配置)'}`",
            "",
            "| 模块 | 主机组 | 节律 | 表最新期号(龄期/上限) | 最紧迫龄期 | 超期 | 近期报错 | 待提公告 |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for item in menu:
            tbl_map = item.get("table_ages") or item["latest_by_table"]
            latest_s = ", ".join(f"{k}:{v}" for k, v in tbl_map.items())
            age_s = f"{item['age_days']}d/{item['max_age_days']}d" if item["age_days"] is not None else f"-/{item['max_age_days']}d"
            lines.append(f"| `{item['module']}` | `{item['host_group']}` | {item['cadence']} | {latest_s} | {age_s} | {'是' if item['overdue'] else '否'} | {'是' if item['failed_recently'] else '否'} | {item['pending_extract']} |")
        if p_in is not None:
            lines += ["", "### 1.1 喂给规划模型的原始结构化输入（JSON）", "", _fenced(json.dumps(p_in, ensure_ascii=False, indent=2), "json")]

        lines += [
            "", "---", "",
            "## § 2. 主 Agent 决策输出与安全护栏",
            "",
            f"- **规划耗时**: {p_el:.2f}s | **摘要**: {plan.get('summary') or '-'}",
            f"- **最终选中 ({len(plan.get('selected') or [])})**: `{', '.join(plan.get('selected') or []) or '(无)'}`",
        ]
        if p_raw is not None:
            lines += ["", "### 2.1 规划模型原始输出（护栏前 JSON）", "", _fenced(json.dumps(p_raw, ensure_ascii=False, indent=2), "json")]
        lines += ["", "### 2.2 最终跳过清单与理由", "", *([f"- **`{s['module']}`**: {s['reason']}" for s in (plan.get("skipped") or [])] or ["- （无跳过项）"])]
        if ga := (plan.get("guardrail_added") or []):
            lines += ["", "### 2.3 确定性安全护栏拉回记录", "", *[f"- **`{g['module']}`**: {g['reason']}" for g in ga]]

        if timeline:
            lines += ["", "---", "", "## § 3. 并发执行时间线总览（按启动时间序）", "", "| 启动 | 结束 | 耗时 | 阶段/节点 | 状态 | 摘要 |", "|---|---|---|---|---|---|"]
            for ev in timeline:
                cell = str(ev.get("detail") or "").replace("|", "\\|").replace("\n", " ")[:120]
                lines.append(f"| +{ev['t_start']:.2f}s | +{ev['t_end']:.2f}s | {max(0.0, ev['t_end'] - ev['t_start']):.2f}s | `{ev['name']}` | **{ev['status']}** | {cell} |")

        lines += ["", "---", "", "## § 4. 各采集通道完整记录（按固定主机组序串行展开，无交替）"]
        if not ordered_lanes:
            lines += ["", "（本次未执行任何采集或提取通道）"]
        for idx, r in enumerate(ordered_lanes, 1):
            st = "OK" if r.get("ok") else "FAIL"
            rel = f" (+{r.get('t_start_s', 0.0):.2f}s → +{r.get('t_end_s', 0.0):.2f}s)" if "t_end_s" in r else ""
            span = f" | 时段: `{r.get('started_at', '?')} → {r.get('ended_at', '?')}`" if r.get("started_at") else ""
            lines += [
                "",
                f"### 4.{idx} `{r.get('module', '?')}`（组 `{r.get('host_group', '?')}` · **{st}**）",
                "",
                f"- **耗时**: {r.get('duration_s', 0.0):.2f}s{rel}{span} | **退出码**: `{r.get('exit_code', '?')}` | **代理**: {'是' if r.get('used_proxy') else '否'} | **吞吐**: {len(r.get('tail') or '')} 字",
            ]
            if r.get("silent_failure"):
                lines.append(f"- **静默异常告警**: `{r['silent_failure']}`")
            if tail := (r.get("tail") or "").strip():
                lines += ["", "#### 采集输出（已脱敏）", "", _fenced(tail, "text")]
            if r.get("extract_ran"):
                ext_dur = f" | 耗时 {r['extract_duration_s']:.2f}s" if "extract_duration_s" in r else ""
                lines += [
                    "",
                    f"#### 即时语义提取 `tp-extract({r.get('extract_source')})` · **{'OK' if r.get('extract_ok') else 'FAIL'}**{ext_dur}",
                    "",
                    f"- **汇总**: {r.get('extract_summary') or '-'}（写入 {r.get('extract_updates', 0)} 项，待审 {r.get('extract_needs_review', 0)} 篇）",
                ]
                if ext_items := (r.get("extract_items") or []):
                    lines += ["", "| 条目 key | hash | 缩减 MD | 耗时 | 裁决 | 写入/拦截 | 证据摘要 |", "|---|---|---|---|---|---|---|"]
                    for it in ext_items:
                        ev_s = str(it.get("evidence") or it.get("error") or "-").replace("|", "\\|").replace("\n", " ")[:100]
                        lines.append(f"| `{it.get('item_key', '?')}` | `{str(it.get('content_hash', ''))[:8]}` | {it.get('reduced_md_chars', 0)} 字 | {it.get('elapsed_s', 0.0):.2f}s | `{it.get('verdict', '?')}` | {it.get('updates', 0)}/{it.get('rejected', 0)} | {ev_s} |")

        if ordered_hooks:
            lines += ["", "---", "", "## § 5. 跨 Skill PostHook 完整记录（按注册顺序串行展开）"]
            for idx, hr in enumerate(ordered_hooks, 1):
                st = "SKIP" if not hr.get("ran") else ("OK" if hr.get("ok") else "FAIL")
                early = " · ⚡早触发（慢源结束前已启动）" if hr.get("early_triggered") else ""
                lines += ["", f"### 5.{idx} `{hr.get('name')}` · **{st}**{early}", "", f"- **依赖 Skill**: `{', '.join(hr.get('requires') or [])}`"]
                if hr.get("ran"):
                    lines.append(f"- **耗时**: {hr.get('duration_s', 0.0):.2f}s" + (f" | **时段**: `{hr['started_at']} → {hr['ended_at']}`" if hr.get("started_at") else ""))
                if hr.get("summary"):
                    lines.append(f"- **结果摘要**: {hr['summary']}")
                if hr.get("error"):
                    lines.append(f"- **异常**: `{hr['error']}`")
                if hr.get("detail"):
                    lines += ["", "#### Hook 详细输出", "", _fenced(str(hr["detail"]), "text")]

        stale_list = list(stale_tables or ())
        if failures or stale_list:
            lines += ["", "---", "", f"## § 6. 运行失败与表龄期超期汇总（失败 {len(failures)} 项 · 超期 {len(stale_list)} 项）"]
            if failures:
                lines += [
                    "",
                    "### 6.1 运行失败项（原始详情见 ERRORS 报告）",
                    "",
                    *[f"- **`{i['module']}`** [{i.get('stage', 'collect')}]: {config.redact_secrets(str(i.get('error', '')))}" for i in failures],
                ]
            if stale_list:
                lines += [
                    "",
                    "### 6.2 表龄期超期提醒",
                    "",
                    *[
                        f"- **`{f['module']}`** · `{f['table']}`: 最新 `{f['latest']}`"
                        f"（{f['age']} 天 / 上限 ≤{f['max_age']} 天）"
                        if f.get("age") is not None
                        else f"- **`{f['module']}`** · `{f['table']}`: 最新 `{f['latest']}`（无数据 / 上限 ≤{f['max_age']} 天）"
                        for f in stale_list
                    ],
                ]

        return config.redact_secrets("\n".join(lines)) + "\n"
