"""CodeAgent 独立子图 0-Token 单元测试（基于 code-sandbox 后端与脚本化假模型，覆盖契约、路由、指纹、墙钟、反作弊与零泄漏）。"""
from __future__ import annotations

import json
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from src.codeagent import (
    BackendCapabilities,
    CodeAgentDeps,
    CodeBudget,
    CodeResult,
    CodeTask,
    DatasetRef,
    DockerSandboxBackend,
    ExecOutcome,
    FieldSpec,
    OutputSpec,
    calc_tool_schema,
    handle_calc_tool_call,
    resolve_default_backend,
    run_code_task,
)
from src.codeagent.docker_backend import _DOCKER_HELPER_FUNCTIONS
from src.codeagent.graph import _prune_messages


def _tool_call_msg(
    name: str,
    args: dict[str, Any],
    *,
    call_id: str = "tc_1",
    content: str = "",
) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": content,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(args, ensure_ascii=False),
                },
            }
        ],
    }


def _make_scripted_llm(
    responses: list[dict[str, Any]],
    *,
    tokens_per_call: tuple[int, int] = (100, 50),
    recorded_calls: list[dict[str, Any]] | None = None,
):
    idx = {"n": 0}

    def _fn(messages, tools, usage, *, timeout_s: float = 60.0):
        i = idx["n"]
        idx["n"] += 1
        if recorded_calls is not None:
            recorded_calls.append(
                {
                    "messages": list(messages),
                    "tools": list(tools),
                    "timeout_s": timeout_s,
                }
            )
        p, c = tokens_per_call
        usage["prompt_tokens"] = usage.get("prompt_tokens", 0) + p
        usage["completion_tokens"] = usage.get("completion_tokens", 0) + c
        usage["total_tokens"] = usage.get("total_tokens", 0) + p + c
        usage["calls"] = usage.get("calls", 0) + 1
        if i < len(responses):
            return responses[i]
        return responses[-1]

    return _fn


# ==================== 1. 能力清单一致性 & 严格结果通道 ====================


def test_capabilities_match_sandbox_server_helpers(code_sandbox_backend):
    """防止 DockerSandboxBackend 能力清单与 sandbox_server worker 实际预置全局算子发生漂移。"""
    cap = code_sandbox_backend.capabilities()
    assert cap.name == "docker_code_sandbox"
    assert cap.allows_import is True
    assert cap.limits["default_timeout_s"] == 25.0

    # 实测 worker 实际注入的预置全局名与命名空间成员
    probe = code_sandbox_backend.execute(
        (
            "import math, statistics\n"
            "result = {\n"
            "  'globals': sorted(k for k in globals().keys() if not k.startswith('_') and k not in ('datasets', 'result', 'NS')),\n"
            "  'math_ok': all(hasattr(math, m) for m in datasets['NS'][0]['math']),\n"
            "  'stats_ok': all(hasattr(statistics, m) for m in datasets['NS'][0]['statistics']),\n"
            "}\n"
        ),
        {"NS": [{"math": list(cap.namespaces["math"]), "statistics": list(cap.namespaces["statistics"])}]},
        timeout_s=5.0,
    )
    assert probe.ok is True
    actual_helpers = set(probe.result["globals"])
    declared_helpers = set(_DOCKER_HELPER_FUNCTIONS)
    assert declared_helpers == actual_helpers, (
        f"差异: declared-actual={declared_helpers - actual_helpers}, actual-declared={actual_helpers - declared_helpers}"
    )
    assert probe.result["math_ok"] is True
    assert probe.result["stats_ok"] is True

    # 校验签名表中的算子均真实存在于 capabilities.functions，且渲染进系统提示与工具描述
    assert set(cap.signatures.keys()).issubset(set(cap.functions))
    from src.codeagent.prompts import build_system_prompt

    sys_prompt = build_system_prompt(cap, "compute")
    assert "docker_code_sandbox" in sys_prompt
    assert "允许 import" in sys_prompt
    assert "zscore(values, target=None) -> float" in sys_prompt
    assert "ols_slope(xs, ys) -> {'slope': float, 'intercept': float}" in sys_prompt

    schema = calc_tool_schema(cap)
    assert "docker_code_sandbox" in schema["function"]["description"]
    seed_desc = schema["function"]["parameters"]["properties"]["seed_code"]["description"]
    assert "datasets['E1']" in seed_desc
    assert "import" in seed_desc and "禁止 import" not in seed_desc


def test_strict_result_channel_blocks_stdout_and_expr_fallback(code_sandbox_backend):
    """开启 strict_result 后，仅 print 或末行表达式绝不会被静默当作结果，且运行期错误带精确行号。"""
    # 仅 print JSON 样式文本而不给 result 赋值 -> 必须报错
    only_print = code_sandbox_backend.execute('print(\'{"mom_pct": 12.3}\')', {}, timeout_s=5.0)
    assert only_print.ok is False
    assert only_print.result is None
    assert "result" in only_print.error_message

    # 仅末行表达式而不给 result 赋值 -> 必须报错
    only_expr = code_sandbox_backend.execute('{"mom_pct": 12.3}', {}, timeout_s=5.0)
    assert only_expr.ok is False
    assert only_expr.result is None

    # 正常赋给 result，同时夹带 debug print -> 互不干扰
    ok_res = code_sandbox_backend.execute('print("debug noise")\nresult = {"mom_pct": 12.3}', {}, timeout_s=5.0)
    assert ok_res.ok is True
    assert ok_res.result == {"mom_pct": 12.3}
    assert ok_res.stdout == ["debug noise"]

    # 运行期错误携带精确行号
    err_res = code_sandbox_backend.execute(
        "x = 1\ny = E1[0]['no_such_col']\nresult = {'v': y}",
        {"E1": [{"val": 10}]},
        timeout_s=5.0,
    )
    assert err_res.ok is False
    assert err_res.error_lineno == 2
    assert "no_such_col" in err_res.error_message


