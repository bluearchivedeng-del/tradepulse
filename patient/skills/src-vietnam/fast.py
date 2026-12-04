"""越南 NSO 越语站《月度社会经济报告》快报腿采集器（纯抓取与原文留档，M+6 天）。

职责边界：
  - 本采集器在无模型密钥的 collector 容器内运行，仅负责发现 https://www.nso.gov.vn/
    bao-cao-tinh-hinh-kinh-te-xa-hoi-hang-thang/ 月报帖、按目录年月与 slug 定界数据月，
    并将去脚本后的完整原文写入 text_archive(source='vnfast')；
  - 贸易章节 Markdown 缩减、LLM 语义提取、落库 vn_fast_monthly 及同步补位 partner_monthly
    (extra.basis='fast'，绝不覆盖 E 表终值) 均由独立技能 tp-extract 完成。
"""
import re
import time

from . import db, net, parse

_BASE = "https://www.nso.gov.vn"
_CAT = "/bao-cao-tinh-hinh-kinh-te-xa-hoi-hang-thang/"
_SLEEP = 0.8
_RETRIES = 3

# slug → 数据月(thang-X 月名 / quy-X 季末月，含 quy-iv=12 月)
_SLUG_MONTH = {
    "mot": 1, "hai": 2, "ba": 3, "tu": 4, "nam": 5, "sau": 6,
    "bay": 7, "tam": 8, "chin": 9, "muoi": 10, "muoi-mot": 11,
    "muoi-hai": 12, "i": 3, "ii": 6, "iii": 9, "iv": 12,
}
_RE_POST = re.compile(
    r'href="(https://www\.nso\.gov\.vn/(?:bai-top|tin-tuc-thong-ke)/'
    r'(\d{4})/(\d{2})/[^"]*bao-cao-tinh-hinh[^"]*)"')
_RE_SLUG = re.compile(
    r"bao-cao-tinh-hinh-kinh-te-xa-hoi-(?:quy-([ivx]+)|thang-([a-z\-]+?))"
    r"(?:-va|-nam|/|$)")


def _get(url, binary=False, retries=_RETRIES):
    try:
        return net.fetch(url, binary=binary, retries=retries, backoff=2, timeout=60)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"NSO 快报请求失败 {url}: {e}") from None


def _infer_year(folder_year, folder_mm, data_mon):
    """文件夹年与月 → 数据年：12 月报于次年 1–2 月发布时回退上年。"""
    return folder_year - 1 if (data_mon == 12 and folder_mm <= 2) else folder_year


def _posts(known_months=None):
    """导航页(含翻页) → [(YYYY-MM, 帖 URL)]，按数据月升序。

    注意:站点 /page/N/ 深层页与首页同内容(分页失效),翻页仅能覆盖最新窗口,
    更早的月报帖须靠库内记录 URL 补档(run 的老帖补档腿)。
    """
    out = {}
    for page in range(1, 7):
        url = _BASE + (_CAT if page == 1 else f"{_CAT}page/{page}/")
        try:
            html = _get(url)
        except Exception:  # noqa: BLE001 翻页尽头 404
            break
        found = page_new = 0
        for href, year, folder_mm in _RE_POST.findall(html):
            m = _RE_SLUG.search(href)
            if not m:
                continue
            mon = _SLUG_MONTH.get((m.group(1) or m.group(2)).rstrip("-"))
            if not mon:
                continue
            data_y = _infer_year(int(year), int(folder_mm), mon)
            ym = f"{data_y:04d}-{mon:02d}"
            out[(data_y, mon)] = href
            found += 1
            if known_months is None or ym not in known_months:
                page_new += 1
        if not found or (known_months is not None and page_new == 0):
            break
        net.polite_sleep(_SLEEP)
    return sorted((f"{y:04d}-{m:02d}", u) for (y, m), u in out.items())


def _extract_title(html, fallback=""):
    m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.I)
    return parse.strip_html(m.group(1), unescape=True) if m else fallback


def run(conn, cfg, backfill=False):
    db.ensure_schema(conn)
    known_vn = {r[0] for r in conn.execute("SELECT month FROM vn_fast_monthly")}
    known_arch = {r[0] for r in conn.execute(
        "SELECT item_key FROM text_archive WHERE source='vnfast'")}
    known = known_vn | known_arch
    posts = _posts(known_months=None if backfill else known)
    print(f"[vnfast] 发现月报帖 {len(posts)} 期({posts[0][0]}~{posts[-1][0]})"
          if posts else "[vnfast] 未发现月报帖(序列页空?)")
    recent_months = {m for m, _ in posts[-2:]}
    target_posts = (posts if backfill
                    else [(m, u) for m, u in posts
                          if m not in known or m in recent_months])
    fetched_n = 0
    now = time.strftime("%Y-%m-%d %H:%M")
    for month, url in target_posts:
        try:
            html = _get(url)
        except Exception as e:  # noqa: BLE001 单帖失败不拖垮整轮
            print(f"[vnfast] {month} 抓取失败,跳过: {e}")
            continue
        raw = parse.strip_scripts(html).strip()
        if not raw:
            continue
        title = _extract_title(html, fallback=f"NSO {month}")
        # 原文未变时保留 tp-extract 已写回的缩减 Markdown（content），避免每日覆写回原始 HTML
        conn.execute(
            "INSERT INTO text_archive"
            "(source, item_key, content, url, fetched_at, title, raw_content)"
            " VALUES('vnfast', ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(source, item_key) DO UPDATE SET "
            "url=excluded.url, fetched_at=excluded.fetched_at, title=excluded.title, "
            "raw_content=excluded.raw_content, "
            "content=CASE WHEN text_archive.raw_content = excluded.raw_content "
            "THEN text_archive.content ELSE excluded.content END",
            (month, raw, url, now, title, raw))
        conn.commit()
        fetched_n += 1
        net.polite_sleep(_SLEEP)
    # 老帖原文补档:列表分页够不到的历史帖按 vn_fast_monthly 记录 URL 直抓补 text_archive
    archived = {r[0] for r in conn.execute(
        "SELECT item_key FROM text_archive WHERE source='vnfast'")}
    listed = dict(posts)
    for month, url in conn.execute(
            "SELECT month, url FROM vn_fast_monthly"
            " WHERE url IS NOT NULL ORDER BY month"):
        if month in archived or month in listed:
            continue
        try:
            html = _get(url)
        except Exception as e:  # noqa: BLE001 补档单帖失败不拖垮整轮
            print(f"[vnfast] {month} 老帖补档失败,跳过: {e}")
            continue
        raw = parse.strip_scripts(html).strip()
        if not raw:
            continue
        title = _extract_title(html, fallback=f"NSO {month}")
        db.upsert_many(
            conn, "text_archive",
            ["source", "item_key", "content", "url", "fetched_at", "title", "raw_content"],
            [("vnfast", month, raw, url, now, title, raw)])
        conn.commit()
        fetched_n += 1
        print(f"[vnfast] {month} 老帖原文补档(列表页够不到,按库内 URL)")
        net.polite_sleep(_SLEEP)

    print(f"[vnfast] 归档 {fetched_n} 期原文(目标 {len(target_posts)} 期，待 tp-extract 提取)")
    return {"fetched": fetched_n}
