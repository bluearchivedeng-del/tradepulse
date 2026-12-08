"""P0 审计缺陷与数据口径回归单测（对应 docs/FULL_AUDIT_20261207.md §三）。"""
import json
from pathlib import Path
import re
import sqlite3
import sys

import pytest

from src.tools import run_one

_COMPOSE = Path(__file__).resolve().parents[1] / "compose.yaml"


@pytest.fixture(autouse=True)
def _ensure_console_path(patient_root):
    console_dir = str(patient_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)


def test_monthly_yoy_prefers_exact_same_month_over_13_months_ago():
    """P0-1: 连续月度序列同比须精确匹配去年同月（12 个月前），仅在同月缺失时回退 ±1 月。"""
    from tp import indicators

    # 连续月度序列：2025-08 = 100（13 个月前）、2025-09 = 200（去年同月）、2026-09 = 250
    rows = [
        ("2025-07", 90.0),
        ("2025-08", 100.0),
        ("2025-09", 200.0),
        ("2025-10", 300.0),
        ("2026-08", 210.0),
        ("2026-09", 250.0),
    ]
    st = indicators.stats(rows, window=3, seasonal=True)
    # 精确同月：(250 - 200) / 200 = +25.0%（旧缺陷会错取 2025-08 算出 +150.0%）
    assert st["yoy"] == pytest.approx(25.0)

    # 同月缺失时回退 ±1 月（此处回退 2025-08 = 100 → +150.0%）
    rows_gap = [r for r in rows if r[0] != "2025-09"]
    st_gap = indicators.stats(rows_gap, window=3, seasonal=True)
    assert st_gap["yoy"] == pytest.approx(150.0)


def test_fig_passes_ma_window_to_main_and_zoom_charts(tmp_path, monkeypatch):
    """P0-2: console_ui._fig 主图与近窗放大图须一致透传 ma_window。"""
    import console_ui as ui

    calls = []

    def fake_line_chart(series, title, out_path, ma_window=7, unit=""):
        calls.append((Path(out_path).name, ma_window))
        return Path(out_path)

    monkeypatch.setattr(ui, "CHARTS", tmp_path)
    monkeypatch.setattr(ui.charts, "line_chart", fake_line_chart)
    rows = [("2026-01", 10.0), ("2026-02", 20.0), ("2026-03", 30.0)]
    ui._fig(rows, "TradeNow · 测试", "tn_test.svg", "note",
            zoom_cutoff="2026-02", zoom_label="6月", ma_window=3)
    assert calls == [("tn_test.svg", 3), ("tn_test_zoom.svg", 3)]


def test_summary_excludes_html_fig_and_internal_dev():
    """P0-3: summary.json 异常条目仅保留结构化字段，不得泄漏 <figure> HTML 或内部排序键 dev。"""
    import console_ui as ui
    import summary

    anoms = []
    st = {"latest_date": "2026-09", "latest_value": 100.0, "mean7": 95.0,
          "pct": 98.0, "yoy": 25.0, "status": "🔴 极端", "n_obs": 48}
    ui._reg(anoms, "国家信号·贸易量", "TradeNow · 测试", st,
            "<figure><img src='charts/x.svg'></figure>", pri=0)

    payload = summary.build_summary(
        as_of={"tradenow": "2026-09"},
        tn_anoms=anoms,
        cp_anoms=[],
        eastasia_ok=True,
    )
    item = payload["anomalies"]["tradenow"][0]
    assert set(item.keys()) == {"cat", "title", "pri", "st"}
    assert "fig" not in item and "dev" not in item
    assert "<figure>" not in json.dumps(payload, ensure_ascii=False)
    assert item["st"]["yoy"] == 25.0


def test_eastasia_verify_cell_uniform_and_no_entity_truncation():
    """P0-4: 东亚验证徽章统一支持 needs_review，且未知/转义值安全回退不截断实体。"""
    from sections.eastasia.common import _verify_cell

    assert _verify_cell("verified") == "✓"
    assert _verify_cell("semis_only") == "△"
    assert _verify_cell("none") == "·"
    assert _verify_cell("corrected") == "✓*"
    assert _verify_cell("mismatch") == "<b>✗</b>"
    assert _verify_cell("needs_review") == "<b>✗</b>"
    assert _verify_cell("unreachable") == "<span class='note'>—</span>"
    assert _verify_cell(None) == "<span class='note'>—</span>"
    assert _verify_cell("&lt;script&gt;alert(1)&lt;/script&gt;") == "<span class='note'>—</span>"