# ==================== 2. 一次成功、报错修复、校验修复 ====================


def test_compute_one_shot_success_and_usage_accounting(tmp_path, code_sandbox_backend):
    events: list[dict[str, Any]] = []
    llm = _make_scripted_llm(
        [
            _tool_call_msg(
                "exec_python",
                {
                    "code": (
                        "rows = datasets['E1']\n"
                        "mom = round(pct_change(rows[1]['val'], rows[0]['val']), 2)\n"
                        "result = {'mom_pct': mom, 'n': len(rows)}"
                    ),
                    "method_note": "按 E1 最近两期 val 计算环比涨跌幅（%）。",
                },
            )
        ],
        tokens_per_call=(120, 45),
    )
    task = CodeTask(
        goal="计算 E1 最近两期 val 的环比涨跌幅（%）",
        mode="compute",
        inputs={"E1": DatasetRef(rows=[{"ym": "2026-10", "val": 100.0}, {"ym": "2026-11", "val": 115.0}], provenance="mock_tbl")},
        expected=OutputSpec(
            fields=(
                FieldSpec(name="mom_pct", type="number", unit="%", min=-100.0, max=500.0),
                FieldSpec(name="n", type="integer", min=1),
            )
        ),
        task_id="one_shot",
    )
    deps = CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, on_event=events.append, trace_dir=tmp_path)
    res = run_code_task(task, deps)

    assert res.ok is True
    assert res.status == "ok"
    assert res.result == {"mom_pct": 15.0, "n": 2}
    assert res.attempts == 1
    assert res.usage == {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165, "calls": 1}
    assert "pct_change" in res.final_code
    assert "环比" in res.method_note
    assert res.trace_path and tmp_path.joinpath(res.trace_path.split("/")[-1]).exists()
    assert [e["node"] for e in events] == ["prepare", "generate", "execute", "validate", "finalize"]


