"""§九 全球能源供需与库存时钟(EIA)控制台回归。

覆盖:可用天数/周度变化物理口径、5 年同周分位与告警格、STEO 修订考古(单快照待命→跨月比对)、
空库紧凑提示且零产图、≥52 周产图与页面 1:1 引用(零孤儿/零缺失 SVG)、§九 故障隔离、
库内投毒日期行被丢弃、summary["energy"] 纯数值、发布状态时钟 EIA 两行口径、变更日志与 CSV 导出。
"""
import json
import re
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _ensure_console_path(runtime_root):
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)


@pytest.fixture
def energy_console(runtime_root, load_reality_console):
    return load_reality_console("rc_energy_mod")


def _build(rc, runtime_root, tmp_path, conn):
    rc.ROOT = tmp_path
    rc.CHARTS = tmp_path / "charts"
    rc.DATA = tmp_path / "data"
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    rc.build(conn, cfg)
    return rc, (tmp_path / "index.html").read_text(encoding="utf-8")


def _fridays(end, n):
    """升序 n 个周五,末位=end 所在周的周五。"""
    f = end - timedelta((end.weekday() - 4) % 7)
    return [(f - timedelta(weeks=k)).isoformat() for k in range(n - 1, -1, -1)]


def _ins_weekly(cur, sid, pairs, unit="MBBL"):
    for d, v in pairs:
        cur.execute(
            "INSERT OR REPLACE INTO eia_weekly(series_id, week_end, value, unit, fetched_at) "
            "VALUES (?,?,?,?,?)", (sid, d, v, unit, "2026-12-23T00:00:00Z"))


def _seed_seasonal(cur, sid, end, cur_value, hist_lo, *, weeks=60):
    """今年 weeks 个周五(末位=end、末值=cur_value,其余低于末值) + 过去 5 个完整日历年同周(±1 周)各 3 点。"""
    ed = date.fromisoformat(end)
    cw = ed.isocalendar()[1]
    hist = []
    for y in range(ed.year - 5, ed.year):
        for wk in (cw - 1, cw, cw + 1):
            hist.append((date.fromisocalendar(y, wk, 5).isoformat(), hist_lo + (wk - cw) * 10 + (y % 3)))
    pts = [(d, cur_value - 1000.0) for d in _fridays(ed, weeks)]
    pts[-1] = (end, cur_value)
    _ins_weekly(cur, sid, sorted(hist + pts))


def _snaps():
    """相对今年的两份跨月快照日(11 月 / 12 月),避免测试随日历翻年失效。"""
    y = date.today().year
    return f"{y}-11-10", f"{y}-12-09"


def _seed_steo(cur, snaps, *, prod_by_snap, cons_by_snap, year=None):
    """按快照写入 12 个月(global production/consumption);eia_steo 镜像最新快照。"""
    y = year or date.today().year
    for snap in snaps:
        for m in range(1, 13):
            p = f"{y}-{m:02d}"
            cur.execute("INSERT OR REPLACE INTO eia_steo_vintage VALUES (?,?,?,?,?)",
                        (snap, "PAPR_WORLD", p, prod_by_snap[snap], "million barrels per day"))
            cur.execute("INSERT OR REPLACE INTO eia_steo_vintage VALUES (?,?,?,?,?)",
                        (snap, "PATC_WORLD", p, cons_by_snap[snap], "million barrels per day"))
    latest = snaps[-1]
    for m in range(1, 13):
        p = f"{y}-{m:02d}"
        cur.execute("INSERT OR REPLACE INTO eia_steo VALUES (?,?,?,?)",
                    ("PAPR_WORLD", p, prod_by_snap[latest], "million barrels per day"))
        cur.execute("INSERT OR REPLACE INTO eia_steo VALUES (?,?,?,?)",
                    ("PATC_WORLD", p, cons_by_snap[latest], "million barrels per day"))


def _seed_full_energy(cur, end="2026-12-11"):
    """纯原油/成品油周报序列 + STEO 两份跨月快照(本期供需差较上期收紧 0.4 → ⚠️ 缺口收紧)。"""
    _seed_seasonal(cur, "WCESTUS1", end, 420000.0, 500000.0)       # 低于 5 年同周全部历史 → 0% 红格
    _seed_seasonal(cur, "WDISTUS1", end, 113340.0, 150000.0)       # 0% 红格
    _seed_seasonal(cur, "WGTSTUS1", end, 226000.0, 150000.0)       # 100% 浅绿
    _seed_seasonal(cur, "W_EPC0_SAX_YCUOK_MBBL", end, 23600.0, 100000.0)
    fr = _fridays(date.fromisoformat(end), 60)
    _ins_weekly(cur, "WCRRIUS2", [(d, 16000.0) for d in fr])      # 原油可用天数 = 420000/16000 = 26.25
    _ins_weekly(cur, "WGFUPUS2", [(d, 8000.0) for d in fr])       # 汽油 226000/8000 = 28.25
    _ins_weekly(cur, "WDIUPUS2", [(d, 4000.0) for d in fr])       # 馏分油 113340/4000 = 28.335
    _ins_weekly(cur, "WPULEUS3", [(d, 90.0 + i * 0.1) for i, d in enumerate(fr)], unit="%")
    _ins_weekly(cur, "WCRFPUS2", [(d, 13000.0 + i * 10) for i, d in enumerate(fr)])
    _ins_weekly(cur, "WCREXUS2", [(d, 4000.0) for d in fr])
    s0, s1 = _snaps()
    _seed_steo(cur, [s0, s1], prod_by_snap={s0: 102.0, s1: 102.0},
               cons_by_snap={s0: 103.0, s1: 103.4})


# ---- 物理口径单元测试 ----

def test_days_of_supply_and_weekly_delta_physical_math():
    from sections import energy

    fr = _fridays(date(2026, 12, 11), 6)
    stock = list(zip(fr, [400000.0, 405000.0, 410000.0, 415000.0, 420000.0, 421234.0]))
    flow = list(zip(fr, [15000.0, 16000.0, 17000.0, 18000.0, 17000.0, 16500.0]))
    wk, days = energy.days_of_supply(stock, flow)
    assert wk == "2026-12-11"
    assert days == pytest.approx(421234 / ((17000 + 18000 + 17000 + 16500) / 4))  # 千桶 ÷ 千桶/日 = 天
    cd = date(2026, 12, 11)
    assert energy._delta(stock, cd, 7) == 1234          # 本周 Δ = 421234 − 420000
    assert energy._delta(stock, cd, 28) == 16234        # 近 4 周累计 = 421234 − 405000
    # 缺周(上游漏发一周):按日期回看而非下标,基期缺失时不出数而不是错位相减
    gapped = stock[:4] + stock[5:]
    assert energy._delta(gapped, cd, 7) is None
    assert energy.days_of_supply(stock, []) == (None, None)
    assert energy.days_of_supply([], flow) == (None, None)