def test_freshness_clock_escapes_external_dates():
    """P0-6: §九 生成时钟外部表日期列必须经 _esc 转义。"""
    from datetime import date
    from sections.signals import _render_freshness_clock
    from tp import db

    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    conn.execute(
        "INSERT INTO freight_daily(index_id, date, value) VALUES ('BDI', '<b>x</b>', 1000)"
    )
    conn.commit()
    try:
        html_out = "".join(_render_freshness_clock(
            conn.cursor(), date(2026, 12, 7),
            None, None, None, None, None, [], [],
        ))
    finally:
        conn.close()
    assert "<b>x</b>" not in html_out
    assert "&lt;b&gt;x&lt;/b&gt;" in html_out


def test_freshness_clock_newswatch_weekend_grace():
    """§九 Google News 滞后阈值对齐哨兵 4 天窗口：跨周末(≤4 天)显 ⏳，超 4 天才转 ⚠️。"""
    from datetime import date
    from sections.signals import _render_freshness_clock
    from tp import db

    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    conn.execute(
        "INSERT INTO news_event(eventid, published, title) VALUES ('e1', '2026-12-04T11:19', 'T')"
    )
    conn.commit()
    try:
        out_4d = "".join(_render_freshness_clock(
            conn.cursor(), date(2026, 12, 8),
            None, None, None, None, None, [], [],
        ))
        out_5d = "".join(_render_freshness_clock(
            conn.cursor(), date(2026, 12, 9),
            None, None, None, None, None, [], [],
        ))
    finally:
        conn.close()
    assert (
        "Google News · 政策哨兵</td><td class='note'>日度(受限网络需代理)</td>"
        "<td class='note'>2026-12-04</td><td>⏳ 周末/新闻稀疏</td>"
    ) in out_4d
    assert (
        "Google News · 政策哨兵</td><td class='note'>日度(受限网络需代理)</td>"
        "<td class='note'>2026-12-04</td><td>⚠️ 滞后(查采集)</td>"
    ) in out_5d


def test_dual_line_chart_dodge_keeps_circle_on_polyline_endpoint(tmp_path):
    """P0-7: 双折线图避让标注仅移动文字，不得将末端圆点拉离折线。"""
    from tp import charts

    sa = [("2026-01-01", 50.0), ("2026-02-01", 60.0)]
    sb = [("2026-01-01", 40.0), ("2026-02-01", 59.8)]  # 末端非常接近，触发 <13px 避让
    out = tmp_path / "dual.svg"
    charts.dual_line_chart(sa, sb, ("A", "B"), "标题", "注", out, unit="¢")
    svg = out.read_text(encoding="utf-8")

    polylines = re.findall(r'<polyline points="([^"]+)"', svg)
    assert len(polylines) == 2
    end_ys = [float(pl.split()[-1].split(",")[1]) for pl in polylines]

    # 排除图例圆点（r="4"），取末端数据点圆点（r="3"）
    circles = [float(y) for y in re.findall(r'<circle cx="[^"]+" cy="([^"]+)" r="3"', svg)]
    assert len(circles) == 2
    assert circles == pytest.approx(end_ys, abs=0.15)

    # 末端两段加粗标注文字已成功拉开 >= 13px，且与右轴刻度文字保持 >= 10px 间距
    label_pat = r'<text x="[^"]+" y="([^"]+)" font-size="11" fill="[^"]+" font-weight="bold">'
    tick_pat = r'<text x="666" y="([^"]+)" font-size="10" fill="#6b7280">'
    label_ys = [float(y) for y in re.findall(label_pat, svg)]
    tick_ys = [float(y) for y in re.findall(tick_pat, svg)]
    assert len(label_ys) == 2 and len(tick_ys) == 4
    assert abs(label_ys[0] - label_ys[1]) >= 13.0
    for ly in label_ys:
        for ty in tick_ys:
            assert abs(ly - ty) >= 10.0, f"末端标签 y={ly} 与右轴刻度 y={ty} 重叠"


