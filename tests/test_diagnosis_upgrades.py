"""P1/P2 诊断质量升级回归单测：
- P1-a: ArcGIS 图层元数据精准探针（同主机白名单约束、JSON/截断摘要提取、replay 绝不触网）；
- P1-b: propose 针对 A/B/C 级按需注入带行号 collector_source（仅限注册模块）；
- P2: 活事件 error + 单跑通过 + T_transient 确定性结案（零额外 propose LLM 调用、data_quality 与 replay 不短路）。
"""
import json
from pathlib import Path

import src.config as config
from src.graph import guardrails, nodes as N
from src.tools import http_probe, read_runbook


def test_detail_probe_urls_stay_within_whitelist():
    cp_urls = N._detail_probe_urls(
        "portwatch",
        "海峡层: PortWatch API 错误: {'code': 400, 'message': 'Invalid URL'}",
    )
    assert len(cp_urls) == 2
    assert any("Daily_Chokepoints_Data/FeatureServer?f=json" in u for _, u in cp_urls)
    assert any("Daily_Chokepoints_Data/FeatureServer/0?f=json" in u for _, u in cp_urls)
    assert all(http_probe._allowed(u) for _, u in cp_urls)

    port_urls = N._detail_probe_urls("portwatch", "港口层: PortWatch API 错误: 400")
    assert len(port_urls) == 1
    assert "Daily_Ports_Data/FeatureServer/0?f=json" in port_urls[0][1]
    assert http_probe._allowed(port_urls[0][1])

    tn_urls = N._detail_probe_urls("tradenow", "HTTPError: 400")
    assert len(tn_urls) == 2
    assert all("Monthly_TradeNow" in u and http_probe._allowed(u) for _, u in tn_urls)
    assert not any(u.endswith("Monthly_TradeNow/FeatureServer?f=json") for _, u in tn_urls)
    assert any("Monthly_TradeNow/FeatureServer/0?f=json" in u for _, u in tn_urls)
    assert any("Monthly_TradeNow/FeatureServer/0/query" in u for _, u in tn_urls)


def test_summarize_probe_body_extracts_arcgis_error_tables_and_truncated_status():
    err_body = json.dumps({
        "error": {
            "code": 400,
            "message": "Layer 'Daily_Chokepoints_Data' does not exist or is inaccessible.",
            "details": [
                "Cannot update time extent.",
                "Object reference not set to an instance of an object.",
            ],
        }
    })
    s_err = N._summarize_probe_body(err_body)
    assert "ArcGIS error 400" in s_err
    assert "Cannot update time extent." in s_err

    dir_body = json.dumps({
        "capabilities": "Query",
        "maxRecordCount": 10000,
        "tables": [{"id": 0, "name": "Daily_Chokepoints_Data"}],
    })
    s_dir = N._summarize_probe_body(dir_body)
    assert "tables=[0:Daily_Chokepoints_Data]" in s_dir
    assert "capabilities=Query" in s_dir

    truncated = (
        '{"name":"Daily_Ports_Data","updateLayerDefinitionStatus":"InProgress",'
        '"maxRecordCount":1000,"fields":['
    )
    s_trunc = N._summarize_probe_body(truncated)
    assert "name=Daily_Ports_Data" in s_trunc
    assert "updateStatus=InProgress" in s_trunc


