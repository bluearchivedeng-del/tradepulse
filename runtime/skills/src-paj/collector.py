"""日本石油连盟(PAJ)石連週報——亚洲周度原油库存/炼厂开工锚(第 20 个采集器 tp.paj)。

免费公开通道(与浏览器人工路径完全一致,非反爬绕过):
  GET  /jp/guidelines            取 Rails authenticity_token + 会话 cookie(Shift-JIS)
  POST /jp/accept_guidelines     accept_terms=1(免费公开统计「利用上の注意」同意步骤)
  GET  /jp/pub/index?locale=jp   最近 3 周周报列表(htmls/{YYYYMMDD}_jp_n2.html=全国口径)
  GET  htmls/{YYYYMMDD}_jp_n2.html 周表本体(YYYYMMDD=対象週周末)

采集字段(全部全国口径):
  CRUDE_STOCK_KL    原油週末在庫(kl,不含洋上在庫)  ——美国之外唯一高频官方原油库存锚
  CRUDE_RUNS_KL     週間原油処理量(kl)
  REFINERY_UTIL_PCT 原油常圧蒸留装置実稼働率(%)
  SEMI_STOCK_KL     半製品+装置原料週末在庫計(kl)
成品油库存自 2026 年起源方暂停推估(页内 n.a.),不采集不报错;免费区仅回看最近 3 周,
更早历史需付费,增量每周覆盖写入吸收「r=今週修正」标记的回溯修订。
"""
import http.cookiejar
import re
import time
import urllib.parse
import urllib.request
from datetime import date

from . import db, net

BASE = "https://stats.paj.gr.jp"
_SLEEP = 1.0
_TIMEOUT = 60
_COLS = ("series_id", "week_end", "value", "unit", "fetched_at")
_NUM_RE = re.compile(r"^[\d,]+(?:\.\d+)?$")
_PCT_RE = re.compile(r"^([\d.]+)%$")
# 対象週形如「2026年12月13日〜12月19日」:末段常省略同年份
_WEEK_RE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*〜\s*(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日")


def _session():
    """新建会话:cookiejar + 免费公开同意流程,返回已过闸的 opener。"""
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar),
        urllib.request.ProxyHandler({}))            # 直连(勿代理)
    op.addheaders = [("User-Agent", net.BROWSER_UA)]

    def _get(path):
        with op.open(f"{BASE}{path}", timeout=_TIMEOUT) as resp:
            return resp.read()

    html = _get("/jp/guidelines").decode("shift_jis", "replace")
    m = re.search(r'name="authenticity_token"\s+value="([^"]+)"', html)
    if not m:
        raise RuntimeError("PAJ 同意页缺 authenticity_token(疑改版,拒盲提交)")
    data = urllib.parse.urlencode({"authenticity_token": m.group(1),
                                   "accept_terms": "1", "commit": "同意する"}).encode()
    req = urllib.request.Request(f"{BASE}/jp/accept_guidelines", data=data, method="POST")
    with op.open(req, timeout=_TIMEOUT) as resp:
        resp.read()
    return op, _get


def _html(op, path):
    """GET 页面 → Shift-JIS 解码的原始 HTML(href 提取用;勿在去标签文本上找链接)。"""
    with op.open(f"{BASE}{path}", timeout=_TIMEOUT) as resp:
        return resp.read().decode("shift_jis", "replace")


