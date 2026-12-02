"""越南国家统计局(NSO,原 GSO)月度进出口表——实体层·中国出口侧最快先行读数。

2026-11-08 三国快源任务接入。定位:越南月末当天发布当月初步值(M+0,
全球第二快,仅次于韩国旬报),且**初步表即含分国别**;中国是越南第一
大进口来源(约 1/3 份额),越南自华进口=中国对东盟出口/转口链的当月
先行代理;越南对美出口=转口链第二腿。

2026-11-12 品目腿扩采(E04-E07,仿韩国品目面板任务):同帖同通道挂
四张分商品表——E04/E05=出口/进口按"国别节×主品"(**含 China, PR
整节=对华/自华全品目构成**),E06/E07="主品×主要伙伴"(品目总行+
每品 "Of which:" Top5 目的地,对美腿在此)。落 vn_item_monthly。

端点与格式判例(2026-11-08 本机实测;品目表判例 2026-11-12 补):
- 数据按"年"组织为 WordPress 帖子,列表 https://www.nso.gov.vn/en/
  import-export/(paged=N 翻页);2019/2020 帖 URL 特殊(见 _POSTS),
  2021-2026 为固定模式 /en/data-and-statistics/{y}/03/
  exports-and-imports-value-by-months-of-{y}/;
- 每年帖子内挂 E 系列表(发布后逐月**覆盖更新**,文件名带修订号):
  E01/E1=出口总量(Quantity,Value 成对列)、E02/E2=进口总量、
  E03/E3=分国别(月列下 Export/Import 子列;**"China, PR"行与中国
  香港分行**)、E04-E07=品目四表(2019 年帖实测 E1-E7 全挂,品目史
  同样 2019-01 起);真 BIFF8 .xls(OLE2 复合文档)→ 零依赖解析走
  sp/biffread.py(判例见该模块 docstring);
- **品目表列位三种形态,按"月名表头行"自适应**(勿硬编码列号):
  月名格所在列=该月 Quantity 列,值列=+1——E04/E06 值对起于列 2,
  **E05 因多一列 Unit 标签(列2='Ton'/'1000 USD')整体右移一列**;
  E06/E07 行标签:品目总行在列 0、"Of which:"与目的国行在列 1;
  E04/E05 反之:国别节头在列 0、品目行在列 1(节头行自身值=对当月
  该国总额,已存 partner_monthly,不重复入库);
- E05 单元格有**带千分位逗号的字符串**数字('1,589,242.32'),解析须
  数值/字符串双兼容(_num);"Of which:" 行有 0.0 垃圾值,按行标签跳过;
- 2019 年帖(2019-11 发布)只含 1-10 月,11-12 月不在任何 E 文件里
  (2020 年帖无上年列)——2019 深度=1-10 月,品目腿同此,如实记档;
- 月份表头两种形态:'January'(新)/'Jan. '(旧,尾空格),前缀匹配;
  未来月份值为 0/空,过滤 value>0;单位 1000 USD → 入库÷1000(百万),
  Quantity 吨原样(无量化品目吨为 0/空 → NULL)。

纪律:政府站 0.5s 间隔;幂等 INSERT OR REPLACE;backfill 按 config
start 年份全采,增量=重刷今年+去年(文件覆盖修订天然自愈)。
"""
from datetime import date
import json
import re
import time
import urllib.error
import urllib.request

from . import biffread, db

_BASE = "https://www.nso.gov.vn"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_SLEEP = 0.5

# 2019/2020 帖标题特殊(实测),2021 起为统一模式
_POSTS = {
    2019: "/en/data-and-statistics/2019/11/preliminary-exports-and-imports-of-goods-by-main-countries-and-territories-in-2019/",
    2020: "/en/data-and-statistics/2020/10/preliminary-exports-and-imports-of-goods-by-main-countries-and-territories-in-2020/",
}
# 控制台仅消费 E01/E02 总量与 E04-E07 品目(WORLD / China, PR / United States),不消费 E03
_EFILE = {1: r"E0?1-{y}-\d+\.xls", 2: r"E0?2-{y}-\d+\.xls",
          4: r"E0?4-{y}-\d+\.xls", 5: r"E0?5-{y}-\d+\.xls",
          6: r"E0?6-{y}-\d+\.xls", 7: r"E0?7-{y}-\d+\.xls"}
_CONSOLE_DESTS = frozenset({"WORLD", "China, PR", "United States"})
_MONTH = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}

