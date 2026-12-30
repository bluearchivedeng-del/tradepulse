"""§九 全球能源供需与库存时钟（纯物理 STEO 版，零金融价格噪音）控制台回归。

覆盖：纯 STEO 全球总账与分国别供需（置顶跨月修订考古 + 参考韩国月度图范式的 6 张全史至预测折线图
[全球总账 4 张 + 供给/需求阵营博弈 2 张，含上月快照虚线叠画] + 1 行 OECD 历史区间与可用天数注记
+ 3 组 16 项重点国家/阵营产需拆解与逐季明细折叠；彻底退役美国 EIA 周报 WPSR、金融价格与台湾下游联动）、
SVG 1:1 零孤儿与自动清理旧图、§九故障隔离、投毒日期丢弃、发布状态、变更日志与 CSV。
"""
import hashlib
import json
import re
import sqlite3
import sys
from datetime import date, timedelta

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


def _seed_full_energy(cur):
    """STEO 两份跨月快照（全球总账 + 两大阵营 + 16 项国别产需与安全垫；本期供需差较上期收紧 -0.40）。"""
    s0, s1 = _snaps()
    _seed_steo(cur, [s0, s1], prod_by_snap={s0: 102.0, s1: 102.0},
               cons_by_snap={s0: 103.0, s1: 103.4})
    y = date.today().year
    # 写入当年与次年的分国别、全球阵营与安全垫序列（跨月快照 s0 → s1）
    country_specs = {
        "PASC_OECD_T3": ("million barrels, end-of-period", (2780.0, 2760.0), (2810.0, 2790.0)),
        "PAPR_OPEC": ("million barrels per day", (33.1, 32.8), (33.5, 33.4)),
        "COPR_OPEC": ("million barrels per day", (27.4, 27.2), (27.6, 27.5)),
        "COPS_OPEC": ("million barrels per day", (3.8, 3.6), (3.5, 3.4)),
        "COPR_SA": ("million barrels per day", (9.6, 9.4), (9.9, 9.8)),
        "COPR_IR": ("million barrels per day", (3.2, 3.3), (3.3, 3.4)),
        "PAPR_NONOPEC": ("million barrels per day", (70.2, 70.5), (71.3, 71.5)),
        "PAPR_US": ("million barrels per day", (22.4, 22.6), (23.0, 23.1)),
        "PAPR_RS": ("million barrels per day", (10.5, 10.3), (10.4, 10.2)),
        "PAPR_CA": ("million barrels per day", (5.8, 5.9), (6.0, 6.2)),
        "PAPR_BR": ("million barrels per day", (4.0, 4.1), (4.3, 4.5)),
        "PAPR_GY": ("million barrels per day", (0.7, 0.8), (0.9, 1.1)),
        "PATC_OECD": ("million barrels per day", (45.8, 46.0), (45.9, 46.5)),
        "PATC_NON_OECD": ("million barrels per day", (57.2, 57.4), (58.5, 58.9)),
        "PATC_US": ("million barrels per day", (20.2, 20.3), (20.4, 20.5)),
        "PATC_OECD_EUROPE": ("million barrels per day", (13.4, 13.5), (13.3, 13.4)),
        "PATC_CH": ("million barrels per day", (16.1, 16.4), (16.5, 16.8)),
        "PATC_IN": ("million barrels per day", (5.4, 5.6), (5.7, 5.9)),
    }
    for sid, (unit, (y0_s0, y0_s1), (y1_s0, y1_s1)) in country_specs.items():
        for yy, (v0, v1) in ((y, (y0_s0, y0_s1)), (y + 1, (y1_s0, y1_s1))):
            for m in range(1, 13):
                p = f"{yy}-{m:02d}"
                cur.execute("INSERT OR REPLACE INTO eia_steo_vintage VALUES (?,?,?,?,?)", (s0, sid, p, v0, unit))
                cur.execute("INSERT OR REPLACE INTO eia_steo_vintage VALUES (?,?,?,?,?)", (s1, sid, p, v1, unit))
                cur.execute("INSERT OR REPLACE INTO eia_steo VALUES (?,?,?,?)", (sid, p, v1, unit))


# ---- 物理方向着色与格式化单元测试 ----

def test_steo_supply_demand_color_semantics():
    """供需物理方向着色：需求上调/增长=收紧绿；供给增产/过剩扩大=偏松红。"""
    from sections import energy

    assert energy._flow_cls(None, "demand") == "s6-dt-0"
    assert energy._flow_cls(0.0, "supply") == "s6-dt-0"
    assert energy._flow_cls(0.5, "demand") == "s6-dt-bull"
    assert energy._flow_cls(-0.5, "demand") == "s6-dt-bear"
    assert energy._flow_cls(0.5, "supply") == "s6-dt-bear"
    assert energy._flow_cls(-0.5, "supply") == "s6-dt-bull"
    assert "s6-dt-neg" in energy._fmt_rev(-0.2, side="balance")
    assert "s6-dt-pos" in energy._fmt_rev(0.2, side="balance")
    assert "s6-dt-bull" in energy._fmt_rev(0.2, side="demand")
    assert "s6-dt-bear" in energy._fmt_rev(-0.2, side="demand")


# ---- 整页集成（纯物理 STEO 版） ----

