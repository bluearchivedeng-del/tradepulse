"""韩国产业通商资源部(MOTIE)月度《수출입동향》——韩国板块月内先行 20 品目归因。

次月 1–2 日发布上月数据,在 KCS 月度(T+6 周)到达前的窗口期为控制台 §九.1 ③ 提供
20 品目出口结构先行归因(只解析控制台消费的 kind='item' 20 品目行)。

端点:列表 https://www.motir.go.kr/kor/article/ATCL3f49a5a8c?pageIndex=N,
详情 /kor/article/ATCL3f49a5a8c/{id}/view(免令牌直连);标题按"수출입동향"预过滤。
"""
import re
import time
import urllib.parse

from . import db, net, parse

BOARD = "https://www.motir.go.kr/kor/article/ATCL3f49a5a8c"
_RETRIES = 3
_SLEEP = 0.8

_ITEMS = ["반도체", "디스플레이", "무선통신기기", "컴퓨터", "자동차",
          "자동차부품", "선박", "석유제품", "석유화학", "이차전지",
          "일반기계", "전기기기", "철강", "비철금속", "농수산식품",
          "화장품", "생활용품", "섬유", "가전", "바이오헬스"]


def _fetch(url):
    return net.fetch(url, headers={"Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"},
                     timeout=40, retries=_RETRIES, backoff=3)


def _text(html):
    return parse.strip_html(html, unescape=False)


def _sgn(v, neg=False):
    return -float(v) if neg else float(v)


def _parse_month(text):
    m = (re.search(r"‘(\d{2})\s*.\s*(\d{1,2})\s*월\s*수출", text)
         or re.search(r"(\d{2})\s*\.\s*(\d{1,2})\s*월\s*수출은", text))
    if not m:
        return None
    y, mo = 2000 + int(m.group(1)), int(m.group(2))
    return f"{y:04d}-{mo:02d}" if 1 <= mo <= 12 else None


def _parse_article(html):
    """→ (month, [('item', name, value_usd_m, yoy), ...], 解析输入文本) 或 (None, None, None)。"""
    text = _text(html)
    month = _parse_month(text)
    if not month:
        return None, None, None
    # 确认是月度进出口正稿(非一般新闻稿)
    if not re.search(r"수출은\s*전년\s*동월\s*대비\s*[\d\.]+\s*%\s*(?:증가|감소)한", text):
        return None, None, None
    i0 = text.find("증감률 (%) 】 반도체")
    seg = text[i0:i0 + 700] if i0 >= 0 else ""
    if not seg:
        return month, [], text
    vocab = sorted(_ITEMS, key=len, reverse=True)
    token_re = re.compile(
        "(" + "|".join(vocab) + r")"
        r"|([\d\,\.]+)\s*\(\s*(△?)\s*\+?\s*([\d\,\.]+)\s*\)")
    pending, got = [], []
    for m in token_re.finditer(seg):
        if m.group(1):
            pending.append(m.group(1))
        elif pending:
            name = pending.pop(0)
            got.append(("item", name,
                        float(m.group(2).replace(",", "")) * 100.0,
                        _sgn(m.group(4).replace(",", ""), m.group(3) == "△")))
    if len(got) < 14:
        print(f"[koreamotie] {month} 품목表配对不足({len(got)} 项),跳过商品表")
        return month, [], text
    return month, got, text


def _list_ids(page):
    html = _fetch(BOARD + "?" + urllib.parse.urlencode({"pageIndex": str(page)}))
    pairs = re.findall(
        r"/kor/article/ATCL3f49a5a8c/(\d+)/view[^>]*>\s*<i>([^<]*)</i>", html)
    return [(aid, t.strip()) for aid, t in pairs]


def run(conn, cfg, backfill=False):
    km = cfg.get("koreamotie") or {}
    start = km.get("start", "2019-01")
    results = {"months": 0, "rows": 0, "skipped": 0}
    known = {r[0] for r in conn.execute(
        "SELECT DISTINCT month FROM korea_motie WHERE kind='item'")}
    # 已留档月份:回填模式下已知月份缺原文时需重抓补档(text_archive 迟于结构化表上线)
    archived = {r[0] for r in conn.execute(
        "SELECT item_key FROM text_archive WHERE source='motie'")}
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
            month, rows, atext = _parse_article(html)
            if not month:
                results["skipped"] += 1
                continue
            if month in known and (not backfill or month in archived):
                continue
            if month < start:
                stop = True
                break
            # 公告原文留档先行:품목表配对不足的老稿结构化跳过,原文仍保
            # (tp-verify 复核与语义提取的依据,与解析输入同源文本)
            db.upsert_many(conn, "text_archive",
                           ["source", "item_key", "content", "url", "fetched_at"],
                           [("motie", month, atext[:20000], f"{BOARD}/{aid}/view",
                             time.strftime("%Y-%m-%d %H:%M"))])
            conn.commit()
            if not rows:
                continue
            n = db.upsert_many(conn, "korea_motie",
                               ["month", "kind", "name", "value_usd", "yoy"],
                               [(month, k, nm, v, y) for k, nm, v, y in rows])
            conn.commit()
            known.add(month)
            results["months"] += 1
            results["rows"] += n
            print(f"[koreamotie] {month} 解析 {len(rows)} 品目写入 {n} 行")
        page += 1
        net.polite_sleep(_SLEEP)
    print(f"[koreamotie] {'回填' if backfill else '增量'}完成:"
          f"{results['months']} 月 / {results['rows']} 行"
          f"(跳过非贸易稿 {results['skipped']})")
    return results
