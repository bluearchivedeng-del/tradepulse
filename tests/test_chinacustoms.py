"""中国海关总署英文统计月报采集器（src-china/chinacustoms）回归。

覆盖：目录页链接解析与官方主机校验、19 页各表解析（含 2026 式 1 月无累计列与 2019–2025 式 1 月带累计列两种
版式、行首空占位/脚注标记、多行表头、全角标点归一、`*REF!` 与 `#############` 脏值）、标签归一（国别旧译名、
监管方式笔误、省名笔误、同名区域合并）、跨表守门 fail-closed、官方空页/目录误链/残页的处理、金额单位换算
（千美元 → 美元）、合并期（2020-01/02）、回填/增量窗口，以及注册表·沙箱主机组·规划器·新鲜度的同步约定。
全程离线：页面由本文件按公报列布局合成。
"""
from __future__ import annotations

import datetime as _dt
import html
import json
import sqlite3
import types

import pytest

from src import registry
from tp import chinacustoms as cc
from tp import db, net

MONTHS3 = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
SELECTED = [f"Partner{i:02d}" for i in range(44)]
OTHERS = [f"Country{i:03d}" for i in range(170)]
CONTINENTS = ("Asia", "Africa", "Europe", "Latin America", "North America", "Oceania")
SECTIONS = "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX XXI XXII".split()
CHAPTERS = [f"{i:02d}" for i in range(1, 99)]
PROVINCES = ["Beijing", "Tianjin", "Hebei Province", "Shanxi Province", "Inner Mongolia Autonomous Region",
             "Liaoning Province", "Jilin Province", "Heilongjiang Province", "Shanghai", "Jiangsu Province",
             "Zhejiang Province", "Anhui Province", "Fujian Province", "Jiangxi Province", "Shandong Province",
             "Henan Province", "Hubei Province", "Hunan Province", "Guangdong Province",
             "Guangxi Zhuang Autonomous Region", "Hainan Province", "Chongqing", "Sichuan Province",
             "Guizhou Province", "Yunnan Province", "Tibet Autonomous Region", "Shaanxi Province", "Gansu Province",
             "Qinghai Province", "Ningxia Hui Autonomous Region", "Xinjiang Uygur Autonomous Region"]
REGIMES = ["Ordinary Trade", "Processing and Assembling", "Processing with Imported Materials",
           "Customs Warehousing Trade", "Logistics Goods by Customs Special Control Area",
           "Equipment for Processing Trade", "Goods on Lease", "Border Trade", "Other"]
REGIME_SHARE = [0.60, 0.15, 0.15, 0.04, 0.03, 0.01, 0.01, 0.01]
AREA_CATS = ["Special Economic zone", "Economic and Technological Development Zone",
             "High and New Tech Industry Development Zone", "Integrated Experimental Area", "Bonded Zone",
             "Export Processing Zone", "Bonded Logistics Park", "Bonded Port", "Integrated Bonded Area",
             "Bonded Logistics Center", "International Border Cooperation Center"]
SITC_SECTIONS = ["0 Food and live animals", "1 Beverages and tobacco", "2 Crude materials, inedible, except fuels",
                 "3 Mineral fuels, lubricants and related materials", "4 Animal and vegetable oils, fats and waxes",
                 "5 Chemicals and related products, n.e.s.", "6 Manufactured goods classified chiefly by material",
                 "7 Machinery and transport equipment", "8 Miscellaneous manufactured articles",
                 "9 Commodities and transactions not classified elsewhere in SITC"]
TOTAL = {"exp": 400_000_000, "imp": 300_000_000, "exp_cum": 4_400_000_000, "imp_cum": 3_300_000_000}
FIE_SHARE = 0.25
URL = "http://english.customs.gov.cn/Statics/{}-{}.html"
CN_TABLES = set(registry.COLLECTOR_BY_MODULE["chinacustoms"].tables)


def _n(v):
    return "-" if v is None else f"{v:,}"


def _page(title, rows, unit="US$1,000"):
    """按公报页面结构渲染单表 HTML（标题在 <title>，数据在唯一 <table>）。"""
    body = "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in rows)
    return (f"<html><head><title>{html.escape(title)}</title></head><body>"
            f"<div class='atcl-list'><ul><li><span class='atcl-date'>2026/12/21</span></li></ul></div>"
            f"<div class='atcl-cnt'><table>{body}</table></div></body></html>")


def _title(no, letter, month, year=2026):
    """1A/1B 总值表标题不带月份（真实页面如此），其余表以「,M.YYYY」结尾。"""
    if no == 1:
        return f"{no}.Summary of Imports and Exports  (In USD) {letter}： {'Annually' if letter == 'A' else 'Monthly'}"
    return f"（{no}）Bulletin table {no}, {month}.{year}"


def _head(title, header, sub, unit="Unit:US$1,000"):
    """公报每张表的前 4 行：标题 / 单位 / 表头 / 子表头（标题行文字不得与表头词相同）。"""
    return [[f"({title}) Bulletin table"], [unit], header, sub]


