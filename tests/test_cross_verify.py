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


def _seed_eia(conn, weekly, steo=()):
    """weekly: {series_id: [(周五, 值)]};steo: [(series_id, YYYY-MM, 值)]。"""
    for sid, pairs in weekly.items():
        conn.executemany(
            "INSERT OR REPLACE INTO eia_weekly(series_id, week_end, value, unit) VALUES (?,?,?,?)",
            [(sid, d, v, "MBBL") for d, v in pairs])
    conn.executemany(
        "INSERT OR REPLACE INTO eia_steo(series_id, period, value, unit) VALUES (?,?,?,?)",
        [(sid, p, v, "million barrels per day") for sid, p, v in steo])
    conn.commit()


def test_eia_det_gate_passes_sane_data_and_persists_cross_verify(tmp_path, runtime_root):
    """正常周报与 STEO:四项稳定键均 verified,落 cross_verify,verify_report 零告警;空表不产任何行。"""
    ver = _load_verifier(runtime_root)
    assert "eia" in ver.DET_CHECKS
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    assert ver.run(conn, modules=["eia"], report_dir=tmp_path) == []          # 空库:不误报
    fr = ["2026-11-27", "2026-12-04", "2026-12-11"]
    _seed_eia(conn, {
        "WCESTUS1": [(fr[0], 410000.0), (fr[1], 420000.0), (fr[2], 460000.0)],   # 周环比恰 +9.5%/<15%
        "W_EPC0_SAX_YCUOK_MBBL": [(fr[2], 23600.0)],
        "WGTSTUS1": [(fr[2], 226000.0)], "WDISTUS1": [(fr[2], 113340.0)],
        "WCSSTUS1": [(fr[2], 385000.0)], "WCRFPUS2": [(fr[2], 14200.0)],
        "WPULEUS3": [(fr[2], 96.9)],
    }, steo=[("PAPR_WORLD", "2026-12", 104.85), ("PATC_WORLD", "2026-12", 104.75),
             ("PATC_WORLD", "2027-06", 105.31)])
    out = ver.run(conn, modules=["eia"], report_dir=tmp_path)
    by_k = {r["item_key"]: r for r in out}
    assert set(by_k) == {"stocks|latest", "refinery|latest", "steo|PAPR_WORLD", "steo|PATC_WORLD"}
    assert all(r["verdict"] == "verified" and r["module"] == "eia" for r in out)
    assert by_k["stocks|latest"]["db_value"] == "460,000@2026-12-11"
    assert by_k["refinery|latest"]["db_value"] == "96.9%@2026-12-11"
    assert by_k["steo|PATC_WORLD"]["db_value"] == "105.31@2027-06"
    persisted = dict(conn.execute("SELECT item_key, verdict FROM cross_verify WHERE module='eia'"))
    assert persisted == {k: "verified" for k in by_k}
    report = json.loads((tmp_path / "verify_report.json").read_text(encoding="utf-8"))
    assert report["flags"] == [] and report["counts"]["verified"] == 4
    conn.close()


