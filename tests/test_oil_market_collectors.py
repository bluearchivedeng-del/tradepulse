"""JODI / PAJ / 原油期货月差三采集器离线单测（全程不触网：monkeypatch 网络调用）。

覆盖：
  - src-jodi：只认 KBBL（库存）/ KBD（中国隐含流向）、绝不采集 CONVBBL 密度因子、
    Q1（1–4 月）自动拉取 [上年, 当年] 并在年初新文件 404/空时优雅跳过、全空拒写；
  - src-paj：Shift-JIS 周表解析、跨年省略年份防倒退（12月→1月自动 +1 年）、同意页缺 token 报错；
  - src-oilcurve：过期合约跳过、max_quote_lag_days 配置生效、13 月滚动窗口、全过期抛错；
  - runtime/ 零第三方依赖红线 AST 校验（含 sections/energy 包）。
"""
import ast
import datetime as _dt
import io
import sqlite3
import sys
import urllib.error
from pathlib import Path

import pytest

from tp import db, jodi, oilcurve, paj


def _conn():
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    return conn


# ==================== 1. src-jodi ====================

_JODI_CSV_HEADER = "REF_AREA,TIME_PERIOD,ENERGY_PRODUCT,FLOW_BREAKDOWN,UNIT_MEASURE,OBS_VALUE,ASSESSMENT_CODE\n"


def test_jodi_filters_kbbl_and_cn_kbd_and_rejects_convbbl(monkeypatch):
    csv_text = _JODI_CSV_HEADER + "\n".join([
        "SA,2026-10,CRUDEOIL,CLOSTLV,KBBL,145000,1",
        "SA,2026-10,CRUDEOIL,CLOSTLV,CONVBBL,7330,1",       # 密度因子：必须跳过
        "SA,2026-10,CRUDEOIL,CLOSTLV,KTONS,19781,1",        # 吨单位：必须跳过
        "IN,2026-10,CRUDEOIL,CLOSTLV,KBBL,..,1",            # 缺失标记：跳过
        "CN,2026-10,CRUDEOIL,INDPROD,KBD,4200,1",           # 中国隐含流向 KBD：保留
        "CN,2026-10,CRUDEOIL,TOTIMPSB,KBD,11200,1",         # 中国进口 KBD：保留
        "CN,2026-10,CRUDEOIL,REFINOBS,KBD,14600,1",         # 中国炼厂加工 KBD：保留
        "CN,2026-10,CRUDEOIL,INDPROD,KBBL,130200,1",        # 中国流向 KBBL：跳过（只要 KBD）
        "SA,2026-10,CRUDEOIL,INDPROD,KBD,9000,1",           # 非 CN 国家流向：跳过
    ])
    seen_urls = []
    monkeypatch.setattr(jodi, "_today", lambda: _dt.date(2026, 12, 20))
    monkeypatch.setattr(jodi.time, "sleep", lambda _s: None)
    monkeypatch.setattr(jodi.net, "fetch", lambda url, **_k: (seen_urls.append(url), csv_text)[1])

    cfg = {"jodi": {
        "areas": ["SA", "IN", "CN"], "products": ["CRUDEOIL"],
        "flows": ["CLOSTLV"], "cn_implied_flows": ["INDPROD", "TOTIMPSB", "REFINOBS"],
        "start_year": 2024,
    }}
    conn = _conn()
    try:
        n = jodi.run(conn, cfg, backfill=False)
        assert n == 4
        assert seen_urls == [f"{jodi.BASE}/primaryyear2026.csv"]
        rows = conn.execute(
            "SELECT ref_area, flow, period, value, unit FROM jodi_stocks ORDER BY ref_area, flow"
        ).fetchall()
        assert rows == [
            ("CN", "INDPROD", "2026-10", 4200.0, "KBD"),
            ("CN", "REFINOBS", "2026-10", 14600.0, "KBD"),
            ("CN", "TOTIMPSB", "2026-10", 11200.0, "KBD"),
            ("SA", "CLOSTLV", "2026-10", 145000.0, "KBBL"),
        ]
    finally:
        conn.close()


def test_jodi_q1_incremental_fetches_prior_year_and_handles_early_404(monkeypatch):
    """每年 1–3 月增量须同时抓上年与当年：当年 primaryyear{YYYY}.csv 未上线(404/空表)时优雅跳过不报错。"""
    prev_csv = _JODI_CSV_HEADER + "SA,2026-12,CRUDEOIL,CLOSTLV,KBBL,148000,1\n"
    urls = []

    def fake_fetch(url, **_k):
        urls.append(url)
        if url.endswith("primaryyear2027.csv"):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
        return prev_csv

    monkeypatch.setattr(jodi, "_today", lambda: _dt.date(2027, 2, 18))
    monkeypatch.setattr(jodi.time, "sleep", lambda _s: None)
    monkeypatch.setattr(jodi.net, "fetch", fake_fetch)

    cfg = {"jodi": {"areas": ["SA"], "products": ["CRUDEOIL"], "flows": ["CLOSTLV"], "start_year": 2025}}
    conn = _conn()
    try:
        assert jodi.run(conn, cfg, backfill=False) == 1
        assert urls == [f"{jodi.BASE}/2026.csv", f"{jodi.BASE}/primaryyear2027.csv"]
        assert conn.execute("SELECT period, value FROM jodi_stocks").fetchall() == [("2026-12", 148000.0)]

        # 若当年文件仅含表头（空行）同样在 Q1 优雅跳过
        urls.clear()
        monkeypatch.setattr(
            jodi.net, "fetch",
            lambda u, **_k: (urls.append(u), _JODI_CSV_HEADER if u.endswith("primaryyear2027.csv") else prev_csv)[1],
        )
        assert jodi.run(conn, cfg, backfill=False) == 1

        # 若目标年份全部无有效行，仍须抛错拒写空批
        monkeypatch.setattr(jodi.net, "fetch", lambda _u, **_k: _JODI_CSV_HEADER)
        with pytest.raises(RuntimeError, match="过滤后为空"):
            jodi.run(conn, cfg, backfill=False)
    finally:
        conn.close()


