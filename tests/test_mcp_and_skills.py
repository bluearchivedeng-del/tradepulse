"""动态 Skill 检索/加载、固定 6 个只读原子工具、MCP stdio 服务端与多轮研究 Agent 回归测试。"""
from __future__ import annotations

import datetime as _dt
import io
import json
from pathlib import Path
import sqlite3

from src import config
from src.llm import provider
from src.mcp import AtomicToolkit, MCPServer, run_stdio_server
from src.research import ResearchSession, run_research_turn
from src.skills import SkillIndex


def _make_sample_db(tmp_path: Path, runtime_root: Path) -> Path:
    """用 runtime/skills/kernel/db.py 真实 SCHEMA 构造只读测试生产库。"""
    import sys

    if str(runtime_root) not in sys.path:
        sys.path.insert(0, str(runtime_root))
    from tp import db

    tp_dir = tmp_path / "tp"
    db_file = tp_dir / "data" / "trade_pulse.db"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    # 软链/复制 krzh_dict.json 供词典检索验证
    console_skill = tp_dir / "skills" / "tp-console"
    console_skill.mkdir(parents=True, exist_ok=True)
    src_dict = runtime_root / "skills" / "tp-console" / "krzh_dict.json"
    if src_dict.exists():
        (console_skill / "krzh_dict.json").write_text(
            src_dict.read_text(encoding="utf-8"), encoding="utf-8",
        )
    # 写入控制台 summary.json 与 verify_report.json
    rc_dir = tp_dir / "reality_console"
    rc_dir.mkdir(parents=True, exist_ok=True)
    (rc_dir / "summary.json").write_text(
        json.dumps({"schema_version": 1, "anomaly_counts": {"total": 1}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (rc_dir / "verify_report.json").write_text(
        json.dumps({"checked": 2, "flags": [{"module": "korea_flash", "verdict": "needs_review"}]}, ensure_ascii=False),
        encoding="utf-8",
    )

    conn = sqlite3.connect(db_file)
    conn.executescript(db.SCHEMA)
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, exp_usd, exp_yoy, imp_usd, balance_usd, semis_usd, title) "
        "VALUES('2026-11-30', 'M', 'final', 58000.0, 7.2, 52000.0, 6000.0, 12500.0, '2026年11月韩国进出口')"
    )
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, imp_total, exp_to_chn, imp_from_chn) "
        "VALUES('TW', '2026-11', 42000.0, 34000.0, 13000.0, 7000.0)"
    )
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, imp_total, exp_to_chn, imp_from_chn) "
        "VALUES('VN', '2026-11', 35000.0, 32000.0, 5800.0, 12100.0)"
    )
    conn.execute(
        "INSERT INTO news_event VALUES('e1','2026-12-10T08:00','India eases rice curb',"
        "'印度放宽大米出口限制','Reuters','reuters.com','https://example.com/1','rice','大米','2026-12-10')"
    )
    conn.execute(
        "INSERT INTO text_archive(source, item_key, content, url, fetched_at, title, raw_content) "
        "VALUES('korea_flash','2026-11-30|M|final','|指标|数值|\n|出口|58000|','https://example.com/kr','2026-12-02','11月快报','raw')"
    )
    conn.execute(
        "INSERT INTO cross_verify VALUES('korea_flash','2026-11-drift','prelim_vs_final','50000/58000',"
        "'needs_review','暂确漂移超 10%',NULL,'2026-12-10 00:30:00')"
    )
    conn.execute(
        "INSERT INTO console_changelog VALUES('2026-12-10','2026-12-09','[\"韩国11月更新\"]','[]','[]','2026-12-10 00:35:00')"
    )
    conn.commit()
    conn.close()
    return tp_dir


