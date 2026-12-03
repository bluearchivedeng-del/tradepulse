"""已知瞬时形态规则结案单测(nodes.transient_close/_module_fresh_enough + ingest 接线)。

对应 DESIGN §7b 扩展(2026-11-24):错误签名 ∈ 已知瞬时族 且该模块全部表在
容忍窗内 → T_transient/diagnosed,零模型零复现;门槛不可知 / data_quality /
replay 事件一律放行完整诊断——失败方向永远倒向"多诊断一次"。
"""
import pytest

from src.graphs.diagnosis import nodes as N
from src.graphs.diagnosis.models import MockLLM
from src.tools import incident_store as IS

# 错误文本取自 2026-11-24 daily.log 原文(判例素材,不编造)
ERR_499 = ("海峡层: PortWatch API 错误: {'code': 499, 'message': 'Token Required', "
           "'messageCode': 'GWM_0003', 'details': ['Token Required']}")
ERR_429 = ("海峡层: PortWatch API 错误: {'code': 429, 'message': 'Unable to perform "
           "query. Too many requests.', 'details': ['API calls quota exceeded "
           "(8080 request units)! maximum allowed request units (6000) per Minute. "
           "Retry after 60 sec.']}")
ERR_DNS = "<urlopen error [Errno -3] Temporary failure in name resolution>"
ERR_ESR_429 = "HTTP Error 429: Too Many Requests"   # ESR/Yahoo 形态:自查可解,不匹配


def _inc(error, module="portwatch", **kw):
    return {"module": module, "error": error, "kind": "error",
            "source": "scan:daily.log", **kw}


# —— 纯函数:签名与门槛 ——

@pytest.mark.parametrize("err", [ERR_499, ERR_429, ERR_DNS])
def test_known_signatures_close(err):
    out = N.transient_close(_inc(err), True)
    assert out and out["verdict"] == "diagnosed"
    assert out["hypothesis"] == "T_transient"
    assert "规则结案" in out["fix_proposal"] and "哨兵" in out["fix_proposal"]


def test_plain_429_not_matched():
    # "HTTP Error 429"(ESR 配额烧穿/Yahoo 限流)不含 request units 词组——
    # 那类是自查可解的配额,须走完整诊断拿到可行动结论
    assert N.transient_close(_inc(ERR_ESR_429, module="exportsales"), True) is None


@pytest.mark.parametrize("fresh", [False, None])
def test_gate_not_green_passes_through(fresh):
    # False=有表超窗(真数据事故);None=新鲜度不可知——都放行完整诊断
    assert N.transient_close(_inc(ERR_499), fresh) is None


def test_data_quality_never_shortcircuits():
    # 数据缺口与错误形态正交(§7b):复现成功都不能关,签名更不能
    inc = _inc(ERR_499)
    inc["kind"] = "data_quality"
    assert N.transient_close(inc, True) is None


def test_unrelated_error_passes_through():
    assert N.transient_close(_inc("HTTP Error 400: Bad Request"), True) is None


# —— ingest 接线(闭包节点直接调用;新鲜度打桩,不读活库) ——

def _ingest(monkeypatch, fresh):
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: fresh)
    return N.make_nodes(MockLLM())["ingest"]


def test_ingest_closes_transient(monkeypatch):
    out = _ingest(monkeypatch, True)({"incident": _inc(ERR_499)})
    assert out.get("verdict") == "diagnosed"
    assert out.get("hypothesis") == "T_transient"


def test_ingest_replay_incident_skips_rule(monkeypatch):
    # replay 事件(带 replay_stdout)不查活库新鲜度——金标准/journal 确定性
    out = _ingest(monkeypatch, True)({"incident": _inc(ERR_499, replay_stdout="…")})
    assert "verdict" not in out and out.get("steps") == 0


def test_ingest_freshness_unknown_passes_through(monkeypatch):
    out = _ingest(monkeypatch, None)({"incident": _inc(ERR_499)})
    assert "verdict" not in out


def test_ingest_retired_wins_over_transient(monkeypatch):
    # 停采短路在前(market 已退役):同文本命中瞬时签名仍按停采结案
    out = _ingest(monkeypatch, True)({"incident": _inc(ERR_429, module="market")})
    assert out.get("verdict") == "diagnosed"
    assert "停采" in out["fix_proposal"]


# —— 剧集去重:同一错误在容忍窗内只报一次(2026-11-24 用户裁决) ——

@pytest.fixture()
def isolated_store(tmp_path, monkeypatch):
    import src.config as config
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setattr(IS, "_CONN", None)


def _record(error, verdict="diagnosed", hypothesis="T_transient", llm="rule"):
    IS.record({"module": "portwatch", "source": "scan", "error": error},
              {"verdict": verdict, "hypothesis": hypothesis, "llm": llm,
               "usage": {}, "evidence": ["e"]}, "")


def test_episode_first_occurrence_not_reported(monkeypatch, isolated_store):
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)
    assert N.transient_episode_reported(_inc(ERR_499)) is False


def test_episode_repeat_after_rule_close_suppressed(monkeypatch, isolated_store):
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)
    _record(ERR_499)
    assert N.transient_episode_reported(_inc(ERR_499)) is True


def test_episode_prior_needs_human_not_suppressed(monkeypatch, isolated_store):
    # 上次同错误是 needs_human(模型/人工路径)→ 不算已报剧集,照常诊断
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)
    _record(ERR_499, verdict="needs_human", hypothesis="unknown", llm="mock")
    assert N.transient_episode_reported(_inc(ERR_499)) is False


def test_episode_stale_tables_not_suppressed(monkeypatch, isolated_store):
    # 表超容忍窗 → 规则整体失效,剧集去重同样不放行(哨兵升级路径在场)
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: False)
    _record(ERR_499)
    assert N.transient_episode_reported(_inc(ERR_499)) is False


def test_scan_filter_drops_reported_episode(monkeypatch, isolated_store):
    from src.cli import _filter_scan_incidents
    monkeypatch.setattr(N, "_module_fresh_enough", lambda m: True)
    monkeypatch.setattr(IS, "seen_recent", lambda m, e, hours=24: False)
    _record(ERR_499)
    assert _filter_scan_incidents([{"module": "portwatch", "error": ERR_499}]) == []
    # 无既有记录/新错误文本 → 正常放行入图
    assert len(_filter_scan_incidents([{"module": "portwatch", "error": ERR_DNS}])) == 1
