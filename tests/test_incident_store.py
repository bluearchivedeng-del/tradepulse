"""事件存储:防污染守卫(带 replay 数据的离线事件不入运维史)。"""
import pytest

import src.config as config
from src.tools import incident_store


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setattr(config, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(incident_store, "_CONN", None)
    yield


def _final(verdict="needs_human"):
    return {"verdict": verdict, "hypothesis": "A_endpoint", "usage": {},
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


def test_seen_recent_dedup_window():
    incident_store.record({"module": "portwatch", "source": "scan",
                           "error": "HTTPError: 400 Bad Request"}, _final(), "")
    assert incident_store.seen_recent("portwatch", "HTTPError: 400 Bad Request")
    assert incident_store.seen_recent("portwatch", "HTTPError: 400")  # 前缀匹配
    assert not incident_store.seen_recent("portwatch", "timeout")      # 同模块不同错
    assert not incident_store.seen_recent("usda", "HTTPError: 400")    # 不同模块
