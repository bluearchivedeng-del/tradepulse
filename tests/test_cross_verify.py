"""tp-verify 数据复核单测（全离线:确定性守门 + mock LLM 复核）。"""
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

import pytest

import src.config as config

BASE = Path(__file__).resolve().parents[1]
# 宿主机直跑=仓内 patient/;容器内挂载在 TPA_TP_ROOT(/srv/trade-pulse,只读)
PATIENT = BASE / "patient"
if not PATIENT.exists():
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


_BAD_CONTENT = (
    "'19년 12월 수출입 실적 ㅇ ('19.12월) 수출 457억 달러로 전년동기대비 5.2% 감소, "
    "수입은 437억 달러로 0.7% 감소했다. 무역수지 20억 달러 흑자로 … "
    "한편 연간 무역수지 392억 달러 흑자 기록")
_GOOD_CONTENT = (
    "수출은 588억 달러로 전년동기대비 7.5% 증가, 수입은 521억 달러로 2.2% 증가했다. "
    "무역수지 67억 달러 흑자로 16개월 연속 흑자 기록")


def _seed_db():
    if str(PATIENT) not in sys.path:
        sys.path.insert(0, str(PATIENT))
    from tp import db
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    # 判例形态:2019-12 prelim 行把年累计 392억 存成了当月顺差(正确当月=2000)
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, start_day, end_day, exp_usd,"
        " exp_yoy, imp_usd, imp_yoy, balance_usd, title, content)"
        " VALUES('2019-12-31','M','prelim',1,31,45700.0,-5.2,43700.0,-0.7,"
        " 39200.0,'2019.12월 수출입 현황',?)", (_BAD_CONTENT,))
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, start_day, end_day, exp_usd,"
        " imp_usd, balance_usd, title, content)"
        " VALUES('2024-09-30','M','final',1,30,58800.0,52100.0,6700.0,"
        "'2024.9월 수출입 현황',?)", (_GOOD_CONTENT,))
    # TW 对账:partner 与 tw_item Total 一致
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, extra)"
        " VALUES('TW','2099-05',45200.0,?)",
        (json.dumps({"yoy_exp": 15.6}),))
    conn.execute(
        "INSERT INTO tw_item(month, flow, item, value_usd)"
        " VALUES('2099-05','X','Total',45200000000.0)")
    conn.commit()
    return conn


