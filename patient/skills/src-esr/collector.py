"""USDA FAS 周度出口销售采集器(ESR,签约未装船——采购链的真正起点)。

2026-11-04 外部 AI 评审 1.0 因子,用户裁决落地(附录 B ESRQS 停采项的复活)。
签约(Net Sales)领先实际装船(FGIS 检验)4-8 周;政治大单/关税豁免突击采购/
Unknown Destinations(未注明目的地,常为中国隐蔽买盘)第一时间全部现形于此,
CBOT 也在签约周完成定价——§六"签约 vs 检验"对照的签约腿。

端点(官方 FAS Open Data API,api.data.gov 体系):
  GET https://api.fas.usda.gov/api/esr/exports/commodityCode/{cc}/
      countryCode/{pc}/marketYear/{my}?api_key={key}
  免注册默认 DEMO_KEY(公共测试 key,标称 30 次/小时,实测更宽;超限 429
  自适应退避);要更稳可在 config 换个人免费 key(api.data.gov 注册)。
  Gemini 给的 apps.fas.usda.gov/export-sales/h*.htm 静态页路径已实测全部
  404(编造);ESRQS 前端内部 API(/esrqs/api/reports/GetCsvFile)可用但
  需页面内匿名 OAuth token(铸造流程不可编程复现)——官方 keyed API 是
  唯一可编程正路(2026-11-04 browser-to-curl 攻坚记档,附录 C)。

口径:按营销年返回全周记录(营销年标签=结束年:大豆/玉米 9 月起、
小麦 6 月起);字段周吨:weeklyExports(当周装船,FAS 口径)、
grossNewSales/currentMYNetSales(当周毛/净签约,负值=洗船)、
outstandingSales(本作物年未装船在手)、accumulatedExports(累计装船)、
nextMYNetSales/nextMYOutstandingSales(新季预售——春夏淡季观察中国
是否提前买新季美豆的窗口)。countryCode:5700=中国,9990=未知目的地。
营销年边界周(9 月初)常见旧作年收官净负值=洗单/结转新作,非异常。
"""
import html as html_lib
import json
import re
import time
import urllib.error
import urllib.request
from datetime import date

html = html_lib

from . import db

API = ("https://api.fas.usda.gov/api/esr/exports/commodityCode/{cc}/"
       "countryCode/{pc}/marketYear/{my}?api_key={key}")
_HEADERS = {"User-Agent": "trade-pulse/0.1 (personal research)"}
_COLS = ["commodity_code", "country_code", "week_end", "market_year",
         "gross_new", "net_sales", "weekly_exports", "outstanding",
         "accum_exports", "nextmy_net", "nextmy_outstanding"]


def _resolve_key(cfg_key):
    """key 优先级:.env 的 FAS_API_KEY(个人 key,git 隔离)→ config api_key
    → DEMO_KEY。个人 key 限速宽(api.data.gov 标准),DEMO_KEY 仅约 20-30
    次/时,深度回填必须用个人 key。返回 (key, 来源说明) 供日志打印。"""
    env = db.REPO_ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("FAS_API_KEY=") and line.strip().endswith("=") is False:
                k = line.split("=", 1)[1].strip()
                if k:
                    return k, ".env 个人 key"
    if cfg_key and cfg_key != "DEMO_KEY":
        return cfg_key, "config api_key"
    return "DEMO_KEY", "DEMO_KEY(公共测试 key)"


def _fetch(cc, pc, my, key, retries=4):
    url = API.format(cc=cc, pc=pc, my=my, key=key)
    last = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:  # noqa: BLE001
            last = e
            if e.code == 429 and attempt < retries:  # 限速:等满窗口再试
                time.sleep(60 * attempt)  # DEMO_KEY 小时窗,递增等满
                continue
            if e.code == 404:  # 未到来的营销年,静默跳过
                return []
            raise
        except Exception as e:  # noqa: BLE001 瞬断退避
            last = e
            if attempt < retries:
                time.sleep(attempt * 3)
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
                # 断点续跑(仅回填模式):该(品种×目的×作物年)已入库 ≥8 周
                # 则跳过,429 中断后重跑不浪费配额。日常 collect 必须无条件
                # 重拉:API 按营销年整年返回,一次请求即含新发布周——
                # 2026-11-06 判例:≥8 跳过误伤日常增量,esr_weekly 曾停在
                # 10-22 两个发布日(上游已有 10-29 周而库内不进)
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


# ---------------------------------------------------------------------------
# 日度大单公告(2026-11-05 用户裁决接入本体通道;此前哨兵组仅为新闻回声):
# FAS 规则——单日对单一目的地 ≥10 万吨销售须 24h 内上报,官网次日公告;
# 取消/洗船不走日度公告(仍看 esr_weekly 周四净签约)。
# 端点(browser-to-curl 攻坚,附录 C 判例):官网 www.fas.usda.gov 裸 curl
# 403(Akamai 指纹墙),但完整浏览器头(UA+Accept+Accept-Language 三件套,
# 无 cookie 无挑战)即可 200=合法 B 类请求;列表页服务端渲染:
#   https://www.fas.usda.gov/newsroom/search?news[0]=news_type:10106&page=N
# 12 条/页(time datetime=ISO+slug+标题);正文在逐条页 meta description
# (免渲染):https://www.fas.usda.gov/newsroom/{slug}
# 解析:"136,000 MT of soybeans for delivery to China during MY 2026/2027"。
# ---------------------------------------------------------------------------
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
    # "soybeans received in the reporting period" → "soybeans"(期权合同
    # 报告期接收豆变体,2026-10-30 判例)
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
    html = _http(url)
    out = []
    for m in re.finditer(
            r'<a href="/newsroom/(export-sales-[a-z0-9-]+)"[^>]*>\s*'
            r'<h3[^>]*>\s*(.*?)\s*</h3>', html, re.S):
        slug, title = m.group(1), re.sub(r"\s+", " ", m.group(2))
        out.append((slug, title))
    # 时间在链接之前:time datetime 与其后最近链接配对
    d = {m.group(2): m.group(1) for m in re.finditer(
        r'<time[^>]*datetime="(\d{4}-\d{2}-\d{2})[^"]*"[^>]*>.{0,400}?'
        r'<a href="/newsroom/(export-sales-[a-z0-9-]+)"', html, re.S)}
    return [(slug, d.get(slug), title) for slug, title in out], len(out)


def run_daily(conn, cfg, backfill=False):
    """日度大单公告 → esr_daily。增量:整页已知即止;回填多翻页。"""
    max_pages = (cfg.get("exportsales", {}).get("daily_pages_backfill", 34)
                 if backfill else 3)
    known = {r[0] for r in conn.execute("SELECT DISTINCT slug FROM esr_daily")}
    total_new = 0
    for page in range(max_pages):
        cards, n = _listing_page(page)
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
            # 解析优先级(2026-11-05 判例:正文 <p>Private exporters…</p>
            # +<ul><li> 一活动一 li=最干净;meta description 长公告被站点
            # 截断仅作单活动短公告回退;li 内 "Of the total…" 营销年拆分
            # 不含 "of X for delivery to" 结构,自然跳过)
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
                texts = [json.loads(f'"{dm.group(1)}"')] if dm else []
            # 日期以条页自身为准(列表 time 配对有跨卡偏差判例)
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
