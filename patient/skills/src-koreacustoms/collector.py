"""韩国关税厅(KCS)旬度/月度进出口快报采集器。

采集公告列表与详情页（bbsId=1362, mi=2891），解析 10日/20日/全月（暂定/确定）
进出口金额、同比、贸易收支、日均出口同比与半导体亮点，写入 korea_flash；
增量结束自动运行 Google News 韩文 RSS 外部交叉验证，写入 korea_verify。
"""
import html as html_mod
import re
import time
import urllib.parse
from datetime import date as _date, timedelta as _td

from . import db, net, news_verify, parse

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
    r"['’`′]?(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일\s*[~∼～]\s*"
    r"(?:(\d{1,2})\s*월\s*)?(\d{1,2})\s*일\s*(?:월간\s*)?수출입\s*(?:현황|동향)"
    + _BASIS_TAIL)
_T_RANGE_NUM = re.compile(
    r"['’`′]?(\d{2}|\d{4})\s*년\s*(\d{1,2})\s*월\s*(?:월간\s*)?수출입\s*"
    r"(?:현황|동향)\s*\(\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*[~∼～]\s*"
    r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*\)")
_T_MONTH = re.compile(
    r"[‘’`′]?(\d{2}|\d{4})\s*년\s*"
    r"(?:(\d{1,2})\s*월(?:\s*(?:월간|및\s*연간))?|연간\s*및\s*(\d{1,2})\s*월)?\s*"
    r"수\s*출\s*입\s*(?:현황|동향)" + _BASIS_TAIL)
_T_NUM_BARE = re.compile(
    r"^\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*[~∼～\-]\s*(\d{1,2})\s*일?\s*"
    r"수\s*출\s*입\s*(?:현황|동향)" + _BASIS_TAIL)
_T_MONTH_BARE = re.compile(
    r"^\s*(\d{1,2})\s*월\s*(?:월간\s*)?수\s*출\s*입\s*(?:현황|동향)" + _BASIS_TAIL)


def _flow_re(kw, tail):
    return re.compile(kw + r"\s*(?:이|은|는)?\s*" + tail)


# 正文数值句式（去标签+空格归一后，四代模板全兼容；符号仅取 증가/감소 词）
_PCT_TAIL = r"(?:[△+]\s*)?([\d\.]+)\s*%\s*(?:\([^)]{0,40}\)\s*)?(증가|감소)"
_NEW_TAIL = r"([\d,\.]+)\s*억\s*달러\s*(?:으)?로\s*(?:전년\s*동기\s*대비\s*)?" + _PCT_TAIL
_PF_TAIL = _PCT_TAIL + r"(?:\s*한)?\s*([\d,\.]+)\s*억\s*달러"
_T_EXP_NEW, _T_IMP_NEW = _flow_re(r"수\s*출", _NEW_TAIL), _flow_re(r"수\s*입", _NEW_TAIL)
_T_EXPV, _T_IMPV = _flow_re(r"수\s*출", r"([\d,\.]+)\s*억\s*달러"), _flow_re(r"수\s*입", r"([\d,\.]+)\s*억\s*달러")
_T_EXP_PF, _T_IMP_PF = _flow_re(r"수\s*출", _PF_TAIL), _flow_re(r"수\s*입", _PF_TAIL)
_T_OLD = re.compile(
    r"전\s*년\s*동기\s*대비\s*수\s*출\s*" + _PCT_TAIL
    + r"[^%;]{0,100}?수\s*입\s*" + _PCT_TAIL)
_T_OLD2 = re.compile(
    r"전\s*년\s*동기\s*대비\s*수\s*출\s*(?:은|는|이|가)?\s*\(?\s*(?:[△+]\s*)?"
    r"([\d\.]+)\s*%\s*\)?\s*(?:\([^)]{0,60}\)\s*)?[,，]?\s*"
    r"수\s*입\s*(?:은|는|이|가)?\s*\(?\s*(?:[△+]\s*)?"
    r"([\d\.]+)\s*%\s*\)?\s*(?:\([^)]{0,60}\)\s*)?(?:모두\s*)?(증가|감소)")


def _norm(text):
    """实体解码 + 空白折叠 + 拆散数字/单位归一。"""
    text = re.sub(r"[\xa0\s]+", " ", html_mod.unescape(text))
    text = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", text)
    text = re.sub(r"(\d)\s*,\s*(\d)", r"\1\2", text)
    return text.replace("달 러", "달러")