@pytest.fixture(autouse=True)
def _no_llm_env(monkeypatch):
    """宿主机若导出了真实密钥也屏蔽,保证测试永不外呼。"""
    for k in ("TPA_LLM_API_KEY", "TPA_LLM_BASE_URL", "TPA_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)


def test_det_only_gate_catches_annual_balance(tmp_path):
    ver = _load_verifier()
    conn = _seed_db()
    out = ver.run(conn, {}, mode="det-only", modules=["korea_flash", "taiwan"],
                  sample=0, report_dir=tmp_path)
    by_key = {r["item_key"]: r for r in out}
    bad = by_key["2019-12-31|M|prelim"]
    assert bad["verdict"] == "mismatch"
    assert "39200" in bad["db_value"] or "39200" in (bad["evidence"] or "")
    assert by_key["2024-09-30|M|final"]["verdict"] == "verified"
    # 徽章镜像:守门结论进 korea_verify / tw_verify
    kv = dict(conn.execute("SELECT period||'|'||seg||'|'||basis, verdict FROM korea_verify"))
    assert kv["2019-12-31|M|prelim"] == "mismatch"
    assert kv["2024-09-30|M|final"] == "verified"
    assert conn.execute("SELECT verdict FROM tw_verify WHERE date='2099-05'").fetchone()[0] == "verified"
    # 无 key 降级不外呼、不崩溃
    assert not conn.execute("SELECT COUNT(*) FROM cross_verify WHERE verdict='unverified'").fetchone()[0]
    conn.close()


def test_llm_corrects_balance_within_invariant_bounds(tmp_path):
    ver = _load_verifier()
    conn = _seed_db()

    def fake_llm(system, user):
        assert "무역수지" in user and "| balance_usd" in user  # markdown 渲染到位
        return {"fields": {"balance_usd": {
            "verdict": "corrected", "value": 2000.0,
            "evidence": "무역수지 20억 달러 흑자로"}}}

    out = ver.run(conn, {}, modules=["korea_flash"], sample=0,
                  report_dir=tmp_path, llm=fake_llm, sleep_s=0)
    # 修正落库:39200 → 2000(== exp−imp 且 20억 可在原文定位)
    assert conn.execute(
        "SELECT balance_usd FROM korea_flash"
        " WHERE period='2019-12-31' AND basis='prelim'").fetchone()[0] == 2000.0
    rec = conn.execute(
        "SELECT verdict, evidence FROM cross_verify"
        " WHERE module='korea_flash' AND item_key='2019-12-31|M|prelim'").fetchone()
    assert rec[0] == "corrected"
    assert "39200" in rec[1] and "2000" in rec[1]
    assert conn.execute(
        "SELECT verdict FROM korea_verify WHERE period='2019-12-31'").fetchone()[0] == "corrected"
    report = json.loads((tmp_path / "verify_report.json").read_text(encoding="utf-8"))
    assert report["counts"]["corrected"] >= 1
    assert report["corrections"][0]["field"] == "balance_usd"
    conn.close()


def test_llm_correction_outside_bounds_rejected(tmp_path):
    ver = _load_verifier()
    conn = _seed_db()

    def fake_llm(system, user):
        # 建议值既不等于 exp−imp,数字也不在原文 → 界外,只标待审不改数
        return {"fields": {"exp_usd": {
            "verdict": "corrected", "value": 99999.0, "evidence": "幻觉数字"}}}

    out = ver.run(conn, {}, modules=["korea_flash"], sample=0,
                  report_dir=tmp_path, llm=fake_llm, sleep_s=0)
    assert conn.execute(
        "SELECT exp_usd FROM korea_flash"
        " WHERE period='2019-12-31' AND basis='prelim'").fetchone()[0] == 45700.0
    rec = conn.execute(
        "SELECT verdict FROM cross_verify"
        " WHERE module='korea_flash' AND item_key='2019-12-31|M|prelim'").fetchone()
    assert rec[0] == "needs_review"
    conn.close()


def test_text_archive_leg_and_motie_review(tmp_path):
    ver = _load_verifier()
    conn = _seed_db()
    conn.execute(
        "INSERT INTO korea_motie(month, kind, name, value_usd, yoy)"
        " VALUES('2099-05','item','반도체',56400.0,259.0)")
    conn.execute(
        "INSERT INTO text_archive(source, item_key, content, url, fetched_at)"
        " VALUES('motie','2099-05',?,'http://motie/x','2099-06-01')",
        ("수출은 전년 동월 대비 5.6% 증가한 571억 달러 … 증감률 (%) 】 반도체 "
         "564 (+25.9) 디스플레이 190 (+29.0)",))
    conn.commit()

    calls = {"n": 0}

    def fake_llm(system, user):
        calls["n"] += 1
        return {"fields": {"item:반도체:value_usd": {"verdict": "agree"}}}

    # sample=8 覆盖全部未见条目(2 行 korea + 1 期 motie),motie 月必进 LLM 队列
    ver.run(conn, {}, modules=["korea_flash"], sample=8, seed=1,
            report_dir=tmp_path, llm=fake_llm, sleep_s=0)
    assert calls["n"] >= 1
    assert any(
        r[0] == "motie" and r[1] == "2099-05"
        for r in conn.execute("SELECT module, item_key FROM cross_verify"))
    conn.close()


def test_degradation_without_key_runs_det_only(tmp_path, monkeypatch):
    ver = _load_verifier()
    conn = _seed_db()
    # llm=None 且无环境 key → 纯守门路径,不抛异常
    out = ver.run(conn, {}, mode="daily", modules=["korea_flash"],
                  sample=3, report_dir=tmp_path, sleep_s=0)
    assert any(r["verdict"] == "mismatch" for r in out)
    conn.close()


def test_vietnam_fast_vs_final(tmp_path):
    ver = _load_verifier()
    conn = _seed_db()
    conn.execute(
        "INSERT INTO vn_fast_monthly(month, exp_b, imp_b)"
        " VALUES('2099-05', 34.5, 30.1)")
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, extra)"
        " VALUES('VN','2099-05', 34500.0, '{}')")  # E01 终值,3% 内
    conn.commit()
    out = ver.run(conn, {}, mode="det-only", modules=["vietnam"],
                  sample=0, report_dir=tmp_path)
    assert out and out[0]["verdict"] == "verified"
    conn.close()
