"""采集器统一注册表(src/registry.py)一致性单测:确保各模块派生视图同源对齐。"""
from src import config, registry
from src.tools import freshness, http_probe, read_log, run_one


def test_registry_views_match_consumer_exports():
    assert config.NEED_PROXY == registry.NEED_PROXY == {"newswatch", "market", "ukrbonds"}
    assert http_probe.ENDPOINTS == registry.ENDPOINTS
    assert run_one.ENTRIES == registry.ENTRIES
    assert read_log._LEG_ALIAS == registry.LEG_ALIASES
    assert freshness.CADENCE == registry.CADENCE


def test_all_cadence_modules_have_endpoints():
    for table, (mod, max_age) in registry.CADENCE.items():
        assert mod in registry.ENDPOINTS, f"表 {table} 归属模块 {mod} 缺少 ENDPOINTS 定义"
        assert max_age > 0