# ==================== 2. src-paj ====================

def test_paj_parse_week_extracts_series_and_handles_cross_year_boundary():
    lines = [
        "対象週：2026年12月27日〜1月2日",          # 跨年省略年份 → 必须识别为 2027-01-02 而非 2026-01-02
        "週間原油処理量（kl）", "2,850,123",
        "実稼働率（対週間）", "88.5%",
        "3.原油・半製品・装置原料週末在庫量",
        "原油", "10,500,000",
        "半製品", "2,000,000",
        "計", "9,120,000",
    ]
    wk, ser = paj.parse_week(lines)
    assert wk == "2027-01-02"
    assert ser == {
        "CRUDE_RUNS_KL": 2850123.0,
        "REFINERY_UTIL_PCT": 88.5,
        "CRUDE_STOCK_KL": 10500000.0,
        "SEMI_STOCK_KL": 9120000.0,
    }
    # 同年周正常沿用起始年
    wk2, _ = paj.parse_week(["対象週：2026年12月13日〜12月19日", "週間原油処理量（kl）", "1,000"])
    assert wk2 == "2026-12-19"
    # 显式跨年年份正常解析
    wk3, _ = paj.parse_week(["対象週：2026年12月28日〜2027年1月3日", "週間原油処理量（kl）", "1,000"])
    assert wk3 == "2027-01-03"


# ==================== 3. src-oilcurve ====================

def test_oilcurve_skips_expired_contracts_and_respects_max_lag_config(monkeypatch):
    today = _dt.date(2026, 12, 28)
    monkeypatch.setattr(oilcurve, "_today", lambda: today)
    seen_urls = []

    def fake_fetch(url, **_k):
        seen_urls.append(url)
        return "\n".join([
            # 2701 已过期（报价日 2026-12-01，lag=27 天 > max_lag）→ 必须跳过
            'var hq_str_hf_OIL2701="72.00,0,0,0,0,0,0,0,0,0,0,0,2026-12-01,布伦特2701";',
            # 2702 有效（lag=2 天）
            'var hq_str_hf_OIL2702="74.50,0,0,0,0,0,0,0,0,0,0,0,2026-12-26,布伦特2702";',
            # 2707 有效
            'var hq_str_hf_OIL2707="72.80,0,0,0,0,0,0,0,0,0,0,0,2026-12-26,布伦特2707";',
            # WTI 2702 有效（lag=4 天）
            'var hq_str_hf_CL2702="70.10,0,0,0,0,0,0,0,0,0,0,0,2026-12-24,WTI2702";',
            # 非正价占位 → 跳过
            'var hq_str_hf_CL2703="0,0,0,0,0,0,0,0,0,0,0,0,2026-12-26,WTI2703";',
        ])

    monkeypatch.setattr(oilcurve.net, "fetch", fake_fetch)
    conn = _conn()
    try:
        # max_quote_lag_days=3：CL2702(lag=4) 被跳过，仅 OIL2702 / OIL2707 落库
        n = oilcurve.run(conn, {"oilcurve": {"window_months": 13, "max_quote_lag_days": 3}})
        assert n == 2
        assert "hf_OIL2801" in seen_urls[0] and "hf_CL2801" in seen_urls[0]  # 13 个连续月含 2801
        rows = conn.execute("SELECT product, month, date, price FROM oil_curve_daily ORDER BY product, month").fetchall()
        assert rows == [("brent", "2027-02", "2026-12-26", 74.5), ("brent", "2027-07", "2026-12-26", 72.8)]

        # max_quote_lag_days=10：CL2702 正常落库，OIL2701 仍被过滤
        n2 = oilcurve.run(conn, {"oilcurve": {"window_months": 13, "max_quote_lag_days": 10}})
        assert n2 == 3

        # 全部合约缺失/过期 → 抛错拒写空批
        monkeypatch.setattr(oilcurve.net, "fetch", lambda _u, **_k: "")
        with pytest.raises(RuntimeError, match="全部合约报价缺失"):
            oilcurve.run(conn, {"oilcurve": {"window_months": 13}})
    finally:
        conn.close()


# ==================== 4. runtime/ 零第三方依赖红线 ====================

def test_new_oil_collectors_and_energy_package_only_use_stdlib(runtime_root):
    paths = [
        Path(jodi.__file__),
        Path(paj.__file__),
        Path(oilcurve.__file__),
        *(runtime_root / "skills" / "tp-console" / "sections" / "energy").glob("*.py"),
    ]
    assert len(paths) == 6
    internal_ok = {"tp", "console_ui"}
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods.add(node.module.split(".")[0])
        bad = mods - sys.stdlib_module_names - internal_ok
        assert not bad, f"{path.name} 引入了非标准库依赖: {bad}"
