"""src-ukrbonds Onvista 公共快照采集器解析与落库单测。"""
import json
import sqlite3

import pytest

import tp
from tp import db


def _mem_db():
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    return conn


def test_pick_quote_points_prefers_btp_and_extracts_two_days():
    """同时存在 STU 盘中价与 BTP 日终定价时，应优先取 BTP 且提取 last/previousLast 两天。"""
    payload = {
        "quote": {
            "market": {"codeExchange": "STU"},
            "last": 66.04,
            "datetimeLast": "2026-12-08T07:16:09.018+00:00",
            "previousLast": 66.36,
            "datetimePreviousLast": "2026-12-07T20:45:34.573+00:00",
        },
        "quoteList": {
            "list": [
                {
                    "market": {"codeExchange": "STU"},
                    "last": 66.04,
                    "datetimeLast": "2026-12-08T07:16:09.018+00:00",
                    "previousLast": 66.36,
                    "datetimePreviousLast": "2026-12-07T20:45:34.573+00:00",
                },
                {
                    "market": {"codeExchange": "BTP"},
                    "last": 66.36,
                    "datetimeLast": "2026-12-07T20:45:40.057+00:00",
                    "previousLast": 66.22,
                    "datetimePreviousLast": "2026-12-04T20:45:48.393+00:00",
                },
            ]
        },
    }
    ex, pts = tp.ukrbonds._pick_quote_points(payload)
    assert ex == "BTP"
    assert pts == [("2026-12-04", 66.22), ("2026-12-07", 66.36)]


def test_pick_quote_points_fallback_dedup_and_validation():
    """BTP 无价时回退至次级交易所/顶层 quote，同日优先 last，非法日期与非正数被过滤。"""
    payload = {
        "quote": {
            "market": {"codeExchange": "FRA"},
            "last": 53.337,
            "datetimeLast": "2026-12-07T18:00:00+00:00",
            "previousLast": 53.1,
            "datetimePreviousLast": "2026-12-07T09:00:00+00:00",
        },
        "quoteList": {
            "list": [
                {"market": {"codeExchange": "BTP"}, "last": None, "datetimeLast": "2026-12-07T20:45:00+00:00"},
                {"market": {"codeExchange": "STU"}, "last": -1.0, "datetimeLast": "bad-date"},
            ]
        },
    }
    ex, pts = tp.ukrbonds._pick_quote_points(payload)
    assert ex == "FRA"
    assert pts == [("2026-12-07", 53.337)]


def test_run_onvista_writes_bond_daily_and_fails_loudly_on_empty(monkeypatch):
    """run_onvista 幂等写入 bond_daily；缺失有效行情或网络报错时显式抛 RuntimeError。"""
    ub = tp.ukrbonds
    monkeypatch.setattr(ub.net, "polite_sleep", lambda _s: None)

    sample = {
        "XS2895055981": {
            "quoteList": {"list": [{
                "market": {"codeExchange": "BTP"},
                "last": 66.36, "datetimeLast": "2026-12-07T20:45:40+00:00",
                "previousLast": 66.22, "datetimePreviousLast": "2026-12-04T20:45:48+00:00",
            }]}
        },
        "XS2895056369": {
            "quoteList": {"list": [{
                "market": {"codeExchange": "BTP"},
                "last": 52.522, "datetimeLast": "2026-12-07T20:45:40+00:00",
                "previousLast": 53.05, "datetimePreviousLast": "2026-12-04T20:45:48+00:00",
            }]}
        },
    }

    def fake_fetch(url, **_kw):
        for isin, data in sample.items():
            if isin in url:
                return json.dumps(data).encode()
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(ub.net, "fetch", fake_fetch)
    conn = _mem_db()
    cfg = {"ukrbonds": {"isins": {"2029": "XS2895055981", "2035": "XS2895056369"}}}
    n = ub.run_onvista(conn, cfg)
    assert n == 4
    rows = conn.execute(
        "SELECT series_id, date, price, ytm FROM bond_daily ORDER BY series_id, date"
    ).fetchall()
    assert rows == [
        ("UKRBOND_2029D", "2026-12-04", 66.22, None),
        ("UKRBOND_2029D", "2026-12-07", 66.36, None),
        ("UKRBOND_2035D", "2026-12-04", 53.05, None),
        ("UKRBOND_2035D", "2026-12-07", 52.522, None),
    ]

    # 空配置安全跳过
    assert ub.run_onvista(conn, {}) == 0

    # HTTP 200 但无有效行情 → 显式抛错，不静默写 0 行
    monkeypatch.setattr(ub.net, "fetch", lambda _url, **_kw: b'{"quoteList":{"list":[]}}')
    with pytest.raises(RuntimeError, match="无有效收盘行情"):
        ub.run_onvista(conn, cfg)

    conn.close()
