"""公告文本三腿采集器（koreacustoms / koreamotie / vnfast）纯抓取与原文留档单测。

三腿采集器在无模型密钥的 collector 容器内运行，只做列表发现、期间定界、去脚本与
text_archive 原文留档；语义提数与三道守门全部归属独立技能 tp-extract。
"""
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
PATIENT = BASE / "patient"
if not PATIENT.exists():
    import src.config as config
    PATIENT = config.TP_ROOT
if str(PATIENT) not in sys.path:
    sys.path.insert(0, str(PATIENT))

import tp  # noqa: E402
from tp import db  # noqa: E402


def test_kcs_title_and_year_parsing():
    kc = tp.koreacustoms
    assert kc._parse_title("’21년 연간 및 12월 수출입 현황")[:3] == ("2021-12-31", "M", "prelim")
    assert kc._parse_title("2026년 11월 수출입 현황 [확정치]")[:3] == ("2026-11-30", "M", "final")
    assert kc._parse_title("2026년 11월 1일~10일 수출입 현황")[:3] == ("2026-11-10", "P1", "prelim")
    assert kc._parse_title_partial("12월 수출입 현황") == (12, "M", "prelim", 1, None)
    assert kc._year_from_pub("2026-01-02", 12) == 2025

# motie 判例正文:‘25.5월 动向稿含 20 品目出口表(증감률 表 ≥14 项才落结构化行)
_MOTIE_ARTICLE = ("<html><body>‘25.5월 수출은 전년 동월 대비 5.6% 증가한 571억 달러…"
                  "증감률 (%) 】 반도체 564 (+25.9) 디스플레이 190 (+29.0) "
                  "무선통신기기 190 (+7.0) 컴퓨터 120 (+410) 자동차 65 (+18.0) "
                  "자동차부품 20 (+9.0) 선박 26 (+35.0) 석유제품 61 (+87.0) "
                  "석유화학 43 (+37.0) 이차전지 8 (+23.0) 일반기계 42 (+10.0) "
                  "전기기기 20 (+53.0) 철강 22 (+23.0) 비철금속 16 (+29.0) "
                  "농수산식품 12 (+15.0) 화장품 14 (+53.0) 생활용품 8 (-13.0) "
                  "섬유 9 (+5.0) 가전 6 (+2.0) 바이오헬스 13 (-9.0)</body></html>")


def test_kcs_archives_raw_html_without_scripts(monkeypatch):
    kc = tp.koreacustoms
    list_html = (
        '<a class="nttInfoBtn" data-id="101" data-url="abcdef12" '
        'title="2026년 11월 수출입 현황 [잠정치]">x</a>'
        '<td data-table="date">2026.12.01</td>'
    )
    detail_html = (
        "<html><body><script>alert(1)</script>"
        "<th>등록일</th><td>2026.12.01</td>"
        "<table><tr><td>수출</td><td>121639</td></tr></table>"
        + (" " * 2100) + "</body></html>"
    )
    monkeypatch.setattr(tp.net, "polite_sleep", lambda *a, **k: None)
    monkeypatch.setattr(kc, "_fetch", lambda url, **k: list_html if "selectNttList" in url else detail_html)

    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    try:
        res = kc.run(conn, {"koreacustoms": {"pages_per_increment": 1}})
        assert res["articles"] == 1
        row = conn.execute(
            "SELECT title, raw_content, url FROM text_archive"
            " WHERE source='korea_flash' AND item_key='2026-11-30|M|prelim'"
        ).fetchone()
        assert row and "2026년 11월" in row[0]
        assert "121639" in row[1] and "alert(1)" not in row[1]
        assert "nttSn=101" in row[2]
    finally:
        conn.close()


def test_motie_archives_raw_content_and_title(monkeypatch):
    motie = tp.koreamotie
    article = (
        "<html><body><script>bad()</script>"
        "‘25.5월 수출은 전년 동월 대비 5.6% 증가한 571억 달러…"
        "【 품목 】 반도체 564 (+25.9) 생활용품 8 (-13.0)</body></html>"
    )
    monkeypatch.setattr(tp.net, "polite_sleep", lambda *a, **k: None)
    monkeypatch.setattr(
        motie, "_fetch",
        lambda url: ('<a href="/kor/article/ATCL3f49a5a8c/1/view">'
                     '<i>25.5월 수출입동향</i></a>' if "pageIndex" in url
                     else article))
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    try:
        res = motie.run(conn, {"koreamotie": {"pages_per_increment": 1}})
        assert res["months"] == 1
        row = conn.execute(
            "SELECT title, raw_content FROM text_archive"
            " WHERE source='motie' AND item_key='2025-05'"
        ).fetchone()
        assert row and row[0] == "25.5월 수출입동향"
        assert "반도체 564" in row[1] and "bad()" not in row[1]
    finally:
        conn.close()