def test_dynamic_skill_discovery_and_search_ranking(tmp_path, runtime_root):
    # 动态新增一个用户自定义 Skill 目录，无需改动任何注册表代码即可被发现检索
    custom_root = tmp_path / "custom_skills"
    extra_dir = custom_root / "copper-smelting-watch"
    extra_dir.mkdir(parents=True)
    (extra_dir / "SKILL.md").write_text(
        "---\n"
        "name: copper-smelting-watch\n"
        "category: research\n"
        "description: 铜精矿加工费与南美铜矿海运发运研究方法论。\n"
        "tags: [铜矿, copper, 智利, 秘鲁]\n"
        "tables: [chokepoints_daily, ports_daily]\n"
        "tools: [query_db]\n"
        "---\n\n"
        "# 铜矿专题 SOP\n详细计算步骤正文内容。",
        encoding="utf-8",
    )

    idx = SkillIndex([
        (config.PROJECT_ROOT / "src" / "research" / "skills", "research"),
        (custom_root, "research"),
        (runtime_root / "skills", ""),
    ])

    # 1. 检索结果仅含轻量元数据（不含正文）
    hits_ea = idx.search("韩国 半导体 转口 越南")
    assert hits_ea and hits_ea[0]["name"] == "eastasia-supply-chain"
    assert "content" not in hits_ea[0]

    hits_grain = idx.search("WASDE 大豆 洗船")
    assert hits_grain and hits_grain[0]["name"] == "grain-wasde-chain"

    hits_sea = idx.search("红海 霍尔木兹 BDI 运价")
    assert hits_sea and hits_sea[0]["name"] == "maritime-chokepoints"

    hits_risk = idx.search("乌克兰 乌债 出口禁令 新闻")
    assert hits_risk and hits_risk[0]["name"] == "policy-sovereign-risk"

    hits_custom = idx.search("智利 铜矿")
    assert hits_custom and hits_custom[0]["name"] == "copper-smelting-watch"

    # 2. 按需加载正文
    loaded = idx.load("copper-smelting-watch")
    assert loaded["ok"] is True
    assert "详细计算步骤正文内容" in loaded["content"]
    assert loaded["recommended_tools"] == ["query_db"]


def test_atomic_toolkit_fixed_six_tools_and_readonly_queries(tmp_path, runtime_root):
    tp_dir = _make_sample_db(tmp_path, runtime_root)
    tk = AtomicToolkit(
        db_path=tp_dir / "data" / "trade_pulse.db",
        tp_root=tp_dir,
        today=_dt.date(2026, 12, 13),
    )

    assert tk.tool_names == (
        "search_skills",
        "load_skill",
        "get_data_catalog",
        "get_console_snapshot",
        "query_db",
        "search_texts",
    )
    assert len(tk.mcp_tool_schemas()) == 6
    assert len(tk.openai_tool_schemas()) == 6

    # 1. get_data_catalog：表新鲜度、分片、列结构与 HS6 词典查询
    cat = tk.call("get_data_catalog", {"tables": ["korea_flash"], "lookup_term": "8542"})
    assert cat["ok"] is True
    assert cat["tables"]["partner_monthly:TW"]["latest"] == "2026-11"
    assert cat["tables"]["partner_monthly:VN"]["latest"] == "2026-11"
    assert any(c["name"] == "semis_usd" for c in cat["schemas"]["korea_flash"])
    assert any(h["key"].startswith("8542") for h in cat["dictionary_matches"])

    # 2. get_console_snapshot：同口径摘要 + 校验告警 + 近期异动
    snap = tk.call("get_console_snapshot", {"include_changelog_days": 3})
    assert snap["ok"] is True
    assert snap["summary"]["anomaly_counts"]["total"] == 1
    assert len(snap["verify_flags"]) == 1
    assert snap["verify_flags"][0]["verdict"] == "needs_review"
    assert len(snap["recent_changelog"]) == 1

    # 3. query_db：只读 SELECT 与 WITH 正常返回，写操作拒绝
    q_ok = tk.call("query_db", {"sql": "SELECT period, exp_usd FROM korea_flash WHERE seg='M'"})
    assert q_ok["ok"] is True and q_ok["rows"] == [["2026-11-30", 58000.0]]

    q_bad = tk.call("query_db", {"sql": "WITH x AS (SELECT 1) DELETE FROM korea_flash"})
    assert q_bad["ok"] is False

    # 4. search_texts：同时检索新闻与公告并包裹围栏
    txt = tk.call("search_texts", {"query": "rice", "source": "news"})
    assert txt["ok"] is True
    assert txt["counts"]["news"] == 1
    assert "<external_trade_text>" in txt["fenced_texts"]
    assert "India eases rice curb" in txt["fenced_texts"]

    arch = tk.call("search_texts", {"query": "58000", "source": "korea_flash"})
    assert arch["ok"] is True and arch["counts"]["archive"] == 1


