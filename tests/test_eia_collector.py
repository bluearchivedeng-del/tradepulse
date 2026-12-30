"""src-eia 采集器单测：请求头鉴权、禁止 URL 拼 Key、无 Key 中性跳过、分页合并、单位守卫、
增量/回填窗口、错误清洗与 STEO 双触发快照幂等（全程不触网：monkeypatch net.fetch）。"""
import ast
import datetime as _dt
import io
import json
import sqlite3
import sys
import urllib.error
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tp import db, eia

CFG = {
    "eia": {
        "weekly_start": "2016-01-01", "weekly_window_weeks": 16,
        "steo_start": "2021-01", "steo_window_months": 36,
        "weekly": [
            {"id": "WCESTUS1", "name": "商业原油库存(剔SPR)", "route": "petroleum/sum/sndw/data/", "unit": "MBBL"},
            {"id": "WPULEUS3", "name": "炼厂开工率", "route": "petroleum/pnp/wiup/data/", "unit": "%"},
        ],
        "steo": [
            {"id": "PAPR_WORLD", "name": "全球液态燃料产量", "unit": "million barrels per day"},
        ],
    }
}
KEY = "eia-unit-test-key-abcdef0123456789"


def _weeks(n, end=(2026, 12, 11)):
    """升序 n 个周五，末位=end。"""
    out, d = [], _dt.date(*end)
    for _ in range(n):
        out.append(d.isoformat())
        d -= _dt.timedelta(days=7)
    return out[::-1]


def _pages():
    wk = _weeks(8)
    return {
        "WCESTUS1": [(p, str(420000 + i * 7), "MBBL") for i, p in enumerate(wk)],
        "WPULEUS3": [(p, "9" + str(i % 10) + ".3", "%") for i, p in enumerate(wk)],
        "PAPR_WORLD": [(f"2026-{m:02d}", "10" + str(m % 10) + ".5", "million barrels per day") for m in range(1, 13)]
        + [("2027-01", "105.25", "million barrels per day")],
    }


def _stub(monkeypatch, pages, *, fail=None):
    """以固定响应替换 net.fetch；按 offset/length 切片模拟服务端分页；返回 (请求记录, 可变失败集)。"""
    calls, bad = [], (fail if fail is not None else set())

    def fake(url, *, headers=None, **_kwargs):
        q = parse_qs(urlsplit(url).query)
        sid = (q.get("facets[series][]") or q.get("facets[seriesId][]"))[0]
        calls.append({
            "url": url, "headers": dict(headers or {}), "sid": sid,
            "offset": int(q.get("offset", ["0"])[0]), "length": int(q.get("length", ["5000"])[0]),
            "start": (q.get("start") or [None])[0],
            "frequency": (q.get("frequency") or [None])[0],
            "sort_col": (q.get("sort[0][column]") or [None])[0],
            "sort_dir": (q.get("sort[0][direction]") or [None])[0],
            "data": (q.get("data[]") or [None])[0],
        })
        if sid in bad:
            body = json.dumps({"error": {"code": "API_KEY_INVALID", "message": f"bad key for {sid}"}}).encode()
            raise urllib.error.HTTPError(
                "https://api.eia.gov/SECRET-PATH-MARKER", 403, "Forbidden", {}, io.BytesIO(body))
        rows = [{"period": p, "value": v, "units": u, "unit": u, "series": sid, "seriesId": sid,
                 "series-description": "x"}
                for p, v, u in pages.get(sid, [])]
        lo, hi = calls[-1]["offset"], calls[-1]["offset"] + calls[-1]["length"]
        return json.dumps({"response": {"total": len(rows), "dateFormat": "x", "data": rows[lo:hi]}})

    monkeypatch.setattr(eia.net, "fetch", fake)
    monkeypatch.setattr(eia.time, "sleep", lambda _s: None)
    return calls


def _conn():
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    return conn


def _set_today(monkeypatch, d):
    monkeypatch.setattr(eia, "_today", lambda: d)