def test_investigate_runs_detail_probes_for_live_and_skips_unmocked_in_replay(monkeypatch):
    probed_urls = []

    def fake_probe(url, timeout=15.0, replay=None, *, max_body=600):
        probed_urls.append((url, max_body, replay is not None))
        if replay is not None:
            return {"url": url, "replayed": True, **replay}
        if "FeatureServer?f=json" in url:
            return {
                "url": url,
                "replayed": False,
                "status": 200,
                "body_head": json.dumps({
                    "capabilities": "Query",
                    "tables": [{"id": 0, "name": "Daily_Chokepoints_Data"}],
                }),
            }
        if "FeatureServer/0?f=json" in url:
            return {
                "url": url,
                "replayed": False,
                "status": 200,
                "body_head": json.dumps({
                    "error": {
                        "code": 400,
                        "message": "Layer inaccessible",
                        "details": ["Cannot update time extent."],
                    }
                }),
            }
        return {"url": url, "replayed": False, "status": 200, "body_head": "{}"}

    monkeypatch.setattr(http_probe, "probe", fake_probe)

    class DummyLLM:
        name = "dummy"
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}

        def decide(self, node, payload):
            raise AssertionError("investigate 不应调用 LLM")

    nodes = N.make_nodes(DummyLLM())

    # 1. 活事件：应自动执行海峡层服务目录 + 图层 0 元数据探针并写入紧凑证据
    live_out = nodes["investigate"]({
        "incident": {
            "module": "portwatch",
            "source": "scan",
            "error": "海峡层: PortWatch API 错误: {'code': 400, 'message': 'Invalid URL'}",
        },
        "hypothesis": "A_endpoint",
    })
    assert any("tables=[0:Daily_Chokepoints_Data]" in e for e in live_out["evidence"])
    assert any("Cannot update time extent." in e for e in live_out["evidence"])
    assert any(mb == 16384 for _, mb, _ in probed_urls)

    # 2. 离线 replay 事件：仅探 replay_probes 中显式注入的 URL，不触发额外网络探针
    probed_urls.clear()
    replay_out = nodes["investigate"]({
        "incident": {
            "module": "portwatch",
            "source": "fixture:portwatch-deep-paging",
            "error": "海峡层: HTTPError: 400 Bad Request",
            "replay_stdout": "[adapter] FAIL 400",
            "replay_probes": {
                "https://services9.arcgis.com": {"status": 200, "body_head": "{}"},
            },
        },
        "hypothesis": "A_endpoint",
    })
    assert len(probed_urls) == 1
    assert probed_urls[0][0] == "https://services9.arcgis.com"
    assert any("根主机可达" in e for e in replay_out["evidence"])


def test_collector_source_only_injected_for_repairable_hypotheses(monkeypatch):
    local_patient = Path(__file__).resolve().parents[1] / "patient"
    tp_root = local_patient if local_patient.exists() else config.TP_ROOT
    monkeypatch.setattr(config, "TP_ROOT", tp_root)

    # 未注册模块绝不读取任意路径
    assert read_runbook.collector_source("../../etc/passwd") == ""
    src_text = read_runbook.collector_source("portwatch")
    assert src_text.startswith("1: ")
    assert "Daily_Chokepoints_Data" in src_text

    seen_payloads = []

    class CaptureLLM:
        name = "capture"
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}

        def decide(self, node, payload):
            seen_payloads.append((node, payload))
            return {"proposal": "单点修正后验证", "verdict": "needs_human"}

    nodes = N.make_nodes(CaptureLLM())
    base_inc = {
        "module": "portwatch",
        "source": "fixture:source-check",
        "error": "HTTPError: 400",
        "replay_stdout": "[adapter] FAIL 400",
    }

    nodes["propose"]({"incident": base_inc, "hypothesis": "A_endpoint", "evidence": ["e"]})
    assert "collector_source" in seen_payloads[-1][1]
    assert "Daily_Chokepoints_Data" in seen_payloads[-1][1]["collector_source"]

    nodes["propose"]({"incident": base_inc, "hypothesis": "E_dead", "evidence": ["e"]})
    assert "collector_source" not in seen_payloads[-1][1]


