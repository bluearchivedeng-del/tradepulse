"""采集器统一注册表(src/registry.py)一致性单测:确保各模块派生视图与 runtime 侧同源对齐。"""
import re
import sys

import pytest

from src import config, registry


def _retired_from_runbook() -> list[str]:
    """解析挂载 collectors.md 的停采档案首段，核验与 registry.RETIRED 完全同步。"""
    txt = config.collectors_md().read_text(encoding="utf-8")
    if "## 停采档案" not in txt:
        return []
    seg = txt.split("## 停采档案", 1)[1]
    seg = seg.split("\n", 1)[1].lstrip()      # 跳过标题行残段(含括注)
    seg = seg.split("\n\n", 1)[0]             # 首段=模块清单(例外/复活段在后)
    mods = set()
    for tok in seg.split("·"):
        m = re.match(r"\s*([a-z_]+)", tok.strip())
        if m:
            mods.add(m.group(1))
    mods.discard("context")
    return sorted(mods)


def test_need_proxy_modules():
    assert registry.NEED_PROXY == {
        "newswatch", "ukrbonds", "taiwan", "taiwanitem",
    }


def test_all_cadence_modules_have_endpoints():
    for table, (mod, max_age) in registry.CADENCE.items():
        assert mod in registry.ENDPOINTS, f"表 {table} 归属模块 {mod} 缺少 ENDPOINTS 定义"
        assert max_age > 0


def test_known_modules_and_skill_view_mount_free():
    """现役清单与 SKILL_FILE 全部自 registry 派生——独立运行(无挂载)零依赖。"""
    assert set(registry.SKILL_FILE) == {c.module for c in registry.COLLECTORS}
    # 不规则目录显式声明,其余按 src-{module} 约定派生
    assert registry.SKILL_FILE["context"] == "src-usda/fgis.py"
    assert registry.SKILL_FILE["exportsales"] == "src-usda/esr.py"
    assert registry.SKILL_FILE["koreacustoms"] == "src-korea/customs.py"
    assert registry.SKILL_FILE["taiwanitem"] == "src-taiwan/items.py"
    assert registry.SKILL_FILE["vnfast"] == "src-vietnam/fast.py"
    assert registry.SKILL_FILE["freight"] == "src-freight/collector.py"
    assert registry.SKILL_FILE["portwatch"] == "src-portwatch/collector.py"
    assert registry.SKILL_FILE["eia"] == "src-eia/collector.py"


def test_eia_registered_with_header_only_key_flag():
    """第 16 个采集器 eia：仅其注入 EIA_API_KEY，出站主机 api.eia.gov 在册，纯月度 STEO 快照表登记新鲜度。"""
    assert registry.NEED_EIA_KEY == frozenset({"eia"})
    assert registry.NEED_FAS_KEY == frozenset({"exportsales"})      # 两把 Key 互不串用
    assert registry.HOSTS["eia"] == "api.eia.gov"
    assert "eia_weekly" not in registry.CADENCE
    assert registry.CADENCE["eia_steo_vintage"] == ("eia", 40)
    assert registry.COLLECTOR_BY_MODULE["eia"].cadence == "monthly"
    assert registry.COLLECTOR_BY_MODULE["eia"].need_proxy is False    # 直连，不经第三方代理


def test_retired_snapshot_mount_free():
    """停采档案走 registry.RETIRED 快照;仅 ONI 腿停的 context 不在册。"""
    assert "comexstat" in registry.RETIRED
    assert "koreahs" in registry.RETIRED
    assert "koreamotie" in registry.RETIRED
    assert "koreaten" in registry.RETIRED
    assert "context" not in registry.RETIRED


_runbook = config.TP_ROOT / "skills" / "tp-collect" / "collectors.md"


@pytest.mark.skipif(not _runbook.exists(), reason="挂载不在场(独立运行/CI):sync 用例跳过")
def test_retired_sync_with_runbook():
    """挂载在场:registry 快照必须与 collectors.md 停采档案逐值同步。"""
    assert _retired_from_runbook() == sorted(registry.RETIRED)