# 品目英文名→中文(2026-11-12 按 2026 年帖 41 主品实名录入;未收录者
# 渲染时回退英文原文——NSO 品名多年稳定,新名出现即补此处)
GOODS_CN = {
    "Telephones and their parts": "电话及零件",
    "Computers, Electronical products & parts": "电脑电子产品及零件",
    "Other Machinery, instrument, accessory": "其他机械仪器设备",
    "Means of transport and equipment": "运输工具及设备",
    "Electrical wire and cable": "电线电缆",
    "Cameras and their parts": "相机及零件",
    "Textile, sewing products": "纺织成衣制品",
    "Textile fibrics": "纺织面料",
    "Auxiliary materials for textile, garment, leather, footwear":
        "纺织皮革鞋业辅料",
    "Pieces of cloth and other technical cloths": "布匹及技术织物",
    "Fibres, not spun": "未纺纤维",
    "Footwear": "鞋类",
    "Bags, pockets, wallets, suitcases, hats and umbrellas":
        "箱包钱包帽伞",
    "Other furniture products (excluding wooden furniture)":
        "家具(非木)",
    "Wood and wooden products": "木材及木制品",
    "Rattan, bamboo and rush products": "藤竹草制品",
    "Paper and paper products": "纸及纸制品",
    "Articles of plastics": "塑料制品",
    "Plastic materials": "塑料原料",
    "Articles of rubber": "橡胶制品",
    "Rubber": "橡胶",
    "Chemical products": "化工产品",
    "Chemicals": "化学原料",
    "Fertilizers": "化肥",
    "Insecticides and materials": "杀虫剂",
    "Articles of iron and steel": "钢铁制品",
    "Iron, Steel": "钢铁",
    "Glass and glassware": "玻璃及制品",
    "Pottery and glasware": "陶瓷玻璃",
    "Other base metals": "其他贱金属",
    "Precious stones, precious metals and their products":
        "宝石贵金属及制品",
    "Seafood": "水产品",
    "Fresh and pocessed vegetables and fruit": "果蔬(鲜/加工)",
    "Casava and casava products": "木薯及制品",
    "Cassava & products": "木薯及制品",
    "Rice": "大米",
    "Coffee": "咖啡",
    "Tea": "茶叶",
    "Pepper": "胡椒",
    "Cashew nut": "腰果",
    "Sweets, cookies and cereal preparations": "糖果糕点谷物制品",
    "Animal fodder and materials": "饲料及原料",
    "Toys, games and sports requisites; parts and accessories thereof":
        "玩具运动用品",
    "Coal": "煤炭",
    "Crude oil": "原油",
    "Crude oils": "原油",
    "Petroleum oil, refined": "成品油",
    "Other petroleum products": "其他石油产品",
    "Liquefied Petroleum Gas": "液化石油气",
    "Liquefied gas": "液化气",
    "Clinkers and cement": "熟料水泥",
    "Ores and other minerals": "矿石及其他矿物",
    # —— 进口侧词表(E05/E07 独有,与出口表大小写/措辞有变体)——
    "Computers, electronical products and parts": "电脑电子产品及零件",
    "Phones all of kinds and their parts": "各类电话及零件",
    "Motor vehicles, assembled": "整车(组装)",
    "Parts and accessories for motor": "汽车零部件",
    "Other means of transort and equipments": "其他运输工具",
    "Domestic electrical appliances and parts": "家电及零件",
    "Pharmaceutical products": "药品",
    "Auxiliary materials for medicaments": "药品辅料",
    "Auxiliary materials for cigarettes": "卷烟辅料",
    "Auxiliary materials for tobacco": "烟草辅料",
    "Aromatic substance, cosmetic and cleaning preparations":
        "香料化妆品清洁制剂",
    "Waste iron and steel": "废钢铁",
    "Other base metal products": "贱金属制品",
    "Cotton": "棉花",
    "Soybeans": "大豆",
    "Maize": "玉米",
    "Wheat": "小麦",
    "Dairy products": "乳制品",
    "Vegetable oil and fat": "植物油脂",
    "Other preparations for foodstuff": "其他食品制剂",
    "Fishery products": "渔业产品",
    "Paper": "纸",
    "Paper products": "纸制品",
}


def _get(url, binary=False, retries=3):
    last = None
    for a in range(retries):
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            return data if binary else data.decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (a + 1))
    raise RuntimeError(f"NSO 请求失败 {url}: {last}")


