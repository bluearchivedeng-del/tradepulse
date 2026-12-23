"""韩国关税厅(KCS)旬度/月度进出口快报采集器（纯抓取与原文留档）。

职责边界：
  - 本采集器在无模型密钥的 skill-runner 容器内运行，仅负责公告列表翻页、标题/发布日期定界
    与详情页原文抓取；
  - 去脚本/样式后的完整公告原文写入 text_archive(source='korea_flash')，后续由独立技能
    tp-extract（orchestrator + skill-runner 双容器协作）统一完成 Markdown 缩减、LLM 语义提取、三道硬守门与落库 korea_flash。
"""
import html as _html
import re
import time
import urllib.parse

from . import db, net, parse

_BASE = "https://www.customs.go.kr/kcs/na/ntt"
LIST_URL = _BASE + "/selectNttList.do"
VIEW_URL = _BASE + "/selectNttInfo.do"
_RETRIES = 3
_SLEEP = 1.0          # 详情间隔（防政府站限流）
_PAGE_SLEEP = 2.0     # 列表翻页间隔
_EMPTY_SHELL = 2000   # 令牌失效时返回 ~1.7KB 空壳页

# 标题形态（兼容 2019 至今新旧多代：旬度、数字括号式、月度/年度混排、无年份式）
_BASIS_TAIL = r"(?:\s*[\[(]\s*(잠정치|확정치)\s*[\])]\s*|\s+(잠정치|확정치)\s*)?\s*$"
_T_RANGE = re.compile(
    r"['‘’`′]?(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일\s*[~∼～]\s*"
    r"(?:(\d{1,2})\s*월\s*)?(\d{1,2})\s*일\s*(?:월간\s*)?수출입\s*(?:현황|동향)"
    + _BASIS_TAIL)
_T_RANGE_NUM = re.compile(
    r"['‘’`′]?(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*(?:월간\s*)?수출입\s*"
    r"(?:현황|동향)\s*\(\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*[~∼～]\s*"
    r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*\)")
_T_MONTH = re.compile(
    r"['‘’`′]?(\d{2}|\d{4})\s*년\s*"
    r"(?:(\d{1,2})\s*월(?:\s*(?:월간|및\s*연간))?|연간\s*및\s*(\d{1,2})\s*월)?\s*"
    r"수\s*출\s*입\s*(?:현황|동향)" + _BASIS_TAIL)
_T_NUM_BARE = re.compile(
    r"^\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*[~∼～\-]\s*(\d{1,2})\s*일?\s*"
    r"수\s*출\s*입\s*(?:현황|동향)" + _BASIS_TAIL)
_T_MONTH_BARE = re.compile(
    r"^\s*(\d{1,2})\s*월\s*(?:월간\s*)?수\s*출\s*입\s*(?:현황|동향)" + _BASIS_TAIL)


def _fetch(url, timeout=30):
    return net.fetch(url, headers={"Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8"},
                     timeout=timeout, retries=_RETRIES, backoff=2)


def _norm_year(s):
    y = int(s)
    return y + 2000 if y < 100 else y


def _seg_of(d2, allow_month=False):
    if d2 <= 10:
        return "P1"
    if d2 <= 20:
        return "P2"
    return "M" if (allow_month and d2 >= 28) else "P3"


def _basis_of(*groups):
    b = next((g for g in groups if g), "잠정치")
    return "final" if b == "확정치" else "prelim"


def _parse_title(title):
    """→ (period, seg, basis, start_day, end_day) 或 None。"""
    title = title.strip()
    if m := _T_RANGE_NUM.match(title):
        y, mo, d1, d2 = _norm_year(m.group(1)), int(m.group(2)), int(m.group(4)), int(m.group(6))
        if 1 <= mo <= 12 and 1 <= d1 <= 31 and 1 <= d2 <= 31:
            return (f"{y:04d}-{mo:02d}-{d2:02d}", _seg_of(d2, allow_month=True), "prelim", d1, d2)
        return None
    if m := _T_RANGE.match(title):
        y, mo, d1, d2 = _norm_year(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(5))
        if 1 <= mo <= 12 and 1 <= d1 <= 31 and 1 <= d2 <= 31:
            return (f"{y:04d}-{mo:02d}-{d2:02d}", _seg_of(d2), _basis_of(m.group(6), m.group(7)), d1, d2)
        return None
    if m := _T_MONTH.match(title):
        y = _norm_year(m.group(1))
        mo = int(m.group(2) or m.group(3) or 12)
        if 1 <= mo <= 12:
            return (parse.month_end(y, mo), "M", _basis_of(m.group(4), m.group(5)), 1, 31)
    return None


def _parse_title_partial(title):
    """无年份标题 → (month, seg, basis, d1, d2|None) 或 None（年份由详情页发布日反推）。"""
    title = title.strip()
    if m := _T_NUM_BARE.match(title):
        mo, d1, d2 = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d1 <= 31 and 1 <= d2 <= 31:
            return (mo, _seg_of(d2, allow_month=True), _basis_of(m.group(4), m.group(5)), d1, d2)
        return None
    if m := _T_MONTH_BARE.match(title):
        mo = int(m.group(1))
        if 1 <= mo <= 12:
            return (mo, "M", _basis_of(m.group(2), m.group(3)), 1, None)
    return None


def _year_from_pub(pub_date, month):
    """发布日(YYYY-MM-DD)与标题月 → 数据年（12 月报于次年 1 月发回退上年）。"""
    if not pub_date:
        return None
    py, pm = int(pub_date[:4]), int(pub_date[5:7])
    if pm == month or pm == month % 12 + 1:
        return py - 1 if (month == 12 and pm == 1) else py
    return None