def test_key_travels_only_in_x_api_key_header_and_never_in_url(monkeypatch):
    """鉴权红线：Key 仅出现在 X-Api-Key 请求头；URL 不含 Key 与 api_key 参数；UA 为 Akamai 放行前缀。"""
    monkeypatch.setenv("EIA_API_KEY", KEY)
    _set_today(monkeypatch, _dt.date(2026, 12, 21))
    calls = _stub(monkeypatch, _pages())
    conn = _conn()
    try:
        assert eia.run(conn, CFG) == 8 + 8 + 13
        rows = conn.execute("SELECT series_id, week_end, value, unit FROM eia_weekly ORDER BY week_end").fetchall()
        assert len(rows) == 16 and all(isinstance(r[2], float) for r in rows)       # value 字符串 → float
        assert ("WCESTUS1", "2026-12-11", float(420000 + 7 * 7), "MBBL") in rows
        assert conn.execute("SELECT unit FROM eia_weekly WHERE series_id='WPULEUS3' LIMIT 1").fetchone()[0] == "%"
        steo = conn.execute(
            "SELECT period, value, unit FROM eia_steo WHERE series_id='PAPR_WORLD' ORDER BY period").fetchall()
        assert len(steo) == 13 and steo[-1] == ("2027-01", 105.25, "million barrels per day")
        assert conn.execute("SELECT fetched_at FROM eia_weekly LIMIT 1").fetchone()[0]   # 抓取时间戳已落库
    finally:
        conn.close()
    assert {c["sid"] for c in calls} == {"WCESTUS1", "WPULEUS3", "PAPR_WORLD"}
    for c in calls:
        assert KEY not in c["url"] and "api_key" not in c["url"].lower()
        assert c["url"].startswith("https://api.eia.gov/v2/")
        assert c["headers"]["X-Api-Key"] == KEY
        # net.TP_UA 会被 Akamai 拦为 Access Denied：UA 必须以已知 HTTP 库前缀开头并标注项目
        assert c["headers"]["User-Agent"].startswith("Python-urllib/")
        assert "trade-pulse" in c["headers"]["User-Agent"]
        assert c["headers"]["User-Agent"] != eia.net.TP_UA
        # 默认排序非时间序：必须显式按 period 升序，且须显式请求 value 列
        assert c["sort_col"] == "period" and c["sort_dir"] == "asc" and c["data"] == "value"
    steo_call = next(c for c in calls if c["sid"] == "PAPR_WORLD")
    assert "steo/data/?" in steo_call["url"] and "facets%5BseriesId%5D%5B%5D=PAPR_WORLD" in steo_call["url"]


def test_no_key_skips_neutrally_without_silent_failure_marker(monkeypatch, capsys, load_skill_runner):
    """未配置 Key：打印中性跳过日志返回 0，零 HTTP 请求，且不含 skill-runner 静默失败标记。"""
    monkeypatch.delenv("EIA_API_KEY", raising=False)
    calls = _stub(monkeypatch, _pages())
    conn = _conn()
    try:
        assert eia.run(conn, CFG) == 0
    finally:
        conn.close()
    out = capsys.readouterr().out
    assert calls == [] and "未配置 EIA_API_KEY" in out and "跳过采集" in out
    assert load_skill_runner()._detect_silent_failure(out) is None


def test_pagination_merges_pages_in_period_order(monkeypatch):
    """读 response.total 自动翻页：多页按 period 升序合并，offset 递进且无重复/丢行。"""
    monkeypatch.setenv("EIA_API_KEY", KEY)
    monkeypatch.setattr(eia, "PAGE", 3)
    _set_today(monkeypatch, _dt.date(2026, 12, 21))
    calls = _stub(monkeypatch, _pages())
    conn = _conn()
    try:
        eia.run(conn, CFG)
        offs = [c["offset"] for c in calls if c["sid"] == "WCESTUS1"]
        assert offs == [0, 3, 6]                       # 8 行 → 3+3+2，读到 total 即停
        assert [c["offset"] for c in calls if c["sid"] == "PAPR_WORLD"] == [0, 3, 6, 9, 12]   # 13 行 → 4×3+1
        wk = [r[0] for r in conn.execute(
            "SELECT week_end FROM eia_weekly WHERE series_id='WCESTUS1' ORDER BY week_end")]
        assert wk == _weeks(8)                         # 升序、无重复、无丢行
        assert conn.execute("SELECT COUNT(*) FROM eia_steo").fetchone()[0] == 13
    finally:
        conn.close()