def test_dual_line_chart_dodges_right_axis_tick_labels(tmp_path):
    """复现 ukr_bond_full.svg(53.0 紧贴刻度 57)场景：末端标注须避让右轴刻度文字。"""
    from tp import charts

    sa = [("2024-09-06", 86.0), ("2026-12-04", 66.2)]
    sb = [("2024-09-06", 43.0), ("2026-12-04", 53.0)]
    out = tmp_path / "ukr.svg"
    charts.dual_line_chart(sa, sb, ("2029", "2035"), "标题", "注", out, unit="¢")
    svg = out.read_text(encoding="utf-8")

    label_pat = r'<text x="[^"]+" y="([^"]+)" font-size="11" fill="[^"]+" font-weight="bold">'
    tick_pat = r'<text x="666" y="([^"]+)" font-size="10" fill="#6b7280">'
    label_ys = [float(y) for y in re.findall(label_pat, svg)]
    tick_ys = [float(y) for y in re.findall(tick_pat, svg)]
    assert len(label_ys) == 2 and len(tick_ys) == 4
    assert abs(label_ys[0] - label_ys[1]) >= 13.0
    for ly in label_ys:
        for ty in tick_ys:
            assert abs(ly - ty) >= 10.0, f"末端标签 y={ly} 与右轴刻度 y={ty} 重叠"


def test_kcs_blocks_final_failure_log_no_false_retry_and_keeps_marker(monkeypatch, capsys):
    """P0-8: koreakcs 末次失败不再误报冷却重试 3/2，且保留 失败( 供静默失败检测识别。"""
    from tp import koreakcs

    monkeypatch.setattr(koreakcs.time, "sleep", lambda _s: None)
    monkeypatch.setattr(koreakcs, "_opener", lambda: object())

    def always_fail(_op, _chunk):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="连续 3 次失败"):
        koreakcs._blocks(object(), ["2026-10"], always_fail, "HS0")

    out = capsys.readouterr().out
    assert "重试 1/2" in out
    assert "重试 2/2" in out
    assert "重试 3/2" not in out
    assert "已达最大重试次数(3)" in out
    assert run_one.detect_silent_failure(out, include_zero_write=False) is not None


def test_p0_config_wasde_2027_and_krzh_dict_integrity(patient_root):
    """P0-9: config 含 2027 WASDE 日历；krzh 覆盖全部 HS4（含 7408）、854460 非光缆且 45100/45200 互斥。"""
    from tp import koreakcs, krzh

    cfg = json.loads((patient_root / "config.json").read_text(encoding="utf-8"))
    wasde_2027 = [d for d in cfg["wasde_release_dates"] if d.startswith("2027-")]
    assert len(wasde_2027) == 12

    hs4s = {h[:4] for h in koreakcs.HS6}
    assert hs4s <= set(krzh.HS_CN), f"缺失 HS4: {sorted(hs4s - set(krzh.HS_CN))}"
    assert krzh.HS_CN["7408"] == "铜丝/铜线(HS4)"
    assert krzh.HS_CN["854470"] == "光缆"
    assert krzh.HS_CN["854460"] != "光缆" and "1000V" in krzh.HS_CN["854460"]

    s_45100 = set(krzh.X_SI2HS["45100"])
    s_45200 = set(krzh.X_SI2HS["45200"])
    assert s_45100 and all(h.startswith("8703") for h in s_45100)
    assert s_45200 and all(h.startswith("8704") for h in s_45200)
    assert s_45100.isdisjoint(s_45200)


@pytest.mark.skipif(not _COMPOSE.exists(), reason="容器内未挂载 compose.yaml")
def test_verifier_service_enforces_network_none():
    """P0-5: compose.yaml verifier 容器须在编排层强制 network_mode: none。"""
    text = _COMPOSE.read_text(encoding="utf-8")
    m = re.search(r"(?ms)^  verifier:\n(.*?)(?:^\S|\Z)", text)
    assert m is not None
    assert re.search(r"(?m)^    network_mode:\s*none\s*$", m.group(1)) is not None
