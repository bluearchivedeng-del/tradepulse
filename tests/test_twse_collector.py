"""src-twse 采集器单测：解析、整月原子落库、月份规划、幂等与纯标准库约束（全程不触网）。

迁自 tw/tests/test_collector.py（2026-12-18 并入 tradepulse 时适配 tp 直载）；
增量窗口自 2026-12-18 起收窄为最近 6 个月（历史已随生产库迁移就位）。
"""
import ast
import datetime
import sqlite3
import sys
from pathlib import Path

import pytest

from tp import twse

net = twse.net
FIXTURES = Path(__file__).parent / "fixtures" / "twse"
PAGES = tuple(f"{m}_{r}" for m in ("sii", "otc") for r in (0, 1))


def _page_html(n, first_code):
    """合成一页合法 t21sc03 数据行：恰 11 格、首列为公司代号。"""
    rows = "".join(
        f"<tr><td>{first_code + i}</td><td>公司{i}</td><td>{1000 + i}</td><td>900</td><td>800</td>"
        f"<td>11.11</td><td>25</td><td>5000</td><td>4000</td><td>25</td><td>-</td></tr>"
        for i in range(n))
    body = f"<html><body><table><tr><th class=tt align=left >產業別：測試業</th></tr>{rows}</table></body></html>"
    return body.encode("cp950")


def _stub_pages(monkeypatch, pages, fail=()):
    """以固定页面替换 net.fetch：pages={页标签: bytes}，fail 中的页标签抛网络错误；返回请求 URL 记录。"""
    calls = []

    def fake(url, **kwargs):
        calls.append(url)
        label = ("sii" if "/sii/" in url else "otc") + "_" + url.rsplit("_", 1)[-1][0]
        if label in fail:
            raise OSError("simulated network failure")
        return pages[label]
    monkeypatch.setattr(net, "fetch", fake)
    monkeypatch.setattr(net, "polite_sleep", lambda *_a, **_k: None)
    return calls


def _full_month_pages():
    return {f"{m}_{r}": _page_html(300, 1000 + 10 * r) for m in ("sii", "otc") for r in (0, 1)}


def _urls(ym):
    return {twse._page_url(ym, m, r) for m in ("sii", "otc") for r in (0, 1)}


def _count(conn):
    return conn.execute("SELECT COUNT(*) FROM tw_revenue_monthly").fetchone()[0]


def test_parse_real_page_matches_official_table():
    rows = twse.parse_t21_html((FIXTURES / "t21sc03_115_11_otc_1.html").read_bytes(), "2026-11", "TPEX", "ky")
    assert len(rows) == 30 and len({r[3] for r in rows}) == 30        # 同页公司代号唯一
    assert {(r[0], r[1], r[2]) for r in rows} == {("2026-11", "TPEX", "ky")}
    assert all(r[5] and "(" not in r[5] and "（" not in r[5] for r in rows)   # 行业非空且已去括注
    by_code = {r[3]: r for r in rows}
    hit, blank = by_code["1591"], by_code["2726"]
    assert hit[4:9] == ("駿吉-KY", "電機機械", 32802, 47673, 5587)
    assert (hit[9], hit[10], hit[13]) == pytest.approx((-31.19, 487.11, 373.63), abs=0.01)
    assert (hit[11], hit[12]) == (465725, 98329)
    assert (hit[14], hit[15]) == ("本期銷售數量增加所致", 1)
    assert (blank[14], blank[15]) == ("-", 0)                          # 空备注统一为 "-"，has_remark=0


def test_remark_flag_follows_source_conventions():
    """has_remark 以『無/无/-/空』为无备注；『不適用』只是数值空值，仍算有备注。"""
    remarks = ["無", "不適用", "-", "", "本業成長"]
    rows_html = "".join(
        f"<tr><td>{1100 + i}</td><td>公司{i}</td><td>1000</td><td>900</td><td>800</td><td>1</td>"
        f"<td>1</td><td>5000</td><td>4000</td><td>1</td><td>{r}</td></tr>"
        for i, r in enumerate(remarks))
    raw = f"<table><tr><th>產業別：測試業</th></tr>{rows_html}</table>".encode("cp950")
    rows = twse.parse_t21_html(raw, "2026-11", "TWSE", "domestic")
    assert [r[14] for r in rows] == ["無", "不適用", "-", "-", "本業成長"]
    assert [r[15] for r in rows] == [0, 1, 0, 0, 1]


def test_empty_page_is_unpublished_not_data():
    assert twse.parse_t21_html((FIXTURES / "t21sc03_empty.html").read_bytes(), "2026-12", "TWSE", "domestic") == []


def test_month_is_atomic_when_any_page_fails(monkeypatch):
    _stub_pages(monkeypatch, _full_month_pages(), fail={"otc_1"})
    rows, empty, errors = twse.fetch_month("2026-11")
    assert rows == () and empty == () and len(errors) == 1 and "otc_1" in errors[0]


def test_month_is_atomic_when_any_page_unpublished(monkeypatch):
    pages = _full_month_pages()
    pages["sii_0"] = (FIXTURES / "t21sc03_empty.html").read_bytes()
    _stub_pages(monkeypatch, pages)
    rows, empty, errors = twse.fetch_month("2026-11")
    assert rows == () and empty == ("sii_0",) and errors == ()


def test_suspiciously_small_month_is_rejected(monkeypatch):
    _stub_pages(monkeypatch, {label: _page_html(10, 1000) for label in PAGES})
    rows, empty, errors = twse.fetch_month("2026-11")
    assert rows == () and empty == () and "解析异常" in errors[0]


