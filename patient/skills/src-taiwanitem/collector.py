"""台湾 MOF 月报品目级(Table 6/7/8/9)——〇.2 台湾板块品目层。

2026-11-12 品目管线:与 taiwan.py(Table 2 国别金额)同月页、同通道、
同发布节奏(每月 7-8 号上月初步值),把"台湾出口=金额"拆成品目×商品
×目的地三层,对位韩国板块的品目/商品两线:

- Table 6/7 出/进口按选定品目(~50 项 HS 标题级,含 IC/DRAM/SSD/
  晶圆/半导体设备/印刷电路/LCD 面板/计算机家族)→ tw_item(世界合计)
- Table 8/9 出/进口选定品目×国别矩阵(每 sheet 6 品目对×~40 国,
  **大陆与香港分行**=芯片腿"对大陆 IC 出口"直接可读)→ tw_item_partner
  (伙伴白名单 8 方:大陆/港/美/日/韩/越/新加坡/德)

端点与解析判例(2026-11-12 本机实测):
- **月页 30 张表全史同构**(2019-01 pub 通道→2026-09 service 通道);
  品目表旧月=.xls+.ods、新月=.xlsx+.ods——**一律走 .ods**:
  ①ODS 品目标签嵌套在 text:span 里,**必须深取(元素 .itertext())**,
  浅取 text:p 直接文本只得空标签(taiwan.py Table 2 浅取够用,品目表
  不够);②旧 .xls=BIFF8,biffread 的 SST 解析对本文件失效(串粘
  长度字节),弃用;③ODS/xlsx 同月并存(PK 头不能区分,zip namelist
  认 content.xml);
- T6/7 行布局两代漂移:2026=[标签,当月值,YoY,累计…]、2019=
  [标签,'',当月值,累计…]——**取标签后首个数值=当月值**通吃;
  文件含 2-4 张子表(标题 (1/2)(2/2)),逐 table 元素全walk;
- T8/9 矩阵:每 sheet 表头行 col0='Country',品目标签在奇数列
  (1,3,5,…),数据行 col0=国名、奇数列=当月/偶数列=累计;
  **行尾 col13 还有第二个国名列(打印版式),只认 col0**;
  **空标签列=官方未印标签的子品目列(实测 2026-09 sheet5 工业机器人/
  半导体晶棒设备两列),按"不猜测"判例跳过不入库**;
- 品目标签归一:空白折叠+去尾部'~'(no.8517~/no.851 两代写法);
  'Total' 行入库=对数锚(T6 Total↔partner_monthly exp_total);
- 单位 US$ 千(两代表头一致),入库 ×1000 存 USD;
- Comtrade 无台湾自报(reporter 490 全年份 0 行,2026-11-12 实测,
  韩国对照正常)——韩国管线的 Comtrade 裁判层台湾不存在,对数锚=
  T6 Total↔Table 2 总额 / T8 大陆列↔Table 2 Mainland China 行(月页
  内双表互验)+官方新闻稿。

纪律:沿用 taiwan.py(0.5s 间隔、3 次重试、代理、幂等覆盖重写);
增量=重刷库内最新月往前 2 个月(初步值修订自愈)。
"""
import re
import time
import zipfile
import xml.etree.ElementTree as ET

from . import db, taiwan
_HUB = taiwan._HUB
_SLEEP = taiwan._SLEEP
_date_from_title = taiwan._date_from_title
_http = taiwan._http
_hub_months = taiwan._hub_months
_shift = taiwan._shift

NS_T = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
NS_O = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"

# 月页目录行匹配:表号前缀 × 副标题(t6/7 与 t8/9 靠 'and Country' 区分)
_TABLES = [
    ("t6", re.compile(r"^Table 6\b"), "Selected Commodity", False, "X"),
    ("t7", re.compile(r"^Table 7\b"), "Selected Commodity", False, "M"),
    ("t8", re.compile(r"^Table 8\b"), "and Country", True, "X"),
    ("t9", re.compile(r"^Table 9\b"), "and Country", True, "M"),
]