def test_seasonal_percentile_uses_same_week_of_prior_five_full_years():
    """年中情形:ISO 年 = 日历年,历史池 = 前 5 个 ISO 年 × 同周 ±1。"""
    from sections import energy
    from tp import db

    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    _seed_seasonal(cur, "WCESTUS1", "2026-12-11", 420000.0, 500000.0)
    s = energy._load_weekly(cur)["WCESTUS1"]
    assert len(energy.same_week_history(s, "2026-12-11")) == 15   # 5 年 × 同周 ±1
    assert all(d[:4] < "2026" for d, _v in s if _v >= 500000.0)     # 历史池只含完整日历年
    assert energy.seasonal_pct(s, "2026-12-11") == 0.0              # 低于 5 年同周全部历史
    assert energy._lit(0.0) == "red" and energy._lit(35.0) == "org"
    assert energy._lit(36.0) is None and energy._lit(79.9) is None and energy._lit(80.0) == "grn"
    assert energy.seasonal_pct(s, "2025-12-12") is not None         # 去年同周亦可出数
    # 历史样本不足 min_n 时不出数(避免两三个点冒充季节分位)
    short = [(d, v) for d, v in s if d >= "2025-01-01"]
    assert energy.seasonal_pct(short, "2026-12-11") is None
    conn.close()


def test_yoy4_compares_four_week_means_year_apart():
    from sections import energy

    fr = _fridays(date(2026, 12, 11), 120)
    vals = [100.0] * 68 + [110.0] * 52                    # 52 周前截止的 4 周均 100 → 今年 110 = +10%
    assert energy._yoy4(list(zip(fr, vals)), fr[-1]) == pytest.approx(10.0)
    assert energy._yoy4(list(zip(fr[:5], vals[:5])), fr[4]) is None  # 不足一年 → 不出数


# ---- 整页集成 ----

def test_energy_section_charts_summary_and_steo_archaeology(tmp_path, runtime_root, energy_console):
    """≥52 周:三张季节带图生成且与页面引用 1:1;分位告警格着色;summary.energy 纯数值;
    STEO 两份跨月快照 → 修订考古给出「缺口收紧」。"""
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_full_energy(conn.cursor())
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "九、全球能源供需与库存时钟" in sec
    assert "<a href='#energy'>九、能源库存</a>" in html_out and "<a href='#s10'>十、发布状态</a>" in html_out
    # 零孤儿 / 零缺失:磁盘上的 eia_*.svg 与页面引用完全一致（已移除北美天然气）
    have = sorted(p.name for p in (tmp_path / "charts").glob("eia_*.svg"))
    refs = sorted({p.rsplit("/", 1)[1] for p in re.findall(r"charts/eia_[A-Za-z0-9_.-]*\.svg", html_out)})
    assert have == refs == ["eia_crude_5y.svg", "eia_distillate_5y.svg"]
    for name in have:
        svg = (tmp_path / "charts" / name).read_text(encoding="utf-8")
        assert svg.startswith("<svg") and "<script" not in svg and "onload=" not in svg
    assert "4.20亿桶" in (tmp_path / "charts" / "eia_crude_5y.svg").read_text(encoding="utf-8")
    # 分位告警:原油/馏分油 0% 红格,汽油 100% 浅绿格
    assert "s6-cell-red" in sec and "s6-cell-grn" in sec and "s6-ptg-grn" in sec
    assert "🔴 极低·紧平衡" in sec and "🟢 宽松" in sec
    assert "分位 0%" in sec and "分位 100%" in sec
    assert "26.2" in sec                                   # 420000 ÷ 16000 = 26.25 天(可用天数现算不落库)
    assert "+100 万桶" in sec                               # 本周 Δ = 420000 − 419000 千桶 = 100 万桶
    # STEO 平衡表与修订考古:年度隐含供需差 -1.40,较上期(-1.00)收紧 -0.40
    assert "隐含供需差(产−需)" in sec
    s0, s1 = _snaps()
    assert "⚠️ 缺口收紧" in sec and s0 in sec and s1 in sec
    assert "-1.40" in sec and "-0.40" in sec and "+0.40" in sec
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["sections_status"]["energy_rendered"] is True
    en = summary["energy"]
    assert set(en) >= {"weekly_as_of", "crude_ex_spr_days", "crude_pct_5y", "distillate_pct_5y",
                       "refinery_util_pct", "steo_latest_snapshot", "steo_global_balance_mmbd"}
    assert "natgas_pct_5y" not in en
    assert en["weekly_as_of"] == "2026-12-11" and en["steo_latest_snapshot"] == _snaps()[1]
    assert en["crude_ex_spr_days"] == pytest.approx(26.25)
    assert en["crude_pct_5y"] == 0.0 and en["distillate_pct_5y"] == 0.0
    assert en["steo_global_balance_mmbd"]["2026 年"] == pytest.approx(-1.4)
    assert "<" not in json.dumps(en, ensure_ascii=False)    # summary 零 HTML


@pytest.mark.parametrize("cons_now,flag", [(103.4, "⚠️ 缺口收紧"), (101.0, "⚠️ 过剩扩大"), (103.0, "基本持平")])
def test_steo_archaeology_flags_balance_revision(tmp_path, runtime_root, energy_console, cons_now, flag):
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    s0, s1 = _snaps()
    _seed_steo(conn.cursor(), [s0, s1], prod_by_snap={s0: 102.0, s1: 102.0},
               cons_by_snap={s0: 103.0, s1: cons_now})
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert flag in sec
    assert not list((tmp_path / "charts").glob("eia_*.svg"))     # 仅 STEO:无周报不产图


def test_steo_single_snapshot_shows_standby_note(tmp_path, runtime_root, energy_console):
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _s0, s1 = _snaps()
    _seed_steo(conn.cursor(), [s1], prod_by_snap={s1: 102.0}, cons_by_snap={s1: 103.0})
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "月度修订幅度表:待命" in sec and f"现有快照 1 份({s1}→{s1})" in sec
    assert "缺口收紧" not in sec and "过剩扩大" not in sec
    assert "<table>" in sec                               # 平衡表仍照常出数


def test_energy_empty_db_renders_compact_hint_without_charts(tmp_path, runtime_root, energy_console):
    """核心能源表全空（即使 §八/§七 表有数据）:仅标题 + 紧凑待采集提示,不产任何 SVG,summary 标记未渲染且无 energy 块。"""
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    # 故意放入 §八/§七 行，确认不会绕过核心能源空库早退守卫
    conn.execute("INSERT INTO tw_item VALUES ('2026-11','X','Diesel Fuel',8.2e8)")
    conn.execute("INSERT INTO bond_daily VALUES ('UKRBOND_2029D','2026-12-18',66.0,NULL)")
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "⏳ EIA 原油周报与 STEO 尚未采集" in sec
    assert "<table" not in sec and "<img" not in sec and "<figure" not in sec
    assert not list((tmp_path / "charts").glob("eia_*.svg"))
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["sections_status"]["energy_rendered"] is False and "energy" not in summary


