"""阶段五 Langfuse v4（原生 OTLP/HTTP JSON）可观测与评测看板 0-Token 确定性回归单测。

覆盖：
  1. 默认关闭零开销（未配 3 项环境变量时零 HTTP、零后台线程）；
  2. 全链路 OTLP v4 嵌套瀑布流（32 位 hex traceId / 16 位 hex spanId / x-langfuse-ingestion-version: 4 /
     原生 agent·chain·tool 语义类型 / 节点入场切片与 State Delta / CodeAgent 失败脚本仅进子 Span 零泄露）；
  3. 统一 LLM 层（call_openai_tools）自动上报 generation Span、reasoning_content、usage_details 与 HTTP 400 剥离；
  4. 边运行边增量异步上报（Trace 尚未结束时已完成节点 Span 即实时推送至 OTLP 端点）；
  5. 严格 Fail-Open（端口拒连 / 超时 / HTTP 500 绝不拖垮主流程）；
  6. 纵深密钥脱敏（截断边界前置脱敏，全链路 OTLP 与 Score 载荷零明文密钥泄露）；
  7. V2 离线评测 Dataset / Dataset-Items / v4 原生 OTLP Experiment 属性 / Scores / Pairwise 与抑制；
  8. 每日编排 orchestrator_daily Trace 与 cli check Langfuse v4 状态展示（不打印密钥）。
"""
from __future__ import annotations

import base64
from datetime import date
import json
from pathlib import Path
import sqlite3
import time
from typing import Any

import httpx
import pytest

from src import cli, config, registry
from src.codeagent import CodeAgentDeps, CodeTask, DatasetRef, FieldSpec, OutputSpec, run_code_task
from src.llm import provider
from src.mcp import AtomicToolkit
from src.observability import langfuse as lf
from src.orchestrator import run_orchestrator
from src.research.agent import ResearchTurnResult
from src.research.evals import JudgeConfig, parse_candidate_spec, run_evaluation
from src.research.graph import run_research_graph


@pytest.fixture(autouse=True)
def _clean_langfuse_state(monkeypatch):
    """确保每个单测前后彻底重置 Langfuse 客户端与环境变量，互不串扰。"""
    lf.reset_client()
    for var in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    yield
    lf.reset_client()


def _make_capture_client(
    captured: list[dict[str, Any]],
    *,
    async_flush: bool = False,
    flush_interval_s: float = 0.05,
    status_code: int = 200,
    exc_to_raise: Exception | None = None,
    public_key: str = "pk-lf-test-pub-123456",
    secret_key: str = "sk-lf-test-sec-9876543210abcdef",
) -> lf.LangfuseClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        if exc_to_raise is not None:
            raise exc_to_raise
        raw_body = request.content.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw_body) if raw_body else {}
        except ValueError:
            parsed = {"_raw": raw_body}
        captured.append(
            {
                "method": request.method,
                "path": request.url.path,
                "auth": request.headers.get("authorization", ""),
                "ingestion_ver": request.headers.get("x-langfuse-ingestion-version", ""),
                "raw": raw_body,
                "json": parsed,
            }
        )
        if request.url.path == "/api/public/v2/datasets" and status_code == 200:
            return httpx.Response(200, json={"id": "ds-uuid-v4-001", "name": parsed.get("name", "")})
        return httpx.Response(status_code, json={"status": "ok"})

    client = lf.LangfuseClient(
        host="http://langfuse.test.local:3000",
        public_key=public_key,
        secret_key=secret_key,
        async_flush=async_flush,
        flush_interval_s=flush_interval_s,
        transport=httpx.MockTransport(_handler),
        cooldown_s=0.0 if exc_to_raise is None else 30.0,
    )
    lf.configure_client(client)
    return client


def _init_mini_db(db_path: Path, runtime_root: Path) -> None:
    import sys

    if str(runtime_root) not in sys.path:
        sys.path.insert(0, str(runtime_root))
    from tp import db

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    db.ensure_schema(conn)
    conn.execute(
        "INSERT INTO chokepoints_daily VALUES('2026-12-20','chokepoint6','Bab el-Mandeb Strait',"
        "10,20,12,2,1,3,1000,2000,1200,200,100,4500)"
    )
    conn.execute("INSERT INTO freight_daily VALUES('BDI','2026-12-18',1850.0)")
    conn.execute("INSERT INTO bond_daily VALUES('UKR2029','2026-12-19',64.5,12.3)")
    conn.execute(
        "INSERT INTO news_event VALUES('n1','2026-12-19T12:00','Black Sea talks',"
        "'黑海谈判','Reuters','reuters.com','https://example.com/n1','grain','黑海','2026-12-20')"
    )
    conn.commit()
    conn.close()


