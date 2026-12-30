"""tp-verify 跨模块确定性数据守门单测（全离线、零密钥、与 tp-extract 解耦）。"""
import importlib.util
import json
import sqlite3

from tp import db


def _load_verifier(runtime_root):
    spec = importlib.util.spec_from_file_location(
        "tp_verify_mod", runtime_root / "skills" / "tp-verify" / "verifier.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed_db():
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


def test_det_gate_catches_annual_balance_and_mirrors_badges(tmp_path, runtime_root):
    ver = _load_verifier(runtime_root)
    conn = _seed_db()
    out = ver.run(conn, modules=["korea_flash", "taiwan"], report_dir=tmp_path)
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


def test_det_gate_catches_monotonic_and_prelim_final_drift(tmp_path, runtime_root):
    ver = _load_verifier(runtime_root)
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
    out = ver.run(conn, modules=["korea_flash"], report_dir=tmp_path)
    metrics = {(r["item_key"], r["metric"]): r["verdict"] for r in out}
    assert metrics[("2025-10-monotonic|prelim", "monotonic")] == "needs_review"
    assert metrics[("2025-10-drift", "prelim_vs_final")] == "needs_review"
    conn.close()


def test_vietnam_det_gate_checks_both_internal_and_e01_e02(tmp_path, runtime_root):
    ver = _load_verifier(runtime_root)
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

    out = ver.run(conn, modules=["vietnam"], report_dir=tmp_path)
    by_m = {r["item_key"]: r["verdict"] for r in out}
    assert by_m["2099-05"] == "verified"
    assert by_m["2099-06"] == "mismatch"
    assert by_m["2099-07"] == "mismatch"
    conn.close()


def test_verifier_preserves_extract_corrected_and_needs_review_badges(tmp_path, runtime_root):
    """make verify 确定性守门通过时，不得抹掉 tp-extract 写入的 corrected / needs_review 徽章与证据；
    但发现硬不变式 mismatch 时仍须升级覆盖，且旧 mismatch 修复后须恢复为 verified。"""
    ver = _load_verifier(runtime_root)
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

    ver.run(conn, modules=["korea_flash"], report_dir=tmp_path)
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


def test_twse_det_gate_checks_completeness_and_label_invariants(tmp_path, runtime_root):
    """tp-verify twse 守门：核验近 6 期月营收 4 分片完整度（≥1000 家）与 tw_remark_labels 不变式。"""
    ver = _load_verifier(runtime_root)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)

    # 2026-11：完整 4 分片 × 260 家 = 1040 行 → verified
    rows_ok = [
        ("2026-11", mkt, reg, f"{1000 + i}", f"公司{i}", "半導體業", 1000, 900, 800, 10.0, 25.0,
         None, None, None, "-", 0, "2026-12-11")
        for mkt, reg in (("TWSE", "domestic"), ("TWSE", "ky"), ("TPEX", "domestic"), ("TPEX", "ky"))
        for i in range(260)
    ]
    # 2026-10：仅 2 分片 20 行 → mismatch
    rows_bad = [
        ("2026-10", "TWSE", "domestic", f"{2000 + i}", f"公司{i}", "半導體業", 1000, 900, 800, 10.0, 25.0,
         None, None, None, "-", 0, "2026-11-11")
        for i in range(20)
    ]
    conn.executemany(
        "INSERT INTO tw_revenue_monthly VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows_ok + rows_bad,
    )
    conn.execute(
        "INSERT INTO tw_remark_labels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("2330_1111222233334444", "2330", "台積電", "半導體業", 1, "1111222233334444", 1, "2026-11",
         "需求強勁", 0, "supply_tight", "", 0, "none", "需求强劲", 0, "test", "2026-12-11"),
    )
    conn.commit()

    out1 = ver.run(conn, modules=["twse"], report_dir=tmp_path)
    by_k1 = {r["item_key"]: r["verdict"] for r in out1}
    assert by_k1["rev|2026-11"] == "verified"
    assert by_k1["rev|2026-10"] == "mismatch"
    assert by_k1["labels|invariants"] == "verified"

    # 注入一条违反跨字段不变式的脏标签（china_related=0 但 china_sentiment='pos'）→ mismatch
    conn.execute(
        "INSERT INTO tw_remark_labels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("2317_2222333344445555", "2317", "鴻海", "其他電子業", 1, "2222333344445555", 1, "2026-11",
         "異常標籤", 0, "none", "", 0, "pos", "坏数据", 0, "test", "2026-12-11"),
    )
    conn.commit()
    out2 = ver.run(conn, modules=["twse"], report_dir=tmp_path)
    by_k2 = {r["item_key"]: r for r in out2}
    assert by_k2["labels|invariants"]["verdict"] == "mismatch"
    assert "2317_2222333344445555" in (by_k2["labels|invariants"]["evidence"] or "")
    conn.close()


def _seed_eia(conn, steo):
    """steo: [(series_id, YYYY-MM, 值)]。"""
    conn.executemany(
        "INSERT OR REPLACE INTO eia_steo(series_id, period, value, unit) VALUES (?,?,?,?)",
        [(sid, p, v, "million barrels per day") for sid, p, v in steo])
    conn.commit()


