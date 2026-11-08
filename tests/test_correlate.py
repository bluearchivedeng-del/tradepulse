"""supervisor 跨事件关联规则(确定性,判例驱动)。"""
from src.graph.supervisor import _correlate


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