# T8/9 伙伴白名单:匹配前缀 → 库内规范码(其余 ~30 国不入库)
_PARTNERS = [("Mainland China", "CHN"), ("Hong Kong", "HKG"),
             ("U.S.A.", "USA"), ("Japan", "JPN"), ("Korea", "KOR"),
             ("Viet", "VNM"), ("Singapore", "SGP"), ("Germany", "DEU")]


def _norm(s):
    """标签归一:空白折叠+去尾部'~'(两代 heading 号列写法)。"""
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s.rstrip("~").strip()


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("*", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _ods_tables(zbytes):
    """ODS 字节 → [每张子表的行列表];单元格含 covered(保持列对齐),
    标签深取 itertext,repeat 上限 200(行尾 16370 空列填充不展开)。"""
    with zipfile.ZipFile(__import__("io").BytesIO(zbytes)) as z:
        if "content.xml" not in z.namelist():
            raise ValueError("非 ODS(无 content.xml)")
        root = ET.fromstring(z.read("content.xml"))
    out = []
    for tb in root.iter(f"{{{NS_T}}}table"):
        rows = []
        for row in tb.iter(f"{{{NS_T}}}table-row"):
            vals = []
            for c in list(row):
                if c.tag.split("}")[1] not in ("table-cell",
                                               "covered-table-cell"):
                    continue
                v = c.get(f"{{{NS_O}}}value")
                if v is None:
                    # 多段落单元格(text:p×N)拼接须补空格,否则标签粘连
                    v = " ".join(c.itertext())
                rep = min(int(c.get(f"{{{NS_T}}}number-columns-repeated",
                                    "1")), 200)
                vals.extend([v.strip() if isinstance(v, str) else v] * rep)
            rows.append(vals)
        out.append(rows)
    return out


def _page_table_links(html, pat, keyword, want_country):
    """月页 → 指定表的下载链接(.ods 优先;通道两代判例由 _fetch_ods 处理)。"""
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        txt = re.sub(r"<[^>]+>", " ", tr)
        txt = re.sub(r"(&nbsp;|\s)+", " ", txt).strip()
        if not pat.match(txt):
            continue
        if (keyword not in txt) or (("and Country" in txt) != want_country):
            continue
        hrefs = re.findall(r'href="([^"]+)"', tr)
        hrefs = [h for h in hrefs
                 if re.search(r"(\.ods$|\.xls$|/eng/download/pub\d+$)", h)]
        return sorted(hrefs, key=lambda u: 0 if u.endswith(".ods") else 1)
    return []


def _fetch_ods(hrefs, cfg):
    """候选链接逐个尝试(pub 相对路径补主机/service 强制 https),
    PK 头+zip namelist 认 ODS;全败返回 None。"""
    for dl in hrefs:
        if dl.startswith("/"):
            dl = "https://www.mof.gov.tw" + dl
        dl = dl.replace("http://service.mof.gov.tw/",
                        "https://service.mof.gov.tw/", 1)
        try:
            data = _http(dl, binary=True, cfg=cfg)
            if data[:2] != b"PK":
                continue
            return _ods_tables(data)
        except Exception:  # noqa: BLE001
            continue
        finally:
            time.sleep(_SLEEP)
    return None


def _parse_t67(tables):
    """T6/7 → [(item, value)];标签后首个数值=当月值(两代通吃);
    子表间重复的表头/Total 只收一次。"""
    out, seen = [], set()
    skip = re.compile(r"^(Table|Selected Commodity|Unit|Year|Amount|"
                      r"Comparison|%|Sept|Jan|Feb|Mar|Apr|May|June|July|"
                      r"Aug|Sep|Oct|Nov|Dec)", re.I)
    for rows in tables:
        for row in rows:
            lab = _norm(row[0]) if row else ""
            if not lab or skip.match(lab) or lab in seen:
                continue
            v = next((x for x in row[1:12] if _num(x) is not None), None)
            if (v := _num(v)) is None:
                continue
            seen.add(lab)
            out.append((lab, v * 1000.0))
    return out


def _parse_t89(tables):
    """T8/9 → [(item, partner_code, value)];奇数列=当月,空标签列跳过。"""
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
            code = next((c for p, c in _PARTNERS
                         if lab0.startswith(p)), None)
            if not code:
                continue
            for i, item in labels.items():
                v = _num(row[i]) if i < len(row) else None
                if v is not None:
                    out.append((item, code, v * 1000.0))
    return out


def _month(conn, url, date_hint, cfg):
    """一个月页 → tw_item/tw_item_partner 入库;返回入库行数(0=缺表)。"""
    html = _http("https://www.mof.gov.tw" + url, cfg=cfg)
    date_m = _date_from_title(html) or date_hint
    if not date_m:
        return 0
    items, partners = [], []
    for _key, pat, kw, want_c, flow in _TABLES:
        tables = _fetch_ods(_page_table_links(html, pat, kw, want_c), cfg)
        if tables is None:
            return 0
        if want_c:
            partners += [(date_m, flow, it, p, v)
                         for it, p, v in _parse_t89(tables)]
        else:
            items += [(date_m, flow, it, v)
                      for it, v in _parse_t67(tables)]
    return _store(conn, date_m, items, partners)


def _store(conn, date_m, items, partners):
    if items:
        db.upsert_many(conn, "tw_item",
                       ["month", "flow", "item", "value_usd"], items)
    if partners:
        db.upsert_many(conn, "tw_item_partner",
                       ["month", "flow", "item", "partner", "value_usd"],
                       partners)
    conn.commit()
    return len(items) + len(partners)


def _direct_month(conn, date_m, cfg):
    """枢纽页未挂链时按期号直探 service 域四表(taiwan.py 2026-11-17
    同款判例:MOF 先传文件后挂枢纽页)。首表 404=未发布,整月返回 0;
    四表齐才算数,与月页通道同构入库。"""
    per = (int(date_m[:4]) - 1911) * 100 + int(date_m[5:7])
    base = ("https://service.mof.gov.tw/public/Data/statistic/trade/"
            f"monthly_e/{per}/")
    items, partners = [], []
    for _key, pat, kw, want_c, flow in _TABLES:
        tn = {"t6": "060", "t7": "070", "t8": "080", "t9": "090"}[_key]
        tables = _fetch_ods([f"{base}t{tn}_{per}.ods"], cfg)
        if tables is None:
            return 0
        if want_c:
            partners += [(date_m, flow, it, p, v)
                         for it, p, v in _parse_t89(tables)]
        else:
            items += [(date_m, flow, it, v)
                      for it, v in _parse_t67(tables)]
    return _store(conn, date_m, items, partners)


def run(conn, cfg, backfill=False):
    tcfg = cfg.get("taiwan", {})
    start = tcfg.get("start", "2019-01")
    months = _hub_months(_http(_HUB, cfg=cfg))
    if backfill:
        want = [x for x in months if x[0] >= start]
    else:
        cur = conn.execute(
            "SELECT MAX(month) FROM tw_item").fetchone()[0] or start
        want = [x for x in months if x[0] >= _shift(cur, -2)]
    n = 0
    missing = []
    for date_m, url in want:
        try:
            got = _month(conn, url, date_m, cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[taiwanitem] {date_m} 失败: {e}")
            got = 0
        if got:
            n += 1
            conn.commit()
        else:
            missing.append(date_m)
        time.sleep(_SLEEP)
    if not backfill:
        # 直链兜底:枢纽页最新月到当月之间的空档按期号探 service 域
        # (taiwan.py 2026-11-17 同款判例;首表 404=未发布,零成本跳过)
        probe = max(m[0] for m in months) if months else start
        now_ym = time.strftime("%Y-%m")
        while probe < now_ym:
            probe = _shift(probe, 1)
            got = _direct_month(conn, probe, cfg)
            if got:
                n += 1
                print(f"[taiwanitem] {probe} service 直链兜底入库 "
                      f"{got} 行(枢纽页未挂链)")
    ni = conn.execute("SELECT COUNT(*) FROM tw_item").fetchone()[0]
    np_ = conn.execute("SELECT COUNT(*) FROM tw_item_partner").fetchone()[0]
    print(f"[taiwanitem] 处理 {n}/{len(want)} 个月"
          f"(tw_item={ni} 行,tw_item_partner={np_} 行)")
    if missing:
        print(f"[taiwanitem] 缺失 {len(missing)} 月(重跑幂等续采): "
              f"{', '.join(missing[:12])}{'…' if len(missing) > 12 else ''}")
