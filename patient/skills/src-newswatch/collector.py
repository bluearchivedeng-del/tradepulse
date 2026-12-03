"""出口政策事件哨兵采集器（Google News RSS + 标题翻译，免 Key）。

按配置词组拉取 Google News RSS，经域名白名单、标题品种词与滚动时间窗三道过滤后
写入 news_event，并按滚动窗口 + 60 天缓冲定期清理过期记录。受限网络环境需配置代理。
"""
import hashlib
import json
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date as _date, timedelta as _td
from email.utils import parsedate_to_datetime

from . import db, net

RSS_URL = ("https://news.google.com/rss/search?"
           "q={q}&hl=en&gl=US&ceid=US:en")
_HEADERS = dict(net.BROWSER_HEADERS)
_TR_MAX_CONSEC_FAILS = 2

# 标题翻译端点（主：Google clients5，备：MyMemory；失败保留英文原文）
TR_PRIMARY = ("https://clients5.google.com/translate_a/t?client=dict-chrome-ex"
              "&sl=en&tl=zh-CN&q={q}")
TR_FALLBACK = "https://api.mymemory.translated.net/get?langpair=en|zh-CN&q={q}"
_MAX_BYTES = 10 * 1024 * 1024


def _translate(text):
    for url, parse_fn in (
            (TR_PRIMARY, lambda d: d[0] if isinstance(d, list) and d else None),
            (TR_FALLBACK, lambda d: (d.get("responseData") or {}).get(
                "translatedText"))):
        try:
            raw = net.fetch(url.format(q=urllib.parse.quote(text)),
                            headers=_HEADERS, binary=True, timeout=20,
                            retries=1, max_bytes=_MAX_BYTES)
            cn = parse_fn(json.loads(raw))
            if cn and not str(cn).upper().startswith(
                    ("MYMEMORY WARNING", "INVALID", "QUERY LENGTH")):
                return str(cn).strip()
        except Exception:  # noqa: BLE001 翻译失败不影响采集
            continue
    return None


def _extract_host(raw):
    s = (raw or "").strip().lower()
    if not s:
        return ""
    if "://" not in s:
        s = "https://" + s
    try:
        return (urllib.parse.urlparse(s).hostname or "").lower()
    except ValueError:
        return ""


def _safe_http_link(raw):
    s = (raw or "").strip()
    try:
        p = urllib.parse.urlparse(s)
    except ValueError:
        return ""
    if p.scheme in ("http", "https") and p.netloc:
        return s
    return ""


def _fetch_items(query, timeout=40):
    url = RSS_URL.format(q=urllib.parse.quote(query))
    body = net.fetch(url, headers=_HEADERS, binary=True, timeout=timeout,
                     retries=1, max_bytes=_MAX_BYTES)
    out = []
    for it in ET.fromstring(body).findall(".//item"):
        src = it.find("source")
        try:
            pub = parsedate_to_datetime(
                it.findtext("pubDate") or "").strftime("%Y-%m-%dT%H:%M")
        except Exception:  # noqa: BLE001 日期解析失败按无日期丢弃
            continue
        link = _safe_http_link(it.findtext("link") or "")
        if not link:
            continue
        # 统一剥离协议、端口与路径提取裸 host，供白名单匹配
        _u = _extract_host(src.get("url") if src is not None else "")
        out.append({
            "title": (it.findtext("title") or "").strip(),
            "link": link,
            "published": pub,
            "publisher": (src.text or "").strip() if src is not None else "",
            "domain": _u,
        })
    return out


def run(conn, cfg):
    nw = cfg.get("newswatch") or {}
    whitelist = {d.lower().strip() for d in nw.get("whitelist", []) if d.strip()}
    days = int(nw.get("days", 30))
    win_since = (_date.today() - _td(days=days)).isoformat()
    keep_since = (_date.today() - _td(days=days + 60)).isoformat()
    _done_cn = dict(conn.execute(
        "SELECT eventid, title_cn FROM news_event WHERE title_cn IS NOT NULL"))
    results = {}
    queries = nw.get("queries", [])
    errs = []
    tr_consec_fails = 0
    tr_tripped = False
    for e in queries:
        try:
            items = _fetch_items(e["q"])
        except Exception as err:  # noqa: BLE001 单查询失败不拖垮其余
            print(f"[newswatch] {e['id']} 拉取失败,跳过: {err}")
            errs.append(f"{e['id']}: {err}")
            continue
        rows = []
        skip_old = skip_kw = skip_wl = 0
        for it in items:
            # 按代码内时间窗过滤，避免混入旧闻
            if it["published"][:10] < win_since:
                skip_old += 1
                continue
            # 标题须命中本组品种关键词
            require = [w.lower() for w in e.get("require", []) if w]
            if require and not any(
                    w in it["title"].lower() for w in require):
                skip_kw += 1
                continue
            if whitelist and not any(
                    it["domain"] == d or it["domain"].endswith("." + d)
                    for d in whitelist):
                skip_wl += 1
                continue
            eid = hashlib.sha1(it["link"].encode()).hexdigest()[:20]
            if eid in _done_cn:
                cn = _done_cn[eid]
            elif tr_tripped:
                cn = None
            else:
                cn = _translate(it["title"])
                if cn is not None:
                    _done_cn[eid] = cn
                    tr_consec_fails = 0
                else:
                    tr_consec_fails += 1
                    if tr_consec_fails >= _TR_MAX_CONSEC_FAILS:
                        tr_tripped = True
                        print("[newswatch] 翻译接口连续失败,本轮熔断跳过翻译(保留英文原文)")
                net.polite_sleep(1.0)
            rows.append((eid, it["published"], it["title"], cn, it["publisher"],
                         it["domain"], it["link"], e["id"], e.get("label", e["id"]),
                         _date.today().isoformat()))
        db.upsert_many(
            conn, "news_event",
            ["eventid", "published", "title", "title_cn", "publisher",
             "domain", "link", "group_id", "group_label", "fetched_on"],
            rows)
        conn.commit()
        results[e["id"]] = len(rows)
        skipped = skip_old + skip_kw + skip_wl
        print(f"[newswatch] {e['label']} 命中 {len(rows)} 条"
              f"(滤除 {skipped}/{len(items)}: 过期 {skip_old} / 词 {skip_kw} / 域 {skip_wl})")
        net.polite_sleep(1.8)
    # 清理:哨兵只留滚动窗口,不是长期档案(归档职责不在本表)
    conn.execute("DELETE FROM news_event WHERE published < ?", (keep_since,))
    conn.commit()
    if queries and len(errs) == len(queries):
        raise RuntimeError(f"newswatch 全部 {len(queries)} 组查询失败: {errs[0]}")
    return results
