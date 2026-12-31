"""§九 中国海关月报独立板块（sections/china/）与 tp-verify chinacustoms 回归单测。"""
import json
import sqlite3
import sys

import pytest


def _load_console(load_reality_console):
    return load_reality_console("rc_china_console_mod")


def _build(rc, runtime_root, tmp_path, conn):
    rc.ROOT = tmp_path
    rc.CHARTS = tmp_path / "charts"
    rc.DATA = tmp_path / "data"
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    rc.build(conn, cfg)
    html_out = (tmp_path / "index.html").read_text(encoding="utf-8")
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    return html_out, summary


def _seed_china(conn):
    """构造含 2019 变体、单位切换、2020-02 合并期、2024-09/10 缺页、溢出 NULL 与量价背离的合成库。"""
    cur = conn.cursor()
    months = [
        "2019-11", "2020-02", "2021-11", "2022-11", "2023-11",
        "2024-08", "2024-11", "2025-10", "2025-11", "2026-09", "2026-10", "2026-11",
    ]
    for i, m in enumerate(months):
        ps = "2020-01" if m == "2020-02" else m
        cur.execute(
            "INSERT INTO cn_bulletin_issue VALUES (?,?,?,?,?,?)",
            (m, ps, m, f"{m}-20", '{"1B":"US$ million"}', 19),
        )
        exp_m = 300000.0 + i * 10000.0
        imp_m = 220000.0 + i * 8000.0
        extra = json.dumps({
            "unit": "USD_M", "bal": exp_m - imp_m,
            "yoy_exp": 12.5, "yoy_imp": 18.0, "mom_exp": 3.2, "mom_imp": 2.1,
        })
        cur.execute(
            "INSERT INTO partner_monthly VALUES (?,?,?,?,?,?,?)",
            ("CN", m, exp_m, imp_m, None, None, extra),
        )
        # 贸易伙伴与集团
        for p, kind, eu, iu, ye, yi in (
            ("ASEAN", "aggregate", exp_m * 0.2e6, imp_m * 0.15e6, 20.0, 15.0),
            ("EU", "aggregate", exp_m * 0.14e6, imp_m * 0.1e6, 10.0, 5.0),
            ("United States", "country", exp_m * 0.15e6, imp_m * 0.08e6, -5.0, 4.0),
            ("Viet Nam", "country", exp_m * 0.1e6, imp_m * 0.06e6, 25.0, 30.0),
            ("Taiwan, China", "country", exp_m * 0.05e6, imp_m * 0.12e6, 18.0, 22.0),
            ("Japan", "country", exp_m * 0.7e6, imp_m * 0.74e6, 8.0, 10.0),
        ):
            cur.execute(
                "INSERT INTO cn_partner_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
                (m, p, kind, "Asia", eu, iu, eu * 10, iu * 10, ye, yi),
            )
        # HS2 两位章
        for hs, nm, eu, iu, ye, yi in (
            ("85", "Electrical machinery", exp_m * 0.4e6, imp_m * 0.35e6, 25.0, 30.0),
            ("84", "Machinery", exp_m * 0.3e6, imp_m * 0.25e6, 15.0, 20.0),
            ("74", "Copper", exp_m * 0.1e6, imp_m * 0.15e6, 39.0, 12.0),
            ("27", "Mineral fuels", exp_m * 0.2e6, imp_m * 0.25e6, 10.0, 45.0),
        ):
            cur.execute(
                "INSERT INTO cn_hs2_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
                (m, hs, 2, nm, eu, eu * 10, iu, iu * 10, ye, yi),
            )
        # 监管方式
        cur.execute(
            "INSERT INTO cn_regime_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
            (m, "Ordinary Trade", exp_m * 0.65e6, exp_m * 6.5e6, imp_m * 0.6e6, imp_m * 6e6, 15.0, 14.0, 20.0, 18.0),
        )
        cur.execute(
            "INSERT INTO cn_regime_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
            (m, "Processing with Imported Materials", exp_m * 0.2e6, exp_m * 2e6, imp_m * 0.25e6, imp_m * 2.5e6, 22.0, 20.0, 45.0, 35.0),
        )
        # 企业主体（2026-11 无溢出）
        cur.execute(
            "INSERT INTO cn_enttype_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (m, "exp", "Ordinary Trade", 1e12, 1e11, 3e11, 6e11, 0.0, None, None, None, 15.0, 8.0, 12.0, 20.0, 0.0),
        )
        cur.execute(
            "INSERT INTO cn_enttype_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (m, "imp", "Ordinary Trade", 8e11, 2e11, 2.5e11, 3.5e11, 0.0, None, None, None, 18.0, 10.0, 15.0, 25.0, 0.0),
        )
        # 原油进口：2019 用旧变体名 Crude petroleum oil；2026-11 量微跌(-2%)但价暴涨(+60%)
        crude_nm = "Crude petroleum oil" if m.startswith("2019") else "Crude petroleum oils"
        crude_q = 4900.0 if m == "2026-11" else 5000.0
        crude_p_per_t = 800.0 if m == "2026-11" else 500.0
        cur.execute(
            "INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (m, "imp", crude_nm, 1, "10000T", crude_q, crude_q * 1e4 * crude_p_per_t,
             crude_q * 10, crude_q * 1e5 * crude_p_per_t,
             -2.0 if m == "2026-11" else 1.0, 56.8 if m == "2026-11" else 5.0, None),
        )
        # 集成电路出口：2019 用 MN，之后切为 100MN（验证单位自动归一！）
        ic_unit = "MN" if m.startswith("2019") else "100MN"
        ic_qty = 20000.0 if ic_unit == "MN" else (200.0 if m != "2026-11" else 220.0)
        ic_p = 1.8 if m == "2026-11" else 1.0
        ic_norm = ic_qty * (1e6 if ic_unit == "MN" else 1e8)
        cur.execute(
            "INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (m, "exp", "Electronic integrated circuits", 1, ic_unit, ic_qty, ic_norm * ic_p,
             ic_qty * 10, ic_norm * ic_p * 10,
             10.0 if m == "2026-11" else 3.0, 98.0 if m == "2026-11" else 5.0, None),
        )
        # 大豆进口（用于跨源互验）
        cur.execute(
            "INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (m, "imp", "Soya beans", 2, "10000T", 610.0 if m == "2026-11" else 800.0,
             (610.0 * 1e4 * 550.0) if m == "2026-11" else (800.0 * 1e4 * 480.0),
             6100.0, 3e10, -23.8 if m == "2026-11" else 2.0, -12.6 if m == "2026-11" else 1.0, None),
        )
        # 钢材出口（以价换量样本：量+15%，价-20%）
        st_q = 1150.0 if m == "2026-11" else 1000.0
        st_p = 640.0 if m == "2026-11" else 800.0
        cur.execute(
            "INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (m, "exp", "Products, of steel or iron", 2, "10000T", st_q, st_q * 1e4 * st_p,
             st_q * 10, st_q * 1e5 * st_p, 15.0 if m == "2026-11" else 0.0, -8.0 if m == "2026-11" else 0.0, None),
        )

    # 伙伴 × HS2（制造 HS74 对美崩塌 -80% 与 HS85 对越激增 +120%）
    for m, us_74, vn_85 in (("2025-11", 10e8, 5e8), ("2026-10", 8e8, 9e8), ("2026-11", 2e8, 11e8)):
        cur.execute("INSERT INTO cn_partner_hs_monthly VALUES (?,?,?,?,?,?)",
                    (m, "exp", "United States", "74", us_74, us_74 * 10))
        cur.execute("INSERT INTO cn_partner_hs_monthly VALUES (?,?,?,?,?,?)",
                    (m, "exp", "Viet Nam", "85", vn_85, vn_85 * 10))
        cur.execute("INSERT INTO cn_partner_hs_monthly VALUES (?,?,?,?,?,?)",
                    (m, "imp", "Taiwan, China", "85", 20e8 if m == "2026-11" else 15e8, 200e8))

    # 省区、商品×监管方式、年度总值
    cur.execute("INSERT INTO cn_location_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("2026-11", "importer", "Guangdong Province", None, 900e8, 9000e8, 550e8, 5500e8, 20.0, 35.0))
    cur.execute("INSERT INTO cn_commodity_regime_monthly VALUES (?,?,?,?,?,?,?,?,?)",
                ("2026-11", "imp", "Electronic integrated circuits", "processing", "100MN", 1000.0, 2700e8, 5.0, 60.0))
    cur.execute("INSERT INTO cn_commodity_regime_monthly VALUES (?,?,?,?,?,?,?,?,?)",
                ("2026-11", "imp", "Electronic integrated circuits", "ordinary", "100MN", 800.0, 1800e8, 3.0, 40.0))
    cur.execute("INSERT INTO cn_annual VALUES (?,?,?,?,?,?,?,?,?)",
                (2025, 6e6, 3.5e6, 2.5e6, 1.0e6, 6.0, 7.0, 4.0, "2026-11"))
    # 台湾镜像与美豆跨源样本
    cur.execute("INSERT INTO partner_monthly VALUES (?,?,?,?,?,?,?)",
                ("TW", "2026-11", 50000.0, 40000.0, 12500.0, 15000.0, "{}"))
    cur.execute("INSERT INTO fgis_weekly VALUES (?,?,?,?)",
                ("2026-11-12", "SOYBEANS", "CHINA", 1000000.0))
    conn.commit()


def test_china_section_empty_db_degrades_gracefully(tmp_path, runtime_root, load_reality_console):
    """空库下 §九 中国海关优雅降级：零异常、零孤儿 cnc_*.svg、summary 不含 china_customs。"""
    db, rc = _load_console(load_reality_console)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    try:
        html_out, summary = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    assert "id='china'" in html_out
    assert "中国海关月报待采集" in html_out
    assert list((tmp_path / "charts").glob("cnc_*.svg")) == []
    assert summary["sections_status"]["china_rendered"] is True
    assert "china_customs" not in summary


def test_china_section_renders_vp_mom_collapse_and_summary(tmp_path, runtime_root, load_reality_console):
    """完整数据渲染验证：量价精确恒等分解、单位归一、环比矩阵、崩塌榜、跨源互验与零 HTML summary。"""
    db, rc = _load_console(load_reality_console)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_china(conn)
    try:
        html_out, summary = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    assert html_out.index("id='eastasia'") < html_out.index("id='china'") < html_out.index("id='s10'")
    sec = html_out[html_out.index("id='china'"):html_out.index("id='s10'")]
    for aid in ("cn-total", "cn-mom", "cn-imp-vp", "cn-exp-vp", "cn-partner", "cn-cross"):
        assert f"id='{aid}'" in sec
    # 供需量价象限与巨幅价格波动标记
    assert "价涨量缩" in sec          # 原油量-2%、价+60%
    assert "⚡ 暴涨" in sec            # 原油/IC 价同比≥30%
    assert "量价齐升" in sec          # 集成电路量+10%、价+80%
    assert "以价换量" in sec          # 钢材量+15%、价-20%
    # 伙伴×HS2 崩塌与激增
    assert "74 铜及制品" in sec and "美国" in sec
    assert "85 电机电气(含芯片)" in sec and "越南" in sec
    # 跨源与后台折叠
    assert "粮食链互验" in sec and "东亚双边镜像差" in sec
    assert "重点省区外贸" in sec and "重点商品 × 监管方式" in sec
    # 图表全部落盘且被 HTML 引用（零孤儿/零缺失）
    svgs = sorted(p.name for p in (tmp_path / "charts").glob("cnc_*.svg"))
    assert "cnc_total_exp_imp.svg" in svgs
    assert "cnc_imp_crude_vp.svg" in svgs
    assert "cnc_exp_ic_vp.svg" in svgs
    for name in svgs:
        assert f"charts/{name}" in html_out

    # summary.json 纯结构化零 HTML，验证中点归因 ΔV_qty + ΔV_price == ΔV
    cc = summary["china_customs"]
    assert cc["latest_month"] == "2026-11"
    assert summary["as_of_dates"]["china_customs"] == "2026-11"
    assert "<figure" not in json.dumps(cc, ensure_ascii=False)
    crude = next(x for x in cc["import_volume_price"] if x["key"] == "imp_crude")
    assert crude["yoy_price"] == pytest.approx(60.0, abs=0.5)
    assert crude["yoy_delta_eok"] == pytest.approx(
        crude["yoy_qty_contrib_eok"] + crude["yoy_price_contrib_eok"], abs=0.05
    )
    # 价格贡献远大于量贡献
    assert crude["yoy_price_contrib_eok"] > 100.0 and crude["yoy_qty_contrib_eok"] < 0


def test_china_section_escapes_xss_and_handles_enttype_overflow(tmp_path, runtime_root, load_reality_console):
    """外部表字段注入 XSS 载荷须全部转义；cn_enttype_monthly 溢出 NULL 不得误算。"""
    db, rc = _load_console(load_reality_console)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_china(conn)
    xss = "<script>alert('cn')</script>"
    conn.execute("UPDATE cn_bulletin_issue SET published=? WHERE month='2026-11'", (xss,))
    conn.execute(
        "INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("2026-11", "exp", xss, 99, "10000T", 100.0, 5e8, 1000.0, 5e9, 10.0, 80.0, None),
    )
    conn.execute(
        "INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("2025-11", "exp", xss, 99, "10000T", 90.0, 2.5e8, 900.0, 2.5e9, 0.0, 0.0, None),
    )
    # 模拟 2025-06~09 官方 ### 溢出落为 NULL
    conn.execute(
        "UPDATE cn_enttype_monthly SET poe_ytd_usd=NULL WHERE month='2026-11' AND flow='exp' AND regime='Ordinary Trade'"
    )
    conn.commit()
    try:
        html_out, summary = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    assert xss not in html_out
    assert "&lt;script&gt;alert(&#x27;cn&#x27;)&lt;/script&gt;" in html_out
    assert "本期官方大额格溢出" in html_out
    assert summary["china_customs"]["enttype_summary"]["exp"]["overflow"] is True


def test_china_section_failure_is_isolated_and_cleans_stale_svgs(tmp_path, monkeypatch, runtime_root, load_reality_console):
    """§九 渲染异常仅降级提示并清除 cnc_*.svg，不波及其余章节与 §二 港口图。"""
    db, rc = _load_console(load_reality_console)
    charts_dir = tmp_path / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    stale_cnc = charts_dir / "cnc_stale.svg"
    stale_cnc.write_text("<svg/>", encoding="utf-8")
    keep_port = charts_dir / "cn_bohai_dry.svg"
    keep_port.write_text("<svg/>", encoding="utf-8")

    def boom(conn, cfg, charts_dir=None):
        raise RuntimeError("cn boom")

    monkeypatch.setattr(rc._china, "render_section", boom)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    try:
        html_out, summary = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    assert "中国海关板块本次渲染失败(RuntimeError)" in html_out
    assert "十、生成时钟与数据源发布状态" in html_out
    assert summary["sections_status"]["china_rendered"] is False
    assert not stale_cnc.exists()
    assert keep_port.exists()


def test_verifier_chinacustoms_pass_and_mismatch(runtime_root):
    """tp-verify chinacustoms 守门：正常通过 verified，页数不足或汇总偏差 >2% 标 mismatch。"""
    verify_dir = str(runtime_root / "skills" / "tp-verify")
    if verify_dir not in sys.path:
        sys.path.insert(0, verify_dir)
    import verifier
    from tp import db

    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_china(conn)
    res_ok = verifier._det_chinacustoms(conn)
    assert res_ok["issue|2026-11"]["verdict"] == "verified"

    # 制造伙伴汇总大幅偏离 1B
    conn.execute("UPDATE partner_monthly SET exp_total=100000.0 WHERE country='CN' AND date='2026-11'")
    conn.commit()
    res_bad = verifier._det_chinacustoms(conn)
    assert res_bad["issue|2026-11"]["verdict"] == "mismatch"
    conn.close()
