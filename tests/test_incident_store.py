"""事件存储:防污染守卫 + 经验检索 + 复发检测(最新假设优先级而非字典序)+ 24h 去重。"""
import pytest

import src.config as config
from src.tools import incident_store

pytestmark = pytest.mark.usefixtures("isolated_store")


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


def _backdate(row_id: int, days_ago: int) -> None:
    conn = incident_store._conn()
    conn.execute(
        "UPDATE incidents SET ts = datetime('now', 'localtime', ?) WHERE id = ?",
        (f"-{days_ago} days", row_id),
    )
    conn.commit()


def test_recent_days_window():
    old_id = incident_store.record(
        {"module": "tradenow", "source": "scan", "error": "old err"}, _final(), ""
    )
    new_id = incident_store.record(
        {"module": "ukrbonds", "source": "scan", "error": "new err"}, _final(), ""
    )
    assert old_id is not None and new_id is not None
    _backdate(old_id, 10)
    _backdate(new_id, 2)

    all_rows = incident_store.recent(limit=10)
    assert {r["id"] for r in all_rows} == {old_id, new_id}

    win_rows = incident_store.recent(limit=10, days=7)
    assert [r["id"] for r in win_rows] == [new_id]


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
    incident_store.record({"module": "market", "source": "scan", "error": "retired"},
                          _final(), "")
    rc = cmd_agent_day(types.SimpleNamespace())
    assert rc == 0
    daily_reports = list((tmp_path / "reports").glob("daily-*.md"))
    att_reports = list((tmp_path / "reports").glob("ATTENTION-*.md"))
    assert len(daily_reports) == 1 and len(att_reports) == 1
    body = daily_reports[0].read_text(encoding="utf-8")
    assert "哨兵 0 项 + 采集链断链" in body
    assert "## 近 7 日未恢复诊断（今日采集链未运行，无法确认恢复）" in body
    assert "portwatch → needs_human(A_endpoint)" in body
    assert "market →" not in body
    assert "采集链" in att_reports[0].read_text(encoding="utf-8")


def test_agent_day_hides_recovered_and_old_incidents(tmp_path, monkeypatch):
    """今日采集正常且无报错/无哨兵滞后时，近 7 日已恢复及超过 7 日的历史记录均不展示。"""
    import types
    from src.daily_ops import run_agent_day as cmd_agent_day
    from src.tools import freshness as fw, read_log

    monkeypatch.setattr(config, "TP_ROOT", tmp_path)
    monkeypatch.setattr(read_log, "scan", lambda **kw: [])
    monkeypatch.setattr(fw, "watchdog_incidents", lambda: [])
    monkeypatch.setattr(fw, "chain_alive", lambda: (True, "今日有开始标记(mtime=今日)"))

    rec_id = incident_store.record(
        {"module": "ukrbonds", "source": "scan", "error": "HTTP 502"},
        _final("blind_spot", "E_dead"), "",
    )
    old_id = incident_store.record(
        {"module": "tradenow", "source": "scan", "error": "HTTP 400"},
        _final("needs_human", "A_endpoint"), "",
    )
    assert rec_id is not None and old_id is not None
    _backdate(rec_id, 1)
    _backdate(old_id, 10)

    rc = cmd_agent_day(types.SimpleNamespace())
    assert rc == 0
    daily = next((tmp_path / "reports").glob("daily-*.md")).read_text(encoding="utf-8")
    assert "累计 2 例" in daily
    assert "## 近 7 日未恢复诊断\n- 无" in daily
    assert "ukrbonds →" not in daily
    assert "tradenow →" not in daily
    assert list((tmp_path / "reports").glob("ATTENTION-*.md")) == []


def test_agent_day_shows_only_unrecovered_within_7d(tmp_path, monkeypatch):
    """今日仍有报错的模块保留近 7 日记录；超过 7 日及今日已恢复模块不展示。"""
    import types
    from src.daily_ops import run_agent_day as cmd_agent_day
    from src.tools import freshness as fw, read_log

    monkeypatch.setattr(config, "TP_ROOT", tmp_path)
    monkeypatch.setattr(
        read_log, "scan",
        lambda **kw: [{"module": "ukrbonds", "error": "HTTP 502"}],
    )
    monkeypatch.setattr(fw, "watchdog_incidents", lambda: [])
    monkeypatch.setattr(fw, "chain_alive", lambda: (True, "今日有开始标记(mtime=今日)"))

    old_ukr = incident_store.record(
        {"module": "ukrbonds", "source": "scan", "error": "old 502"},
        _final("blind_spot", "E_dead"), "",
    )
    recent_ukr = incident_store.record(
        {"module": "ukrbonds", "source": "scan", "error": "HTTP 502"},
        _final("blind_spot", "E_dead"), "",
    )
    recovered_tn = incident_store.record(
        {"module": "tradenow", "source": "scan", "error": "429"},
        _final("needs_human", "A_endpoint"), "",
    )
    assert old_ukr is not None and recent_ukr is not None and recovered_tn is not None
    _backdate(old_ukr, 9)
    _backdate(recovered_tn, 1)

    rc = cmd_agent_day(types.SimpleNamespace())
    assert rc == 0
    daily = next((tmp_path / "reports").glob("daily-*.md")).read_text(encoding="utf-8")
    assert f"#{recent_ukr} " in daily
    assert f"#{old_ukr} " not in daily
    assert f"#{recovered_tn} " not in daily


def test_agent_day_keeps_deduped_watchdog_unrecovered_visible(tmp_path, monkeypatch):
    """24h 去重跳过二次诊断的新鲜度哨兵告警，仍视为未恢复并继续展示近 7 日记录。"""
    import types
    from src.daily_ops import run_agent_day as cmd_agent_day
    from src.tools import freshness as fw, read_log

    err = "新鲜度哨兵:bond_daily 最新 2026-11-20(距今 19 天,容忍 ≤10 天)"
    monkeypatch.setattr(config, "TP_ROOT", tmp_path)
    monkeypatch.setattr(read_log, "scan", lambda **kw: [])
    monkeypatch.setattr(
        fw, "watchdog_incidents",
        lambda: [{"module": "ukrbonds", "kind": "data_quality", "source": "watchdog", "error": err}],
    )
    monkeypatch.setattr(fw, "chain_alive", lambda: (True, "今日有开始标记(mtime=今日)"))

    wd_id = incident_store.record(
        {"module": "ukrbonds", "kind": "data_quality", "source": "watchdog", "error": err},
        _final("needs_human", "E_dead"), "",
    )
    assert wd_id is not None

    rc = cmd_agent_day(types.SimpleNamespace())
    assert rc == 0
    daily = next((tmp_path / "reports").glob("daily-*.md")).read_text(encoding="utf-8")
    assert "哨兵 0 项" in daily
    assert f"#{wd_id} " in daily
    assert "ukrbonds → needs_human(E_dead)" in daily