def _discover_year_urls(max_pages=3):
    """从 /en/import-export/ 列表动态发现各年份 E 系列帖 URL(防次年发布月变更
    导致硬编码 /03/ 路径 404)。失败返回空字典，回退已知模板。"""
    found = {}
    pat = re.compile(
        r'href="((?:https://www\.nso\.gov\.vn)?/en/data-and-statistics/'
        r'\d{4}/\d{2}/exports-and-imports-value-by-months-of-(\d{4})/?)"',
        re.I)
    for page in range(1, max_pages + 1):
        u = f"{_BASE}/en/import-export/" if page == 1 else f"{_BASE}/en/import-export/page/{page}/"
        try:
            html = _get(u, retries=2)
        except Exception:  # noqa: BLE001 列表页不可达或翻页尽头
            break
        hits = pat.findall(html)
        for href, y in hits:
            yr = int(y)
            if yr not in found:
                found[yr] = href if href.startswith("http") else _BASE + href
        if not hits:
            break
        time.sleep(_SLEEP)
    return found


def _post_file_urls(year, discovered=None, optional=False):
    """年帖 → {表号: 最新修订的 .xls 绝对 URL}(同年多次修订取最后一个)。"""
    if discovered and year in discovered:
        url = discovered[year]
    else:
        path = _POSTS.get(
            year, f"/en/data-and-statistics/{year}/03/"
                  f"exports-and-imports-value-by-months-of-{year}/")
        url = path if path.startswith("http") else _BASE + path
    try:
        html = _get(url, retries=1 if optional else 3)
    except (RuntimeError, urllib.error.HTTPError) as e:
        if optional and "404" in str(e):
            print(f"[vietnam] {year} 年帖尚未发布(404),跳过")
            return {}
        raise
    out = {}
    for tbl, pat in _EFILE.items():
        hits = re.findall(r'href="([^"]*' + pat.format(y=year) + r')"',
                          html, re.I)
        if hits:
            u = hits[-1]
            if u.startswith("/"):
                u = _BASE + u
            out[tbl] = u
    return out


def _month_cols(grid, max_rows=None):
    """定位月份表头行 → {月号: 列号}(月名格所在列=量列,值列=+1,自适应 E01/E02/E04-E07)。"""
    rows = grid[:max_rows] if max_rows else grid
    for row in rows:
        cols = {}
        for i, v in enumerate(row):
            if isinstance(v, str):
                m = re.match(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct"
                             r"|Nov|Dec)", v.strip())
                if m:
                    cols[_MONTH[m.group(1)]] = i
        if len(cols) >= 6:            # 至少半年才认(防杂行误匹配)
            return cols
    return {}


def _totals(grid, label_col=0):
    """E01/E02 总量表 → {月号: 出口/进口值(百万美元)};值列=月列+1。"""
    cols = _month_cols(grid)
    for row in grid:
        if len(row) > label_col and isinstance(row[label_col], str) \
                and row[label_col].strip() == "Total":
            out = {}
            for mon, c in cols.items():
                v = row[c + 1] if c + 1 < len(row) else None
                if isinstance(v, (int, float)) and v > 0:
                    out[mon] = v / 1000.0     # 千美元→百万
            return out
    return {}


# —— 品目腿解析(E04-E07)——

def _num(v):
    """单元格数值化:float 直收,字符串剥千分位逗号(E05 判例)。"""
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.replace(",", ""))
        except ValueError:
            return None
    return None


def _pair_vals(row, cols):
    """数据行 → {月号: (吨, 百万$)};未来月 0/空滤除,吨≤0 存 None。"""
    out = {}
    for mon, qc in cols.items():
        v = _num(row[qc + 1]) if qc + 1 < len(row) else None
        if v is not None and v > 0:
            q = _num(row[qc]) if qc < len(row) else None
            out[mon] = ((q if q and q > 0 else None), v / 1000.0)
    return out


def _label(row, i):
    v = row[i] if len(row) > i else None
    return v.strip() if isinstance(v, str) and v.strip() else None


def _parse_goods_by_dest(grid):
    """E06/E07(品目×伙伴):品目总行=列 0,目的国行=列 1(随 Of which:)
    → [(品目, 'WORLD'|国名, {月: (吨, 百万$)})]。"""
    cols = _month_cols(grid, max_rows=10)
    out, cur = [], None
    after_ow = False
    for row in grid:
        lab0, lab1 = _label(row, 0), _label(row, 1)
        if lab0:
            cur, after_ow = lab0, False
            vals = _pair_vals(row, cols)
            if vals:
                out.append((cur, "WORLD", vals))
        elif lab1:
            if lab1.startswith("Of which"):
                after_ow = True
            elif cur and after_ow:
                vals = _pair_vals(row, cols)
                if vals:
                    out.append((cur, lab1, vals))
    return out