def _collect_otel_spans(captured: list[dict[str, Any]]) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    for req in captured:
        if req["path"] != "/api/public/otel/v1/traces":
            continue
        for rs in req["json"].get("resourceSpans") or ():
            for ss in rs.get("scopeSpans") or ():
                spans.extend(ss.get("spans") or ())
    return spans


def _attrs_dict(span: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in span.get("attributes") or ():
        key = item["key"]
        val = item["value"]
        if "stringValue" in val:
            out[key] = val["stringValue"]
        elif "intValue" in val:
            out[key] = int(val["intValue"])
        elif "doubleValue" in val:
            out[key] = float(val["doubleValue"])
        elif "boolValue" in val:
            out[key] = bool(val["boolValue"])
        elif "arrayValue" in val:
            out[key] = [v.get("stringValue") for v in val["arrayValue"].get("values") or ()]
    return out


# ==================== 1. 默认关闭零开销 ====================


def test_langfuse_disabled_by_default_zero_http_and_zero_threads(monkeypatch, tmp_path, runtime_root):
    """未配置 LANGFUSE 3 项环境变量时，绝不建 httpx.Client、绝不起线程、主流程正常运行。"""
    assert config.langfuse_enabled() is False
    assert lf.is_enabled() is False

    # 仅配 2 项也必须保持关闭
    monkeypatch.setenv("LANGFUSE_HOST", "http://127.0.0.1:3000")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-partial")
    assert config.langfuse_enabled() is False
    assert lf.is_enabled() is False
    monkeypatch.delenv("LANGFUSE_HOST")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY")

    def _boom_client(*args, **kwargs):
        raise AssertionError("Langfuse 未启用时禁止构造 httpx.Client")

    monkeypatch.setattr(lf, "_HTTPX_CLIENT_CLS", _boom_client)
    monkeypatch.setattr(lf.httpx, "Client", _boom_client)

    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    _init_mini_db(db_path, runtime_root)
    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 21))

    res = run_research_graph(
        "检查曼德海峡通行量",
        toolkit=tk,
        max_rounds=1,
        planner_llm_fn=lambda p, valid, u: {
            "sub_questions": ["查曼德海峡"],
            "selected_skills": [],
            "rationale": "直接查表",
        },
        gather_llm_fn=lambda msgs, tools, u: (
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "query_db",
                            "arguments": json.dumps({"sql": "SELECT date, n_total FROM chokepoints_daily"}),
                        },
                    }
                ],
            }
            if len(msgs) == 2
            else {"role": "assistant", "content": "查证完成 [E1]"}
        ),
        synthesize_llm_fn=lambda msgs, u: {
            "role": "assistant",
            "content": "曼德海峡 2026-12-20 通行 10 艘 [E1]。",
            "finish_reason": "stop",
        },
        critic_llm_fn=lambda p, u: {"verdict": "pass", "feedback": [], "summary": "通过"},
    )
    assert res.ok is True
    assert lf.flush() == 0


# ==================== 2. 全链路 OTLP v4 嵌套瀑布流 + State Delta + CodeAgent 隔离 ====================


