"""§八.2 台股月营收侧写折叠块（sections/eastasia/twrevenue.py）回归单测。

覆盖三类红线：全字段 XSS 转义（模块自带转义、不经 _EscapedConn）、空库/缺表整块跳过
（不得拖垮 §八 其余板块）、N/M 家数与 summary 计数口径。
"""
import hashlib
import sqlite3

import pytest


@pytest.fixture(autouse=True)
def _console_path(ensure_console_path):
    pass


@pytest.fixture
def twrev():
    from sections.eastasia import twrevenue
    return twrevenue


CFG = {"twse_console": {"china_entity_regex": "中國|大陸|上海", "cny_smoothing": True}}
XSS = "<script>alert(1)</script><img src=x onerror=fetch('/.env')>"


def _rev(conn, ym, code, name, ind, remark, *, rev=1000, rev_py=500, yoy=100.0):
    conn.execute(
        "INSERT INTO tw_revenue_monthly(year_month, market, registration, code, name, industry,"
        " rev_current, rev_prev_month, rev_prev_year_month, mom_pct, yoy_pct,"
        " rev_cum, rev_cum_prev_year, cum_yoy_pct, remark, has_remark, fetched_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ym, "TWSE", "domestic", code, name, ind,
         rev, 900, rev_py, 10.0, yoy, None, None, None, remark, 1, "2026-12-18 00:00:00"))


def _lbl(conn, code, remark, *, is_elec=1, is_noise=0, price_type="supply_tight",
         china=0, sent="none", reason="涨价驱动", ind="電子零組件業"):
    rh = hashlib.sha1(remark.strip().encode("utf-8")).hexdigest()[:16]
    conn.execute(
        "INSERT INTO tw_remark_labels(id, code, name, industry, is_elec, remark_hash, months_count,"
        " sample_ym, remark, is_noise, price_type, segment, china_related, china_sentiment,"
        " reason_summary, needs_review, model_id, labeled_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"{code}_{rh}", code, "n", ind, is_elec, rh, 1, "2026-11", remark,
         is_noise, price_type, "", china, sent, reason, 0, "test", "2026-12-18T00:00:00+00:00"))


def test_remark_hash_parity_with_tp_extract_twse_labels(twrev):
    """twrevenue._remark_hash 与 tp-extract/twse_labels.remark_hash 为跨模块边界刻意双实现,
    本用例钉死 SHA-1(TRIM(remark))[:16] 同源契约,防两份实现静默漂移。"""
    import importlib.util
    from pathlib import Path

    labels_path = Path(twrev.__file__).resolve().parents[3] / "tp-extract" / "twse_labels.py"
    assert labels_path.is_file(), f"twse_labels 不在预期路径: {labels_path}"
    spec = importlib.util.spec_from_file_location("_parity_twse_labels", labels_path)
    labels = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(labels)
    for s in ("", "   ", "漲價,受惠新台幣貶值", "<script>alert(1)</script>", "  台積電法說備註  "):
        assert twrev._remark_hash(s) == labels.remark_hash(s)


def test_empty_db_renders_nothing(twrev):
    """空库（SCHEMA 已建但无数据）：整块跳过，返回空列表。"""
    conn = sqlite3.connect(":memory:")
    from tp import db
    conn.executescript(db.SCHEMA)
    assert twrev.render_fold(conn, CFG) == []
    conn.close()


def test_missing_tables_renders_nothing(twrev):
    """旧库无 tw_* 表：静默跳过而非抛错。"""
    conn = sqlite3.connect(":memory:")
    assert twrev.render_fold(conn, CFG) == []
    conn.close()


def test_revenue_without_labels_shows_pending_note(twrev):
    conn = sqlite3.connect(":memory:")
    from tp import db
    conn.executescript(db.SCHEMA)
    _rev(conn, "2026-11", "2317", "X", "電子零組件業", "漲價")
    out = "".join(twrev.render_fold(conn, CFG))
    assert "标注表缺失" in out and "tw_remark_labels" in out
    conn.close()


