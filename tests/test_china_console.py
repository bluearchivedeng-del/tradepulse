"""§九 中国海关月报独立板块（sections/china/）与 tp-verify chinacustoms 回归单测。"""
import json
import re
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
        # HS2 两位章（五章合计严格等于 exp_m / imp_m，满足 1B 对账不变式）
        for hs, nm, eu, iu, ye, yi in (
            ("85", "Electrical machinery", exp_m * 0.38e6, imp_m * 0.35e6, 25.0, 30.0),
            ("84", "Machinery", exp_m * 0.30e6, imp_m * 0.25e6, 15.0, 20.0),
            ("74", "Copper", exp_m * 0.10e6, imp_m * 0.15e6, 39.0, 12.0),
            ("27", "Mineral fuels", exp_m * 0.20e6, imp_m * 0.20e6, 10.0, 45.0),
            ("71", "Precious metals", exp_m * 0.02e6, imp_m * 0.05e6, 12.0, 88.0),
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

    # 伙伴 × HS2（制造 HS74 对美崩塌 -80%、HS85 对越激增 +120%、以及应被剔除的 HS89 偶发船单）
    for m, us_74, vn_85, au_89 in (
        ("2025-11", 10e8, 5e8, 15e8),
        ("2026-10", 8e8, 9e8, 1e8),
        ("2026-11", 2e8, 11e8, 0.1e8),
    ):
        cur.execute("INSERT INTO cn_partner_hs_monthly VALUES (?,?,?,?,?,?)",
                    (m, "exp", "United States", "74", us_74, us_74 * 10))
        cur.execute("INSERT INTO cn_partner_hs_monthly VALUES (?,?,?,?,?,?)",
                    (m, "exp", "Viet Nam", "85", vn_85, vn_85 * 10))
        cur.execute("INSERT INTO cn_partner_hs_monthly VALUES (?,?,?,?,?,?)",
                    (m, "exp", "Australia", "89", au_89, au_89 * 10))
        cur.execute("INSERT INTO cn_partner_hs_monthly VALUES (?,?,?,?,?,?)",
                    (m, "imp", "Taiwan, China", "85", 20e8 if m == "2026-11" else 15e8, 200e8))

    # SITC G1/G2、六大洲、无数量重磅品与 TradeNow 跨源
    cur.execute("INSERT INTO cn_sitc_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("2026-11", "G1", 1, "PRIMARY PRODUCTS", 190e8, 1900e8, 1100e8, 11000e8, 15.0, 14.0))
    cur.execute("INSERT INTO cn_sitc_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("2026-11", "G2", 1, "MANUFACTURES", 4100e8, 41000e8, 2000e8, 20000e8, 25.0, 40.0))
    cur.execute("INSERT INTO cn_partner_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("2026-11", "Latin America", "group", None, 310e8, 230e8, 3000e8, 2200e8, 16.8, 19.8))
    cur.execute("INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                ("2026-11", "exp", "Garments and clothing accessories", 10, None, None, 127e8, None, 1200e8, None, 9.9, None))
    cur.execute("INSERT INTO wto_monthly VALUES (?,?,?)", ("TN_EXP_BOX_CHN", "2025-11", 50000000.0))
    cur.execute("INSERT INTO wto_monthly VALUES (?,?,?)", ("TN_EXP_BOX_CHN", "2026-11", 56000000.0))

    # 雷达去噪测试样本：混装计件 Aircraft（应被过滤）+ 父子重影 Fertilizers/Mineral and chemical fertilizers（只保留 1 条）
    for m, p_f, p_air in (("2025-11", 400.0, 1000.0), ("2026-11", 200.0, 4000.0)):
        cur.execute("INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (m, "imp", "Aircraft", 50, "N", 1000.0, 1000.0 * p_air * 100, 10000.0, 1e10, 0.0, 300.0, "Mechanical and electrical products*"))
        cur.execute("INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (m, "exp", "Fertilizers", 51, "10000T", 400.0, 400.0 * 1e4 * p_f, 4000.0, 1e10, 0.0, -50.0, None))
        cur.execute("INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (m, "exp", "Mineral and chemical fertilizers", 52, "10000T", 395.0, 395.0 * 1e4 * p_f, 3950.0, 1e10, 0.0, -50.0, "Fertilizers"))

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
    # 伙伴×HS2 崩塌与激增（HS89 偶发船单已被剔除）
    assert "74 铜及制品" in sec and "美国" in sec
    assert "85 电机电气(含芯片)" in sec and "越南" in sec
    assert "89 船舶及浮体" not in sec[sec.index("伙伴 × HS2 分市场崩塌与异常激增榜"):sec.index("id='cn-cross'")]
    # 纯价/含结构区分、SITC 二分、无数量重磅大类、六大洲顺逆差与 TradeNow 跨源
    assert "纯价" in sec and "含结构" in sec
    assert "大宗原料 vs 工业制造二分" in sec
    assert "补齐无数量列重磅大类" in sec and "HS71 珠宝贵金属" in sec
    assert "拉丁美洲" in sec and "顺逆差" in sec
    assert "海运物理物量互验" in sec
    # 价格雷达去噪：Aircraft 已剔除、Fertilizers 父子只保留 1 条
    imp_up_names = [x["commodity"] for x in summary["china_customs"]["price_shock_radar"]["imp"]["up"]]
    assert "Aircraft" not in imp_up_names
    exp_dn_names = [x["commodity"] for x in summary["china_customs"]["price_shock_radar"]["exp"]["down"]]
    assert not ("Fertilizers" in exp_dn_names and "Mineral and chemical fertilizers" in exp_dn_names)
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


def test_china_export_yoy_share_column_and_chain_subtotal(tmp_path, runtime_root, load_reality_console):
    """九.4 量价表「占出口同比增量」列：份额 = 该品同比Δ ÷ 出口总量同比Δ，表底总量/算力链汇总行；九.3 进口表不加列。"""
    db, rc = _load_console(load_reality_console)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_china(conn)
    try:
        html_out, summary = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    sec_exp = html_out[html_out.index("id='cn-exp-vp'"):html_out.index("id='cn-partner'")]
    sec_imp = html_out[html_out.index("id='cn-imp-vp'"):html_out.index("id='cn-exp-vp'")]
    # 出口表 12 列（分组行 colspan 同步为 12）；进口表保持 11 列
    assert "<th>占出口同比增量</th>" in sec_exp and "<td colspan='12'>▸" in sec_exp
    assert "同比增量</th>" not in sec_imp and "colspan='12'" not in sec_imp
    # 合成库：出口总量 410000 − 380000 百万美元 = +300 亿$；集成电路 Δ +196 亿$ → 65.3%；钢材 Δ −6.4 亿$ → −2.1%
    rows_html = re.findall(r"<tr>.*?</tr>", sec_exp, re.S)
    ic_row = next(tr for tr in rows_html if "<b>集成电路</b>" in tr)
    assert ic_row.endswith("<td><span class='cn-up'>+65.3%</span></td></tr>")
    steel_row = next(tr for tr in rows_html if "<b>钢材</b>" in tr)
    assert "<span class='cn-dn'>-2.1%</span></td></tr>" in steel_row
    # 表底汇总：总量（分母）与算力链小计（合成库仅集成电路有 Δ）
    assert "<tr class='cn-sum'><td colspan='7'>出口总量（2026-11 当月，份额分母）</td>" in sec_exp
    assert "<td><b>4,100.0</b></td><td><span class='cn-up'>+300.0亿</span></td>" in sec_exp
    assert "同比 +12.5%" in sec_exp and "<td><b>100%</b></td></tr>" in sec_exp
    assert "其中：算力链（集成电路 + 电脑/服务器零件 + 电脑）" in sec_exp
    assert "<td><b>396.0</b></td><td><span class='cn-up'>+196.0亿</span></td>" in sec_exp
    assert "同比 +98.0%" in sec_exp and "<b><span class='cn-up'>+65.3%</span></b></td></tr>" in sec_exp
    # summary.json：零 HTML 的份额投影，进口侧行不带该字段
    inc = summary["china_customs"]["export_yoy_increment"]
    assert inc["mode"] == "month" and inc["total_delta_eok"] == pytest.approx(300.0)
    assert inc["total_yoy"] == pytest.approx(12.5) and inc["compute_chain_share"] == pytest.approx(65.3)
    assert inc["compute_chain_delta_eok"] == pytest.approx(196.0)
    assert inc["compute_chain_val_eok"] == pytest.approx(396.0)
    assert inc["compute_chain_keys"] == ["exp_ic", "exp_adp_parts", "exp_adp"]
    exp_rows = {r["key"]: r for r in summary["china_customs"]["export_volume_price"]}
    assert exp_rows["exp_ic"]["yoy_share_of_total"] == pytest.approx(65.3)
    assert exp_rows["exp_steel"]["yoy_share_of_total"] == pytest.approx(-2.1)
    assert all("yoy_share_of_total" not in r for r in summary["china_customs"]["import_volume_price"])


def test_china_yoy_share_edge_cases(load_reality_console):
    """份额内核：总量Δ不足门槛 / 上年缺失 → None；2 月切 1-2 月累计口径，未平滑的锚定品不计份额。"""
    db, rc = _load_console(load_reality_console)
    fn = rc._china.data._compute_yoy_increment_share
    anchors = [
        {"key": "exp_ic", "dv_y": 5e9, "val_usd": 2e10, "cny_smoothed": False},
        {"key": "exp_phone", "dv_y": -1e9, "val_usd": 1e10, "cny_smoothed": False},
        {"key": "exp_adp", "dv_y": None, "val_usd": 1e10, "cny_smoothed": False},
    ]
    totals = [
        {"month": "2025-11", "exp_m": 380000.0, "cum_exp_m": None, "yoy_exp": 5.0, "yoy_cum_exp": None},
        {"month": "2026-11", "exp_m": 410000.0, "cum_exp_m": None, "yoy_exp": 7.9, "yoy_cum_exp": None},
        {"month": "2025-02", "exp_m": 400000.0, "cum_exp_m": 600000.0, "yoy_exp": 2.0, "yoy_cum_exp": 3.0},
        {"month": "2026-02", "exp_m": 410000.0, "cum_exp_m": 700000.0, "yoy_exp": 7.9, "yoy_cum_exp": 9.0},
    ]
    # 常规月：Δ = +300 亿$（百万美元 → 美元）；无 Δ 的锚定品份额为 None；算力链只计有 Δ 的 exp_ic
    res = fn(anchors, totals, "2026-11", set(), flow="exp")
    assert res["cum_mode"] is False and res["total_delta_usd"] == pytest.approx(3e10)
    assert res["total_yoy"] == 7.9
    assert res["shares"] == {
        "exp_ic": pytest.approx(100 * 5e9 / 3e10), "exp_phone": pytest.approx(-100 / 30), "exp_adp": None,
    }
    assert res["chain_n"] == 1 and res["chain_delta_usd"] == pytest.approx(5e9)
    assert res["chain_val_usd"] == pytest.approx(2e10)
    # 总量同比Δ不足 10 亿美元门槛 / 上年同月缺失 → 整列不渲染
    tiny = [{"month": "2025-11", "exp_m": 380000.0}, {"month": "2026-11", "exp_m": 380010.0}]
    assert fn(anchors, tiny, "2026-11", set(), flow="exp") is None
    assert fn(anchors, [t for t in totals if t["month"] == "2026-11"], "2026-11", set(), flow="exp") is None
    assert fn(anchors, totals, "", set(), flow="exp") is None
    # 2 月：总量改取 1-2 月累计（+100000 百万美元）并取累计同比；未平滑的锚定品不计份额
    feb = fn(anchors, totals, "2026-02", set(), flow="exp")
    assert feb["cum_mode"] is True and feb["total_delta_usd"] == pytest.approx(1e11) and feb["total_yoy"] == 9.0
    assert all(v is None for v in feb["shares"].values()) and feb["chain_n"] == 0
    feb_sm = fn(
        [{"key": "exp_ic", "dv_y": 2e10, "val_usd": 2e10, "cny_smoothed": True}], totals, "2026-02", set(), flow="exp",
    )
    assert feb_sm["shares"]["exp_ic"] == pytest.approx(20.0)
    assert feb_sm["chain_delta_usd"] == pytest.approx(2e10) and feb_sm["chain_val_usd"] is None  # 累计口径无当月金额可比
    # 合并期（如 2020-02）不走累计平滑
    assert fn(
        [{"key": "exp_ic", "dv_y": 2e10, "val_usd": 2e10, "cny_smoothed": True}],
        totals, "2026-02", {"2026-02"}, flow="exp",
    )["cum_mode"] is False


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


def test_china_cny_feb_smoothing_and_3m_collapse(tmp_path, runtime_root, load_reality_console):
    """2 月春节自动切为 1-2 月累计同比；连续 3 个月有效窗口下崩塌榜自动启用 3 月滚动同比。"""
    db, rc = _load_console(load_reality_console)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    # 构造 2024-12 ~ 2025-02 与 2025-12 ~ 2026-02 连续 3 月窗
    for m in ("2024-12", "2025-01", "2025-02", "2025-12", "2026-01", "2026-02"):
        cur.execute("INSERT INTO cn_bulletin_issue VALUES (?,?,?,?,?,?)", (m, m, m, f"{m}-20", "{}", 19))
        cur.execute("INSERT INTO partner_monthly VALUES (?,?,?,?,?,?,?)",
                    ("CN", m, 300000.0, 220000.0, None, None, '{"bal":80000.0,"yoy_exp":10.0,"yoy_imp":10.0}'))
        is_26 = m.startswith("2026") or m == "2025-12"
        # 原油：2026-02 单月量暴跌但 1-2 月累计量 +20%（验证确实取了累计口径而非单月！）
        q_m = 2000.0 if m == "2026-02" else 4000.0
        q_cum = 9600.0 if m == "2026-02" else 8000.0
        cur.execute(
            "INSERT INTO cn_commodity_monthly VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (m, "imp", "Crude petroleum oils", 1, "10000T", q_m, q_m * 1e4 * 600.0,
             q_cum, q_cum * 1e4 * 600.0, -50.0, -50.0, None),
        )
        # HS74 对美连续 3 月腰斩 (-60%)
        cur.execute("INSERT INTO cn_hs2_monthly VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (m, "74", 2, "Copper", 50e8, 100e8, 20e8, 40e8, 10.0, 5.0))
        cur.execute("INSERT INTO cn_partner_hs_monthly VALUES (?,?,?,?,?,?)",
                    (m, "exp", "United States", "74", 2e8 if is_26 else 5e8, 10e8))
    conn.commit()
    try:
        html_out, summary = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    assert "春节平滑提示" in html_out
    assert "近 3 月滚动窗口" in html_out
    crude = next(x for x in summary["china_customs"]["import_volume_price"] if x["key"] == "imp_crude")
    assert crude["cny_smoothed"] is True
    assert crude["yoy_qty"] == pytest.approx(20.0, abs=0.1)
    assert summary["china_customs"]["partner_hs_extremes"]["exp"]["mode"] == "3m"
    assert summary["china_customs"]["partner_hs_extremes"]["exp"]["down"][0]["hs"] == "74"

