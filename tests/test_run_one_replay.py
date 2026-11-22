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
