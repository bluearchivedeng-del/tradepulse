"""事件存储:防污染守卫 + 经验检索 + 复发检测(最新假设优先级而非字典序)+ 24h 去重。"""
import pytest

import src.config as config
from src.tools import incident_store


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setattr(incident_store, "_CONN", None)
    yield


def _final(verdict="needs_human", hypothesis="A_endpoint"):
    return {"verdict": verdict, "hypothesis": hypothesis, "usage": {},
            "evidence": ["e1"], "llm": "mock"}


def test_replay_incidents_not_recorded():
    assert incident_store.record(
        {"module": "portwatch", "source": "fixture:x", "error": "e"}, _final(), "") is None
    assert incident_store.record(
        {"module": "portwatch", "source": "batch-replay:y", "error": "e",
         "replay_stdout": "z"}, _final(), "") is None
    assert incident_store.stats()["total"] == 0


def test_live_incident_recorded_and_queryable():
    incident_store.record({"module": "usda", "source": "scan", "error": "timeout"},
                          _final(), "/tmp/r.md")
    sims = incident_store.similar("usda")
    assert len(sims) == 1 and sims[0]["hypothesis"] == "A_endpoint"
    assert incident_store.similar("portwatch") == []


def test_recurrence_flags_repeat_offenders():
    for i in range(3):
        incident_store.record({"module": "market", "source": "scan",
                               "error": f"403 #{i}"}, _final(), "")
    rec = incident_store.recurrence(days=7, min_count=3)
    assert [r["module"] for r in rec] == ["market"]
    assert rec[0]["count"] == 3
    # 阈值之下的单例模块不上榜
    incident_store.record({"module": "usda", "source": "scan", "error": "x"},
                          _final(), "")
    assert "usda" not in [r["module"] for r in
                          incident_store.recurrence(days=7, min_count=3)]


def test_recurrence_uses_latest_hypothesis_not_ascii_max():
    """回归测试:早期记录为 unknown,后续记录为 T_transient 时,recurrence 必须报最新的
    T_transient,而非按 SQLite MAX(hypothesis) 字典序错报 unknown('u' > 'T')。"""
    incident_store.record({"module": "tradenow", "source": "watchdog",
                           "error": "stale"}, _final("needs_human", "unknown"), "")
    incident_store.record({"module": "tradenow", "source": "scan",
                           "error": "429 #1"}, _final("diagnosed", "T_transient"), "")
    incident_store.record({"module": "tradenow", "source": "scan",
                           "error": "429 #2"}, _final("diagnosed", "T_transient"), "")
    rec = incident_store.recurrence(days=7, min_count=3)
    assert len(rec) == 1
    assert rec[0]["module"] == "tradenow"
    assert rec[0]["hypothesis"] == "T_transient"


def test_seen_recent_dedup_window():
    incident_store.record({"module": "portwatch", "source": "scan",
                           "error": "HTTPError: 400 Bad Request"}, _final(), "")
    assert incident_store.seen_recent("portwatch", "HTTPError: 400 Bad Request")
    assert incident_store.seen_recent("portwatch", "HTTPError: 400")  # 前缀匹配
    assert not incident_store.seen_recent("portwatch", "timeout")      # 同模块不同错
    assert not incident_store.seen_recent("usda", "HTTPError: 400")    # 不同模块


def test_agent_day_report_and_chain_alert(tmp_path, monkeypatch):
    import types
    from src.daily_ops import run_agent_day as cmd_agent_day
    from src.tools import freshness as fw, read_log

    monkeypatch.setattr(config, "TP_ROOT", tmp_path)
    monkeypatch.setattr(read_log, "scan", lambda **kw: [])
    monkeypatch.setattr(fw, "watchdog_incidents", lambda: [])
    monkeypatch.setattr(fw, "chain_alive", lambda: (False, "mtime=非今日,尾部无开始标记"))

    incident_store.record({"module": "portwatch", "source": "scan", "error": "HTTPError: 400"},
                          _final(), "")
    rc = cmd_agent_day(types.SimpleNamespace())
    assert rc == 0
    daily_reports = list((tmp_path / "reports").glob("daily-*.md"))
    att_reports = list((tmp_path / "reports").glob("ATTENTION-*.md"))
    assert len(daily_reports) == 1 and len(att_reports) == 1
    assert "哨兵 0 项 + 采集链断链" in daily_reports[0].read_text(encoding="utf-8")
    assert "采集链" in att_reports[0].read_text(encoding="utf-8")