def test_energy_steo_hero_country_drivers_and_monthly_charts(tmp_path, runtime_root, energy_console):
    """验证纯物理 STEO 版：
    - 顶部诊断条 + 4 项全球 KPI（STEO 今明两年供需差 / OPEC 余能 / OECD 商业库存及可用天数）；
    - 主屏置顶跨月修订考古 + 6 张按月全史至预测折线图（全球总账 4 张 + 全球结构博弈 2 张）+ 3 组 16 项国别拆解 + 唯一逐季折叠；
    - 彻底移除美国 EIA 周报 WPSR 折叠块与周报 KPI，自动清理旧图，当前 STEO 月度 SVG 严格 1:1 零孤儿；
    - summary.energy 输出纯 STEO 物理字段。"""
    db, rc = energy_console
    (tmp_path / "charts").mkdir(parents=True)
    # 预先放入历史遗留旧图，确认渲染前自动清理零孤儿
    (tmp_path / "charts" / "eia_crude_5y.svg").write_text("<svg>old</svg>", encoding="utf-8")
    (tmp_path / "charts" / "curve_spread.svg").write_text("<svg>old</svg>", encoding="utf-8")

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
    assert "s5-banner" in sec and "en-kpi-row" in sec
    assert len(re.findall(r"class='en-kpi(?:'| )", sec)) == 3  # _seed_full_energy 仅含当年全球平衡：当年供需差+OPEC余能+OECD库存
    # 美国 EIA 周报模块已彻底退役
    for retired_wk in ("id='en-weekly'", "展开美国 EIA 周报全球锚核验", "美国商业原油(剔SPR)",
                       "美国战略储备(SPR)", "美国原油净进口", "美国原油产量",
                       "车用汽油", "馏分油(柴油)", "库欣(WTI 交割地)", "炼厂开工"):
        assert retired_wk not in sec, retired_wk
    assert len(re.findall(r"<details\b", sec)) == 1
    # 旧图已清理，6 张 STEO 月度折线图（全球总账 4 张 + 全球结构博弈 2 张）全部生成且与 HTML 引用严格 1:1
    expected_svgs = {
        "eia_steo_supply_demand.svg",
        "eia_steo_balance.svg",
        "eia_steo_opec_spare.svg",
        "eia_steo_oecd_stocks.svg",
        "eia_steo_supply_blocs.svg",
        "eia_steo_demand_blocs.svg",
    }
    have_svgs = {p.name for p in (tmp_path / "charts").glob("eia_*.svg")}
    assert have_svgs == expected_svgs
    assert not list((tmp_path / "charts").glob("curve_*.svg"))
    assert "charts/curve_" not in html_out
    ref_svgs = set(re.findall(r"charts/(eia_[A-Za-z0-9_.-]+\.svg)", sec))
    assert ref_svgs == expected_svgs
    # 主屏聚焦：跨月修订考古置顶 → 全球总账 4 图 → 全球结构博弈 2 图 → 3 组 16 项国家/阵营产需拆解；冗余全局表已移除
    main_sec = re.sub(r"<details\b[^>]*>.*?</details>", "", sec, flags=re.S)
    assert "百万桶/日（库存为百万桶）" not in sec and "id='en-steo-hist'" not in sec
    assert main_sec.index("id='en-steo-rev'") < main_sec.index("charts/eia_steo_supply_demand.svg")
    assert main_sec.index("charts/eia_steo_oecd_stocks.svg") < main_sec.index("id='en-steo-blocs'")
    assert main_sec.index("charts/eia_steo_demand_blocs.svg") < main_sec.index("id='en-steo-drivers'")
    s0, s1 = _snaps()
    for fn in expected_svgs:
        assert f"charts/{fn}" in main_sec
        svg_txt = (tmp_path / "charts" / fn).read_text(encoding="utf-8")
        assert f"上月({s0[:7]})" in svg_txt and 'stroke-dasharray="4,3"' in svg_txt
    sd_svg = (tmp_path / "charts" / "eia_steo_supply_demand.svg").read_text(encoding="utf-8")
    assert f"虚线=上月({s0[:7]})" in sd_svg
    sb_svg = (tmp_path / "charts" / "eia_steo_supply_blocs.svg").read_text(encoding="utf-8")
    assert "非 OPEC 产量" in sb_svg and "OPEC 总产量" in sb_svg and f"虚线=上月({s0[:7]})" in sb_svg
    db_svg = (tmp_path / "charts" / "eia_steo_demand_blocs.svg").read_text(encoding="utf-8")
    assert "非 OECD(新兴)" in db_svg and "OECD(发达)" in db_svg and f"虚线=上月({s0[:7]})" in db_svg
    oecd_svg = (tmp_path / "charts" / "eia_steo_oecd_stocks.svg").read_text(encoding="utf-8")
    assert "3k" not in oecd_svg and "2,790" in oecd_svg
    bal_svg = (tmp_path / "charts" / "eia_steo_balance.svg").read_text(encoding="utf-8")
    assert "0 平衡" in bal_svg
    spare_svg = (tmp_path / "charts" / "eia_steo_opec_spare.svg").read_text(encoding="utf-8")
    assert "2.0 警戒" in spare_svg and "3.5 缓冲" in spare_svg
    for txt in (
        "STEO 跨月修订考古", "⚠️ 缺口收紧", "全球结构博弈：供给阵营与需求重心",
        "OPEC+ 与政治弹性核心", "非 OPEC 与美洲硬增量", "发达 vs 新兴与四巨头",
        "OPEC 液态总产量", "OPEC 原油产量", "沙特原油产量", "伊朗原油产量", "俄罗斯液态燃料产量",
        "非 OPEC 总产量", "美国液态燃料产量", "加拿大液态燃料产量", "巴西液态燃料产量", "圭亚那液态燃料产量",
        "OECD 发达经济体消费", "非 OECD 新兴市场消费", "美国液态燃料消费", "OECD 欧洲消费", "中国液态燃料消费", "印度液态燃料消费",
        "约 60.0 天", "OECD 可用天数",
    ):
        assert txt in main_sec, txt
    assert s0 in main_sec and s1 in main_sec
    assert "-0.40" in main_sec and "+0.40" in main_sec and "-1.40 百万桶/日" in main_sec

    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["sections_status"]["energy_rendered"] is True
    en = summary["energy"]
    assert set(en) >= {"steo_latest_snapshot", "steo_global_balance_mmbd",
                       "steo_rev_balance_mmbd", "steo_opec_spare_mmbd", "steo_oecd_stocks_mmb",
                       "steo_oecd_next_mmb", "steo_oecd_days", "steo_oecd_next_days",
                       "steo_countries", "regime_verdict"}
    for retired_k in ("weekly_as_of", "crude_ex_spr_days", "crude_pct_5y", "crude_prod_mmbd",
                      "crude_net_imports_mmbd", "spr_mmb", "distillate_pct_5y", "refinery_util_pct"):
        assert retired_k not in en, retired_k
    assert en["steo_latest_snapshot"] == s1
    assert en["steo_global_balance_mmbd"][f"{date.today().year} 年"] == pytest.approx(-1.4)
    assert en["steo_rev_balance_mmbd"][f"{date.today().year} 年"] == pytest.approx(-0.4)
    assert en["steo_opec_spare_mmbd"] == pytest.approx(3.6)
    assert en["steo_oecd_stocks_mmb"] == pytest.approx(2760.0)
    assert en["steo_oecd_next_mmb"] == pytest.approx(2790.0)
    assert en["steo_oecd_days"] == pytest.approx(60.0)
    assert en["steo_oecd_next_days"] == pytest.approx(60.0)
    assert set(en["steo_countries"]) >= {
        "PAPR_OPEC", "COPR_OPEC", "COPR_SA", "COPR_IR", "PAPR_RS",
        "PAPR_NONOPEC", "PAPR_US", "PAPR_CA", "PAPR_BR", "PAPR_GY",
        "PATC_OECD", "PATC_NON_OECD", "PATC_US", "PATC_OECD_EUROPE", "PATC_CH", "PATC_IN",
    }
    assert en["steo_countries"]["PATC_CH"]["yoy_delta"] == pytest.approx(0.4)
    assert en["steo_countries"]["PATC_CH"][f"rev_{date.today().year}"] == pytest.approx(0.3)
    assert "<" not in json.dumps(en, ensure_ascii=False)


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
    have_svgs = {p.name for p in (tmp_path / "charts").glob("eia_*.svg")}
    assert have_svgs == {"eia_steo_supply_demand.svg", "eia_steo_balance.svg"}
    assert set(re.findall(r"charts/(eia_[A-Za-z0-9_.-]+\.svg)", sec)) == have_svgs