def test_unit_drift_rejects_series_but_keeps_others(monkeypatch):
    """单位口径守卫：预期 MBBL 却返回 KBBL → 该序列拒写并收口抛错；其余序列与 STEO 照常落库。"""
    monkeypatch.setenv("EIA_API_KEY", KEY)
    _set_today(monkeypatch, _dt.date(2026, 12, 21))
    pages = _pages()
    pages["WCESTUS1"] = [(p, v, "KBBL") for p, v, _u in pages["WCESTUS1"]]
    _stub(monkeypatch, pages)
    conn = _conn()
    try:
        with pytest.raises(RuntimeError, match="WCESTUS1.*KBBL.*MBBL"):
            eia.run(conn, CFG)
        assert conn.execute("SELECT COUNT(*) FROM eia_weekly WHERE series_id='WCESTUS1'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM eia_weekly WHERE series_id='WPULEUS3'").fetchone()[0] == 8
        assert conn.execute("SELECT COUNT(*) FROM eia_steo").fetchone()[0] == 13
    finally:
        conn.close()


def test_incremental_window_vs_backfill_start(monkeypatch):
    """增量=最近 16 周/36 个月（start 下界），回填=config 全史起点；STEO 的 start 为 YYYY-MM。"""
    monkeypatch.setenv("EIA_API_KEY", KEY)
    _set_today(monkeypatch, _dt.date(2026, 12, 21))
    calls = _stub(monkeypatch, _pages())
    conn = _conn()
    try:
        eia.run(conn, CFG)
        inc = {c["sid"]: c["start"] for c in calls}
        assert inc["WCESTUS1"] == (_dt.date(2026, 12, 21) - _dt.timedelta(weeks=18)).isoformat() == "2026-08-17"
        assert inc["PAPR_WORLD"] == "2024-01"      # 含当月共 36 个月窗口（含预测期）的首月
        calls.clear()
        eia.run(conn, CFG, backfill=True)
        bf = {c["sid"]: c["start"] for c in calls}
        assert bf["WCESTUS1"] == "2016-01-01" and bf["PAPR_WORLD"] == "2021-01"
        assert conn.execute("SELECT COUNT(*) FROM eia_weekly").fetchone()[0] == 16   # INSERT OR REPLACE 幂等
    finally:
        conn.close()


def test_http_errors_are_sanitized_without_url_or_key(monkeypatch):
    """HTTP 错误只含状态码 + EIA 错误码（不含 URL 路径 / 响应正文 / Key）；非 JSON 403 给出 UA 排查提示。"""
    monkeypatch.setenv("EIA_API_KEY", KEY)
    _set_today(monkeypatch, _dt.date(2026, 12, 21))
    _stub(monkeypatch, _pages(), fail={"WCESTUS1"})
    conn = _conn()
    try:
        with pytest.raises(RuntimeError) as ei:
            eia.run(conn, CFG)
    finally:
        conn.close()
    msg = str(ei.value)
    assert "EIA HTTP 403 API_KEY_INVALID" in msg
    assert "SECRET-PATH-MARKER" not in msg and KEY not in msg and "bad key for" not in msg

    # 边缘风控拦截页（HTML 403）
    err = urllib.error.HTTPError("https://api.eia.gov/SECRET-PATH-MARKER", 403, "Forbidden", {},
                                 io.BytesIO(b"<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD></HTML>"))
    hint = eia._http_error(err, KEY)
    assert "EIA HTTP 403" in hint and "Python-urllib/" in hint
    assert "SECRET-PATH-MARKER" not in hint and KEY not in hint


