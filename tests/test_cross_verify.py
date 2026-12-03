"""tp-verify 跨模块随机抽样交叉验证单测（全离线 mock Google News RSS）。"""
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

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


def _seed_db():
    if str(PATIENT) not in sys.path:
        sys.path.insert(0, str(PATIENT))
    from tp import db
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    # 4 个模块各塞一条近期记录
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, start_day, end_day, exp_usd, exp_yoy, semis_usd) "
        "VALUES('2099-05-20', 'P2', 'prelim', 1, 20, 38500.0, 12.4, 9200.0)"
    )
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, extra) VALUES(?,?,?,?)",
        ("TW", "2099-05", 45200.0, json.dumps({"yoy_exp": 15.6})),
    )
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, extra) "
        "VALUES('VN', '2099-05', 34500.0, '{}')"
    )
    conn.execute(
        "INSERT INTO freight_daily(index_id, date, value) VALUES('BDI', '2099-05-20', 1850.0)"
    )
    conn.commit()
    return conn


def test_cross_module_random_sampling_and_persistence(tmp_path, monkeypatch):
    ver = _load_verifier()
    conn = _seed_db()

    def fake_fetch(queries, **_kw):
        q = queries[0]
        if "월" in q:
            return [("5월 1~20일 수출 385억 달러…12.4% 증가", "yna.co.kr")]
        if "台灣" in q or "億美元" in q:
            return [("台灣5月出口452.0億美元 年增15.6%", "cna.com.tw")]
        if "Vietnam" in q:
            return [("Vietnam May 2099 exports reach $34.5 billion", "reuters.com")]
        if "Baltic Dry Index" in q:
            return [("Baltic Dry Index rises to 1,855 on capesize demand", "hellenicshippingnews.com")]
        return []

    monkeypatch.setattr(ver.news_verify, "fetch_titles", fake_fetch)

    out = ver.run(conn, {}, sample_size=4, seed=7, report_dir=tmp_path, sleep_s=0)
    assert len(out) == 4
    assert {r["module"] for r in out} == {"korea", "taiwan", "vietnam", "freight"}
    assert all(r["verdict"] == "verified" for r in out)

    # 统一表 cross_verify + 兼容旧表 korea_verify / tw_verify 均落库
    assert conn.execute("SELECT COUNT(*) FROM cross_verify WHERE verdict='verified'").fetchone()[0] == 4
    assert conn.execute("SELECT verdict FROM korea_verify").fetchone()[0] == "verified"
    assert conn.execute("SELECT verdict FROM tw_verify").fetchone()[0] == "verified"

    # verify_report.json 输出完整
    report = json.loads((tmp_path / "verify_report.json").read_text(encoding="utf-8"))
    assert report["sampled"] == 4
    assert report["counts"]["verified"] == 4
    assert report["mismatches"] == []
    conn.close()


def test_cross_verify_mismatch_and_unreachable_stoploss(tmp_path, monkeypatch):
    ver = _load_verifier()
    conn = _seed_db()

    calls = {"n": 0}
    def fake_fetch(queries, **_kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return None  # 首条即不可达 → 立即止损
        return []

    monkeypatch.setattr(ver.news_verify, "fetch_titles", fake_fetch)
    out = ver.run(conn, {}, sample_size=4, seed=1, report_dir=tmp_path, sleep_s=0)
    assert len(out) == 1
    assert out[0]["verdict"] == "unreachable"
    conn.close()
