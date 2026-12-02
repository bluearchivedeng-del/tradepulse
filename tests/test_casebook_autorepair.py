"""历史病历库(casebook) + 强 bug 分层判定 + 诊断后直修闭环单测(DESIGN §21)。

覆盖:
  1. 错误指纹归一化(保留 HTTP 状态码,归并动态数字/日期/hex);
  2. 疑似波动识别(429/超时/5xx/连接抖动)与首次 observing 观察态;
  3. 次日健康自动自愈沉淀(observing → transient_no_fix);
  4. 历史瞬时病历在 ingest 中零成本短路 + 表超窗自动打破短路 + replay 零波及;
  5. classify_strong_bug 分层准入门槛与 72h 修复冷却防循环;
  6. record_repair / mark_repair_applied / casebook.md 导出;
  7. _attempt_inline_repairs 端到端串联(跳过波动 / 强 bug 落盘 READY 清单 / 对拍失败降级 / 上限封顶)。
"""
from datetime import datetime, timedelta
import json

import pytest

import src.config as config
from src.cli import _attempt_inline_repairs
from src.codeagent import runner as code_runner
from src.codeagent.runner import classify_strong_bug
from src.graph import nodes as N
from src.llm.mock_llm import MockLLM
from src.tools import incident_store as IS


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setattr(IS, "_CONN", None)
    yield


# —— 1. 错误指纹归一化与波动识别 ——

def test_error_signature_normalizes_dynamic_numbers_but_keeps_http_codes():
    e1 = "API calls quota exceeded (8080 request units)! Retry after 60 sec."
    e2 = "API calls quota exceeded (9120 request units)! Retry after 120 sec."
    assert IS.error_signature(e1) == IS.error_signature(e2)
    assert "400" in IS.error_signature("HTTPError: 400 Bad Request at offset 11200")
    assert "429" in IS.error_signature("HTTP Error 429: Too Many Requests")
    assert "<date>" in IS.error_signature("2026-11-24 10:30:00 timeout after 30.5s")


def test_is_flaky_error_distinguishes_flaky_from_deterministic():
    assert IS.is_flaky_error("HTTP Error 429: Too Many Requests")
    assert IS.is_flaky_error("<urlopen error timed out>")
    assert IS.is_flaky_error("HTTP Error 503: Service Unavailable")
    assert IS.is_flaky_error("ConnectionResetError: [Errno 104] Connection reset by peer")
    assert not IS.is_flaky_error("HTTP Error 400: Bad Request")
    assert not IS.is_flaky_error("HTTP Error 404: Not Found")
    assert not IS.is_flaky_error("KeyError: 'features'")


# —— 2. 病历落库、自愈沉淀与防污染 ——

