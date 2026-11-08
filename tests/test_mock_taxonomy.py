"""MockLLM 分级规则表测:判例特异度顺序 + usage 计数。"""
from src.llm.mock_llm import MockLLM


def _classify(payload):
    return MockLLM().decide("classify", payload)["hypothesis"]


def test_reproduce_ok_is_transient():
    assert _classify({"module": "usda", "error": "HTTP 500",
                      "reproduce_ok": True}) == "T_transient"


def test_market_403_is_config_not_dead():
    """判例特异度先于通用 4xx:market 直连 403=代理腿,非站点死亡。"""
    assert _classify({"module": "market", "error": "HTTPError: 403 Forbidden",
                      "reproduce_ok": False}) == "B_config"


def test_fas_403_is_request_shape():
    assert _classify({"module": "exportsales", "error": "HTTPError: 403 Forbidden",
                      "reproduce_ok": False}) == "A_endpoint"


def test_generic_403_is_dead():
    assert _classify({"module": "ukrbonds", "error": "HTTPError: 403 Forbidden",
                      "reproduce_ok": False}) == "E_dead"


def test_429_persistent_is_endpoint():
    assert _classify({"module": "exportsales", "error": "429 Too Many Requests",
                      "reproduce_ok": False}) == "A_endpoint"


def test_data_quality_bypasses_reproduce_ok():
    """数据质量事件与阶梯正交:复现成功不得关闭(内洞判例)。"""
    assert _classify({"module": "portwatch", "kind": "data_quality",
                      "error": "覆盖检查:缺一周", "reproduce_ok": True}) == "unknown"


def test_fgis_timeout_transient_others_unknown():
    assert _classify({"module": "context", "error": "URLError: timed out",
                      "reproduce_ok": False}) == "T_transient"
    assert _classify({"module": "usda", "error": "URLError: timed out",
                      "reproduce_ok": False}) == "unknown"


def test_usage_counts_calls_not_tokens():
    m = MockLLM()
    m.decide("classify", {"module": "usda", "error": "x", "reproduce_ok": True})
    m.decide("propose", {"module": "usda", "hypothesis": "T_transient"})
    assert m.usage["calls"] == 2
    assert m.usage["total_tokens"] == 0
