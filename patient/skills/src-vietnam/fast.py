"""越南 NSO 越语站《月度社会经济报告》快报腿(M+6 天)。

解析 https://www.nso.gov.vn/bao-cao-tinh-hinh-kinh-te-xa-hoi-hang-thang/ 月报帖，
原始观测存档至 vn_fast_monthly，并仅在 partner_monthly 无终值时补位写入
(extra.basis='fast')；E 表终值覆盖后自动锁定不再回写。
"""
import json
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
_RE_NUM = re.compile(r"đạt ([\d.,]+) tỷ", re.I)


def _get(url, binary=False, retries=_RETRIES):
    try:
        return net.fetch(url, binary=binary, retries=retries, backoff=2, timeout=60)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"NSO 快报请求失败 {url}: {e}") from None


def _num(s):
    return float(s.replace(".", "").replace(",", "."))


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


def _parse(html):
    """帖正文 → ({exp, imp, cum_us, cum_cn}(十亿$，缺字段为 None), 解析输入文本)。"""
    text = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", text).split())
    d = {}
    for seg in re.split(r"(?<=\.)\s+|&#8211;", text):
        low = seg.lower()
        mm = _RE_NUM.search(seg)
        if not mm:
            continue
        val = _num(mm.group(1))
        if "hoa kỳ là thị trường xuất khẩu lớn nhất" in low and "us" not in d:
            d["us"] = val
        elif "trung quốc là thị trường nhập khẩu lớn nhất" in low and "cn" not in d:
            d["cn"] = val
        elif not any(k in low for k in ("tính chung", "tổng kim ngạch", "thị trường")):
            if "xuất khẩu hàng hóa" in low and "tháng" in low and "exp" not in d:
                d["exp"] = val
            if "nhập khẩu hàng hóa" in low and "imp" not in d:
                d["imp"] = val
    return ({"exp": d.get("exp"), "imp": d.get("imp"),
             "cum_us": d.get("us"), "cum_cn": d.get("cn")}, text)


def run(conn, cfg, backfill=False):
    db_arch = {
        m: {"exp": e, "imp": i, "cum_us": u, "cum_cn": c}
        for m, e, i, u, c in conn.execute(
            "SELECT month, exp_b, imp_b, cum_exp_us_b, cum_imp_cn_b "
            "FROM vn_fast_monthly")
    }
    posts = _posts(known_months=None if backfill else set(db_arch))
    print(f"[vnfast] 发现月报帖 {len(posts)} 期({posts[0][0]}~{posts[-1][0]})"
          if posts else "[vnfast] 未发现月报帖(序列页空?)")
    recent_months = {m for m, _ in posts[-2:]}
    target_posts = (posts if backfill
                    else [(m, u) for m, u in posts
                          if m not in db_arch or m in recent_months])
    arch = dict(db_arch)
    fetched_n = 0
    now = time.strftime("%Y-%m-%d %H:%M")
    for month, url in target_posts:
        try:
            d, atext = _parse(_get(url))
        except Exception as e:  # noqa: BLE001 单帖失败不拖垮整轮
            print(f"[vnfast] {month} 抓取/解析失败,跳过: {e}")
            continue
        if not (d["exp"] or d["imp"]):
            print(f"[vnfast] {month} 关键字段缺失,跳过存档: {d}")
            continue
        arch[month] = d
        fetched_n += 1
        db.upsert_many(
            conn, "vn_fast_monthly",
            ["month", "exp_b", "imp_b", "cum_exp_us_b", "cum_imp_cn_b",
             "url", "fetched_at"],
            [(month, d["exp"], d["imp"], d["cum_us"], d["cum_cn"], url, now)])
        # 帖正文留档:tp-verify 复核与回放依据(与解析输入同源文本)
        db.upsert_many(
            conn, "text_archive",
            ["source", "item_key", "content", "url", "fetched_at"],
            [("vnfast", month, atext[:20000], url, now)])
        conn.commit()
        net.polite_sleep(_SLEEP)

    # 老帖原文补档:列表分页够不到的历史帖按 vn_fast_monthly 记录 URL 直抓
    # (仅补 text_archive,不回写结构化行;已留档月份零开销跳过)
    archived = {r[0] for r in conn.execute(
        "SELECT item_key FROM text_archive WHERE source='vnfast'")}
    listed = dict(posts)
    for month, url in conn.execute(
            "SELECT month, url FROM vn_fast_monthly"
            " WHERE url IS NOT NULL ORDER BY month"):
        if month in archived or month in listed:
            continue
        try:
            atext = _parse(_get(url))[1]
        except Exception as e:  # noqa: BLE001 补档单帖失败不拖垮整轮
            print(f"[vnfast] {month} 老帖补档失败,跳过: {e}")
            continue
        db.upsert_many(
            conn, "text_archive",
            ["source", "item_key", "content", "url", "fetched_at"],
            [("vnfast", month, atext[:20000], url, now)])
        conn.commit()
        print(f"[vnfast] {month} 老帖原文补档(列表页够不到,按库内 URL)")
        net.polite_sleep(_SLEEP)

    # 预读已有 partner_monthly 锁态，避免循环内 N+1 查询
    existing_vn = dict(conn.execute(
        "SELECT date, extra FROM partner_monthly WHERE country='VN'"))
    prev = {}
    to_write = []
    for month in sorted(arch):
        d = arch[month]
        prev_key = parse.shift_ym(month, -1)
        is_jan = month.endswith("-01")
        contiguous = prev.get("month") == prev_key
        base_us = 0 if is_jan else (prev.get("us") if contiguous else None)
        base_cn = 0 if is_jan else (prev.get("cn") if contiguous else None)
        leg_us = (d["cum_us"] - base_us
                  if d["cum_us"] is not None and base_us is not None else None)
        leg_cn = (d["cum_cn"] - base_cn
                  if d["cum_cn"] is not None and base_cn is not None else None)
        prev = {"month": month, "us": d["cum_us"], "cn": d["cum_cn"]}
        if month in existing_vn:
            try:
                basis = json.loads(existing_vn[month] or "{}").get("basis")
            except ValueError:
                basis = None
            if basis != "fast":
                continue
        if not (d["exp"] and d["imp"]):
            continue
        extra = {"unit": "USD_M", "src": "NSO 月报帖(快报 M+6)", "basis": "fast"}
        if leg_us is not None and leg_us > 0:
            extra["exp_to_us"] = round(leg_us * 1000, 1)
        to_write.append((
            "VN", month, round(d["exp"] * 1000, 1), round(d["imp"] * 1000, 1),
            None, round(leg_cn * 1000, 1) if leg_cn and leg_cn > 0 else None,
            json.dumps(extra, ensure_ascii=False)))
    n = db.upsert_many(
        conn, "partner_monthly",
        ["country", "date", "exp_total", "imp_total",
         "exp_to_chn", "imp_from_chn", "extra"], to_write)
    conn.commit()
    finals = conn.execute(
        "SELECT COUNT(*) FROM partner_monthly WHERE country='VN' "
        "AND (extra IS NULL OR extra NOT LIKE '%\"basis\": \"fast\"%')"
    ).fetchone()[0]
    print(f"[vnfast] 档案 {len(arch)} 期(本轮新抓/刷新 {fetched_n} 期);快报补位写入/刷新 {n} 月"
          f"(终值已锁定 {finals} 月不动)")