def test_steo_single_snapshot_shows_standby_note_and_country_growth(tmp_path, runtime_root, energy_console):
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _s0, s1 = _snaps()
    cur = conn.cursor()
    _seed_steo(cur, [s1], prod_by_snap={s1: 102.0}, cons_by_snap={s1: 103.0})
    y = date.today().year
    for m in range(1, 13):
        cur.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("PATC_IN", f"{y}-{m:02d}", 5.5, "million barrels per day"))
        cur.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("PATC_IN", f"{y + 1}-{m:02d}", 5.8, "million barrels per day"))
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "STEO 跨月修订考古:待命" in sec and f"现有快照 1 份（{s1}→{s1}）" in sec
    assert "印度液态燃料消费" in sec and "+0.30" in sec   # 单快照也直接展示次年分国别增量
    assert "缺口收紧" not in sec and "过剩扩大" not in sec


def test_energy_empty_db_renders_compact_hint_without_charts(tmp_path, runtime_root, energy_console):
    """核心能源表全空（即使 §八/§七 表有数据）:仅标题 + 紧凑待采集提示,不产任何 SVG,summary 标记未渲染且无 energy 块。"""
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    conn.execute("INSERT INTO tw_item VALUES ('2026-11','X','Diesel Fuel',8.2e8)")
    conn.execute("INSERT INTO bond_daily VALUES ('UKRBOND_2029D','2026-12-18',66.0,NULL)")
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    assert "⏳ EIA STEO 尚未采集" in sec
    assert "<table" not in sec and "<img" not in sec and "<figure" not in sec
    assert not list((tmp_path / "charts").glob("eia_*.svg"))
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["sections_status"]["energy_rendered"] is False and "energy" not in summary


def test_energy_failure_is_isolated_and_leaves_no_orphan_svg(tmp_path, monkeypatch, runtime_root, energy_console):
    """§九 渲染异常只降级为提示;上一轮遗留的 eia_*.svg 一并清除,其余节区与 CSP 头不受影响。"""
    db, rc = energy_console
    (tmp_path / "charts").mkdir(parents=True)
    (tmp_path / "charts" / "eia_crude_5y.svg").write_text("<svg>stale</svg>", encoding="utf-8")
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
    assert (tmp_path / "charts" / "ea_kr_1.svg").exists()
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["sections_status"]["energy_rendered"] is False


def test_energy_poisoned_date_rows_are_dropped_not_rendered(tmp_path, runtime_root, energy_console):
    """库内期号/快照日期列被投毒:非法日期行直接丢弃(既不解析也不上屏),合法数据照常渲染。"""
    db, rc = energy_console
    payload = "'><script>alert(1)</script><img src=x onerror=fetch('/.env')>"
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_full_energy(conn.cursor())
    cur = conn.cursor()
    cur.execute("INSERT OR REPLACE INTO eia_steo VALUES (?,?,?,?)",
                ("PAPR_WORLD", f"2099-01{payload}", 1.0, f"<b>{payload}</b>"))
    cur.execute("INSERT OR REPLACE INTO eia_steo VALUES (?,?,?,?)",
                ("PAPR_WORLD", "2099-1", 2.0, "million barrels per day"))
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
    for probe in ("alert(1)", "onerror", "/.env", "2099"):
        assert probe not in sec, probe
    assert "2,760 百万桶" in sec and "能源板块本次渲染失败" not in sec
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["energy"]["steo_latest_snapshot"] == _snaps()[1]
    assert "2099" not in json.dumps(summary["energy"])


# ---- 发布状态时钟 / 变更日志 / CSV ----

def test_freshness_clock_eia_steo_status_rules():
    from sections.signals import _render_freshness_clock
    from tp import db

    def _render(today, snapshot, dates):
        conn = sqlite3.connect(":memory:")
        conn.executescript(db.SCHEMA)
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
    mon = date(2026, 12, 14)
    thu = date(2026, 12, 17)
    fri = date(2026, 12, 11)
    dec1 = date(2026, 12, 1)

    def rows(h):
        return {m.group(1): (m.group(2), m.group(3)) for m in re.finditer(
            r"<td>(EIA [^<]+)</td><td class='note'>[^<]*</td><td class='note'>([^<]*)</td><td>([^<]*)</td>", h)}

    ST = "EIA · 短期能源展望 STEO(月度)"
    h_mon = _render(mon, "2026-12-09", cfg_dates)
    assert "EIA · 石油周报 WPSR" not in h_mon and "日本 PAJ" not in h_mon and "原油期货分月合约" not in h_mon
    assert rows(h_mon)[ST] == ("2026-12-09", "✅ 已更新")
    assert rows(_render(mon, "2026-11-11", cfg_dates))[ST][1] == "⚠️ 滞后(查采集)"
    assert rows(_render(thu, None, cfg_dates))[ST][1] == "⚠️ 无数据"
    assert rows(_render(fri, None, cfg_dates))[ST][1] == "⏳ STEO 发布窗,待采集"
    assert rows(_render(dec1, None, ["2026-12-08"]))[ST][1] == "⏳ 待发布"
    assert "<h2 id='s10'>十、生成时钟与数据源发布状态</h2>" in _render(mon, None, None)