def test_full_nested_waterfall_research_tools_codeagent_and_zero_leakage(
    tmp_path, runtime_root, code_sandbox_backend,
):
    """验证 OTLP v4 全链路父子链、v4 语义类型、节点入场/State Delta，以及 CodeAgent 失败脚本零泄露。"""
    captured: list[dict[str, Any]] = []
    pk, sk = "pk-lf-waterfall-pub", "sk-lf-waterfall-sec-1234567890"
    _make_capture_client(captured, async_flush=False, public_key=pk, secret_key=sk)

    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    _init_mini_db(db_path, runtime_root)
    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 21))

    failed_sentinel = "SENTINEL_FAILED_CODEAGENT_SCRIPT_9911"
    gather_turns = {"n": 0}
    ca_turns = {"n": 0}
    critic_turns = {"n": 0}

    def _planner(payload, valid_skills, usage):
        usage["prompt_tokens"] += 100
        usage["completion_tokens"] += 40
        usage["total_tokens"] += 140
        usage["calls"] += 1
        if payload["round"] == 1:
            return {
                "sub_questions": ["查海峡通行量并计算翻倍值"],
                "selected_skills": ["maritime-chokepoints"] if "maritime-chokepoints" in valid_skills else [],
                "rationale": "首轮查海运表",
            }
        return {
            "sub_questions": ["补查黑海新闻"],
            "selected_skills": [],
            "rationale": "响应审校补查新闻",
        }

    def _gather(messages, tools, usage):
        gather_turns["n"] += 1
        usage["prompt_tokens"] += 120
        usage["completion_tokens"] += 50
        usage["total_tokens"] += 170
        usage["calls"] += 1
        if gather_turns["n"] == 1:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "g_sql_1",
                        "type": "function",
                        "function": {
                            "name": "query_db",
                            "arguments": json.dumps({"sql": "SELECT date, n_total FROM chokepoints_daily"}),
                        },
                    }
                ],
            }
        if gather_turns["n"] == 2:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "g_calc_1",
                        "type": "function",
                        "function": {
                            "name": "run_calc_task",
                            "arguments": json.dumps(
                                {
                                    "goal": "计算 n_total 翻倍值",
                                    "inputs": ["E1"],
                                    "expected": {"fields": [{"name": "doubled", "type": "number"}]},
                                }
                            ),
                        },
                    }
                ],
            }
        if gather_turns["n"] == 3:
            return {"role": "assistant", "content": "R1 查证交接：[E1] 海峡，[E2] 翻倍值。"}
        if gather_turns["n"] == 4:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "g_txt_1",
                        "type": "function",
                        "function": {
                            "name": "search_texts",
                            "arguments": json.dumps({"source": "news", "query": "Black Sea"}),
                        },
                    }
                ],
            }
        return {"role": "assistant", "content": "R2 补查完成：[E3] 新闻。"}

    def _codeagent_llm(messages, tools, usage, *, timeout_s=60.0):
        ca_turns["n"] += 1
        usage["prompt_tokens"] += 80
        usage["completion_tokens"] += 30
        usage["total_tokens"] += 110
        usage["calls"] += 1
        if ca_turns["n"] == 1:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "ca_1",
                        "type": "function",
                        "function": {
                            "name": "exec_python",
                            "arguments": json.dumps(
                                {
                                    "code": f"# {failed_sentinel}\nresult = {{'doubled': E1[0]['no_such_col'] * 2}}",
                                    "method_note": "首版误用列名",
                                }
                            ),
                        },
                    }
                ],
            }
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "ca_2",
                    "type": "function",
                    "function": {
                        "name": "exec_python",
                        "arguments": json.dumps(
                            {
                                "code": "result = {'doubled': E1[0]['n_total'] * 2}",
                                "method_note": "修正列名为 n_total",
                            }
                        ),
                    },
                }
            ],
        }

    def _synth(messages, usage):
        usage["prompt_tokens"] += 150
        usage["completion_tokens"] += 60
        usage["total_tokens"] += 210
        usage["calls"] += 1
        return {
            "role": "assistant",
            "content": "2026-12-20 曼德海峡通行 10 艘 [E1]，翻倍值为 20 [E2]。",
            "finish_reason": "stop",
        }

    def _critic(payload, usage):
        critic_turns["n"] += 1
        usage["prompt_tokens"] += 90
        usage["completion_tokens"] += 30
        usage["total_tokens"] += 120
        usage["calls"] += 1
        if critic_turns["n"] == 1:
            return {"verdict": "revise", "feedback": ["请补查黑海相关新闻"], "summary": "缺新闻佐证"}
        return {"verdict": "pass", "feedback": [], "summary": "证据完备通过"}

    res = run_research_graph(
        "检查曼德海峡通行量并计算翻倍值",
        toolkit=tk,
        max_rounds=2,
        calc_backend=code_sandbox_backend,
        planner_llm_fn=_planner,
        gather_llm_fn=_gather,
        synthesize_llm_fn=_synth,
        critic_llm_fn=_critic,
        codeagent_llm_fn=_codeagent_llm,
    )
    assert res.ok is True
    assert res.rounds == 2

    # 1. 验证全部 OTLP 请求均走 /api/public/otel/v1/traces、Basic Auth 与 x-langfuse-ingestion-version: 4
    expected_auth = "Basic " + base64.b64encode(f"{pk}:{sk}".encode("utf-8")).decode("ascii")
    otel_reqs = [r for r in captured if r["path"] == "/api/public/otel/v1/traces"]
    assert otel_reqs
    assert all(r["auth"] == expected_auth and r["ingestion_ver"] == "4" for r in otel_reqs)

    # 2. 解析全部 OTLP Span，验证标准 32 位 hex traceId、16 位 hex spanId 与时间戳
    spans = _collect_otel_spans(captured)
    assert len(spans) >= 20
    trace_ids = {s["traceId"] for s in spans}
    assert len(trace_ids) == 1
    root_tid = next(iter(trace_ids))
    assert len(root_tid) == 32 and all(c in "0123456789abcdef" for c in root_tid)
    for sp in spans:
        assert len(sp["spanId"]) == 16 and all(c in "0123456789abcdef" for c in sp["spanId"])
        assert int(sp["endTimeUnixNano"]) >= int(sp["startTimeUnixNano"])

    by_name = {s["name"]: s for s in spans}
    for required_name in (
        "research_graph",
        "plan_and_route[R1]",
        "gather_evidence[R1]",
        "tool:query_db",
        "tool:run_calc_task",
        "codeagent.run_code_task",
        "codeagent.prepare",
        "codeagent.generate#1",
        "codeagent.execute#1",
        "codeagent.generate#2",
        "codeagent.execute#2",
        "codeagent.validate#2",
        "codeagent.finalize",
        "synthesize[R1]",
        "critic_audit[R1]",
        "plan_and_route[R2]",
        "gather_evidence[R2]",
        "tool:search_texts",
        "synthesize[R2]",
        "critic_audit[R2]",
        "finalize",
    ):
        assert required_name in by_name, f"缺少预期 OTLP Span: {required_name}"

    # 3. 验证精确父子链路与 v4 原生 observation.type 语义分类
    root_sp = by_name["research_graph"]
    gather_r1 = by_name["gather_evidence[R1]"]
    calc_tool = by_name["tool:run_calc_task"]
    ca_root = by_name["codeagent.run_code_task"]
    ca_exec1 = by_name["codeagent.execute#1"]

    assert "parentSpanId" not in root_sp
    assert gather_r1["parentSpanId"] == root_sp["spanId"]
    assert calc_tool["parentSpanId"] == gather_r1["spanId"]
    assert ca_root["parentSpanId"] == calc_tool["spanId"]
    assert ca_exec1["parentSpanId"] == ca_root["spanId"]

    assert _attrs_dict(root_sp)["langfuse.observation.type"] == "agent"
    assert _attrs_dict(gather_r1)["langfuse.observation.type"] == "chain"
    assert _attrs_dict(calc_tool)["langfuse.observation.type"] == "tool"
    assert _attrs_dict(ca_root)["langfuse.observation.type"] == "agent"
    assert _attrs_dict(ca_exec1)["langfuse.observation.type"] == "tool"

    # 4. 验证入场 State 切片与 State Delta 变动均清晰入账，且 Trace 标签与名称传播至子 Span
    root_attrs = _attrs_dict(root_sp)
    root_out = json.loads(root_attrs["langfuse.trace.output"])
    assert root_out["ok"] is True and root_out["rounds"] == 2
    assert "research" in root_attrs["langfuse.trace.tags"]

    plan_r2_attrs = _attrs_dict(by_name["plan_and_route[R2]"])
    plan_r2_in = json.loads(plan_r2_attrs["langfuse.observation.input"])
    assert "请补查黑海相关新闻" in plan_r2_in["critic_feedback"]
    assert "E1" in plan_r2_in["existing_evidence_ids"]

    gather_r1_attrs = _attrs_dict(gather_r1)
    gather_r1_out = json.loads(gather_r1_attrs["langfuse.observation.output"])
    assert [e["id"] for e in gather_r1_out["new_evidences"]] == ["E1", "E2"]
    assert "evidences" in gather_r1_attrs["langfuse.observation.metadata.state_delta_keys"]
    assert gather_r1_attrs["langfuse.trace.name"] == "research_graph"

    critic_r1_out = json.loads(_attrs_dict(by_name["critic_audit[R1]"])["langfuse.observation.output"])
    assert critic_r1_out["critic_verdict"] == "revise"

    # 5. CodeAgent 失败脚本哨兵仅在嵌套子 Span 可见，父图结果与步骤零泄露
    exec1_attrs = _attrs_dict(ca_exec1)
    assert failed_sentinel in exec1_attrs["langfuse.observation.input"]
    assert json.loads(exec1_attrs["langfuse.observation.output"])["exec_ok"] is False
    parent_dump = json.dumps(
        {"answer": res.answer, "evidences": res.evidences, "steps": res.steps},
        ensure_ascii=False,
    )
    assert failed_sentinel not in parent_dump