def _month_rows(month, *, cum_layout=None, tamper=None):
    """合成一个月 19 页的单元格矩阵（金额千美元；总值为百万美元），数值自洽。

    cum_layout=None 时 1 月页无累计列（2026 式）；cum_layout=True 时 1 月页也带累计列（2019–2025 式）。
    """
    cum = (month != 1) if cum_layout is None else cum_layout
    exp_m, imp_m = TOTAL["exp"], TOTAL["imp"]
    exp_c, imp_c = (TOTAL["exp_cum"], TOTAL["imp_cum"]) if cum else (exp_m, imp_m)

    def ei(e, i, ec, ic, ye="1.0", yi="2.0"):     # 出口/进口型：7 列(含累计) / 5 列
        return [_n(e), _n(ec), _n(i), _n(ic), ye, yi] if cum else [_n(e), _n(i), ye, yi]

    def three(t, e, i, tc, ec, ic):               # 总值/出口/进口型：10 列 / 7 列
        return ([_n(t), _n(tc), _n(e), _n(ec), _n(i), _n(ic), "1.0", "2.0", "3.0"] if cum
                else [_n(t), _n(e), _n(i), "1.0", "2.0", "3.0"])

    sub_ei = ["11", "1to11", "11", "1to11", "Exports", "Imports"] if cum else ["1", "1", "Exports", "Imports"]
    sub_three = ["11", "1to11"] * 3 + ["Total", "Exports", "Imports"] if cum else ["1", "1", "1", "Total", "Exports", "Imports"]

    # (2) 国别：6 大洲小计 + 214 个国家 + 5 个 aggregates
    names = SELECTED + OTHERS
    share = {n: (1_000_000 + k * 10, 800_000 + k * 7) for k, n in enumerate(names)}
    partner = _head("Country", ["Country (Region)", "Total", "Exports", "Imports", "Percentage Change"], sub_three)
    partner.append(["TOTAL"] + three(exp_m + imp_m, exp_m, imp_m, exp_c + imp_c, exp_c, imp_c))
    per = len(names) // len(CONTINENTS)
    for gi, cont in enumerate(CONTINENTS):
        members = names[gi * per:(gi + 1) * per] if gi < len(CONTINENTS) - 1 else names[(len(CONTINENTS) - 1) * per:]
        ge, gim = sum(share[m][0] for m in members), sum(share[m][1] for m in members)
        partner.append([f"{cont}:"] + three(ge + gim, ge, gim, (ge + gim) * 11, ge * 11, gim * 11))
        partner.extend([m] + three(share[m][0] + share[m][1], share[m][0], share[m][1],
                                   (share[m][0] + share[m][1]) * 11, share[m][0] * 11, share[m][1] * 11)
                       for m in members)
    partner.extend([agg] + three(90_000_000, 50_000_000, 40_000_000, 990_000_000, 550_000_000, 440_000_000)
                   for agg in sorted(cc._AGGREGATES))

    # (3) SITC：Total + 2 类 + 10 章 + 每章 2 个分章
    sitc = _head("SITC", ["Commodity ( by SITC Rev,3 )", "Exports", "Imports", "Percentage Change"], sub_ei)
    sitc.append(["Total"] + ei(exp_m, imp_m, exp_c, imp_c))
    sitc.append(["1.PRIMARY PRODUCTS"] + ei(exp_m // 2, imp_m // 2, exp_c // 2, imp_c // 2))
    sitc.append(["2. MANUFACTURES"] + ei(exp_m - exp_m // 2, imp_m - imp_m // 2, exp_c - exp_c // 2, imp_c - imp_c // 2))
    for s, lab in enumerate(SITC_SECTIONS):
        e, i, ec, ic = exp_m // 10, imp_m // 10, exp_c // 10, imp_c // 10
        sitc.append([lab] + ei(e, i, ec, ic))
        sitc.append([f"{s}0 Division {s}0"] + ei(e // 2, i // 2, ec // 2, ic // 2))
        sitc.append([f"{s}1 Division {s}1"] + ei(e - e // 2, i - i // 2, ec - ec // 2, ic - ic // 2))
    sitc.append(["i", "57 Plastics in primary forms"] + ei(1, 1, 11, 11))    # 行首脚注标记单元格

    # (4) HS：22 类 + 98 章（章合计 = TOTAL）
    hs = _head("HS", ["HS Section & Division", "Exports", "Imports", "Percentage Change"], sub_ei)
    hs.append(["TOTAL"] + ei(exp_m, imp_m, exp_c, imp_c))
    unit_e, unit_i = exp_m // 100, imp_m // 100
    hs.extend([f"{s} SOME PRODUCTS"] + ei(unit_e, unit_i, unit_e * 11, unit_i * 11) for s in SECTIONS)
    for k, ch in enumerate(CHAPTERS):
        last = k == len(CHAPTERS) - 1
        e, i = (exp_m - unit_e * (len(CHAPTERS) - 1), imp_m - unit_i * (len(CHAPTERS) - 1)) if last else (unit_e, unit_i)
        hs.append([f"{ch} Chapter {ch}"] + ei(e, i, e * 11, i * 11))

    # (5) 监管方式：值行 + 紧跟的同比行（无标签）
    regime = _head("Regime", ["Customs Regime", "Exports", "Imports"],
                   ["11", "1to11", "11", "1to11"] if cum else ["1", "1"])
    regime.append(["TOTAL"] + ([_n(exp_m), _n(exp_c), _n(imp_m), _n(imp_c)] if cum else [_n(exp_m), _n(imp_m)]))
    regime.append(["5.0", "6.0", "7.0", "8.0"] if cum else ["5.0", "7.0"])
    for k, (lab, sh) in enumerate(zip(REGIMES, REGIME_SHARE + [None])):
        e, i = (int(exp_m * sh), int(imp_m * sh)) if sh else (exp_m - int(exp_m * sum(REGIME_SHARE)),
                                                               imp_m - int(imp_m * sum(REGIME_SHARE)))
        regime.append([lab] + ([_n(e), _n(e * 11), _n(i), _n(i * 11)] if cum else [_n(e), _n(i)]))
        regime.append(["1.0", "1.0", "2.0", "2.0"] if cum else ["1.0", "2.0"])

    # (6)/(7) 企业类型×监管方式：仅年初累计
    def enttype(flow):
        tot = exp_c if flow == "exp" else imp_c
        rows = _head("Ent", ["Type of Enterprise", "Total", "SOE", "FIE", "POE", "Other"], ["Value/±%"] * 5)
        rows.append(["TOTAL", _n(tot), _n(tot * 0.2), _n(tot * FIE_SHARE), _n(tot * 0.55), _n(tot * 0.05)])
        rows.append(["1.0"] * 5)
        for lab, sh in zip(REGIMES, REGIME_SHARE + [None]):
            t = int(tot * sh) if sh else tot - int(tot * sum(REGIME_SHARE))
            rows.append([lab, _n(t), _n(t * 0.2), _n(t * FIE_SHARE), _n(t * 0.55), _n(t * 0.05)])
            rows.append(["1.0"] * 5)
        return rows

    # (8)/(9) 所在地：TOTAL + 31 省级 + 每省 3 个子区域
    def location(header):
        rows = _head("Loc", [header, "Exports", "Imports", "Percentage Change"], sub_ei)
        rows.append(["TOTAL"] + ei(exp_m, imp_m, exp_c, imp_c))
        for k, prov in enumerate(PROVINCES):
            e, i = (exp_m - 1_000_000 * 30) if k == 0 else 1_000_000, (imp_m - 800_000 * 30) if k == 0 else 800_000
            rows.append([prov] + ei(e, i, e * 11, i * 11))
            rows.extend([f"{prov} Zone {z}"] + ei(e // 10, i // 10, e * 11 // 10, i * 11 // 10) for z in range(3))
        return rows

    # (10) 关区：TOTAL + 42 关区
    district = _head("District", ["Customs Districts", "Total", "Exports", "Imports", "Percentage Change"], sub_three)
    district.append(["TOTAL"] + three(exp_m + imp_m, exp_m, imp_m, exp_c + imp_c, exp_c, imp_c))
    district.extend([f"Customs {k:02d}"] + three(1_000_000, 600_000, 400_000, 11_000_000, 6_600_000, 4_400_000)
                    for k in range(42))

    # (11) 特殊监管区域：无 TOTAL，类型小计行 + 成员
    areas = _head("Areas", ["Specific Areas", "Total", "Exports", "Imports", "Percentage Change"], sub_three)
    for cat in AREA_CATS:
        areas.append([cat] + three(2_000_000, 1_200_000, 800_000, 22_000_000, 13_200_000, 8_800_000))
        areas.extend([f"{cat[:12]} member {k:02d}"] + three(100_000, 60_000, 40_000, 1_100_000, 660_000, 440_000)
                     for k in range(10))

    # (12) 外资企业：TOTAL = 企业类型表 FIE 列；2019–2020 年版式另有企业类型细分行
    fie = _head("FIE", ["Foreign-Invested Enterprises", "Exports", "Imports", "Percentage Change"], sub_ei)
    fie.append(["TOTAL"] + ei(exp_m * FIE_SHARE, imp_m * FIE_SHARE, exp_c * FIE_SHARE, imp_c * FIE_SHARE))
    fie.extend([prov] + ei(1_000_000, 11_000_000, 800_000, 8_800_000) for prov in PROVINCES)

    # (13)/(14) 重点商品：各 120 行
    def comm(unit):
        rows = _head("Commodity", ["Commodity", "Quantity Unit", "11", "1to11", "Percentage Change"] if cum
                     else ["Commodity", "Quantity Unit", "1", "Percentage Change"],
                     ["Quantity", "Value"] * (3 if cum else 2))
        for k in range(120):
            q, v = 10 + k, 1_000_000 + k * 1_000
            rows.append([f"Goods {k:03d}", unit, _n(q), _n(v)] + ([_n(q * 11), _n(v * 11)] if cum else []) + ["1.5", "2.5"])
        return rows

    # (17)/(18) 重点商品×主要监管方式：仅年初累计；前 31 项与重点商品表同名且累计额一致
    def creg(unit):
        rows = _head("Creg", ["Customs Regimes\n\nCommodities", "Quantity\n\nUnit", "Ordinary Trade", "Processing Trade",
                              "Bonded logistics", "Other"], ["Quantity", "Value"] * 4)
        for k in range(31):
            q, v = (10 + k) * 11, (1_000_000 + k * 1_000) * 11
            parts = [(0.6, 0.6), (0.15, 0.15), (0.2, 0.2), (0.05, 0.05)]
            rows.append([f"Goods {k:03d}", unit] + [x for sq, sv in parts for x in (_n(int(q * sq)), _n(int(v * sv)))])
            rows.append(["1.0"] * 8)
        return rows

    # (15)/(16) 44 主要伙伴 × HS 章；TOTAL 行 = 国别表同伙伴当月值
    def phs(flow):
        idx = 0 if flow == "exp" else 1
        rows = _head("PHS", ["Sec. & Div."] + SELECTED, (["11", "1to11"] if cum else ["1"]) * len(SELECTED))
        rows.append(["TOTAL"] + [x for pn in SELECTED for x in ([_n(share[pn][idx]), _n(share[pn][idx] * 11)] if cum else [_n(share[pn][idx])])])
        rows.extend([ch] + [x for _pn in SELECTED for x in ([_n(1_000), _n(11_000)] if cum else [_n(1_000)])] for ch in CHAPTERS)
        return rows

    # (1)B 总值：近 23 个月；上年块每月仅一行（无同比/环比行），当年月行后紧跟同比行与环比行
    summary = _head("Summary", ["Year&Month", "Total", "Export", "Import", "Balance", "1to11"],
                    ["Total", "Export", "Import", "Balance"] if cum else [], "Unit:US$ million")
    y, m = 2025, 1
    while (y, m) <= (2026, month):
        rel = (y, m) == (2026, month)
        e, i = (exp_m // 1000, imp_m // 1000) if rel else (350_000 + m, 250_000 + m)   # 总值表为百万美元
        row = [f"{y}.{m:02d}", _n(e + i), _n(e), _n(i), _n(e - i)]
        if cum:
            ce, ci = (exp_c // 1000, imp_c // 1000) if rel else (e * 11, i * 11)
            row += [_n(ce + ci), _n(ce), _n(ci), _n(ce - ci)]
        summary.append(row)
        if y == 2026:
            summary += [["", "5.0", "4.0", "6.0"] + (["", "5.0", "4.0", "6.0", ""] if cum else []),
                        ["", "1.0", "1.0", "1.0"] + ([""] if cum else [])]
        m += 1
        if m == 13:
            y, m = y + 1, 1

    # (1)A 年度总值：1981–2025，百万美元
    annual = _head("Annual", ["Year", "Total", "Export", "Import", "Balance", "Percentage Change ±％"],
                   ["Total", "Export", "Import"], "Unit:US$ million")
    annual.extend([str(y), _n(y * 1000), _n(y * 600), _n(y * 400), _n(y * 200), "1.0", "2.0", "3.0"] for y in range(1981, 2026))

    pages = {
        (1, "A"): (_title(1, "A", month), annual), (1, "B"): (_title(1, "B", month), summary),
        (2, ""): (_title(2, "", month), partner), (3, ""): (_title(3, "", month), sitc),
        (4, ""): (_title(4, "", month), hs), (5, ""): (_title(5, "", month), regime),
        (6, ""): (_title(6, "", month), enttype("exp")), (7, ""): (_title(7, "", month), enttype("imp")),
        (8, ""): (_title(8, "", month), location("Location of Importers/Exporters")),
        (9, ""): (_title(9, "", month), location("Location of Domestic Consumers/Producers")),
        (10, ""): (_title(10, "", month), district), (11, ""): (_title(11, "", month), areas),
        (12, ""): (_title(12, "", month), fie),
        (13, ""): (_title(13, "", month), comm("10000T")), (14, ""): (_title(14, "", month), comm("T")),
        (15, ""): (_title(15, "", month), phs("exp")), (16, ""): (_title(16, "", month), phs("imp")),
        (17, ""): (_title(17, "", month), creg("10000T")), (18, ""): (_title(18, "", month), creg("T")),
    }
    if tamper:
        tamper(pages)
    return pages


def _pages(pages):
    """单元格矩阵 → 采集器内部的页面字典（经由真实 HTML 往返）。"""
    out = {}
    for k, (t, r) in pages.items():
        if r is None:                                                      # 官方空页
            out[k] = {"title": t, "rows": None, "indent": None, "unit": "", "published": ""}
            continue
        pg = _page(t, r)
        out[k] = {"title": cc._title(pg), "rows": cc._table_rows(pg),
                  "indent": cc._indents(pg) if k in ((13, ""), (14, "")) else None,
                  "unit": "US$1,000", "published": cc._meta(pg, r'<div class="atcl-date">\s*([^<]+?)\s*</div>')}
    return out


def _collect(month, tamper=None, **kw):
    return cc._collect_month(_pages(_month_rows(month, tamper=tamper, **kw)), "2026-01")


def _index_html(links, letters=None):
    """目录页：未加引号的 href（与真实页面一致），未发布月份为 <span>。"""
    rows = []
    for (no, letter), months in links.items():
        cells = "".join(f"<a href={u}>{MONTHS3[m - 1]}.</a>" if (u := months.get(m)) else f"<span>{MONTHS3[m - 1]}.</span>"
                        for m in range(1, 13))
        title = _title(no, letter, 11).rsplit(", ", 1)[0]
        rows.append(f"<tr><td>{title}</td><td>{cells}</td></tr>")
    return ("<html><body><div class='Statistics'><select id='monthlysel'><option value='2026'>2026</option></select>"
            "<table>" + "".join(rows) + "</table></div></body></html>")


# ---------------------------------------------------------------- 目录页与链接
def test_table_key_picks_wanted_tables_and_index_links_skip_unpublished():
    assert cc._table_key("（2）Imports and Exports by Country") == (2, "")
    assert cc._table_key("1.Summary of Imports and Exports  (In USD) B：Monthly") == (1, "B")
    assert cc._table_key("1.Summary of Imports and Exports  (In USD) A： Annually") == (1, "A")
    assert cc._table_key("（19）Some other table") is None                         # 公报 19 页之外
    assert cc._table_key("(1) China's Total Export & Import") is None              # 目录误链到他表
    assert len(cc._WANTED) == 19
    links = cc._index_links(_index_html({
        (2, ""): {10: URL.format("t2", 10), 11: URL.format("t2", 11)},
        (19, ""): {11: URL.format("t19", 11)},                                       # 非目标表须被忽略
    }))
    assert links == {(2, ""): {10: URL.format("t2", 10), 11: URL.format("t2", 11)}}


@pytest.mark.parametrize("raw, expected", [
    ("http://english.customs.gov.cn/Statics/a.html", "http://english.customs.gov.cn/Statics/a.html"),
    ("https://english.customs.gov.cn/Statics/a.html", "http://english.customs.gov.cn/Statics/a.html"),  # 强制 HTTP
    ("http:/english.customs.gov.cn/Statics/a.html", "http://english.customs.gov.cn/Statics/a.html"),    # 少斜杠写法
    ("/Statics/a.html", "http://english.customs.gov.cn/Statics/a.html"),
])
def test_abs_url_normalizes_official_links(raw, expected):
    assert cc._abs_url(raw) == expected


@pytest.mark.parametrize("bad", [
    "http://evil.example/Statics/a.html", "https://www.customs.gov.cn/x.html", "Statics/a.html",
])
def test_abs_url_rejects_non_official_or_relative_links(bad):
    with pytest.raises(ValueError):
        cc._abs_url(bad)


# ---------------------------------------------------------------- 清洗与标签归一
def test_table_rows_normalize_fullwidth_punctuation_and_whitespace():
    page = ("<html><head><title>（2）By Country, 1.2026</title></head><body><table><tr>"
            "<td>Taiwan，China&nbsp;T</td><td>1,&nbsp;234</td><td>*REF!</td><td>Ⅰ LIVE</td></tr></table></body></html>")
    assert cc._title(page) == "(2)By Country, 1.2026"          # 全角括号经 NFKC 折叠，不再补空格
    assert cc._table_rows(page) == [["Taiwan,China T", "1, 234", "*REF!", "I LIVE"]]


def test_title_month_takes_end_of_cumulative_range():
    assert cc._title_ym_re.search("（13）Major Export Commodities,1-2.2026").group(2) == "2"
    assert cc._title_ym_re.search("（2）By Country, 11.2026").group(2) is None
    assert cc._title_ym_re.search("(2) Imports and Exports by Country, 1-2. 2020").group(3) == "2020"


def test_name_normalisation_maps_legacy_labels():
    assert cc._norm_name("Asia:") == "Asia"
    assert cc._norm_name("Hong Kong，China") == "Hong Kong, China"
    assert cc._norm_name("China Hong Kong") == "Hong Kong, China" and cc._norm_name("China's Macau") == "Macao, China"
    assert cc._norm_name("Korea,Rep.") == "Republic of Korea"
    assert cc._norm_name("Korea,DPR") == "Democratic People's Republic of Korea"
    assert cc._norm_name("Viet Nam") == "Viet Nam"                       # 现行名原样
    assert cc._canon_regime("Equipment imported into customs special control area") == "Equipment Imported into Customs Special Control Area"
    assert cc._canon_regime("Process with Imported Materials") == "Processing with Imported Materials"
    assert cc._canon_regime("Some New Regime") == "Some New Regime"
    assert cc._region("Tianjing") == "Tianjin" and cc._region("Guangxi Zhuan Autonomous Region") == "Guangxi Zhuang Autonomous Region"
    assert cc._region("Shanxi Province", after_yunnan=True) == "Shaanxi Province"
    assert cc._commodity_name("*Agriculture products") == "Agriculture products*"
    assert cc._commodity_name("Machine-tools") == "Machine tools" and cc._commodity_name("Live pig (excl. x)") == "Live pig(excl. x)"


def test_split_handles_leading_spacers_footnote_markers_and_overflow_cells():
    assert cc._split(["", "TOTAL", "1,000", "2,000"]) == ("TOTAL", ["1,000", "2,000"])
    assert cc._split(["i", "57 Plastics", "1,000"]) == ("57 Plastics", ["1,000"])
    assert cc._split(["", "12.3", "-"]) == (None, ["12.3", "-"])        # 无标签同比行
    assert cc._split(["", "#############", "4.5"]) == (None, ["#############", "4.5"])
    assert cc._split(["2"]) == (None, [])


# ---------------------------------------------------------------- 单表解析
def test_parse_partner_handles_both_layouts_and_classifies_rows():
    for month in (1, 11):
        total, partners = cc._parse_partner(_month_rows(month)[(2, "")][1])
        assert (total["exp"], total["imp"]) == (TOTAL["exp"], TOTAL["imp"])
        assert total["exp_cum"] == TOTAL["exp_cum" if month > 1 else "exp"]
        assert partners["Asia"]["kind"] == "group" and partners["ASEAN"]["kind"] == "aggregate"
        assert partners["Partner00"]["kind"] == "country" and partners["Partner00"]["block"] == "Asia"
        assert sum(v["kind"] == "country" for v in partners.values()) == len(SELECTED) + len(OTHERS)


def test_parse_partner_rejects_unexpected_column_count():
    rows = _month_rows(11)[(2, "")][1]
    rows[5] = rows[5][:8]
    with pytest.raises(ValueError, match="列数异常"):
        cc._parse_partner(rows)


def test_parse_summary_reads_yoy_mom_rows_and_release_month():
    for month in (1, 11):
        recs, release = cc._parse_summary(_month_rows(month)[(1, "B")][1])
        assert release == f"2026-{month:02d}"
        last = recs[-1]
        assert (last["month"], last["exp"], last["imp"], last["yoy_exp"], last["mom_exp"]) == (
            release, 400_000.0, 300_000.0, 4.0, 1.0)
        assert last["cum_exp"] == (TOTAL["exp_cum"] / 1000 if month > 1 else 400_000.0)
        assert last["period"] is None


def test_parse_summary_marks_combined_period_row():
    rows = _month_rows(2)[(1, "B")][1]
    k = next(i for i, r in enumerate(rows) if r and r[0] == "2026.02")
    rows[k][0] = "2026.01-02"
    recs, release = cc._parse_summary(rows)
    assert (recs[-1]["month"], recs[-1]["period"], release) == ("2026-02", "2026-01", "2026-02")


def test_parse_summary_leaves_prior_year_rows_without_yoy():
    """上年块无同比/环比行：下一行是下个月的月行，不得把其数值误读为同比。"""
    for month, cum_layout in ((11, None), (11, True), (1, None)):
        recs, _ = cc._parse_summary(_month_rows(month, cum_layout=cum_layout)[(1, "B")][1])
        prior = [r for r in recs if r["month"] < "2026-01"]
        assert len(prior) == 12
        assert all(r["yoy_exp"] is None and r["yoy_cum_exp"] is None and r["mom_exp"] is None for r in prior)
        assert all(r["yoy_exp"] == 4.0 and r["mom_exp"] == 1.0 for r in recs if r["month"] >= "2026-01")
        # 上年块最后一行（12 月）后面是空行与当年 1 月行
        assert prior[-1]["month"] == "2025-12" and prior[-1]["yoy_total"] is None


def test_parse_hs_distinguishes_sections_from_chapters_and_drops_spacer():
    for month in (1, 11):
        rows = _month_rows(month)[(4, "")][1]
        total, hs = cc._parse_hs(rows)
        assert (total["exp"], total["imp"]) == (TOTAL["exp"], TOTAL["imp"])
        assert [x for x, lvl, *_ in hs if lvl == 1] == SECTIONS
        assert [x for x, lvl, *_ in hs if lvl == 2] == CHAPTERS
        assert cc._parse_hs([["", *r] if r else r for r in rows])[1] == hs     # 部分月份首列为空占位


def test_parse_sitc_levels_and_missing_division_code():
    total, sitc = cc._parse_sitc(_month_rows(11)[(3, "")][1])
    assert total["exp"] == TOTAL["exp"] and [x for x, lvl, *_ in sitc if lvl == 1] == ["G1", "G2"]
    assert len([x for x, lvl, *_ in sitc if lvl == 2]) == 10 and len([x for x, lvl, *_ in sitc if lvl == 3]) == 21   # 含行首脚注标记行的 57
    rows = _month_rows(11)[(3, "")][1]
    rows.insert(6, ["Other transport equipment", "1", "11", "2", "22", "3.0", "4.0"])
    assert [x for x, lvl, *_ in cc._parse_sitc(rows)[1] if lvl == 3][0] == "79"


def test_parse_regime_pairs_value_rows_with_shaded_yoy_rows():
    for month in (1, 11):
        total, rows = cc._parse_regime(_month_rows(month)[(5, "")][1])
        assert total["exp"] == TOTAL["exp"] and total["yoy_exp"] == 5.0
        assert total["yoy_exp_cum"] == (6.0 if month > 1 else 5.0) and total["exp_cum"] == TOTAL["exp_cum" if month > 1 else "exp"]
        assert [r[0] for r in rows] == REGIMES and rows[0][1]["yoy_imp"] == (2.0 if month > 1 else 2.0)


def test_parse_enttype_ytd_with_2019_fie_breakdown():
    total, rows = cc._parse_enttype(_month_rows(11)[(6, "")][1])
    assert total["total"] == TOTAL["exp_cum"] and total["fie"] == TOTAL["exp_cum"] * FIE_SHARE
    assert rows[0][0] == "Ordinary Trade" and rows[0][1]["poe"] == int(TOTAL["exp_cum"] * 0.6 * 0.55)
    old = _month_rows(11)[(6, "")][1]
    old = old[:4] + [[r[0], *r[1:4], "1", "1", "1", *r[4:6]] for r in old[4::2]]   # 2019–2020 年 8 值版式
    total, rows = cc._parse_enttype(old)
    assert total["total"] == TOTAL["exp_cum"] and total["fie_cjv"] == 1


def test_parse_location_hierarchy_and_duplicate_sub_zones():
    total, rows = cc._parse_location(_month_rows(11)[(8, "")][1])
    assert total["imp_cum"] == TOTAL["imp_cum"]
    tops = [r for r in rows if r[1] is None]
    assert [t[0] for t in tops] == PROVINCES
    assert sum(1 for r in rows if r[1] == "Beijing") == 3 and rows[2][1] == "Beijing"
    dup = _month_rows(11)[(8, "")][1]
    dup.insert(6, ["Hebei Province Zone 0", *dup[5][1:]])             # 另一省下的同名子区域：冠以所属省区分
    renamed = [r for r in cc._parse_location(dup)[1] if r[0].startswith("Hebei Province Zone 0")]
    assert [r[0] for r in renamed] == ["Hebei Province Zone 0 (Beijing)", "Hebei Province Zone 0 (Hebei Province)"]


def test_parse_areas_merges_duplicate_rows_within_category():
    rows = _month_rows(11)[(11, "")][1]
    dup_at = next(i for i, r in enumerate(rows) if r[0].startswith("Special Econ") and "member" in r[0])
    rows.insert(dup_at + 1, [rows[dup_at][0], *rows[dup_at][1:]])
    _total, out = cc._parse_areas(rows)
    merged = next(r for r in out if r[0] == rows[dup_at][0])
    assert merged[1] == "Special Economic Zone" and merged[2]["exp"] == 120_000.0 and merged[2]["yoy_exp"] is None
    assert sum(1 for r in out if r[0] == r[1]) == len(AREA_CATS)       # 类型小计行


def test_parse_fie_with_2019_enterprise_type_rows():
    rows = _month_rows(11)[(12, "")][1]
    rows.insert(5, ["Sino-foreign Contractual joint venture", *rows[4][1:]])
    rows.insert(6, ["Foreign-owned Enterprises", *rows[4][1:]])
    total, out = cc._parse_fie(rows)
    assert total["exp_cum"] == TOTAL["exp_cum"] * FIE_SHARE
    assert out[1][1] == "cjv" and out[2][1] == "foe" and out[3][:2] == ("Beijing", "all") and out[1][0] == "TOTAL"


def test_parse_commodity_nulls_ref_cells_and_fills_january_cumulative():
    rows = _month_rows(11)[(13, "")][1]
    rows.insert(5, ["New trio *", "-", "-", "*REF!", "-", "*REF!", "-", "*REF!"])
    comm = cc._parse_commodity(rows)
    trio = next(c for c in comm if c[0].startswith("New trio"))
    assert trio[2:8] == (None, None, None, None, None, None)          # 单位、数量、金额、累计量、累计额、同比量
    jan = cc._parse_commodity(_month_rows(1)[(14, "")][1])
    assert len(jan) == len(comm) - 1
    assert all(c[3] == c[5] and c[4] == c[6] for c in jan)            # 1 月：当月数量/金额即累计


def test_parse_commodity_hierarchy_and_same_name_units():
    rows = _head("Commodity", ["Commodity", "Quantity Unit", "1", "Percentage Change"], ["Quantity", "Value"] * 2)
    rows += [["Agriculture products*", "-", "-", "2,000", "1.0", "2.0"], ["Meat", "T", "1", "1,000", "1.0", "2.0"],
             ["Of which:", "", "", "", "", ""], ["Bovine", "T", "1", "500", "1.0", "2.0"]] + \
            [[f"Goods {k:03d}", "T", "1", "1,000", "1.0", "2.0"] for k in range(100)]
    rows += [["Fur garments", "T", "553", "304,876", "1.0", "2.0"], ["Fur garments", "10000N", "42", "304,876", "1.0", "2.0"]]
    indents = [0] * 4 + [0, 1, 0, 2] + [0] * 100 + [0, 0]
    out = cc._parse_commodity(rows, indents)
    assert [c[0] for c in out[:3]] == ["Agriculture products*", "Meat", "Bovine"]
    assert [c[9] for c in out[:3]] == [None, "Agriculture products*", "Meat"]   # parent = 最近的更高级行（不限于顶层）
    assert all(c[9] is None for c in out[3:])                                   # 顶层商品无上级
    assert [c[0] for c in out[-2:]] == ["Fur garments", "Fur garments (10000N)"]


def test_indents_read_every_year_markup():
    """首格缩进表达层级（每 4 个一级）：2019/2020–2022/2026 年写在 <span><b> 里，2023–2025 年直接写在文本里（每级 3–4 个），
    格子开头/标签之间的换行制表符是排版空白不算缩进；缩进退化成一个普通空格的行按 1 级；首列为空占位或脚注标记时取下一个格子。"""
    row = lambda *cells: "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"  # noqa: E731
    html = "<html><body><table>" + row("Commodity") + row("Agriculture products*") + \
        row(" <span><b>&nbsp;&nbsp;&nbsp;&nbsp;Meat of bovine animals</b></span> ") + row("\n\t\t\t\t&nbsp;&nbsp;&nbsp; Aquatic products\n\t\t\t") + \
        row("\n\t\t\t\t<span class=\"font8\">&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;Apples</span>\n\t\t\t") + row("&nbsp;" * 11 + "Rice and rice flour") + \
        row("\n\t\t\t\t<span><b> Motor vehicles(including chassis)</b></span>\n\t\t\t") + row("\xa0\xa0\xa0\xa0Tea") + \
        row("\n\t\t\t\tAgriculture products*\n\t\t\t") + row("<br />", "<span><b>&nbsp;&nbsp;&nbsp;&nbsp;Live pig</b></span>") + \
        row("*", "&nbsp;&nbsp;&nbsp;&nbsp;Of which:") + "</table></body></html>"
    assert cc._indents(html) == [0, 0, 1, 1, 2, 3, 1, 1, 0, 1, 1]
    assert cc._indents("<html><body>no table</body></html>") == []


def test_parse_commodity_regime_long_format():
    rows = cc._parse_commodity_regime(_month_rows(11)[(17, "")][1])
    assert len(rows) == 31 * 4 and rows[0] == ("Goods 000", "ordinary", "10000T", 66.0, 6_600_000.0, 1.0, 1.0)


def test_parse_partner_hs_scales_with_layout_and_borrows_truncated_header():
    for month in (1, 11):
        totals, rows, names = cc._parse_partner_hs(_month_rows(month)[(15, "")][1])
        assert names == SELECTED and len(rows) == len(SELECTED) * len(CHAPTERS)
        assert totals["Partner00"] == (1_000_000.0, 11_000_000.0 if month > 1 else 1_000_000.0)
    rows = _month_rows(11)[(15, "")][1]
    rows[2] = rows[2][:20] + [""] * 24                                            # 官方表头漏印后 25 个伙伴名
    with pytest.raises(ValueError, match="表头仅"):
        cc._parse_partner_hs(rows)
    assert cc._parse_partner_hs(rows, SELECTED)[2] == SELECTED


def test_parse_annual_reads_rows_since_1981():
    rows = cc._parse_annual(_month_rows(11)[(1, "A")][1])
    assert rows[0][:4] == (1981, 1_981_000.0, 1_188_600.0, 792_400.0) and rows[-1][0] == 2025


# ---------------------------------------------------------------- 跨表守门与落库
def test_collect_month_converts_thousands_to_usd_and_writes_all_tables():
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    for month in (1, 11):
        ym, release, data = _collect(month)
        assert ym == release == f"2026-{month:02d}" and data["missing"] == [] and data["title_outliers"] == []
        assert cc._write_month(conn, release, data) > 9_500
        conn.commit()
    pm = conn.execute("SELECT exp_total, imp_total, extra FROM partner_monthly WHERE country='CN' ORDER BY date").fetchall()
    assert len(pm) == 11 and pm[-1][:2] == (400_000.0, 300_000.0)            # 百万美元原值
    extra = json.loads(pm[-1][2])
    assert (extra["unit"], extra["src"], extra["release"]) == ("USD_M", "GACC 1B", "2026-11")
    one = lambda sql: conn.execute(sql).fetchone()[0]                        # noqa: E731
    assert conn.execute("SELECT exp_usd, imp_usd, exp_cum_usd FROM cn_partner_monthly WHERE month='2026-11' AND partner='Partner00'").fetchone() == (1_000_000_000.0, 800_000_000.0, 11_000_000_000.0)
    assert one("SELECT COUNT(*) FROM cn_partner_hs_monthly WHERE month='2026-01'") == len(SELECTED) * len(CHAPTERS) * 2
    assert one("SELECT COUNT(*) FROM cn_commodity_monthly WHERE month='2026-11'") == 240
    assert one("SELECT COUNT(*) FROM cn_hs2_monthly WHERE month='2026-11' AND lvl=1") == 22
    assert one("SELECT COUNT(*) FROM cn_sitc_monthly WHERE month='2026-11' AND lvl=3") == 21
    assert one("SELECT COUNT(*) FROM cn_regime_monthly WHERE month='2026-11'") == len(REGIMES)
    assert one("SELECT total_ytd_usd FROM cn_enttype_monthly WHERE month='2026-11' AND flow='exp' AND regime='Ordinary Trade'") == TOTAL["exp_cum"] * 0.6 * 1000
    assert one("SELECT COUNT(*) FROM cn_location_monthly WHERE month='2026-11' AND parent IS NULL") == 31 * 2
    assert one("SELECT COUNT(*) FROM cn_district_monthly WHERE month='2026-11'") == 42
    assert one("SELECT COUNT(*) FROM cn_area_monthly WHERE month='2026-11' AND area=category") == len(AREA_CATS)
    assert one("SELECT exp_cum_usd FROM cn_fie_monthly WHERE month='2026-11' AND region='TOTAL'") == TOTAL["exp_cum"] * FIE_SHARE * 1000
    assert one("SELECT COUNT(*) FROM cn_commodity_regime_monthly WHERE month='2026-11'") == 31 * 4 * 2
    assert conn.execute("SELECT COUNT(*), MAX(year), MAX(release) FROM cn_annual").fetchone() == (45, 2025, "2026-11")
    assert conn.execute("SELECT p_start, p_end, tables FROM cn_bulletin_issue WHERE month='2026-11'").fetchone() == ("2026-11", "2026-11", 19)


def test_collect_month_accepts_2019_style_january_with_cumulative_columns():
    ym, release, data = _collect(1, cum_layout=True)
    assert ym == release == "2026-01"
    assert next(r for r in data["hs"] if r[2] == 2)[5] == TOTAL["exp"] // 100 * 11 * 1000   # 1 月页带累计列


def _bump(row, idx, delta):
    out = list(row)
    out[idx] = _n(int(str(row[idx]).replace(",", "")) + delta)
    return out


def _tamper_hs(pages):
    rows = pages[(4, "")][1]
    rows[4] = _bump(rows[4], 1, 5_000_000)                                 # TOTAL 当月出口(差 1.25%)


def _tamper_summary(pages):
    rows = pages[(1, "B")][1]
    k = next(i for i, r in enumerate(rows) if r and r[0] == "2026.11")
    rows[k] = _bump(rows[k], 2, 5_000)                                      # 发布月出口(百万美元)


def _tamper_phs(pages):
    rows = pages[(15, "")][1]
    rows[4] = _bump(rows[4], 1, 50_000)                                    # 首个伙伴 TOTAL 当月出口(超 0.5% 容差)


def _tamper_enttype(pages):
    rows = pages[(7, "")][1]
    rows[4] = _bump(rows[4], 1, 50_000_000)                                 # 进口企业类型合计与 HS 累计不符


def _tamper_regime(pages):
    rows = pages[(5, "")][1]
    rows[4] = _bump(rows[4], 1, 5_000_000)                                  # 监管方式 TOTAL 与国别表差 1.25%


@pytest.mark.parametrize("tamper, needle", [
    (_tamper_hs, "HS 表"), (_tamper_summary, "总值表"), (_tamper_phs, "伙伴×HS 表"),
    (_tamper_enttype, "企业类型表"), (_tamper_regime, "监管方式表"),
])
def test_collect_month_fails_closed_on_cross_table_mismatch(tamper, needle):
    with pytest.raises(ValueError, match=needle):
        _collect(11, tamper)


def test_collect_month_tolerates_small_source_discrepancy_and_overflow_cells():
    def tweak(pages):
        rows = pages[(9, "")][1]
        rows[4] = _bump(rows[4], 1, 300)                                    # 消费地表 TOTAL 与国别表差 0.00075%
        rows[4][4] = "#############"                                        # 官方溢出格：不参与比较、落 NULL
        rows[5][4] = "#############"
        phs = pages[(15, "")][1]
        phs[4][1] = "#############"                                         # 伙伴×HS TOTAL 行溢出格
    pages = _pages(_month_rows(11, tamper=tweak))
    ym, _rel, data = _collect(11, tweak)
    assert ym == "2026-11" and data["missing"] == []
    total, rows9 = cc._parse_location(pages[(9, "")]["rows"])
    assert total["exp"] == TOTAL["exp"] + 300 and total["imp_cum"] is None and len(rows9) == 31 * 4


def test_collect_month_title_majority_vote_and_core_check():
    def typo(pages):
        title, rows = pages[(8, "")]
        pages[(8, "")] = (title.replace(", 11.2026", ", 1.2026"), rows)   # 官方标题月份笔误
    ym, _rel, data = _collect(11, typo)
    assert ym == "2026-11" and data["title_outliers"] == ["8"]
    def core(pages):
        title, rows = pages[(4, "")]
        pages[(4, "")] = (title.replace(", 11.2026", ", 10.2026"), rows)
    with pytest.raises(ValueError, match="核心表标题月份"):
        _collect(11, core)


def test_collect_month_skips_official_empty_and_mislinked_pages_but_needs_core():
    def empty(pages):
        pages[(7, "")] = (_title(7, "", 11), None)
    ym, _rel, data = _collect(11, empty)
    assert data["missing"] == ["7(官方空页)"] and data["enttype"] and all(r[1] == "exp" for r in data["enttype"])
    def mislinked(pages):
        pages[(1, "A")] = ("(4) Imports and Exports by HS Section and Division, 11.2026", pages[(4, "")][1])
    ym, _rel, data = _collect(11, mislinked)
    assert data["missing"] == ["1A(目录误链)"] and data["annual"] == []
    def no_core(pages):
        pages[(2, "")] = (_title(2, "", 11), None)
    with pytest.raises(ValueError, match="核心表缺页"):
        _collect(11, no_core)


def test_collect_month_drops_defective_partner_hs_page_with_truncated_header():
    def defect(pages):
        rows = pages[(15, "")][1]
        rows[2] = rows[2][:20] + [""] * 24
        rows[4] = list(rows[4])
        rows[4][5] = _n(999_999_999)                                        # 补位后数值仍与国别表错位
    ym, _rel, data = _collect(11, defect)
    assert data["missing"] == ["15(官方残页:表头缺伙伴名且数值错位)"]
    assert all(r[1] == "imp" for r in data["partner_hs"])


def test_collect_month_records_combined_period():
    def combined(pages):
        for key, (title, rows) in list(pages.items()):
            pages[key] = (title.replace(", 11.2026", ", 10-11. 2026"), rows)
    ym, _rel, data = _collect(11, combined)
    assert (ym, data["period"]) == ("2026-11", "2026-10")


def test_collect_month_requires_reasonable_row_counts():
    pages = _month_rows(11)
    pages[(2, "")] = (pages[(2, "")][0], pages[(2, "")][1][:40])            # 行数骤降
    with pytest.raises(ValueError, match="行数异常"):
        cc._collect_month(_pages(pages), "2026-01")


# ---------------------------------------------------------------- run()
def _fake_site(monkeypatch, pool, published):
    """以本地页面池替换网络层：目录页只挂 `published` 里的月份。"""
    seen = []

    def fake_http(url):
        seen.append(url)
        if url == cc._INDEX:
            return _index_html({k: {m: URL.format(f"t{k[0]}{k[1]}", m) for m in sorted(published)} for k in cc._WANTED})
        for (no, letter, m), page in pool.items():
            if url == URL.format(f"t{no}{letter}", m):
                return page
        raise RuntimeError(f"unexpected url {url}")

    monkeypatch.setattr(cc, "_http", fake_http)
    return seen


def test_run_backfill_then_incremental_refresh_and_skip(monkeypatch):
    monkeypatch.setattr(net, "polite_sleep", lambda *a, **kw: None)
    monkeypatch.setattr(cc, "time", types.SimpleNamespace(strftime=lambda _f: "2026-12-28"))
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    pool = {(no, letter, m): _page(t, r) for m in (10, 11) for (no, letter), (t, r) in _month_rows(m).items()}
    published = {10}
    seen = _fake_site(monkeypatch, pool, published)
    cfg = {"chinacustoms": {"start": "2026-01"}}

    cc.run(conn, cfg)                                        # 空库增量 = 回填（目录页仅挂 10 月）
    assert conn.execute(cc._MAX_SQL).fetchone()[0] == "2026-10"
    assert conn.execute("SELECT COUNT(*) FROM cn_partner_monthly").fetchone()[0] > 200
    assert conn.execute("SELECT COUNT(*) FROM cn_sitc_monthly").fetchone()[0] > 30

    seen.clear()
    cc.run(conn, cfg)                                        # 目录页无新月份：只取 1 页即返回
    assert seen == [cc._INDEX]

    published.add(11)                                        # 11 月发布：新月份入库 + 回刷 10 月
    seen.clear()
    cc.run(conn, cfg)
    assert conn.execute(cc._MAX_SQL).fetchone()[0] == "2026-11"
    assert sum(u.endswith("-11.html") for u in seen) == len(cc._WANTED)
    assert sum(u.endswith("-10.html") for u in seen) == len(cc._WANTED)


def test_run_raises_when_every_target_month_fails(monkeypatch):
    monkeypatch.setattr(net, "polite_sleep", lambda *a, **kw: None)
    monkeypatch.setattr(cc, "time", types.SimpleNamespace(strftime=lambda _f: "2026-12-28"))
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    _fake_site(monkeypatch, pool={}, published={11})                       # 目录页挂了 11 月，但明细页全部取不到
    with pytest.raises(RuntimeError, match="全部 1 个目标月采集失败"):
        cc.run(conn, {"chinacustoms": {"start": "2026-01"}})
    assert conn.execute("SELECT COUNT(*) FROM partner_monthly WHERE country='CN'").fetchone()[0] == 0


def test_current_page_years_follow_page_order_across_new_year():
    assert cc._current_page_years([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11], "2026-11") == {m: 2026 for m in range(1, 12)}
    assert cc._current_page_years([12, 1, 2], "2027-02") == {12: 2026, 1: 2027, 2: 2027}
    assert cc._current_page_years(list(range(1, 13)), "2026-12") == {m: 2026 for m in range(1, 13)}
    assert cc._current_page_years([11, 12], "2027-01") == {11: 2026, 12: 2026}
    assert cc._current_page_years([], "2026-11") == {}


def test_run_does_not_let_current_index_links_shadow_archive_year(monkeypatch):
    """回归：当期目录页 1–11 月链接曾被同时按上一年份试探，覆盖掉 2025 归档链接，2025 年整年漏采且无任何提示。"""
    monkeypatch.setattr(net, "polite_sleep", lambda *a, **kw: None)
    monkeypatch.setattr(cc, "time", types.SimpleNamespace(strftime=lambda _f: "2026-12-28"))
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    pool = {(no, letter, m): _page(t, r) for m in range(1, 12) for (no, letter), (t, r) in _month_rows(m).items()}
    seen = []

    def fake_http(url):
        seen.append(url)
        if url == cc._INDEX:
            return _index_html({k: {m: URL.format(f"t{k[0]}{k[1]}", m) for m in range(1, 12)} for k in cc._WANTED})
        if url == cc._ARCHIVE.format(year=2025):
            return _index_html({k: {m: f"{URL.rsplit('/', 1)[0]}/y2025-t{k[0]}{k[1]}-{m}.html" for m in range(1, 13)} for k in cc._WANTED})
        for (no, letter, m), page in pool.items():
            if url == URL.format(f"t{no}{letter}", m):
                return page
        raise RuntimeError(f"unexpected url {url}")

    monkeypatch.setattr(cc, "_http", fake_http)
    cc.run(conn, {"chinacustoms": {"start": "2025-01"}})
    assert sum("/y2025-" in u for u in seen) == 12                                   # 2025 各月归档链接被请求（旧逻辑为 0）
    assert sum(u.startswith(URL.rsplit("/", 1)[0] + "/t") for u in seen) == 11 * len(cc._WANTED)   # 当期页各月只按 2026 抓一次（旧逻辑重复抓两遍）
    assert {r[0] for r in conn.execute("SELECT month FROM cn_bulletin_issue")} == {f"2026-{m:02d}" for m in range(1, 12)}


# ---------------------------------------------------------------- 注册表 / 沙箱 / 规划器 / 新鲜度
def test_registry_declares_chinacustoms_over_http_only_endpoint():
    spec = registry.COLLECTOR_BY_MODULE["chinacustoms"]
    assert spec.endpoint == "http://english.customs.gov.cn" and spec.cadence == "monthly"
    assert spec.skill == registry.SKILL_FILE["chinacustoms"] == "src-china/bulletin.py"
    assert set(spec.tables) == {"cn_partner_monthly", "cn_hs2_monthly", "cn_sitc_monthly", "cn_regime_monthly",
                                "cn_enttype_monthly", "cn_location_monthly", "cn_district_monthly", "cn_area_monthly",
                                "cn_fie_monthly", "cn_commodity_monthly", "cn_commodity_regime_monthly",
                                "cn_partner_hs_monthly", "cn_annual", "cn_bulletin_issue"}
    assert registry.HOST_GROUPS["chinacustoms"] == ("chinacustoms",) and "chinacustoms" not in registry.NEED_PROXY
    assert ("partner_monthly:CN", "chinacustoms", 90) in registry.TABLE_PARTITIONS["partner_monthly"]


def test_every_china_table_exists_in_schema_and_freshness_list():
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    assert CN_TABLES <= existing
    fresh = {t for t, _c in db.FRESHNESS_TABLES}
    assert CN_TABLES <= fresh
    for table, col in db.FRESHNESS_TABLES:
        if table in CN_TABLES:
            assert col in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_skill_runner_pins_chinacustoms_to_its_own_host_group(load_skill_runner):
    sr = load_skill_runner("tp_skill_runner_cn_mod")
    assert sr._HOST_GROUP["chinacustoms"] == "chinacustoms" and sr._DEFAULT_TIMEOUTS["chinacustoms"] == 600


def test_planner_window_matches_bulletin_release_cadence(runtime_root):
    from src.orchestrator import menu as orch_menu
    from src.orchestrator import planner
    fresh = {t: "2026-11-30" for t in registry.CADENCE}
    cn_tables = ("partner_monthly:CN", *sorted(CN_TABLES))

    def chin(today, latest):
        fmap = dict(fresh, **dict.fromkeys(cn_tables, latest))
        items = [i for i in orch_menu.build_skill_menu(today=today, freshness_map=fmap, pending_extracts={},
                                                       recent_failures=set(), tp_root=runtime_root)
                 if i["module"] == "chinacustoms"]
        plan = planner.deterministic_plan(items, today)
        return "chinacustoms" in plan["selected"], plan["skipped"][0]["reason"] if plan["skipped"] else ""

    selected, reason = chin(_dt.date(2026, 12, 3), "2026-10")       # 未到次月 6 日
    assert selected is False and "发布窗" in reason
    assert chin(_dt.date(2026, 12, 6), "2026-10")[0] is True         # 进入 6-22 日发布窗
    selected, reason = chin(_dt.date(2026, 12, 22), "2026-11")       # 上月已入库
    assert selected is False and "已入库" in reason


def test_freshness_threshold_fits_chinacustoms_cadence():
    from src.tools import freshness
    today = _dt.date(2026, 12, 22)                                   # 11 月表最晚约 22 日到
    healthy = {t: "2026-11" for t in registry.CADENCE}
    healthy.update(dict.fromkeys(CN_TABLES, "2026-11"))
    healthy["partner_monthly:CN"] = "2026-11"
    assert not [f for f in freshness.evaluate(healthy, today) if f["module"] == "chinacustoms"]
    stalled = freshness.evaluate(dict(healthy, cn_regime_monthly="2026-08"), today)
    assert [f["table"] for f in stalled if f["module"] == "chinacustoms"] == ["cn_regime_monthly"]
