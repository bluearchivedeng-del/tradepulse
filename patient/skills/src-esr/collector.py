"""USDA FAS 出口销售采集器（ESR 周度签约 API 与 newsroom 日度大单公告）。

端点：
  GET https://api.fas.usda.gov/api/esr/exports/commodityCode/{cc}/
      countryCode/{pc}/marketYear/{my}
  鉴权通过 X-Api-Key 请求头传递（避免密钥进入 URL 与日志）。
按营销年（结束年标签）返回周度毛/净签约（负值为洗船）、装船、在手未装与新季预售；
countryCode 5700 为中国，9990 为未知目的地。
"""
import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import date

from . import db

API = ("https://api.fas.usda.gov/api/esr/exports/commodityCode/{cc}/"
       "countryCode/{pc}/marketYear/{my}")
_HEADERS = {"User-Agent": "trade-pulse/0.1 (personal research)"}
_COLS = ["commodity_code", "country_code", "week_end", "market_year",
         "gross_new", "net_sales", "weekly_exports", "outstanding",
         "accum_exports", "nextmy_net", "nextmy_outstanding"]


def _resolve_key(cfg_key):
    """按环境变量 FAS_API_KEY → .env FAS_API_KEY → config api_key → DEMO_KEY 顺序解析 API Key。"""
    env_k = (os.environ.get("FAS_API_KEY") or "").strip()
    if env_k:
        return env_k, "环境变量个人 key"
    env = db.REPO_ROOT / ".env"
    if env.exists():
        try:
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith("FAS_API_KEY="):
                    k = line.split("=", 1)[1].strip()
                    if k:
                        return k, ".env 个人 key"
        except OSError:
            pass
    if cfg_key and cfg_key != "DEMO_KEY":
        return cfg_key, "config api_key"
    return "DEMO_KEY", "DEMO_KEY(公共测试 key)"


def _redact_key(msg, key):
    if key and key != "DEMO_KEY" and key in msg:
        return msg.replace(key, "[REDACTED]")
    return msg


def _fetch(cc, pc, my, key, retries=4):
    url = API.format(cc=cc, pc=pc, my=my)
    headers = {**_HEADERS, "X-Api-Key": key}
    last = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:  # noqa: BLE001
            last = e
            if e.code == 429 and attempt < retries:  # 限速:等满窗口再试
                time.sleep(60 * attempt)  # DEMO_KEY 小时窗,递增等满
                continue
            if e.code == 404:  # 未到来的营销年,静默跳过
                return []
            raise RuntimeError(_redact_key(f"HTTP Error {e.code}: {e.reason}", key)) from None
        except Exception as e:  # noqa: BLE001 瞬断退避
            last = RuntimeError(_redact_key(f"{type(e).__name__}: {e}", key))
            if attempt < retries:
                time.sleep(attempt * 3)
    if isinstance(last, urllib.error.HTTPError):
        raise RuntimeError(_redact_key(f"HTTP Error {last.code}: {last.reason}", key)) from None
    raise last


def _rows(cc, pc, my, payload):
    out = []
    for r in payload:
        w = (r.get("weekEndingDate") or "")[:10]
        if not w:
            continue
        out.append((cc, pc, w, my,
                    r.get("grossNewSales"), r.get("currentMYNetSales"),
                    r.get("weeklyExports"), r.get("outstandingSales"),
                    r.get("accumulatedExports"), r.get("nextMYNetSales"),
                    r.get("nextMYOutstandingSales")))
    return out


def run(conn, cfg, backfill=False):
    es = cfg.get("exportsales") or {}
    key, key_src = _resolve_key(es.get("api_key"))
    start = int(es.get("start_year", 2019))
    recent = int(es.get("recent_years", 2))
    # 营销年标签=结束年,跨年领先当前日历年最多 1(小麦 6 月起/谷物 9 月起)
    top = date.today().year + 1
    years = sorted(range(start, top + 1), reverse=True)
    if not backfill:  # 日常 collect 只刷最近 N 个作物年(限速友好)
        years = years[:recent]
    n_all = 0
    for my in years:
        for com in es.get("commodities", []):
            for ctry in es.get("countries", []):
                # 回填模式按作物年断点续跑；日常增量无条件刷新最近作物年
                if backfill:
                    done = conn.execute(
                        "SELECT COUNT(*) FROM esr_weekly WHERE commodity_code=? "
                        "AND country_code=? AND market_year=?",
                        (com["code"], ctry["code"], my)).fetchone()[0]
                    if done >= 8:
                        continue
                payload = _fetch(com["code"], ctry["code"], my, key)
                rows = _rows(com["code"], ctry["code"], my, payload)
                if rows:
                    n = db.upsert_many(conn, "esr_weekly", _COLS, rows)
                    conn.commit()
                    n_all += n
                time.sleep(2)
    print(f"[exportsales] 写入 {n_all} 行(作物年 {years[-1]}~{years[0]},"
          f"key={key_src})")
    return n_all