# ==================== 3. provider.py 自动上报 Generation OTLP Span + 400 剥离 ====================


def test_provider_records_generation_with_reasoning_usage_and_400_strip(
    monkeypatch, fake_httpx_client, isolated_store,
):
    """验证统一 LLM 层在活跃 Span 内自动上报 v4 generation OTLP Span（含思考链、usage_details 与 400 剥离）。"""
    captured: list[dict[str, Any]] = []
    _make_capture_client(captured, async_flush=False)
    provider.reset_reasoning_input_cache()

    outcomes = [
        ({"error": {"message": "unknown field reasoning_content"}}, 400, "unknown field reasoning_content"),
        (
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "分析完成",
                            "reasoning_content": "逐步推理过程",
                            "tool_calls": [
                                {
                                    "id": "tc_9",
                                    "type": "function",
                                    "function": {"name": "query_db", "arguments": '{"sql":"SELECT 1"}'},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 210, "completion_tokens": 65, "total_tokens": 275},
            },
            200,
            "",
        ),
    ]
    monkeypatch.setattr(provider.httpx, "Client", fake_httpx_client(outcomes))

    with lf.trace_scope("test_llm_root") as tr:
        with lf.span_scope("gather_step", observation_type="chain") as sp:
            u = provider.new_usage()
            msg = provider.call_openai_tools(
                base_url="https://api.example.invalid/v1",
                api_key="sk-provider-secret-1234567890",
                model="test-think-model",
                messages=[
                    {"role": "system", "content": "sys"},
                    {"role": "assistant", "content": "", "reasoning_content": "prev thought", "tool_calls": []},
                    {"role": "user", "content": "请查数"},
                ],
                tools=[{"type": "function", "function": {"name": "query_db", "parameters": {}}}],
                usage=u,
                label="research_gather_r1_s1",
            )
            assert msg["content"] == "分析完成"
            expected_tid, expected_sid = tr.trace_id, sp.span_id

    spans = _collect_otel_spans(captured)
    gens = [s for s in spans if _attrs_dict(s).get("langfuse.observation.type") == "generation"]
    assert len(gens) == 1
    g = gens[0]
    g_attrs = _attrs_dict(g)
    assert g["traceId"] == expected_tid
    assert g["parentSpanId"] == expected_sid
    assert g["name"] == "research_gather_r1_s1"
    assert g_attrs["langfuse.observation.model.name"] == "test-think-model"
    assert g_attrs["gen_ai.request.model"] == "test-think-model"
    assert json.loads(g_attrs["langfuse.observation.usage_details"]) == {"input": 210, "output": 65, "total": 275}
    assert g_attrs["gen_ai.usage.input_tokens"] == 210
    assert g_attrs["gen_ai.usage.output_tokens"] == 65
    g_out = json.loads(g_attrs["langfuse.observation.output"])
    assert g_out["reasoning_content"] == "逐步推理过程"
    assert g_out["tool_calls"][0]["function"]["name"] == "query_db"
    assert g_attrs["langfuse.observation.metadata.stripped_reasoning_on_400"] is True
    assert g_attrs["langfuse.observation.metadata.attempts"] == 2
    assert "sk-provider-secret" not in json.dumps(g, ensure_ascii=False)