def test_mcp_server_jsonrpc_and_stdio_both_framings(tmp_path, runtime_root):
    tp_dir = _make_sample_db(tmp_path, runtime_root)
    tk = AtomicToolkit(db_path=tp_dir / "data" / "trade_pulse.db", tp_root=tp_dir)
    server = MCPServer(toolkit=tk)

    # 1. initialize / notification / ping / tools/list / tools/call
    init_resp = server.handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-03-26"},
    })
    assert init_resp["result"]["protocolVersion"] == "2025-03-26"
    assert init_resp["result"]["serverInfo"]["name"] == "tradepulse-mcp"

    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}

    list_resp = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert len(list_resp["result"]["tools"]) == 6

    call_resp = server.handle_message({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "search_skills", "arguments": {"query": "大豆"}},
    })
    assert call_resp["result"]["isError"] is False
    parsed_text = json.loads(call_resp["result"]["content"][0]["text"])
    assert parsed_text["results"][0]["name"] == "grain-wasde-chain"

    bad_method = server.handle_message({"jsonrpc": "2.0", "id": 5, "method": "unknown/op"})
    assert bad_method["error"]["code"] == -32601

    # 2. stdio NDJSON 端到端
    ndjson_in = io.BytesIO(
        (json.dumps({"jsonrpc": "2.0", "id": 10, "method": "ping"}) + "\n").encode("utf-8")
    )
    ndjson_out = io.BytesIO()
    assert run_stdio_server(tk, stdin=ndjson_in, stdout=ndjson_out) == 0
    assert json.loads(ndjson_out.getvalue().decode("utf-8").strip())["id"] == 10

    # 3. stdio Content-Length (LSP) 帧端到端
    req_bytes = json.dumps({"jsonrpc": "2.0", "id": 11, "method": "tools/list"}).encode("utf-8")
    lsp_in = io.BytesIO(f"Content-Length: {len(req_bytes)}\r\n\r\n".encode("ascii") + req_bytes)
    lsp_out = io.BytesIO()
    assert run_stdio_server(tk, stdin=lsp_in, stdout=lsp_out) == 0
    raw_lsp = lsp_out.getvalue().decode("utf-8")
    assert raw_lsp.startswith("Content-Length: ")
    body = raw_lsp.split("\r\n\r\n", 1)[1]
    assert len(json.loads(body)["result"]["tools"]) == 6


