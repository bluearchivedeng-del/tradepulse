"""重叠窗对拍闸单测(codeagent.canary.overlap_check,四闸之二)。

场景以内存/临时 SQLite 构造,CADENCE 打桩为假模块表(纯逻辑,不依赖挂载)。
判定规则:可比行 <3 不过(证据不足);不一致率 >20% 不过(容忍个别修订);
数值容差 1e-9。
"""
import sqlite3

import pytest

from src.codeagent import canary as C


@pytest.fixture()
def fake_cadence(monkeypatch):
    monkeypatch.setattr(C, "CADENCE", {"fake_tab": ("fakemod", 5)})


def _mkdb(path, rows):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE fake_tab(k TEXT PRIMARY KEY, v REAL, note TEXT)")
    conn.executemany("INSERT OR REPLACE INTO fake_tab VALUES (?,?,?)", rows)
    conn.commit()
    conn.close()


def _check(tmp_path, prod_rows, snap_rows):
    _mkdb(tmp_path / "prod.db", prod_rows)
    _mkdb(tmp_path / "snap.db", snap_rows)
    return C.overlap_check("fakemod", tmp_path / "snap.db", tmp_path / "prod.db")


def test_identical_passes(tmp_path, fake_cadence):
    rows = [(f"d{i}", float(i), "n") for i in range(10)]
    out = _check(tmp_path, rows, rows)
    assert out["ok"] and out["compared"] == 10 and out["mismatched"] == 0


def test_unit_scale_fails(tmp_path, fake_cadence):
    # 量纲 ×100 判例形态:半数行值被放大——远超 20% 阈,当场爆表
    # (值从 1 起:0×100 仍为 0,会少计一处不一致)
    prod = [(f"d{i}", float(i + 1), "n") for i in range(10)]
    snap = [(f"d{i}", float(i + 1) * 100 if i < 5 else float(i + 1), "n") for i in range(10)]
    out = _check(tmp_path, prod, snap)
    assert not out["ok"] and out["mismatched"] == 5 and out["compared"] == 10


def test_minor_upstream_revision_passes(tmp_path, fake_cadence):
    # 个别上游修订(1/10=10% < 20% 阈)放行
    prod = [(f"d{i}", float(i), "n") for i in range(10)]
    snap = [(f"d{i}", 99.0 if i == 3 else float(i), "n") for i in range(10)]
    out = _check(tmp_path, prod, snap)
    assert out["ok"] and out["mismatched"] == 1


def test_too_few_rows_fails_closed(tmp_path, fake_cadence):
    # 可比行 <3 = 证据不足:疑罪从有,不过(降级人审)
    rows = [("d0", 1.0, "n"), ("d1", 2.0, "n")]
    out = _check(tmp_path, rows, rows)
    assert not out["ok"] and "证据不足" in out["reason"]


def test_float_tolerance(tmp_path, fake_cadence):
    prod = [(f"d{i}", float(i), "n") for i in range(5)]
    snap = [(f"d{i}", float(i) + 1e-12, "n") for i in range(5)]
    out = _check(tmp_path, prod, snap)
    assert out["ok"] and out["mismatched"] == 0


def test_module_without_tables_fails(tmp_path, fake_cadence):
    _mkdb(tmp_path / "prod.db", [])
    _mkdb(tmp_path / "snap.db", [])
    out = C.overlap_check("no-such-module", tmp_path / "snap.db", tmp_path / "prod.db")
    assert not out["ok"] and "无在册表" in out["reason"]


def test_noop_patch_blocked_by_probe_trim(tmp_path, fake_cadence):
    """空操作补丁（直接 return 不回写重叠窗）必须被探针回写闸拦下。"""
    rows = [(f"2026-11-{i + 1:02d}", float(i + 1), "n") for i in range(15)]
    prod_db = tmp_path / "prod.db"
    snap_db = tmp_path / "snap.db"
    _mkdb(prod_db, rows)
    _mkdb(snap_db, rows)
    probe_keys = C.trim_overlap_window("fakemod", snap_db, max_rows=5)
    assert "fake_tab" in probe_keys and len(probe_keys["fake_tab"]) >= 3

    # 模拟空操作补丁：什么都没写回去 → 必须失败
    out_noop = C.overlap_check("fakemod", snap_db, prod_db, probe_keys=probe_keys)
    assert not out_noop["ok"] and "空操作" in out_noop["reason"]

    # 模拟真实补丁回写了被挖除的重叠窗行 → 通过
    conn = sqlite3.connect(snap_db)
    conn.executemany("INSERT OR REPLACE INTO fake_tab VALUES (?,?,?)", rows)
    conn.commit()
    conn.close()
    out_ok = C.overlap_check("fakemod", snap_db, prod_db, probe_keys=probe_keys)
    assert out_ok["ok"] and out_ok["mismatched"] == 0