def _fetch(url, timeout=30):
    return net.fetch(url, timeout=timeout, retries=_RETRIES, backoff=2)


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
    """列表页 → ([(nttSn, nttSnUrl, title), ...], 最旧日期, 最新日期)。"""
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
            out.append((d_id.group(1), d_url.group(1), t.group(1)))
    dates = re.findall(r'data-table="date">([\d.]+)<', html)
    return out, (dates[-1] if dates else None), (dates[0] if dates else None)


def _eok(s):
    return float(s.replace(",", "")) * 100.0


def _parse_body(text):
    """去标签正文 → 数值 dict 或 None（四代句式按序尝试 + 衍生三列）。"""
    text = _norm(text)
    sgn = {"증가": 1.0, "감소": -1.0}
    m_e = _T_EXP_NEW.search(text)
    m_i = _T_IMP_NEW.search(text, m_e.end() if m_e else 0)
    if m_e and m_i:
        exp_usd, exp_yoy = _eok(m_e.group(1)), sgn[m_e.group(3)] * float(m_e.group(2))
        imp_usd, imp_yoy = _eok(m_i.group(1)), sgn[m_i.group(3)] * float(m_i.group(2))
        anchors = [m_e, m_i]
    else:
        m_o, m_o2 = _T_OLD.search(text), _T_OLD2.search(text)
        m_ve = _T_EXPV.search(text)
        m_vi = _T_IMPV.search(text, m_ve.end() if m_ve else 0)
        m_pe = _T_EXP_PF.search(text)
        m_pi = _T_IMP_PF.search(text, m_pe.end() if m_pe else 0)
        if m_o and m_ve and m_vi:
            exp_usd, exp_yoy = _eok(m_ve.group(1)), sgn[m_o.group(2)] * float(m_o.group(1))
            imp_usd, imp_yoy = _eok(m_vi.group(1)), sgn[m_o.group(4)] * float(m_o.group(3))
            anchors = [m_o, m_ve, m_vi]
        elif m_o2 and m_ve and m_vi:
            exp_usd, exp_yoy = _eok(m_ve.group(1)), sgn[m_o2.group(3)] * float(m_o2.group(1))
            imp_usd, imp_yoy = _eok(m_vi.group(1)), sgn[m_o2.group(3)] * float(m_o2.group(2))
            anchors = [m_o2, m_ve, m_vi]
        elif m_pe and m_pi:
            exp_usd, exp_yoy = _eok(m_pe.group(3)), sgn[m_pe.group(2)] * float(m_pe.group(1))
            imp_usd, imp_yoy = _eok(m_pi.group(3)), sgn[m_pi.group(2)] * float(m_pi.group(1))
            anchors = [m_pe, m_pi]
        else:
            return None
    balance = dayavg = semis = None
    if mb := re.search(r"무역수지\s*(?:는)?\s*([\d\,\.]+)\s*억\s*달러\s*(흑자|적자)", text):
        balance = _eok(mb.group(1)) * (-1.0 if mb.group(2) == "적자" else 1.0)
    if md := re.search(r"일\s*평\s*균\s*수\s*출\s*액[^%;]{0,240}?([\d\.]+)\s*%\s*"
                       r"(?:\([^)]{0,40}\)\s*)?(증가|감소)", text):
        dayavg = sgn[md.group(2)] * float(md.group(1))
    if ms := (re.search(r"반도체\s*\(?수출\s*\)?\s*\(?([\d\,\.]+)\s*억\s*달러", text)
              or re.search(r"반도체\s*\(([\d\,\.]+)\s*억\s*달러", text)):
        semis = _eok(ms.group(1))
    return {
        "exp_usd": exp_usd, "exp_yoy": exp_yoy,
        "imp_usd": imp_usd, "imp_yoy": imp_yoy,
        "balance_usd": balance, "dayavg_exp_yoy": dayavg, "semis_usd": semis,
        "content": text[max(0, min(a.start() for a in anchors) - 150):
                        max(a.end() for a in anchors) + 2000],
    }