def test_energy_under_52_weeks_renders_tables_but_no_charts(tmp_path, runtime_root, energy_console):
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    fr = _fridays(date(2026, 12, 11), 30)
    _ins_weekly(conn.cursor(), "WCESTUS1", [(d, 420000.0) for d in fr])
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "4.20" in sec and "数据不足 52 周,未绘图" in sec
    assert not list((tmp_path / "charts").glob("eia_*.svg")) and "charts/eia_" not in html_out


def test_energy_failure_is_isolated_and_leaves_no_orphan_svg(tmp_path, monkeypatch, runtime_root, energy_console):
    """§九 渲染异常只降级为提示;上一轮遗留的 eia_*.svg 一并清除,其余节区与 CSP 头不受影响。"""
    db, rc = energy_console
    (tmp_path / "charts").mkdir(parents=True)
    stale = tmp_path / "charts" / "eia_crude_5y.svg"
    stale.write_text("<svg>stale</svg>", encoding="utf-8")
    (tmp_path / "charts" / "ea_kr_1.svg").write_text("<svg>keep</svg>", encoding="utf-8")

    def boom(conn, cfg, charts_dir=None):
        raise ValueError("上游改版")

    monkeypatch.setattr(rc, "_render_energy", boom)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    assert "Content-Security-Policy" in html_out
    assert "能源板块本次渲染失败(ValueError)" in html_out
    assert "十、生成时钟与数据源发布状态" in html_out
    assert not list((tmp_path / "charts").glob("eia_*.svg"))
    assert (tmp_path / "charts" / "ea_kr_1.svg").exists()     # 只清本节图表
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["sections_status"]["energy_rendered"] is False


def test_energy_poisoned_date_rows_are_dropped_not_rendered(tmp_path, runtime_root, energy_console):
    """库内日期/单位列被投毒:非法日期行直接丢弃(既不解析也不上屏),合法数据照常渲染。"""
    db, rc = energy_console
    payload = "'><script>alert(1)</script><img src=x onerror=fetch('/.env')>"
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_full_energy(conn.cursor())
    cur = conn.cursor()
    cur.execute("INSERT OR REPLACE INTO eia_weekly(series_id, week_end, value, unit) VALUES (?,?,?,?)",
                ("WCESTUS1", f"2026-12-11{payload}", 1.0, f"<b>{payload}</b>"))
    cur.execute("INSERT OR REPLACE INTO eia_weekly(series_id, week_end, value, unit) VALUES (?,?,?,?)",
                ("WCESTUS1", "2026-12-1", 2.0, "MBBL"))
    cur.execute("INSERT OR REPLACE INTO eia_steo_vintage VALUES (?,?,?,?,?)",
                (f"2099-01-01{payload}", "PAPR_WORLD", "2099-01", 1.0, payload))
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    for raw in ("<script>alert(1)</script>", "<img src=x onerror=", "\"' onmouseover"):
        assert raw not in html_out, raw
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    for probe in ("alert(1)", "onerror", "/.env", "2099"):  # 本节连转义形态的载荷都不得出现(投毒行被丢弃)
        assert probe not in sec, probe
    assert "4.20" in sec and "能源板块本次渲染失败" not in sec
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["energy"]["weekly_as_of"] == "2026-12-11"
    assert "2099" not in json.dumps(summary["energy"])


# ---- 发布状态时钟 / 变更日志 / CSV ----

def test_freshness_clock_eia_weekly_and_steo_status_rules():
    from sections.signals import _render_freshness_clock
    from tp import db

    def _render(today, week_end, snapshot, dates):
        conn = sqlite3.connect(":memory:")
        conn.executescript(db.SCHEMA)
        if week_end:
            conn.execute("INSERT INTO eia_weekly VALUES ('WCESTUS1', ?, 1.0, 'MBBL', NULL)", (week_end,))
        if snapshot:
            conn.execute("INSERT INTO eia_steo_vintage VALUES (?, 'PAPR_WORLD', '2026-12', 1.0, 'x')", (snapshot,))
        conn.commit()
        try:
            return "".join(_render_freshness_clock(
                conn.cursor(), today, None, None, None, None, None, [], [],
                cfg={"steo_release_dates": dates}))
        finally:
            conn.close()

    cfg_dates = ["2026-11-10", "2026-12-08", "2027-01-12"]
    # 周报:数据周五截止,石油周三/天然气周四 10:30 ET 发布 → 周五+6 天 ≤ 今日 才算应到
    mon = date(2026, 12, 14)      # 周一:应到周 = 12-04
    thu = date(2026, 12, 17)      # 周四:应到周 = 12-11
    fri = date(2026, 12, 11)      # 周五:STEO 12-08 发布 → 12-09 可见,仍在 0-2 天窗
    dec1 = date(2026, 12, 1)      # 本月 STEO 尚未发布

    def rows(h):
        return {m.group(1): (m.group(2), m.group(3)) for m in re.finditer(
            r"<td>(EIA [^<]+)</td><td class='note'>[^<]*</td><td class='note'>([^<]*)</td><td>([^<]*)</td>", h)}

    WK, ST = "EIA · 石油周报 WPSR", "EIA · 短期能源展望 STEO(月度)"
    r = rows(_render(mon, "2026-12-04", "2026-12-09", cfg_dates))
    assert r[WK] == ("2026-12-04", "✅ 已更新")
    assert r[ST] == ("2026-12-09", "✅ 已更新")
    r = rows(_render(mon, "2026-11-27", "2026-11-11", cfg_dates))
    assert r[WK][1].startswith("⏳") and r[WK][0] == "2026-11-27"
    assert r[ST][1] == "⚠️ 滞后(查采集)"                      # 12-08 发布已过 0-2 天窗仍未落新快照
    r = rows(_render(thu, "2026-12-11", None, cfg_dates))
    assert r[WK][1] == "✅ 已更新"                              # 12-11 周四周四已可见
    assert r[ST][1] == "⚠️ 无数据"                             # 过窗仍无任何快照
    r = rows(_render(fri, "2026-12-04", None, cfg_dates))
    assert r[WK][1] == "✅ 已更新"                              # 周五晨跑:天然气周四发布,应到周仍为 12-04
    assert r[ST][1] == "⏳ STEO 发布窗,待采集"                  # 12-09 可见,0-2 天窗内
    r = rows(_render(mon, "2026-11-20", None, cfg_dates))
    assert r[WK][1] == "⚠️ 滞后(查采集)"
    assert r[ST][1] == "⚠️ 无数据"
    r = rows(_render(dec1, None, None, ["2026-12-08"]))
    assert r[WK][1] == "⚠️ 无数据"
    assert r[ST][1] == "⏳ 待发布"                             # 尚无到期发布:不误报
    assert "<h2 id='s10'>十、生成时钟与数据源发布状态</h2>" in _render(mon, None, None, None)