def test_eia_det_gate_passes_sane_data_and_persists_cross_verify(tmp_path, runtime_root):
    """正常 STEO 产需:稳定键均 verified,落 cross_verify,verify_report 零告警;空表不产任何行。"""
    ver = _load_verifier(runtime_root)
    assert "eia" in ver.DET_CHECKS
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    assert ver.run(conn, modules=["eia"], report_dir=tmp_path) == []          # 空库:不误报
    _seed_eia(conn, [
        ("PAPR_WORLD", "2026-12", 104.85),
        ("PATC_WORLD", "2026-12", 104.75),
        ("PATC_WORLD", "2027-06", 105.31),
    ])
    out = ver.run(conn, modules=["eia"], report_dir=tmp_path)
    by_k = {r["item_key"]: r for r in out}
    assert set(by_k) == {"steo|PAPR_WORLD", "steo|PATC_WORLD"}
    assert all(r["verdict"] == "verified" and r["module"] == "eia" for r in out)
    assert by_k["steo|PATC_WORLD"]["db_value"] == "105.31@2027-06"
    persisted = dict(conn.execute("SELECT item_key, verdict FROM cross_verify WHERE module='eia'"))
    assert persisted == {k: "verified" for k in by_k}
    report = json.loads((tmp_path / "verify_report.json").read_text(encoding="utf-8"))
    assert report["flags"] == [] and report["counts"]["verified"] == 2
    conn.close()


def test_eia_det_gate_flags_magnitude_and_steo_breaches(tmp_path, runtime_root):
    """STEO 越带/量级错 1000 倍 → mismatch 并写入证据;修复后重跑就地翻正。"""
    ver = _load_verifier(runtime_root)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    _seed_eia(conn, [
        ("PAPR_WORLD", "2026-12", 160.0),
        ("PATC_WORLD", "2026-12", 103.0),
        ("PATC_WORLD", "2027-01", 102.0),
    ])
    out = ver.run(conn, modules=["eia"], report_dir=tmp_path)
    by_k = {r["item_key"]: r for r in out}
    assert by_k["steo|PAPR_WORLD"]["verdict"] == "mismatch" and "1/1 期越出 [50,150]" in by_k["steo|PAPR_WORLD"]["evidence"]
    assert by_k["steo|PATC_WORLD"]["verdict"] == "verified"
    flags = {f["item_key"] for f in json.loads((tmp_path / "verify_report.json").read_text(encoding="utf-8"))["flags"]}
    assert flags == {"steo|PAPR_WORLD"}
    # 修复后重跑:稳定键就地翻正,不留陈旧告警
    _seed_eia(conn, [("PAPR_WORLD", "2026-12", 104.85)])
    ver.run(conn, modules=["eia"], report_dir=tmp_path)
    persisted = dict(conn.execute("SELECT item_key, verdict FROM cross_verify WHERE module='eia'"))
    assert set(persisted.values()) == {"verified"} and len(persisted) == 2
    conn.close()


def test_eia_det_gate_checks_all_country_and_bloc_steo_bands(tmp_path, runtime_root):
    """分国别/阵营 STEO 序列量级带守门：正常值（含圭亚那 2018 年 0.0）verified，异常越带精确拦截。"""
    ver = _load_verifier(runtime_root)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    _seed_eia(conn, [
        ("PAPR_OPEC", "2026-12", 33.2), ("COPR_OPEC", "2026-12", 27.4), ("COPS_OPEC", "2026-12", 3.6),
        ("COPR_SA", "2026-12", 9.8), ("COPR_IR", "2026-12", 3.3),
        ("PAPR_NONOPEC", "2026-12", 70.5), ("PAPR_US", "2026-12", 22.5), ("PAPR_RS", "2026-12", 10.4),
        ("PAPR_CA", "2026-12", 5.9), ("PAPR_BR", "2026-12", 4.1), ("PAPR_GY", "2026-12", 0.0),
        ("PATC_OECD", "2026-12", 45.6), ("PATC_NON_OECD", "2026-12", 58.2),
        ("PATC_US", "2026-12", 20.3), ("PATC_OECD_EUROPE", "2026-12", 13.5),
        ("PATC_CH", "2026-12", 16.4), ("PATC_IN", "2026-12", 5.6),
    ])
    st_ok = {r["item_key"]: r for r in ver.run(conn, modules=["eia"], report_dir=tmp_path)}
    assert "stocks|latest" not in st_ok and not any(k.startswith("crude_jump|") for k in st_ok)
    for sid in ("PAPR_OPEC", "COPR_OPEC", "COPS_OPEC", "COPR_SA", "COPR_IR",
                "PAPR_NONOPEC", "PAPR_US", "PAPR_RS", "PAPR_CA", "PAPR_BR", "PAPR_GY",
                "PATC_OECD", "PATC_NON_OECD", "PATC_US", "PATC_OECD_EUROPE", "PATC_CH", "PATC_IN"):
        assert st_ok[f"steo|{sid}"]["verdict"] == "verified", sid
    _seed_eia(conn, [
        ("PATC_CH", "2026-12", 16400.0),
        ("PATC_OECD_EUROPE", "2026-12", 135.0),
    ])
    st_bad = {r["item_key"]: r for r in ver.run(conn, modules=["eia"], report_dir=tmp_path)}
    assert st_bad["steo|PATC_CH"]["verdict"] == "mismatch" and "中国液态燃料消费" in st_bad["steo|PATC_CH"]["evidence"]
    assert st_bad["steo|PATC_OECD_EUROPE"]["verdict"] == "mismatch" and "OECD 欧洲消费" in st_bad["steo|PATC_OECD_EUROPE"]["evidence"]
    assert not ({"paj", "oilcurve", "jodi", "oil_consensus"} & set(ver.DET_CHECKS))
    conn.close()
