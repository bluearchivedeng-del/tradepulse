"""韩国产业通商资源部(MOTIE)月度《수출입동향》——韩国板块·国别×商品月度结构。

与 koreacustoms(关税厅旬度总量)互补:旬报只有总量,MOTIE 月报(次月
1-2 日发布上月확정치)在 **HTML 正文**里带完整结构表,2026-11-07 实测
全部可正则解析,无需碰 PDF 附件:
- 총괄:出口/进口总额+同比+贸易收支+工作日日均口径;
- **9 대 주요지역별 수출表**(중국/미국/일본/인도/아세안/EU(27)/중남미/
  중동/CIS,值+YoY);
- **20 품목별 수출表**(반도체/디스플레이/무선통신기기/컴퓨터/자동차/
  자동차부품/선박/석유제품/석유화학/이차전지/일반기계/전기기기/철강/
  비철금속/농수산식품/화장품/생활용품/섬유/가전/바이오헬스);
- **對중국/對미국 1-25 日分商品明细**(例 2026-08:对华半导体 134억
  +320%,对美计算机 29억 +1040%——"韩国芯片→中国加工→对美出口"
  转口三角的直接证据链)。

端点(2026-11-07 实测判例):列表
`https://www.motir.go.kr/kor/article/ATCL3f49a5a8c?pageIndex=N`(10 篇/页,
板块混发 MOTIE 全部新闻稿——正文没有"NN년 N월 수출은"句式的自然跳过);
详情 `/kor/article/ATCL3f49a5a8c/{id}/view`(**无需令牌**,直连 200)。
月份从正文"'26.8월 수출은"自识别,非贸易稿解析失败即跳过。
表结构判例:품목表是"标签行+数值行"分组排布(7+7+6),按顺序 zip;
地区表 YoY 行在数值行之后;△=负。
数值:억 달러(亿美元)→USD 百万;YoY 带符号。落表 korea_motie
(month, kind, name, value_usd, yoy),kind∈total/item/region/cn_item/us_item。
"""
import re
import time
import urllib.parse
import urllib.request

from . import db

BOARD = "https://www.motir.go.kr/kor/article/ATCL3f49a5a8c"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_RETRIES = 3
_SLEEP = 0.8

_ITEMS = ["반도체", "디스플레이", "무선통신기기", "컴퓨터", "자동차",
          "자동차부품", "선박", "석유제품", "석유화학", "이차전지",
          "일반기계", "전기기기", "철강", "비철금속", "농수산식품",
          "화장품", "생활용품", "섬유", "가전", "바이오헬스"]
_REGIONS = ["중국", "미국", "일본", "인도", "아세안", "EU", "중남미",
            "중동", "CIS"]
# 對중국/對미국 明细里出现过的商品名(短名,与 _ITEMS 不同源)
_CN_US_ITEMS = ["반도체", "석유화학", "무선통신", "일반기계", "DP",
                "디스플레이", "컴퓨터", "자동차", "석유제품", "철강",
                "이차전지", "전기기기", "선박"]


