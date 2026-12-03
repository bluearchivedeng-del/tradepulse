"""Google News RSS 外部交叉验证公共引擎（tp-verify 抽检消费 fetch_titles）。"""
import html as html_mod
import urllib.parse
import xml.etree.ElementTree as ET

from . import net

RSS_BASE = "https://news.google.com/rss/search"


def fetch_titles(queries, proxy=None, timeout=12, *,
                 hl="ko", gl="KR", ceid="KR:ko"):
    """逐查询试 Google News RSS，首个有结果的查询返回 [(title, domain), ...]；网络全败返回 None。"""
    for q in queries:
        url = RSS_BASE + "?" + urllib.parse.urlencode(
            {"q": q, "hl": hl, "gl": gl, "ceid": ceid})
        body = None
        for p in ([None, proxy] if proxy else [None]):
            try:
                body = net.fetch(url, timeout=timeout, retries=1, proxy=p)
                break
            except Exception:  # noqa: BLE001 直连失败换代理重试
                body = None
        if body is None:
            return None
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            continue
        out = []
        for item in root.iter("item"):
            title = html_mod.unescape(item.findtext("title") or "").strip()
            src_el = item.find("source")
            dom = (src_el.get("url") or "") if src_el is not None else ""
            if dom.startswith(("http://", "https://")):
                dom = dom.split("://", 1)[1]
            dom = dom.split("/", 1)[0]
            if title:
                out.append((title, dom))
        if out:
            return out
    return []