def test_changelog_registers_eia_watch_specs_with_facts(tmp_path, runtime_root):
    import changelog
    from tp import db

    for key, table, dcol, where, tier, sec, anchor, label in changelog._WATCH_SPECS:
        assert anchor in changelog._ALLOWED_ANCHORS, key
    specs = {s[0]: s for s in changelog._WATCH_SPECS}
    assert "eia_weekly" not in specs and "paj" not in specs and "oilcurve" not in specs
    assert specs["eia_steo"][1:3] == ("eia_steo_vintage", "snapshot_date") and specs["eia_steo"][4] == "monthly"
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    conn.execute("INSERT INTO eia_steo_vintage VALUES ('2026-12-09', 'PAPR_WORLD', '2026-01', 102.0, 'u')")
    conn.execute("INSERT INTO eia_steo_vintage VALUES ('2026-12-09', 'PATC_WORLD', '2026-01', 103.5, 'u')")
    try:
        cur = conn.cursor()
        assert changelog._fact_detail(cur, "eia_steo", "2026-12-09", "", 2, 0) == \
            "快照 2026-12-09（2026 年隐含供需差 -1.50 百万桶/日）"
    finally:
        conn.close()


def test_csv_exports_include_steo_and_drop_retired_energy_tables(tmp_path, monkeypatch):
    import console_ui as ui
    from tp import db

    monkeypatch.setattr(ui, "DATA", tmp_path)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    conn.execute("INSERT INTO eia_steo_vintage VALUES ('2026-12-09', 'PAPR_WORLD', '2026-12', 102.0, 'u')")
    try:
        ui._export_csvs(conn.cursor())
    finally:
        conn.close()
    assert (tmp_path / "eia_steo_vintage.csv").read_text(encoding="utf-8") == \
        "snapshot_date,series_id,period,value,unit\n2026-12-09,PAPR_WORLD,2026-12,102.0,u\n"
    assert not (tmp_path / "eia_weekly.csv").exists()
    assert not (tmp_path / "paj_weekly.csv").exists()
    assert not (tmp_path / "oil_curve_daily.csv").exists()


@pytest.mark.parametrize(("today", "labels", "month_spans", "means"), [
    (date(2026, 12, 21), ["2026Q1", "2026Q2", "2026Q3", "2026Q4"],
     [("2026-01", "2026-03"), ("2026-04", "2026-06"), ("2026-07", "2026-09"), ("2026-10", "2026-12")],
     [202.0, 205.0, 208.0, 211.0]),
    (date(2026, 1, 15), ["2025Q2", "2025Q3", "2025Q4", "2026Q1"],
     [("2025-04", "2025-06"), ("2025-07", "2025-09"), ("2025-10", "2025-12"), ("2026-01", "2026-03")],
     [105.0, 108.0, 111.0, 202.0]),
    (date(2026, 6, 30), ["2025Q3", "2025Q4", "2026Q1", "2026Q2"],
     [("2025-07", "2025-09"), ("2025-10", "2025-12"), ("2026-01", "2026-03"), ("2026-04", "2026-06")],
     [108.0, 111.0, 202.0, 205.0]),
])
def test_steo_quarters_use_real_calendar_months(today, labels, month_spans, means):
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
    assert [c["forecast"] for c in cols] == [False, False, False, False, False, True]
    assert energy._quarter_months(2026, 3) == ["2026-10", "2026-11", "2026-12"]


def test_steo_loader_drops_malformed_periods():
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
    """季度/年度均值与修订考古须月份齐全：缺月返回 None，考古行给出「月份不齐」。"""
    from sections import energy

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
        cur.execute(f"DELETE FROM {table} WHERE period = ?", (f"{y}-{today.month:02d}",))
    conn.commit()
    try:
        cols_by_lbl = {col["label"]: col for col in energy._steo_periods(energy._load_steo(cur), [s0, s1], today)}
        assert cols_by_lbl[q_label]["bal"] is None and cols_by_lbl[f"{y} 年"]["bal"] is None
        assert cols_by_lbl[f"{y} 年"]["oecd"] is None
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    sec = html_out[html_out.index("id='en-steo'"):html_out.index("id='s10'")]
    assert "—(年度月份不齐)" in sec and "基本持平" not in sec and "缺口收紧" not in sec
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary["energy"]["steo_global_balance_mmbd"][f"{y} 年"] is None


