"""supervisor 跨事件关联规则(确定性,判例驱动)。"""
from src.graphs.diagnosis.graph import _correlate


def _r(module, verdict, hypothesis="A_endpoint", error=""):
    return {"module": module, "verdict": verdict, "hypothesis": hypothesis,
            "error": error, "tokens": 0, "calls": 0}


def test_same_host_429_storm():
    """portwatch+tradenow 同上游 ArcGIS 且含 429 → 上游限流风暴,勿逐例改码。"""
    corr = _correlate([
        _r("portwatch", "needs_human", error="429 Too Many Requests"),
        _r("tradenow", "needs_human", error="429 Too Many Requests")])
    assert any("上游限流风暴" in c for c in corr)


def test_multi_transient_is_noise():
    corr = _correlate([_r("portwatch", "diagnosed", "T_transient"),
                       _r("tradenow", "diagnosed", "T_transient")])
    assert any("瞬时自愈" in c and "勿逐例" in c for c in corr)


def test_diagnosed_excluded_from_host_grouping():
    corr = _correlate([_r("portwatch", "diagnosed"),
                       _r("tradenow", "diagnosed")])
    assert not any("并发失败" in c for c in corr)


def test_no_correlation():
    assert _correlate([_r("usda", "needs_human")]) == []


def test_same_hypothesis_needs_human_common_root():
    """规则③:多模块同假设 needs_human → 共同根因面提示(B_config→环境)。"""
    corr = _correlate([_r("market", "needs_human", "B_config"),
                       _r("newswatch", "needs_human", "B_config")])
    assert any("2 例同为 B_config" in c and "环境共同根因" in c for c in corr)


def test_rule3_skips_diagnosed_and_unknown_hyp():
    assert not any("例同为" in c for c in _correlate(
        [_r("usda", "diagnosed", "A_endpoint"),
         _r("context", "diagnosed", "A_endpoint"),
         _r("portwatch", "needs_human", "-")]))
