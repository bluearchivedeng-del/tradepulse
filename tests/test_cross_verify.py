"""tp-verify 跨模块确定性数据守门单测（全离线、零密钥、与 tp-extract 解耦）。"""
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

BASE = Path(__file__).resolve().parents[1]
PATIENT = BASE / "patient"
if not PATIENT.exists():
    import src.config as config
    PATIENT = config.TP_ROOT


def _load_verifier():
    if str(PATIENT) not in sys.path:
        sys.path.insert(0, str(PATIENT))
    spec = importlib.util.spec_from_file_location(
        "tp_verify_mod", PATIENT / "skills" / "tp-verify" / "verifier.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed_db():
    if str(PATIENT) not in sys.path:
        sys.path.insert(0, str(PATIENT))
    from tp import db
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, start_day, end_day, exp_usd,"
        " exp_yoy, imp_usd, imp_yoy, balance_usd, title, content)"
        " VALUES('2019-12-31','M','prelim',1,31,45700.0,-5.2,43700.0,-0.7,"
        " 39200.0,'2019.12월 수출입 현황','bad')")
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, start_day, end_day, exp_usd,"
        " imp_usd, balance_usd, title, content)"
        " VALUES('2024-09-30','M','final',1,30,58800.0,52100.0,6700.0,"
        "'2024.9월 수출입 현황','ok')")
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, extra)"
        " VALUES('TW','2099-05',45200.0,?)",
        (json.dumps({"yoy_exp": 15.6}),))
    conn.execute(
        "INSERT INTO tw_item(month, flow, item, value_usd)"
        " VALUES('2099-05','X','Total',45200000000.0)")
    conn.commit()
    return conn


def test_det_gate_catches_annual_balance_and_mirrors_badges(tmp_path):
    ver = _load_verifier()
    conn = _seed_db()
    out = ver.run(conn, {}, modules=["korea_flash", "taiwan"], report_dir=tmp_path)
    by_key = {r["item_key"]: r for r in out}
    bad = by_key["2019-12-31|M|prelim"]
    assert bad["verdict"] == "mismatch"
    assert "39200" in bad["db_value"] or "39200" in (bad["evidence"] or "")
    assert by_key["2024-09-30|M|final"]["verdict"] == "verified"
    kv = dict(conn.execute("SELECT period||'|'||seg||'|'||basis, verdict FROM korea_verify"))
    assert kv["2019-12-31|M|prelim"] == "mismatch"
    assert kv["2024-09-30|M|final"] == "verified"
    assert conn.execute("SELECT verdict FROM tw_verify WHERE date='2099-05'").fetchone()[0] == "verified"
    report = json.loads((tmp_path / "verify_report.json").read_text(encoding="utf-8"))
    assert report["counts"]["mismatch"] == 1
    conn.close()


def test_det_gate_catches_monotonic_and_prelim_final_drift(tmp_path):
    ver = _load_verifier()
    conn = _seed_db()
    conn.execute(
        "INSERT INTO korea_flash(period,seg,basis,exp_usd,imp_usd,balance_usd)"
        " VALUES('2025-10-10','P1','prelim',30000,20000,10000)")
    conn.execute(
        "INSERT INTO korea_flash(period,seg,basis,exp_usd,imp_usd,balance_usd)"
        " VALUES('2025-10-20','P2','prelim',25000,20000,5000)")
    conn.execute(
        "INSERT INTO korea_flash(period,seg,basis,exp_usd,imp_usd,balance_usd)"
        " VALUES('2025-10-31','M','prelim',50000,45000,5000)")
    conn.execute(
        "INSERT INTO korea_flash(period,seg,basis,exp_usd,imp_usd,balance_usd)"
        " VALUES('2025-10-31','M','final',60000,45000,15000)")
    conn.commit()
    out = ver.run(conn, {}, modules=["korea_flash"], report_dir=tmp_path)
    metrics = {(r["item_key"], r["metric"]): r["verdict"] for r in out}
    assert metrics[("2025-10-monotonic|prelim", "monotonic")] == "needs_review"
    assert metrics[("2025-10-drift", "prelim_vs_final")] == "needs_review"
    conn.close()


def test_vietnam_det_gate_checks_both_internal_and_e01_e02(tmp_path):
    ver = _load_verifier()
    conn = _seed_db()
    # 正常月：与 E01/E02 双边一致
    conn.execute("INSERT INTO vn_fast_monthly(month, exp_b, imp_b) VALUES('2099-05', 34.5, 30.1)")
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, imp_total, extra)"
        " VALUES('VN','2099-05', 34500.0, 30100.0, '{}')")
    # 异常月 1：exp == imp
    conn.execute("INSERT INTO vn_fast_monthly(month, exp_b, imp_b) VALUES('2099-06', 50.79, 50.79)")
    # 异常月 2：imp 超出单月合理区间（99.07B）
    conn.execute("INSERT INTO vn_fast_monthly(month, exp_b, imp_b) VALUES('2099-07', 46.93, 99.07)")
    conn.commit()

    out = ver.run(conn, {}, modules=["vietnam"], report_dir=tmp_path)
    by_m = {r["item_key"]: r["verdict"] for r in out}
    assert by_m["2099-05"] == "verified"
    assert by_m["2099-06"] == "mismatch"
    assert by_m["2099-07"] == "mismatch"
    conn.close()


def test_verifier_preserves_extract_corrected_and_needs_review_badges(tmp_path):
    """make verify 确定性守门通过时，不得抹掉 tp-extract 写入的 corrected / needs_review 徽章与证据；
    但发现硬不变式 mismatch 时仍须升级覆盖，且旧 mismatch 修复后须恢复为 verified。"""
    ver = _load_verifier()
    conn = _seed_db()
    conn.execute(
        "INSERT INTO korea_verify(period, seg, basis, verdict, evidence, checked_at)"
        " VALUES('2024-09-30','M','final','corrected','balance: NULL → 6700','2026-12-04')")
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, exp_usd, imp_usd, balance_usd)"
        " VALUES('2025-11-30','M','prelim',60000.0,50000.0,10000.0)")
    conn.execute(
        "INSERT INTO korea_verify(period, seg, basis, verdict, evidence, checked_at)"
        " VALUES('2025-11-30','M','prelim','needs_review','semis_usd 拦截','2026-12-04')")
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, exp_usd, imp_usd, balance_usd)"
        " VALUES('2025-10-31','M','prelim',55000.0,50000.0,5000.0)")
    conn.execute(
        "INSERT INTO korea_verify(period, seg, basis, verdict, evidence, checked_at)"
        " VALUES('2025-10-31','M','prelim','mismatch','old bad','2026-12-01')")
    conn.execute(
        "INSERT INTO korea_verify(period, seg, basis, verdict, evidence, checked_at)"
        " VALUES('2019-12-31','M','prelim','corrected','stale','2026-12-01')")
    conn.commit()

    ver.run(conn, {}, modules=["korea_flash"], report_dir=tmp_path)
    kv = {
        f"{p}|{s}|{b}": (v, ev)
        for p, s, b, v, ev in conn.execute(
            "SELECT period, seg, basis, verdict, evidence FROM korea_verify")
    }
    assert kv["2024-09-30|M|final"] == ("corrected", "balance: NULL → 6700")
    assert kv["2025-11-30|M|prelim"] == ("needs_review", "semis_usd 拦截")
    assert kv["2025-10-31|M|prelim"][0] == "verified"
    assert kv["2019-12-31|M|prelim"][0] == "mismatch"
    conn.close()
