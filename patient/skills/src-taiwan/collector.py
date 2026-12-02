"""台湾财政部(MOF)月度贸易统计——实体层·芯片/AI 供应链先行读数。

从英文枢纽页 https://www.mof.gov.tw/eng/singlehtml/259?cntId=57876 索引月页，
抓取 Table 2 (Exports and Imports by Major Country) ODS 表格解析总出口/进口、
对陆/对美金额、顺差与同比，写入 partner_monthly (country='TW')；枢纽页尚未挂链
时按民国期号直探 service.mof.gov.tw 静态 ODS 兜底。增量尾自动运行繁体 Google
News RSS 交叉验证写入 tw_verify。
"""
import json
import re
import time
from datetime import date as _date, timedelta as _td

from . import db, net, news_verify, parse

_HUB = "https://www.mof.gov.tw/eng/singlehtml/259?cntId=57876"
_SLEEP = 0.5
_MONTH = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "June": 6,
          "July": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}
_MONTH_FIX = {"sept": 9, "sep": 9, "jan": 1, "feb": 2, "mar": 3, "apr": 4,
              "may": 5, "jun": 6, "june": 6, "july": 7, "aug": 8,
              "oct": 10, "nov": 11, "dec": 12}
_shift = parse.shift_ym


def _http(url, binary=False, retries=3, cfg=None):
    proxy = ((cfg or {}).get("taiwan") or {}).get("proxy") or None
    try:
        return net.fetch(url, binary=binary, retries=retries, backoff=2,
                         timeout=60, proxy=proxy)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"MOF 请求失败 {url}: {e}") from None


def _normalize_url(dl):
    """站内相对路径补主机名，service 域 http 统一升 https（规避 80 口 502）。"""
    if dl.startswith("/"):
        dl = "https://www.mof.gov.tw" + dl
    return dl.replace("http://service.mof.gov.tw/",
                      "https://service.mof.gov.tw/", 1)


def _roc_period(date_m):
    """YYYY-MM → MOF 民国期号(民国年×100+月: 2026-10 → 11510)。"""
    return (int(date_m[:4]) - 1911) * 100 + int(date_m[5:7])


def _hub_months(html):
    """枢纽页 → [(YYYY-MM, 当月页相对 URL)]。"""
    out = []
    for tb in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S):
        head = parse.strip_html(tb, unescape=False)[:8]
        m = re.match(r"CY (\d{4})", head)
        if not m:
            continue
        year = m.group(1)
        for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tb, re.S):
            lm = re.search(r'href="(/eng/singlehtml/259\?cntId=[^"]+)"', cell)
            tm = re.match(
                r"(Jan|Feb|Mar|Apr|May|June|July|Aug|Sep|Oct|Nov|Dec)",
                re.sub(r"<[^>]+>", "", cell).replace("&nbsp;", "").strip())
            if lm and tm:
                out.append((f"{year}-{_MONTH[tm.group(1)]:02d}", lm.group(1)))
    return out


def _parse_table2(zbytes):
    """ODS Table 2 → (date, totals, mainland, usa); 只取当月首个块。"""
    rows = parse.ods_rows(zbytes)
    date_m = None
    got = {}

    def grab(row):
        return tuple(parse.parse_num(row[i]) if len(row) > i else None
                     for i in (1, 3, 5, 7))

    for row in rows:
        lab = str(row[0]).strip() if row else ""
        if date_m is None and (m := re.match(
                r"(Jan|Feb|Mar|Apr|May|June|July|Aug|Sep|Oct|Nov|Dec)"
                r"[a-z]*\.? (\d{4})", lab)):
            date_m = f"{m.group(2)}-{_MONTH[m.group(1)]:02d}"
        for target, key in (("Total", "total"), ("Mainland China", "chn"),
                            ("U.S.A.", "us")):
            if lab == target and key not in got:
                got[key] = grab(row)
    return date_m, got.get("total"), got.get("chn"), got.get("us")


