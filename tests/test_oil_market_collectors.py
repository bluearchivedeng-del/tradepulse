"""PAJ / 原油期货月差采集器离线单测（全程不触网：monkeypatch 网络调用）。

覆盖：
  - src-paj：Shift-JIS 周表解析、跨年省略年份防倒退（12月→1月自动 +1 年）；
  - src-oilcurve：过期合约跳过、max_quote_lag_days 配置生效、13 月滚动窗口、全过期抛错；
  - runtime/ 零第三方依赖红线 AST 校验（含 sections/energy 包）。
"""
import ast
import datetime as _dt
import sqlite3
import sys
from pathlib import Path

import pytest

from tp import db, oilcurve, paj


def _conn():
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    return conn


# ==================== 1. src-paj ====================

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


# ==================== 2. src-oilcurve ====================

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


# ==================== 3. runtime/ 零第三方依赖红线 ====================

def test_new_oil_collectors_and_energy_package_only_use_stdlib(runtime_root):
    paths = [
        Path(paj.__file__),
        Path(oilcurve.__file__),
        *(runtime_root / "skills" / "tp-console" / "sections" / "energy").glob("*.py"),
    ]
    assert len(paths) == 5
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