def test_motie_backfill_rearchives_known_month(monkeypatch):
    """text_archive 迟于结构化表上线:已知月份缺原文时增量仍跳过,--backfill 重抓补档。"""
    motie = tp.koreamotie
    listing = ('<a href="/kor/article/ATCL3f49a5a8c/1/view">'
               '<i>25.5월 수출입동향</i></a>')

    monkeypatch.setattr(tp.net, "polite_sleep", lambda *a, **k: None)
    monkeypatch.setattr(
        motie, "_fetch",
        lambda url: listing if "pageIndex=1" in url else _MOTIE_ARTICLE)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    try:
        # 复现补档机制上线前的历史库形态:结构化行在、原文缺失
        conn.execute(
            "INSERT INTO korea_motie(month, kind, name, value_usd, yoy)"
            " VALUES('2025-05', 'item', '반도체', 56400.0, 25.9)")
        conn.commit()

        motie.run(conn, {"koreamotie": {"pages_per_increment": 1}})  # 增量:已知月份跳过,不补原文
        assert conn.execute("SELECT COUNT(*) FROM text_archive"
                            " WHERE source='motie'").fetchone()[0] == 0

        motie.run(conn, {}, backfill=True)  # 回填:缺档已知月份重抓补档
        row = conn.execute("SELECT raw_content FROM text_archive"
                           " WHERE source='motie' AND item_key='2025-05'").fetchone()
        assert row and "증감률 (%) 】 반도체" in row[0]
    finally:
        conn.close()


def test_vnfast_archives_raw_content_with_cross_year_month(monkeypatch):
    vnfast = tp.vnfast
    nav = ('<a href="https://www.nso.gov.vn/bai-top/2026/01/'
           'bao-cao-tinh-hinh-kinh-te-xa-hoi-thang-muoi-hai/">x</a>')
    post = (
        "<html><head><title>Báo cáo tháng 12/2025</title><script>evil()</script></head>"
        "<body>Kim ngạch xuất khẩu hàng hóa tháng 12 đạt 65,32 tỷ USD, "
        "nhập khẩu hàng hóa đạt 61,08 tỷ USD.</body></html>"
    )
    monkeypatch.setattr(tp.net, "polite_sleep", lambda *a, **k: None)
    monkeypatch.setattr(
        vnfast, "_get",
        lambda url, **k: post if "bai-top" in url else nav)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    try:
        res = vnfast.run(conn, {})
        assert res["fetched"] == 1
        # 文件夹 2026/01 + thang-muoi-hai → 数据月 2025-12
        row = conn.execute(
            "SELECT title, raw_content FROM text_archive"
            " WHERE source='vnfast' AND item_key='2025-12'"
        ).fetchone()
        assert row and "tháng 12/2025" in row[0]
        assert "65,32 tỷ USD" in row[1] and "evil()" not in row[1]

        # 模拟 tp-extract 回写缩减 MD 后次日重抓相同原文：不得将 content 覆写回原始 HTML
        conn.execute(
            "UPDATE text_archive SET content='REDUCED_MD' WHERE source='vnfast' AND item_key='2025-12'")
        conn.commit()
        vnfast.run(conn, {})
        content_after = conn.execute(
            "SELECT content FROM text_archive WHERE source='vnfast' AND item_key='2025-12'"
        ).fetchone()[0]
        assert content_after == "REDUCED_MD"
    finally:
        conn.close()


def test_vnfast_rearchives_old_post_from_recorded_url(monkeypatch):
    """站点分页失效(深层页与首页同内容),列表够不到的历史帖按库内记录 URL 补档(判例:2026-01)。"""
    vnfast = tp.vnfast
    post = ("<html><body>Kim ngạch xuất khẩu hàng hóa tháng 1 đạt 62,10 tỷ USD, "
            "nhập khẩu hàng hóa đạt 58,40 tỷ USD.</body></html>")

    monkeypatch.setattr(tp.net, "polite_sleep", lambda *a, **k: None)
    monkeypatch.setattr(vnfast, "_get", lambda url, **k: post)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    try:
        # 复现补档机制上线前的历史库形态:2026-01 结构化行在、原文缺失
        conn.execute(
            "INSERT INTO vn_fast_monthly(month, exp_b, imp_b, cum_exp_us_b,"
            " cum_imp_cn_b, url, fetched_at) VALUES('2026-01', 62.1, 58.4,"
            " NULL, NULL, 'https://www.nso.gov.vn/bai-top/2026/02/x/', 'x')")
        conn.commit()
        # 列表页返回正文(无导航链接)→ 未发现月报帖,只能走老帖补档腿
        vnfast.run(conn, {})
        row = conn.execute("SELECT content FROM text_archive"
                           " WHERE source='vnfast' AND item_key='2026-01'").fetchone()
        assert row and "xuất khẩu hàng hóa" in row[0]
    finally:
        conn.close()