def test_steo_vintage_dual_trigger_is_idempotent(monkeypatch):
    """STEO 双触发快照：首采基线 → 同月未变不重复 → 容差内(≤1e-4)不触发 → 变更追加 → 同日重跑不重复
    → 下月首采基线 → STEO 拉取异常时不落半份快照。"""
    monkeypatch.setenv("EIA_API_KEY", KEY)
    pages = _pages()
    bad = set()
    _stub(monkeypatch, pages, fail=bad)
    conn = _conn()

    def snaps():
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT snapshot_date FROM eia_steo_vintage ORDER BY snapshot_date")]

    cur = 105.25

    def bump(delta):
        nonlocal cur
        cur += delta
        pages["PAPR_WORLD"][-1] = ("2027-01", f"{cur:.6f}", "million barrels per day")

    try:
        _set_today(monkeypatch, _dt.date(2026, 12, 10))
        eia.run(conn, CFG)
        assert snaps() == ["2026-12-10"]                      # 无任何快照 → 首采基线

        _set_today(monkeypatch, _dt.date(2026, 12, 11))
        eia.run(conn, CFG)
        assert snaps() == ["2026-12-10"]                      # 同月未变 → 不重复写

        bump(5e-5)                                           # Δ=5e-5 ≤ 1e-4：容差内视为未变
        _set_today(monkeypatch, _dt.date(2026, 12, 12))
        eia.run(conn, CFG)
        assert snaps() == ["2026-12-10"]

        bump(0.1)                                            # Δ=0.1 > 1e-4：追加当日快照
        _set_today(monkeypatch, _dt.date(2026, 12, 13))
        eia.run(conn, CFG)
        assert snaps() == ["2026-12-10", "2026-12-13"]
        eia.run(conn, CFG)
        assert snaps() == ["2026-12-10", "2026-12-13"]        # 同日重跑幂等

        bump(0.1)                                            # 同月再变更：再追加
        _set_today(monkeypatch, _dt.date(2026, 12, 14))
        eia.run(conn, CFG)
        assert snaps() == ["2026-12-10", "2026-12-13", "2026-12-14"]

        _set_today(monkeypatch, _dt.date(2027, 1, 5))
        eia.run(conn, CFG)
        assert snaps() == ["2026-12-10", "2026-12-13", "2026-12-14", "2027-01-05"]   # 月首基线

        bump(0.1)
        bad.add("PAPR_WORLD")                                # STEO 拉取异常 → 不落半份快照
        _set_today(monkeypatch, _dt.date(2027, 1, 6))
        with pytest.raises(RuntimeError, match="PAPR_WORLD"):
            eia.run(conn, CFG)
        assert snaps() == ["2026-12-10", "2026-12-13", "2026-12-14", "2027-01-05"]
        # 2027-01-05 基线快照保留变更前的完整读数（修订考古依据）：105.25 + 5e-5 + 0.1 + 0.1
        v = conn.execute("SELECT value FROM eia_steo_vintage "
                         "WHERE snapshot_date='2027-01-05' AND series_id='PAPR_WORLD' AND period='2027-01'").fetchone()
        assert v is not None and v[0] == pytest.approx(105.45005)
        v0 = conn.execute("SELECT value FROM eia_steo_vintage "
                          "WHERE snapshot_date='2026-12-10' AND series_id='PAPR_WORLD' AND period='2027-01'").fetchone()
        assert v0[0] == pytest.approx(105.25)                 # 首份基线未被后续写入改写（不可回补）
    finally:
        conn.close()


def test_config_eia_is_pure_physical_with_country_steo_drivers(runtime_root):
    """runtime/config.json 的 eia 配置为纯物理全球宏观口径：周报仅留 6 条全球原油锚，STEO 20 序列覆盖全球总账与两大阵营/核心国别。"""
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    assert "paj" not in cfg and "oilcurve" not in cfg
    wk_ids = [e["id"] for e in cfg["eia"]["weekly"]]
    st_ids = [e["id"] for e in cfg["eia"]["steo"]]
    assert set(wk_ids) == {"WCESTUS1", "WCSSTUS1", "WCRRIUS2", "WCRFPUS2", "WCRIMUS2", "WCREXUS2"}
    assert not ({
        "RWTC", "RBRTE", "EER_EPMRU_PF4_RGC_DPG", "EER_EPD2DXL0_PF4_RGC_DPG",
        "W_EPC0_SAX_YCUOK_MBBL", "WGTSTUS1", "WDISTUS1", "WPULEUS3", "WGFUPUS2", "WDIUPUS2",
    } & set(wk_ids))
    assert len(st_ids) == 20
    assert cfg["eia"]["steo_start"] == "2018-01"
    assert cfg["eia"]["steo_window_months"] >= 108
    assert {
        "PAPR_WORLD", "PATC_WORLD", "PASC_OECD_T3",
        "PAPR_OPEC", "COPR_OPEC", "COPS_OPEC", "COPR_SA", "COPR_IR",
        "PAPR_NONOPEC", "PAPR_US", "PAPR_RS", "PAPR_CA", "PAPR_BR", "PAPR_GY",
        "PATC_OECD", "PATC_NON_OECD", "PATC_US", "PATC_OECD_EUROPE", "PATC_CH", "PATC_IN",
    } == set(st_ids)


def test_collector_imports_only_stdlib_and_kernel():
    """runtime/ 零第三方依赖红线：顶层导入只允许标准库，内核经包内相对导入（from . import db, net）。"""
    tree = ast.parse(Path(eia.__file__).read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods.add(node.module.split(".")[0])
    assert mods and mods <= sys.stdlib_module_names
