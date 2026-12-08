"""诊断质量升级回归单测（5 项）：
- ArcGIS 图层元数据精准探针（同主机白名单约束）；
- 只读 config.json 配置节读取与越界拦截；
- 活事件 error + 单跑通过 + T_transient 确定性 0-token 结案与静默 0 写入防护；
- 受限只读 ReAct 取证循环（白名单探针/只读 SQL/读配置/去重/预算/降级）；
- 分层快模型、reasoning_effort 透传与 HTTP 400 自动剥离扩展参数重试。
"""
import json

import src.config as config
from src.diagnosis import nodes as N
from src.tools import http_probe, read_runbook


def test_detail_probe_urls_stay_within_whitelist():
    cp_urls = http_probe.detail_probe_urls(
        "portwatch",
        "海峡层: PortWatch API 错误: {'code': 400, 'message': 'Invalid URL'}",
    )
    assert len(cp_urls) == 2
    assert any("Daily_Chokepoints_Data/FeatureServer?f=json" in u for _, u in cp_urls)
    assert any("Daily_Chokepoints_Data/FeatureServer/0?f=json" in u for _, u in cp_urls)
    assert all(http_probe._allowed(u) for _, u in cp_urls)

    port_urls = http_probe.detail_probe_urls("portwatch", "港口层: PortWatch API 错误: 400")
    assert len(port_urls) == 1
    assert "Daily_Ports_Data/FeatureServer/0?f=json" in port_urls[0][1]
    assert http_probe._allowed(port_urls[0][1])

    tn_urls = http_probe.detail_probe_urls("tradenow", "HTTPError: 400")
    assert len(tn_urls) == 2
    assert all("Monthly_TradeNow" in u and http_probe._allowed(u) for _, u in tn_urls)
    assert not any(u.endswith("Monthly_TradeNow/FeatureServer?f=json") for _, u in tn_urls)
    assert any("Monthly_TradeNow/FeatureServer/0?f=json" in u for _, u in tn_urls)
    assert any("Monthly_TradeNow/FeatureServer/0/query" in u for _, u in tn_urls)


def test_read_config_section_readonly_and_safe(monkeypatch, patient_root):
    monkeypatch.setattr(config, "TP_ROOT", patient_root)

    keys_res = read_runbook.read_config_section("")
    assert keys_res["ok"] and "chokepoints" in keys_res["keys"]

    cp_res = read_runbook.read_config_section("chokepoints")
    assert cp_res["ok"] and cp_res["count"] >= 8
    assert "Suez Canal" in cp_res["content"]

    bad_res = read_runbook.read_config_section("__nonexistent__")
    assert not bad_res["ok"] and "available" in bad_res


def test_post_reproduce_zero_token_fast_close_and_silent_degradation_guard(monkeypatch, isolated_store):
    """天花板3：活事件 error 单跑通过且无静默异常 → 0 token 直结；静默 0 写入/data_quality/replay 均放行 LLM。"""
    from src.diagnosis.graph import build_graph
    from src.tools import run_one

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
            raise AssertionError(f"意外决策点: {node}")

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
    assert "classify" in llm_calls
    assert final2["hypothesis"] == "C_parser"
    assert final2["verdict"] == "needs_human"   # classify 内确定性结案,零 propose 调用

    # 3. data_quality 即使单跑通过也绝不快结
    assert N.post_reproduce_transient_close(
        {"module": "context", "kind": "data_quality", "source": "watchdog", "error": "超龄"},
        {"ok": True, "tail": "[context] 写入 100 组"},
    ) is None


def test_v15_react_investigate_loop_tools_guards_and_budget(monkeypatch, isolated_store, patient_root):
    """天花板1：受限只读 ReAct 循环端到端校验（白名单探针/只读 SQL/读配置/防越权/去重/预算封顶/降级）。"""
    import sqlite3

    from src.diagnosis.graph import build_graph
    from src.tools import query_db, run_one

    monkeypatch.setenv("TPA_REACT_INVESTIGATE", "1")   # ReAct 循环默认关闭,本测试显式开启
    monkeypatch.setattr(config, "TP_ROOT", patient_root)
    monkeypatch.setattr(config, "INVESTIGATE_MAX_STEPS", 3)

    # 构造临时只读 SQLite 供 query_db 实测
    db_file = isolated_store / "live.db"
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
        # 第3步：只读 config.json 配置节（触达 3 步上限后自动进入结案）
        {"action": "read_config", "args": {"section": "chokepoints"}, "reason": "核查海峡配置"},
    ]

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
            raise AssertionError(f"意外决策点: {node}")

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

    # 校验：SQL 写语句被只读工具严格拒绝
    assert not query_db.query("DELETE FROM chokepoints_daily", db="live")["ok"]

    # 校验：重复动作去重 + 自主取证异常时优雅降级进结案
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
            raise AssertionError(f"意外决策点: {node}")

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