def _parse_dest_by_goods(grid):
    """E04/E05(国别节×品目):节头=列 0,品目行=列 1 → [(品目, 国名, 月值)]。"""
    cols = _month_cols(grid, max_rows=10)
    out, cur = [], None
    for row in grid:
        lab0, lab1 = _label(row, 0), _label(row, 1)
        if lab0 and not lab0.startswith("Preliminary"):
            cur = lab0
        elif lab1 and cur and not lab1.startswith("Of which") \
                and lab1 != "Group":
            vals = _pair_vals(row, cols)
            if vals:
                out.append((lab1, cur, vals))
    return out


def _year_rows(conn, year, discovered=None, optional=False):
    urls = _post_file_urls(year, discovered=discovered, optional=optional)
    if not urls:
        print(f"[vietnam] {year} 年帖无 E 文件(跳过)")
        return
    exp = imp = None
    for tbl in (1, 2):
        if tbl not in urls:
            continue
        try:
            sheets = biffread.sheets_from_bytes(_get(urls[tbl], binary=True))
            grid = max((g for _, g in sheets if g), key=len, default=None)
            if grid is None:
                continue
            if tbl == 1:
                exp = _totals(grid)
            else:
                imp = _totals(grid)
        except Exception as e:  # noqa: BLE001
            print(f"[vietnam] {year} E0{tbl} 失败: {e}")
        time.sleep(_SLEEP)
    months = sorted(set(exp or {}) | set(imp or {}))
    extra_s = json.dumps({"unit": "USD_M", "src": "NSO E01-E02"}, ensure_ascii=False)
    rows = [
        ("VN", f"{year}-{mon:02d}",
         exp.get(mon) if exp else None,
         imp.get(mon) if imp else None,
         None, None, extra_s)
        for mon in months
    ]
    n = db.upsert_many(
        conn, "partner_monthly",
        ["country", "date", "exp_total", "imp_total",
         "exp_to_chn", "imp_from_chn", "extra"], rows)
    conn.commit()
    last = f"{year}-{max(months):02d}" if months else "-"
    print(f"[vietnam] {year} 总量表写入 {n} 月(至 {last})")
    _year_goods(conn, year, urls)


def _year_goods(conn, year, urls):
    """品目腿(E04-E07 → vn_item_monthly):仅保留控制台消费的 WORLD / China, PR / United States。"""
    goods_rows = []
    for tbl, flow in ((4, "X"), (5, "M"), (6, "X"), (7, "M")):
        if tbl not in urls:
            continue
        try:
            sheets = biffread.sheets_from_bytes(_get(urls[tbl], binary=True))
            grid = max((g for _, g in sheets if g), key=len, default=None)
            if grid is None:
                continue
            recs = (_parse_goods_by_dest(grid) if tbl in (6, 7)
                    else _parse_dest_by_goods(grid))
            for goods, dest, vals in recs:
                if dest not in _CONSOLE_DESTS:
                    continue
                for mon, (q, v) in vals.items():
                    goods_rows.append(
                        (flow, goods, dest, f"{year}-{mon:02d}", v, q))
        except Exception as e:  # noqa: BLE001
            print(f"[vietnam] {year} E0{tbl} 失败: {e}")
        time.sleep(_SLEEP)
    n = db.upsert_many(
        conn, "vn_item_monthly",
        ["flow", "goods", "dest", "month", "value_usd_m", "qty_t"],
        goods_rows)
    conn.commit()
    n_mon = len({r[3] for r in goods_rows})
    print(f"[vietnam] {year} 品目表写入 {n} 行({n_mon} 月)"
          if goods_rows else
          f"[vietnam] {year} 品目表无数据(E04-E07 未挂或解析为空)")


def run(conn, cfg, backfill=False):
    start = int(cfg.get("vietnam", {}).get("start", 2019))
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
        # 1–3 月或上年 12 月终值尚未齐备时同刷上年；4–12 月上年已定稿则只刷今年，耗时减半
        need_prev = (today.month <= 3) or (not has_prev_tot) or (not has_prev_item)
        years = [prev_year, this_year] if need_prev else [this_year]
    for y in years:
        # 每年 1–3 月当年新帖可能尚未建页，列表未发现且 404 时温和跳过
        opt = (not backfill) and (y == this_year) and (today.month <= 3) and (y not in discovered)
        _year_rows(conn, y, discovered=discovered, optional=opt)
        time.sleep(_SLEEP)