def _text(op, path):
    """GET 页面并转 Shift-JIS 纯文本行(标签→|,折叠空白)。"""
    text = _html(op, path)
    text = re.sub(r"<[^>]+>", "|", text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return [l.strip(" |") for l in text.splitlines() if l.strip(" |")]


def _num(s):
    s = (s or "").strip()
    return float(s.replace(",", "")) if _NUM_RE.match(s) else None


def _pct(s):
    m = _PCT_RE.match((s or "").strip())
    return float(m.group(1)) if m else None


def parse_week(lines):
    """周表纯文本行 → (week_end, {series: value});対象週取区间末日,数值行按标签定位。"""
    wk = None
    for l in lines:
        m = _WEEK_RE.search(l)
        if m:
            y1, m1 = int(m.group(1)), int(m.group(2))
            m2, d2 = int(m.group(5)), int(m.group(6))
            # 末段省略年份时:同月或后月沿用起始年,若出现 12月→1月跨年则自动 +1 年防倒退
            y2 = int(m.group(4)) if m.group(4) else (y1 + 1 if m2 < m1 else y1)
            wk = f"{y2:04d}-{m2:02d}-{d2:02d}"
            break
    if not wk:
        return None, {}
    out = {}

    def _after(label, parser, count=3):
        """标签行后第 count 个可解析值(跳过对前周差/注记行);今周值=首个。"""
        try:
            i = lines.index(label)
        except ValueError:
            return None
        for l in lines[i + 1:i + 12]:
            v = parser(l)
            if v is not None:
                return v
        return None

    out["CRUDE_RUNS_KL"] = _after("週間原油処理量（kl）", _num)
    out["REFINERY_UTIL_PCT"] = _after("実稼働率（対週間）", _pct)
    # §3 原油・半製品・装置原料週末在庫量:先定位小节标题,再在其后找「原油」/「計」行
    try:
        sec = next(i for i, l in enumerate(lines) if l.startswith("3.原油・半製品"))
    except StopIteration:
        sec = len(lines)
    for i in range(sec, min(sec + 60, len(lines))):
        if lines[i] == "原油" and "CRUDE_STOCK_KL" not in out:
            for l in lines[i + 1:i + 4]:
                v = _num(l)
                if v is not None:
                    out["CRUDE_STOCK_KL"] = v
                    break
        if lines[i] == "計" and "SEMI_STOCK_KL" not in out:
            for l in lines[i + 1:i + 4]:
                v = _num(l)
                if v is not None:
                    out["SEMI_STOCK_KL"] = v
                    break
    return wk, {k: v for k, v in out.items() if v is not None}


def run(conn, cfg):
    op, _ = _session()
    hrefs = re.findall(r'href="(\./[^"<>]+)"', _html(op, "/jp/pub/index?locale=jp"))
    weeks = []
    for h in hrefs:
        m = re.search(r"htmls/(\d{8})_jp_n2\.html", h)
        if m and m.group(1) not in weeks:
            weeks.append(m.group(1))
    # 当前周(current_jp_n2.html)不在归档命名里,一并采
    pages = ["/jp/pub/current_jp_n2.html"] + [f"/jp/pub/htmls/{w}_jp_n2.html" for w in weeks]
    fetched_at = time.strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    for i, path in enumerate(pages):
        if i:
            time.sleep(_SLEEP)
        wk, series = parse_week(_text(op, path))
        if not wk or not series:
            print(f"[paj] {path} 解析得 0 个序列(成品油停推估属预期),跳过")
            continue
        rows = [(sid, wk, v, {"CRUDE_STOCK_KL": "KL", "CRUDE_RUNS_KL": "KL",
                              "REFINERY_UTIL_PCT": "PCT", "SEMI_STOCK_KL": "KL"}[sid],
                 fetched_at) for sid, v in series.items()]
        n += db.upsert_many(conn, "paj_weekly", _COLS, rows)
        conn.commit()
        print(f"[paj] 周报 {wk} 写入 {len(rows)} 个序列"
              f"(原油库存 {series.get('CRUDE_STOCK_KL', '—')} kl)")
    if n == 0:
        raise RuntimeError("PAJ 本轮 0 行写入(疑改版或同意流程失效,请人工核对免费公开页)")
    print(f"[paj] 共写入 {n} 行(無料公開最近 {len(pages)} 周;单位 kl/%;原油库存不含洋上在庫)")
    return n