def _date_from_title(html):
    """月页标题('Sept. 2026-Ministry of Finance…')→ YYYY-MM。"""
    t = re.search(r"<title>([^<]*)</title>", html)
    if not t:
        return None
    m = re.search(r"([A-Za-z]+)\.?\s+(\d{4})", t.group(1))
    if not m:
        return None
    mon = _MONTH_FIX.get(m.group(1).lower())
    return f"{m.group(2)}-{mon:02d}" if mon else None


def _month_page(url, cfg):
    html = _http("https://www.mof.gov.tw" + url, cfg=cfg)
    date_m = _date_from_title(html)
    row = next((tr for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S)
                if "Table 2" in tr and "Major Country" in tr), None)
    if row is None:
        return None
    hrefs = [h for h in re.findall(r'href="([^"]+)"', row)
             if re.search(r"(\.ods$|/eng/download/pub\d+$)", h)]
    hrefs.sort(key=lambda u: 0 if u.endswith(".ods") else 1)
    for dl in hrefs:
        try:
            data = _http(_normalize_url(dl), binary=True, cfg=cfg)
            if data[:2] != b"PK":
                continue
            res = _parse_table2(data)
            return (date_m, res[1], res[2], res[3]) if res[1] else None
        except Exception:  # noqa: BLE001
            continue
        finally:
            time.sleep(_SLEEP)
    return None


def _write_month(conn, date_m, tot, chn, us):
    """一个月的 Table 2 读数 → partner_monthly。"""
    if not tot and not chn:
        return 0
    extra = {"unit": "USD_M", "src": "MOF Table2"}
    if us:
        extra["exp_to_us"], extra["imp_from_us"] = us[0], us[1]
    if tot:
        extra["balance"], extra["yoy_exp"] = tot[2], tot[3]
    if chn:
        extra["chn_balance"], extra["chn_yoy_exp"] = chn[2], chn[3]
    db.upsert_many(
        conn, "partner_monthly",
        ["country", "date", "exp_total", "imp_total",
         "exp_to_chn", "imp_from_chn", "extra"],
        [("TW", date_m,
          tot[0] if tot else None, tot[1] if tot else None,
          chn[0] if chn else None, chn[1] if chn else None,
          json.dumps(extra, ensure_ascii=False))])
    conn.commit()
    return 1


def _direct_month(conn, date_m, cfg):
    """枢纽页未挂链时按期号直探 service 域 t020；404/非 ODS 返回 0。"""
    per = _roc_period(date_m)
    url = (f"https://service.mof.gov.tw/public/Data/statistic/trade/"
           f"monthly_e/{per}/t020_{per}.ods")
    try:
        data = _http(url, binary=True, retries=1, cfg=cfg)
    except Exception:  # noqa: BLE001 404=未发布
        return 0
    if data[:2] != b"PK":
        return 0
    _, tot, chn, us = _parse_table2(data)
    return _write_month(conn, date_m, tot, chn, us)