def test_research_session_dynamic_skill_then_query_loop(tmp_path, runtime_root, isolated_store):
    tp_dir = _make_sample_db(tmp_path, runtime_root)
    tk = AtomicToolkit(db_path=tp_dir / "data" / "trade_pulse.db", tp_root=tp_dir)

    # 模拟多轮 Tool-Calling：Turn 1 搜 Skill → Turn 2 加载 Skill → Turn 3 查库 → Turn 4 总结
    scripted = iter([
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "c1",
                "type": "function",
                "function": {"name": "search_skills", "arguments": json.dumps({"query": "韩国 半导体"})},
            }],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "c2",
                "type": "function",
                "function": {"name": "load_skill", "arguments": json.dumps({"name": "eastasia-supply-chain"})},
            }],
        },
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "c3",
                "type": "function",
                "function": {
                    "name": "query_db",
                    "arguments": json.dumps({"sql": "SELECT period, exp_usd, semis_usd FROM korea_flash WHERE seg='M'"}),
                },
            }],
        },
        {
            "role": "assistant",
            "content": "2026-11 韩国全月出口 58,000 M USD，其中半导体 12,500 M USD（截止 2026-11-30）。",
        },
    ])
    seen_tool_counts: list[int] = []

    def fake_llm(messages, tools, usage):
        seen_tool_counts.append(len(tools))
        usage["prompt_tokens"] += 100
        usage["completion_tokens"] += 30
        usage["total_tokens"] += 130
        usage["calls"] += 1
        return next(scripted)

    res = run_research_turn(
        "查一下韩国最新全月出口和半导体规模",
        toolkit=tk,
        save_report=True,
        llm_fn=fake_llm,
    )
    assert res.ok is True
    assert "58,000" in res.answer
    assert res.loaded_skills == ["eastasia-supply-chain"]
    assert [s["tool"] for s in res.steps] == ["search_skills", "load_skill", "query_db"]
    # 无论未来增加多少 Skill，每次传给模型的工具 Schema 恒定为 6 个
    assert seen_tool_counts == [6, 6, 6, 6]
    assert res.usage["calls"] == 4
    assert res.report_path and Path(res.report_path).is_file()


def test_research_session_enforces_max_steps_ceiling(tmp_path, runtime_root):
    tp_dir = _make_sample_db(tmp_path, runtime_root)
    tk = AtomicToolkit(db_path=tp_dir / "data" / "trade_pulse.db", tp_root=tp_dir)

    def looping_llm(messages, tools, usage):
        if tools:
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "loop",
                    "type": "function",
                    "function": {"name": "search_skills", "arguments": '{"query":"东亚"}'},
                }],
            }
        return {"role": "assistant", "content": "已达步数上限，基于已有信息给出简要结论。"}

    sess = ResearchSession(toolkit=tk, max_steps=2, llm_fn=looping_llm)
    res = sess.ask("测试步数上限")
    assert res.ok is True
    assert len(res.steps) == 2
    assert "已达步数上限" in res.answer


def test_call_openai_tools_parses_tool_calls_and_traces(monkeypatch, isolated_store, fake_httpx_client):
    body = {
        "choices": [{
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": "call_abc",
                    "type": "function",
                    "function": {"name": "search_skills", "arguments": '{"query":"半导体"}'},
                }],
            },
        }],
        "usage": {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145},
    }
    sent: list[dict] = []
    monkeypatch.setattr(provider.httpx, "Client", fake_httpx_client([(body, 200, "")], sent_payloads=sent))
    usage = provider.new_usage()
    msg = provider.call_openai_tools(
        base_url="https://api.example.invalid",
        api_key="sk-testsecretkey1234567890",
        model="demo-model",
        messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "search_skills", "parameters": {"type": "object"}}}],
        usage=usage,
        label="test_research_tools",
    )
    assert msg["tool_calls"][0]["function"]["name"] == "search_skills"
    assert usage["total_tokens"] == 145 and usage["calls"] == 1
    assert sent and sent[0]["tool_choice"] == "auto"