def test_energy_steo_history_baseline_and_zero_noise(tmp_path, runtime_root, energy_console):
    """验证纯 STEO 极简纯物理布局：
    - 主屏直出 6 张全史至预测折线图（全球总账 4 张 + 供给/需求阵营 2 张）及 1 行历史 OECD 库存高低点与可用天数注记；
    - 顶部 4 张全球 KPI 卡并列呈现今明两年供需差、OPEC 余能与 OECD 库存跨年变化，诊断条提示次年转过剩；
    - §九 彻底移除美国 EIA 周报 WPSR，不重复铺海运油轮表，亦彻底屏蔽 BDTI/乌债 与 §八 台湾 MOF 成品油/石脑油/LNG/TWSE 6505 台塑化。"""
    db, rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    _seed_full_energy(cur)
    y = date.today().year
    # 补充 3 个完整历史年度（y-3..y-1）+ 次年（y+1）大幅过剩预测（+3.80，OECD 升至 3120）
    hist_specs = [
        (y - 3, 101.5, 101.0, 2820.0),
        (y - 2, 102.2, 102.8, 2740.0),
        (y - 1, 103.0, 102.9, 2790.0),
        (y + 1, 108.2, 104.4, 3120.0),
    ]
    for yy, p_v, c_v, oc_v in hist_specs:
        for m in range(1, 13):
            p = f"{yy}-{m:02d}"
            cur.execute("INSERT OR REPLACE INTO eia_steo VALUES (?,?,?,?)", ("PAPR_WORLD", p, p_v, "million barrels per day"))
            cur.execute("INSERT OR REPLACE INTO eia_steo VALUES (?,?,?,?)", ("PATC_WORLD", p, c_v, "million barrels per day"))
            cur.execute("INSERT OR REPLACE INTO eia_steo VALUES (?,?,?,?)", ("PASC_OECD_T3", p, oc_v, "million barrels, end-of-period"))

    # 故意放入 BDTI/乌债/海峡港口油轮/§八台湾成品油与台股 6505，检验 §九 彻底隔离不渗入
    for i in range(30):
        day = (date(2026, 11, 12) + timedelta(days=i)).isoformat()
        cur.execute("INSERT INTO freight_daily VALUES ('BDTI', ?, ?)", (day, 1020.0 + i))
        cur.execute("INSERT INTO chokepoints_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (day, "cp3", "Strait of Hormuz", 110, 25, 72, 10, 1, 2, 45, 1e5, 3e4, 5e4, 1e4, 1e3))
        cur.execute("INSERT INTO ports_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (day, "port824", "Ningbo", "China", 120, 40, 20, 28, 5, 1e5, 1e5, 5e4, 2e4, 1e3, 1e4))
    cur.execute("INSERT INTO bond_daily VALUES ('UKRBOND_2029D','2026-12-18',66.0,NULL)")
    cur.execute("INSERT INTO tw_item VALUES ('2026-10', 'X', 'Diesel Fuel', 7.44e8)")
    cur.execute("INSERT INTO tw_item VALUES ('2026-10', 'M', 'Naphtha, Mineral', 1.60e8)")
    cur.execute("INSERT INTO tw_item VALUES ('2026-10', 'M', 'Liquefied Natural Gas', 16.0e8)")
    rem_6505 = "原油價格上漲帶動產品平均售價調漲"
    cur.execute(
        "INSERT INTO tw_revenue_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("2026-11", "TWSE", "domestic", "6505", "台塑化", "油電燃氣業",
         71800000.0, 77500000.0, 46800000.0, -7.4, 53.4, None, None, None, rem_6505, 1, "2026-12-11"),
    )
    rh_6505 = hashlib.sha1(rem_6505.strip().encode("utf-8")).hexdigest()[:16]
    cur.execute(
        "INSERT INTO tw_remark_labels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"6505_{rh_6505}", "6505", "台塑化", "油電燃氣業", 0, rh_6505, 1, "2026-11", rem_6505,
         0, "cost_pass", "", 0, "none", "原油上涨带动售价调涨", 0, "test", "2026-12-11"),
    )
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]

    # 彻底零价格噪音、零美国周报、零海运重复表、零台湾下游/台股联动
    for banned in (
        "BDTI", "BCTI", "乌克兰 2029", "美湾 3-2-1", "期货期限结构", "PAJ",
        "id='en-weekly'", "展开美国 EIA 周报全球锚核验", "美国商业原油(剔SPR)",
        "美国战略储备(SPR)", "美国原油净进口", "美国原油产量", "en-fq-",
        "车用汽油", "馏分油(柴油)", "库欣(WTI 交割地)", "炼厂开工",
        "霍尔木兹海峡 · 油轮", "中国 8 大油气港 · 油轮挂靠", "曼德海峡",
        "台湾成品油", "台湾 MOF 成品油", "轻油/石脑油进口", "液化天然气(LNG)进口",
        "6505", "台塑化", "油電燃氣業", "塑膠工業", "台股炼化", "东亚炼化", "§八.2",
    ):
        assert banned not in sec, banned

    main_sec = re.sub(r"<details\b[^>]*>.*?</details>", "", sec, flags=re.S)
    # 主屏直出：按月全史至预测折线图（历史起点 → 预测区阴影，全球总账 4 张 + 结构博弈 2 张）+ 今明两年 KPI + 次年转过剩徽章
    for fn in ("eia_steo_supply_demand.svg", "eia_steo_balance.svg",
               "eia_steo_opec_spare.svg", "eia_steo_oecd_stocks.svg",
               "eia_steo_supply_blocs.svg", "eia_steo_demand_blocs.svg"):
        assert f"charts/{fn}" in main_sec
        svg_txt = (tmp_path / "charts" / fn).read_text(encoding="utf-8")
        assert f"{y + 1}-12" in svg_txt
        assert "预测(" in svg_txt
    sd_svg = (tmp_path / "charts" / "eia_steo_supply_demand.svg").read_text(encoding="utf-8")
    assert f"{y - 3}-01" in sd_svg and "108.2" in sd_svg and "104.4" in sd_svg
    oecd_svg = (tmp_path / "charts" / "eia_steo_oecd_stocks.svg").read_text(encoding="utf-8")
    assert f"{y - 3}-01" in oecd_svg and "3,120" in oecd_svg and "3k" not in oecd_svg

    # 冗余的 6 列总平衡表与历史年度基线表均已移除，页面只留 OECD 历史区间 1 行注记，summary 仍保留 steo_history_annual
    assert "百万桶/日（库存为百万桶）" not in sec and "id='en-steo-hist'" not in sec
    assert "2,740" in main_sec and "2,820" in main_sec and "历史年末 OECD 商业库存区间" in main_sec
    assert f"STEO {y + 1} 年供需差" in main_sec and "+3.80 百万桶/日" in main_sec
    assert f"→ {y + 1} 年 3,120 (+360)" in main_sec
    assert "次年转过剩 +3.80" in main_sec
    assert len(re.findall(r"class='en-kpi(?:'| )", sec)) == 4
    assert len(re.findall(r"<details\b", sec)) == 1

    en = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["energy"]
    assert en["steo_oecd_next_mmb"] == pytest.approx(3120.0)
    assert set(en["steo_history_annual"]) == {f"{y - 3} 年", f"{y - 2} 年", f"{y - 1} 年"}
    assert en["steo_history_annual"][f"{y - 2} 年"]["bal"] == pytest.approx(-0.6)
    assert en["steo_history_annual"][f"{y - 2} 年"]["oecd"] == pytest.approx(2740.0)
    for dropped in (
        "weekly_as_of", "crude_ex_spr_days", "crude_pct_5y", "crude_prod_mmbd",
        "crude_net_imports_mmbd", "spr_mmb", "spr_d4_mmb",
        "distillate_pct_5y", "refinery_util_pct",
        "maritime_bdti", "geo_ukr_2029_price", "crack_321_usd",
        "maritime_hormuz_tankers_14d", "maritime_hormuz_pct", "maritime_cn_oil_ports_30d",
        "tw_oil_as_of", "tw_refined_exp_100m_usd", "tw_refined_exp_yoy_pct",
        "tw_naphtha_imp_100m_usd", "tw_lng_imp_100m_usd",
        "twse_oil_ym", "twse_6505_yoy_pct", "twse_6505_rev_yi_ntd",
    ):
        assert dropped not in en, dropped