# FAS 日度大单公告（单日对单一目的地 ≥10 万吨，次日发布于 newsroom）
_NEWSROOM = ("https://www.fas.usda.gov/newsroom/search"
             "?news%5B0%5D=news_type%3A10106")
_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101"
                  " Firefox/128.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.8",
}
_DAILY_COLS = ["slug", "published", "commodity", "tons", "dest",
               "market_year", "title", "raw"]
# 宽容活动解析:吨数+品种+目的地(+可选营销年);"during MY 2026/2027" 也
# 有 "for MY 2024/2025" 等变体;目的地到逗号/句号/and 边界
_ACT = re.compile(
    r"([\d,]+)\s*(?:metric tons|MT)\s+of\s+([A-Za-z][a-z ]*?)\s+"
    r"for delivery to\s+([^,;]+?)"
    r"(?:\s+during\s+(?:MY\s+|the\s+)?(\d{4}/\d{2,4})"
    r"(?:\s+marketing\s+year)?)?"
    r"(?=,|\.|;|$|\s+and\s+[\d,])")

def _clean_commodity(c):
    return re.sub(r"\s+(received|reported)\b.*$", "", c).strip()


def _http(url, retries=3):
    for a in range(retries):
        try:
            req = urllib.request.Request(url, headers=_BROWSER_HEADERS)
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            if a == retries - 1:
                raise
            time.sleep(1.5 * (a + 1))
    return ""


def _listing_page(page):
    url = _NEWSROOM + (f"&page={page}" if page > 0 else "")
    page_html = _http(url)
    out = []
    for m in re.finditer(
            r'<a href="/newsroom/(export-sales-[a-z0-9-]+)"[^>]*>\s*'
            r'<h3[^>]*>\s*(.*?)\s*</h3>', page_html, re.S):
        slug, title = m.group(1), re.sub(r"\s+", " ", m.group(2))
        out.append((slug, title))
    # 时间在链接之前:time datetime 与其后最近链接配对
    d = {m.group(2): m.group(1) for m in re.finditer(
        r'<time[^>]*datetime="(\d{4}-\d{2}-\d{2})[^"]*"[^>]*>.{0,400}?'
        r'<a href="/newsroom/(export-sales-[a-z0-9-]+)"', page_html, re.S)}
    return [(slug, d.get(slug), title) for slug, title in out]


def run_daily(conn, cfg, backfill=False):
    """日度大单公告 → esr_daily。增量:整页已知即止;回填多翻页。"""
    max_pages = (cfg.get("exportsales", {}).get("daily_pages_backfill", 34)
                 if backfill else 3)
    known = {r[0] for r in conn.execute("SELECT DISTINCT slug FROM esr_daily")}
    total_new = 0
    for page in range(max_pages):
        cards = _listing_page(page)
        if not cards:
            break
        if not backfill and known.issuperset(
                slug for slug, _, _ in cards):
            break  # 增量模式:整页已知即止;回填模式继续深翻
        for slug, published, title in cards:
            if slug in known:
                continue
            try:
                item = _http(f"https://www.fas.usda.gov/newsroom/{slug}")
            except Exception:  # noqa: BLE001
                continue
            # 优先解析正文 <ul><li> 活动列表，缺失时回退 meta description
            ul = re.search(
                r"Private exporters reported[^<]*</p>\s*<ul>(.*?)</ul>",
                item, re.S)
            texts = ([re.sub(r"\s+", " ", html.unescape(
                        re.sub(r"<[^>]+>", " ", li))).strip(" .")
                      for li in re.split(r"<li>", ul.group(1))[1:]
                      if li.strip()] if ul else None)
            if not texts:
                dm = re.search(
                    r'(?:name="description"|property="og:description")'
                    r'[^>]+content="([^"]{20,900})"', item)
                texts = [html.unescape(dm.group(1))] if dm else []
            # 优先取详情页自身发布日期
            ipm = (re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})', item)
                   or re.search(r'<time[^>]*datetime="(\d{4}-\d{2}-\d{2})', item))
            if ipm:
                published = ipm.group(1)
            elif not published:
                pm = re.search(r'(\d{4}-\d{2}-\d{2})', item)
                published = pm.group(1) if pm else date.today().isoformat()
            rows = []
            for t in texts:
                am = _ACT.search(t)
                if not am:
                    continue
                tons = int(am.group(1).replace(",", ""))
                dest = re.sub(r"\s*-\s*[\d,].*$", "", am.group(3)).strip(" .,")
                rows.append((slug, published,
                             _clean_commodity(am.group(2)),
                             tons, dest,
                             am.group(4), title, t[:600]))
            if rows:
                db.upsert_many(conn, "esr_daily", _DAILY_COLS, rows)
                total_new += len(rows)
            known.add(slug)
            time.sleep(0.6)  # 官网礼貌节奏
        conn.commit()
    latest = conn.execute("SELECT MAX(published), COUNT(*) FROM esr_daily"
                          ).fetchone()
    print(f"[esr_daily] 新增 {total_new} 行活动;库内 {latest[1]} 行,"
          f"最新公告日 {latest[0]}")