def test_changelog_registers_eia_watch_specs_with_facts(tmp_path, runtime_root):
    import changelog
    from tp import db

    for key, table, dcol, where, tier, sec, anchor, label in changelog._WATCH_SPECS:
        assert anchor in changelog._ALLOWED_ANCHORS, key
    specs = {s[0]: s for s in changelog._WATCH_SPECS}
    assert specs["eia_weekly"][1:4] == ("eia_weekly", "week_end", "") and specs["eia_weekly"][6] == "energy"
    assert specs["eia_steo"][1:3] == ("eia_steo_vintage", "snapshot_date") and specs["eia_steo"][4] == "monthly"
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    conn.execute("INSERT INTO eia_weekly VALUES ('WCESTUS1', '2026-12-11', 422481.0, 'MBBL', NULL)")
    conn.execute("INSERT INTO eia_steo_vintage VALUES ('2026-12-09', 'PAPR_WORLD', '2026-01', 102.0, 'u')")
    conn.execute("INSERT INTO eia_steo_vintage VALUES ('2026-12-09', 'PATC_WORLD', '2026-01', 103.5, 'u')")
    try:
        cur = conn.cursor()
        assert changelog._fact_detail(cur, "eia_weekly", "2026-12-11", "2026-12-04", 11, 10) == \
            "至 2026-12-11（美国商业原油库存 4.22 亿桶）"
        assert changelog._fact_detail(cur, "eia_steo", "2026-12-09", "", 2, 0) == \
            "快照 2026-12-09（2026 年隐含供需差 -1.50 百万桶/日）"
    finally:
        conn.close()


def test_csv_exports_include_eia_tables_without_fetch_stamp(tmp_path, monkeypatch):
    import console_ui as ui

    from tp import db

    monkeypatch.setattr(ui, "DATA", tmp_path)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    conn.execute("INSERT INTO eia_weekly VALUES ('WCESTUS1', '2026-12-11', 1.5, 'MBBL', '2026-12-23T00:00:00Z')")
    conn.execute("INSERT INTO eia_steo_vintage VALUES ('2026-12-09', 'PAPR_WORLD', '2026-12', 102.0, 'u')")
    try:
        ui._export_csvs(conn.cursor())
    finally:
        conn.close()
    assert (tmp_path / "eia_weekly.csv").read_text(encoding="utf-8") == \
        "series_id,week_end,value,unit\nWCESTUS1,2026-12-11,1.5,MBBL\n"
    assert (tmp_path / "eia_steo_vintage.csv").read_text(encoding="utf-8") == \
        "snapshot_date,series_id,period,value,unit\n2026-12-09,PAPR_WORLD,2026-12,102.0,u\n"


@pytest.mark.parametrize(("today", "labels", "month_spans", "means"), [
    # 12 月:当季 Q4 → 最近 4 季 = 2026Q1..Q4;各季均值必须互不相同(月度值逐月递增)
    (date(2026, 12, 21), ["2026Q1", "2026Q2", "2026Q3", "2026Q4"],
     [("2026-01", "2026-03"), ("2026-04", "2026-06"), ("2026-07", "2026-09"), ("2026-10", "2026-12")],
     [202.0, 205.0, 208.0, 211.0]),
    # 1 月:当季 Q1 → 最近 4 季跨回上一年 Q2..Q4
    (date(2026, 1, 15), ["2025Q2", "2025Q3", "2025Q4", "2026Q1"],
     [("2025-04", "2025-06"), ("2025-07", "2025-09"), ("2025-10", "2025-12"), ("2026-01", "2026-03")],
     [105.0, 108.0, 111.0, 202.0]),
    # 6 月末:当季 Q2
    (date(2026, 6, 30), ["2025Q3", "2025Q4", "2026Q1", "2026Q2"],
     [("2025-07", "2025-09"), ("2025-10", "2025-12"), ("2026-01", "2026-03"), ("2026-04", "2026-06")],
     [108.0, 111.0, 202.0, 205.0]),
])
def test_steo_quarters_use_real_calendar_months(today, labels, month_spans, means):
    """季度列必须取真实日历季度(回归:曾把月份写成 q+1+i,Q4 取成 2–4 月;全年同值的夹具测不出)。"""
    from sections import energy

    steo = {"PAPR_WORLD": {f"{y}-{m:02d}": float(100 * (y - 2025) + 100 + m)
                           for y in (2025, 2026) for m in range(1, 13)}}
    cols = energy._steo_periods(steo, ["2026-12-21"], today)
    assert [c["label"] for c in cols] == labels + ["2026 年", "2027 年"]
    for col, (m0, m1), mean in zip(cols, month_spans, means):
        assert col["months"][0] == m0 and col["months"][-1] == m1 and len(col["months"]) == 3, col
        assert col["prod"] == pytest.approx(mean)
        y0, mm0 = int(m0[:4]), int(m0[5:])
        assert col["months"] == [f"{y0}-{mm0 + i:02d}" for i in range(3)]
    assert cols[4]["months"] == [f"2026-{i:02d}" for i in range(1, 13)] and cols[4]["prod"] == pytest.approx(206.5)
    assert cols[5]["months"][0] == "2027-01" and cols[5]["prod"] is None
    # 「预测」标注 = 列首月 ≥ 最新快照月(2026-12):仅 2027 年列命中
    assert [c["forecast"] for c in cols] == [False, False, False, False, False, True]
    assert energy._quarter_months(2026, 3) == ["2026-10", "2026-11", "2026-12"]