def test_action_total_token_usage_written_and_rendered_at_console_top(
    tmp_path, runtime_root, isolated_store, monkeypatch, load_reality_console, fake_httpx_client,
):
    from src import registry
    from src.orchestrator import PostHook, run_orchestrator

    provider.reset_session_usage()
    # 模拟一个 PostHook 在编排运行期间直接通过 provider 调用 LLM，验证所有 Agent 总和被自动累加
    hook_body = {
        "choices": [{"message": {"content": '{"ok": true}'}}],
        "usage": {"prompt_tokens": 400, "completion_tokens": 80, "total_tokens": 480},
    }
    monkeypatch.setattr(provider.httpx, "Client", fake_httpx_client([(hook_body, 200, "")]))

    def fake_collect(mod: str) -> dict:
        return {
            "module": mod,
            "host_group": registry.COLLECTOR_BY_MODULE[mod].host_group or mod,
            "ok": True,
            "exit_code": 0,
            "duration_s": 0.01,
            "tail": "ok",
            "silent_failure": None,
            "used_proxy": False,
        }

    def post_hook_fn(_subset, _ctx):
        u = provider.new_usage()
        provider.call_openai_json(
            base_url="https://api.example.invalid",
            api_key="sk-hookkey1234567890",
            model="demo",
            system_prompt="sys",
            payload={"x": 1},
            validator=lambda _o: "",
            usage=u,
            label="post_hook_agent",
        )
        return {"name": "llm_hook", "ok": True, "summary": "done"}

    fmap = {t: "2026-12-10" for t in registry.CADENCE}
    run_orchestrator(
        today="2026-12-10",
        dry_run=False,
        use_llm_plan=False,
        run_extract=False,
        collect_fn=fake_collect,
        post_hooks=[
            PostHook(
                name="llm_hook",
                requires=("portwatch",),
                description="模拟跨 Skill LLM 整合 Hook",
                handler=post_hook_fn,
            )
        ],
        freshness_map=fmap,
        pending_extracts={},
        recent_failures=set(),
        wasde_dates=["2026-12-10"],
    )

    usage_file = config.run_usage_file()
    assert usage_file.is_file()
    saved = json.loads(usage_file.read_text(encoding="utf-8"))
    assert saved["prompt_tokens"] == 400
    assert saved["completion_tokens"] == 80
    assert saved["total_tokens"] == 480
    assert saved["calls"] == 1

    # 控制台读取 run-usage.json 并写入 §〇、近期更新动态（独立换行持久化展示）
    db, rc = load_reality_console("rc_token_banner_test")
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    conn.execute("INSERT INTO ports_meta(portid) VALUES ('port1188')")
    conn.commit()
    monkeypatch.setenv("TPA_RUN_USAGE_FILE", str(usage_file))
    rc.ROOT = tmp_path / "console"
    rc.CHARTS = rc.ROOT / "charts"
    rc.DATA = rc.ROOT / "data"
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    rc.build(conn, cfg)
    stored = conn.execute("SELECT token_usage FROM console_changelog ORDER BY run_date DESC LIMIT 1").fetchone()
    conn.close()

    assert stored is not None and json.loads(stored[0])["prompt_tokens"] == 400
    html_out = (rc.ROOT / "index.html").read_text(encoding="utf-8")
    assert "〇、近期更新动态" in html_out
    assert "class='cl-token'" in html_out
    assert "Action Token：输入 <b>400</b> ｜ 输出 <b>80</b> ｜ 合计 <b>480</b>" in html_out
    assert html_out.index("〇、近期更新动态") < html_out.index("class='cl-token'")

    summary_out = json.loads((rc.ROOT / "summary.json").read_text(encoding="utf-8"))
    assert summary_out["token_usage"]["prompt_tokens"] == 400
    assert summary_out["token_usage"]["completion_tokens"] == 80
    assert summary_out["token_usage"]["total_tokens"] == 480


def test_freshness_collect_honors_custom_db_path(tmp_path, runtime_root):
    from src.tools import freshness as fw

    tp_dir = _make_sample_db(tmp_path, runtime_root)
    fmap = fw.collect(db_path=tp_dir / "data" / "trade_pulse.db")
    assert fmap["korea_flash"] == "2026-11-30"
    assert fmap["partner_monthly:TW"] == "2026-11"
    assert fmap["partner_monthly:VN"] == "2026-11"