@pytest.mark.skipif(not (config.TP_ROOT / "tp" / "__init__.py").exists(),
                    reason="挂载不在场(独立运行/CI):sync 用例跳过")
def test_known_modules_sync_with_tp_loader():
    """挂载在场:registry 现役清单必须与装载器 _COLLECTORS 同步。"""
    root = str(config.TP_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    import tp
    assert sorted(c.module for c in registry.COLLECTORS) == sorted(tp._COLLECTORS)


_HOST_RE = re.compile(r"https?://([A-Za-z0-9.-]+)")


@pytest.mark.skipif(not (config.TP_ROOT / "tp" / "__init__.py").exists(),
                    reason="挂载不在场(独立运行/CI):sync 用例跳过")
def test_collector_outbound_hosts_registered():
    """采集器源码里的每个出站主机都必须在 registry 白名单(主主机 ∪ 次级官方主机)登记。"""
    allowed = set(registry.HOSTS.values()) | set(registry.COLLECTOR_SECONDARY_HOSTS)
    seen = set()
    for col in registry.COLLECTORS:
        path = config.TP_ROOT / "skills" / registry.SKILL_FILE[col.module]
        assert path.exists(), f"{col.module} 采集器文件缺失: {path}"
        text = re.sub(r"\\(.)", r"\1", path.read_text(encoding="utf-8"))
        for host in _HOST_RE.findall(text):
            host = host.lower()
            if host in ("127.0.0.1", "localhost"):
                continue
            seen.add(host)
            assert host in allowed, (
                f"{col.module}: 出站主机 {host} 未在 registry 白名单登记")
    assert {"www.mof.gov.tw", "service.mof.gov.tw"} <= seen
    assert "web.archive.org" not in allowed


_ACTIVE_ALIAS_RE = re.compile(r"^\| [a-z0-9-]+\(([a-z0-9]+)\) \|", re.M)


@pytest.mark.skipif(not _runbook.exists(), reason="挂载不在场(独立运行/CI):sync 用例跳过")
def test_active_table_aliases_sync_with_registry():
    """collectors.md 现役表 (装载名) 标记须与 registry 现役模块一一对应(防漂移守卫)。"""
    active = _runbook.read_text(encoding="utf-8").split("## 停采档案", 1)[0]
    aliases = _ACTIVE_ALIAS_RE.findall(active)
    assert aliases, "collectors.md 现役表 (装载名) 解析失败,请核对表格格式"
    assert sorted(aliases) == sorted(c.module for c in registry.COLLECTORS)
    assert len(aliases) == len(set(aliases)) == len(registry.COLLECTORS)


@pytest.mark.skipif(not (config.TP_ROOT / "tools" / "skill_runner.py").exists(),
                    reason="挂载不在场(独立运行/CI):sync 用例跳过")
def test_skill_runner_and_run_one_mirrors_match_registry(load_skill_runner):
    """skill-runner 容器零 src/ 挂载,其六个手工镜像常量与 run_one._PROXY_MODS 无法自动同步,
    本守卫钉死它们与 registry/main 单一事实源逐值一致(漂移即红)。"""
    import importlib.util
    from pathlib import Path

    root = str(config.TP_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    sr = load_skill_runner("tp_skill_runner_mirror_mod")
    spec = importlib.util.spec_from_file_location(
        "tp_run_one_mirror_mod", Path(root) / "skills" / "tp-collect" / "scripts" / "run_one.py")
    run_one_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_one_mod)
    import main as runtime_main

    assert sr._NEED_PROXY == registry.NEED_PROXY
    assert sr._NEED_FAS_KEY == registry.NEED_FAS_KEY
    assert sr._NEED_EIA_KEY == registry.NEED_EIA_KEY
    assert sr._DEFAULT_TIMEOUTS == {m: t for m, t in registry.COLLECT_TIMEOUT.items() if t != 300}
    assert sr._HOST_GROUP == {m: g for g, members in registry.HOST_GROUPS.items()
                              if len(members) > 1 for m in members}
    assert {m: entries[0] for m, entries in sr._ENTRIES.items()} == runtime_main._DEFAULT_ENTRY
    assert frozenset(run_one_mod._PROXY_MODS) == registry.NEED_PROXY