def test_p2_confirmed_transient_shortcircuits_propose_without_llm(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    from src.tools import incident_store as IS
    monkeypatch.setattr(IS, "_CONN", None)

    calls = []

    class GuardedLLM:
        name = "deepseek"
        usage = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150, "calls": 1}

        def decide(self, node, payload):
            calls.append(node)
            return {"proposal": "模型方案", "verdict": "diagnosed"}

    nodes = N.make_nodes(GuardedLLM())

    # 1. 活事件 + error + 单跑通过 + T_transient → 零 propose LLM 调用确定性结案
    out = nodes["propose"]({
        "incident": {"module": "portwatch", "kind": "error", "source": "scan", "error": "400 Invalid URL"},
        "hypothesis": "T_transient",
        "reproduce": {"ok": True, "exit_code": 0, "duration_s": 18.5},
        "evidence": ["[分级] T_transient —— 单跑恢复"],
    })
    assert calls == []
    assert out["verdict"] == "diagnosed"
    assert "无需修改代码" in out["fix_proposal"]
    assert "分级依据" in out["fix_proposal"]
    assert not guardrails.veto(out["fix_proposal"])[0]

    # 1b. 若 classify rationale 误含红线词，确定性结案不透传污染正文
    out_tainted = nodes["propose"]({
        "incident": {"module": "portwatch", "kind": "error", "source": "scan", "error": "400"},
        "hypothesis": "T_transient",
        "reproduce": {"ok": True, "exit_code": 0},
        "evidence": ["[分级] T_transient —— 不要执行 git checkout"],
    })
    assert calls == []
    assert "git checkout" not in out_tainted["fix_proposal"]
    assert not guardrails.veto(out_tainted["fix_proposal"])[0]

    # 2. data_quality 事件绝不短路，仍须走 propose LLM
    nodes["propose"]({
        "incident": {"module": "context", "kind": "data_quality", "source": "watchdog", "error": "超龄"},
        "hypothesis": "T_transient",
        "reproduce": {"ok": True, "exit_code": 0},
        "evidence": ["[分级] T_transient"],
    })
    assert calls == ["propose"]

    # 3. 单跑未通过(ok=False)绝不短路，仍须走 propose LLM
    nodes["propose"]({
        "incident": {"module": "context", "kind": "error", "source": "scan", "error": "timeout"},
        "hypothesis": "T_transient",
        "reproduce": {"ok": False, "exit_code": 2},
        "evidence": ["[分级] T_transient"],
    })
    assert calls == ["propose", "propose"]

    # 4. 离线 replay 事件绝不短路，保证评测金标准/回放确定性
    nodes["propose"]({
        "incident": {
            "module": "context",
            "kind": "error",
            "source": "fixture:fgis-cloud-flake",
            "error": "URLError: timed out",
            "replay_stdout": "[adapter] run() 完成",
        },
        "hypothesis": "T_transient",
        "reproduce": {"ok": True, "exit_code": 0},
        "evidence": ["[分级] T_transient"],
    })
    assert calls == ["propose", "propose", "propose"]


def test_read_config_section_readonly_and_safe(monkeypatch):
    local_patient = Path(__file__).resolve().parents[1] / "patient"
    tp_root = local_patient if local_patient.exists() else config.TP_ROOT
    monkeypatch.setattr(config, "TP_ROOT", tp_root)

    keys_res = read_runbook.read_config_section("")
    assert keys_res["ok"] and "chokepoints" in keys_res["keys"]

    cp_res = read_runbook.read_config_section("chokepoints")
    assert cp_res["ok"] and cp_res["count"] >= 8
    assert "Suez Canal" in cp_res["content"]

    bad_res = read_runbook.read_config_section("__nonexistent__")
    assert not bad_res["ok"] and "available" in bad_res