def test_seasonal_percentile_wraps_year_boundary_and_uses_iso_year():
    """跨年周:周号相邻须环绕(第 1 周 ↔ 第 52/53 周),年份按 ISO 年——
    与季节带图同口径,既不漏掉去年同季,也不把当季(上周)的观测误当历史。"""
    from datetime import date
    from sections import energy

    def _fri(y, wk):
        try:
            return date.fromisocalendar(y, wk, 5).isoformat()
        except ValueError:          # 该 ISO 年无第 53 周
            return None

    hist = []
    for y in range(2021, 2026):
        for wk in (1, 2, 26, 51, 52, 53):
            d = _fri(y, wk)
            if d:
                hist.append((d, float(y * 100 + wk)))
    cur_season = [(d, 10 ** 6 + i) for i, d in enumerate(          # 当季观测远高于全部历史
        d for d in (_fri(2026, wk) for wk in (50, 51, 52, 53)) if d)]
    series = sorted(hist + cur_season)

    # 当前 = 2027-01-01(ISO 2026-W53,日历年却是 2027):历史池 = ISO 2021–2025 的 W52 与 W1
    pool = energy.same_week_history(series, "2027-01-01")
    assert sorted(pool) == sorted(v for _d, v in series if 2021 * 100 <= v < 2026 * 100 and v % 100 in (1, 52))
    assert len(pool) == 10 and 2026 * 100 + 52 not in pool        # 2026-12-25(上周)不得入池
    assert energy.seasonal_pct(series, "2027-01-01") == 100.0     # 当前值高于全部历史

    # 当前 = 2026-01-02(ISO 2026-W1):历史池 = ISO 2021–2025 的 W52、W1、W2(旧实现会漏掉各年 12 月的 W52)
    pool = energy.same_week_history(series, "2026-01-02")
    assert sorted(pool) == sorted(v for _d, v in series if 2021 * 100 <= v < 2026 * 100 and v % 100 in (1, 2, 52))
    assert len(pool) == 15
    assert energy._iso_week_near(1, 52) and energy._iso_week_near(53, 1) and energy._iso_week_near(1, 2)
    assert not energy._iso_week_near(1, 51) and not energy._iso_week_near(2, 52) and not energy._iso_week_near(10, 12)

    # 年中不受影响:W26 的邻居是 W25–W27,不与年终/年初环绕
    assert {v % 100 for v in energy.same_week_history(series, _fri(2026, 26))} == {26}


def test_flow_yoy_colors_follow_price_implication_not_sign(tmp_path, runtime_root, energy_console):
    """流量同比配色按价格含义:需求侧(出口/表观消费)增长=利多·绿;供给侧(原油产量)增长=利空·红。
    回归:曾照搬库存的「负绿正红」,把消费/出口下滑标成绿字。"""
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    fr = _fridays(date(2026, 12, 11), 120)
    for sid, pct in (("WCRFPUS2", 10.0), ("WCREXUS2", -10.0), ("WGFUPUS2", 10.0), ("WDIUPUS2", -10.0)):
        _ins_weekly(conn.cursor(), sid,
                    [(d, 1000.0 if i < 68 else 1000.0 * (1 + pct / 100)) for i, d in enumerate(fr)], unit="MBBL/D")
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='en-flows'"):html_out.index("id='s10'")]

    def span_after(label):
        m = re.search(rf"{label}.*?<span class='(s6-dt-[^']+)'>([^<]+)</span>", sec)
        assert m, f"未命中 {label}"
        return m.groups()

    assert span_after("美国原油产量") == ("s6-dt-bear", "+10.0%")      # 供给增长 = 利空 → 红
    assert span_after("美国原油出口") == ("s6-dt-bear", "-10.0%")      # 需求(出口)下降 = 利空 → 红
    assert span_after("汽油同比") == ("s6-dt-bull", "+10.0%")          # 需求增长 = 利多 → 绿
    assert span_after("柴油同比") == ("s6-dt-bear", "-10.0%")
    assert "配色按<b>价格含义</b>" in sec
    from sections import energy
    assert energy._flow_cls(None, "demand") == "s6-dt-0" and energy._flow_cls(0.0, "supply") == "s6-dt-0"
    assert energy._flow_cls(-3.0, "supply") == "s6-dt-bull"      # 产量下降 = 利多 → 绿
    # 库存矩阵仍是「负=去库绿 / 正=累库红」:两套语义并存且各自正确
    assert ".s6-dt-bull{color:#059669}.s6-dt-bear{color:#dc2626}" in html_out


def test_days_of_supply_flags_lagging_flow_denominator(tmp_path, runtime_root, energy_console):
    """分母(流量)序列未覆盖到库存周时,可用天数按更早的 4 周均计算——必须在格内明示滞后,
    并把分母截止日写进 summary,不得静默展示。"""
    from sections import energy
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    fr = _fridays(date(2026, 12, 11), 8)
    cur = conn.cursor()
    _ins_weekly(cur, "WCESTUS1", [(d, 420000.0) for d in fr])
    _ins_weekly(cur, "WCRRIUS2", [(d, 16000.0) for d in fr[:6]])        # 流量只到 2026-11-27(滞后 2 周)
    _ins_weekly(cur, "WCRRIUS2", [(fr[5], 32000.0), (fr[4], 32000.0)])  # 让「更早窗口」与「同周」结果可区分
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "分母滞后 2 周" in sec
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    # 最近 4 个流量 = 16000 ×2(11-13,11-20) + 32000 ×2 → 均值 24000 → 420000 ÷ 24000 = 17.5 天
    assert summary["energy"]["crude_ex_spr_days"] == pytest.approx(17.5)
    assert summary["energy"]["crude_ex_spr_flow_as_of"] == "2026-11-27"
    assert energy.flow_lag_days([], "2026-12-11") is None
    assert energy.flow_lag_days([("2026-12-11", 1.0)], "2026-12-11") == 0

    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    _ins_weekly(cur, "WCESTUS1", [(d, 420000.0) for d in fr])
    _ins_weekly(cur, "WCRRIUS2", [(d, 16000.0) for d in fr])           # 同周有流量:无滞后标记
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    assert not re.search(r"分母滞后 \d+ 周</div>", html_out)         # 仅图例提到「分母滞后 n 周」,格内无标记
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["energy"]["crude_ex_spr_flow_as_of"] == "2026-12-11"
    assert summary["energy"]["crude_ex_spr_days"] == pytest.approx(26.25)


def test_steo_loader_drops_malformed_periods():
    """STEO 期号须为严格 YYYY-MM:残缺/越界/带尾随字符的期号不入渲染(与周报日期闸门同样不截断)。"""
    from sections import energy
    from tp import db
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    for p, v in (("2026-12", 1.0), ("2026-1", 2.0), ("2026-13", 3.0), ("2026-12x", 4.0),
                 ("2026-00", 5.0), ("26-12", 6.0), ("2026-12-01", 7.0)):
        conn.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("PAPR_WORLD", p, v, "u"))
    conn.commit()
    try:
        assert energy._load_steo(conn.cursor()) == {"PAPR_WORLD": {"2026-12": 1.0}}
    finally:
        conn.close()