def test_energy_pure_physical_regime_banner_rules():
    """验证纯物理 STEO 诊断条与 4 项全球 KPI 规则：结构性紧缺 / 全球供过于求 / 次年转向。"""
    from sections import energy

    today = date(2026, 12, 28)
    # 1. 结构性紧缺 + OPEC 几无余能 + 次年转过剩预警
    m1 = {
        "steo_global_balance_mmbd": {"2026 年": -0.6, "2027 年": 3.8},
        "steo_rev_balance_mmbd": {"2026 年": -0.25},
        "steo_opec_spare_mmbd": 1.7,
        "steo_oecd_stocks_mmb": 2795.0,
        "steo_oecd_next_mmb": 3120.0,
    }
    h1, v1 = energy._render_regime_banner(m1, today)
    assert "结构性紧缺 · OPEC 几无余能" in v1
    assert "STEO修订收紧 -0.25" in h1 and "OPEC余能极薄 1.7" in h1 and "次年转过剩 +3.80" in h1
    k1 = energy._render_kpi_row(m1, today)
    assert len(re.findall(r"class='en-kpi(?:'| )", k1)) == 4
    assert "STEO 2026 年供需差" in k1 and "STEO 2027 年供需差" in k1 and "+3.80 百万桶/日" in k1
    assert "→ 2027 年 3,120 (+325)" in k1

    # 2. STEO 全球供过于求 + 次年转紧缺
    m2 = {
        "steo_global_balance_mmbd": {"2026 年": 0.9, "2027 年": -0.8},
        "steo_rev_balance_mmbd": {"2026 年": 0.30},
        "steo_opec_spare_mmbd": 4.4,
    }
    h2, v2 = energy._render_regime_banner(m2, today)
    assert "STEO 全球供过于求" in v2 and "短紧长松" not in v2 and "疑似船期假去库" not in h2
    assert "STEO过剩扩大 +0.30" in h2 and "OPEC余能厚 4.4" in h2
    assert "次年转紧缺 -0.80" in h2
    # 无 STEO 平衡数据时诊断条与 KPI 均不渲染
    assert energy._render_regime_banner({}, today) == ("", "")
    assert energy._render_kpi_row({}, today) == ""