def _fetch(url):
    last_err = None
    for attempt in range(1, _RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.read().decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            last_err = e
            if attempt < _RETRIES:
                time.sleep(attempt * 3)
    raise last_err


def _text(html):
    t = re.sub(r"<[^>]+>", " ", html)
    t = t.replace("&nbsp;", " ").replace("&middot;", "·")
    return re.sub(r"\s+", " ", t)


def _sgn(v, neg=False):
    return -float(v) if neg else float(v)


def _parse_month(text):
    m = re.search(r"‘(\d{2})\s*.\s*(\d{1,2})\s*월\s*수출", text) or \
        re.search(r"(\d{2})\s*\.\s*(\d{1,2})\s*월\s*수출은", text)
    if not m:
        return None
    y, mo = 2000 + int(m.group(1)), int(m.group(2))
    if not 1 <= mo <= 12:
        return None
    return f"{y:04d}-{mo:02d}"


def _parse_article(html):
    """→ [(kind, name, value_usd, yoy), ...] 或 None(非贸易稿)。"""
    text = _text(html)
    month = _parse_month(text)
    if not month:
        return None, None
    rows = []
    # 총괄:"수출은 X% 증가한 N억 달러, 수입은 Y% 증가한 M억 달러"
    m = re.search(
        r"수출은\s*전년\s*동월\s*대비\s*([\d\.]+)\s*%\s*(증가|감소)한"
        r"\s*([\d\,\.]+)\s*억\s*달러\s*,\s*수입은\s*([\d\.]+)\s*%\s*(증가|감소)한"
        r"\s*([\d\,\.]+)\s*억\s*달러", text)
    if not m:
        return None, None  # 识别出月份但无총괄句式=结构改版,判失败
    rows.append(("total", "exp",
                 float(m.group(3).replace(",", "")) * 100.0,
                 _sgn(m.group(1), m.group(2) == "감소")))
    rows.append(("total", "imp",
                 float(m.group(6).replace(",", "")) * 100.0,
                 _sgn(m.group(4), m.group(5) == "감소")))
    mb = re.search(r"무역수지는?\s*([\d\,\.]+)\s*억\s*달러\s*(흑자|적자)", text)
    if mb:
        v = float(mb.group(1).replace(",", "")) * 100.0
        rows.append(("total", "balance",
                     v if mb.group(2) == "흑자" else -v, None))
    # 품목表:标签行+数值行分组(zip by order)。锚点判例:表头标记为
    # "【 증감률 (%) 】 반도체 디스플레이 …"(去标签归一后);值括号内
    # 正值带 +( (+209) )、负值带 △,都要容;表尾合计行"전체 983 +69"
    # 的"전체 N"会被误当截断点(전체 同时是末行标签),改用固定 700 字
    # 窗口——表体实测约 600 字,窗外尾部"N (IT)/( '26.8월 )"等垃圾对
    # 不匹配值正则,天然过滤;词表长词优先(자동차부품 含 자동차)
    i0 = text.find("증감률 (%) 】 반도체")
    seg = text[i0:i0 + 700] if i0 >= 0 else ""
    if seg:
        vocab = sorted(_ITEMS, key=len, reverse=True)
        # 顺序扫描配对:品名入队,值对出队——表体是"标签串…数值串…"
        # 交替,而表尾解说段的孤立品名后面跟" (62.4억 달러…"(非纯
        # 数值括号)不会出队,天然免疫尾部垃圾(2026-11-07 实测判例)
        token_re = re.compile(
            "(" + "|".join(vocab) + r")"
            r"|([\d\,\.]+)\s*\(\s*(△?)\s*\+?\s*([\d\,\.]+)\s*\)")
        pending, got = [], []
        for m in token_re.finditer(seg):
            if m.group(1):
                pending.append(m.group(1))
            elif pending:
                name = pending.pop(0)
                got.append(("item", name,
                            float(m.group(2).replace(",", "")) * 100.0,
                            _sgn(m.group(4).replace(",", ""),
                                 m.group(3) == "△")))
        if len(got) >= 14:
            rows.extend(got)
        else:
            print(f"[koreamotie] {month} 품목表配对不足({len(got)} 项),"
                  f"跳过商品表")
    # 지역表:数值行(裸数字)+ 증감률 行
    # 2026-11-17 外部评审 Q9 护栏:裸数字按固定顺序 zip 是位置耦合——
    # 表头一旦插行/改列序会整表顺延错位且不报错(把美国的值赋给东盟)。
    # 先断言 9 地区名在窗口内的出现顺序与预设一致,不一致即弃表告警。
    i1 = text.find("주요지역별 수출액")
    seg1 = text[i1:i1 + 700] if i1 >= 0 else ""
    if seg1:
        _pos = [seg1.find(n) for n in _REGIONS]
        _found = [p for p in _pos if p >= 0]
        if (len(_found) != len(_REGIONS)
                or _found != sorted(_found)):
            print(f"[koreamotie] {month} 지역表地区名序与预设不符"
                  f"({_pos}),跳过地区表(位置耦合护栏)")
        else:
            vs = re.findall(r"(?<![\d\.])(\d{1,4})(?![\d\.%])", seg1)
            yoys = re.findall(r"\(\s*(△?)\s*\+?\s*([\d\,\.]+)\s*\)", seg1)
            for name, v, (neg, y) in zip(_REGIONS, vs[1:10], yoys[1:10]):
                rows.append(("region", name, float(v) * 100.0,
                             _sgn(y, neg)))
    # 對중국 / 對미국 1-25일 明细。判例(2026-11-07 10월 실측):明细段
    # 只有 ~90 字,固定 220 字窗口会越过段尾把下一段(대미국)的同类品
    # 名值对也抓进来,INSERT OR REPLACE 令后值覆盖前值(半导体 148→58
    # 事故)——窗口必须以下一段"대XX 수출"为界
    for tag, kind in [("대중국", "cn_item"), ("대미국", "us_item")]:
        m2 = re.search(
            tag + r"\s*수출액\s*\(\s*억\s*달러\s*,\s*%\s*\)\s*:\s*"
            r"(.*?)(?=대\w+\s*수출|$)", text)
        if m2:
            for name, v, neg, y in re.findall(
                    "(" + "|".join(_CN_US_ITEMS) + r")\s+([\d\,\.]+)\s*"
                    r"\(\s*(△?)\s*\+?\s*([\d\,\.]+)\s*\)", m2.group(1)):
                rows.append((kind, name,
                             float(v.replace(",", "")) * 100.0,
                             _sgn(y.replace(",", ""), neg)))
    # 對中/對美 月度总额句(2026-11-08 补:"대(對)중국 수출 (N억 달러,
    # +X%)"——1-25일 窗口口径的当月国别总额,作 2026 国别月表数据源)
    for tag, kind in [("중국", "cn_total"), ("미국", "us_total")]:
        mc = re.search(
            r"\(\s*對\s*\)\s*" + tag + r"\s*수출\s*\(\s*([\d\,\.]+)\s*억\s*달러"
            r"\s*,\s*\+?\s*(△?[\d\.]+)\s*%", text)
        if mc:
            rows.append((kind, "exp",
                         float(mc.group(1).replace(",", "")) * 100.0,
                         _sgn(mc.group(2).replace(",", ""),
                              mc.group(2).startswith("△"))))
    # 【수입】节(2026-11-08 判例:**纯散文,无分国别进口表**——"自中国
    # 进口"全文零出现,地区/對中表都是出口侧)。可解析:能源/非能源
    # 进口额+同比(imp_total)、散点品目值句"품목 (N억 달러, ±X%)"
    # (imp_item,每月只列涨跌居前者)、原油倒装句(X% 증가한 N억 달러)
    i2, j2 = text.find("【 수입 】"), text.find("【 수지 】")
    seg2 = text[i2:j2] if (i2 >= 0 and j2 > i2) else ""
    if seg2:
        for pat, nm in [
                (r"에너지\s*수입은?\s*\(\s*([\d\,\.]+)\s*억\s*달러\s*\)"
                 r"[^%;]{0,30}?([\d\.]+)\s*%\s*(증가|감소)", "에너지"),
                (r"에너지\s*외\s*수입\s*\(\s*([\d\,\.]+)\s*억\s*달러\s*\)"
                 r"[^%;]{0,30}?([\d\.]+)\s*%\s*(증가|감소)", "에너지 외")]:
            mm = re.search(pat, seg2)
            if mm:
                rows.append(("imp_total", nm,
                             float(mm.group(1).replace(",", "")) * 100.0,
                             _sgn(mm.group(2), mm.group(3) == "감소")))
        for nm, v, neg, y in re.findall(
                r"([가-힣]{2,12})\s*\(\s*([\d\,\.]+)\s*억\s*달러\s*,\s*"
                r"(△?)\s*\+?\s*([\d\,\.]+)\s*%\s*\)", seg2):
            if nm in ("에너지", "달러"):
                continue
            rows.append(("imp_item", nm,
                         float(v.replace(",", "")) * 100.0,
                         _sgn(y.replace(",", ""), neg == "△")))
        mo = re.search(r"원유.{0,160}?([\d\.]+)\s*%\s*(증가|감소)한\s*"
                       r"([\d\,\.]+)\s*억\s*달러", seg2)
        if mo:
            rows.append(("imp_item", "원유",
                         float(mo.group(3).replace(",", "")) * 100.0,
                         _sgn(mo.group(1), mo.group(2) == "감소")))
    return month, rows


def _list_ids(page):
    """→ [(id, title)]。列表页标题在 <a ...><i>标题</i></a>(判例实测),
    月度贸易稿标题恒含"수출입동향"——**先按标题预过滤再抓正文**,
    板块混发 MOTIE 全部新闻稿(~40 篇/月仅 1 篇贸易稿),逐篇抓不可行。"""
    html = _fetch(BOARD + "?" + urllib.parse.urlencode(
        {"pageIndex": str(page)}))
    pairs = re.findall(
        r"/kor/article/ATCL3f49a5a8c/(\d+)/view[^>]*>\s*<i>([^<]*)</i>",
        html)
    return [(aid, t.strip()) for aid, t in pairs]


def run(conn, cfg, backfill=False):
    km = cfg.get("koreamotie") or {}
    start = km.get("start", "2019-01")
    results = {"months": 0, "rows": 0, "skipped": 0}
    known = {r[0] for r in conn.execute(
        "SELECT DISTINCT month FROM korea_motie")}
    page, stop = 1, False
    max_pages = 999999 if backfill else int(km.get("pages_per_increment", 1))
    while page <= max_pages and not stop:
        try:
            ids = _list_ids(page)
        except Exception as e:  # noqa: BLE001
            print(f"[koreamotie] 列表第 {page} 页失败: {e}")
            break
        if not ids:
            break
        for aid, ttl in ids:
            if "수출입동향" not in ttl.replace(" ", ""):
                results["skipped"] += 1
                continue
            try:
                html = _fetch(f"{BOARD}/{aid}/view")
            except Exception as e:  # noqa: BLE001
                print(f"[koreamotie] 文章 {aid} 拉取失败: {str(e)[:60]}")
                continue
            time.sleep(_SLEEP)
            month, rows = _parse_article(html)
            if not month:
                results["skipped"] += 1
                continue
            if month in known:
                continue  # 增量去重(幂等,已有月跳过)
            if month < start:
                stop = True
                break
            n = db.upsert_many(conn, "korea_motie",
                               ["month", "kind", "name", "value_usd", "yoy"],
                               [(month, k, nm, v, y)
                                for k, nm, v, y in rows])
            conn.commit()
            known.add(month)
            results["months"] += 1
            results["rows"] += n
            print(f"[koreamotie] {month} 解析 {len(rows)} 项写入 {n} 行")
        page += 1
        time.sleep(_SLEEP)
        if not backfill:
            break  # 增量只看第一页
    print(f"[koreamotie] {'回填' if backfill else '增量'}完成:"
          f"{results['months']} 月 / {results['rows']} 行"
          f"(跳过非贸易稿 {results['skipped']})")
    return results