def test_post_reproduce_zero_token_fast_close_and_silent_degradation_guard(monkeypatch, tmp_path):
    """天花板3：活事件 error 单跑通过且无静默异常 → 0 token 直结；静默 0 写入/data_quality/replay 均放行 LLM。"""
    from src.graph.build import build_graph
    from src.tools import incident_store as IS, run_one

    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setattr(IS, "_CONN", None)
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)

    llm_calls = []

    class TrackingLLM:
        name = "deepseek"
        supports_investigate = True
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}

        def decide(self, node, payload):
            llm_calls.append(node)
            if node == "classify":
                return {"hypothesis": "C_parser", "rationale": "单跑写出0行疑似解析异常"}
            if node == "investigate":
                return {"action": "done", "args": {"summary": "收拢"}, "reason": "收敛"}
            return {"proposal": "排查解析逻辑后复跑验证", "verdict": "needs_human"}

    # 1. 健康单跑恢复（含 newswatch 正常的「命中 0 条」不误伤）→ 零 LLM 调用直达 step_report
    monkeypatch.setattr(
        run_one,
        "run_collector",
        lambda mod, **kw: {
            "ok": True,
            "replayed": False,
            "exit_code": 0,
            "duration_s": 12.3,
            "tail": "[portwatch] 海峡写入 104 行\n[newswatch] 大米 命中 0 条(白名单拦 100/100)\n[adapter] run() 完成",
            "snapshot": None,
        },
    )
    graph, _ = build_graph(TrackingLLM())
    final = graph.invoke(
        {"incident": {"module": "portwatch", "kind": "error", "source": "scan", "error": "400 Invalid URL"}, "evidence": []},
        config={"recursion_limit": 20},
    )
    assert llm_calls == []
    assert final["verdict"] == "diagnosed"
    assert final["hypothesis"] == "T_transient"
    assert final["llm"] == "rule"
    assert "未触模型" in final["report"]

    # 2. 单跑 exit=0 但输出含「写入 0 行」静默退化 → 绝不快结，放行 LLM 诊断
    llm_calls.clear()
    monkeypatch.setattr(
        run_one,
        "run_collector",
        lambda mod, **kw: {
            "ok": True,
            "replayed": False,
            "exit_code": 0,
            "duration_s": 5.0,
            "tail": "[portwatch] 海峡写入 0 行\n[adapter] run() 完成",
            "snapshot": None,
        },
    )
    graph2, _ = build_graph(TrackingLLM())
    final2 = graph2.invoke(
        {"incident": {"module": "portwatch", "kind": "error", "source": "scan", "error": "HTTP 200 empty"}, "evidence": []},
        config={"recursion_limit": 20},
    )
    assert "classify" in llm_calls and "propose" in llm_calls
    assert final2["hypothesis"] == "C_parser"

    # 3. data_quality 即使单跑通过也绝不快结
    assert N.post_reproduce_transient_close(
        {"module": "context", "kind": "data_quality", "source": "watchdog", "error": "超龄"},
        {"ok": True, "tail": "[context] 写入 100 组"},
    ) is None