def _list_page(page):
    """列表页 → ([(nttSn, nttSnUrl, title), ...], 最旧日期)。"""
    url = LIST_URL + "?" + urllib.parse.urlencode(
        {"bbsId": "1362", "mi": "2891", "currPage": str(page)})
    html = _fetch(url)
    out = []
    for m in re.finditer(r'<a\s[^>]*class="nttInfoBtn"[^>]*>', html):
        tag = m.group(0)
        d_id = re.search(r'data-id="(\d+)"', tag)
        d_url = re.search(r'data-url="([a-f0-9]+)"', tag)
        t = re.search(r'title="([^"]+)"', tag)
        if d_id and d_url and t:
            out.append((d_id.group(1), d_url.group(1), _html.unescape(t.group(1))))
    dates = re.findall(r'data-table="date">([\d.]+)<', html)
    return out, (dates[-1] if dates else None)


def _fetch_article(ntt_sn, ntt_url, title):
    """详情页 → dict(去脚本完整原文+发布日期) 或 None(空壳页)。"""
    url = VIEW_URL + "?" + urllib.parse.urlencode(
        {"bbsId": "1362", "mi": "2891", "nttSn": ntt_sn, "nttSnUrl": ntt_url})
    html = _fetch(url)
    if len(html) < _EMPTY_SHELL:
        return None
    pub = re.search(r"등록일</th>\s*<td>\s*(\d{4})\.(\d{2})\.(\d{2})", html)
    raw = parse.strip_scripts(html).strip()
    if not raw:
        return None
    return {
        "raw_content": raw,
        "title": title.strip(),
        "url": url,
        "pub_date": f"{pub.group(1)}-{pub.group(2)}-{pub.group(3)}" if pub else None,
    }


def run(conn, cfg, backfill=False):
    db.ensure_schema(conn)
    kc = (cfg or {}).get("koreacustoms") or {}
    start = kc.get("start", "2019-01-01")
    results = {"articles": 0, "failed": []}
    if backfill:
        known = set()
    else:
        known_flash = {f"{r[0]}|{r[1]}|{r[2]}" for r in conn.execute(
            "SELECT period, seg, basis FROM korea_flash")}
        known_arch = {r[0] for r in conn.execute(
            "SELECT item_key FROM text_archive WHERE source='korea_flash'")}
        known = known_flash | known_arch
    max_pages = 999999 if backfill else int(kc.get("pages_per_increment", 3))
    page, empty_streak, page_fail = 1, 0, 0
    while page <= max_pages:
        try:
            items, oldest = _list_page(page)
        except Exception as e:  # noqa: BLE001 页面失败冷却重试(限流态)
            page_fail += 1
            if page_fail >= 3:
                print(f"[koreacustoms] 列表第 {page} 页连续 {page_fail} 次"
                      f"失败({str(e)[:60]}),放弃本轮(幂等,重跑续采)")
                break
            print(f"[koreacustoms] 列表第 {page} 页异常,冷却 45s 重试"
                  f"({page_fail}/3): {str(e)[:60]}")
            time.sleep(45)
            continue
        page_fail = 0
        if not items:
            empty_streak += 1
            if empty_streak >= 3:
                if page == empty_streak and results["articles"] == 0:
                    raise RuntimeError(
                        f"koreacustoms 首页起连续 {empty_streak} 空页(板块改版守卫)"
                    )
                print(f"[koreacustoms] 连续 {empty_streak} 空页,停止(板块改版守卫)")
                break
            page += 1
            continue
        empty_streak = 0
        done_this_page = 0
        if not backfill and oldest and oldest.replace(".", "-")[:7] < start[:7]:
            items = []
        for ntt_sn, ntt_url, title in items:
            parsed = _parse_title(title)
            partial = _parse_title_partial(title) if not parsed else None
            if not parsed and not partial:
                continue
            if parsed:
                period, seg, basis, _d1, _d2 = parsed
                item_key = f"{period}|{seg}|{basis}"
                if item_key in known:
                    continue
            try:
                art = _fetch_article(ntt_sn, ntt_url, title)
            except Exception as e:  # noqa: BLE001
                results["failed"].append(f"{title[:30]}: {e}")
                continue
            net.polite_sleep(_SLEEP)
            if not art:
                results["failed"].append(f"{title[:30]}: 空壳页(<{_EMPTY_SHELL}B)")
                continue
            if partial:
                pmo, pseg, pbasis, _pd1, pd2 = partial
                y = _year_from_pub(art.get("pub_date"), pmo)
                if y is None:
                    results["failed"].append(
                        f"{title[:30]}: 등록일({art.get('pub_date')})与月({pmo})不匹配")
                    continue
                period = (parse.month_end(y, pmo) if (pseg == "M" and pd2 is None)
                          else f"{y:04d}-{pmo:02d}-{pd2:02d}")
                item_key = f"{period}|{pseg}|{pbasis}"
                if item_key in known:
                    continue
            now = time.strftime("%Y-%m-%d %H:%M")
            db.upsert_text_archive(
                conn, "korea_flash", item_key, art["raw_content"],
                art["url"], now, art["title"])
            conn.commit()
            known.add(item_key)
            results["articles"] += 1
            done_this_page += 1
        if backfill and oldest and oldest.replace(".", "-") < start:
            print(f"[koreacustoms] 回填到达起点 {start}(第 {page} 页最旧 {oldest}),停止")
            break
        if not backfill and done_this_page == 0 and page >= 2:
            break
        page += 1
        net.polite_sleep(_PAGE_SLEEP)
    mode = "回填" if backfill else "增量"
    print(f"[koreacustoms] {mode}完成: 归档 {results['articles']} 篇原文(待 tp-extract 提取);"
          f"失败 {len(results['failed'])} 篇")
    for f in results["failed"][:5]:
        print(f"  ✗ {f}")
    return results