# ==================== 4. 边运行边增量异步上报 ====================


def test_incremental_async_flush_delivers_spans_before_trace_ends():
    """验证异步增量模式：Trace 仍在运行中时，已完成子 Span 即被后台线程实时推送到 OTLP 端点。"""
    captured: list[dict[str, Any]] = []
    _make_capture_client(captured, async_flush=True, flush_interval_s=0.05)

    with lf.trace_scope("live_research_run", input={"question": "live"}):
        with lf.span_scope("plan_and_route[R1]", input={"round": 1}, observation_type="chain") as sp:
            sp.update(output={"sub_questions": ["q1"]})

        # 此时 trace_scope 尚未退出，等待后台线程增量推送已完成子 Span
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            names = [s["name"] for s in _collect_otel_spans(captured)]
            if "plan_and_route[R1]" in names:
                break
            time.sleep(0.02)

        mid_names = [s["name"] for s in _collect_otel_spans(captured)]
        assert "plan_and_route[R1]" in mid_names

    # trace_scope 退出后根 Span 也已同步排空到达
    final_names = [s["name"] for s in _collect_otel_spans(captured)]
    assert "live_research_run" in final_names


# ==================== 5. 严格 Fail-Open 容错 ====================


@pytest.mark.parametrize(
    "status_code,exc",
    [
        (500, None),
        (200, httpx.ConnectError("Connection refused")),
        (200, httpx.ReadTimeout("Timed out")),
    ],
)
def test_langfuse_fail_open_never_breaks_research_or_codeagent(
    status_code, exc, tmp_path, runtime_root, code_sandbox_backend,
):
    """Langfuse 不可达、超时或 HTTP 500 时，主图、CodeAgent 与分数上报必须静默吞错且主流程 ok=True。"""
    captured: list[dict[str, Any]] = []
    client = _make_capture_client(captured, async_flush=False, status_code=status_code, exc_to_raise=exc)

    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    _init_mini_db(db_path, runtime_root)
    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 21))

    res = run_research_graph(
        "检查海峡",
        toolkit=tk,
        max_rounds=1,
        planner_llm_fn=lambda p, v, u: {"sub_questions": ["查海峡"], "selected_skills": [], "rationale": "ok"},
        gather_llm_fn=lambda m, t, u: (
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "query_db", "arguments": '{"sql":"SELECT date, n_total FROM chokepoints_daily"}'},
                    }
                ],
            }
            if len(m) == 2
            else {"role": "assistant", "content": "done"}
        ),
        synthesize_llm_fn=lambda m, u: {"role": "assistant", "content": "结论 2026-12-20 [E1]", "finish_reason": "stop"},
        critic_llm_fn=lambda p, u: {"verdict": "pass", "feedback": [], "summary": "pass"},
    )
    assert res.ok is True

    ca_res = run_code_task(
        CodeTask(
            goal="求和",
            inputs={"E1": DatasetRef(rows=[{"v": 3}, {"v": 7}])},
            expected=OutputSpec(fields=(FieldSpec(name="total", type="integer"),)),
            seed_code="result = {'total': sum(r['v'] for r in E1)}",
        ),
        CodeAgentDeps(llm_fn=lambda *a, **k: {}, backend=code_sandbox_backend, write_trace=False),
    )
    assert ca_res.ok is True
    assert ca_res.result == {"total": 10}
    assert lf.record_score(name="rubric_score", value=0.9, trace_id="0" * 31 + "1") is False
    assert client.error_count >= 1


