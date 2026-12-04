"""src-korea 年累计语境防护与文本腿留档判例测试。

判例来源:2026-12-04 数据审计——2019/2020 年 12 月 korea_flash 的 balance
把「연간 무역수지 N억 달러 흑자」(全年顺差)存成当月顺差;12 月收官公报
年累计句前置时,现行正则须跳过该类匹配取月度句。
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

kc = tp.koreacustoms

_LEAD = ("수출은 1,230억 달러로 전년동기대비 5.2% 증가, "
         "수입은 850억 달러로 1.8% 증가했다. ")


def test_monthly_sentence_first_unchanged():
    body = kc._parse_body(_LEAD + "무역수지 380억 달러 흑자로 … "
                          "한편 연간 무역수지 3,920억 달러 흑자 기록")
    assert body["balance_usd"] == 38000.0


def test_annual_sentence_first_is_skipped():
    # 旧实现 re.search 取首个匹配会把年累计 3,920억 当月度值(判例复现形态)
    body = kc._parse_body(_LEAD + "연간 무역수지 3,920억 달러 흑자 기록 … "
                          "12월 무역수지 380억 달러 흑자")
    assert body["balance_usd"] == 38000.0


def test_semis_annual_context_skipped():
    body = kc._parse_body(_LEAD + "반도체 수출 130억 달러, "
                          "연간 반도체 수출 누적 1,400억 달러 돌파")
    assert body["semis_usd"] == 13000.0


def test_real_archive_december_snippet_parses_monthly():
    """留档原文句式(2019-12 prelim):月度句应解出 20억,年累计 392억 不生效。"""
    snippet = ("'19년 12월 수출입 실적 ㅇ ('19.12월) 수출은 457억 달러로 "
               "전년동기대비 5.2% 감소, 수입은 437억 달러로 0.7% 감소했다. "
               "무역수지 20억 달러 흑자로 … 한편 연간 무역수지 392억 달러 흑자")
    body = kc._parse_body(snippet)
    assert body and body["balance_usd"] == 2000.0


def test_motie_writes_text_archive(monkeypatch):
    motie = tp.koreamotie
    article = ("<html><body>‘25.5월 수출은 전년 동월 대비 5.6% 증가한 571억 달러…"
               "증감률 (%) 】 반도체 564 (+25.9) 디스플레이 190 (+29.0) "
               "무선통신기기 190 (+7.0) 컴퓨터 120 (+410) 자동차 65 (+18.0) "
               "자동차부품 20 (+9.0) 선박 26 (+35.0) 석유제품 61 (+87.0) "
               "석유화학 43 (+37.0) 이차전지 8 (+23.0) 일반기계 42 (+10.0) "
               "전기기기 20 (+53.0) 철강 22 (+23.0) 비철금속 16 (+29.0) "
               "농수산식품 12 (+15.0) 화장품 14 (+53.0) 생활용품 8 (-13.0) "
               "섬유 9 (+5.0) 가전 6 (+2.0) 바이오헬스 13 (-9.0)</body></html>")

    monkeypatch.setattr(tp.net, "polite_sleep", lambda *a, **k: None)
    monkeypatch.setattr(
        motie, "_fetch",
        lambda url: ('<a href="/kor/article/ATCL3f49a5a8c/1/view">'
                     '<i>25.5월 수출입동향</i></a>' if "pageIndex" in url else article))
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    try:
        motie.run(conn, {})
        row = conn.execute("SELECT content FROM text_archive"
                           " WHERE source='motie' AND item_key='2025-05'").fetchone()
        assert row and "증감률 (%) 】 반도체" in row[0]
        assert conn.execute("SELECT COUNT(*) FROM korea_motie"
                            " WHERE month='2025-05' AND kind='item'").fetchone()[0] >= 14
    finally:
        conn.close()


def test_vnfast_writes_text_archive(monkeypatch):
    vnfast = tp.vnfast
    nav = ('<a href="https://www.nso.gov.vn/bai-top/2026/01/'
           'bao-cao-tinh-hinh-kinh-te-xa-hoi-thang-muoi-hai/">x</a>')
    post = ("<html><body>Kim ngạch xuất khẩu hàng hóa tháng 12 đạt 65,32 tỷ USD, "
            "nhập khẩu hàng hóa đạt 61,08 tỷ USD. Hoa Kỳ là thị trường xuất khẩu "
            "lớn nhất đạt 120,5 tỷ USD.</body></html>")

    monkeypatch.setattr(tp.net, "polite_sleep", lambda *a, **k: None)
    monkeypatch.setattr(
        vnfast, "_get",
        lambda url, **k: post if "bai-top" in url else nav)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    try:
        vnfast.run(conn, {})
        # 文件夹 2026/01 + thang-muoi-hai → 数据月 2025-12
        row = conn.execute("SELECT content FROM text_archive"
                           " WHERE source='vnfast' AND item_key='2025-12'").fetchone()
        assert row and "xuất khẩu hàng hóa" in row[0]
        assert conn.execute("SELECT exp_b FROM vn_fast_monthly"
                            " WHERE month='2025-12'").fetchone()[0] == 65.32
    finally:
        conn.close()
