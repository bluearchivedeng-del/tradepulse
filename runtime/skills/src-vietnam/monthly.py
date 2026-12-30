"""越南国家统计局(NSO)月度进出口表——实体层·中国出口侧先行读数。

从 https://www.nso.gov.vn/en/import-export/ 按年发现 E 系列 .xls(BIFF8)：
- E01/E02 总量表 → partner_monthly (country='VN', 单位百万美元)
- E04-E07 品目表 → vn_item_monthly (仅保留控制台消费的 WORLD / China, PR / United States)
控制台中文品名映射归 tp-console/krzh.py；BIFF8 解析走 kernel/biffread.py。
"""
from datetime import date
import json
import re

from . import biffread, db, net, parse

_BASE = "https://www.nso.gov.vn"
_SLEEP = 0.8

# 2019/2020 帖路径特殊，2021 起为固定模式
_POSTS = {
    2019: "/en/data-and-statistics/2019/11/preliminary-exports-and-imports-of-goods-by-main-countries-and-territories-in-2019/",
    2020: "/en/data-and-statistics/2020/10/preliminary-exports-and-imports-of-goods-by-main-countries-and-territories-in-2020/",
}
# 控制台仅消费 E01/E02 总量与 E04-E07 品目，不消费 E03
_EFILE = {1: r"E0?1-{y}-\d+\.xls", 2: r"E0?2-{y}-\d+\.xls",
          4: r"E0?4-{y}-\d+\.xls", 5: r"E0?5-{y}-\d+\.xls",
          6: r"E0?6-{y}-\d+\.xls", 7: r"E0?7-{y}-\d+\.xls"}
_CONSOLE_DESTS = frozenset({"WORLD", "China, PR", "United States"})
_MONTH = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def _get(url, binary=False, retries=3):
    return net.fetch_or_raise(url, "NSO", binary=binary, retries=retries)


def _discover_year_urls(max_pages=3):
    """从 /en/import-export/ 动态发现各年份 E 系列帖 URL，失败回退已知模板。"""
    found = {}
    pat = re.compile(
        r'href="((?:https://www\.nso\.gov\.vn)?/en/data-and-statistics/'
        r'\d{4}/\d{2}/exports-and-imports-value-by-months-of-(\d{4})/?)"', re.I)
    for page in range(1, max_pages + 1):
        u = f"{_BASE}/en/import-export/" if page == 1 else f"{_BASE}/en/import-export/page/{page}/"
        try:
            html = _get(u, retries=2)
        except Exception:  # noqa: BLE001 列表页不可达或翻页尽头
            break
        hits = pat.findall(html)
        for href, y in hits:
            yr = int(y)
            found.setdefault(yr, href if href.startswith("http") else _BASE + href)
        if not hits:
            break
        net.polite_sleep(_SLEEP)
    return found


def _post_file_urls(year, discovered=None, optional=False):
    """年帖 → {表号: 最新修订 .xls 绝对 URL}。"""
    if discovered and year in discovered:
        url = discovered[year]
    else:
        path = _POSTS.get(
            year, f"/en/data-and-statistics/{year}/03/"
                  f"exports-and-imports-value-by-months-of-{year}/")
        url = _BASE + path
    try:
        html = _get(url, retries=1 if optional else 3)
    except RuntimeError as e:
        if optional and "404" in str(e):
            print(f"[vietnam] {year} 年帖尚未发布(404),跳过")
            return None
        raise
    out = {}
    for tbl, pat in _EFILE.items():
        hits = re.findall(r'href="([^"]*' + pat.format(y=year) + r')"', html, re.I)
        if hits:
            u = hits[-1]
            out[tbl] = _BASE + u if u.startswith("/") else u
    return out


def _fetch_xls_grid(url):
    sheets = biffread.sheets_from_bytes(_get(url, binary=True))
    return max((g for _, g in sheets if g), key=len, default=None)