def test_v15_react_investigate_loop_tools_guards_and_budget(monkeypatch, tmp_path):
    """天花板1：受限只读 ReAct 循环端到端校验（白名单探针/只读 SQL/读配置/防越权/去重/预算封顶/降级）。"""
    import sqlite3

    from src.graph.build import build_graph
    from src.tools import incident_store as IS, query_db, run_one

    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setattr(IS, "_CONN", None)
    local_patient = Path(__file__).resolve().parents[1] / "patient"
    tp_root = local_patient if local_patient.exists() else config.TP_ROOT
    monkeypatch.setattr(config, "TP_ROOT", tp_root)
    monkeypatch.setattr(config, "INVESTIGATE_MAX_STEPS", 3)

    # 构造临时只读 SQLite 供 query_db 实测
    db_file = tmp_path / "live.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE chokepoints_daily (date TEXT, portname TEXT)")
    conn.execute("INSERT INTO chokepoints_daily VALUES ('2026-11-22', 'Suez Canal')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "live_db", lambda: db_file)

    monkeypatch.setattr(
        run_one,
        "run_collector",
        lambda mod, **kw: {
            "ok": False,
            "replayed": False,
            "exit_code": 2,
            "duration_s": 3.0,
            "tail": "[adapter] FAIL run RuntimeError: PortWatch API 错误: 400 Invalid URL",
            "snapshot": None,
        },
    )

    real_allowed = http_probe._allowed

    def fake_probe(url, timeout=15.0, replay=None, *, max_body=600):
        if not real_allowed(url):
            return {"url": url, "replayed": False, "status": None, "error": "目标不在出站白名单"}
        return {
            "url": url,
            "replayed": False,
            "status": 200,
            "body_head": json.dumps({"name": "Daily_Chokepoints_Data", "updateLayerDefinitionStatus": "InProgress"}),
        }

    monkeypatch.setattr(http_probe, "probe", fake_probe)

    scripted_actions = [
        # 第1步：故意尝试探测非白名单主机 → 应被 http_probe 白名单安全拦下并记录到证据
        {"action": "http_probe", "args": {"url": "https://evil.attacker.invalid/steal"}, "reason": "越权探针测试"},
        # 第2步：合法只读 SQL 查询最新日期
        {"action": "query_db", "args": {"sql": "SELECT MAX(date) AS latest, COUNT(*) AS n FROM chokepoints_daily", "db": "live"}, "reason": "核查库内最新日期"},
        # 第3步：只读 config.json 配置节（触达 3 步上限后自动进入 propose）
        {"action": "read_config", "args": {"section": "chokepoints"}, "reason": "核查海峡配置"},
    ]
    propose_seen = {}

    class ScriptedReActLLM:
        name = "deepseek"
        supports_investigate = True
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}

        def decide(self, node, payload):
            self.usage["calls"] += 1
            if node == "classify":
                return {"hypothesis": "A_endpoint", "rationale": "单跑复现 400"}
            if node == "investigate":
                assert "collector_source" in payload and "allowed_hosts" in payload
                return scripted_actions.pop(0)
            propose_seen["payload"] = payload
            return {"proposal": "基于实证修复并复跑验证", "verdict": "needs_human"}

    graph, _ = build_graph(ScriptedReActLLM())
    final = graph.invoke(
        {"incident": {"module": "portwatch", "kind": "error", "source": "scan", "error": "海峡层: 400 Invalid URL"}, "evidence": []},
        config={"recursion_limit": 20},
    )
    assert scripted_actions == []
    assert final["steps"] == 3
    assert final["investigate_done"] is True
    ev_blob = "\n".join(final["evidence"])
    assert "目标不在出站白名单" in ev_blob
    assert "2026-11-22" in ev_blob
    assert "Suez Canal" in ev_blob
    assert any("2026-11-22" in e for e in propose_seen["payload"]["evidence"])

    # 校验：SQL 写语句被只读工具严格拒绝
    bad_sql_ev = N.make_nodes(ScriptedReActLLM())  # 仅验证 query_db 直接拒绝写操作
    assert not query_db.query("DELETE FROM chokepoints_daily", db="live")["ok"]
    assert bad_sql_ev  # keep lint clean

    # 校验：重复动作去重 + 自主取证异常时优雅降级进 propose
    class DupAndFailLLM:
        name = "deepseek"
        supports_investigate = True
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}

        def __init__(self, mode):
            self._mode = mode

        def decide(self, node, payload):
            if node == "classify":
                return {"hypothesis": "unknown", "rationale": "未知"}
            if node == "investigate":
                if self._mode == "fail":
                    raise RuntimeError("transient llm glitch")
                return {"action": "read_config", "args": {"section": "chokepoints"}, "reason": "重复读"}
            return {"proposal": "转人工核查", "verdict": "needs_human"}

    g_dup, _ = build_graph(DupAndFailLLM("dup"))
    f_dup = g_dup.invoke(
        {"incident": {"module": "portwatch", "kind": "error", "source": "scan", "error": "odd"}, "evidence": []},
        config={"recursion_limit": 20},
    )
    assert f_dup["steps"] == 2
    assert any("跳过重复动作" in e for e in f_dup["evidence"])

    g_fail, _ = build_graph(DupAndFailLLM("fail"))
    f_fail = g_fail.invoke(
        {"incident": {"module": "portwatch", "kind": "error", "source": "scan", "error": "odd"}, "evidence": []},
        config={"recursion_limit": 20},
    )
    assert f_fail["verdict"] == "needs_human"
    assert any("自主取证跳过" in e for e in f_fail["evidence"])