def test_counts_and_xss_escaping(twrev):
    """N/M 家数、summary 计数与全字段转义（名称/行业/备注/摘要均注入 XSS 探针）。"""
    conn = sqlite3.connect(":memory:")
    from tp import db
    conn.executescript(db.SCHEMA)
    # 24 个月内 4 个月命中 → 高频(≥3)；另 1 家仅 1 个月 → 低频；1 家 china 命中
    remark = f"受惠漲價{XSS}"
    for i, ym in enumerate(("2026-08", "2026-09", "2026-10", "2026-11")):
        _rev(conn, ym, "2317", f"鴻海{XSS}", f"電子零組件業{XSS}", remark)
    _lbl(conn, "2317", remark, reason=f"涨价驱动{XSS}")
    _rev(conn, "2026-11", "1101", "台泥", "水泥工業", "本業成長")
    _lbl(conn, "1101", "本業成長", is_elec=0, price_type="supply_tight", ind="水泥工業")
    _rev(conn, "2026-11", "2646", "星宇", "航運業", "大陸貨運需求增加")
    _lbl(conn, "2646", "大陸貨運需求增加", is_elec=0, price_type="none",
         china=1, sent="pos", reason="大陆需求", ind="航運業")
    # 分母：2317 高频(4/4 期命中)；1101 仅 1 期 → 低频折叠区；2646 仅进大陆备注
    html = "".join(twrev.render_fold(conn, CFG))

    assert "<script>alert(1)</script>" not in html
    assert "<img src=x onerror=" not in html
    assert "&lt;script&gt;" in html                      # 名称里的 XSS 已转义
    assert "1/1 家" in html                              # 主题行 N/M（電子零組件業 1 家高频/1 家曾出现）
    assert "高频涨价标的 1 家" in html                    # 仅 2317 达到 ≥3 次
    assert "低频 / 新进（近 4 期 1–2 次，共 1 家）" in html   # 1101
    assert "大陆命中 1 条" in html and "标注 4 期" in html
    conn.close()


def test_company_segment_map_loaded_by_default_and_groups_electronics(twrev):
    """默认渲染须自动加载 tp-console/company_segment_map.json，精准归组电子细分而非退回官方大类。"""
    assert twrev._MAP_PATH.is_file()
    seg_map = twrev._load_elec_segment_map()
    assert len(seg_map) >= 50 and seg_map.get("5289") == "存储/DRAM模组" and seg_map.get("1815") == "电子级玻纤布"

    conn = sqlite3.connect(":memory:")
    from tp import db
    conn.executescript(db.SCHEMA)
    for ym in ("2026-09", "2026-10", "2026-11"):
        _rev(conn, ym, "5289", "宜鼎", "電腦及週邊設備業", "需求強勁單價上漲")
    _lbl(conn, "5289", "需求強勁單價上漲", is_elec=1, price_type="supply_tight", ind="電腦及週邊設備業")
    _rev(conn, "2026-11", "1815", "富喬", "電子零組件業", "玻纖布供不應求")
    _lbl(conn, "1815", "玻纖布供不應求", is_elec=1, price_type="supply_tight", ind="電子零組件業")

    html = "".join(twrev.render_fold(conn, CFG))
    assert '<span class="tr-name">存储/DRAM模组</span>' in html
    assert '<span class="tr-name">電腦及週邊設備業</span>' not in html
    assert '<span class="seg-tag">电子级玻纤布</span>' in html
    conn.close()


def test_theme_universe_denominator_respects_24_month_window(twrev):
    """超过近 24 期标注窗的旧信号公司不得计入主题分母 M（N/M 家严格对齐 24 期滚动窗）。"""
    conn = sqlite3.connect(":memory:")
    from tp import db
    from tp import parse as tp_parse
    conn.executescript(db.SCHEMA)

    # 26 个连续已标注月份（2024-10 ~ 2026-11）→ win24_yms 仅含 2024-12 ~ 2026-11
    months = tp_parse.month_range("2024-10", "2026-11")
    assert len(months) == 26
    for ym in months:
        _rev(conn, ym, "9999", "基準公司", "其他業", "例行說明")
    _lbl(conn, "9999", "例行說明", is_elec=0, price_type="none", ind="其他業")

    # 2451(創見, 存储/DRAM模组) 仅在窗外 2024-10/11 出现过涨价信号
    for ym in ("2024-10", "2024-11"):
        _rev(conn, ym, "2451", "創見", "半導體業", "記憶體漲價")
    _lbl(conn, "2451", "記憶體漲價", is_elec=1, price_type="supply_tight", ind="半導體業")

    # 5289(宜鼎, 存储/DRAM模组) 在窗内 2026-09~11 高频命中 3 期
    for ym in ("2026-09", "2026-10", "2026-11"):
        _rev(conn, ym, "5289", "宜鼎", "電腦及週邊設備業", "工控模組漲價")
    _lbl(conn, "5289", "工控模組漲價", is_elec=1, price_type="supply_tight", ind="電腦及週邊設備業")

    html = "".join(twrev.render_fold(conn, CFG))
    assert "标注 24 期" in html
    assert '<span class="tr-name">存储/DRAM模组</span>' in html
    assert ">1/1 家<" in html
    assert ">1/2 家<" not in html
    conn.close()


