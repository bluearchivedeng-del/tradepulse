"""采集器统一注册表(src/registry.py)一致性单测:确保各模块派生视图同源对齐。"""
import sys

import pytest

from src import config, registry
from src.tools import freshness, http_probe, read_log, read_runbook, run_one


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


def test_known_modules_and_skill_view_mount_free():
    """known_modules/SKILL_FILE 全部自 registry 派生——独立运行(无挂载)零依赖。"""
    assert read_runbook.known_modules() == sorted(c.module for c in registry.COLLECTORS)
    assert set(registry.SKILL_FILE) == {c.module for c in registry.COLLECTORS}
    # 不规则目录显式声明,其余按 src-{module} 约定派生
    assert registry.SKILL_FILE["context"] == "src-fgis/collector.py"
    assert registry.SKILL_FILE["exportsales"] == "src-esr/collector.py"
    assert registry.SKILL_FILE["market"] == "src-bdry/collector.py"
    assert registry.SKILL_FILE["portwatch"] == "src-portwatch/collector.py"


def test_retired_snapshot_mount_free():
    """停采档案走 registry.RETIRED 快照;仅 ONI 腿停的 context 不在册。"""
    assert read_runbook.retired_modules() == sorted(registry.RETIRED)
    assert "comexstat" in registry.RETIRED
    assert "context" not in registry.RETIRED


_runbook = config.TP_ROOT / "skills" / "tp-collect" / "collectors.md"


@pytest.mark.skipif(not _runbook.exists(), reason="挂载不在场(独立运行/CI):sync 用例跳过")
def test_retired_sync_with_runbook():
    """挂载在场:registry 快照必须与 collectors.md 停采档案逐值同步。"""
    assert read_runbook._retired_from_runbook() == sorted(registry.RETIRED)


@pytest.mark.skipif(not (config.TP_ROOT / "tp" / "__init__.py").exists(),
                    reason="挂载不在场(独立运行/CI):sync 用例跳过")
def test_known_modules_sync_with_tp_loader():
    """挂载在场:registry 现役清单必须与装载器 _SOURCES(剔除非采集件)同步。"""
    root = str(config.TP_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    import tp
    legacy = sorted(set(tp._SOURCES) - {"db", "indicators", "charts", "report"})
    assert read_runbook.known_modules() == legacy