def run(conn, cfg, backfill=False):
    tcfg = cfg.get("taiwan") or {}
    start = tcfg.get("start", "2019-01")
    months = _hub_months(_http(_HUB, cfg=cfg))
    if backfill:
        want = [x for x in months if x[0] >= start]
    else:
        cur = conn.execute(
            "SELECT MAX(date) FROM partner_monthly WHERE country='TW'"
        ).fetchone()[0] or start
        want = [x for x in months if x[0] >= _shift(cur, -2)]
    n, missing = 0, []
    for date_m, url in want:
        try:
            res = _month_page(url, cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[taiwan] {date_m} 失败: {e}")
            res = None
        if not res or not res[0]:
            missing.append(date_m)
            continue
        n += _write_month(conn, res[0], res[1], res[2], res[3])
        time.sleep(_SLEEP)
    if not backfill and months:
        probe = max(m[0] for m in months)
        now_ym = time.strftime("%Y-%m")
        while probe < now_ym:
            probe = _shift(probe, 1)
            if _direct_month(conn, probe, cfg):
                n += 1
                print(f"[taiwan] {probe} service 直链兜底入库(枢纽页未挂链)")
    print(f"[taiwan] 处理 {n} 个月页(目标 {len(want)} 个)")
    if missing:
        print(f"[taiwan] 缺失 {len(missing)} 月(重跑幂等续采): {', '.join(missing)}")
    if not backfill:
        try:
            verify_pending(conn, cfg)
        except Exception as e:  # noqa: BLE001 验证失败不碍采集主流程
            print(f"[taiwan] 外部验证跳过: {e}")


# ============ 外部交叉验证(Google News 繁体 RSS) ============
_V_TOL_EOK_T = 2.0
_V_TOL_YOY_T = 0.3


def _verify_titles_tw(queries, proxy=None, timeout=12):
    return news_verify.fetch_titles(
        queries, proxy=proxy, timeout=timeout,
        hl="zh-Hant", gl="TW", ceid="TW:zh-Hant")


def _verify_one_tw(date_m, exp_eok, yoy, proxy=None):
    """(月, 出口亿$, YoY) → (verdict, evidence, dom)。"""
    m = int(date_m[5:7])
    vq = f"{m}月出口 {exp_eok:.1f}億美元" if exp_eok else None
    neutral = [f"台灣 {m}月 出口 財政部", f"{m}月出口 年增"]
    queries = ([neutral[0], vq] + neutral[1:]) if vq else neutral
    hit_val = hit_yoy = False
    near_miss = evidence = dom = None
    for q in queries:
        items = _verify_titles_tw([q], proxy)
        if items is None:
            return "unreachable", None, None
        for title, d in items:
            ok = False
            for num in re.findall(r"(\d[\d,\.]*)\s*億\s*美元", title):
                nv = float(num.replace(",", ""))
                if exp_eok is not None and abs(nv - exp_eok) <= _V_TOL_EOK_T:
                    hit_val = ok = True
                elif (vq and q == vq and exp_eok
                      and abs(nv - exp_eok) > _V_TOL_EOK_T
                      and 0.75 <= nv / exp_eok <= 1.25
                      and near_miss is None):
                    near_miss = (title[:180], nv, d or "?")
            yoy_hits = [
                (num, w) for w, num in re.findall(
                    r"(年增|成長|增加|增|年減|衰退|減)\s*(\d[\d\.]*)\s*%", title)
            ] + re.findall(
                r"(\d[\d\.]*)\s*%\s*(年增|成長|增加|增|年減|衰退|減)", title)
            for num, w in yoy_hits:
                s = -1.0 if w in ("年減", "衰退", "減") else 1.0
                if yoy is not None and abs(s * float(num) - yoy) <= _V_TOL_YOY_T:
                    hit_yoy = ok = True
            if ok and not evidence:
                evidence, dom = title[:180], (d or "?")
        if hit_val or hit_yoy:
            break
        time.sleep(0.8)
    if hit_val or hit_yoy:
        return "verified", evidence, dom
    if near_miss:
        return ("mismatch",
                f"媒体 {near_miss[1]:.1f}億 vs 库内 {exp_eok:.1f}億:"
                f"{near_miss[0]}", near_miss[2])
    return "none", None, None


def verify_pending(conn, cfg=None, days=None):
    """窗口内未 verified 的 TW 月 → 检索比对入 tw_verify（已 verified 锁存不重验）。"""
    tcfg = (cfg or {}).get("taiwan") or {}
    proxy = tcfg.get("proxy") or None
    days = int(tcfg.get("verify_days", 90)) if days is None else days
    cutoff = (_date.today() - _td(days=days)).isoformat()[:7]
    done = {r[0] for r in conn.execute(
        "SELECT date FROM tw_verify WHERE verdict='verified'")}
    rows = conn.execute(
        "SELECT date, exp_total, extra FROM partner_monthly "
        "WHERE country='TW' AND exp_total IS NOT NULL AND date >= ? "
        "ORDER BY date DESC", (cutoff,)).fetchall()
    todo = []
    for d, e, ex in rows:
        if d in done:
            continue
        try:
            yoy = json.loads(ex).get("yoy_exp") if ex else None
        except ValueError:
            yoy = None
        todo.append((d, e / 100.0, yoy))
    news_verify.run_verify(
        conn, tag="taiwan", table="tw_verify",
        key_cols=("date",), todo=todo,
        verify_fn=lambda r: ((r[0],), _verify_one_tw(r[0], r[1], r[2], proxy)),
        label_fn=lambda r: r[0], unit="月", lang="繁体")
