"""采集器统一注册表(src/registry.py)一致性单测:确保各模块派生视图同源对齐。"""
import re
import sys

import pytest

from src import config, registry
from src.tools import freshness, http_probe, read_log, read_runbook, run_one


def test_registry_views_match_consumer_exports():
    assert config.NEED_PROXY == registry.NEED_PROXY == {
        "newswatch", "ukrbonds", "taiwan", "taiwanitem",
    }
    assert http_probe.ENDPOINTS == registry.ENDPOINTS
    assert run_one.ENTRIES == registry.ENTRIES
    assert read_log._LEG_ALIAS == registry.LEG_ALIASES
    assert freshness.CADENCE == registry.CADENCE
    assert run_one.REPLAY_TIMEOUT == registry.REPLAY_TIMEOUT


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
    assert registry.SKILL_FILE["freight"] == "src-freight/collector.py"
    assert registry.SKILL_FILE["portwatch"] == "src-portwatch/collector.py"


def test_retired_snapshot_mount_free():
    """停采档案走 registry.RETIRED 快照;仅 ONI 腿停的 context 不在册。"""
    assert read_runbook.retired_modules() == sorted(registry.RETIRED)
    assert "comexstat" in registry.RETIRED
    assert "koreahs" in registry.RETIRED
    assert "koreaten" in registry.RETIRED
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
    legacy = sorted(set(tp._SOURCES) - {"db", "biffread", "indicators", "charts", "report", "krzh"})
    assert read_runbook.known_modules() == legacy


_HOST_RE = re.compile(r"https?://([A-Za-z0-9.-]+)")


@pytest.mark.skipif(not (config.TP_ROOT / "tp" / "__init__.py").exists(),
                    reason="挂载不在场(独立运行/CI):sync 用例跳过")
def test_collector_outbound_hosts_registered():
    """采集器源码里的每个出站主机都必须在诊断可达白名单内(registry 主/子腿
    主机 ∪ Code Agent 次级官方主机),否则 http_probe 判「不在出站白名单」、
    补丁审计拦截合法 URL、同源关联失效(2026-12-01 迁移判例:台湾端点曾按
    手册登记为 moffinance.gov.tw,代码实访 www/service.mof.gov.tw)。"""
    from src.codeagent import security

    allowed = (set(registry.HOSTS.values()) | set(registry.LEG_HOSTS.values())
               | set(security._EXTRA_COLLECTOR_HOSTS))
    seen = set()
    for col in registry.COLLECTORS:
        path = config.TP_ROOT / "skills" / registry.SKILL_FILE[col.module]
        assert path.exists(), f"{col.module} 采集器文件缺失: {path}"
        # 源码内 URL 可能写在正则里(如 r"https://www\.nso\.gov\.vn/…"),先去转义再取主机
        text = re.sub(r"\\(.)", r"\1", path.read_text(encoding="utf-8"))
        for host in _HOST_RE.findall(text):
            host = host.lower()
            if host in ("127.0.0.1", "localhost"):   # 代码内代理示例/默认值,非出站目标
                continue
            seen.add(host)
            assert host in allowed, (
                f"{col.module}: 出站主机 {host} 未在 registry/security 白名单登记")
    # 台湾月表静态域是次级官方主机,须始终有人认领;已退役 koreaten 的 web.archive.org 不得残留白名单
    assert {"www.mof.gov.tw", "service.mof.gov.tw"} <= seen
    assert "web.archive.org" not in allowed