# ==================== 6. 纵深密钥脱敏 ====================


def test_langfuse_redacts_all_secrets_across_otel_spans_and_scores(
    monkeypatch, code_sandbox_backend,
):
    """在问题、数据集、报错、环境变量与分数备注中注入多类密钥，捕获到的全部 JSON 载荷绝无明文泄露。"""
    ds_key = "sk-deepseek-lf-secret-111122223333"
    sb_tok = "tok-sandbox-lf-secret-444455556666"
    lf_sec = "sk-lf-secret-key-7777888899990000"
    basic_hdr = "Authorization: Basic c2VjcmV0OnB3ZA=="
    monkeypatch.setenv("DEEPSEEK_API_KEY", ds_key)
    monkeypatch.setenv("TPA_SANDBOX_TOKEN", sb_tok)
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", lf_sec)

    captured: list[dict[str, Any]] = []
    _make_capture_client(captured, async_flush=False, secret_key=lf_sec)

    with lf.trace_scope(
        "secret_check",
        input={"question": f"泄露测试 {ds_key} {sb_tok} {lf_sec} {basic_hdr}"},
    ) as tr:
        run_code_task(
            CodeTask(
                goal=f"测试 {ds_key}",
                inputs={"E1": DatasetRef(rows=[{"note": f"row {sb_tok} {lf_sec}"}])},
                expected=OutputSpec(fields=(FieldSpec(name="n", type="integer"),)),
                seed_code="result = {'n': len(E1)}",
            ),
            CodeAgentDeps(llm_fn=lambda *a, **k: {}, backend=code_sandbox_backend, write_trace=False),
        )
        lf.record_generation(
            name="gen_secret",
            model="m",
            start_time=lf.utc_now_ns(),
            input=[{"role": "user", "content": f"prompt {ds_key} {basic_hdr}"}],
            output={"content": f"ans {lf_sec} {sb_tok}"},
            redact_extra=("CUSTOM_INLINE_SECRET_XYZ",),
        )
        tid = tr.trace_id

    lf.record_score(
        name="rubric_score",
        value=1.0,
        trace_id=tid,
        comment=f"comment {ds_key} {lf_sec} {sb_tok}",
    )

    assert len(captured) >= 2
    all_wire_bodies = "\n".join(req["raw"] for req in captured)
    for forbidden in (ds_key, sb_tok, lf_sec, "c2VjcmV0OnB3ZA==", "sk-deepseek-lf", "sk-lf-secret-key"):
        assert forbidden not in all_wire_bodies
    assert "[REDACTED]" in all_wire_bodies