def test_exec_error_recovery_enriches_feedback_and_hides_failed_script(tmp_path, code_sandbox_backend):
    calls: list[dict[str, Any]] = []
    fail_sentinel = "FAIL_ATTEMPT_SENTINEL_111"
    llm = _make_scripted_llm(
        [
            _tool_call_msg(
                "exec_python",
                {
                    "code": f"# {fail_sentinel}\nval = datasets['E1'][0]['rev']\nresult = {{'total': val}}",
                    "method_note": "初次尝试",
                },
                call_id="tc_1",
            ),
            _tool_call_msg(
                "exec_python",
                {
                    "code": "total = sum(r['revenue'] for r in datasets['E1'])\nresult = {'total': total}",
                    "method_note": "修正列名为 revenue 后求和。",
                },
                call_id="tc_2",
            ),
        ],
        recorded_calls=calls,
    )
    task = CodeTask(
        goal="汇总 E1 全部 revenue",
        inputs={"E1": DatasetRef(rows=[{"revenue": 10}, {"revenue": 25}])},
        expected=OutputSpec(fields=(FieldSpec(name="total", type="number"),)),
        task_id="recover_exec",
    )
    res = run_code_task(task, CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, trace_dir=tmp_path))

    assert res.ok is True
    assert res.attempts == 2
    assert res.result == {"total": 35}
    # 失败脚本绝不出现在 CodeResult 中，仅保留在私有 trace 中
    assert fail_sentinel not in res.final_code
    assert fail_sentinel not in json.dumps(res.__dict__, ensure_ascii=False, default=str)
    assert res.trace_path is not None
    assert fail_sentinel in open(res.trace_path, encoding="utf-8").read()

    # 第二次 LLM 调用应收到带行号、源码行与近似列名建议的结构化报错
    tool_msgs = [m for m in calls[1]["messages"] if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    err_payload = json.loads(tool_msgs[0]["content"])
    assert err_payload["stage"] == "execute"
    assert err_payload["lineno"] == 2
    assert "datasets['E1'][0]['rev']" in err_payload["source_line"]
    assert any("revenue" in s for s in err_payload.get("suggestions", []))
    assert err_payload["available_columns"] == {"E1": ["revenue"]}


def test_validation_error_recovery_and_strict_range_type_checks(tmp_path, code_sandbox_backend):
    calls: list[dict[str, Any]] = []
    llm = _make_scripted_llm(
        [
            # 第 1 次：share_pct 超出 max=100 且缺 count 字段
            _tool_call_msg(
                "exec_python",
                {"code": "result = {'share_pct': 180.0}", "method_note": "初算"},
                call_id="tc_1",
            ),
            # 第 2 次：修复范围与缺失字段
            _tool_call_msg(
                "exec_python",
                {"code": "result = {'share_pct': 42.5, 'count': len(datasets['E1'])}", "method_note": "修正占比口径（0-100%）"},
                call_id="tc_2",
            ),
        ],
        recorded_calls=calls,
    )
    task = CodeTask(
        goal="计算份额占比（0-100%）与样本数",
        inputs={"E1": DatasetRef(rows=[{"v": 1}, {"v": 2}])},
        expected=OutputSpec(
            fields=(
                FieldSpec(name="share_pct", type="number", min=0.0, max=100.0),
                FieldSpec(name="count", type="integer", min=1),
            ),
            allow_extra=False,
        ),
        task_id="recover_val",
    )
    res = run_code_task(task, CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert res.ok is True
    assert res.attempts == 2
    assert res.result == {"share_pct": 42.5, "count": 2}

    val_feedback = json.loads([m for m in calls[1]["messages"] if m["role"] == "tool"][0]["content"])
    assert val_feedback["stage"] == "validate"
    rules = {(i["rule"], i["field"]) for i in val_feedback["issues"]}
    assert ("range_max", "share_pct") in rules
    assert ("missing", "count") in rules


# ==================== 3. transform 模式与链式复用 ====================


def test_transform_mode_validation_and_chained_reuse(tmp_path, code_sandbox_backend):
    llm1 = _make_scripted_llm(
        [
            # 第一次输出空 rows -> 校验驳回
            _tool_call_msg("exec_python", {"code": "result = {'rows': []}", "method_note": "空"}, call_id="tc_1"),
            # 第二次输出规范 rows
            _tool_call_msg(
                "exec_python",
                {
                    "code": (
                        "out = [{'ym': r['ym'], 'doubled': r['v'] * 2} for r in datasets['E1']]\n"
                        "result = {'rows': out, 'row_count': len(out)}"
                    ),
                    "method_note": "按月将 v 翻倍生成新表。",
                },
                call_id="tc_2",
            ),
        ]
    )
    t1 = CodeTask(
        goal="生成翻倍月度表",
        mode="transform",
        inputs={"E1": DatasetRef(rows=[{"ym": "2026-10", "v": 10}, {"ym": "2026-11", "v": 20}])},
        expected=OutputSpec(fields=(FieldSpec(name="row_count", type="integer", min=1),), max_rows=50),
        output_name="E2_doubled",
        task_id="tf_step1",
    )
    r1 = run_code_task(t1, CodeAgentDeps(llm_fn=llm1, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert r1.ok is True
    assert r1.output_rows == [{"ym": "2026-10", "doubled": 20}, {"ym": "2026-11", "doubled": 40}]

    # 链式消费 r1.output_rows
    t2 = CodeTask(
        goal="汇总 E2 翻倍值",
        mode="compute",
        inputs={"E2": DatasetRef(rows=r1.output_rows or [])},
        expected=OutputSpec(fields=(FieldSpec(name="sum_doubled", type="number"),)),
        seed_code="result = {'sum_doubled': sum(r['doubled'] for r in datasets['E2'])}",
        task_id="tf_step2",
    )
    r2 = run_code_task(t2, CodeAgentDeps(llm_fn=_make_scripted_llm([]), backend=code_sandbox_backend, trace_dir=tmp_path))
    assert r2.ok is True
    assert r2.result == {"sum_doubled": 60}
    assert r2.usage["calls"] == 0


# ==================== 4. 细粒度错误指纹 & 重复代码拦截 ====================


def test_fine_grained_fingerprint_progress_vs_same_error_trip(tmp_path, code_sandbox_backend):
    """不同键名的 KeyError 连续出现 3 次不误熔断；同一键名跨不同行号连续 3 次精确熔断。"""
    # 场景 A：KeyError('revenue') -> KeyError('cost') -> KeyError('tax') -> 第 4 次修复成功
    llm_progress = _make_scripted_llm(
        [
            _tool_call_msg("exec_python", {"code": "x = E1[0]['revenue']\nresult = {'v': x}"}, call_id="c1"),
            _tool_call_msg("exec_python", {"code": "x = E1[0]['cost']\nresult = {'v': x}"}, call_id="c2"),
            _tool_call_msg("exec_python", {"code": "x = E1[0]['tax']\nresult = {'v': x}"}, call_id="c3"),
            _tool_call_msg("exec_python", {"code": "x = E1[0]['profit']\nresult = {'v': x}", "method_note": "使用 profit"}, call_id="c4"),
        ]
    )
    task = CodeTask(
        goal="读取利润",
        inputs={"E1": DatasetRef(rows=[{"profit": 88}])},
        expected=OutputSpec(fields=(FieldSpec(name="v", type="number"),)),
        budget=CodeBudget(max_attempts=5, max_same_error_streak=3),
        task_id="fp_progress",
    )
    res_ok = run_code_task(task, CodeAgentDeps(llm_fn=llm_progress, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert res_ok.ok is True
    assert res_ok.attempts == 4
    assert res_ok.result == {"v": 88}

    # 场景 B：同一 KeyError('revenue') 仅挪动行号，连续 3 次即熔断（不跑完 5 次上限）
    llm_stuck = _make_scripted_llm(
        [
            _tool_call_msg("exec_python", {"code": "x = E1[0]['revenue']\nresult = {'v': x}"}, call_id="s1"),
            _tool_call_msg("exec_python", {"code": "a = 1\nx = E1[0]['revenue']\nresult = {'v': x}"}, call_id="s2"),
            _tool_call_msg("exec_python", {"code": "a = 1\nb = 2\nx = E1[0]['revenue']\nresult = {'v': x}"}, call_id="s3"),
            _tool_call_msg("exec_python", {"code": "result = {'v': 88}"}, call_id="s4"),
        ]
    )
    res_stuck = run_code_task(task, CodeAgentDeps(llm_fn=llm_stuck, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert res_stuck.status == "execution_failed"
    assert res_stuck.attempts == 3
    assert res_stuck.final_code == ""
    assert res_stuck.result is None


def test_duplicate_code_submission_intercepted_without_executing(tmp_path, code_sandbox_backend):
    exec_count = {"n": 0}

    class _CountingBackend:
        name = "counting"

        def capabilities(self):
            return code_sandbox_backend.capabilities()

        def execute(self, code, inputs, *, timeout_s):
            exec_count["n"] += 1
            return code_sandbox_backend.execute(code, inputs, timeout_s=timeout_s)

    same_code = "x = E1[0]['missing']\nresult = {'v': x}"
    llm = _make_scripted_llm(
        [
            _tool_call_msg("exec_python", {"code": same_code, "method_note": "1"}, call_id="c1"),
            _tool_call_msg("exec_python", {"code": same_code + "   \n", "method_note": "2"}, call_id="c2"),
            _tool_call_msg("exec_python", {"code": "result = {'v': E1[0]['val']}", "method_note": "ok"}, call_id="c3"),
        ]
    )
    task = CodeTask(
        goal="取值",
        inputs={"E1": DatasetRef(rows=[{"val": 7}])},
        expected=OutputSpec(fields=(FieldSpec(name="v", type="number"),)),
        task_id="dup_code",
    )
    res = run_code_task(task, CodeAgentDeps(llm_fn=llm, backend=_CountingBackend(), trace_dir=tmp_path))
    assert res.ok is True
    assert exec_count["n"] == 2  # 第二次重复代码被拦截，未触发沙盒执行
    assert res.result == {"v": 7}


# ==================== 5. abort_task 优雅退出 & 反作弊 ====================


def test_abort_task_accepted_and_anti_cheat_rejection(tmp_path, code_sandbox_backend):
    # 真正缺数据：一次调用干净退出 missing_data
    llm_honest = _make_scripted_llm(
        [
            _tool_call_msg(
                "abort_task",
                {"reason": "输入仅含 2026 年数据，缺少 2025 年去年同期数据", "missing_fields": ["yoy_2025_baseline"]},
            )
        ]
    )
    task = CodeTask(
        goal="计算 2026 对 2025 同比",
        inputs={"E1": DatasetRef(rows=[{"date": "2026-11-01", "revenue_usd": 100}])},
        task_id="abort_honest",
    )
    r_miss = run_code_task(task, CodeAgentDeps(llm_fn=llm_honest, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert r_miss.status == "missing_data"
    assert r_miss.attempts == 0
    assert r_miss.missing_fields == ["yoy_2025_baseline"]
    assert r_miss.usage["calls"] == 1

    # 反作弊：声称缺失 Revenue_USD，但 E1 中实际已有 revenue_usd -> 驳回后改用 exec_python 成功
    calls: list[dict[str, Any]] = []
    llm_cheat = _make_scripted_llm(
        [
            _tool_call_msg(
                "abort_task",
                {"reason": "缺少营收列", "missing_fields": ["E1.Revenue_USD"]},
                call_id="c1",
            ),
            _tool_call_msg(
                "exec_python",
                {"code": "result = {'rev': E1[0]['revenue_usd']}", "method_note": "使用现有 revenue_usd 列"},
                call_id="c2",
            ),
        ],
        recorded_calls=calls,
    )
    r_fix = run_code_task(task, CodeAgentDeps(llm_fn=llm_cheat, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert r_fix.ok is True
    assert r_fix.result == {"rev": 100}
    reject_msg = json.loads([m for m in calls[1]["messages"] if m["role"] == "tool"][0]["content"])
    assert reject_msg["rejected"] is True
    assert "E1.Revenue_USD" in reject_msg["conflicting_columns"]


def test_no_tool_call_nudge_and_two_strike_termination(tmp_path, code_sandbox_backend):
    # 连续两次仅吐文本不调工具 -> 终止 execution_failed
    llm_chatty = _make_scripted_llm(
        [
            {"role": "assistant", "content": "我觉得答案是 15%"},
            {"role": "assistant", "content": "仍然是 15%"},
        ]
    )
    task = CodeTask(goal="算环比", inputs={"E1": DatasetRef(rows=[{"v": 1}])}, task_id="no_tool")
    res = run_code_task(task, CodeAgentDeps(llm_fn=llm_chatty, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert res.status == "execution_failed"
    assert res.attempts == 2


# ==================== 6. 墙钟 deadline 联动 & Token 封顶 ====================


def test_wall_clock_deadline_propagation_and_cutoff(tmp_path, code_sandbox_backend):
    now = {"t": 1000.0}

    def fake_clock() -> float:
        return now["t"]

    seen_llm_timeouts: list[float] = []
    seen_exec_timeouts: list[float] = []

    class _ClockAdvancingBackend:
        name = "clock_backend"

        def capabilities(self):
            return code_sandbox_backend.capabilities()

        def execute(self, code, inputs, *, timeout_s):
            seen_exec_timeouts.append(round(timeout_s, 2))
            # 模拟执行消耗 20s，推进后剩余时间仅 5s（低于 min_llm_remaining_s=10s）
            now["t"] += 20.0
            return ExecOutcome(ok=False, error_type="runtime", error_message="KeyError: 'bad'", backend=self.name)

    def _llm(messages, tools, usage, *, timeout_s: float = 60.0):
        seen_llm_timeouts.append(round(timeout_s, 2))
        now["t"] += 5.0  # 1000 -> 1005，剩 25s
        usage["calls"] = usage.get("calls", 0) + 1
        return _tool_call_msg("exec_python", {"code": "result = {'v': 1}", "method_note": "try"})

    task = CodeTask(
        goal="测试墙钟联动",
        inputs={"E1": DatasetRef(rows=[{"v": 1}])},
        budget=CodeBudget(
            wall_timeout_s=30.0,
            llm_timeout_s=60.0,
            exec_timeout_s=30.0,
            min_llm_remaining_s=10.0,
            min_exec_remaining_s=1.0,
        ),
        task_id="wall_clock",
    )
    res = run_code_task(
        task,
        CodeAgentDeps(llm_fn=_llm, backend=_ClockAdvancingBackend(), clock=fake_clock, trace_dir=tmp_path),
    )
    assert res.status == "budget_exceeded"
    # 首次 LLM 拿到 min(60, 30) = 30.0；沙盒拿到 min(30, 25) = 25.0；下一轮剩 5s < 10s 不再启动 LLM！
    assert seen_llm_timeouts == [30.0]
    assert seen_exec_timeouts == [25.0]


def test_token_budget_cap_stops_before_second_llm_call(tmp_path, code_sandbox_backend):
    calls: list[dict[str, Any]] = []
    llm = _make_scripted_llm(
        [
            _tool_call_msg("exec_python", {"code": "x = E1[0]['nope']\nresult = {'v': x}"}, call_id="c1"),
            _tool_call_msg("exec_python", {"code": "result = {'v': 1}"}, call_id="c2"),
        ],
        tokens_per_call=(80, 40),  # 120 > max_total_tokens=100
        recorded_calls=calls,
    )
    task = CodeTask(
        goal="测试 Token 封顶",
        inputs={"E1": DatasetRef(rows=[{"v": 1}])},
        budget=CodeBudget(max_total_tokens=100),
        task_id="tok_cap",
    )
    res = run_code_task(task, CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert res.status == "budget_exceeded"
    assert len(calls) == 1
    assert res.usage["total_tokens"] == 120


# ==================== 7. seed_code 快速通道 & 可插拔后端 ====================


def test_seed_code_fast_path_and_fallback(tmp_path, code_sandbox_backend):
    calls: list[dict[str, Any]] = []
    llm = _make_scripted_llm(
        [
            _tool_call_msg(
                "exec_python",
                {"code": "result = {'total': sum(r['v'] for r in datasets['E1'])}", "method_note": "修复初稿列名"},
            )
        ],
        recorded_calls=calls,
    )
    # 1. 初稿直接通过 -> 0 次 LLM 调用
    t_ok = CodeTask(
        goal="求和",
        inputs={"E1": DatasetRef(rows=[{"v": 3}, {"v": 4}])},
        expected=OutputSpec(fields=(FieldSpec(name="total", type="number"),)),
        seed_code="result = {'total': sum(r['v'] for r in datasets['E1'])}",
        task_id="seed_ok",
    )
    r_ok = run_code_task(t_ok, CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert r_ok.ok is True
    assert r_ok.result == {"total": 7}
    assert r_ok.usage["calls"] == 0
    assert len(calls) == 0

    # 2. 初稿报错 -> 自动交由 generate 修复
    t_bad = CodeTask(
        goal="求和",
        inputs={"E1": DatasetRef(rows=[{"v": 3}, {"v": 4}])},
        expected=OutputSpec(fields=(FieldSpec(name="total", type="number"),)),
        seed_code="result = {'total': sum(r['wrong_col'] for r in datasets['E1'])}",
        task_id="seed_bad",
    )
    r_fixed = run_code_task(t_bad, CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert r_fixed.ok is True
    assert r_fixed.result == {"total": 7}
    assert r_fixed.attempts == 2
    assert len(calls) == 1


def test_pluggable_fake_sandbox_backend_zero_graph_changes(tmp_path):
    """验证图只依赖 SandboxBackend Protocol，注入自定义后端时动态渲染能力且图零改动。"""
    calls: list[dict[str, Any]] = []

    class _FakeContainerBackend:
        name = "custom_sandbox"

        def capabilities(self) -> BackendCapabilities:
            return BackendCapabilities(
                name=self.name,
                allows_import=True,
                functions=("numpy", "pandas", "scipy"),
                result_channel="将最终 dict 写入 result 通道",
            )

        def execute(self, code, inputs, *, timeout_s) -> ExecOutcome:
            assert "import numpy" in code
            return ExecOutcome(ok=True, result={"corr": 0.98}, backend=self.name)

    llm = _make_scripted_llm(
        [
            _tool_call_msg(
                "exec_python",
                {"code": "import numpy as np\nresult = {'corr': 0.98}", "method_note": "numpy 计算相关性"},
            )
        ],
        recorded_calls=calls,
    )
    task = CodeTask(
        goal="计算相关性",
        inputs={"E1": DatasetRef(rows=[{"a": 1, "b": 2}, {"a": 2, "b": 4}])},
        expected=OutputSpec(fields=(FieldSpec(name="corr", type="number", min=-1.0, max=1.0),)),
        task_id="fake_container",
    )
    res = run_code_task(task, CodeAgentDeps(llm_fn=llm, backend=_FakeContainerBackend(), trace_dir=tmp_path))
    assert res.ok is True
    assert res.result == {"corr": 0.98}
    sys_msg = calls[0]["messages"][0]["content"]
    assert "custom_sandbox" in sys_msg
    assert "允许 import" in sys_msg


# ==================== 8. checkpointer=False 零状态泄漏 ====================


def test_checkpointer_false_prevents_private_state_leak_to_outer_graph(tmp_path, code_sandbox_backend):
    """外层 LangGraph 启用 MemorySaver 检查点时，CodeAgent 失败脚本哨兵不得泄露至外层 State 或检查点存储。"""
    sentinel = "PRIVATE_FAIL_CODE_SENTINEL_998877"
    llm = _make_scripted_llm(
        [
            _tool_call_msg(
                "exec_python",
                {"code": f"# {sentinel}\nresult = {{'ans': E1[0]['missing']}}", "method_note": "失败尝试"},
                call_id="c1",
            ),
            _tool_call_msg(
                "exec_python",
                {"code": "result = {'ans': E1[0]['val'] * 2}", "method_note": "成功修复"},
                call_id="c2",
            ),
        ]
    )
    trace_paths: list[str] = []

    class _OuterState(TypedDict):
        answer: int

    def _outer_node(state: _OuterState) -> dict[str, Any]:
        res = run_code_task(
            CodeTask(
                goal="将 val 翻倍",
                inputs={"E1": DatasetRef(rows=[{"val": 21}])},
                expected=OutputSpec(fields=(FieldSpec(name="ans", type="integer"),)),
                task_id="outer_iso",
            ),
            CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, trace_dir=tmp_path),
        )
        assert res.ok is True
        assert sentinel not in json.dumps(res.__dict__, ensure_ascii=False, default=str)
        if res.trace_path:
            trace_paths.append(res.trace_path)
        return {"answer": int(res.result["ans"])}

    og = StateGraph(_OuterState)
    og.add_node("compute_wrapper", _outer_node)
    og.add_edge(START, "compute_wrapper")
    og.add_edge("compute_wrapper", END)
    cp = MemorySaver()
    outer = og.compile(checkpointer=cp)

    cfg = {"configurable": {"thread_id": "isolation_thread_1"}}
    out = outer.invoke({"answer": 0}, config=cfg)
    assert out == {"answer": 42}

    # 检查点存储、外层 State 快照均不含哨兵；私有 trace 文件含哨兵
    assert sentinel not in str(cp.storage)
    assert sentinel not in str(outer.get_state(cfg).values)
    assert trace_paths and sentinel in open(trace_paths[0], encoding="utf-8").read()


# ==================== 9. 通用挂载助手 & 消息裁剪配对 ====================


def test_generic_tool_helpers_schema_and_handle_calc_tool_call(tmp_path, code_sandbox_backend):
    schema = calc_tool_schema()
    assert schema["function"]["name"] == "run_calc_task"
    assert "docker_code_sandbox" in schema["function"]["description"]
    assert "goal" in schema["function"]["parameters"]["required"]
    assert "inputs" in schema["function"]["parameters"]["required"]

    called_llm = {"n": 0}

    def _counting_llm(messages, tools, usage, *, timeout_s=60.0):
        called_llm["n"] += 1
        return _tool_call_msg(
            "abort_task",
            {"reason": "缺少 2025 基期", "missing_fields": ["base_2025"]},
        )

    deps = CodeAgentDeps(llm_fn=_counting_llm, backend=code_sandbox_backend, trace_dir=tmp_path)

    def _resolver(names: list[str]):
        store = {"E1": DatasetRef(rows=[{"v": 10}])}
        found = {n: store[n] for n in names if n in store}
        missing = [n for n in names if n not in store]
        return found, missing

    # 1. 引用不存在的数据集 -> 适配层直接拦截，不唤醒 CodeAgent
    miss_out = handle_calc_tool_call({"goal": "算总和", "inputs": ["E9"]}, _resolver, deps)
    assert miss_out.tool_reply["ok"] is False
    assert miss_out.tool_reply["status"] == "invalid_input"
    assert miss_out.code_result is None
    assert called_llm["n"] == 0

    # 2. missing_data -> 返回带 hint 与 missing_fields 的结构化回复
    ab_out = handle_calc_tool_call({"goal": "算同比", "inputs": ["E1"]}, _resolver, deps)
    assert ab_out.tool_reply["ok"] is False
    assert ab_out.tool_reply["status"] == "missing_data"
    assert ab_out.tool_reply["missing_fields"] == ["base_2025"]
    assert "base_2025" in ab_out.tool_reply["hint"]
    assert called_llm["n"] == 1

    # 3. 合法 seed_code -> 直接成功
    ok_out = handle_calc_tool_call(
        {
            "goal": "取值",
            "inputs": ["E1"],
            "expected": {"v": "number"},
            "seed_code": "result = {'v': E1[0]['v']}",
        },
        _resolver,
        deps,
    )
    assert ok_out.tool_reply["ok"] is True
    assert ok_out.tool_reply["result"] == {"v": 10}
    assert ok_out.code_result is not None and ok_out.code_result.ok


def test_message_pruning_preserves_openai_tool_call_pairing():
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
    ]
    for i in range(1, 6):
        msgs.append(_tool_call_msg("exec_python", {"code": f"bad_{i}"}, call_id=f"tc_{i}"))
        msgs.append({"role": "tool", "tool_call_id": f"tc_{i}", "name": "exec_python", "content": f"err_{i}"})

    pruned = _prune_messages(msgs, keep_recent_turns=2)
    assert pruned[0]["role"] == "system"
    assert pruned[1]["role"] == "user"
    assert pruned[2]["role"] == "user"
    assert "早期尝试 #1" in pruned[2]["content"]
    assert "早期尝试 #3" in pruned[2]["content"]
    # 验证每个 tool 消息都严格紧跟对应 assistant(tool_calls)
    for idx, m in enumerate(pruned):
        if m.get("role") == "tool":
            prev = pruned[idx - 1]
            assert prev.get("role") == "assistant"
            ids = {tc["id"] for tc in prev.get("tool_calls") or []}
            assert m["tool_call_id"] in ids
    # 最近两轮（tc_4, tc_5）完整保留
    kept_ids = [m["tool_call_id"] for m in pruned if m.get("role") == "tool"]
    assert kept_ids == ["tc_4", "tc_5"]


def test_invalid_inputs_return_structured_status_without_raising(tmp_path, code_sandbox_backend):
    deps = CodeAgentDeps(llm_fn=_make_scripted_llm([]), backend=code_sandbox_backend, trace_dir=tmp_path)

    r1 = run_code_task(CodeTask(goal="", inputs={"E1": DatasetRef(rows=[{"a": 1}])}), deps)
    assert r1.status == "invalid_input"

    r2 = run_code_task(CodeTask(goal="算", mode="verify", inputs={"E1": DatasetRef(rows=[{"a": 1}])}), deps)
    assert r2.status == "invalid_input"

    r3 = run_code_task(CodeTask(goal="算", inputs={"E1": DatasetRef(rows=[])}), deps)
    assert r3.status == "invalid_input"


def test_output_spec_aliases_and_nested_objects():
    """验证 OutputSpec 兼容 array/dict/float 别名与嵌套对象推导。"""
    spec = OutputSpec.from_raw({
        "ridge": [{"lambda": "float", "rmse": "number"}],
        "weights": {"bdi_lag1": "float", "bci": "float"},
        "best_lambda": "float",
        "items": {"type": "array"},
        "meta": {"type": "dict"},
        "n": "int",
    })
    by_name = {f.name: f.type for f in spec.fields}
    assert by_name == {
        "ridge": "list",
        "weights": "object",
        "best_lambda": "number",
        "items": "list",
        "meta": "object",
        "n": "integer",
    }

    # 列表形态单键简写（无 name 键）也能无错解析
    spec_list = OutputSpec.from_raw({"fields": [{"weights": {"bdi_lag1": "number"}}, {"ridge": "array"}]})
    assert {f.name: f.type for f in spec_list.fields} == {"weights": "object", "ridge": "list"}


# ==================== 10. code-sandbox RPC 端到端与 fail-closed 唯一后端 ====================


def test_docker_sandbox_server_and_backend_end_to_end(tmp_path, monkeypatch):
    """零 Docker 守护进程即可端到端验证 code-sandbox：真实 HTTP RPC + 隔离子进程 + CodeAgent 子图。"""
    import threading
    from src.codeagent import sandbox_server

    token = "tok-e2e-sandbox-secret-987654321"
    srv = sandbox_server.create_server("127.0.0.1", 0, token=token)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        base_url = f"http://127.0.0.1:{port}"
        backend = DockerSandboxBackend(base_url=base_url, token=token)
        cap = backend.capabilities()
        assert cap.name == "docker_code_sandbox"
        assert cap.allows_import is True
        assert cap.limits["default_timeout_s"] == 25.0

        # 1. 支持完整 Python 语法（import / while / class / try-except / 位运算）+ 预置贸易算子 + E1 别名
        script_full = """
import math, random, datetime
class Acc:
    def __init__(self):
        self.s = 0.0
    def add(self, v):
        self.s += v
acc = Acc()
i = 0
while i < len(E1):
    acc.add(E1[i]['v'])
    i += 1
try:
    _ = 1 / 0
except ZeroDivisionError:
    caught = True
print("debug line from docker worker")
result = {
    "total": acc.s,
    "mom_pct": round(pct_change(E1[-1]['v'], E1[0]['v']), 2),
    "xor_check": (5 ^ 3),
    "caught": caught,
    "date_iso": datetime.date(2026, 12, 24).isoformat(),
}
"""
        ok_out = backend.execute(script_full, {"E1": [{"v": 100.0}, {"v": 125.0}]}, timeout_s=5.0)
        assert ok_out.ok is True
        assert ok_out.result == {
            "total": 225.0,
            "mom_pct": 25.0,
            "xor_check": 6,
            "caught": True,
            "date_iso": "2026-12-24",
        }
        assert ok_out.stdout == ["debug line from docker worker"]

        # 2. 拒绝 NaN/Inf
        nan_res = backend.execute("import math\nresult = {'x': math.nan}", {}, timeout_s=3.0)
        assert nan_res.ok is False
        assert "NaN" in nan_res.error_message or "非有限" in nan_res.error_message

        # 3. 语法错误与运行期错误携带精确行号
        syn_res = backend.execute("x = 1\nif True\n    y = 2", {}, timeout_s=3.0)
        assert syn_res.ok is False and syn_res.error_type == "syntax" and syn_res.error_lineno == 2

        rt_res = backend.execute("x = 1\ny = E1[0]['missing_col']\nresult = {'y': y}", {"E1": [{"v": 1}]}, timeout_s=3.0)
        assert rt_res.ok is False and rt_res.error_type == "runtime" and rt_res.error_lineno == 2

        # 4. 墙钟超时强杀死循环
        to_res = backend.execute("while True:\n    pass\nresult = {'v': 1}", {}, timeout_s=0.6)
        assert to_res.ok is False and to_res.error_type == "timeout"

        # 5. 接入 CodeAgent StateGraph 端到端跑通（首轮写错列名 -> 第二轮用 import 修复成功）
        calls: list[dict[str, Any]] = []
        llm = _make_scripted_llm(
            [
                _tool_call_msg(
                    "exec_python",
                    {"code": "import math\nresult = {'val': E1[0]['bad_col']}", "method_note": "初算"},
                    call_id="d1",
                ),
                _tool_call_msg(
                    "exec_python",
                    {
                        "code": "import math\nresult = {'val': round(math.sqrt(E1[0]['v']), 2)}",
                        "method_note": "用 math.sqrt 计算平方根",
                    },
                    call_id="d2",
                ),
            ],
            recorded_calls=calls,
        )
        task = CodeTask(
            goal="计算 E1 首行 v 的平方根",
            inputs={"E1": DatasetRef(rows=[{"v": 144.0}])},
            expected=OutputSpec(fields=(FieldSpec(name="val", type="number"),)),
            task_id="docker_e2e",
        )
        res = run_code_task(task, CodeAgentDeps(llm_fn=llm, backend=backend, trace_dir=tmp_path))
        assert res.ok is True
        assert res.attempts == 2
        assert res.result == {"val": 12.0}
        assert "允许 import" in calls[0]["messages"][0]["content"]

        # 6. resolve_default_backend 始终返回唯一的 DockerSandboxBackend（无任何 AST 开关）
        monkeypatch.setenv("TPA_CODE_SANDBOX_URL", base_url)
        monkeypatch.setenv("TPA_SANDBOX_TOKEN", token)
        resolved = resolve_default_backend()
        assert isinstance(resolved, DockerSandboxBackend)
        probe_out = resolved.execute("result = {'ok_num': 7}", {}, timeout_s=3.0)
        assert probe_out.ok is True and probe_out.result == {"ok_num": 7}
    finally:
        srv.shutdown()
        srv.server_close()


def test_docker_sandbox_backend_fail_closed_no_silent_fallback(monkeypatch):
    """未配置凭证或容器不可达时，默认后端必须严格 fail-closed 返回 backend 错误，绝不静默降级。"""
    monkeypatch.delenv("TPA_CODE_SANDBOX_URL", raising=False)
    monkeypatch.delenv("TPA_SANDBOX_TOKEN", raising=False)
    default_bk = resolve_default_backend()
    assert isinstance(default_bk, DockerSandboxBackend)

    r0 = default_bk.execute("result = {'v': 1}", {}, timeout_s=2.0)
    assert r0.ok is False
    assert r0.error_type == "backend"
    assert r0.backend == "docker_code_sandbox"
    assert "fail-closed" in r0.error_message

    # 容器不可达（关闭端口）-> 返回 backend 错误且不泄露 Token
    dead = DockerSandboxBackend(base_url="http://127.0.0.1:1", token="tok-dead-1234567890", probe_health=False)
    r2 = dead.execute("result = {'v': 1}", {}, timeout_s=1.0)
    assert r2.ok is False
    assert r2.error_type == "backend"
    assert r2.backend == "docker_code_sandbox"
    assert "tok-dead-1234567890" not in r2.error_message


def test_codeagent_interleaved_reasoning_preserved_in_cycle_and_isolated_on_exit(
    tmp_path, code_sandbox_backend,
):
    """验证 CodeAgent 排错周期内自适应保留思考链（仅限本周期私有 messages），出子图绝不泄露。"""
    thinking_sentinel = "CODEAGENT_INTERNAL_THINKING_STEP1_XYZ"
    calls: list[dict[str, Any]] = []

    msg1 = _tool_call_msg(
        "exec_python",
        {"code": "result = {'val': E1[0]['wrong_col']}", "method_note": "初试"},
        call_id="r_1",
    )
    msg1["reasoning"] = f"{thinking_sentinel}: 先读 wrong_col 验证列名"
    msg2 = _tool_call_msg(
        "exec_python",
        {"code": "result = {'val': E1[0]['v'] * 3}", "method_note": "改用正确列 v"},
        call_id="r_2",
    )
    # 模拟第 2 轮无思考内容（非思考模型场景）

    llm = _make_scripted_llm([msg1, msg2], recorded_calls=calls)
    task = CodeTask(
        goal="将 v 乘以 3",
        inputs={"E1": DatasetRef(rows=[{"v": 9}])},
        expected=OutputSpec(fields=(FieldSpec(name="val", type="integer"),)),
        task_id="interleaved_ca",
    )
    res = run_code_task(task, CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, trace_dir=tmp_path))

    assert res.ok is True
    assert res.result == {"val": 27}
    # 第 2 次 LLM 调用收到了第 1 次 assistant 消息里原样保留的 reasoning_content
    prior_assistants = [m for m in calls[1]["messages"] if m.get("role") == "assistant"]
    assert len(prior_assistants) == 1
    assert prior_assistants[0].get("reasoning_content") == msg1["reasoning"]
    # 出子图后 CodeResult 绝不泄露私有思考链
    assert thinking_sentinel not in json.dumps(res.__dict__, ensure_ascii=False, default=str)


def test_error_enrichment_module_attr_and_no_tool_streak_reset(tmp_path, code_sandbox_backend):
    """验证 CPython 模块属性报错近似名建议，以及中间有效 tool_call 会重置 no_tool_streak。"""
    from src.codeagent.backend import ExecOutcome
    from src.codeagent.errors import enrich_exec_error

    cap = code_sandbox_backend.capabilities()
    enriched = enrich_exec_error(
        ExecOutcome(
            ok=False,
            error_type="runtime",
            error_message="AttributeError: module 'math' has no attribute 'sqr'",
            error_lineno=1,
            backend=cap.name,
        ),
        code="result = {'v': math.sqr(9)}",
        capabilities=cap,
        input_columns={"E1": ["v"]},
    )
    assert "math.sqrt" in (enriched.get("suggestions") or [])

    # 顺序：第 1 轮无工具 -> 第 2 轮非法参数工具调用（应重置 no_tool_streak）-> 第 3 轮无工具（仅计第 1 次）-> 第 4 轮正常执行成功
    llm = _make_scripted_llm(
        [
            {"role": "assistant", "content": "先说一句话不调工具"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "bad_1",
                        "type": "function",
                        "function": {"name": "exec_python", "arguments": "{not-json"},
                    }
                ],
            },
            {"role": "assistant", "content": "再次口头回复"},
            _tool_call_msg(
                "exec_python",
                {"code": "result = {'val': E1[0]['v'] + 1}", "method_note": "加 1"},
                call_id="ok_1",
            ),
        ]
    )
    task = CodeTask(
        goal="v 加 1",
        inputs={"E1": DatasetRef(rows=[{"v": 41}])},
        expected=OutputSpec(fields=(FieldSpec(name="val", type="integer"),)),
        task_id="streak_reset",
    )
    res = run_code_task(task, CodeAgentDeps(llm_fn=llm, backend=code_sandbox_backend, trace_dir=tmp_path))
    assert res.ok is True
    assert res.result == {"val": 42}


