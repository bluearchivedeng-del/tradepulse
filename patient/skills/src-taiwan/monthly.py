"""台湾财政部(MOF)月度贸易统计——实体层·芯片/AI 供应链先行读数。

从英文枢纽页 https://www.mof.gov.tw/eng/singlehtml/259?cntId=57876 索引月页，
抓取 Table 2 (Exports and Imports by Major Country) ODS 表格解析总出口/进口、
对陆/对美金额、顺差与同比，写入 partner_monthly (country='TW')；枢纽页尚未挂链
时按民国期号直探 service.mof.gov.tw 静态 ODS 兜底。
"""
import json
import re
import time

from . import db, net, parse

_HUB = "https://www.mof.gov.tw/eng/singlehtml/259?cntId=57876"
_SLEEP = 0.8
_MONTH = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "June": 6,
          "July": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}
_MONTH_FIX = {"sept": 9, "sep": 9, "jan": 1, "feb": 2, "mar": 3, "apr": 4,
              "may": 5, "jun": 6, "june": 6, "july": 7, "aug": 8,
              "oct": 10, "nov": 11, "dec": 12}
_shift = parse.shift_ym


def _http(url, binary=False, retries=3):
    try:
        return net.fetch(url, binary=binary, retries=retries, backoff=2, timeout=60)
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


def _service_ods_url(date_m, tbl_code):
    """按期号与表号构造 service.mof.gov.tw 静态 ODS 直链。"""
    per = _roc_period(date_m)
    return (f"https://service.mof.gov.tw/public/Data/statistic/trade/"
            f"monthly_e/{per}/t{tbl_code}_{per}.ods")


def _fetch_ods_bytes(hrefs, retries=3):
    """按候选链接顺序拉取有效 ODS(ZIP/PK 头)字节，供 monthly/items 共享。"""
    for dl in hrefs:
        try:
            data = _http(_normalize_url(dl), binary=True, retries=retries)
            if data[:2] == b"PK":
                return data
        except Exception:  # noqa: BLE001
            continue
        finally:
            net.polite_sleep(_SLEEP)
    return None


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
    """ODS Table 2 → (totals, mainland, usa); 只取当月首个块。"""
    rows = parse.ods_rows(zbytes)
    got = {}

    def grab(row):
        return tuple(parse.parse_num(row[i]) if len(row) > i else None
                     for i in (1, 3, 5, 7))

    for row in rows:
        lab = str(row[0]).strip() if row else ""
        for target, key in (("Total", "total"), ("Mainland China", "chn"),
                            ("U.S.A.", "us")):
            if lab == target and key not in got:
                got[key] = grab(row)
    return got.get("total"), got.get("chn"), got.get("us")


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


def _month_page(conn, url, _date_hint):
    html = _http("https://www.mof.gov.tw" + url)
    date_m = _date_from_title(html)
    row = next((tr for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S)
                if "Table 2" in tr and "Major Country" in tr), None)
    if not date_m or row is None:
        return 0
    hrefs = [h for h in re.findall(r'href="([^"]+)"', row)
             if re.search(r"(\.ods$|/eng/download/pub\d+$)", h)]
    hrefs.sort(key=lambda u: 0 if u.endswith(".ods") else 1)
    data = _fetch_ods_bytes(hrefs)
    if not data:
        return 0
    tot, chn, us = _parse_table2(data)
    return _write_month(conn, date_m, tot, chn, us) if tot else 0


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


def _direct_month(conn, date_m):
    """枢纽页未挂链时按期号直探 service 域 t020；404/非 ODS 返回 0。"""
    data = _fetch_ods_bytes([_service_ods_url(date_m, "020")], retries=1)
    if not data:
        return 0
    tot, chn, us = _parse_table2(data)
    return _write_month(conn, date_m, tot, chn, us)


def _run_months(conn, cfg, backfill, *, tag, max_sql, page_fn, direct_fn):
    """台湾月度/品目双采集器共享的枢纽页窗口遍历与 service 域直链兜底流程。"""
    start = (cfg.get("taiwan") or {}).get("start", "2019-01")
    months = _hub_months(_http(_HUB))
    if backfill:
        want = [x for x in months if x[0] >= start]
    else:
        cur = conn.execute(max_sql).fetchone()[0] or start
        want = [x for x in months if x[0] >= _shift(cur, -2)]
    n, missing = 0, []
    for date_m, url in want:
        try:
            got = page_fn(conn, url, date_m)
        except Exception as e:  # noqa: BLE001
            print(f"[{tag}] {date_m} 失败: {e}")
            got = 0
        if got:
            n += 1
        else:
            missing.append(date_m)
        net.polite_sleep(_SLEEP)
    if not backfill and months:
        probe = max(m[0] for m in months)
        now_ym = time.strftime("%Y-%m")
        while probe < now_ym:
            probe = _shift(probe, 1)
            if got := direct_fn(conn, probe):
                n += 1
                detail = f" {got} 行" if tag == "taiwanitem" else ""
                print(f"[{tag}] {probe} service 直链兜底入库{detail}(枢纽页未挂链)")
    return n, want, missing


def run(conn, cfg, backfill=False):
    n, want, missing = _run_months(
        conn, cfg, backfill,
        tag="taiwan",
        max_sql="SELECT MAX(date) FROM partner_monthly WHERE country='TW'",
        page_fn=_month_page,
        direct_fn=_direct_month,
    )
    print(f"[taiwan] 处理 {n} 个月页(目标 {len(want)} 个)")
    if missing:
        print(f"[taiwan] 缺失 {len(missing)} 月(重跑幂等续采): {', '.join(missing)}")
