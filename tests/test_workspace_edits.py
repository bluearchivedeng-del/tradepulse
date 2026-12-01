"""受限编辑词汇:精确查找-替换的确定性应用 + 工作区按 mtime 清理。"""
import os
from pathlib import Path

import src.config as config
from src.codeagent import workspace
from src.codeagent.workspace import apply_edits


def _ws(tmp_path: Path) -> Path:
    p = tmp_path / "skills" / "src-x" / "collector.py"
    p.parent.mkdir(parents=True)
    p.write_text("A = 1\nB = 2\n", encoding="utf-8")
    return tmp_path


def test_exact_once_edit(tmp_path):
    ws = _ws(tmp_path)
    r = apply_edits(ws, "skills/src-x/collector.py",
                    [{"find": "A = 1", "replace": "A = 3", "why": "t"}])
    assert r["ok"]
    assert "A = 3" in (ws / "skills/src-x/collector.py").read_text("utf-8")


def test_ambiguous_match_rejected(tmp_path):
    ws = _ws(tmp_path)
    (ws / "skills/src-x/collector.py").write_text("A = 1\nA = 1\n", "utf-8")
    r = apply_edits(ws, "skills/src-x/collector.py",
                    [{"find": "A = 1", "replace": "A = 3", "why": "t"}])
    assert not r["ok"] and "恰好出现一次" in r["error"]


def test_missing_and_identity_rejected(tmp_path):
    ws = _ws(tmp_path)
    r1 = apply_edits(ws, "skills/src-x/collector.py",
                     [{"find": "A = 9", "replace": "A = 3", "why": "t"}])
    r2 = apply_edits(ws, "skills/src-x/collector.py",
                     [{"find": "B = 2", "replace": "B = 2", "why": "t"}])
    assert not r1["ok"] and not r2["ok"]


def test_prune_workspaces_orders_by_mtime(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    old_z = tmp_path / "ws-ukrbonds-20261101-100000-aaaaaa"
    new_a = tmp_path / "ws-context-20261122-100000-bbbbbb"
    old_z.mkdir()
    new_a.mkdir()
    os.utime(old_z, (1_000_000, 1_000_000))
    os.utime(new_a, (1_000_500, 1_000_500))

    workspace._prune_workspaces(keep=1)
    assert new_a.exists() and not old_z.exists()