def test_eia_det_gate_flags_magnitude_cushing_refinery_and_steo_breaches(tmp_path, runtime_root):
    """量级错 1000 倍/负值、库欣 ≥ 商业原油、开工率 >105、STEO 越带 → mismatch 并写入证据。"""
    ver = _load_verifier(runtime_root)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    _seed_eia(conn, {
        "WCESTUS1": [("2026-12-11", 422481.0)],
        "WGTSTUS1": [("2026-12-11", 226000000.0)],                 # 量级错 1000 倍
        "W_EPC0_SAX_YCUOK_MBBL": [("2026-12-11", 500000.0)],       # 库欣 ≥ 同周商业原油(且越出自身量级带)
        "WCRIMUS2": [("2026-12-11", -5.0)],                        # 负值
        "WPULEUS3": [("2026-12-11", 0.969)],                       # 小数错位:0.969% 低于 40% 史界
    }, steo=[("PAPR_WORLD", "2026-12", 160.0), ("PATC_WORLD", "2026-12", 103.0), ("PATC_WORLD", "2027-01", 102.0)])
    out = ver.run(conn, modules=["eia"], report_dir=tmp_path)
    by_k = {r["item_key"]: r for r in out}
    assert by_k["stocks|latest"]["verdict"] == "mismatch"
    ev = by_k["stocks|latest"]["evidence"]
    for probe in ("车用汽油库存 2026-12-11=226,000,000 越出 [50,000,350,000]", "库欣 ≥ 同周商业原油 共 1 周(如 2026-12-11)",
                  "美国原油进口 2026-12-11=-5"):
        assert probe in ev, probe
    assert "商业原油库存(剔 SPR) 2026-12-11" not in ev                # 商业原油自身在带内,不误报
    assert by_k["refinery|latest"]["verdict"] == "needs_review"
    assert "疑小数/百分数错位" in by_k["refinery|latest"]["evidence"]
    _seed_eia(conn, {"WPULEUS3": [("2026-12-11", 110.0)]})        # 硬上界违背 → mismatch
    r = {x["item_key"]: x for x in ver.run(conn, modules=["eia"], report_dir=tmp_path)}["refinery|latest"]
    assert r["verdict"] == "mismatch" and "越出 (0,105]" in r["evidence"]
    _seed_eia(conn, {"WPULEUS3": [("2026-12-11", 0.969)]})
    assert by_k["steo|PAPR_WORLD"]["verdict"] == "mismatch" and "1/1 期越出 [50,150]" in by_k["steo|PAPR_WORLD"]["evidence"]
    assert by_k["steo|PATC_WORLD"]["verdict"] == "verified"
    flags = {f["item_key"] for f in json.loads((tmp_path / "verify_report.json").read_text(encoding="utf-8"))["flags"]}
    assert flags == {"stocks|latest", "refinery|latest", "steo|PAPR_WORLD"}   # needs_review 同样进 flags
    # 修复后重跑:稳定键就地翻正,不留陈旧告警
    _seed_eia(conn, {
        "WCESTUS1": [("2026-12-11", 422481.0)], "W_EPC0_SAX_YCUOK_MBBL": [("2026-12-11", 23600.0)],
        "WGTSTUS1": [("2026-12-11", 226000.0)],
        "WCRIMUS2": [("2026-12-11", 6500.0)], "WPULEUS3": [("2026-12-11", 96.9)],
    }, steo=[("PAPR_WORLD", "2026-12", 104.85)])
    ver.run(conn, modules=["eia"], report_dir=tmp_path)
    persisted = dict(conn.execute("SELECT item_key, verdict FROM cross_verify WHERE module='eia'"))
    assert set(persisted.values()) == {"verified"} and len(persisted) == 4
    conn.close()


def test_eia_det_gate_marks_crude_weekly_jump_over_15_percent(tmp_path, runtime_root):
    """商业原油库存单周环比 |>15%| 标 needs_review 并留痕;恰 15% 不标;缺周不跨周错位相减。"""
    ver = _load_verifier(runtime_root)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    _seed_eia(conn, {"WCESTUS1": [
        ("2026-10-30", 400000.0), ("2026-11-06", 460000.0),       # 恰 +15.000%:不标
        ("2026-11-13", 540000.0),                                  # +17.4%:标
        ("2026-11-20", 440000.0),                                  # -18.5%:标
        ("2026-12-11", 445000.0),                                  # 缺 11-27/12-04 两周:仍按相邻观测比(+1.1%)
    ]})
    out = ver.run(conn, modules=["eia"], report_dir=tmp_path)
    by_k = {r["item_key"]: r for r in out}
    assert by_k["stocks|latest"]["verdict"] == "verified"           # 量级带本身无恙
    jumps = {k: r for k, r in by_k.items() if k.startswith("crude_jump|")}
    assert set(jumps) == {"crude_jump|2026-11-13", "crude_jump|2026-11-20"}
    assert jumps["crude_jump|2026-11-13"]["verdict"] == "needs_review"
    assert jumps["crude_jump|2026-11-13"]["metric"] == "week_jump"
    assert "+17.4%" in jumps["crude_jump|2026-11-13"]["evidence"]
    assert "-18.5%" in jumps["crude_jump|2026-11-20"]["evidence"]
    # 残缺/投毒日期行不参与守门(既不成为基期也不成为被检期)
    conn.execute("INSERT INTO eia_weekly(series_id, week_end, value) VALUES ('WCESTUS1', '2026-12-1', 900000.0)")
    conn.execute("INSERT INTO eia_weekly(series_id, week_end, value) VALUES ('WCESTUS1', '2026-12-18x', 1.0)")
    conn.commit()
    out2 = {r["item_key"] for r in ver.run(conn, modules=["eia"], report_dir=tmp_path)}
    assert not any(k.startswith("crude_jump|2026-12") for k in out2)
    # 现货价量级带守门：正常 $/BBL、$/GAL 通过；美湾汽油误落成 $/BBL（42x 漂移）精确拦截
    _seed_eia(conn, {
        "RWTC": [("2026-12-11", 70.5)], "RBRTE": [("2026-12-11", 74.2)],
        "EER_EPMRU_PF4_RGC_DPG": [("2026-12-11", 2.15)], "EER_EPD2DXL0_PF4_RGC_DPG": [("2026-12-11", 2.38)],
    })
    sp_ok = {r["item_key"]: r for r in ver.run(conn, modules=["eia"], report_dir=tmp_path)}["spot|latest"]
    assert sp_ok["verdict"] == "verified"
    _seed_eia(conn, {"EER_EPMRU_PF4_RGC_DPG": [("2026-12-11", 90.3)]})
    sp_bad = {r["item_key"]: r for r in ver.run(conn, modules=["eia"], report_dir=tmp_path)}["spot|latest"]
    assert sp_bad["verdict"] == "mismatch" and "美湾汽油现货价" in sp_bad["evidence"]
    conn.close()


