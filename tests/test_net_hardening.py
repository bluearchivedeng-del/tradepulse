"""网络层防封加固单测：403 立即熔断、429 Retry-After 收缩重试、浏览器头与 newswatch 翻译熔断。"""
import io
import sqlite3
import urllib.error
import urllib.request
from email.message import Message

import tp
from tp import db, net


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


def test_newswatch_translate_uses_google_only_and_no_mymemory_fallback(monkeypatch):
    """newswatch 翻译仅走 Google clients5，不回退 MyMemory 模糊 TM（防国别/品种串改），失败回退英文。"""
    nw = tp.newswatch
    called_urls = []

    def fake_fetch(url, **kw):
        called_urls.append(url)
        if "China" in url:
            return b'[["\xe4\xb8\xad\xe5\x9b\xbd\xe9\x87\x87\xe8\xb4\xad\xe5\xa4\xa7\xe8\xb1\x86", "en"]]'
        if "Soy" in url:
            return b'["\xe5\xa4\xa7\xe8\xb1\x86\xe5\x87\xba\xe5\x8f\xa3"]'
        raise RuntimeError("429 rate limited")

    monkeypatch.setattr(net, "fetch", fake_fetch)
    assert nw._translate("China buys soybeans") == "中国采购大豆"
    assert nw._translate("Soy exports") == "大豆出口"
    assert nw._translate("Failing headline") is None
    assert len(called_urls) == 3
    assert all("clients5.google.com" in u for u in called_urls)
    assert not any("mymemory" in u for u in called_urls)


def test_newswatch_retranslates_when_same_url_updates_title(monkeypatch):
    """滚动专题页复用同一 link 更新英文标题时，翻译缓存必须失效并重译，不得沿用旧译文。"""
    nw = tp.newswatch
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)

    link = "https://news.google.com/rss/articles/same-living-url?oc=5"
    batch = [
        {"title": "USDA Exports: Spain buys soymeal - Farm Progress",
         "link": link, "published": "2099-11-20T08:00",
         "publisher": "Farm Progress", "domain": "farmprogress.com"}
    ]
    tr_map = {
        "USDA Exports: Spain buys soymeal - Farm Progress": "美国农业部出口：西班牙购买豆粕 - Farm Progress",
        "USDA Exports: China buys more soybeans - Farm Progress": "美国农业部出口：中国购买更多大豆 - Farm Progress",
    }
    tr_calls = []

    monkeypatch.setattr(nw, "_fetch_items", lambda q: batch)
    monkeypatch.setattr(nw, "_translate", lambda t: tr_calls.append(t) or tr_map[t])
    monkeypatch.setattr(net, "polite_sleep", lambda *a, **kw: None)

    cfg = {
        "newswatch": {
            "days": 30,
            "whitelist": ["farmprogress.com"],
            "queries": [{"id": "g1", "label": "USDA", "q": "usda", "require": ["usda"]}],
        }
    }
    nw.run(conn, cfg)
    assert conn.execute("SELECT title_cn FROM news_event").fetchone()[0] == tr_map[batch[0]["title"]]

    # 同 URL 再次抓取且标题未变 → 命中缓存，不重复调用翻译
    nw.run(conn, cfg)
    assert len(tr_calls) == 1

    # 同 URL 滚动改标题为「中国购买更多大豆」→ 缓存失效，重新翻译
    batch[0] = {
        "title": "USDA Exports: China buys more soybeans - Farm Progress",
        "link": link, "published": "2099-12-04T08:00",
        "publisher": "Farm Progress", "domain": "farmprogress.com",
    }
    nw.run(conn, cfg)
    assert len(tr_calls) == 2
    row = conn.execute("SELECT title, title_cn FROM news_event").fetchone()
    assert row == (
        "USDA Exports: China buys more soybeans - Farm Progress",
        "美国农业部出口：中国购买更多大豆 - Farm Progress",
    )