def test_flaky_first_occurrence_enters_observing_and_graduates_on_healthy_next_day():
    IS.record(
        {"module": "exportsales", "source": "scan", "error": "HTTP Error 429: Too Many Requests"},
        {"verdict": "needs_human", "hypothesis": "A_endpoint",
         "fix_proposal": "限流观察", "llm": "mock", "usage": {}, "evidence": ["e"]},
        "",
    )
    case = IS.lookup_case("exportsales", "HTTP Error 429: Too Many Requests")
    assert case is not None
    assert case["disposition"] == "observing"
    assert case["occurrences"] == 1 and case["active_days"] == 1

    # 当天不会提前沉淀(last_seen_day == today)
    same_day = case["last_seen_day"]
    assert IS.mark_recovered_cases(
        error_modules_today=set(), healthy_modules={"exportsales"}, today=same_day
    ) == []

    # 次日若仍报错也不沉淀
    next_day = (datetime.strptime(same_day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    assert IS.mark_recovered_cases(
        error_modules_today={"exportsales"}, healthy_modules={"exportsales"}, today=next_day
    ) == []

    # 次日无错且表新鲜 → 自动沉淀为 transient_no_fix
    rec = IS.mark_recovered_cases(
        error_modules_today=set(), healthy_modules={"exportsales"}, today=next_day
    )
    assert len(rec) == 1 and rec[0]["module"] == "exportsales"
    updated = IS.lookup_case("exportsales", "HTTP Error 429: Too Many Requests")
    assert updated["disposition"] == "transient_no_fix"
    assert updated["auto_resolved_count"] == 1
    assert "病历自愈证实" in updated["fix_proposal"]


def test_replay_incident_never_touches_casebook():
    IS.record(
        {"module": "portwatch", "source": "fixture:portwatch-deep-paging",
         "error": "HTTPError: 400 Bad Request"},
        {"verdict": "needs_human", "hypothesis": "A_endpoint",
         "fix_proposal": "p", "llm": "mock", "usage": {}, "evidence": ["e"]},
        "",
    )
    assert IS.list_cases() == []


# —— 3. 历史瞬时病历在 ingest 中短路 + 表超窗打破短路 ——

def test_casebook_transient_close_and_ingest_shortcircuit(monkeypatch):
    # 先制造一条已证实自愈的瞬时病历(模拟普通 429 曾自愈)
    IS.record(
        {"module": "exportsales", "source": "scan", "error": "HTTP Error 429: Too Many Requests"},
        {"verdict": "diagnosed", "hypothesis": "T_transient",
         "fix_proposal": "单跑恢复", "llm": "mock", "usage": {}, "evidence": ["e"]},
        "",
    )
    case = IS.lookup_case("exportsales", "HTTP Error 429: Too Many Requests")
    assert case["disposition"] == "transient_no_fix" and case["auto_resolved_count"] == 1

    inc = {"module": "exportsales", "source": "scan", "kind": "error",
           "error": "HTTP Error 429: Too Many Requests"}

    # 表新鲜 → ingest 命中病历直接短路,零模型零复现
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)
    ingest = N.make_nodes(MockLLM())["ingest"]
    out = ingest({"incident": inc})
    assert out.get("verdict") == "diagnosed"
    assert out.get("hypothesis") == "T_transient"
    assert "历史病历" in out["fix_proposal"]

    # 表超容忍窗 → 自动打破短路,放行完整诊断
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: False)
    out_stale = ingest({"incident": inc})
    assert "verdict" not in out_stale

    # 离线 replay → 永不触病历短路(保确定性)
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)
    out_replay = ingest({"incident": {**inc, "replay_stdout": "FAIL 429"}})
    assert "verdict" not in out_replay


# —— 4. 强 bug 分层准入门槛(classify_strong_bug) ——

def _diag_res(**kw):
    base = {
        "module": "portwatch",
        "kind": "error",
        "error": "HTTPError: 400 Bad Request",
        "full_error": "HTTPError: 400 Bad Request",
        "hypothesis": "A_endpoint",
        "verdict": "needs_human",
        "reproduce_ok": False,
        "fix_proposal": "收紧分块参数",
    }
    base.update(kw)
    return base


def test_strong_bug_deterministic_repairs_immediately():
    ok, reason = classify_strong_bug(_diag_res(), case=None, fresh_ok=True)
    assert ok is True and "确定性破损" in reason


def test_strong_bug_skips_day1_flaky_but_escalates_on_day2_or_stale():
    flaky = _diag_res(module="exportsales",
                      error="HTTP Error 429: Too Many Requests",
                      full_error="HTTP Error 429: Too Many Requests")
    # 首次 429 + 表新鲜 → 不修,观察
    ok1, reason1 = classify_strong_bug(flaky, case={"active_days": 1}, fresh_ok=True)
    assert ok1 is False and "观察" in reason1

    # 跨 >=2 天持续复现 → 升级强 bug
    ok2, reason2 = classify_strong_bug(flaky, case={"active_days": 2}, fresh_ok=True)
    assert ok2 is True and "跨 2 天" in reason2

    # 表超容忍窗 → 立即升级强 bug
    ok3, reason3 = classify_strong_bug(flaky, case={"active_days": 1}, fresh_ok=False)
    assert ok3 is True and "超新鲜度容忍窗" in reason3


@pytest.mark.parametrize("overrides", [
    {"verdict": "diagnosed"},
    {"verdict": "blind_spot"},
    {"kind": "data_quality"},
    {"reproduce_ok": True},
    {"hypothesis": "unknown"},
    {"hypothesis": "E_dead"},
    {"hypothesis": "D_spa"},
    {"hypothesis": "T_transient"},
])
def test_strong_bug_rejects_non_repairable_categories(overrides):
    ok, _ = classify_strong_bug(_diag_res(**overrides), case=None, fresh_ok=True)
    assert ok is False


