"""事件哨兵:Google News RSS 关键词守望(PLAN-grain-gaps ⑮,免 key)。

定位:跨层基础设施(扳机列)——出口禁令/关税**先于流量变化**,是三轨告警
政策轨的事件流(报告日历与 GDACS 灾害节已先后退役,事件面现仅本源)。
用户工作流(2026-10-29):PSD 定方向 → 事件扳机定时机 → 股票端执行。

通道:news.google.com/rss/search 免 key 可编程;查询词内嵌 when:30d 时间窗
(默认窗会把数月前旧闻混进来,实测)。去噪三道闸:
1) 域名白名单(config newswatch.whitelist;路透/AP 等通讯社+粮食贸易专业媒体,
   Google News 长尾源(如地方语种站)一律拦下);
2) 时间窗(when:30d,config days 可调);
3) 去重(eventid=sha1(link),Google 链接按报道聚类唯一)。

网络判例(2026-10-29):本机需走代理——`https_proxy=http://127.0.0.1:7897
python3 main.py collect`,urllib 自动识别零代码改动(海外机房可直连)。
表 news_event 按 config days 之外再加 60 天缓冲后清理(哨兵不是档案库)。
"""
import hashlib
import json
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date as _date, timedelta as _td
from email.utils import parsedate_to_datetime

from . import db

RSS_URL = ("https://news.google.com/rss/search?"
           "q={q}&hl=en&gl=US&ceid=US:en")
_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) trade-pulse/0.1"}

# 标题中文化(2026-10-30 用户需求,自动化无 AI):主通道=Google clients5
# 公开端点(Chrome 扩展同款,免 key;gtx 端点 2026-10-30 实测对代理 IP 429);
# 备胎=MyMemory(免 key,匿名每日限字数)。失败留空,展示回退英文原文。
TR_PRIMARY = ("https://clients5.google.com/translate_a/t?client=dict-chrome-ex"
              "&sl=en&tl=zh-CN&q={q}")
TR_FALLBACK = "https://api.mymemory.translated.net/get?langpair=en|zh-CN&q={q}"


def _translate(text):
    import urllib.parse
    for url, parse in (
            (TR_PRIMARY, lambda d: d[0] if isinstance(d, list) and d else None),
            (TR_FALLBACK, lambda d: (d.get("responseData") or {}).get(
                "translatedText"))):
        try:
            req = urllib.request.Request(
                url.format(q=urllib.parse.quote(text)), headers=_HEADERS)
            out = json.loads(urllib.request.urlopen(req, timeout=20).read())
            cn = parse(out)
            if cn and not str(cn).upper().startswith(
                    ("MYMEMORY WARNING", "INVALID", "QUERY LENGTH")):
                return str(cn).strip()
        except Exception:  # noqa: BLE001 翻译失败不影响采集
            continue
    return None


def _fetch_items(query, timeout=40):
    url = RSS_URL.format(q=urllib.parse.quote(query))
    req = urllib.request.Request(url, headers=_HEADERS)
    body = urllib.request.urlopen(req, timeout=timeout).read()
    out = []
    for it in ET.fromstring(body).findall(".//item"):
        src = it.find("source")
        try:
            pub = parsedate_to_datetime(
                it.findtext("pubDate") or "").strftime("%Y-%m-%dT%H:%M")
        except Exception:  # noqa: BLE001 日期解析失败按无日期丢弃
            continue
        # source url 判例(2026-11-11):Google News 对多数源给裸域(reuters.com),
        # 对部分源给完整 URL(https://theedgemalaysia.com)——整串入 domain 会使
        # 白名单的 ==/endswith 匹配恒假,该源新闻全拦(palm-oil 组 0 命中根因);
        # 统一剥协议与路径取裸 host
        _u = (src.get("url") or "").strip().lower() if src is not None else ""
        _u = _u.replace("https://", "").replace("http://", "").split("/")[0]
        out.append({
            "title": (it.findtext("title") or "").strip(),
            "link": (it.findtext("link") or "").strip(),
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
    # 轻量迁移:旧库无 title_cn 列时补上(2026-10-30)
    try:
        conn.execute("ALTER TABLE news_event ADD COLUMN title_cn TEXT")
    except Exception:  # noqa: BLE001 列已存在
        pass
    _done = {r[0] for r in conn.execute(
        "SELECT eventid FROM news_event WHERE title_cn IS NOT NULL")}
    results = {}
    for e in nw.get("queries", []):
        try:
            items = _fetch_items(e["q"])
        except Exception as err:  # noqa: BLE001 单查询失败不拖垮其余
            print(f"[newswatch] {e['id']} 拉取失败,跳过: {err}")
            continue
        rows, skipped = [], 0
        for it in items:
            # 时间窗在代码内过滤:Google 的 when: 算子与引号/OR 组合会零结果
            # (2026-10-30 实测),且默认搜索会混入多月前旧闻
            if it["published"][:10] < win_since:
                skipped += 1
                continue
            # 标题必须含本组品种词:查询词按 OR 展开后会混入"柴油出口禁令"
            # 这类同词干异品种命中(2026-10-30 判例)
            require = [w.lower() for w in e.get("require", []) if w]
            if require and not any(
                    w in it["title"].lower() for w in require):
                skipped += 1
                continue
            if whitelist and not any(
                    it["domain"] == d or it["domain"].endswith("." + d)
                    for d in whitelist):
                skipped += 1
                continue
            eid = hashlib.sha1(it["link"].encode()).hexdigest()[:20]
            if eid in _done:
                cn = conn.execute(
                    "SELECT title_cn FROM news_event WHERE eventid=?",
                    (eid,)).fetchone()[0]
            else:
                cn = _translate(it["title"])
                time.sleep(0.8)
            rows.append((eid, it["published"], it["title"], cn, it["publisher"],
                         it["domain"], it["link"], e["id"], e.get("label", e["id"]),
                         _date.today().isoformat()))
        n = db.upsert_many(
            conn, "news_event",
            ["eventid", "published", "title", "title_cn", "publisher",
             "domain", "link", "group_id", "group_label", "fetched_on"],
            rows)
        conn.commit()
        results[e["id"]] = len(rows)
        print(f"[newswatch] {e['label']} 命中 {len(rows)} 条"
              f"(白名单拦 {skipped}/{len(items)})")
        time.sleep(1.5)
    # 清理:哨兵只留滚动窗口,不是长期档案(归档职责不在本表)
    conn.execute("DELETE FROM news_event WHERE published < ?", (keep_since,))
    conn.commit()
    return results
