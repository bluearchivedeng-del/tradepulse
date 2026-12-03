"""网络层防封加固单测：403 立即熔断、429 Retry-After 收缩重试、浏览器头与 newswatch 翻译熔断。"""
import io
import sqlite3
import sys
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import src.config as config

# 宿主机直跑=仓内 patient/;容器内挂载在 TPA_TP_ROOT(/srv/trade-pulse,只读)
PATIENT = Path(__file__).resolve().parents[1] / "patient"
if not PATIENT.exists():
    PATIENT = config.TP_ROOT
if str(PATIENT) not in sys.path:
    sys.path.insert(0, str(PATIENT))

import tp  # noqa: E402
from tp import db, net  # noqa: E402


def _http_err(code, retry_after=None):
    hdrs = Message()
    if retry_after is not None:
        hdrs["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(
        "https://example.com/test", code, f"HTTP {code}", hdrs, io.BytesIO(b""))


def test_fetch_stops_immediately_on_403(monkeypatch):
    calls = []
    sleeps = []

    def fake_urlopen(req, timeout=60):
        calls.append(dict(req.header_items()))
        raise _http_err(403)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(net.time, "sleep", lambda s: sleeps.append(s))

    try:
        net.fetch("https://example.com/waf", retries=3, backoff=2)
        assert False, "expected HTTPError 403"
    except urllib.error.HTTPError as e:
        assert e.code == 403

    assert len(calls) == 1, f"403 should not retry, got {len(calls)} calls"
    assert sleeps == [], f"403 should not sleep, got {sleeps}"
    assert "Chrome/" in calls[0].get("User-agent", "")
    assert "Accept-language" in calls[0]


def test_fetch_respects_429_retry_after_and_caps_retries(monkeypatch):
    calls = []
    sleeps = []

    def fake_urlopen(req, timeout=60):
        calls.append(dict(req.header_items()))
        raise _http_err(429, retry_after=12)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(net.time, "sleep", lambda s: sleeps.append(s))

    try:
        net.fetch("https://example.com/api", headers={"User-Agent": net.TP_UA},
                  retries=5, backoff=2)
        assert False, "expected HTTPError 429"
    except urllib.error.HTTPError as e:
        assert e.code == 429

    assert len(calls) == 2, f"429 should cap retries at 2, got {len(calls)}"
    assert sleeps == [12.0], f"429 should sleep Retry-After=12s, got {sleeps}"
    # 显式传入 TP_UA 时不混入浏览器 Accept-Language 头
    assert calls[0].get("User-agent") == net.TP_UA
    assert "Accept-language" not in calls[0]


def test_polite_sleep_applies_jitter(monkeypatch):
    recorded = []
    monkeypatch.setattr(net.time, "sleep", lambda s: recorded.append(s))
    for _ in range(10):
        net.polite_sleep(1.0, jitter=0.35)
    assert len(recorded) == 10
    assert all(0.65 <= s <= 1.35 for s in recorded)


def test_newswatch_translate_circuit_breaker(monkeypatch):
    nw = tp.newswatch
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)

    fake_items = [
        {"title": f"Grain export headline {i}",
         "link": f"https://reuters.com/article/{i}",
         "published": "2099-01-01T10:00",
         "publisher": "Reuters",
         "domain": "reuters.com"}
        for i in range(4)
    ]
    tr_calls = []

    monkeypatch.setattr(nw, "_fetch_items", lambda q: fake_items)
    monkeypatch.setattr(nw, "_translate", lambda t: tr_calls.append(t) or None)
    monkeypatch.setattr(net, "polite_sleep", lambda *a, **kw: None)

    cfg = {
        "newswatch": {
            "days": 30,
            "whitelist": ["reuters.com"],
            "queries": [{"id": "g1", "label": "Grain", "q": "grain", "require": ["grain"]}],
        }
    }
    res = nw.run(conn, cfg)
    assert res == {"g1": 4}
    # 连续失败 2 次后熔断，后 2 条不再请求翻译接口
    assert len(tr_calls) == 2, f"expected circuit breaker after 2 fails, got {len(tr_calls)}"
    cnt = conn.execute("SELECT COUNT(*) FROM news_event").fetchone()[0]
    assert cnt == 4