def test_steo_means_require_complete_months(tmp_path, runtime_root, energy_console):
    """季度/年度均值与修订考古的年度均值须月份齐全:缺月的列留空(—),考古行给出「月份不齐」而不是「基本持平」。"""
    db, rc = energy_console
    today = date.today()
    y = today.year
    q_label = f"{y}Q{(today.month - 1) // 3 + 1}"
    s0, s1 = _snaps()
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    _seed_steo(cur, [s0, s1], prod_by_snap={s0: 102.0, s1: 102.0}, cons_by_snap={s0: 103.0, s1: 103.4})
    for table in ("eia_steo", "eia_steo_vintage"):
        cur.execute(f"DELETE FROM {table} WHERE period = ?", (f"{y}-{today.month:02d}",))   # 当月缺失
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='en-steo'"):html_out.index("id='s10'")]
    tables = re.findall(r"<table>(<tr><th>百万桶/日</th>.*?)</table>", sec, re.S)
    assert len(tables) == 2                                   # 主屏核心表 + 折叠完整产需/OECD 表
    labels = re.findall(r"<th>([^<]+)", tables[0])[1:]        # 首个 th 是行头「百万桶/日」
    bal_row = re.search(r"<tr><td><b>隐含供需差\(产−需\)</b></td>(.*?)</tr>", tables[0]).group(1)
    cells = dict(zip(labels, re.findall(r"<td>(.*?)</td>", bal_row)))
    assert cells[q_label] == "—" and cells[f"{y} 年"] == "—"          # 含缺月的季度与年度留空
    intact = [c for lab, c in cells.items()
              if re.fullmatch(rf"{y}Q\d", lab) and lab != q_label]
    assert intact and all(re.fullmatch(r"<span class='s6-dt-[a-z]+' style='min-width:0'>[+-]\d+\.\d\d</span>", c) for c in intact)
    oecd_row = re.search(r"<tr><td>OECD 商业库存\(期末,百万桶\)</td>(.*?)</tr>", tables[1]).group(1)
    assert dict(zip(labels, re.findall(r"<td>(.*?)</td>", oecd_row)))[f"{y} 年"] == "—"
    assert "—(年度月份不齐)" in sec and "基本持平" not in sec and "缺口收紧" not in sec
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["energy"]["steo_global_balance_mmbd"][f"{y} 年"] is None


