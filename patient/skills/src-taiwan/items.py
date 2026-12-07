"""台湾 MOF 月报品目级(Table 6/7/8/9)——台湾板块品目层。

与 taiwan 共享枢纽页、通道与发布节奏，解析 Table 6/7（世界合计，写入 tw_item）与
Table 8/9（选定品目×伙伴矩阵，仅保留 CHN/USA，写入 tw_item_partner）。一律读取
ODS 表格（单位 US$ 千 ×1000 存 USD），枢纽页未挂链时按民国期号直探 service 域兜底。
"""
import re
import time

from . import db, net, parse, taiwan

_HUB = taiwan._HUB
_SLEEP = taiwan._SLEEP
_date_from_title = taiwan._date_from_title
_http = taiwan._http
_hub_months = taiwan._hub_months
_shift = parse.shift_ym

# 月页目录行匹配: 表号前缀 × 副标题(t6/7 与 t8/9 靠 'and Country' 区分)
_TABLES = [
    ("t6", "060", re.compile(r"^Table 6\b"), "Selected Commodity", False, "X"),
    ("t7", "070", re.compile(r"^Table 7\b"), "Selected Commodity", False, "M"),
    ("t8", "080", re.compile(r"^Table 8\b"), "and Country", True, "X"),
    ("t9", "090", re.compile(r"^Table 9\b"), "and Country", True, "M"),
]

# T8/9 伙伴白名单: 控制台 §八.2 仅消费大陆(CHN)与美国(USA)
_PARTNERS = [("Mainland China", "CHN"), ("U.S.A.", "USA")]
_SKIP_T67 = re.compile(
    r"^(Table|Selected Commodity|Unit|Year|Amount|Comparison|%|"
    r"Sept|Jan|Feb|Mar|Apr|May|June|July|Aug|Sep|Oct|Nov|Dec)", re.I)


def _norm(s):
    return re.sub(r"\s+", " ", str(s)).strip().rstrip("~").strip()


def _page_table_links(html, pat, keyword, want_country):
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        txt = parse.strip_html(tr, unescape=False)
        if not pat.match(txt):
            continue
        if (keyword not in txt) or (("and Country" in txt) != want_country):
            continue
        hrefs = [h for h in re.findall(r'href="([^"]+)"', tr)
                 if re.search(r"(\.ods$|\.xls$|/eng/download/pub\d+$)", h)]
        return sorted(hrefs, key=lambda u: 0 if u.endswith(".ods") else 1)
    return []


def _fetch_ods(hrefs, cfg, retries=3):
    for dl in hrefs:
        try:
            data = _http(taiwan._normalize_url(dl), binary=True,
                         retries=retries, cfg=cfg)
            if data[:2] != b"PK":
                continue
            return [rows for _, rows in parse.ods_tables(data)]
        except Exception:  # noqa: BLE001
            continue
        finally:
            net.polite_sleep(_SLEEP)
    return None


def _parse_t67(tables):
    """T6/7 → [(item, value)]；取标签后首个数值=当月值（两代通吃）。"""
    out, seen = [], set()
    for rows in tables:
        for row in rows:
            lab = _norm(row[0]) if row else ""
            if not lab or _SKIP_T67.match(lab) or lab in seen:
                continue
            v = next((n for x in row[1:12]
                      if (n := parse.parse_num(x)) is not None), None)
            if v is None:
                continue
            seen.add(lab)
            out.append((lab, v * 1000.0))
    return out


def _parse_t89(tables):
    """T8/9 → [(item, partner_code, value)]；奇数列=当月，空标签列跳过。"""
    out = []
    for rows in tables:
        labels = {}
        for row in rows:
            if not row or _norm(row[0]) != "Country":
                continue
            for i in range(1, len(row) - 1, 2):
                lab = _norm(row[i])
                if lab and lab != "Country":
                    labels[i] = lab
            break
        if not labels:
            continue
        for row in rows:
            lab0 = _norm(row[0]) if row else ""
            code = next((c for p, c in _PARTNERS if lab0.startswith(p)), None)
            if not code:
                continue
            for i, item in labels.items():
                v = parse.parse_num(row[i]) if i < len(row) else None
                if v is not None:
                    out.append((item, code, v * 1000.0))
    return out


def _collect_four(date_m, links_fn, cfg, retries=3):
    items, partners = [], []
    for _key, tn, pat, kw, want_c, flow in _TABLES:
        tables = _fetch_ods(links_fn(tn, pat, kw, want_c), cfg, retries=retries)
        if tables is None:
            return None
        if want_c:
            partners += [(date_m, flow, it, p, v)
                         for it, p, v in _parse_t89(tables)]
        else:
            items += [(date_m, flow, it, v) for it, v in _parse_t67(tables)]
    return items, partners


def _store(conn, items, partners):
    if items:
        db.upsert_many(conn, "tw_item",
                       ["month", "flow", "item", "value_usd"], items)
    if partners:
        db.upsert_many(conn, "tw_item_partner",
                       ["month", "flow", "item", "partner", "value_usd"],
                       partners)
    conn.commit()
    return len(items) + len(partners)


def _month(conn, url, date_hint, cfg):
    html = _http("https://www.mof.gov.tw" + url, cfg=cfg)
    date_m = _date_from_title(html) or date_hint
    if not date_m:
        return 0
    res = _collect_four(
        date_m, lambda _tn, pat, kw, wc: _page_table_links(html, pat, kw, wc), cfg)
    return _store(conn, *res) if res is not None else 0


def _direct_month(conn, date_m, cfg):
    """枢纽页未挂链时按期号直探 service 域四表；四表齐才入库。"""
    per = taiwan._roc_period(date_m)
    base = ("https://service.mof.gov.tw/public/Data/statistic/trade/"
            f"monthly_e/{per}/")
    res = _collect_four(
        date_m, lambda tn, *_a: [f"{base}t{tn}_{per}.ods"], cfg, retries=1)
    return _store(conn, *res) if res is not None else 0


def run(conn, cfg, backfill=False):
    tcfg = cfg.get("taiwan") or {}
    start = tcfg.get("start", "2019-01")
    months = _hub_months(_http(_HUB, cfg=cfg))
    if backfill:
        want = [x for x in months if x[0] >= start]
    else:
        cur = conn.execute("SELECT MAX(month) FROM tw_item").fetchone()[0] or start
        want = [x for x in months if x[0] >= _shift(cur, -2)]
    n, missing = 0, []
    for date_m, url in want:
        try:
            got = _month(conn, url, date_m, cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[taiwanitem] {date_m} 失败: {e}")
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
            if got := _direct_month(conn, probe, cfg):
                n += 1
                print(f"[taiwanitem] {probe} service 直链兜底入库 {got} 行(枢纽页未挂链)")
    ni = conn.execute("SELECT COUNT(*) FROM tw_item").fetchone()[0]
    np_ = conn.execute("SELECT COUNT(*) FROM tw_item_partner").fetchone()[0]
    print(f"[taiwanitem] 处理 {n}/{len(want)} 个月"
          f"(tw_item={ni} 行,tw_item_partner={np_} 行)")
    if missing:
        print(f"[taiwanitem] 缺失 {len(missing)} 月(重跑幂等续采): "
              f"{', '.join(missing[:12])}{'…' if len(missing) > 12 else ''}")