def test_paj_oilcurve_det_gates_cover_sane_and_breach_cases(tmp_path, runtime_root):
    """tp-verify 新增 paj / oilcurve 守门：正常数据 verified，异常量级/跳变精确拦截。"""
    ver = _load_verifier(runtime_root)
    assert {"paj", "oilcurve"} <= set(ver.DET_CHECKS)
    assert "jodi" not in ver.DET_CHECKS and "oil_consensus" not in ver.DET_CHECKS
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    assert ver.run(conn, modules=["paj", "oilcurve"], report_dir=tmp_path) == []

    # 1. 正常数据全部 verified
    conn.execute("INSERT INTO paj_weekly VALUES ('CRUDE_STOCK_KL','2026-12-19',10500000.0,'KL','t')")
    conn.execute("INSERT INTO paj_weekly VALUES ('REFINERY_UTIL_PCT','2026-12-19',88.5,'PCT','t')")
    conn.execute("INSERT INTO oil_curve_daily VALUES ('brent','2027-02','2026-12-26',74.5)")
    conn.execute("INSERT INTO oil_curve_daily VALUES ('brent','2027-03','2026-12-26',73.8)")
    conn.commit()
    ok_res = ver.run(conn, modules=["paj", "oilcurve"], report_dir=tmp_path)
    assert len(ok_res) == 3 and all(r["verdict"] == "verified" for r in ok_res)

    # 2. 注入异常：PAJ 稼働率小数错位、期货相邻月跳变与越带
    conn.execute("INSERT INTO paj_weekly VALUES ('REFINERY_UTIL_PCT','2026-12-26',0.885,'PCT','t')")
    conn.execute("INSERT INTO oil_curve_daily VALUES ('brent','2027-04','2026-12-26',110.0)")  # 距 73.8 跳变 +36.2
    conn.commit()
    bad1 = {(r["module"], r["item_key"]): r for r in ver.run(conn, modules=["paj", "oilcurve"], report_dir=tmp_path)}
    assert bad1[("paj", "refinery|latest")]["verdict"] == "needs_review"
    assert bad1[("oilcurve", "curve|latest")]["verdict"] == "needs_review"

    conn.execute("INSERT INTO oil_curve_daily VALUES ('wti','2027-02','2026-12-26',999.0)")   # 越出 [10,300]
    conn.commit()
    bad2 = {(r["module"], r["item_key"]): r for r in ver.run(conn, modules=["oilcurve"], report_dir=tmp_path)}
    assert bad2[("oilcurve", "curve|latest")]["verdict"] == "mismatch"
    conn.close()
