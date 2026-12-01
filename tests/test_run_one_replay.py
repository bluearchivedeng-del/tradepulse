"""run_one 的 replay 分支(纯函数,不触网不落盘)+ 快照按 mtime 保留/选取。"""
import os

import src.config as config
from src.tools import query_db, run_one
from src.tools.run_one import run_collector


def test_replay_success():
    r = run_collector("usda", replay_stdout="[adapter] run() 完成\n...新鲜度...")
    assert r["ok"] and r["replayed"] and r["exit_code"] == 0


def test_replay_failure_detects_marker():
    r = run_collector("usda", replay_stdout="[adapter] FAIL HTTPError: 400")
    assert not r["ok"] and r["exit_code"] == 2


def test_snapshots_ordered_by_mtime_across_modules(tmp_path, monkeypatch):
    """不同模块快照按 mtime 排序(非字典序):不误删字母序靠前的新快照。"""
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    old_z = tmp_path / "snap-ukrbonds-20261101-100000-aaaaaa.db"
    new_a = tmp_path / "snap-context-20261122-100000-bbbbbb.db"
    old_z.write_bytes(b"old")
    new_a.write_bytes(b"new")
    os.utime(old_z, (1_000_000, 1_000_000))
    os.utime(new_a, (1_000_500, 1_000_500))

    assert query_db._latest_snapshot() == new_a
    run_one._prune_snapshots(keep=1, min_age_s=0)
    assert new_a.exists() and not old_z.exists()


def test_leg_specific_entry_and_probe_host_routing(tmp_path, monkeypatch):
    """注册了子腿入口与专属端点时,复现仅跑报错子腿且探针精准路由到子腿主机。"""
    import subprocess
    from src.graph import nodes as N
    from src.llm.mock_llm import MockLLM
    from src.tools import http_probe

    assert run_one.LEG_ENTRIES["ukrbonds-mi"] == ("run_mi",)
    monkeypatch.setitem(run_one.LEG_ENTRIES, "esr-alt", ("run_alt",))
    monkeypatch.setitem(N.LEG_ENDPOINTS, "esr-alt", "https://alt.fas.usda.gov")
    monkeypatch.setitem(http_probe.LEG_HOSTS, "esr-alt", "alt.fas.usda.gov")

    assert http_probe._allowed("https://alt.fas.usda.gov")

    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    fake_db = tmp_path / "live.db"
    fake_db.write_bytes(b"sqlite")
    monkeypatch.setattr(config, "live_db", lambda: fake_db)

    captured_cmd = []

    def fake_run(cmd, **kw):
        captured_cmd.extend(cmd)
        class P:
            stdout = "[adapter] run_alt() 完成"
            stderr = ""
            returncode = 0
        return P()

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = run_collector("exportsales", leg="esr-alt")
    assert res["ok"]
    assert captured_cmd[-1] == "run_alt" and "run" not in captured_cmd[4:]

    # investigate 节点对 leg=esr-alt 探测 https://alt.fas.usda.gov
    nodes = N.make_nodes(MockLLM())
    inv_out = nodes["investigate"]({
        "incident": {
            "module": "exportsales",
            "leg": "esr-alt",
            "error": "HTTP Error 403: Forbidden",
            "replay_probes": {"https://alt.fas.usda.gov": {"status": 403}},
        },
        "hypothesis": "E_dead",
    })
    assert any("https://alt.fas.usda.gov → HTTP 403" in e for e in inv_out["evidence"])


def test_portwatch_page_size_fallback_without_poisoning_cache(monkeypatch):
    """PortWatch 元数据接口偶发报错或返回 error JSON 时，_page_size 应安全回退 1000 且不污染缓存。"""
    import io
    import json
    from pathlib import Path
    import sys
    import urllib.request

    local_patient = Path(__file__).resolve().parents[1] / "patient"
    patient_path = local_patient if local_patient.exists() else config.TP_ROOT
    if str(patient_path) not in sys.path:
        sys.path.insert(0, str(patient_path))
    import tp

    pw = tp.portwatch
    svc = "_test_chokepoints_meta"
    monkeypatch.delitem(pw._layer_limit_cache, svc, raising=False)

    # 1. 元数据请求抛网络异常：返回 1000 且不抛错绕过重试循环、不写入缓存
    def fail_urlopen(*_a, **_kw):
        raise OSError("temporary network error")

    monkeypatch.setattr(urllib.request, "urlopen", fail_urlopen)
    assert pw._page_size(svc) == 1000
    assert svc not in pw._layer_limit_cache

    # 2. 元数据返回 ArcGIS error JSON：返回 1000 且不写入缓存
    def err_json_urlopen(*_a, **_kw):
        body = json.dumps({"error": {"code": 400, "message": "Invalid URL"}}).encode()
        return io.BytesIO(body)

    monkeypatch.setattr(urllib.request, "urlopen", err_json_urlopen)
    assert pw._page_size(svc) == 1000
    assert svc not in pw._layer_limit_cache

    # 3. 恢复后返回合法 maxRecordCount：按 PAGE_SIZE 上限裁剪并正常缓存
    def ok_urlopen(*_a, **_kw):
        body = json.dumps({"maxRecordCount": 10000}).encode()
        return io.BytesIO(body)

    monkeypatch.setattr(urllib.request, "urlopen", ok_urlopen)
    assert pw._page_size(svc) == pw.PAGE_SIZE
    assert pw._layer_limit_cache.get(svc) == pw.PAGE_SIZE
    monkeypatch.delitem(pw._layer_limit_cache, svc, raising=False)
