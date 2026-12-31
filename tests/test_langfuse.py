"""阶段五 Langfuse 官方 SDK (v5 / OpenTelemetry 原生) 可观测与评测看板 0-Token 确定性回归单测。

覆盖：
  1. 默认关闭零开销（未配 3 项环境变量时绝不实例化官方 SDK、零线程、零 HTTP）；
  2. 全链路官方 SDK OTel 4 层嵌套瀑布流（32 位 hex trace_id / 16 位 hex span_id /
     原生 agent·chain·tool 语义类型 / 节点入场切片与 State Delta / 动态 Tags / CodeAgent 失败脚本零泄露）；
  3. 统一 LLM 层（call_openai_tools）经 `generation_scope` 自动上报 generation Span、思考链、usage_details 与 400 剥离；
  4. 官方 `LangfuseSpanProcessor` 边运行边增量异步上报（Trace 尚未结束时已完成子 Span 即实时导出）；
  5. 严格 Fail-Open（Exporter 失败 / 连接拒连 / 超时 / HTTP 500 绝不拖垮主流程）；
  6. 纵深密钥脱敏（`mask` 前置脱敏 + `mask_otel_spans` 导出期 OTel 兜底脱敏，Span 与 Score 载荷零明文泄露）；
  7. V2 离线评测 Dataset / Dataset-Items / v4·v5 原生 OTLP Experiment 属性 / Scores / Pairwise 与抑制；
  8. 每日编排 orchestrator_daily Trace 与 cli check Langfuse 状态展示（不打印密钥）。
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import date
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Sequence

import httpx
from langfuse import Langfuse
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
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


class _FailingSpanExporter(SpanExporter):
    """模拟 OTLP Span 导出网络失败/服务端 500 的测试 Exporter。"""

    def __init__(self, exc: Exception | None = None) -> None:
        self.exc = exc
        self.attempts = 0

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.attempts += 1
        if self.exc is not None:
            raise self.exc
        return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        pass


@dataclass
class _CaptureHarness:
    client: Langfuse
    exporter: InMemorySpanExporter | _FailingSpanExporter
    http_reqs: list[dict[str, Any]] = field(default_factory=list)
    http_client: httpx.Client | None = None

    def spans(self) -> list[ReadableSpan]:
        if isinstance(self.exporter, InMemorySpanExporter):
            return list(self.exporter.get_finished_spans())
        return []


def _make_capture_harness(
    *,
    flush_interval_s: float = 0.05,
    status_code: int = 200,
    exc_to_raise: Exception | None = None,
    public_key: str = "pk-lf-test-pub-123456",
    secret_key: str = "sk-lf-test-sec-9876543210abcdef",
) -> _CaptureHarness:
    captured: list[dict[str, Any]] = []
    failing = exc_to_raise is not None or status_code >= 400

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
                "raw": raw_body,
                "json": parsed,
            }
        )
        if status_code >= 400:
            return httpx.Response(status_code, json={"error": "simulated failure"})
        if request.url.path == "/api/public/v2/datasets":
            return httpx.Response(
                200,
                json={
                    "id": "ds-uuid-v4-001",
                    "name": parsed.get("name", ""),
                    "projectId": "proj-test-001",
                    "description": parsed.get("description"),
                    "metadata": parsed.get("metadata"),
                    "createdAt": "2026-12-27T00:00:00Z",
                    "updatedAt": "2026-12-27T00:00:00Z",
                },
            )
        if request.url.path == "/api/public/dataset-items":
            return httpx.Response(
                200,
                json={
                    "id": parsed.get("id", "item-001"),
                    "status": "ACTIVE",
                    "datasetId": "ds-uuid-v4-001",
                    "datasetName": parsed.get("datasetName", ""),
                    "input": parsed.get("input"),
                    "expectedOutput": parsed.get("expectedOutput"),
                    "metadata": parsed.get("metadata"),
                    "sourceTraceId": None,
                    "sourceObservationId": None,
                    "mediaReferences": [],
                    "createdAt": "2026-12-27T00:00:00Z",
                    "updatedAt": "2026-12-27T00:00:00Z",
                },
            )
        if request.url.path == "/api/public/scores":
            count = len(parsed) if isinstance(parsed, list) else 1
            return httpx.Response(201, json={"ids": [f"sc-{i}" for i in range(count)]})
        return httpx.Response(status_code, json={"status": "ok"})

    exporter: InMemorySpanExporter | _FailingSpanExporter = (
        _FailingSpanExporter(exc=exc_to_raise) if failing else InMemorySpanExporter()
    )
    http_client = httpx.Client(transport=httpx.MockTransport(_handler), trust_env=False)
    lf._register_extra_secrets((secret_key,))
    client = Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url="http://langfuse.test.local:3000",
        timeout=2,
        flush_at=10,
        flush_interval=flush_interval_s,
        httpx_client=http_client,
        tracer_provider=TracerProvider(),
        span_exporter=exporter,
        mask=lf.build_sdk_mask((secret_key,)),
        mask_otel_spans=lf.build_mask_otel_spans((secret_key,)),
    )
    if failing and getattr(client, "_resources", None) is not None:
        # 避免失败回归用例在 ScoreConsumer 指数退避上白等数秒，仍完整走通真实失败路径
        for consumer in getattr(client._resources, "_score_consumers", ()):
            consumer._max_retries = 1
    lf.configure_client(client)
    return _CaptureHarness(client=client, exporter=exporter, http_reqs=captured, http_client=http_client)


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


def _tid(span: ReadableSpan) -> str:
    return f"{span.context.trace_id:032x}"


def _sid(span: ReadableSpan) -> str:
    return f"{span.context.span_id:016x}"


def _pid(span: ReadableSpan) -> str | None:
    return f"{span.parent.span_id:016x}" if span.parent else None


def _attrs(span: ReadableSpan) -> dict[str, Any]:
    return dict(span.attributes or {})


def _collect_posted_scores(http_reqs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """展开官方 SDK ScoreConsumer 批量提交到 /api/public/scores 的分数列表。"""
    out: list[dict[str, Any]] = []
    for req in http_reqs:
        if req["path"] != "/api/public/scores":
            continue
        payload = req["json"]
        if isinstance(payload, list):
            out.extend(payload)
        elif isinstance(payload, dict):
            out.append(payload)
    return out


# ==================== 1. 默认关闭零开销 ====================


def test_langfuse_disabled_by_default_zero_http_and_zero_threads(monkeypatch, tmp_path, runtime_root):
    """未配置 LANGFUSE 3 项环境变量时，绝不实例化官方 SDK、绝不建连接、主流程正常运行。"""
    assert config.langfuse_enabled() is False
    assert lf.is_enabled() is False

    # 仅配 2 项也必须保持关闭
    monkeypatch.setenv("LANGFUSE_HOST", "http://127.0.0.1:3000")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-partial")
    assert config.langfuse_enabled() is False
    assert lf.is_enabled() is False
    monkeypatch.delenv("LANGFUSE_HOST")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY")

    def _boom_sdk(*args, **kwargs):
        raise AssertionError("Langfuse 未启用时禁止实例化官方 SDK")

    monkeypatch.setattr(lf, "_build_default_sdk_client", _boom_sdk)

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
    assert lf.flush() is False


# ==================== 2. 全链路官方 SDK OTel 嵌套瀑布流 + State Delta + CodeAgent 隔离 ====================


def test_full_nested_waterfall_research_tools_codeagent_and_zero_leakage(
    tmp_path, runtime_root, code_sandbox_backend,
):
    """验证官方 SDK 全链路 4 层嵌套父子链、原生语义类型、节点入场/State Delta，以及 CodeAgent 失败脚本零泄露。"""
    pk, sk = "pk-lf-waterfall-pub", "sk-lf-waterfall-sec-1234567890"
    harness = _make_capture_harness(public_key=pk, secret_key=sk)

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

    spans = harness.spans()
    assert len(spans) >= 20
    trace_ids = {_tid(s) for s in spans}
    assert len(trace_ids) == 1
    root_tid = next(iter(trace_ids))
    assert len(root_tid) == 32 and all(c in "0123456789abcdef" for c in root_tid)
    for sp in spans:
        assert len(_sid(sp)) == 16 and all(c in "0123456789abcdef" for c in _sid(sp))
        assert sp.end_time >= sp.start_time

    by_name = {s.name: s for s in spans}
    for required_name in (
        "research_graph",
        "plan_and_route[R1]",
        "prefetch:table_freshness",
        "prefetch:console_snapshot",
        "tool:load_skill",
        "prefetch:table_schemas_and_samples",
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
        "critic:deterministic_rules",
        "plan_and_route[R2]",
        "gather_evidence[R2]",
        "tool:search_texts",
        "synthesize[R2]",
        "critic_audit[R2]",
        "finalize",
    ):
        assert required_name in by_name, f"缺少预期 OTel Span: {required_name}"

    # 验证 plan_and_route 零黑箱：0-Token 预取与 load_skill 正文、表结构/前 2 行样例均在 Span 可见
    plan_r1 = by_name["plan_and_route[R1]"]
    pf_fresh = by_name["prefetch:table_freshness"]
    pf_snap = by_name["prefetch:console_snapshot"]
    load_sk = by_name["tool:load_skill"]
    pf_tbl = by_name["prefetch:table_schemas_and_samples"]
    det_r1 = by_name["critic:deterministic_rules"]

    for child_plan_sp in (pf_fresh, pf_snap, load_sk, pf_tbl):
        assert _pid(child_plan_sp) == _sid(plan_r1)
        assert _attrs(child_plan_sp)["langfuse.observation.type"] == "tool"
    load_sk_out = json.loads(_attrs(load_sk)["langfuse.observation.output"])
    assert load_sk_out["name"] == "maritime-chokepoints"
    assert len(load_sk_out.get("content") or "") > 100
    pf_tbl_out = json.loads(_attrs(pf_tbl)["langfuse.observation.output"])
    assert "chokepoints_daily" in pf_tbl_out["schemas"]
    assert len(pf_tbl_out["sample_rows"]["chokepoints_daily"]) >= 1
    assert _attrs(det_r1)["langfuse.observation.type"] == "guardrail"
    det_out = json.loads(_attrs(det_r1)["langfuse.observation.output"])
    assert "empty_or_all_error_evidences" in det_out["checked_rules"]

    # 验证精确 4 层父子链路与官方 SDK 原生 observation.type 语义分类
    root_sp = by_name["research_graph"]
    gather_r1 = by_name["gather_evidence[R1]"]
    calc_tool = by_name["tool:run_calc_task"]
    ca_root = by_name["codeagent.run_code_task"]
    ca_exec1 = by_name["codeagent.execute#1"]

    assert _pid(root_sp) is None
    assert _pid(gather_r1) == _sid(root_sp)
    assert _pid(calc_tool) == _sid(gather_r1)
    assert _pid(ca_root) == _sid(calc_tool)
    assert _pid(ca_exec1) == _sid(ca_root)

    assert _attrs(root_sp)["langfuse.observation.type"] == "agent"
    assert _attrs(root_sp)["langfuse.internal.is_app_root"] is True
    assert _attrs(gather_r1)["langfuse.observation.type"] == "chain"
    assert _attrs(calc_tool)["langfuse.observation.type"] == "tool"
    assert _attrs(ca_root)["langfuse.observation.type"] == "agent"
    assert _attrs(ca_exec1)["langfuse.observation.type"] == "tool"

    # 验证入场 State 切片、State Delta 与动态追加 Trace Tags
    root_attrs = _attrs(root_sp)
    root_out = json.loads(root_attrs["langfuse.observation.output"])
    assert root_out["ok"] is True and root_out["rounds"] == 2
    assert "research" in root_attrs["langfuse.trace.tags"]
    assert "skill:maritime-chokepoints" in root_attrs["langfuse.trace.tags"]

    plan_r2_in = json.loads(_attrs(by_name["plan_and_route[R2]"])["langfuse.observation.input"])
    assert "请补查黑海相关新闻" in plan_r2_in["critic_feedback"]
    assert "E1" in plan_r2_in["existing_evidence_ids"]

    gather_r1_attrs = _attrs(gather_r1)
    gather_r1_out = json.loads(gather_r1_attrs["langfuse.observation.output"])
    assert [e["id"] for e in gather_r1_out["new_evidences"]] == ["E1", "E2"]
    assert "evidences" in str(gather_r1_attrs["langfuse.observation.metadata.state_delta_keys"])
    assert gather_r1_attrs["langfuse.trace.name"] == "research_graph"

    critic_r1_out = json.loads(_attrs(by_name["critic_audit[R1]"])["langfuse.observation.output"])
    assert critic_r1_out["critic_verdict"] == "revise"

    # CodeAgent 失败脚本哨兵仅在嵌套子 Span 可见，父图结果与步骤零泄露
    exec1_attrs = _attrs(ca_exec1)
    assert failed_sentinel in exec1_attrs["langfuse.observation.input"]
    assert json.loads(exec1_attrs["langfuse.observation.output"])["exec_ok"] is False
    parent_dump = json.dumps(
        {"answer": res.answer, "evidences": res.evidences, "steps": res.steps},
        ensure_ascii=False,
    )
    assert failed_sentinel not in parent_dump


# ==================== 3. provider.py 自动上报 Generation OTel Span + 400 剥离 ====================


def test_provider_records_generation_with_reasoning_usage_and_400_strip(
    monkeypatch, fake_httpx_client, isolated_store,
):
    """验证统一 LLM 层通过 `generation_scope` 自动上报官方 SDK generation Span（含思考链、usage_details 与 400 剥离）。"""
    harness = _make_capture_harness()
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

    spans = harness.spans()
    gens = [s for s in spans if _attrs(s).get("langfuse.observation.type") == "generation"]
    assert len(gens) == 1
    g = gens[0]
    g_attrs = _attrs(g)
    assert _tid(g) == expected_tid
    assert _pid(g) == expected_sid
    assert g.name == "research_gather_r1_s1"
    assert g.end_time >= g.start_time
    assert g_attrs["langfuse.observation.model.name"] == "test-think-model"
    assert json.loads(g_attrs["langfuse.observation.usage_details"]) == {"input": 210, "output": 65, "total": 275}
    g_out = json.loads(g_attrs["langfuse.observation.output"])
    assert g_out["reasoning_content"] == "逐步推理过程"
    assert g_out["tool_calls"][0]["function"]["name"] == "query_db"
    assert json.loads(str(g_attrs["langfuse.observation.metadata.stripped_reasoning_on_400"])) is True
    assert json.loads(str(g_attrs["langfuse.observation.metadata.attempts"])) == 2
    assert "sk-provider-secret" not in json.dumps(g_attrs, ensure_ascii=False, default=str)


# ==================== 4. 边运行边增量异步上报 ====================


def test_incremental_async_flush_delivers_spans_before_trace_ends():
    """验证官方 SDK BatchSpanProcessor 边运行边增量导出：Trace 尚未退出时已完成子 Span 即已导出。"""
    harness = _make_capture_harness(flush_interval_s=0.05)

    with lf.trace_scope("live_research_run", input={"question": "live"}):
        with lf.span_scope("plan_and_route[R1]", input={"round": 1}, observation_type="chain") as sp:
            sp.update(output={"sub_questions": ["q1"]})

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            names = [s.name for s in harness.spans()]
            if "plan_and_route[R1]" in names:
                break
            time.sleep(0.02)

        assert "plan_and_route[R1]" in [s.name for s in harness.spans()]

    assert "live_research_run" in [s.name for s in harness.spans()]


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
    """Langfuse 不可达、超时或 HTTP 500 时，主图、CodeAgent、Dataset 与 Score 上报均必须静默吞错且主流程 ok=True。"""
    harness = _make_capture_harness(status_code=status_code, exc_to_raise=exc)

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
    assert lf.upsert_dataset("fail-open-ds") is None
    assert lf.upsert_dataset_item(dataset_name="fail-open-ds", item_id="i1", input={"q": "x"}) is False
    lf.record_score(name="rubric_score", value=0.9, trace_id="0" * 31 + "1")
    lf.flush()
    assert isinstance(harness.exporter, _FailingSpanExporter) and harness.exporter.attempts >= 1


# ==================== 6. 纵深密钥脱敏 ====================


def test_langfuse_redacts_all_secrets_across_otel_spans_and_scores(
    monkeypatch, code_sandbox_backend,
):
    """验证官方 SDK `mask` + `mask_otel_spans` 与 REST 前置脱敏：全链路 OTel Span 与 Score 载荷零明文泄露。"""
    ds_key = "sk-deepseek-lf-secret-111122223333"
    sb_tok = "tok-sandbox-lf-secret-444455556666"
    lf_sec = "sk-lf-secret-key-7777888899990000"
    basic_hdr = "Authorization: Basic c2VjcmV0OnB3ZA=="
    inline_sec = "CUSTOM_INLINE_SECRET_XYZ"
    monkeypatch.setenv("DEEPSEEK_API_KEY", ds_key)
    monkeypatch.setenv("TPA_SANDBOX_TOKEN", sb_tok)
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", lf_sec)

    harness = _make_capture_harness(secret_key=lf_sec)

    with lf.trace_scope(
        f"secret_check {ds_key}",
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
            input=[{"role": "user", "content": f"prompt {ds_key} {basic_hdr} {inline_sec}"}],
            output={"content": f"ans {lf_sec} {sb_tok} {inline_sec}"},
            redact_extra=(inline_sec,),
        )
        tid = tr.trace_id

    lf.record_score(
        name="rubric_score",
        value=1.0,
        trace_id=tid,
        comment=f"comment {ds_key} {lf_sec} {sb_tok}",
    )
    lf.flush()

    spans = harness.spans()
    assert len(spans) >= 4
    assert len(harness.http_reqs) >= 1
    all_payloads = "\n".join(
        [
            *(json.dumps({"name": s.name, "attrs": _attrs(s)}, ensure_ascii=False, default=str) for s in spans),
            *(req["raw"] for req in harness.http_reqs),
        ]
    )
    for forbidden in (ds_key, sb_tok, lf_sec, inline_sec, "c2VjcmV0OnB3ZA==", "sk-deepseek-lf", "sk-lf-secret-key"):
        assert forbidden not in all_payloads
    assert "[REDACTED]" in all_payloads


# ==================== 7. V2 离线评测 Dataset / v4·v5 OTLP Experiment / Scores / Pairwise ====================


def test_eval_runner_syncs_langfuse_v4_dataset_experiment_scores_and_respects_disable(
    tmp_path, runtime_root, monkeypatch,
):
    """验证 V2 评测运行器经官方 SDK 上报 Dataset、Dataset-Items、v4·v5 OTLP Experiment 属性与 Scores，且禁用时零请求。"""
    monkeypatch.setattr(config, "SCRATCH", tmp_path / "scratch")
    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    _init_mini_db(db_path, runtime_root)
    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 21))

    pk, sk = "pk-lf-eval-pub", "sk-lf-eval-sec-9876543210"
    harness = _make_capture_harness(public_key=pk, secret_key=sk)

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

    expected_auth = "Basic " + base64.b64encode(f"{pk}:{sk}".encode("utf-8")).decode("ascii")
    assert all(r["auth"] == expected_auth for r in harness.http_reqs)

    ds_posts = [r["json"] for r in harness.http_reqs if r["path"] == "/api/public/v2/datasets"]
    item_posts = [r["json"] for r in harness.http_reqs if r["path"] == "/api/public/dataset-items"]
    score_posts = _collect_posted_scores(harness.http_reqs)
    legacy_run_posts = [r for r in harness.http_reqs if r["path"] == "/api/public/dataset-run-items"]

    assert len(ds_posts) == 1 and ds_posts[0]["name"] == "tp-eval-test-ds"
    assert len(item_posts) == 1 and item_posts[0]["id"] == "tp-eval-test-ds:Q01"
    assert legacy_run_posts == []

    trace_ids_by_cand = {it["candidate"]: it["langfuse_trace_id"] for it in res["items"]}
    assert set(trace_ids_by_cand.keys()) == {"cand_a", "cand_b"}

    spans = harness.spans()
    for cname, tid in trace_ids_by_cand.items():
        c_spans = [s for s in spans if _tid(s) == tid]
        root_candidates = [s for s in c_spans if _pid(s) is None]
        assert len(root_candidates) == 1
        root_s = root_candidates[0]
        judge_s = next(s for s in c_spans if s.name == "eval_judge")
        assert _attrs(judge_s)["langfuse.observation.type"] == "evaluator"
        for sp in c_spans:
            a = _attrs(sp)
            assert a["langfuse.experiment.dataset.id"] == "ds-uuid-v4-001"
            assert a["langfuse.experiment.item.id"] == "tp-eval-test-ds:Q01"
            assert a["langfuse.experiment.item.root_observation_id"] == _sid(root_s)
            assert a["langfuse.experiment.name"].endswith(f":{cname}")
            assert a["langfuse.environment"] == "sdk-experiment"
        assert "langfuse.experiment.item.expected_output" in _attrs(root_s)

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

    # enable_langfuse=False 必须彻底静默，零 Span、零 HTTP 请求发出
    before_http = len(harness.http_reqs)
    before_spans = len(harness.spans())
    res_off = run_evaluation(
        candidates=[parse_candidate_spec("cand_a=graph:rounds=1")],
        ids=["Q01"],
        toolkit=tk,
        judge_config=JudgeConfig(enabled=False),
        enable_langfuse=False,
        write_outputs=False,
        runner_fn=_fake_runner,
    )
    assert len(harness.http_reqs) == before_http
    assert len(harness.spans()) == before_spans
    assert "langfuse_trace_id" not in res_off["items"][0]


# ==================== 8. Orchestrator 编排追踪与 cli check ====================


def test_orchestrator_daily_trace_and_cli_check_redacts_langfuse_secrets(
    monkeypatch, isolated_store, capsys,
):
    """验证每日编排图经官方 SDK 上报 orchestrator_daily Trace + 节点 Span，且 cli check 永不打印 Langfuse 密钥。"""
    lf_sec = "sk-lf-clicheck-secret-9988776655"
    harness = _make_capture_harness(secret_key=lf_sec)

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

    span_names = {s.name for s in harness.spans()}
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


# ==================== 9. 思考/非思考混合模型自适应留存（Langfuse Generation + plan_and_route Span） ====================


def test_langfuse_plan_adaptive_thinking_saves_verbatim_think_and_omits_when_absent(
    monkeypatch, tmp_path, runtime_root, fake_httpx_client, isolated_store,
):
    """验证 Langfuse 在思考模型与非思考模型混用时：
    - R1（思考模型，返回 inline `<think>`）：Generation 的 `content` 不含 `<think>` 与 `rationale`，
      `reasoning_content` 与 `plan_and_route[R1]` 的 `plan_thinking` 均原封不动保存 `<think>` 原文；
    - R2（非思考模型，无 `reasoning_content` 且无 `<think>`）：Generation 不写 `reasoning_content`，
      `plan_and_route[R2]` Span 不写 `plan_thinking`。
    """
    harness = _make_capture_harness()
    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    _init_mini_db(db_path, runtime_root)
    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 21))

    think_r1 = "逐条拆解：\n1. 先查曼德海峡近30天分船型通行量\n2. 再比对 BDI/BDTI"
    outcomes = [
        (
            {
                "choices": [{
                    "message": {
                        "content": (
                            f"<think>\n{think_r1}\n</think>\n"
                            + json.dumps({"sub_questions": ["查曼德海峡通行量"], "selected_skills": []}, ensure_ascii=False)
                        ),
                    }
                }],
                "usage": {"prompt_tokens": 110, "completion_tokens": 45, "total_tokens": 155},
            },
            200,
        ),
        (
            {
                "choices": [{
                    "message": {
                        "content": json.dumps({"sub_questions": ["补查黑海新闻"], "selected_skills": []}, ensure_ascii=False),
                    }
                }],
                "usage": {"prompt_tokens": 130, "completion_tokens": 20, "total_tokens": 150},
            },
            200,
        ),
    ]
    monkeypatch.setattr(provider.httpx, "Client", fake_httpx_client(outcomes))

    gather_n = {"n": 0}
    critic_n = {"n": 0}

    def _gather(msgs, tools, u):
        gather_n["n"] += 1
        u["calls"] += 1
        if gather_n["n"] == 1:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "query_db", "arguments": '{"sql":"SELECT date, n_total FROM chokepoints_daily"}'},
                }],
            }
        return {"role": "assistant", "content": "查证完成 [E1]", "finish_reason": "stop"}

    def _critic(payload, u):
        critic_n["n"] += 1
        u["calls"] += 1
        if critic_n["n"] == 1:
            return {"verdict": "revise", "feedback": ["请补查黑海新闻"], "summary": "缺新闻"}
        return {"verdict": "pass", "feedback": [], "summary": "通过"}

    res = run_research_graph(
        "检查曼德海峡通行量",
        toolkit=tk,
        base_url="https://api.example.invalid/v1",
        api_key="sk-test-mixed-1234567890",
        model="mixed-think-nonthink",
        max_rounds=2,
        stream=False,
        gather_llm_fn=_gather,
        synthesize_llm_fn=lambda m, u: {"role": "assistant", "content": "2026-12-20 曼德海峡通行 10 艘 [E1]。", "finish_reason": "stop"},
        critic_llm_fn=_critic,
    )
    assert res.ok is True
    assert res.rounds == 2

    by_name = {s.name: s for s in harness.spans()}

    # R1（思考模型）：Generation 与 Span 均原样保留 <think> 内容，且 content 中无 rationale / <think>
    gen_r1_out = json.loads(_attrs(by_name["research_plan_r1"])["langfuse.observation.output"])
    assert gen_r1_out["reasoning_content"] == think_r1
    assert "<think>" not in gen_r1_out["content"]
    assert "rationale" not in json.loads(gen_r1_out["content"])

    span_r1_out = json.loads(_attrs(by_name["plan_and_route[R1]"])["langfuse.observation.output"])
    assert span_r1_out["plan_thinking"] == think_r1
    assert "plan_rationale" not in span_r1_out

    # R2（非思考模型）：Generation 无 reasoning_content，Span 无 plan_thinking
    gen_r2_out = json.loads(_attrs(by_name["research_plan_r2"])["langfuse.observation.output"])
    assert "reasoning_content" not in gen_r2_out
    assert "rationale" not in json.loads(gen_r2_out["content"])

    span_r2_out = json.loads(_attrs(by_name["plan_and_route[R2]"])["langfuse.observation.output"])
    assert "plan_thinking" not in span_r2_out
    assert "plan_rationale" not in span_r2_out


# ==================== 10. Langfuse 工具 Schema 透传、cached_tokens 拆分与并发工具父子归属 ====================


def test_langfuse_generation_includes_tools_schema_and_cached_tokens_breakdown(
    monkeypatch, fake_httpx_client, isolated_store,
):
    """验证：
    1. 带 tools 的 call_openai_tools 在 Langfuse Generation input 上报 {"tools": [...], "messages": [...]}，
       使 UI 可见完整工具定义与参数 Schema；无 tools 的 call_openai_json 保持纯 messages 列表；
    2. 同时兼容 OpenAI/GLM `prompt_tokens_details.cached_tokens` 与 DeepSeek `prompt_cache_hit_tokens`，
       在 Langfuse `usage_details` 按互斥桶拆分 `input`（未命中）与 `input_cached_tokens`（缓存命中）。
    """
    harness = _make_capture_harness()

    outcomes = [
        (
            {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{
                            "id": "tc_1",
                            "type": "function",
                            "function": {"name": "query_db", "arguments": '{"sql":"SELECT 1"}'},
                        }],
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {
                    "prompt_tokens": 1000,
                    "completion_tokens": 100,
                    "total_tokens": 1100,
                    "prompt_tokens_details": {"cached_tokens": 750},
                },
            },
            200,
        ),
        (
            {
                "choices": [{
                    "message": {"content": '{"ok": true}'},
                }],
                "usage": {
                    "prompt_tokens": 800,
                    "completion_tokens": 40,
                    "total_tokens": 840,
                    "prompt_cache_hit_tokens": 600,
                },
            },
            200,
        ),
    ]
    monkeypatch.setattr(provider.httpx, "Client", fake_httpx_client(outcomes))

    tool_schemas = [
        {
            "type": "function",
            "function": {
                "name": "query_db",
                "description": "对贸易流 SQLite 执行只读查询",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sql": {"type": "string", "description": "SELECT 语句"},
                        "tables": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["sql"],
                },
            },
        }
    ]

    with lf.trace_scope("test_tools_and_cache"):
        u1 = provider.new_usage()
        provider.call_openai_tools(
            base_url="https://api.example.invalid/v1",
            api_key="sk-test-tools-1234567890",
            model="test-cache-model",
            messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "查数"}],
            tools=tool_schemas,
            usage=u1,
            label="gen_with_tools",
        )
        assert u1["cached_tokens"] == 750

        u2 = provider.new_usage()
        provider.call_openai_json(
            base_url="https://api.example.invalid/v1",
            api_key="sk-test-tools-1234567890",
            model="test-cache-model",
            system_prompt="sys json",
            user_content="return ok",
            validator=lambda o: "" if o.get("ok") else "bad",
            usage=u2,
            label="gen_json_only",
        )
        assert u2["cached_tokens"] == 600

    by_name = {s.name: s for s in harness.spans()}

    # 1. 带 tools 的 Generation：input 为 {"tools": [...], "messages": [...]}，深层参数 Schema 完整保留
    g1_attrs = _attrs(by_name["gen_with_tools"])
    g1_in = json.loads(g1_attrs["langfuse.observation.input"])
    assert isinstance(g1_in, dict)
    assert g1_in["tools"][0]["function"]["name"] == "query_db"
    assert g1_in["tools"][0]["function"]["parameters"]["properties"]["tables"]["items"]["type"] == "string"
    assert g1_in["messages"][1]["content"] == "查数"
    assert json.loads(g1_attrs["langfuse.observation.usage_details"]) == {
        "input": 250,
        "input_cached_tokens": 750,
        "output": 100,
        "total": 1100,
    }
    assert json.loads(str(g1_attrs["langfuse.observation.metadata.cached_tokens"])) == 750
    assert json.loads(str(g1_attrs["langfuse.observation.metadata.cache_hit_rate"])) == 0.75

    # 2. 无 tools 的 JSON Generation：input 维持纯 messages 列表，同样正确拆分 DeepSeek prompt_cache_hit_tokens
    g2_attrs = _attrs(by_name["gen_json_only"])
    g2_in = json.loads(g2_attrs["langfuse.observation.input"])
    assert isinstance(g2_in, list) and g2_in[0]["role"] == "system"
    assert json.loads(g2_attrs["langfuse.observation.usage_details"]) == {
        "input": 200,
        "input_cached_tokens": 600,
        "output": 40,
        "total": 840,
    }


def test_langfuse_parallel_gather_tools_preserve_parent_span_and_overlap(
    tmp_path, runtime_root, code_sandbox_backend,
):
    """验证 gather_evidence 并发线程池经 contextvars.copy_context() 正确透传 OTel 上下文：
    - 全部并发 tool:* 与嵌套 codeagent 子 Span 均保持单一 trace_id 与正确父 Span（无孤儿 Trace）；
    - 同批并发只读工具 Span 在时间轴上真实重叠（min(end_time) > max(start_time)）。
    """
    harness = _make_capture_harness()
    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    _init_mini_db(db_path, runtime_root)
    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 21))

    orig_call = tk.call
    orig_search = tk.call_search_texts_deduped

    def slow_call(name, arguments=None):
        if name == "query_db":
            time.sleep(0.12)
        return orig_call(name, arguments)

    def slow_search(arguments=None, *, seen_keys):
        time.sleep(0.12)
        return orig_search(arguments, seen_keys=seen_keys)

    tk.call = slow_call  # type: ignore[method-assign]
    tk.call_search_texts_deduped = slow_search  # type: ignore[method-assign]

    g_turn = {"n": 0}

    def _gather(messages, tools, usage):
        g_turn["n"] += 1
        usage["calls"] += 1
        if g_turn["n"] == 1:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "p_sql_1",
                        "type": "function",
                        "function": {"name": "query_db", "arguments": '{"sql":"SELECT date, n_total FROM chokepoints_daily"}'},
                    },
                    {
                        "id": "p_sql_2",
                        "type": "function",
                        "function": {"name": "query_db", "arguments": '{"sql":"SELECT index_id, value FROM freight_daily"}'},
                    },
                    {
                        "id": "p_txt_1",
                        "type": "function",
                        "function": {"name": "search_texts", "arguments": '{"source":"news","query":"Black Sea"}'},
                    },
                ],
            }
        if g_turn["n"] == 2:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "p_sql_3",
                        "type": "function",
                        "function": {"name": "query_db", "arguments": '{"sql":"SELECT isin, price FROM bond_daily"}'},
                    },
                    {
                        "id": "p_calc_1",
                        "type": "function",
                        "function": {
                            "name": "run_calc_task",
                            "arguments": json.dumps({
                                "goal": "翻倍 n_total",
                                "inputs": ["E1"],
                                "expected": {"doubled": "number"},
                                "seed_code": "result = {'doubled': E1[0]['n_total'] * 2}",
                            }),
                        },
                    },
                ],
            }
        return {"role": "assistant", "content": "查证完成 [E1][E2][E3][E4][E5]"}

    res = run_research_graph(
        "检查曼德海峡、运价、乌债与黑海新闻",
        toolkit=tk,
        max_rounds=1,
        calc_backend=code_sandbox_backend,
        planner_llm_fn=lambda p, v, u: {"sub_questions": ["多源并行核查"], "selected_skills": []},
        gather_llm_fn=_gather,
        synthesize_llm_fn=lambda m, u: {
            "role": "assistant",
            "content": "2026-12-20 曼德海峡 10 艘 [E1]、BDI 1850 [E2]、新闻 [E3]、乌债 64.5 [E4]、翻倍 20 [E5]。",
            "finish_reason": "stop",
        },
        critic_llm_fn=lambda p, u: {"verdict": "pass", "feedback": [], "summary": "通过"},
        codeagent_llm_fn=lambda *a, **k: {},
    )
    assert res.ok is True
    assert [e["id"] for e in res.evidences] == ["E1", "E2", "E3", "E4", "E5"]

    spans = harness.spans()
    # 全部 Span 同属唯一 Trace（无子线程脱轨产生的孤儿 Trace）
    assert len({_tid(s) for s in spans}) == 1

    gather_r1 = next(s for s in spans if s.name == "gather_evidence[R1]")
    query_spans = [s for s in spans if s.name == "tool:query_db"]
    search_spans = [s for s in spans if s.name == "tool:search_texts"]
    calc_spans = [s for s in spans if s.name == "tool:run_calc_task"]
    ca_root = next(s for s in spans if s.name == "codeagent.run_code_task")

    assert len(query_spans) == 3
    assert len(search_spans) == 1
    assert len(calc_spans) == 1

    # 所有并发子 Span 全部准确挂载到 gather_evidence[R1]，且 codeagent 嵌套在 tool:run_calc_task 下
    for sp in (*query_spans, *search_spans, *calc_spans):
        assert _pid(sp) == _sid(gather_r1)
    assert _pid(ca_root) == _sid(calc_spans[0])

    # 验证首步 3 个并发只读工具在时间轴上真实重叠（非串行阶梯），且均携带完整 excerpt
    step1_parallel = [
        s for s in (*query_spans, *search_spans)
        if str(_attrs(s).get("langfuse.observation.metadata.step")) == "1"
    ]
    assert len(step1_parallel) == 3
    assert min(s.end_time for s in step1_parallel) > max(s.start_time for s in step1_parallel)
    for sp in step1_parallel:
        sp_out = json.loads(_attrs(sp)["langfuse.observation.output"])
        assert sp_out["ok"] is True and bool(sp_out.get("excerpt"))


def test_get_client_reentrant_lock_no_deadlock_on_init_and_error(monkeypatch):
    """P0-1 回归守门：_get_client 持 _CLIENT_LOCK 期间重入 _register_extra_secrets 与 _warn_once→_merged_extra_secrets 不得自死锁。"""
    import threading

    secret = "sk-lf-reentrant-secret-1234567890"
    monkeypatch.setenv("LANGFUSE_HOST", "http://127.0.0.1:3000")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-reentrant-pub")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", secret)

    def _run_with_timeout(fn):
        done: list[Any] = []
        errs: list[BaseException] = []

        def _worker():
            try:
                done.append(fn())
            except BaseException as exc:  # noqa: BLE001
                errs.append(exc)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        t.join(timeout=3.0)
        assert not t.is_alive(), "_get_client 发生同线程重入自死锁（_CLIENT_LOCK 须保持 threading.RLock）"
        assert not errs, f"未预期异常: {errs[0]!r}"
        return done[0]

    # 1. 正常懒初始化路径：持锁构造期间调用 _register_extra_secrets 重入 _CLIENT_LOCK
    sentinel = object()

    def _fake_build(_host, _pk, sk):
        lf._register_extra_secrets((sk,))
        return sentinel, None

    monkeypatch.setattr(lf, "_build_default_sdk_client", _fake_build)
    assert _run_with_timeout(lf._get_client) is sentinel
    lf.reset_client()

    # 2. 异常 fail-open 路径：持锁捕获异常后 _warn_once → _merged_extra_secrets 重入 _CLIENT_LOCK
    monkeypatch.setattr(lf, "_WARNED_AT", 0.0)

    def _boom_build(_host, _pk, sk):
        raise RuntimeError(f"boom {sk}")

    monkeypatch.setattr(lf, "_build_default_sdk_client", _boom_build)
    assert _run_with_timeout(lf._get_client) is None


