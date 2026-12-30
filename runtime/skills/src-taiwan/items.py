"""台湾 MOF 月报品目级(Table 6/7/8/9)——台湾板块品目层。

与 taiwan 共享枢纽页、通道与发布节奏，解析 Table 6/7（世界合计，写入 tw_item）与
Table 8/9（选定品目×伙伴矩阵，仅保留 CHN/USA，写入 tw_item_partner）。一律读取
ODS 表格（单位 US$ 千 ×1000 存 USD），枢纽页未挂链时按民国期号直探 service 域兜底。
"""
import re

from . import db, parse, taiwan

_date_from_title = taiwan._date_from_title
_http = taiwan._http

# 月页目录行匹配: 表号前缀 × 副标题(t6/7 与 t8/9 靠 'and Country' 区分)
_TABLES = [
    ("060", re.compile(r"^Table 6\b"), "Selected Commodity", False, "X"),
    ("070", re.compile(r"^Table 7\b"), "Selected Commodity", False, "M"),
    ("080", re.compile(r"^Table 8\b"), "and Country", True, "X"),
    ("090", re.compile(r"^Table 9\b"), "and Country", True, "M"),
]

# T8/9 伙伴白名单: 控制台 §八.2 仅消费大陆(CHN)与美国(USA)
_PARTNERS = [("Mainland China", "CHN"), ("U.S.A.", "USA")]
_SKIP_T67 = re.compile(
    r"^(?:(?:Table|Selected Commodity|Unit|Year|Amount|Comparison|"
    r"Sept|Jan|Feb|Mar|Apr|May|June|Jun|July|Jul|Aug|Sep|Oct|Nov|Dec)\b|%)",
    re.I,
)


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
                 if re.search(r"(\.ods$|/eng/download/pub\d+$)", h)]
        return sorted(hrefs, key=lambda u: 0 if u.endswith(".ods") else 1)
    return []


def _fetch_ods(hrefs, retries=3):
    data = taiwan._fetch_ods_bytes(hrefs, retries=retries)
    return [rows for _, rows in parse.ods_tables(data)] if data else None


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


def _collect_four(date_m, links_fn, retries=3):
    items, partners = [], []
    for tn, pat, kw, want_c, flow in _TABLES:
        tables = _fetch_ods(links_fn(tn, pat, kw, want_c), retries=retries)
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


def _month(conn, url, date_hint):
    html = _http("https://www.mof.gov.tw" + url)
    date_m = _date_from_title(html) or date_hint
    if not date_m:
        return 0
    res = _collect_four(
        date_m, lambda _tn, pat, kw, wc: _page_table_links(html, pat, kw, wc))
    return _store(conn, *res) if res is not None else 0


def _direct_month(conn, date_m):
    """枢纽页未挂链时按期号直探 service 域四表；四表齐才入库。"""
    res = _collect_four(
        date_m, lambda tn, *_a: [taiwan._service_ods_url(date_m, tn)], retries=1)
    return _store(conn, *res) if res is not None else 0


def run(conn, cfg, backfill=False):
    n, want, missing = taiwan._run_months(
        conn, cfg, backfill,
        tag="taiwanitem",
        max_sql="SELECT MAX(month) FROM tw_item",
        page_fn=_month,
        direct_fn=_direct_month,
    )
    ni = conn.execute("SELECT COUNT(*) FROM tw_item").fetchone()[0]
    np_ = conn.execute("SELECT COUNT(*) FROM tw_item_partner").fetchone()[0]
    print(f"[taiwanitem] 处理 {n}/{len(want)} 个月"
          f"(tw_item={ni} 行,tw_item_partner={np_} 行)")
    if missing:
        print(f"[taiwanitem] 缺失 {len(missing)} 月(重跑幂等续采): "
              f"{', '.join(missing[:12])}{'…' if len(missing) > 12 else ''}")