# ==================== 7. V2 离线评测 Dataset / v4 OTLP Experiment / Scores / Pairwise ====================


def test_eval_runner_syncs_langfuse_v4_dataset_experiment_scores_and_respects_disable(
    tmp_path, runtime_root, monkeypatch,
):
    """验证 V2 评测运行器正确上报 Dataset、Dataset-Items、v4 原生 OTLP Experiment 属性与 Scores，且禁用时零请求。"""
    monkeypatch.setattr(config, "SCRATCH", tmp_path / "scratch")
    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    _init_mini_db(db_path, runtime_root)
    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 21))

    captured: list[dict[str, Any]] = []
    _make_capture_client(captured, async_flush=False)

    def _fake_runner(spec, q, rec_tk):
        return ResearchTurnResult(
            question=q.question,
            answer=f"{spec.name} 报告 [E1]",
            ok=True,
            loaded_skills=list(q.expected_skills),
            evidences=[{"id": "E1", "tool": "query_db", "tables": list(q.required_tables), "is_error": False}],
            steps=[{"tool": "query_db", "arguments": {"sql": "SELECT 1"}, "is_error": False}],
            rounds=1,
            elapsed_s=5.5,
            usage={"prompt_tokens": 500, "completion_tokens": 120, "total_tokens": 620, "calls": 2},
            engine="graph",
        )

    def _fake_judge(payload, usage):
        n_cp = len(payload["question"]["must_check_points"])
        return {
            "claim_audit": [{"claim": "c1", "reasoning": "ok", "verdict": "supported"}],
            "check_points": [{"point": f"p{i}", "reasoning": "ok", "status": "pass"} for i in range(n_cp)],
            "hard_gates": {
                "grounding_ok": {"reasoning": "ok", "verdict": "pass"},
                "cross_source_ok": {"reasoning": "ok", "verdict": "pass"},
                "freshness_and_caveats_ok": {"reasoning": "ok", "verdict": "pass"},
            },
            "major_flaws": [],
            "summary": "全部核查通过",
        }

    def _fake_pw(payload, usage):
        w = "1" if "cand_b" in payload["response_1"] else "2"
        return {
            "response_1_strengths_and_flaws": "r1",
            "response_2_strengths_and_flaws": "r2",
            "comparison_reasoning": "cand_b 胜",
            "winner": w,
        }

    res = run_evaluation(
        candidates=[parse_candidate_spec("cand_a=graph:rounds=1"), parse_candidate_spec("cand_b=graph:rounds=2")],
        ids=["Q01"],
        toolkit=tk,
        judge_config=JudgeConfig(enabled=True, pairwise=True),
        langfuse_dataset="tp-eval-test-ds",
        write_outputs=False,
        runner_fn=_fake_runner,
        judge_llm_fn=_fake_judge,
        pairwise_llm_fn=_fake_pw,
    )

    ds_posts = [r["json"] for r in captured if r["path"] == "/api/public/v2/datasets"]
    item_posts = [r["json"] for r in captured if r["path"] == "/api/public/dataset-items"]
    score_posts = [r["json"] for r in captured if r["path"] == "/api/public/scores"]
    legacy_run_posts = [r for r in captured if r["path"] == "/api/public/dataset-run-items"]

    assert len(ds_posts) == 1 and ds_posts[0]["name"] == "tp-eval-test-ds"
    assert len(item_posts) == 1 and item_posts[0]["id"] == "tp-eval-test-ds:Q01"
    # Langfuse v4 不再调用已弃用的 v3 /api/public/dataset-run-items，改走原生 OTLP langfuse.experiment.* 属性
    assert legacy_run_posts == []

    trace_ids_by_cand = {it["candidate"]: it["langfuse_trace_id"] for it in res["items"]}
    assert set(trace_ids_by_cand.keys()) == {"cand_a", "cand_b"}

    # 验证 OTLP Spans 携带完整 v4 Experiment 属性，且 root_observation_id 严格等于根 Span 的 16-hex spanId
    spans = _collect_otel_spans(captured)
    for cname, tid in trace_ids_by_cand.items():
        c_spans = [s for s in spans if s["traceId"] == tid]
        root_candidates = [s for s in c_spans if "parentSpanId" not in s]
        assert len(root_candidates) == 1
        root_s = root_candidates[0]
        judge_s = next(s for s in c_spans if s["name"] == "eval_judge")
        assert _attrs_dict(judge_s)["langfuse.observation.type"] == "evaluator"
        for sp in c_spans:
            a = _attrs_dict(sp)
            assert a["langfuse.experiment.dataset.id"] == "ds-uuid-v4-001"
            assert a["langfuse.experiment.item.id"] == "tp-eval-test-ds:Q01"
            assert a["langfuse.experiment.item.root_observation_id"] == root_s["spanId"]
            assert a["langfuse.experiment.name"].endswith(f":{cname}")
            assert a["langfuse.environment"] == "eval"
        assert "langfuse.experiment.item.expected_output" in _attrs_dict(root_s)

    score_names_a = {s["name"] for s in score_posts if s["traceId"] == trace_ids_by_cand["cand_a"]}
    for expected_score in (
        "skill_f1",
        "table_coverage",
        "tool_error_rate",
        "valid_citation_rate",
        "rubric_score",
        "task_pass",
        "claim_support_rate",
        "elapsed_s",
        "total_tokens",
        "pairwise_win",
        "pairwise_position_consistent",
    ):
        assert expected_score in score_names_a, f"缺少 Langfuse Score: {expected_score}"

    pw_scores = {s["traceId"]: s["value"] for s in score_posts if s["name"] == "pairwise_win"}
    assert pw_scores[trace_ids_by_cand["cand_b"]] == 1.0
    assert pw_scores[trace_ids_by_cand["cand_a"]] == 0.0

    # enable_langfuse=False 必须彻底静默，零请求发出
    before_cnt = len(captured)
    res_off = run_evaluation(
        candidates=[parse_candidate_spec("cand_a=graph:rounds=1")],
        ids=["Q01"],
        toolkit=tk,
        judge_config=JudgeConfig(enabled=False),
        enable_langfuse=False,
        write_outputs=False,
        runner_fn=_fake_runner,
    )
    assert len(captured) == before_cnt
    assert "langfuse_trace_id" not in res_off["items"][0]