def test_steo_monthly_charts_historical_start_shade_and_partial_failure_cleanup(tmp_path, monkeypatch, runtime_root, energy_console):
    """验证 STEO 按月折线图以最早历史月作起点、右侧阴影标预测区，且渲染中途异常不留孤儿 SVG。"""
    from sections import energy
    from tp import charts

    steo = {"PAPR_WORLD": {}, "PATC_WORLD": {}, "COPS_OPEC": {}, "PASC_OECD_T3": {}}
    for y in range(2018, 2028):
        for m in range(1, 13):
            p = f"{y}-{m:02d}"
            steo["PAPR_WORLD"][p] = 98.0 + (y - 2018) * 1.1 + (0.2 if m % 2 else -0.2)
            steo["PATC_WORLD"][p] = 99.0 + (y - 2018) * 0.6
            steo["COPS_OPEC"][p] = 4.0 if y == 2020 else (0.5 if y == 2026 else 2.2)
            steo["PASC_OECD_T3"][p] = 2750.0 + (y - 2018) * 40.0

    figs = energy._render_steo_charts(steo, ["2026-12-09"], date(2026, 12, 30), tmp_path)
    assert len(figs) == 4
    for fname in ("eia_steo_supply_demand.svg", "eia_steo_balance.svg",
                  "eia_steo_opec_spare.svg", "eia_steo_oecd_stocks.svg"):
        txt = (tmp_path / fname).read_text(encoding="utf-8")
        assert "2018-01" in txt and "2027-12" in txt
        assert "预测(2026-12 起)" in txt and "rgba(37,99,235,0.07)" in txt
        assert "上月(" not in txt   # 无跨月快照时不画上月虚线
    assert "3k" not in (tmp_path / "eia_steo_oecd_stocks.svg").read_text(encoding="utf-8")
    assert "0 平衡" in (tmp_path / "eia_steo_balance.svg").read_text(encoding="utf-8")
    assert "2.0 警戒" in (tmp_path / "eia_steo_opec_spare.svg").read_text(encoding="utf-8")
    assert "3.5 缓冲" in (tmp_path / "eia_steo_opec_spare.svg").read_text(encoding="utf-8")

    # 有跨月旧快照时：叠画上月虚线，纵轴自动容纳修订极值且不改变横轴范围
    prev_steo = {
        sid: {p: (v - 1.5 if p >= "2027-01" else v) for p, v in mp.items()}
        for sid, mp in steo.items()
    }
    prev_steo["PASC_OECD_T3"] = {p: (v - 120.0 if p >= "2027-01" else v) for p, v in steo["PASC_OECD_T3"].items()}
    prev_dir = tmp_path / "with_prev"
    prev_dir.mkdir()
    figs_prev = energy._render_steo_charts(
        steo, ["2026-11-12", "2026-12-09"], date(2026, 12, 30), prev_dir,
        prev_steo=prev_steo, prev_snap="2026-11-12",
    )
    assert len(figs_prev) == 4
    sd_prev = (prev_dir / "eia_steo_supply_demand.svg").read_text(encoding="utf-8")
    assert "虚线=上月(2026-11)" in sd_prev and 'stroke="#93c5fd"' in sd_prev and 'stroke="#fca5a5"' in sd_prev
    for fname in ("eia_steo_balance.svg", "eia_steo_opec_spare.svg", "eia_steo_oecd_stocks.svg"):
        txt = (prev_dir / fname).read_text(encoding="utf-8")
        assert "最新(2026-12)" in txt and "上月(2026-11)" in txt and 'stroke="#9ca3af"' in txt

    # 旧库未回填 PAPR_OPEC 时，供给阵营图优雅回退到 COPR_OPEC 并标注「OPEC 原油」
    fb_steo = {
        "PAPR_NONOPEC": {f"2026-{m:02d}": 70.0 + m * 0.1 for m in range(1, 13)},
        "COPR_OPEC": {f"2026-{m:02d}": 27.0 + m * 0.1 for m in range(1, 13)},
    }
    fb_dir = tmp_path / "fallback_opec"
    fb_dir.mkdir()
    fb_figs = energy._render_steo_charts(fb_steo, ["2026-12-09"], date(2026, 12, 30), fb_dir)
    assert any("eia_steo_supply_blocs.svg" in h for h in fb_figs)
    assert "OPEC 原油" in (fb_dir / "eia_steo_supply_blocs.svg").read_text(encoding="utf-8")

    # 模拟 _render_steo 写完部分图后抛异常：_cleanup_charts 必须清掉残留 eia_*.svg
    db, _rc = energy_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_full_energy(conn.cursor())
    orig_render = energy._render_steo

    def half_boom(cur, st, sn, td, charts_dir=None):
        (tmp_path / "eia_steo_partial.svg").write_text("<svg/>", encoding="utf-8")
        raise RuntimeError("mid-render error")

    monkeypatch.setattr(energy, "_render_steo", half_boom)
    try:
        html_frags, _meta = energy.render_energy(conn, {}, charts_dir=tmp_path)
    finally:
        monkeypatch.setattr(energy, "_render_steo", orig_render)
        conn.close()
    assert "本次渲染失败(RuntimeError)" in "".join(html_frags)
    assert not list(tmp_path.glob("eia_*.svg"))

    # 回归韩国默认调用形态（不传新关键字参数时末端标注仍为 YYYY-MM）
    kr_out = tmp_path / "kr_compat.svg"
    assert charts.tenday_lines_chart(
        {"暂报": [("2025-01-31", 500.0), ("2025-02-28", 520.0)],
         "确报": [("2025-01-31", 505.0), ("2025-02-28", 525.0)]},
        "韩国出口月度:暂报 vs 确报(亿美元)", kr_out,
    )
    assert "2025-02" in kr_out.read_text(encoding="utf-8")