def test_energy_paj_curve_eastasia_oil_and_ukr_bond_links(tmp_path, runtime_root, energy_console):
    """验证 §九④⑤⑥ 核心联动：
    - ④ 期货月差按真实历差匹配 M1−M2/M1−M6 与 Brent−WTI、配色一致、图注紫=WTI、零孤儿 SVG；
    - ⑤ 亚洲实盘与东亚炼化快源：PAJ 颜色正确 + §八 台湾 MOF 成品油出口/石脑油/亚洲 LNG 进口
      + §八 TWSE 油電燃氣業/塑膠工業月营收、6505 台塑化/1326 台化 与 tw_remark_labels 备注信号(含 XSS 转义)；
    - ⑥ 乌克兰 2029 主权债地缘预期联动；
    - 顶部 KPI 条展示台塑化营收卡；已移除 jodi_stocks.csv 与 oil_balance_snapshot.csv。"""
    import hashlib

    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()

    # 1. PAJ：原油库存下降(-100万kl → 绿 s6-dt-neg)，处理量与稼働率上升(→ 绿 s6-dt-bull)
    for sid, v0, v1, u in (
        ("CRUDE_STOCK_KL", 11000000.0, 10000000.0, "KL"),
        ("CRUDE_RUNS_KL", 2700000.0, 2900000.0, "KL"),
        ("REFINERY_UTIL_PCT", 85.0, 91.5, "%"),
    ):
        cur.execute("INSERT INTO paj_weekly VALUES (?,?,?,?,?)", (sid, "2026-12-12", v0, u, "t"))
        cur.execute("INSERT INTO paj_weekly VALUES (?,?,?,?,?)", (sid, "2026-12-19", v1, u, "t"))

    # 2. 期货曲线：故意让 Brent 缺少中间 2027-04 合约，检验 M1−M6 精准取 +5 月而非下标 pts[5]
    for dt, delta in (("2026-12-25", 0.0), ("2026-12-26", 0.5)):
        for m, p in (("2027-02", 75.0), ("2027-03", 74.2), ("2027-05", 73.6),
                     ("2027-06", 73.2), ("2027-07", 72.5), ("2027-08", 70.0), ("2028-01", 69.0)):
            cur.execute("INSERT INTO oil_curve_daily VALUES (?,?,?,?)", ("brent", m, dt, p + delta))
        for m, p in (("2027-02", 70.5), ("2027-03", 70.1), ("2027-07", 71.5)):
            cur.execute("INSERT INTO oil_curve_daily VALUES (?,?,?,?)", ("wti", m, dt, p + delta))

    # 3. §八 台湾 MOF 成品油出口与石脑油/LNG 进口（去年同期与今年，测试近 3 月累计同比）
    for m, mult in (("2025-09", 1.0), ("2025-10", 1.0), ("2025-11", 1.0),
                    ("2026-09", 1.25), ("2026-10", 1.25), ("2026-11", 1.25)):
        cur.execute("INSERT INTO tw_item VALUES (?,?,?,?)", (m, "X", "Diesel Fuel", 6.0e8 * mult))
        cur.execute("INSERT INTO tw_item VALUES (?,?,?,?)", (m, "X", "Gasoline", 2.0e8 * mult))
        cur.execute("INSERT INTO tw_item VALUES (?,?,?,?)", (m, "X", "Fuel Oil", 1.0e8 * mult))
        cur.execute("INSERT INTO tw_item VALUES (?,?,?,?)", (m, "X", "Kerosene Type Jet Fuel", 1.0e8 * mult))
        cur.execute("INSERT INTO tw_item VALUES (?,?,?,?)", (m, "M", "Naphtha, Mineral", 2.0e8 * mult))
        cur.execute("INSERT INTO tw_item VALUES (?,?,?,?)", (m, "M", "Liquefied Natural Gas", 16.0e8 * mult))

    # 4. §八 TWSE 油電燃氣業 & 塑膠工業月营收 + 备注标签（含 XSS 载荷检验转义 + 1303 南亞噪音过滤检验）
    rem_6505 = "原油價格上漲帶動產品平均售價調漲"
    rem_1326 = "量價齊升，售價差增加"
    rem_1309 = "油價帶動原料及產品售價上升"
    rem_1303 = "電子材料產品營運大幅成長"
    for code, name, ind, rev, rev_py, mom, yoy, rem in (
        ("6505", "台塑化", "油電燃氣業", 71800000.0, 46800000.0, -7.4, 53.4, rem_6505),
        ("1326", "台化", "塑膠工業", 33670000.0, 20880000.0, -6.0, 61.2, rem_1326),
        ("1303", "南亞", "塑膠工業", 38130000.0, 21130000.0, 9.1, 80.5, rem_1303),
        ("1309", "台達化", "塑膠工業", 1412000.0, 909000.0, 9.4, 55.3, rem_1309),
    ):
        cur.execute(
            "INSERT INTO tw_revenue_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("2026-11", "TWSE", "domestic", code, name, ind, rev, rev, rev_py, mom, yoy, None, None, None, rem, 1, "2026-12-11"),
        )
    for code, name, ind, rem, pt, rsum in (
        ("6505", "台塑化", "油電燃氣業", rem_6505, "cost_pass", "原油上涨带动售价调涨<script>alert(9)</script>"),
        ("1326", "台化", "塑膠工業", rem_1326, "supply_tight", "量价齐升"),
        ("1303", "南亞", "塑膠工業", rem_1303, "none", "电子材料产品营运大幅增长"),
        ("1309", "台達化", "塑膠工業", rem_1309, "cost_pass", "油价带动原料及产品售价上升"),
    ):
        rh = hashlib.sha1(rem.strip().encode("utf-8")).hexdigest()[:16]
        cur.execute(
            "INSERT INTO tw_remark_labels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"{code}_{rh}", code, name, ind, 0, rh, 1, "2026-11", rem,
             0, pt, "", 0, "none", rsum, 0, "test", "2026-12-11"),
        )

    # 5. §七 乌克兰 2029 主权债（近 4 周 60 -> 66 = +10.0%）
    cur.execute("INSERT INTO bond_daily VALUES ('UKRBOND_2029D','2026-11-18',60.0,NULL)")
    cur.execute("INSERT INTO bond_daily VALUES ('UKRBOND_2029D','2026-12-18',66.0,NULL)")
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "<script>alert(9)</script>" not in html_out
    assert "&lt;script&gt;alert(9)&lt;/script&gt;" in sec

    # PAJ 颜色：库存降为绿(s6-dt-neg)，处理量与稼働率升为绿(s6-dt-bull)
    assert re.search(r"原油周末库存.*?<span class='s6-dt s6-dt-neg'>-6\.29</span>", sec)
    assert re.search(r"周间原油处理量.*?<span class='s6-dt s6-dt-bull'>\+0\.18</span>", sec)
    assert re.search(r"常压蒸馏实稼働率.*?<span class='s6-dt s6-dt-bull'>\+6\.5</span>", sec)
    assert "&amp;gt;" not in sec

    # 期货月差：Brent M1(75.5)-M6(73.0)=+2.50，M1-M2=+0.80；WTI M1-M6=-1.00；Brent-WTI=+4.50；图注「紫=WTI」
    assert "<span class='s6-dt s6-dt-bull'>+2.50 美元</span>" in sec
    assert "<span class='s6-dt s6-dt-bull'>+0.80 美元</span>" in sec
    assert "<span class='s6-dt s6-dt-bear'>-1.00 美元</span>" in sec
    assert "Brent − WTI 价差" in sec and "+4.50 美元/桶" in sec
    assert "蓝=布伦特 紫=WTI" in sec and "橙=WTI" not in sec
    have_c = sorted(p.name for p in (tmp_path / "charts").glob("curve_*.svg"))
    refs_c = sorted({p.rsplit("/", 1)[1] for p in re.findall(r"charts/curve_[A-Za-z0-9_.-]*\.svg", html_out)})
    assert have_c == refs_c == ["curve_brent_wti.svg", "curve_spread.svg"]

    # §八 台湾 MOF 成品油出口/石脑油(折叠)/亚洲 LNG 进口 + TWSE 6505 台塑化与塑化备注联动 + §七 乌债（且剔除 1303 南亞）
    assert "台湾成品油出口合计(4 品)" in sec and "12.50" in sec and "+25.0%" in sec
    assert "液化天然气(LNG)进口" in sec and "20.00" in sec
    assert "轻油/石脑油进口" in sec
    main_sec = re.sub(r"<details>.*?</details>", "", sec, flags=re.S)
    assert "轻油/石脑油进口" not in main_sec                     # 高船期波动的石脑油已移入折叠明细，主表无干扰
    assert "en-fq-d" in main_sec and "en-fq-w" in main_sec and "en-fq-m" in main_sec   # 日/周/月频度角标
    assert "6505 台塑化" in sec and "718.0" in sec and "+53.4%" in sec
    assert "1326 台化" in sec and "供需偏紧" in sec
    assert "1309 台達化" in sec
    assert "<b>1303 南亞</b>" not in sec                           # 不把电子材料主导的南亞误作石化个股重点展示
    assert "展开完整拆解明细" in sec                               # 零信息损失折叠块存在
    assert "台塑化(6505)营收" in sec                              # 顶部 KPI 卡
    assert "乌克兰 2029 主权债" in sec and "66.0 美分" in sec and "+10.0%" in sec

    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["energy"]
    assert summary["curve_brent_m1m6_usd"] == pytest.approx(2.5)
    assert summary["curve_brent_m1m2_usd"] == pytest.approx(0.8)
    assert summary["curve_brent_wti_usd"] == pytest.approx(4.5)
    assert summary["tw_refined_exp_100m_usd"] == pytest.approx(12.5)
    assert summary["tw_refined_exp_yoy_pct"] == pytest.approx(25.0)
    assert summary["tw_lng_imp_100m_usd"] == pytest.approx(20.0)
    assert summary["twse_6505_yoy_pct"] == pytest.approx(53.4)
    assert summary["twse_oil_tight_cnt"] == 1 and summary["twse_oil_cost_pass_cnt"] == 2
    assert summary["geo_ukr_2029_price"] == pytest.approx(66.0)
    assert summary["geo_ukr_2029_chg4w_pct"] == pytest.approx(10.0)
    assert not (tmp_path / "data" / "jodi_stocks.csv").exists()
    assert not (tmp_path / "data" / "oil_balance_snapshot.csv").exists()
    assert (tmp_path / "data" / "paj_weekly.csv").exists()
    assert "fetched_at" not in (tmp_path / "data" / "paj_weekly.csv").read_text(encoding="utf-8")
    assert (tmp_path / "data" / "oil_curve_daily.csv").exists()


