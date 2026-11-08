"""run_one 的 replay 分支(纯函数,不触网不落盘)。"""
from src.tools.run_one import run_collector


def test_replay_success():
    r = run_collector("usda", replay_stdout="[adapter] run() 完成\n...新鲜度...")
    assert r["ok"] and r["replayed"] and r["exit_code"] == 0


def test_replay_failure_detects_marker():
    r = run_collector("usda", replay_stdout="[adapter] FAIL HTTPError: 400")
    assert not r["ok"] and r["exit_code"] == 2