def test_strong_bug_respects_repair_cooldown():
    recent_ts = (datetime.now() - timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S")
    old_ts = (datetime.now() - timedelta(hours=100)).strftime("%Y-%m-%d %H:%M:%S")
    ok_cool, reason = classify_strong_bug(
        _diag_res(),
        case={"last_repaired_at": recent_ts, "last_repair_status": "canary_failed"},
        fresh_ok=True,
    )
    assert ok_cool is False and "冷却期" in reason

    ok_ready, _ = classify_strong_bug(
        _diag_res(),
        case={"last_repaired_at": old_ts, "last_repair_status": "canary_failed"},
        fresh_ok=True,
    )
    assert ok_ready is True


# —— 5. 修复回写与病历本 Markdown 导出 ——

def test_repair_recording_mark_applied_and_markdown_export(tmp_path):
    err = "HTTPError: 400 Bad Request"
    IS.record(
        {"module": "portwatch", "source": "scan", "error": err},
        {"verdict": "needs_human", "hypothesis": "A_endpoint",
         "fix_proposal": "单块从 3 收到 2", "llm": "deepseek",
         "usage": {"total_tokens": 500, "calls": 2}, "evidence": ["e"]},
        "",
    )
    sig = IS.error_signature(err)
    IS.record_repair(
        module="portwatch", error=err, error_sig=sig, status="patch_pending",
        target="skills/src-portwatch/collector.py",
        patch_diff="--- a\n+++ b\n-3\n+2\n", note="分块收紧",
    )
    assert IS.lookup_case("portwatch", err)["disposition"] == "patch_pending"

    assert IS.mark_repair_applied(
        "portwatch", sig, commit_sha="abc1234567890", note="四闸全过"
    )
    case = IS.lookup_case("portwatch", err)
    assert case["disposition"] == "auto_fixed"
    assert case["commit_sha"] == "abc1234567890"

    md_path = IS.export_casebook_md()
    text = md_path.read_text(encoding="utf-8")
    assert "历史病历与修复方案库" in text
    assert "portwatch" in text
    assert "已自动修复" in text
    assert "abc1234" in text
    assert "单块从 3 收到 2" in text
    assert "```diff" in text


# —— 6. 诊断后直修串联(_attempt_inline_repairs) ——

def test_inline_repairs_skips_flaky_and_emits_manifest_for_strong_bug(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "sandboxed", lambda: True)
    monkeypatch.setattr(config, "CODE_AGENT", "api")
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)

    patch_file = tmp_path / "patches" / "20261125-090000-portwatch.patch"
    patch_file.parent.mkdir(parents=True, exist_ok=True)
    patch_file.write_text("--- a\n+++ b\n-3\n+2\n", encoding="utf-8")

    # 预先写入两条诊断记录以建立 casebook
    flaky_err = "HTTP Error 429: Too Many Requests"
    strong_err = "HTTPError: 400 Bad Request"
    IS.record({"module": "exportsales", "source": "scan", "error": flaky_err},
              {"verdict": "needs_human", "hypothesis": "A_endpoint",
               "fix_proposal": "退避观察", "llm": "mock", "usage": {}, "evidence": ["e"]}, "")
    IS.record({"module": "portwatch", "source": "scan", "error": strong_err},
              {"verdict": "needs_human", "hypothesis": "A_endpoint",
               "fix_proposal": "分块 3→2", "llm": "mock", "usage": {}, "evidence": ["e"]}, "")

    called = []

    def fake_run_code_agent(module, proposal, case_id, verify_live=True, error="", is_replay=False):
        called.append((module, proposal, error, is_replay))
        return {
            "ok": True, "stage": "done", "target": "skills/src-portwatch/collector.py",
            "note": "分块 3→2", "diff": "--- a\n+++ b\n-3\n+2\n",
            "patch": str(patch_file),
            "verify": {"ok": True},
            "canary": {"ok": True, "reason": "不一致率 0.0%"},
            "error_sig": IS.error_signature(error),
            "llm": "code-api", "usage": {"total_tokens": 1200, "calls": 1},
        }

    monkeypatch.setattr(code_runner, "run_code_agent", fake_run_code_agent)

    events = _attempt_inline_repairs([
        _diag_res(module="exportsales", error=flaky_err, full_error=flaky_err),
        _diag_res(module="portwatch", error=strong_err, full_error=strong_err),
    ])
    assert len(called) == 1 and called[0][0] == "portwatch"
    assert called[0][3] is False
    assert [e["action"] for e in events] == ["skipped", "ready_for_apply"]
    assert events[0]["observing"] is True

    manifest = config.ready_patch_manifest()
    assert manifest.exists()
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["module"] == "portwatch"
    assert data["patch_file"] == patch_file.name