def test_call_openai_json_extra_body_and_400_fallback_and_tiered_model(monkeypatch, tmp_path, fake_httpx_client):
    """天花板2：classify/investigate 传递 reasoning_effort 与 FAST_MODEL；上游 400 拒扩展字段时自动剥离重发。"""
    from src.diagnosis import models
    from src.llm import provider

    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setenv("TPA_LLM_TRACE", "0")

    sent_payloads = []
    fake_client = fake_httpx_client(
        [
            ({}, 400, '{"error":"unknown field reasoning_effort"}'),
            (
                {
                    "choices": [{"message": {"content": '{"hypothesis":"A_endpoint","rationale":"ok"}'}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                },
                200,
            ),
        ],
        sent_payloads=sent_payloads,
    )
    monkeypatch.setattr(provider.httpx, "Client", fake_client)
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
        raise AssertionError(f"意外决策点: {kw['label']}")

    monkeypatch.setattr(models, "call_openai_json", fake_call)
    monkeypatch.setattr(config, "MODEL", "glm-5.3-main")
    monkeypatch.setattr(config, "FAST_MODEL", "glm-5.3-fast")
    monkeypatch.setattr(config, "FAST_REASONING_EFFORT", "low")

    llm = models.DeepSeekLLM()
    llm.decide("classify", {"module": "portwatch"})
    llm.decide("investigate", {"module": "portwatch"})

    assert captured_calls[0]["model"] == "glm-5.3-fast"
    assert captured_calls[0]["extra_body"] == {"reasoning_effort": "low"}
    assert captured_calls[1]["model"] == "glm-5.3-fast"
    assert captured_calls[1]["extra_body"] == {"reasoning_effort": "low"}

    # 报告头展示实际配置模型 ID，规则/mock 模式保留原标签
    md_live = N._format_report_md(
        {"incident": {"module": "ukrbonds", "source": "scan", "error": "403"}, "llm": "deepseek"},
        "2026-12-08 02:42:30",
    )
    assert "模型: glm-5.3-fast" in md_live
    md_rule = N._format_report_md(
        {"incident": {"module": "ukrbonds", "source": "scan", "error": "403"}, "llm": "rule"},
        "2026-12-08 02:42:30",
    )
    assert "模型: rule" in md_rule


def test_probe_4xx_summarizes_html_error_page_in_baseline():
    """4xx 基线探针应提炼 HTML <title>/<h1>/<h2>，区分端点退役假 403 与 WAF 拦截。"""
    soft404_html = (
        "<!doctype html><html><head><script>window.__BOOT__='noise';</script>"
        "<title>Not Found - Markets Insider</title></head>"
        "<body><h1>Whoops!</h1><h2>Something went wrong. (404 page not found)</h2></body></html>"
    )
    summary = http_probe.summarize_probe_body(soft404_html)
    assert "HTML title=Not Found - Markets Insider" in summary
    assert "h2=Something went wrong. (404 page not found)" in summary
    assert "window.__BOOT__" not in summary

    akamai_html = "<html><head><title>Access Denied</title></head><body><h1>Access Denied</h1></body></html>"
    assert http_probe.summarize_probe_body(akamai_html) == "HTML title=Access Denied"

    ev = N._baseline_investigate(
        {
            "module": "ukrbonds",
            "error": "HTTP Error 403: Forbidden",
            "replay_probes": {
                "https://api.onvista.de": {"status": 403, "body_head": soft404_html},
            },
        },
        "E_dead",
        react_active=False,
    )
    assert any("HTTP 403(源主机层面异常) | HTML title=Not Found - Markets Insider" in line for line in ev)