def _fetch_article(ntt_sn, ntt_url, title):
    """详情页 → dict(数值+正文留档+发布日期) 或 None(无数值/空壳页)。"""
    url = VIEW_URL + "?" + urllib.parse.urlencode(
        {"bbsId": "1362", "mi": "2891", "nttSn": ntt_sn, "nttSnUrl": ntt_url})
    html = _fetch(url)
    if len(html) < _EMPTY_SHELL:
        return None
    body = _parse_body(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)))
    if not body:
        return None
    pub = re.search(r"등록일</th>\s*<td>\s*(\d{4})\.(\d{2})\.(\d{2})", html)
    return {
        **body,
        "title": title.strip(),
        "url": url,
        "pub_date": f"{pub.group(1)}-{pub.group(2)}-{pub.group(3)}" if pub else None,
    }


def run(conn, cfg, backfill=False):
    kc = cfg.get("koreacustoms") or {}
    start = kc.get("start", "2019-01-01")
    results = {"articles": 0, "rows": 0, "failed": []}
    known = {(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT period, seg, basis FROM korea_flash")}
    max_pages = 999999 if backfill else int(kc.get("pages_per_increment", 3))
    page, empty_streak, page_fail = 1, 0, 0
    while page <= max_pages:
        try:
            items, oldest, _newest = _list_page(page)
        except Exception as e:  # noqa: BLE001 页面失败冷却重试(限流态)
            page_fail += 1
            if page_fail >= 3:
                print(f"[koreacustoms] 列表第 {page} 页连续 {page_fail} 次"
                      f"失败({str(e)[:60]}),放弃本轮(幂等,重跑续采)")
                break
            print(f"[koreacustoms] 列表第 {page} 页失败,冷却 45s 重试"
                  f"({page_fail}/3): {str(e)[:60]}")
            time.sleep(45)
            continue
        page_fail = 0
        if not items:
            empty_streak += 1
            if empty_streak >= 3:
                print(f"[koreacustoms] 连续 {empty_streak} 空页,停止(板块改版守卫)")
                break
            page += 1
            continue
        empty_streak = 0
        done_this_page = 0
        for ntt_sn, ntt_url, title in items:
            parsed = _parse_title(title)
            partial = _parse_title_partial(title) if not parsed else None
            if not parsed and not partial:
                continue
            if not backfill and oldest and oldest[:7] < start[:7]:
                continue
            if parsed:
                period, seg, basis, d1, d2 = parsed
                if (period, seg, basis) in known:
                    continue
            try:
                art = _fetch_article(ntt_sn, ntt_url, title)
            except Exception as e:  # noqa: BLE001
                results["failed"].append(f"{title[:30]}: {e}")
                continue
            time.sleep(_SLEEP)
            if not art:
                continue
            if partial:
                pmo, pseg, pbasis, pd1, pd2 = partial
                y = _year_from_pub(art.get("pub_date"), pmo)
                if y is None:
                    results["failed"].append(
                        f"{title[:30]}: 등록일({art.get('pub_date')})与月({pmo})不匹配")
                    continue
                if pseg == "M" and pd2 is None:
                    period, d1, d2 = parse.month_end(y, pmo), 1, 31
                else:
                    period, d1, d2 = f"{y:04d}-{pmo:02d}-{pd2:02d}", pd1, pd2
                seg, basis = pseg, pbasis
                if (period, seg, basis) in known:
                    continue
            n = db.upsert_many(
                conn, "korea_flash",
                ["period", "seg", "basis", "start_day", "end_day", "exp_usd",
                 "exp_yoy", "imp_usd", "imp_yoy", "balance_usd",
                 "dayavg_exp_yoy", "semis_usd", "title", "url", "content"],
                [(period, seg, basis, d1, d2, art["exp_usd"], art["exp_yoy"],
                  art["imp_usd"], art["imp_yoy"], art["balance_usd"],
                  art["dayavg_exp_yoy"], art["semis_usd"],
                  art["title"], art["url"], art["content"])])
            conn.commit()
            known.add((period, seg, basis))
            results["articles"] += 1
            results["rows"] += n
            done_this_page += 1
        if backfill and oldest and oldest.replace(".", "-") < start:
            print(f"[koreacustoms] 回填到达起点 {start}(第 {page} 页最旧 {oldest}),停止")
            break
        if not backfill and done_this_page == 0 and page >= 2:
            break
        page += 1
        time.sleep(_PAGE_SLEEP)
    mode = "回填" if backfill else "增量"
    print(f"[koreacustoms] {mode}完成:{results['articles']} 篇公告 / "
          f"{results['rows']} 行写入;失败 {len(results['failed'])} 篇")
    for f in results["failed"][:5]:
        print(f"  ✗ {f}")
    if not backfill:
        try:
            verify_pending(conn, cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[koreacustoms] 外部验证轮异常(不影响入库): {e}")
    return results


# ==================== 外部交叉验证(Google News RSS) ====================
_V_TOL_EOK = 2.0    # 억 级数值容差
_V_TOL_YOY = 0.3    # 百分比容差


def _verify_titles(queries, proxy=None, timeout=12, *,
                   hl="ko", gl="KR", ceid="KR:ko"):
    return news_verify.fetch_titles(
        queries, proxy=proxy, timeout=timeout, hl=hl, gl=gl, ceid=ceid)


def _verify_one(row, proxy=None):
    period, seg, basis, d1, d2, exp_usd, exp_yoy, semis_usd = row
    m = int(period[5:7])
    vq = f"{m}월 수출 {exp_usd / 100.0:.0f}억 달러" if exp_usd else None
    if seg in ("P1", "P2"):
        neutral = [f"{m}월 {d1}~{d2}일 수출", f"관세청 수출입 현황 {m}월 {d1}일"]
    else:
        neutral = [f"{m}월 수출입 {'잠정치' if basis == 'prelim' else '확정치'}",
                   f"관세청 {m}월 수출입"]
    queries = ([neutral[0], vq] + neutral[1:]) if vq else neutral
    hit_val = hit_semis = hit_yoy = False
    near_miss = evidence = dom = None
    for q in queries:
        items = _verify_titles([q], proxy)
        if items is None:
            return "unreachable", None, None
        for title, d in items:
            ok = False
            for num in re.findall(r"(\d[\d,\.]*)\s*억\s*(?:달러|弗)", title):
                v = float(num.replace(",", ""))
                if exp_usd is not None and abs(v - exp_usd / 100.0) <= _V_TOL_EOK:
                    hit_val = ok = True
                elif (semis_usd is not None and "반도체" in title
                      and abs(v - semis_usd / 100.0) <= _V_TOL_EOK):
                    hit_semis = ok = True
                elif (vq and q == vq and exp_usd
                      and abs(v - exp_usd / 100.0) > _V_TOL_EOK
                      and 0.75 <= v / (exp_usd / 100.0) <= 1.25
                      and near_miss is None):
                    near_miss = (title[:180], v, d or "?")
            for num, w in re.findall(r"(\d[\d\.]*)\s*%\s*(증가|감소|↑|↓)", title):
                s = 1.0 if w in ("증가", "↑") else -1.0
                if exp_yoy is not None and abs(s * float(num) - exp_yoy) <= _V_TOL_YOY:
                    hit_yoy = ok = True
            if ok and not evidence:
                evidence, dom = title[:180], (d or "?")
        if hit_val or hit_yoy:
            break
        time.sleep(0.8)
    if hit_val or hit_yoy:
        return "verified", evidence, dom
    if hit_semis:
        return "semis_only", evidence, dom
    if near_miss:
        return ("mismatch",
                f"媒体 {near_miss[1]:.0f}억 vs 库内 {exp_usd / 100.0:.0f}억:"
                f"{near_miss[0]}", near_miss[2])
    return "none", None, None


def verify_pending(conn, cfg=None, days=None):
    """窗口内尚未 verified 的期 → 检索比对入 korea_verify(已 verified 锁存不重验)。"""
    kc = (cfg or {}).get("koreacustoms") or {}
    proxy = kc.get("proxy") or None
    days = int(kc.get("verify_days", 130)) if days is None else days
    cutoff = (_date.today() - _td(days=days)).isoformat()
    done = {tuple(r) for r in conn.execute(
        "SELECT period, seg, basis FROM korea_verify WHERE verdict='verified'")}
    rows = conn.execute(
        "SELECT period, seg, basis, start_day, end_day, exp_usd, exp_yoy, "
        "semis_usd FROM korea_flash WHERE period >= ? ORDER BY period DESC",
        (cutoff,)).fetchall()
    todo = [r for r in rows if tuple(r[:3]) not in done]
    news_verify.run_verify(
        conn, tag="koreacustoms", table="korea_verify",
        key_cols=("period", "seg", "basis"), todo=todo,
        verify_fn=lambda r: (r[:3], _verify_one(r, proxy)),
        label_fn=lambda r: f"{r[0]} {r[1]}/{r[2]}",
        unit="期", lang="韩文",
        extra_labels={"semis_only": "△ 仅半导体命中"})