def test_inline_repairs_downgrades_on_canary_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "sandboxed", lambda: True)
    monkeypatch.setattr(config, "CODE_AGENT", "api")
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)

    strong_err = "HTTPError: 400 Bad Request"
    IS.record({"module": "portwatch", "source": "scan", "error": strong_err},
              {"verdict": "needs_human", "hypothesis": "A_endpoint",
               "fix_proposal": "改参数", "llm": "mock", "usage": {}, "evidence": ["e"]}, "")

    monkeypatch.setattr(code_runner, "run_code_agent", lambda *a, **k: {
        "ok": True, "stage": "done", "target": "skills/src-portwatch/collector.py",
        "note": "改参数", "diff": "diff", "patch": str(tmp_path / "p.patch"),
        "verify": {"ok": True},
        "canary": {"ok": False, "reason": "不一致率 50%"},
        "error_sig": IS.error_signature(strong_err),
        "llm": "code-api", "usage": {"total_tokens": 900, "calls": 1},
    })

    events = _attempt_inline_repairs([_diag_res(error=strong_err, full_error=strong_err)])
    assert events[0]["action"] == "canary_failed"
    assert not config.ready_patch_manifest().exists()
    case = IS.lookup_case("portwatch", strong_err)
    assert case["last_repair_status"] == "canary_failed"
    assert case["disposition"] == "patch_pending"


def test_verify_failed_maps_to_needs_human_not_patch_pending():
    err = "PortWatch API 错误: {'code': 400, 'message': 'Object reference not set'}"
    IS.record(
        {"module": "tradenow", "source": "scan", "error": err},
        {"verdict": "needs_human", "hypothesis": "A_endpoint",
         "fix_proposal": "核对服务名", "llm": "deepseek", "usage": {}, "evidence": ["e"]},
        "",
    )
    IS.record_repair(
        module="tradenow", error=err, status="verify_failed",
        target="skills/src-tradenow/collector.py", patch_diff="diff", note="沙箱验证未过",
    )
    case = IS.lookup_case("tradenow", err)
    assert case["last_repair_status"] == "verify_failed"
    assert case["disposition"] == "needs_human"
    assert IS.in_repair_cooldown(case)


def test_agent_day_report_includes_all_dispositions_and_chain_alert(tmp_path, monkeypatch):
    import types
    from src.cli import cmd_agent_day
    from src.tools import freshness as fw, read_log

    monkeypatch.setattr(config, "TP_ROOT", tmp_path)
    monkeypatch.setattr(read_log, "scan", lambda **kw: [])
    monkeypatch.setattr(fw, "watchdog_incidents", lambda: [])
    monkeypatch.setattr(fw, "collect", lambda: {})
    monkeypatch.setattr(fw, "chain_alive", lambda: (False, "mtime=非今日,尾部无开始标记"))

    IS.record({"module": "exportsales", "source": "scan", "error": "HTTP Error 403: Forbidden"},
              {"verdict": "blind_spot", "hypothesis": "E_dead", "fix_proposal": "", "llm": "mock", "usage": {}, "evidence": []}, "")
    IS.record({"module": "portwatch", "source": "scan", "error": "HTTPError: 400 Bad Request"},
              {"verdict": "needs_human", "hypothesis": "A_endpoint", "fix_proposal": "", "llm": "mock", "usage": {}, "evidence": []}, "")
    IS.record_repair(module="tradenow", error="refused err", status="refused", note="环境问题")

    rc = cmd_agent_day(types.SimpleNamespace(auto_repair=False, no_verify=True))
    assert rc == 0
    daily_reports = list((tmp_path / "reports").glob("daily-*.md"))
    assert len(daily_reports) == 1
    body = daily_reports[0].read_text(encoding="utf-8")
    assert "哨兵 0 项 + 采集链断链" in body
    assert "共 3 份" in body
    assert "待人工 1" in body
    assert "盲区 1" in body
    assert "拒绝改码 1" in body