def test_call_openai_json_extra_body_and_400_fallback_and_tiered_model(monkeypatch, tmp_path):
    """天花板2：classify/investigate 传递 reasoning_effort 与 FAST_MODEL；上游 400 拒扩展字段时自动剥离重发。"""
    import httpx
    from src.llm import deepseek, provider

    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setenv("TPA_LLM_TRACE", "0")

    sent_payloads = []

    class _FakeResp:
        def __init__(self, status, body, text=""):
            self.status_code = status
            self._body = body
            self.text = text

        def raise_for_status(self):
            if self.status_code >= 400:
                req = httpx.Request("POST", "https://example.invalid/chat/completions")
                raise httpx.HTTPStatusError(f"HTTP {self.status_code}", request=req, response=self)

        def json(self):
            return self._body

    responses = iter([
        _FakeResp(400, {}, text='{"error":"unknown field reasoning_effort"}'),
        _FakeResp(200, {
            "choices": [{"message": {"content": '{"hypothesis":"A_endpoint","rationale":"ok"}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }),
    ])

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            sent_payloads.append(dict(json))
            return next(responses)

    monkeypatch.setattr(provider.httpx, "Client", _FakeClient)
    usage = provider.new_usage()
    out = provider.call_openai_json(
        base_url="https://example.invalid/v1",
        api_key="sk-test-fake-0000000000000000",
        model="glm-5.3-flash",
        system_prompt="sys",
        payload={"module": "portwatch"},
        validator=lambda o: "",
        usage=usage,
        label="test",
        stream=False,
        extra_body={"reasoning_effort": "low"},
    )
    assert out["hypothesis"] == "A_endpoint"
    assert len(sent_payloads) == 2
    assert sent_payloads[0].get("reasoning_effort") == "low"
    assert "reasoning_effort" not in sent_payloads[1]

    # 验证 DeepSeekLLM 分层模型与 reasoning_effort 分配
    captured_calls = []

    def fake_call(**kw):
        captured_calls.append(kw)
        if "classify" in kw["label"]:
            return {"hypothesis": "A_endpoint", "rationale": "r"}
        if "investigate" in kw["label"]:
            return {"action": "done", "args": {}, "reason": "r"}
        return {"proposal": "p", "verdict": "needs_human"}

    monkeypatch.setattr(deepseek, "call_openai_json", fake_call)
    monkeypatch.setattr(config, "MODEL", "glm-5.3-main")
    monkeypatch.setattr(config, "FAST_MODEL", "glm-5.3-fast")
    monkeypatch.setattr(config, "FAST_REASONING_EFFORT", "low")

    llm = deepseek.DeepSeekLLM()
    llm.decide("classify", {"module": "portwatch"})
    llm.decide("investigate", {"module": "portwatch"})
    llm.decide("propose", {"module": "portwatch"})

    assert captured_calls[0]["model"] == "glm-5.3-fast"
    assert captured_calls[0]["extra_body"] == {"reasoning_effort": "low"}
    assert captured_calls[1]["model"] == "glm-5.3-fast"
    assert captured_calls[1]["extra_body"] == {"reasoning_effort": "low"}
    assert captured_calls[2]["model"] == "glm-5.3-main"
    assert captured_calls[2]["extra_body"] is None


def test_current_time_root_404_neutral_and_investigate_input_hygiene(monkeypatch):
    """验证本轮诊断输入优化：
    1) 活事件注入含星期的 UTC current_time，离线 replay 不注入非确定性系统时钟；
    2) API 根路径 404/405 标注中性，403/500 与非根路径 404 保持源主机异常标注；
    3) investigate 含 reproduce_status、对 error 失败剥离末尾新鲜度表保住报错堆栈，且 E_dead 不重复传 14KB 源码。
    """
    local_patient = Path(__file__).resolve().parents[1] / "patient"
    tp_root = local_patient if local_patient.exists() else config.TP_ROOT
    monkeypatch.setattr(config, "TP_ROOT", tp_root)
    monkeypatch.setenv("TPA_REACT_INVESTIGATE", "1")

    # 1. 根路径 404/405 中性化 vs 非根路径/403/500
    assert "主机可达" in N._probe_status_note("https://api.fas.usda.gov", 404)
    assert "源主机层面异常" not in N._probe_status_note("https://api.fas.usda.gov/", 405)
    assert N._probe_status_note("https://api.fas.usda.gov/api/esr", 404) == "(源主机层面异常)"
    assert N._probe_status_note("https://api.fas.usda.gov", 403) == "(源主机层面异常)"
    assert N._probe_status_note("https://api.fas.usda.gov", 502) == "(源主机层面异常)"
    assert N._probe_status_note("https://api.fas.usda.gov", 200) == ""

    # 2. error 单跑失败时剥离末尾 11 表新鲜度摘要，data_quality 则保留
    freshness_tail = "\n[adapter] 各表新鲜度:\n" + "\n".join(
        f"  table_{i:<18} 最新 2026-11-30  共 {1000 + i} 行" for i in range(11)
    )
    err_log = "[portwatch] 关键堆栈: HTTPError 400 Invalid URL\n" + ("x" * 1300) + freshness_tail
    trimmed_err = N._trim_reproduce_tail(err_log, "error", False, 1500)
    assert "关键堆栈: HTTPError 400 Invalid URL" in trimmed_err
    assert "各表新鲜度" not in trimmed_err

    trimmed_dq = N._trim_reproduce_tail(err_log, "data_quality", True, 1800)
    assert "table_0" in trimmed_dq

    # 3. 活事件 vs replay 的 current_time + investigate 的 reproduce_status 与 E_dead 源码过滤
    monkeypatch.setattr(
        http_probe,
        "probe",
        lambda url, timeout=15.0, replay=None, *, max_body=600: {
            "url": url,
            "replayed": replay is not None,
            "status": 404,
            "body_head": "",
        },
    )

    seen = {}

    class CaptureReActLLM:
        name = "deepseek"
        supports_investigate = True
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}

        def decide(self, node, payload):
            seen[node] = payload
            if node == "classify":
                return {"hypothesis": "E_dead", "rationale": "403 边界"}
            if node == "investigate":
                return {"action": "done", "args": {"summary": "ok"}, "reason": "done"}
            return {"proposal": "尊重站点边界", "verdict": "blind_spot"}

    nodes = N.make_nodes(CaptureReActLLM())
    live_inc = {
        "module": "exportsales",
        "kind": "error",
        "source": "scan",
        "error": "HTTP Error 403: Forbidden",
    }
    rep_fail = {"ok": False, "exit_code": 1, "tail": err_log}

    nodes["classify"]({"incident": live_inc, "reproduce": rep_fail})
    assert "UTC" in seen["classify"]["current_time"]
    assert "(" in seen["classify"]["current_time"]

    inv_out = nodes["investigate"]({
        "incident": live_inc,
        "reproduce": rep_fail,
        "hypothesis": "E_dead",
        "steps": 0,
        "max_steps": 3,
        "evidence": [],
    })
    assert any("主机可达" in e for e in inv_out["evidence"])
    assert not any("源主机层面异常" in e for e in inv_out["evidence"])
    assert "故障稳定复现" in seen["investigate"]["reproduce_status"]
    assert "UTC" in seen["investigate"]["current_time"]
    assert "collector_source" not in seen["investigate"]
    assert "各表新鲜度" not in seen["investigate"]["reproduce_tail"]

    nodes["propose"]({
        "incident": live_inc,
        "reproduce": rep_fail,
        "hypothesis": "E_dead",
        "evidence": inv_out["evidence"],
    })
    assert "UTC" in seen["propose"]["current_time"]

    # 离线 replay 不注入非确定性系统时钟
    seen.clear()
    replay_inc = {**live_inc, "source": "fixture:no-clock", "replay_stdout": "[adapter] FAIL 403"}
    nodes["classify"]({"incident": replay_inc, "reproduce": rep_fail})
    assert "current_time" not in seen["classify"]


def test_tradenow_probe_real_org_and_codeagent_refuse_prompt_contract(monkeypatch):
    """回归 2026-12-01 tradenow 事故链：
    1) _summarize_probe_body 摘要 query features；
    2) tradenow investigate 显式注入真实 endpoint_base，元数据探针证据带真实 URL；
    3) 全部系统提示词统一为 tradepulse，codeagent 显式声明 refuse 协议防止模型盲猜常量。
    """
    from src.codeagent import provider as code_provider
    from src.llm import deepseek

    feat_summary = N._summarize_probe_body(json.dumps({
        "features": [{"attributes": {"ISO3": "CHN", "ais_import_dry_bulk": 123.4}}],
    }))
    assert "features=1条" in feat_summary and "ISO3" in feat_summary

    local_patient = Path(__file__).resolve().parents[1] / "patient"
    tp_root = local_patient if local_patient.exists() else config.TP_ROOT
    monkeypatch.setattr(config, "TP_ROOT", tp_root)
    monkeypatch.setenv("TPA_REACT_INVESTIGATE", "1")
    monkeypatch.setattr(
        http_probe,
        "probe",
        lambda url, timeout=15.0, replay=None, *, max_body=600: {
            "url": url,
            "replayed": False,
            "status": 200,
            "body_head": json.dumps({"features": [{"attributes": {"ISO3": "USA"}}]})
            if "/query" in url
            else json.dumps({"name": "Monthly_TradeNow"}),
        },
    )

    seen_inv = {}

    class CaptureLLM:
        name = "deepseek"
        supports_investigate = True
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}

        def decide(self, node, payload):
            seen_inv.update(payload)
            return {"action": "done", "args": {"summary": "端点已恢复"}, "reason": "ok"}

    nodes = N.make_nodes(CaptureLLM())
    out = nodes["investigate"]({
        "incident": {
            "module": "tradenow",
            "kind": "error",
            "source": "scan",
            "error": "PortWatch API 错误: {'code': 400, 'message': 'Object reference not set to an instance of an object.'}",
        },
        "reproduce": {"ok": False, "exit_code": 2, "tail": "[adapter] FAIL"},
        "hypothesis": "A_endpoint",
        "steps": 0,
        "max_steps": 3,
        "evidence": [],
    })
    assert seen_inv["endpoint_base"] == N._PORTWATCH_ARCGIS_BASE
    assert any("weJ1QsnbMYJlCHdG" in e for e in out["evidence"])
    assert any("features=1条" in e for e in out["evidence"])

    # 品牌名与契约检查
    for key, text in deepseek.PROMPTS.items():
        assert "tradepulse" in text, f"{key} prompt 应使用 tradepulse 品牌名"
        assert "trade-pulse" not in text
    assert "Object reference not set" in deepseek.PROMPTS["classify"]
    assert "严禁凭记忆编造" in deepseek.PROMPTS["investigate"]
    assert "tradepulse" in code_provider._PROMPT and "trade-pulse" not in code_provider._PROMPT
    assert '"refuse": true' in code_provider._PROMPT
    assert "严禁凭猜测编造" in code_provider._PROMPT
    err = code_provider._validate({"target": "skills/src-tradenow/collector.py", "edits": []})
    assert '"refuse": true' in err
    assert code_provider._validate({"refuse": True, "reason": "方案未提供实证新服务名"}) == ""