def test_energy_spr_net_imports_steo_opec_spare_and_maritime_link(tmp_path, runtime_root, energy_console):
    """验证核心宏观原油投资信号：顶部纯规则诊断条、3-2-1 裂解价差与 Brent 现货分位、SPR 政策阀、
    原油进口/净进口、STEO 2 行主表 + 合并折叠块、无冗余节内导航，以及海运油轮交叉印证。"""
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    _seed_full_energy(cur)
    fr = _fridays(date(2026, 12, 11), 60)
    _ins_weekly(cur, "WCSSTUS1", [(d, 380000.0 + i * 500.0) for i, d in enumerate(fr[-8:])], unit="MBBL")
    _ins_weekly(cur, "WCRIMUS2", [(d, 6500.0) for d in fr[-8:]], unit="MBBL/D")
    # 注入 60 周现货价用于现算 3-2-1 裂解价差与 Brent 现货 5 年滚动分位
    _ins_weekly(cur, "RWTC", [(d, 70.0) for d in fr], unit="$/BBL")
    _ins_weekly(cur, "RBRTE", [(d, 68.0 + i * 0.2) for i, d in enumerate(fr)], unit="$/BBL")
    _ins_weekly(cur, "EER_EPMRU_PF4_RGC_DPG", [(d, 2.10) for d in fr], unit="$/GAL")
    _ins_weekly(cur, "EER_EPD2DXL0_PF4_RGC_DPG", [(d, 2.35) for d in fr], unit="$/GAL")
    y = date.today().year
    for m in range(1, 13):
        p = f"{y}-{m:02d}"
        cur.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("COPR_OPEC", p, 27.2, "million barrels per day"))
        cur.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("COPS_OPEC", p, 4.3, "million barrels per day"))
        cur.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("PAPR_NONOPEC", p, 70.5, "million barrels per day"))
    # 注入 2 日期货曲线，验证有 STEO 时 curve_brent_wti.svg 并入第 ② 块唯一折叠块（零碎片化、零孤儿 SVG）
    for dt in ("2026-12-10", "2026-12-11"):
        for m, p in (("2027-02", 78.0), ("2027-03", 77.4), ("2027-07", 75.5)):
            cur.execute("INSERT INTO oil_curve_daily VALUES (?,?,?,?)", ("brent", m, dt, p))
            cur.execute("INSERT INTO oil_curve_daily VALUES (?,?,?,?)", ("wti", m, dt, p - 4.0))
    # 海运/运价/中国油气港交叉数据
    for i in range(30):
        day = (date(2026, 11, 12) + timedelta(days=i)).isoformat()
        cur.execute("INSERT INTO freight_daily VALUES ('BDTI', ?, ?)", (day, 1020.0 + i))
        cur.execute("INSERT INTO chokepoints_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (day, "cp3", "Strait of Hormuz", 110, 25, 72, 10, 1, 2, 45, 1e5, 3e4, 5e4, 1e4, 1e3))
        cur.execute("INSERT INTO ports_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (day, "port824", "Ningbo", "China", 120, 40, 20, 28, 5, 1e5, 1e5, 5e4, 2e4, 1e3, 1e4))
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "s5-banner" in sec and "en-kpi-row" in sec
    assert "原油宏观导航：" not in sec                                # 冗余节内导航已移除
    assert "美湾 3-2-1 裂解" in sec and "21.7" in sec                # (2*2.10+2.35)*42/3 - 70 = 21.70
    assert "Brent 现货 79.8$" in sec and "5年分位 100%" in sec
    assert "美国战略储备(SPR)" in sec and "美国原油净进口(进−出)" in sec and "进 6.50 / 出 4.00" in sec
    assert "OPEC 剩余产能(安全垫)" in sec and "非 OPEC 液态燃料产量" in sec
    assert "③ 亚洲实盘、东亚炼化与跨境油运地缘" in sec and "中国 8 大油气港 · 油轮挂靠" in sec
    # 无台湾明细数据时第 ③ 块不输出空折叠块：仅第 ① 块 1 个 + 第 ② 块(合并曲线快照与 STEO) 1 个，共 2 个
    assert len(re.findall(r"<details>", sec)) == 2
    main_sec = re.sub(r"<details>.*?</details>", "", sec, flags=re.S)
    assert "OECD 商业库存" not in main_sec and "OECD 商业库存" in sec
    assert "curve_brent_wti.svg" not in main_sec and "curve_brent_wti.svg" in sec
    en = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["energy"]
    assert en["crack_321_usd"] == pytest.approx(21.7)
    assert en["spot_brent_usd"] == pytest.approx(79.8)
    assert en["spot_brent_pct_5y"] == pytest.approx(100.0)
    assert en["regime_verdict"] and "<" not in en["regime_verdict"]
    assert en["spr_mmb"] == pytest.approx(383.5)
    assert en["crude_net_imports_mmbd"] == pytest.approx(2.5)
    assert en["steo_opec_spare_mmbd"] == pytest.approx(4.3)
    assert en["maritime_bdti"] == pytest.approx(1049.0)
    assert en["maritime_hormuz_tankers_14d"] == pytest.approx(72.0)
    assert en["maritime_cn_oil_ports_30d"] == pytest.approx(28.0)


def test_energy_crack_321_math_and_regime_banner_rules():
    """验证 3-2-1 裂解价差口径与顶部纯规则周期诊断条的共振/背离/异常提醒规则。"""
    from sections import energy

    weekly = {
        "RWTC": [("2026-12-11", 70.0)],
        "EER_EPMRU_PF4_RGC_DPG": [("2026-12-11", 2.10)],
        "EER_EPD2DXL0_PF4_RGC_DPG": [("2026-12-11", 2.35)],
    }
    assert energy.crack_spread_321_series(weekly) == [("2026-12-11", pytest.approx(21.7))]

    today = date(2026, 12, 28)
    # 1. 短紧长松背离 + OPEC 余能厚 + 船期假去库 + 海运咽喉扰动 + 塑化承压
    h1, v1 = energy._render_regime_banner({
        "crude_pct_5y": 12.0,
        "curve_brent_m1m6_usd": 2.4,
        "steo_global_balance_mmbd": {"2026 年": 0.9},
        "steo_opec_spare_mmbd": 4.4,
        "crude_d1_wan": -420.0,
        "crude_net_imports_d1_mmbd": -0.8,
        "maritime_hormuz_tankers_14d": 5.0,
        "maritime_bdti": 4200.0,
        "twse_oil_hurt_cnt": 2,
    }, today)
    assert "短紧长松背离" in v1 and "OPEC 余能厚" in v1
    assert "疑似船期假去库" in h1 and "海运咽喉扰动" in h1 and "塑化成本承压" in h1

    # 2. 多维共振紧平衡（低库存 + 升水 + STEO 去库 + OPEC 余能薄）
    h2, v2 = energy._render_regime_banner({
        "crude_pct_5y": 10.0,
        "curve_brent_m1m6_usd": 3.0,
        "steo_global_balance_mmbd": {"2026 年": -0.6},
        "steo_opec_spare_mmbd": 1.8,
        "twse_6505_yoy_pct": 35.0,
        "twse_oil_cost_pass_cnt": 2,
        "twse_oil_hurt_cnt": 0,
    }, today)
    assert "多维共振紧平衡" in v2 and "东亚炼化顺价共振" in h2 and "OPEC余能薄" in h2