def test_fold_visual_highlight_anchor_unlabeled_badge_and_meta(twrev):
    """折叠框保持默认收起，但具备醒目靛蓝边框/色条/锚点/展开提示与待标徽章，并产出结构化摘要。"""
    assert "border:1.5px solid #818cf8" in twrev.TWREV_CSS
    assert "border-left:5px solid #4f46e5" in twrev.TWREV_CSS
    assert "点击展开 ▾" in twrev.TWREV_CSS
    assert "收起 ▴" in twrev.TWREV_CSS

    conn = sqlite3.connect(":memory:")
    from tp import db
    conn.executescript(db.SCHEMA)
    for ym in ("2026-09", "2026-10", "2026-11"):
        _rev(conn, ym, "5289", "宜鼎", "電腦及週邊設備業", "需求強勁單價上漲")
    _lbl(conn, "5289", "需求強勁單價上漲", is_elec=1, price_type="supply_tight", ind="電腦及週邊設備業")
    # 新增一条尚未标注的有效备注
    _rev(conn, "2026-11", "2330", "台積電", "半導體業", "AI 客戶拉貨動能強勁")

    frags, meta = twrev.render_fold_with_meta(conn, CFG)
    html = "".join(frags)
    assert '<details id="ea-tw-rev" class="twrev-fold">' in html
    assert ' open' not in html.split("<summary>", 1)[0]   # 保持默认折叠
    assert '<span class="tr-pill">台股侧写</span>' in html
    assert '<span class="tr-title">台股月营收侧写（2026-11）</span>' in html
    assert '<span class="tr-unlbl">待标 1 条</span>' in html
    assert '<span class="tr-cta" aria-hidden="true"></span>' in html
    assert "<script" not in html.lower()
    assert meta == {
        "target_ym": "2026-11",
        "labels_missing": False,
        "labeled_months": 3,
        "pu_high_cnt": 1,
        "cn_cur_cnt": 0,
        "matched_cur": 1,
        "unlabeled_cur": 1,
    }
    conn.close()


def test_theme_universe_isolates_elec_and_non_elec_buckets(twrev):
    """同名行业跨电子/非电子分桶（如通信網路業含电信 is_elec=0 与未映射网通电子 is_elec=1）分母互不串算。"""
    conn = sqlite3.connect(":memory:")
    from tp import db
    conn.executescript(db.SCHEMA)
    for ym in ("2026-09", "2026-10", "2026-11"):
        _rev(conn, ym, "2412", "中華電", "通信網路業", "高資費資安專線需求緊俏")
        _rev(conn, ym, "4906", "正文", "通信網路業", "網通設備急單缺料漲價")
    _lbl(conn, "2412", "高資費資安專線需求緊俏", is_elec=0, price_type="supply_tight", ind="通信網路業")
    _lbl(conn, "4906", "網通設備急單缺料漲價", is_elec=1, price_type="supply_tight", ind="通信網路業")

    html = "".join(twrev.render_fold(conn, CFG))
    assert html.count(">1/1 家<") == 2
    assert ">1/2 家<" not in html
    conn.close()


def test_same_month_cross_market_code_dedup(twrev):
    """同一公司在转上市当月同时出现 TPEX/TWSE 两行时按 code 去重，不重复计数亦不导致 N > M。"""
    conn = sqlite3.connect(":memory:")
    from tp import db
    conn.executescript(db.SCHEMA)
    rem = "AI 伺服器電源供不應求漲價"
    for ym in ("2026-09", "2026-10"):
        _rev(conn, ym, "6999", "測試電子", "電子零組件業", rem, rev=1000)
    # 2026-11 同月出现 TPEX 与 TWSE 两条（模拟上柜转上市）
    conn.execute(
        "INSERT INTO tw_revenue_monthly VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("2026-11", "TPEX", "domestic", "6999", "測試電子", "電子零組件業",
         200, 900, 500, -77.0, -60.0, None, None, None, rem, 1, "2026-12-11"),
    )
    conn.execute(
        "INSERT INTO tw_revenue_monthly VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("2026-11", "TWSE", "domestic", "6999", "測試電子", "電子零組件業",
         1500, 900, 500, 66.7, 200.0, None, None, None, rem, 1, "2026-12-11"),
    )
    _lbl(conn, "6999", rem, is_elec=1, price_type="supply_tight", ind="電子零組件業")

    frags, meta = twrev.render_fold_with_meta(conn, CFG)
    html = "".join(frags)
    assert meta["matched_cur"] == 1
    assert meta["pu_high_cnt"] == 1
    assert ">1/1 家<" in html
    assert ">2/1 家<" not in html
    conn.close()


def test_invalid_china_regex_gracefully_falls_back(twrev):
    """配置中非法 china_entity_regex 不得导致渲染崩溃，应安全降级至默认高亮正则；且大陆表 YoY 配色按数值正负而非情绪倾向。"""
    conn = sqlite3.connect(":memory:")
    from tp import db
    conn.executescript(db.SCHEMA)
    _rev(conn, "2026-11", "2646", "星宇", "航運業", "大陸貨運需求回溫", yoy=-15.0)
    _lbl(conn, "2646", "大陸貨運需求回溫", is_elec=0, price_type="none", china=1, sent="pos", reason="大陆需求", ind="航運業")
    bad_cfg = {"twse_console": {"china_entity_regex": "[unclosed(", "cny_smoothing": True}}
    html = "".join(twrev.render_fold(conn, bad_cfg))
    assert "<mark>大陸</mark>" in html
    assert '<td class="num neg">-15.0%</td>' in html
    assert '<span class="dir-pos">正面</span>' in html
    conn.close()