def test_numeric_helpers_follow_source_conventions():
    assert twse._to_int("<td>1,234,567</td>") == 1234567
    assert twse._to_int("-") == 0 and twse._to_int("不適用") == 0 and twse._to_int("") == 0
    assert twse._to_float("１２．５") == 12.5                 # NFKC 全角归一
    assert twse._to_float("N/A") is None and twse._to_float("") is None
    assert twse._to_float("－") is None                      # 全角破折号 = 空值


def test_latest_published_ym_follows_filing_deadline():
    d = datetime.date
    assert twse.latest_published_ym(d(2026, 12, 10)) == "2026-10"     # 10 日前尚未齐全，保守取前两月
    assert twse.latest_published_ym(d(2026, 12, 11)) == "2026-11"     # 法定申报期结束后取上月
    assert twse.latest_published_ym(d(2026, 1, 3)) == "2025-11"


def test_run_plans_months_and_is_idempotent(monkeypatch):
    calls = _stub_pages(monkeypatch, _full_month_pages())
    monkeypatch.setattr(twse, "latest_published_ym", lambda today=None: "2026-01")
    conn = sqlite3.connect(":memory:")
    cfg = {"twse": {"start": "2025-12", "refresh_months": 1, "workers": 2}}

    assert twse.run(conn, cfg) == 2                               # 空库：缺 2025-12、2026-01 两期
    assert set(calls) == _urls("2025-12") | _urls("2026-01")
    assert _count(conn) == 2 * 4 * 300

    calls.clear()
    assert twse.run(conn, cfg) == 1                               # 增量：只回刷最近 1 个月
    assert set(calls) == _urls("2026-01")
    assert _count(conn) == 2 * 4 * 300                                # INSERT OR REPLACE 幂等，不翻倍

    calls.clear()
    assert twse.run(conn, cfg, backfill=True) == 2                # backfill：全量重抓，行数依旧不变
    assert set(calls) == _urls("2025-12") | _urls("2026-01")
    assert _count(conn) == 2 * 4 * 300


def test_refresh_month_atomically_replaces_stale_cross_market_row(monkeypatch):
    """回刷单月时在单事务内原子替换当月全量，清除转上市/撤报遗留的旧市场行，且不波及其余月份。"""
    _stub_pages(monkeypatch, _full_month_pages())
    monkeypatch.setattr(twse, "latest_published_ym", lambda today=None: "2026-01")
    conn = sqlite3.connect(":memory:")
    cfg = {"twse": {"start": "2025-12", "refresh_months": 1, "workers": 2}}

    assert twse.run(conn, cfg) == 2
    # 在 2026-01 与 2025-12 各注入一条陈旧 TPEX 残留行（模拟上柜转上市前的旧市场记录）
    for ym in ("2025-12", "2026-01"):
        conn.execute(
            "INSERT INTO tw_revenue_monthly VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ym, "TPEX", "domestic", "9999", "舊上櫃股", "半導體業", 500, 400, 300, 25.0, 66.7,
             None, None, None, "-", 0, "2026-01-11"),
        )
    conn.commit()

    # 仅回刷 2026-01：2026-01 的 9999 残留行被原子清除，2025-12 不受影响
    assert twse.run(conn, cfg) == 1
    assert conn.execute("SELECT COUNT(*) FROM tw_revenue_monthly WHERE year_month='2026-01' AND code='9999'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM tw_revenue_monthly WHERE year_month='2025-12' AND code='9999'").fetchone()[0] == 1
    conn.close()


def test_incremental_window_capped_to_recent_six_months(monkeypatch):
    """增量补全窗口=最近 6 个月：更早的缺月不抓，须 backfill 显式修复。"""
    calls = _stub_pages(monkeypatch, _full_month_pages())
    monkeypatch.setattr(twse, "latest_published_ym", lambda today=None: "2026-12")
    conn = sqlite3.connect(":memory:")
    cfg = {"twse": {"start": "2016-01", "refresh_months": 1, "workers": 2}}

    n = twse.run(conn, cfg)                                       # 空库：只补最近 6 个月(2026-07~12)
    assert n == 6
    # 窗口外缺月(2016-01~2026-06)不出现在增量计划里（用全新空库断言规划本身）
    fresh = sqlite3.connect(":memory:")
    twse.ensure_table(fresh)
    plan = twse._plan_months(fresh, "2016-01", "2026-12", 1, backfill=False)
    assert plan == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
    assert twse._plan_months(fresh, "2016-01", "2026-12", 1, backfill=True)[0] == "2016-01"  # backfill 仍全量
    fresh.close()


def test_run_reports_failed_month_without_writing(monkeypatch, capsys):
    _stub_pages(monkeypatch, _full_month_pages(), fail=PAGES)
    monkeypatch.setattr(twse, "latest_published_ym", lambda today=None: "2026-01")
    conn = sqlite3.connect(":memory:")
    assert twse.run(conn, {"twse": {"start": "2025-12"}}) == 0
    assert _count(conn) == 0
    out = capsys.readouterr().out
    assert out.count("失败:") == 2 and "失败 2 期" in out          # 含 skill-runner 静默失败标记，会被判 ok=False


def test_collector_imports_only_stdlib_and_kernel():
    """runtime/ 零第三方依赖红线：顶层导入只允许标准库，内核经包内相对导入（from . import db, net, parse）。"""
    tree = ast.parse(Path(twse.__file__).read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods.add(node.module.split(".")[0])
    assert mods and mods <= sys.stdlib_module_names