def _month_cols(grid, max_rows=None):
    """定位月份表头行 → {月号: 列号}(月名列=量列，值列=+1)。"""
    for row in (grid[:max_rows] if max_rows else grid):
        cols = {}
        for i, v in enumerate(row):
            if isinstance(v, str) and (m := re.match(
                    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)", v.strip())):
                cols[_MONTH[m.group(1)]] = i
        if len(cols) >= 6:
            return cols
    return {}


def _totals(grid, label_col=0):
    """E01/E02 总量表 → {月号: 百万美元}。"""
    cols = _month_cols(grid)
    for row in grid:
        if len(row) > label_col and isinstance(row[label_col], str) \
                and row[label_col].strip() == "Total":
            return {mon: row[c + 1] / 1000.0 for mon, c in cols.items()
                    if c + 1 < len(row) and isinstance(row[c + 1], (int, float))
                    and row[c + 1] > 0}
    return {}


def _pair_vals(row, cols):
    out = {}
    for mon, qc in cols.items():
        v = parse.parse_num(row[qc + 1]) if qc + 1 < len(row) else None
        if v is not None and v > 0:
            q = parse.parse_num(row[qc]) if qc < len(row) else None
            out[mon] = ((q if q and q > 0 else None), v / 1000.0)
    return out


def _label(row, i):
    v = row[i] if len(row) > i else None
    return v.strip() if isinstance(v, str) and v.strip() else None


def _parse_goods_by_dest(grid):
    """E06/E07(品目×伙伴) → [(品目, 'WORLD'|国名, {月: (吨, 百万$)})]。"""
    cols = _month_cols(grid, max_rows=10)
    out, cur, after_ow = [], None, False
    for row in grid:
        lab0, lab1 = _label(row, 0), _label(row, 1)
        if lab0:
            cur, after_ow = lab0, False
            if vals := _pair_vals(row, cols):
                out.append((cur, "WORLD", vals))
        elif lab1:
            if lab1.startswith("Of which"):
                after_ow = True
            elif cur and after_ow and (vals := _pair_vals(row, cols)):
                out.append((cur, lab1, vals))
    return out


def _parse_dest_by_goods(grid):
    """E04/E05(国别节×品目) → [(品目, 国名, {月: (吨, 百万$)})]。"""
    cols = _month_cols(grid, max_rows=10)
    out, cur = [], None
    for row in grid:
        lab0, lab1 = _label(row, 0), _label(row, 1)
        if lab0 and not lab0.startswith("Preliminary"):
            cur = lab0
        elif lab1 and cur and not lab1.startswith("Of which") and lab1 != "Group":
            if vals := _pair_vals(row, cols):
                out.append((lab1, cur, vals))
    return out


def _year_rows(conn, year, discovered=None, optional=False):
    urls = _post_file_urls(year, discovered=discovered, optional=optional)
    if urls is None:
        return
    if not urls:
        if optional:
            print(f"[vietnam] {year} 年帖暂未挂载 E 文件(跳过)")
            return
        raise RuntimeError(f"vietnam {year} 年帖无 E 系列 .xls 链接(页面可能改版或改 .xlsx)")
    tot = {}
    for tbl in (1, 2):
        if tbl not in urls:
            continue
        try:
            if (grid := _fetch_xls_grid(urls[tbl])) is not None:
                tot[tbl] = _totals(grid)
        except Exception as e:  # noqa: BLE001
            print(f"[vietnam] {year} E0{tbl} 失败: {e}")
        net.polite_sleep(_SLEEP)
    exp, imp = tot.get(1) or {}, tot.get(2) or {}
    months = sorted(set(exp) | set(imp))
    extra_s = json.dumps({"unit": "USD_M", "src": "NSO E01-E02"}, ensure_ascii=False)
    rows = [("VN", f"{year}-{mon:02d}", exp.get(mon), imp.get(mon), None, None, extra_s)
            for mon in months]
    # 局部单边失败时不得用 NULL 覆盖已有对侧总额或抹除 fast 标记
    if rows:
        conn.executemany(
            "INSERT INTO partner_monthly"
            "(country, date, exp_total, imp_total, exp_to_chn, imp_from_chn, extra) "
            "VALUES(?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(country, date) DO UPDATE SET "
            "exp_total = COALESCE(excluded.exp_total, partner_monthly.exp_total), "
            "imp_total = COALESCE(excluded.imp_total, partner_monthly.imp_total), "
            "exp_to_chn = COALESCE(excluded.exp_to_chn, partner_monthly.exp_to_chn), "
            "imp_from_chn = COALESCE(excluded.imp_from_chn, partner_monthly.imp_from_chn), "
            "extra = CASE "
            "  WHEN excluded.exp_total IS NOT NULL AND excluded.imp_total IS NOT NULL "
            "    THEN excluded.extra "
            "  ELSE COALESCE(partner_monthly.extra, excluded.extra) END",
            rows,
        )
        conn.commit()
    n = len(rows)
    last = f"{year}-{max(months):02d}" if months else "-"
    print(f"[vietnam] {year} 总量表写入 {n} 月(至 {last})")
    _year_goods(conn, year, urls)


def _year_goods(conn, year, urls):
    goods_rows = []
    for tbl, flow in ((4, "X"), (5, "M"), (6, "X"), (7, "M")):
        if tbl not in urls:
            continue
        try:
            if (grid := _fetch_xls_grid(urls[tbl])) is None:
                continue
            recs = (_parse_goods_by_dest(grid) if tbl in (6, 7)
                    else _parse_dest_by_goods(grid))
            for goods, dest, vals in recs:
                if dest not in _CONSOLE_DESTS:
                    continue
                for mon, (q, v) in vals.items():
                    goods_rows.append((flow, goods, dest, f"{year}-{mon:02d}", v, q))
        except Exception as e:  # noqa: BLE001
            print(f"[vietnam] {year} E0{tbl} 失败: {e}")
        net.polite_sleep(_SLEEP)
    n = db.upsert_many(
        conn, "vn_item_monthly",
        ["flow", "goods", "dest", "month", "value_usd_m", "qty_t"], goods_rows)
    conn.commit()
    n_mon = len({r[3] for r in goods_rows})
    print(f"[vietnam] {year} 品目表写入 {n} 行({n_mon} 月)"
          if goods_rows else
          f"[vietnam] {year} 品目表无数据(E04-E07 未挂或解析为空)")


def run(conn, cfg, backfill=False):
    start = int((cfg.get("vietnam") or {}).get("start", 2019))
    today = date.today()
    this_year = today.year
    discovered = _discover_year_urls()
    if backfill:
        years = list(range(start, this_year + 1))
    else:
        prev_year = this_year - 1
        prev_dec = f"{prev_year}-12"
        has_prev_tot = bool(conn.execute(
            "SELECT 1 FROM partner_monthly WHERE country='VN' AND date=? "
            "AND (extra IS NULL OR extra NOT LIKE '%\"basis\": \"fast\"%') LIMIT 1",
            (prev_dec,)).fetchone())
        has_prev_item = bool(conn.execute(
            "SELECT 1 FROM vn_item_monthly WHERE month=? LIMIT 1",
            (prev_dec,)).fetchone())
        need_prev = (today.month <= 3) or (not has_prev_tot) or (not has_prev_item)
        years = [prev_year, this_year] if need_prev else [this_year]
    for y in years:
        opt = (not backfill) and (y == this_year) and (today.month <= 3) and (y not in discovered)
        _year_rows(conn, y, discovered=discovered, optional=opt)
        net.polite_sleep(_SLEEP)