# ==================== 8. Orchestrator 编排追踪与 cli check ====================


def test_orchestrator_daily_trace_and_cli_check_redacts_langfuse_secrets(
    monkeypatch, isolated_store, capsys,
):
    """验证每日编排图上报 orchestrator_daily OTLP Trace + 节点 Span，且 cli check 永不打印 Langfuse 密钥。"""
    captured: list[dict[str, Any]] = []
    lf_sec = "sk-lf-clicheck-secret-9988776655"
    _make_capture_client(captured, async_flush=False, secret_key=lf_sec)

    fmap = {t: "2026-12-20" for t in registry.CADENCE}
    final = run_orchestrator(
        today="2026-12-20",
        dry_run=True,
        use_llm_plan=False,
        run_extract=False,
        freshness_map=fmap,
        pending_extracts={},
        recent_failures=set(),
        wasde_dates=[],
        write_report=False,
    )
    assert final["plan"]["planner_mode"] == "deterministic"

    spans = _collect_otel_spans(captured)
    span_names = {s["name"] for s in spans}
    assert {
        "orchestrator_daily",
        "orchestrator.observe_context",
        "orchestrator.select_skills",
        "orchestrator.step_summarize",
    }.issubset(span_names)

    lf.reset_client()
    monkeypatch.setenv("LANGFUSE_HOST", "http://user:pwd@host.docker.internal:3000")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-pub-12345")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", lf_sec)
    cli.cmd_check(None)
    out = capsys.readouterr().out
    assert "Langfuse 可观测" in out and "已启用" in out and "v4 OTLP/HTTP" in out
    assert "host.docker.internal:3000" in out
    assert lf_sec not in out and "user:pwd" not in out

    monkeypatch.delenv("LANGFUSE_SECRET_KEY")
    cli.cmd_check(None)
    out_off = capsys.readouterr().out
    assert "未配置(关闭" in out_off
