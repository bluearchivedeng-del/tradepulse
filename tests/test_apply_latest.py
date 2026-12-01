"""apply --latest 事件选择器单测(incident_store.latest_needs_human)。

2026-11-24 用户裁决"要加上":修复档从"fixture 题库重演"升级为"诊断史真事件
接诊"——挑最近一条 needs_human 重构 incident 入图。评测事件不进库(写入侧
source 守卫,见 is_replay_incident),故选择器只按 verdict 挑即可。
"""
import pytest

from src.tools import incident_store as IS


@pytest.fixture()
def isolated_store(tmp_path, monkeypatch):
    import src.config as config
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setattr(IS, "_CONN", None)


def _record(module, error, verdict="needs_human", source="scan"):
    IS.record({"module": module, "source": source, "error": error},
              {"verdict": verdict, "hypothesis": "A_endpoint", "llm": "mock",
               "usage": {}, "evidence": ["e"]}, "")


def test_picks_latest_needs_human(isolated_store):
    _record("exportsales", "HTTP Error 403")
    _record("portwatch", "code 499", verdict="diagnosed")   # 更新但非待修
    rec = IS.latest_needs_human()
    assert rec and rec["module"] == "exportsales" and rec["error"] == "HTTP Error 403"
    assert set(rec) == {"id", "ts", "module", "kind", "source", "error"}


def test_module_filter(isolated_store):
    _record("exportsales", "e1")
    _record("ukrbonds-mi", "e2")
    assert IS.latest_needs_human(module="ukrbonds-mi")["module"] == "ukrbonds-mi"
    assert IS.latest_needs_human(module="tradenow") is None


def test_empty_store_returns_none(isolated_store):
    assert IS.latest_needs_human() is None


def test_diagnosed_only_store_returns_none(isolated_store):
    _record("portwatch", "code 499", verdict="diagnosed")
    assert IS.latest_needs_human() is None
