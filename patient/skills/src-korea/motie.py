"""韩国产业通商资源部(MOTIE)月度《수출입동향》采集器（纯抓取与原文留档）。

次月 1–2 日发布上月数据，在 KCS 月度(T+6 周)到达前的窗口期为控制台 §八.1 ③ 提供
品目出口结构先行归因。本采集器在无模型密钥的 collector 容器内运行，仅抓取去脚本后的
完整原文写入 text_archive(source='motie')，后续由 tp-extract 统一缩减、LLM 提取并落库 korea_motie。
"""
import re
import time
import urllib.parse

from . import db, net, parse

BOARD = "https://www.motir.go.kr/kor/article/ATCL3f49a5a8c"
_RETRIES = 3
_SLEEP = 0.8


def _fetch(url):
    return net.fetch(url, headers={"Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"},
                     timeout=40, retries=_RETRIES, backoff=3)


def _parse_month(text):
    m = (re.search(r"[‘'’](\d{2})\s*\.\s*(\d{1,2})\s*월\s*수출", text)
         or re.search(r"(\d{2})\s*\.\s*(\d{1,2})\s*월\s*수출은", text)
         or re.search(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*수출입\s*동향", text))
    if not m:
        return None
    y = int(m.group(1))
    y = y + 2000 if y < 100 else y
    mo = int(m.group(2))
    return f"{y:04d}-{mo:02d}" if 1 <= mo <= 12 else None


def _identify_article(html, title=""):
    """校验为月度进出口动向正稿 → (month, 去脚本完整原文) 或 (None, None)。"""
    raw = parse.strip_scripts(html).strip()
    plain = parse.strip_html(raw, unescape=True)
    month = _parse_month(plain) or _parse_month(title)
    if not month:
        return None, None
    if not re.search(r"수출은\s*전년\s*동월\s*대비\s*[\d\.]+\s*%\s*(?:증가|감소)한", plain):
        return None, None
    return month, raw


def _list_ids(page):
    html = _fetch(BOARD + "?" + urllib.parse.urlencode({"pageIndex": str(page)}))
    pairs = re.findall(
        r"/kor/article/ATCL3f49a5a8c/(\d+)/view[^>]*>\s*<i>([^<]*)</i>", html)
    return [(aid, t.strip()) for aid, t in pairs]


def run(conn, cfg, backfill=False):
    db.ensure_schema(conn)
    km = (cfg or {}).get("koreamotie") or {}
    start = km.get("start", "2019-01")
    results = {"months": 0, "skipped": 0}
    known_items = {r[0] for r in conn.execute(
        "SELECT DISTINCT month FROM korea_motie WHERE kind='item'")}
    # 已留档月份:回填模式下已知月份缺原文时需重抓补档(text_archive 迟于结构化表上线)
    archived = {r[0] for r in conn.execute(
        "SELECT item_key FROM text_archive WHERE source='motie'")}
    known = known_items | archived
    page, stop = 1, False
    max_pages = 999999 if backfill else int(km.get("pages_per_increment", 3))
    while page <= max_pages and not stop:
        try:
            ids = _list_ids(page)
        except Exception as e:  # noqa: BLE001
            print(f"[koreamotie] 列表第 {page} 页失败: {e}")
            break
        if not ids:
            break
        for aid, ttl in ids:
            if "수출입동향" not in ttl.replace(" ", ""):
                results["skipped"] += 1
                continue
            try:
                html = _fetch(f"{BOARD}/{aid}/view")
            except Exception as e:  # noqa: BLE001
                print(f"[koreamotie] 文章 {aid} 拉取失败: {str(e)[:60]}")
                continue
            net.polite_sleep(_SLEEP)
            month, raw = _identify_article(html, ttl)
            if not month:
                results["skipped"] += 1
                continue
            if month in known and (not backfill or month in archived):
                continue
            if month < start:
                stop = True
                break
            now = time.strftime("%Y-%m-%d %H:%M")
            db.upsert_many(
                conn, "text_archive",
                ["source", "item_key", "content", "url", "fetched_at", "title", "raw_content"],
                [("motie", month, raw, f"{BOARD}/{aid}/view", now, ttl, raw)])
            conn.commit()
            known.add(month)
            archived.add(month)
            results["months"] += 1
            print(f"[koreamotie] {month} 归档原文({len(raw)} 字符, 待 tp-extract 提取)")
        page += 1
        net.polite_sleep(_SLEEP)
    print(f"[koreamotie] {'回填' if backfill else '增量'}完成: "
          f"归档 {results['months']} 期原文(跳过非贸易稿 {results['skipped']})")
    return results