def test_steo_wasde_minimal_layout_movers_scale_oecd_pct_and_quiet_fold(tmp_path, runtime_root, energy_console):
    """验证原油版极简 WASDE 布局：
    1. 主屏零横滚：不再铺 12 月横滚大表；顶部修订考古为 2 行年度总账 + 1 行大变动点名 #en-steo-movers（微调静音）；
    2. 供需增量天平 #en-steo-scale 一行对比供给增量 vs 需求增量 → 净收紧/转松；OECD KPI 卡片附历史分位 %；
    3. 沙特仅含历史实盘月：主表角色栏附最新实盘月读数，且 #en-steo-movers 也能捕获其实盘回溯大修；
    4. 底部 24 月折叠表：单快照仅显干净单月数值（无红绿月环比 class='en-m-d'），双快照对 |Δ|<0.05 弱化为 ·、≥0.15 加粗。"""
    from sections import energy

    db, rc = energy_console
    y = date.today().year
    s0, s1 = f"{y}-11-10", f"{y}-12-09"
    months_24 = [f"{yy}-{m:02d}" for yy in (y, y + 1) for m in range(1, 13)]
    win12, fc_from = energy._steo_month_window(
        {"PAPR_WORLD": {m: 100.0 for m in months_24}}, [s1], date(y, 12, 30), back=4, ahead=7,
    )
    assert fc_from == f"{y}-12" and len(win12) == 12
    assert win12[0] == f"{y}-08" and win12[-1] == f"{y + 1}-07"

    # 1. 双快照实库：造 2026→2027 供给+4.00 vs 需求+1.50（净转松 +2.50）；中国 2027 全年上修 +0.30、沙特 y-10 下修 -0.35、
    #    巴西仅微小抖动 +0.02（须被降噪弱化为 ·），全球消费在 y+1-02 单月上修 +0.50（触发单月最大供需差修订 -0.50）
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    # 写入 24 个历史月 OECD 商业库存高于当前值（当前 2700 处于 0% 极低分位 → 触发 en-kpi--alert）
    for hy in (y - 2, y - 1):
        for mm in range(1, 13):
            cur.execute("INSERT INTO eia_steo VALUES (?,?,?,?)",
                        ("PASC_OECD_T3", f"{hy}-{mm:02d}", 2900.0 + mm * 5.0, "million barrels, end-of-period"))
    for m in months_24:
        is_next = m.startswith(f"{y + 1}-")
        for sid, v0, v1, unit in (
            ("PAPR_WORLD", 106.0 if is_next else 102.0, 106.0 if is_next else 102.0, "million barrels per day"),
            ("PATC_WORLD", 104.5 if is_next else 103.0,
             (105.0 if m == f"{y + 1}-02" else (104.5 if is_next else 103.0)), "million barrels per day"),
            ("COPS_OPEC", 3.5, 3.5, "million barrels per day"),
            ("PASC_OECD_T3", 2700.0, 2700.0, "million barrels, end-of-period"),
            ("PAPR_OPEC", 34.5 if is_next else 32.0, 34.5 if is_next else 32.0, "million barrels per day"),
            ("PAPR_NONOPEC", 71.5 if is_next else 70.0, 71.5 if is_next else 70.0, "million barrels per day"),
            ("PATC_NON_OECD", 58.0 if is_next else 57.0, 58.0 if is_next else 57.0, "million barrels per day"),
            ("PATC_OECD", 46.5 if is_next else 46.0, 46.5 if is_next else 46.0, "million barrels per day"),
            ("PATC_CH", 16.5 if is_next else 16.2, (16.8 if is_next else 16.2), "million barrels per day"),
            ("PAPR_BR", 4.10, 4.12, "million barrels per day"),
        ):
            cur.execute("INSERT INTO eia_steo_vintage VALUES (?,?,?,?,?)", (s0, sid, m, v0, unit))
            cur.execute("INSERT INTO eia_steo_vintage VALUES (?,?,?,?,?)", (s1, sid, m, v1, unit))
            cur.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", (sid, m, v1, unit))
    # 沙特仅写历史实盘月（至 y-10，y-10 回溯下修 -0.35）
    for mm in range(1, 11):
        m = f"{y}-{mm:02d}"
        sa0 = 9.20
        sa1 = 8.85 if mm == 10 else 9.20
        cur.execute("INSERT INTO eia_steo_vintage VALUES (?,?,?,?,?)", (s0, "COPR_SA", m, sa0, "million barrels per day"))
        cur.execute("INSERT INTO eia_steo_vintage VALUES (?,?,?,?,?)", (s1, "COPR_SA", m, sa1, "million barrels per day"))
        cur.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("COPR_SA", m, sa1, "million barrels per day"))
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    sec = html_out[html_out.index("id='energy'"):html_out.index("id='s10'")]
    main_sec = re.sub(r"<details\b[^>]*>.*?</details>", "", sec, flags=re.S)
    # 主屏零横滚：不再放 12 月大表；顶部含 1 行大变动点名 #en-steo-movers
    assert "id='en-steo-rev'" in main_sec and "id='en-steo-movers'" in main_sec
    assert "id='en-steo-rev-m'" not in sec and "id='en-steo-drivers-m'" not in sec
    assert "本期主要变动来源" in main_sec
    assert "沙特" in main_sec and "-0.35" in main_sec
    assert "中国" in main_sec and "+0.30" in main_sec
    assert f"单月最大供需差修订 {str(y + 1)[2:]}-02" in main_sec and "-0.50" in main_sec
    # 微调 < 0.10 的巴西被点名静音，且 24 月折叠表里 |Δ|=0.02 < 0.05 弱化为 ·
    movers_line = main_sec[main_sec.index("id='en-steo-movers'"):main_sec.index("</p>", main_sec.index("id='en-steo-movers'"))]
    assert "巴西" not in movers_line
    # OECD KPI 历史分位 0% 亮红告警
    assert "历史分位 0%" in main_sec and "en-kpi--alert" in main_sec
    # 供需增量天平 #en-steo-scale 准确算净转松
    assert "id='en-steo-scale'" in main_sec
    assert f"{y + 1} 年供需增量天平" in main_sec and "OPEC +2.50 / 非OPEC +1.50" in main_sec
    assert "非OECD +1.00 / OECD +0.50" in main_sec and "净转松" in main_sec
    assert f"仅实盘月 · 最新 {y}-10: 8.85" in main_sec
    # 底部唯一折叠块为近 24 个月完整逐月表，含降噪 · 与加粗大修订
    assert len(re.findall(r"<details\b", sec)) == 1
    assert f"展开分国别逐月产需与修订明细（{y}-01 至 {y + 1}-12，共 24 个月 · 含单月修订 Δ）" in sec
    fold_sec = sec[sec.index("<details"):]
    assert "<span class='s6-dt-0'>·</span>" in fold_sec
    assert "<strong>-0.35</strong>" in fold_sec and "<strong>+0.30</strong>" in fold_sec
    en = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))["energy"]
    assert en["steo_oecd_pct"] == 0.0
    assert en["steo_rev_monthly_balance_mmbd"][f"{y + 1}-02"] == pytest.approx(-0.5)
    assert en["steo_countries"]["COPR_SA"] == {"latest_actual_month": f"{y}-10", "latest_actual": 8.85}

    # 2. 单快照模式：底部 24 月折叠表仅显干净单月数值，彻底无红绿月环比次行（class='en-m-d' 不出现）
    single_dir = tmp_path / "single"
    conn2 = sqlite3.connect(":memory:")
    conn2.executescript(db.SCHEMA)
    cur2 = conn2.cursor()
    for m_idx, m in enumerate(months_24):
        cur2.execute("INSERT INTO eia_steo_vintage VALUES (?,?,?,?,?)", (s1, "PAPR_WORLD", m, 102.0, "million barrels per day"))
        cur2.execute("INSERT INTO eia_steo_vintage VALUES (?,?,?,?,?)", (s1, "PATC_WORLD", m, 103.0, "million barrels per day"))
        cur2.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("PAPR_WORLD", m, 102.0, "million barrels per day"))
        cur2.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("PATC_WORLD", m, 103.0, "million barrels per day"))
        cur2.execute("INSERT INTO eia_steo VALUES (?,?,?,?)", ("PATC_IN", m, 5.5 + m_idx * 0.1, "million barrels per day"))
    conn2.commit()
    try:
        _, html_single = _build(rc, runtime_root, single_dir, conn2)
    finally:
        conn2.close()
    s_sec = html_single[html_single.index("id='energy'"):html_single.index("id='s10'")]
    assert "class='en-m-d'" not in s_sec and "月环比" not in s_sec
    assert "仅展示各月客观水平" in s_sec and "展开分国别逐月产需明细" in s_sec
    # 3. 全部微调（<0.10）时点名行输出静默提示
    quiet_html, _ = energy._render_revision_movers_note(
        {"PAPR_WORLD": {f"{y}-12": 102.02}, "PATC_WORLD": {f"{y}-12": 103.00}},
        {"PAPR_WORLD": {f"{y}-12": 102.00}, "PATC_WORLD": {f"{y}-12": 103.00}},
        [f"{y}-12"], lambda *_a: None, s0, s1, y, y + 1,
    )
    assert "本期分国别与单月均为微调" in quiet_html
