"""中国海关总署(GACC)英文网「统计月报」——中国视角的月度进出口实体层。

从 http://english.customs.gov.cn/statics/report/monthly.html 索引当期目录页（往年归档为
monthly{year}.html），按数据月抓取当期 19 页公报表：年度/月度总值(1)A/(1)B、国别(2)、SITC
构成(3)、HS 章(4)、海关监管方式(5)、企业类型×监管方式(6)/(7)、经营单位/消费地所在地(8)/(9)、
关区(10)、特殊监管区域(11)、外资企业(12)、重点商品量值(13)/(14)、44 主要伙伴×HS 章(15)/(16)、
重点商品×主要监管方式(17)/(18)，经跨表守门后整月原子写入 partner_monthly(country='CN') 与
cn_* 系列表。

金额一律为公报美元值（源表 US$1,000 ×1000 入库），不做任何汇率换算；国别与商品保留英文原名
（仅归一全角标点与空白；2019–2022 年国别旧译名映射为 2023 年起的新名）。中文站
www.customs.gov.cn 与在线查询平台处于反爬 JS 挑战后，本采集器只走无需登录的英文网（仅 HTTP：
其 HTTPS 证书与域名不匹配）。
数据月以明细页标题「,11.2026」为准（表 1A/1B 无标题月份：1B 取表内最大年月行，1A 随当期入库），
目录页的年份只用于选页。2019–2025 年版式与 2026 年略有差异（1 月页多带累计列、前导空占位列、
脚注标记单元格、行首多余空行），解析一律按列数自适应，并以 TOTAL 行或表头行锚定数据起点。
官网缺口：2020-01 未单独发布（当年 1–2 月合并为 2020-02 期，记入 cn_bulletin_issue.p_start，
该期表 7 为官方空页）；2024-09 与 2024-10 英文归档缺页——分项表留空，月度总值仍由后续各期
1B 的 23 个月序列补齐。
"""
import html as html_mod
import json
import re
import time
import unicodedata

from . import db, net, parse

_HOST = "http://english.customs.gov.cn"
_INDEX = _HOST + "/statics/report/monthly.html"
_ARCHIVE = _HOST + "/statics/report/monthly{year}.html"
_SLEEP = 0.8
_REFRESH = 2                      # 增量回刷窗：最新月起向前再取 2 个月，吸收原页就地修订
_MAX_BYTES = 6 * 1024 * 1024      # 所在地 / 伙伴×HS 章页最大约 2MB
_WANTED = ((1, "A"), (1, "B"), (2, ""), (3, ""), (4, ""), (5, ""), (6, ""), (7, ""), (8, ""), (9, ""),
           (10, ""), (11, ""), (12, ""), (13, ""), (14, ""), (15, ""), (16, ""), (17, ""), (18, ""))
_CORE = frozenset({(1, "B"), (2, ""), (4, "")})   # 缺一即整月失败；其余表官方空页只跳过并留档
_MONTH_ABBR = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8,
               "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_AGGREGATES = frozenset({"ASEAN", "EU", "APEC", "RCEP", "BRI"})
_SECTIONS = frozenset(
    "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX XXI XXII".split())
# 省级行标签（表 8/9/12 的各级写法与个别官方笔误），用于识别所在地表的层级
_PROVINCES = frozenset({
    "Beijing", "Tianjin", "Tianjing", "Hebei Province", "Shanxi Province", "Shanxi Province(Jin)",
    "Shaanxi Province", "Inner Mongolia Autonomous Region", "Liaoning Province", "Jilin Province",
    "Heilongjiang Province", "Shanghai", "Jiangsu Province", "Zhejiang Province", "Anhui Province",
    "Fujian Province", "Jiangxi Province", "Shandong Province", "Henan Province", "Hubei Province",
    "Hunan Province", "Guangdong Province", "Guangxi Zhuang Autonomous Region", "Guangxi Zhuan Autonomous Region",
    "Hainan Province", "Hainan Province & Special Economic Zone", "Chongqing", "Sichuan Province",
    "Guizhou Province", "Yunnan Province", "Tibet Autonomous Region", "Xizang Autonomous Region", "Gansu Province",
    "Qinghai Province", "Ningxia Hui Autonomous Region", "Xinjiang Uygur Autonomous Region",
    "Xinjiang Autonomous Region", "Xinjiang Uyghur Autonomous Region"})
_PROV_ALIAS = {"Tianjing": "Tianjin", "Shanxi Province(Jin)": "Shanxi Province",
               "Hainan Province & Special Economic Zone": "Hainan Province",
               "Xizang Autonomous Region": "Tibet Autonomous Region",
               "Xinjiang Autonomous Region": "Xinjiang Uygur Autonomous Region",
               "Xinjiang Uyghur Autonomous Region": "Xinjiang Uygur Autonomous Region",
               "Guangxi Zhuan Autonomous Region": "Guangxi Zhuang Autonomous Region"}
_FIE_TYPES = (("Sino-foreign Contractual", "cjv"), ("Sino-foreign Equity", "ejv"), ("Foreign-owned", "foe"))
_REGIMES = ("ordinary", "processing", "bonded", "other")
# 监管方式历年英文大小写/笔误归一（键：小写去空格）→ 规范名
_REGIME_CANON = {n.lower().replace(" ", ""): n for n in (
    "Ordinary Trade", "Processing and Assembling", "Processing with Imported Materials", "Customs Warehousing Trade",
    "Logistics Goods by Customs Special Control Area", "Equipment Imported into Customs Special Control Area",
    "Equipment for Processing Trade",
    "Equipment or Materials Imported as Investment by Foreign-Invested Enterprises", "Goods on Lease",
    "Outward Processing", "Contracting Projects", "Border Trade",
    "Aid or Donation Between Governments or by International Organizations", "Other Donation", "Duty-Free Goods",
    "Duty-free Commodities on Payment of Foreign Currency", "Other")}
_REGIME_CANON.update({
    "processwithimportedmaterials": "Processing with Imported Materials",
    "duty-freecommoditiesonpaymentofcurrency": "Duty-free Commodities on Payment of Foreign Currency",
    "duty-freecommoditieonpaymentofcurrency": "Duty-free Commodities on Payment of Foreign Currency",
    "equipmentormaterialimportedasinvestmentbyforeign-investedenterprises":
        "Equipment or Materials Imported as Investment by Foreign-Invested Enterprises",
    "equipmentormateriaimportedasibyforeign-investedenterprises":
        "Equipment or Materials Imported as Investment by Foreign-Invested Enterprises",
    "equipmentormaterialimportedasibyforeign-investedenterprises":
        "Equipment or Materials Imported as Investment by Foreign-Invested Enterprises",
    "aidordonationbetweengovernmentorbyinternationalorganizations":
        "Aid or Donation Between Governments or by International Organizations",
})
_COMMODITY_ALIASES = {   # 2019 年版式与 2025–2026 年个别拼写 → 现行名
    "Bars and rods of steel or iron": "Bars and rods, of steel or iron",
    "Machine-tools": "Machine tools", "Wrist-watches": "Wrist watches",
    "Mechanical wrist-watches": "Mechanical wrist watches",
    "Wrist-watches, electrically operated": "Wrist watches, electrically operated",
    "Elecric vehicles for transport of persons": "Electric vehicles for transport of persons",
    "Elecric vehicles for transport of persons*": "Electric vehicles for transport of persons*",
}
# 表 11 区域类型小计行（历年译名归一）
_AREA_CATS = {
    "special economic zone": "Special Economic Zone",
    "economic and technological development zone": "Economic and Technological Development Zone",
    "high and new tech industrial development zone": "High and New Tech Industry Development Zone",
    "high and new tech industry development zone": "High and New Tech Industry Development Zone",
    "integrated experimental area": "Integrated Experimental Area",
    "bonded area": "Bonded Zone", "bonded zone": "Bonded Zone",          # 保税区
    "export processing zone": "Export Processing Zone", "bonded logistics park": "Bonded Logistics Park",
    "bonded port": "Bonded Port",
    "integrated bonded area": "Comprehensive Bonded Zone", "integrated bonded zone": "Comprehensive Bonded Zone",
    "comprehensive bonded zone": "Comprehensive Bonded Zone",
    "bonded logisitics center": "Bonded Logistics Center", "bonded logistics center": "Bonded Logistics Center",
    "international border cooperation center": "International Border Cooperation Center",
}
# 国别旧译名 → 2023 年起现行名（保证 2019 年起时间序列连续）
_PARTNER_ALIASES = {
    "China Hong Kong": "Hong Kong, China", "China Macau": "Macao, China", "China Taiwan": "Taiwan, China",
    "China's Hong Kong": "Hong Kong, China", "China's Macau": "Macao, China", "China's Taiwan": "Taiwan, China",
    "Turkey": "Türkiye",
    "Bahrian": "Bahrain", "Bosnia and Hercegovina": "Bosnia and Herzegovina", "Cape Verde": "Cabo Verde",
    "Central African Rep.": "Central African Republic", "Congo, DR": "Democratic Republic of Congo",
    "Countries(reg.)unknown": "Countries(Territories)Unknown", "Curacao": "Curaçao",
    "Czech Republic": "Czechia(Czech Republic)", "Korea, DPR": "Democratic People's Republic of Korea",
    "Korea, Rep.": "Republic of Korea", "Lao PDR": "Lao", "Libyan Arab Jamahiriya": "Libya",
    "Micronesia, FS": "The Federated States of Micronesia", "Nepal, FDR": "Nepal",
    "Oth.Afr.nes": "Other African Territories", "Oth.Asia nes": "Other Asian Territories",
    "Oth.Eur.nes": "Other European Territories", "Oth.L.Amer.nes": "Other Latin American Territories",
    "Oth.N.Amer.nes": "Other North American Territories", "Oth.Ocean.nes": "Other Oceanian Territories",
    "Republic of North Macedonia": "North Macedonia", "Republic of South Sudan": "South Sudan",
    "Russian Federation": "Russia", "St.Kitts&Nevis": "Saint Kitts and Nevis",
    "St.Pierre&Miquelon": "Saint Pierre and Miquelon",
    "St.Vincent&Grenadines": "Saint Vincent and the Grenadines", "Swaziland": "Eswatini(Swaziland)",
    "Syrian Arab Republic": "Syria", "Turks&Caicos Islands": "Turks and Caicos Islands",
    "Vatican City State": "Holy See", "Virgin Islands, British": "British Virgin Islands",
    "Reunion": "Réunion", "Cote d'Ivoire": "Côte d'Ivoire", "Nauru": "Naoero",
}
_MAX_SQL = "SELECT MAX(date) FROM partner_monthly WHERE country='CN'"
_K = 1000                         # 源表千美元 → 美元
_ym_re = re.compile(r"(\d{4})\.(\d{2})(?:-(\d{2}))?")   # 「2020.01-02」= 两月合并期
_year_re = re.compile(r"\d{4}$")
_title_ym_re = re.compile(r",\s*(\d{1,2})(?:-(\d{1,2}))?\.\s*(\d{4})\s*$")   # 「,11.2026」或区间「,1-2.2020」
_marker_re = re.compile(r"[ivx]{1,3}|[*]{1,2}|\d{1,2}")                 # 行首脚注标记（i、*、1）
_float_re = re.compile(r"-?\d+(?:\.\d+)?")
_hash_re = re.compile(r"#+")                 # 官方页面列宽不足导出的「#############」= 数值丢失
_period_re = re.compile(r"\d{1,2}(?: ?to ?\d{1,2})?")   # 子表头期段标记「1to11」「1 to 7」
_HEADER_WORDS = frozenset({    # 无 TOTAL 行的表：表头行之后仍可能跟多行子表头，遇这些标签即仍未到数据行
    "Quantity", "Value", "Total", "Export", "Import", "Exports", "Imports", "Balance", "Percentage Change",
    "Quantity Unit", "Commodity", "Customs Regime", "Customs Regimes", "Type of Enterprise", "Year&Month",
    "Sub.Tot", "CJV", "EJV", "FOE", "SOE", "FIE", "POE"})
_shift = parse.shift_ym


# ---------------------------------------------------------------- 页面抓取与基础清洗
def _http(url):
    return net.fetch_or_raise(url, "GACC", max_bytes=_MAX_BYTES, timeout=60)


def _clean(text):
    """单元格/标题文本归一：NFKC 折叠全角标点、罗马数字与不换行空格 → 去标签 → 折叠空白。"""
    t = re.sub(r"<[^>]+>", "", unicodedata.normalize("NFKC", text or ""))
    return re.sub(r"\s+", " ", html_mod.unescape(t)).strip()


def _norm_name(name):
    """国别/伙伴名归一：剥离大洲冒号，逗号两侧统一为一个空格，旧译名映射为现行名。"""
    n = re.sub(r"\s*,\s*", ", ", _clean(name).rstrip(":").strip())
    return _PARTNER_ALIASES.get(n, n)


def _plain(name):
    """地区/关区/区域/商品标签归一：折叠空白，逗号两侧统一空格（不改译名）。"""
    return re.sub(r"\s*,\s*", ", ", _clean(name))


def _canon_regime(name):
    """监管方式标签归一：大小写与官方笔误统一为规范名（未收录者原样保留）。"""
    n = _plain(name)
    return _REGIME_CANON.get(n.lower().replace(" ", ""), n)


def _commodity_name(name):
    """商品名归一：折叠空白、括号前去空格、行首星号移至行尾、历年拼写变体映射为现行名。"""
    n = re.sub(r"\s+\(", "(", _plain(name)).strip()
    if n.startswith("*"):
        n = n[1:].strip() + "*"
    n = re.sub(r"\s+\*$", "*", n)
    return _COMMODITY_ALIASES.get(n, n)


def _region(name, after_yunnan=False):
    """省级行标签归一；表 12 在 2023–2025 年把陕西误印作 Shanxi Province（排在云南之后的那个即陕西）。"""
    n = _PROV_ALIAS.get(_plain(name), _plain(name))
    return "Shaanxi Province" if (n == "Shanxi Province" and after_yunnan) else n


def _table_rows(page_html):
    """明细页唯一数据表 → 单元格矩阵。"""
    tbl = re.search(r"<table[^>]*>.*?</table>", page_html, re.S | re.I)
    if not tbl:
        raise ValueError("页面无数据表")
    return [[_clean(c) for _k, c in re.findall(r"<t([hd])[^>]*>(.*?)</t[hd]>", tr, re.S | re.I)]
            for tr in re.findall(r"<tr[^>]*>.*?</tr>", tbl.group(0), re.S | re.I)]


def _indents(page_html):
    """重点商品表各行首格的缩进级别：去掉标签后统计前导不换行空格（&nbsp; / \\xa0 / &#160;），每 4 个一级，上限 3。

    历年版式都靠首格缩进表达层级（0 = 商品组如 Agriculture products*，1 = 类别，2 = 子类，3 = 子子类），只是写法不同：
    2019、2020–2022、2026 年写在 <span><b>&nbsp;×4…</b></span> 里（2019 年另有「Of which:」行），
    2023–2025 年直接写在单元格文本里且每级 3–4 个。标签本身不能作为层级依据（各版式整列都加粗）。
    个别期某行缩进退化成一个普通空格（如 2020-07 期「Motor vehicles」），按 1 级处理。
    2022 年个别页首列为空占位列，标签格按 _split 的规则取首个非空、非脚注标记的格子。
    """
    tbl = re.search(r"<table[^>]*>.*?</table>", page_html, re.S | re.I)
    if not tbl:
        return []
    out = []
    for tr in re.findall(r"<tr[^>]*>.*?</tr>", tbl.group(0), re.S | re.I):
        cells = re.findall(r"<t([hd])[^>]*>(.*?)</t[hd]>", tr, re.S | re.I)
        text = ""
        for _k, c in cells:
            s = re.sub(r">\s+<", "><", ">" + c.lstrip(" \t\r\n") + "<")   # 去掉格子开头与标签之间的排版空白（换行/制表符），剩下的才是文本自身的缩进
            t = re.sub(r"<[^>]+>", "", s[1:-1])
            if re.sub(r"\s|&nbsp;|\xa0|&#160;", "", t) and not _marker_re.fullmatch(_clean(t)):
                text = t
                break
        lead = re.match(r"(?:\s|&nbsp;|\xa0|&#160;)*", text).group(0)
        nbsp = lead.count("&nbsp;") + lead.count("\xa0") + lead.count("&#160;")
        n = nbsp if nbsp else (1 if lead else 0)
        out.append(0 if not n else min(3, max(1, int(round(n / 4)))))
    return out


def _title(page_html):
    m = re.search(r"<title>(.*?)</title>", page_html, re.S | re.I)
    return _clean(m.group(1)) if m else ""


def _meta(page_html, pattern):
    m = re.search(pattern, page_html)
    return _clean(m.group(1)) if m else ""


def _abs_url(url):
    """目录页链接 → 站内绝对 URL：只认英文网主机并强制 HTTP（兼容 http:/host 少斜杠写法）。"""
    u = html_mod.unescape(url).strip().strip("\"'")
    m = re.match(r"^https?:/+([^/\s]+)(/.*)?$", u)
    if m:
        if m.group(1).lower() != "english.customs.gov.cn":
            raise ValueError(f"非海关总署英文网链接: {u}")
        return _HOST + (m.group(2) or "/")
    if u.startswith("/"):
        return _HOST + u
    raise ValueError(f"无法识别的链接: {u}")


def _table_key(title):
    """表题 → (表号, 字母)；非目标表返回 None。"""
    t = _clean(title)
    m = re.match(r"[({](\d+)[)}]|(\d+)\.", t)
    if not m:
        return None
    letter = re.search(r"\b([AB])\s*:\s*(?:Annually|Monthly)", t)
    key = (int(m.group(1) or m.group(2)), letter.group(1) if letter else "")
    return key if key in _WANTED else None


def _index_links(index_html):
    """目录页 → {(表号, 字母): {月: 绝对 URL}}；未发布月份为无链接的 <span>。"""
    out = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", index_html, re.S | re.I):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
        if len(tds) != 2:
            continue
        key = _table_key(tds[0])
        if not key:
            continue
        for m in re.finditer(
                r"<a\b[^>]*?href\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s>]+))[^>]*>\s*([A-Za-z]{3})\.?\s*</a>",
                tds[1], re.I):
            mon = _MONTH_ABBR.get(m.group(4).lower())
            if mon:
                out.setdefault(key, {})[mon] = _abs_url(m.group(1) or m.group(2) or m.group(3))
    return out


# ---------------------------------------------------------------- 行级通用工具（金额保持源表单位）
def _nums(cells):
    return [parse.parse_num(x) for x in cells]


def _usd(v):
    return None if v is None else v * _K


def _split(row):
    """行 → (标签, 数值单元格)：行首空/脚注标记单元格视为占位；首格即数值的行视为无标签的同比行。"""
    i = 0
    while i < len(row) and (not row[i] or _marker_re.fullmatch(row[i])):
        i += 1
    if i == len(row):
        return None, []
    if _float_re.fullmatch(row[i]) or row[i] == "-" or _hash_re.fullmatch(row[i]):
        return None, row[i:]
    return row[i], row[i + 1:]


def _data_start(rows, header):
    """数据起始行号：TOTAL 行（须带数值，排除子表头里的「Total」字样）；无 TOTAL 的表取表头行之后首个非表头行。"""
    start = None
    for i, r in enumerate(rows):
        lab, vals = _split(r)
        if lab is None:
            continue
        if lab.upper() == "TOTAL" and sum(1 for v in _nums(vals) if v is not None) >= 2:
            return i
        if start is None and header(lab):
            start = i + 1
            while start < len(rows):
                lab, _v = _split(rows[start])
                if lab is None or not (lab in _HEADER_WORDS or _period_re.fullmatch(lab)):
                    break
                start += 1
    if start is None:
        raise ValueError("未找到数据起始行(TOTAL/表头)")
    return start


def _label_rows(rows, header):
    """带标签列表 → [(标签|None, 数值单元格)]：自数据起始行起，丢全空行与 Note 行。"""
    out = []
    for r in rows[_data_start(rows, header):]:
        lab, vals = _split(r)
        if lab is None and not vals:
            continue
        if lab is not None and lab.startswith("Note"):
            continue
        out.append((lab, vals))
    return out


def _pairs(rows, header):
    """值行后可紧跟无标签的同比行（rowspan 版式）→ [(标签, 值单元格, 同比单元格|None)]。"""
    out = []
    for lab, vals in _label_rows(rows, header):
        if lab is None:
            if out and out[-1][2] is None:
                out[-1][2] = vals
            continue
        out.append([lab, vals, None])
    return out


def _ei(vals):
    """出口/进口型读数：[exp, exp_cum, imp, imp_cum, yoy_exp, yoy_imp]；无累计列时当月即累计。"""
    v = _nums(vals)
    if len(v) == 6:
        return dict(zip(("exp", "exp_cum", "imp", "imp_cum", "yoy_exp", "yoy_imp"), v))
    if len(v) == 4:
        return dict(zip(("exp", "exp_cum", "imp", "imp_cum", "yoy_exp", "yoy_imp"),
                        (v[0], v[0], v[1], v[1], v[2], v[3])))
    raise ValueError(f"出口/进口型表列数异常 {len(v)}")


def _three(vals):
    """总值/出口/进口型读数（9 值）或无累计列版式（6 值）。"""
    v = _nums(vals)
    keys = ("total", "total_cum", "exp", "exp_cum", "imp", "imp_cum", "yoy_total", "yoy_exp", "yoy_imp")
    if len(v) == 9:
        return dict(zip(keys, v))
    if len(v) == 6:
        return dict(zip(keys, (v[0], v[0], v[1], v[1], v[2], v[2], v[3], v[4], v[5])))
    raise ValueError(f"总值/出口/进口型表列数异常 {len(v)}")


def _unique(items, what):
    """同一期同一表内标签必须唯一（主键前置校验）；items 为字符串或字符串元组。"""
    keys = [tuple(k) if not isinstance(k, str) else (k,) for k in items]
    dup = sorted({k[0] for k in keys if keys.count(k) > 1})
    if dup:
        raise ValueError(f"{what}标签重复 {dup[:3]}")


# ---------------------------------------------------------------- 各表解析
def _parse_summary(rows):
    """表(1)B → (月记录列表, 发布期)，百万美元；当年每月行后紧跟同比行与环比行，1 月页可能无累计列。"""
    out, base = [], None
    for i, r in enumerate(rows):
        cells = [c for c in r if c]
        m = _ym_re.fullmatch(cells[0]) if cells else None
        if not m:
            continue
        if base is None:
            base = r.index(cells[0])          # 标签列位置（个别年份整表多一列空占位）
        r = r[base:]                           # 同比/环比行无标签(首格为空)，数值列与月行对齐

        def g(row, k):
            return parse.parse_num(row[k]) if len(row) > k else None

        # 同比/环比行只跟在当年月行之后；上年块每月仅一行，下一行就是下个月的月行（首格为「2025.04」这类年月标签，
        # 形似浮点数），不得当作同比读数。同比/环比行首格为空（或脚注标记/直接是数值）
        def nxt(k):
            row = rows[i + k][base:] if i + k < len(rows) else []
            first = row[0] if row else None
            ok = first is not None and not _ym_re.fullmatch(first) and (
                not first or _marker_re.fullmatch(first) or _float_re.fullmatch(first)
                or first == "-" or _hash_re.fullmatch(first))
            return row if ok else []

        yoy = nxt(1)
        mom = nxt(2) if yoy else []            # 环比行只跟在同比行之后
        total, exp, imp, bal = g(r, 1), g(r, 2), g(r, 3), g(r, 4)
        cum = (g(r, 5), g(r, 6), g(r, 7), g(r, 8)) if len(r) > 5 else (total, exp, imp, bal)
        out.append({
            "month": f"{m.group(1)}-{m.group(3) or m.group(2)}",
            "period": f"{m.group(1)}-{m.group(2)}" if m.group(3) else None,
            "total": total, "exp": exp, "imp": imp, "bal": bal,
            "cum_total": cum[0], "cum_exp": cum[1], "cum_imp": cum[2], "cum_bal": cum[3],
            "yoy_total": g(yoy, 1), "yoy_exp": g(yoy, 2), "yoy_imp": g(yoy, 3),
            "yoy_cum_total": g(yoy, 5), "yoy_cum_exp": g(yoy, 6), "yoy_cum_imp": g(yoy, 7),
            "mom_total": g(mom, 1), "mom_exp": g(mom, 2), "mom_imp": g(mom, 3),
        })
    if not out:
        raise ValueError("总值表无年月行")
    return out, max(x["month"] for x in out)


def _parse_annual(rows):
    """表(1)A → [(年, 总值, 出口, 进口, 差额, 同比总/出/进)]，百万美元。"""
    out = []
    for r in rows:
        cells = r[next((i for i, c in enumerate(r) if c), len(r)):]
        if not cells or not _year_re.match(cells[0]):
            continue
        v = _nums(cells[1:])
        out.append((int(cells[0][:4]), v[0], v[1], v[2], v[3],
                    v[4] if len(v) > 4 else None, v[5] if len(v) > 5 else None, v[6] if len(v) > 6 else None))
    if len(out) < 30:
        raise ValueError(f"年度总值表行数异常({len(out)})")
    return out


def _parse_partner(rows):
    """表(2) → (TOTAL 读数, {伙伴: 读数})，千美元；大洲小计行 kind=group，ASEAN 等集团 kind=aggregate。"""
    total, out, block = None, {}, ""
    for lab, vals in _label_rows(rows, lambda l: l.startswith("Country")):
        if lab is None:
            continue
        rec = _three(vals)
        if lab.upper() == "TOTAL":
            total = rec
        elif lab.endswith(":"):
            block = _norm_name(lab)
            out[block] = {"kind": "group", "block": block, **rec}
        else:
            key = _norm_name(lab)
            if key == "China":                 # 本国自身行，非贸易伙伴
                continue
            out[key] = {"kind": "aggregate" if key in _AGGREGATES else "country", "block": block, **rec}
    if not total or len(out) < 200:
        raise ValueError(f"国别表行数异常({len(out)})")
    return total, out


def _parse_hs(rows):
    """表(4) → (TOTAL 读数, [(章, 层级, 名称, 读数)])，千美元；层级 1=类(罗马数字) 2=两位章。"""
    total, out = None, []
    for lab, vals in _label_rows(rows, lambda l: l.startswith("HS Section")):
        if lab is None:
            continue
        rec = _ei(vals)
        if lab.upper() == "TOTAL":
            total = rec
            continue
        m = re.match(r"^([IVX]+)\s+(.+)$", lab)
        if m and m.group(1) in _SECTIONS:
            out.append((m.group(1), 1, _plain(m.group(2)), rec))
        elif re.match(r"^\d{2}\s", lab):
            out.append((lab[:2], 2, _plain(lab[3:]), rec))
        else:
            raise ValueError(f"HS 行标签异常 {lab!r}")
    if total is None or sum(1 for x in out if x[1] == 2) < 90:
        raise ValueError("HS 表缺 TOTAL 行或章行数异常")
    return total, out


def _parse_sitc(rows):
    """表(3) → (Total 读数, [(码, 层级, 名称, 读数)])，千美元；层级 1=类 G1/G2 2=SITC 章 3=分章。"""
    total, out = None, []
    for lab, vals in _label_rows(rows, lambda l: l.startswith("Commodity")):
        if lab is None:
            continue
        rec = _ei(vals)
        if lab.upper() == "TOTAL":
            total = rec
            continue
        m = re.match(r"^(\d)\.\s*(.+)$", lab)
        if m:
            out.append((f"G{m.group(1)}", 1, _plain(m.group(2)), rec))
        elif re.match(r"^\d\s", lab):
            out.append((lab[0], 2, _plain(lab[2:]), rec))
        elif re.match(r"^\d{2}\s", lab):
            out.append((lab[:2], 3, _plain(lab[3:]), rec))
        elif lab == "Other transport equipment":      # 源表漏印分章号：SITC Rev.3 第 79 分章
            out.append(("79", 3, lab, rec))
        else:
            raise ValueError(f"SITC 行标签异常 {lab!r}")
    if total is None or sum(1 for x in out if x[1] == 2) < 9:
        raise ValueError("SITC 表缺 Total 行或章行数异常")
    return total, out


def _parse_regime(rows):
    """表(5) → (TOTAL 读数, [(监管方式, 读数)])，千美元；值行与同比行成对。"""
    total, out = None, []
    for lab, vals, yoy in _pairs(rows, lambda l: l.startswith("Customs Regime")):
        v, y = _nums(vals), _nums(yoy or [])
        if len(v) == 4 and len(y) in (0, 4):
            rec = dict(zip(("exp", "exp_cum", "imp", "imp_cum"), v))
            rec.update(dict(zip(("yoy_exp", "yoy_exp_cum", "yoy_imp", "yoy_imp_cum"), y or [None] * 4)))
        elif len(v) == 2 and len(y) in (0, 2):
            rec = {"exp": v[0], "exp_cum": v[0], "imp": v[1], "imp_cum": v[1]}
            rec.update(dict(zip(("yoy_exp", "yoy_exp_cum", "yoy_imp", "yoy_imp_cum"),
                                (y[0], y[0], y[1], y[1]) if y else [None] * 4)))
        else:
            raise ValueError(f"监管方式表列数异常 {len(v)}/{len(y)}")
        if lab.upper() == "TOTAL":
            total = rec
        else:
            out.append((_canon_regime(lab), rec))
    if total is None or len(out) < 8:
        raise ValueError("监管方式表缺 TOTAL 行或行数异常")
    return total, out


def _parse_enttype(rows):
    """表(6)/(7) → (TOTAL 读数, [(监管方式, 读数)])，千美元，年初累计；2019–2020 年含外资 CJV/EJV/FOE 细分。"""
    total, out = None, []
    for lab, vals, yoy in _pairs(rows, lambda l: l.startswith(("Type of Enterprise", "Customs Regime"))):
        v, y = _nums(vals), _nums(yoy or [])
        keys = ("total", "soe", "fie", "poe", "other", "fie_cjv", "fie_ejv", "fie_foe")
        if len(v) == 5 and len(y) in (0, 5):
            rec = dict(zip(keys, (v[0], v[1], v[2], v[3], v[4], None, None, None)))
            yk = y or [None] * 5
        elif len(v) == 8 and len(y) in (0, 8):
            rec = dict(zip(keys, (v[0], v[1], v[2], v[6], v[7], v[3], v[4], v[5])))
            yk = [y[0], y[1], y[2], y[6], y[7]] if y else [None] * 5
        else:
            raise ValueError(f"企业类型表列数异常 {len(v)}/{len(y)}")
        rec.update(dict(zip(("yoy_total", "yoy_soe", "yoy_fie", "yoy_poe", "yoy_other"), yk)))
        if lab.upper() == "TOTAL":
            total = rec
        else:
            out.append((_canon_regime(lab), rec))
    if total is None or len(out) < 5:
        raise ValueError("企业类型表缺 TOTAL 行或行数异常")
    return total, out


def _parse_location(rows):
    """表(8)/(9) → (TOTAL 读数, [(地区, 所属省级地区|None, 读数)])，千美元；省级行后跟省内城市与各类园区。"""
    total, out, prov, after_yunnan = None, [], None, False
    for lab, vals in _label_rows(rows, lambda l: l.startswith("Location of")):
        if lab is None:
            continue
        rec = _ei(vals)
        if lab.upper() == "TOTAL":
            total = rec
            continue
        name = _plain(lab)
        if name in _PROVINCES:
            prov = _region(name, after_yunnan)
            after_yunnan = after_yunnan or prov == "Yunnan Province"
            out.append((prov, None, rec))
        else:
            out.append((name, prov, rec))
    if total is None or len(out) < 100:
        raise ValueError("所在地表缺 TOTAL 行或行数异常")
    seen = {}
    for name, parent, _r in out:                 # 同名子区域（如 江西/福建各有 Fuzhou HNTIDZ）冠以所属省
        seen.setdefault(name, set()).add(parent)
    fixed = [(f"{name} ({parent})", parent, rec) if parent and len(seen[name]) > 1 else (name, parent, rec)
             for name, parent, rec in out]
    _unique([x[0] for x in fixed], "所在地表")
    return total, fixed


def _parse_three(rows, header):
    """表(10)/(11) → (TOTAL 读数|None, [(标签, 读数)])，千美元。"""
    total, out = None, []
    for lab, vals in _label_rows(rows, header):
        if lab is None:
            continue
        rec = _three(vals)
        if lab.upper() == "TOTAL":
            total = rec
        else:
            out.append((_plain(lab), rec))
    return total, out


def _parse_areas(rows):
    """表(11) → (None, [(区域, 区域类型, 读数)])；类型小计行自身 area==category。

    官方表内同一区域偶有重复行（如 Kunming Gaoxin BLC 两行，A/B 型）：同类型者数值合并、同比置空；跨类型重名者冠以类型。
    """
    total, out, cat = None, [], None
    for i, (name, rec) in enumerate(_parse_three(rows, lambda l: l.startswith("Specific Areas"))[1]):
        canon = _AREA_CATS.get(name.lower().rstrip("s"))
        if canon:
            cat = canon
        elif i == 0 or cat is None:
            raise ValueError(f"特殊区域表首行非类型小计 {name!r}")
        out.append((cat if canon else name, cat, rec))
    merged, index = [], {}
    for name, c, rec in out:
        if name in index:
            j = index[name]
            if merged[j][1] != c:
                index.pop(name)
                merged.append((f"{name} ({c})", c, rec))
                continue
            prev = merged[j][2]
            merged[j] = (name, c, {k: (None if k.startswith("yoy") or (prev[k] is None and rec[k] is None)
                                      else (prev[k] or 0) + (rec[k] or 0)) for k in rec})
            continue
        index[name] = len(merged)
        merged.append((name, c, rec))
    if len(merged) < 100:
        raise ValueError(f"特殊区域表行数异常({len(merged)})")
    return total, merged


def _parse_fie(rows):
    """表(12) → (TOTAL 读数, [(地区, 企业类型, 读数)])，千美元；2019–2020 年每个地区下按企业类型细分。"""
    total, out, region, after_yunnan = None, [], None, False
    for lab, vals in _label_rows(rows, lambda l: l.startswith("Foreign-Invested")):
        if lab is None:
            continue
        rec = _ei(vals)
        if lab.upper() == "TOTAL":
            region, total = "TOTAL", rec
            out.append(("TOTAL", "all", rec))
            continue
        ent = next((k for p, k in _FIE_TYPES if lab.startswith(p)), None)
        if ent is None:
            region, ent = _region(lab, after_yunnan), "all"
            after_yunnan = after_yunnan or region == "Yunnan Province"
        out.append((region, ent, rec))
    if total is None or len(out) < 30:
        raise ValueError("外资企业表缺 TOTAL 行或行数异常")
    return total, out


def _parse_commodity(rows, indents=None):
    """表(13)/(14) → [(商品, 行序, 单位, 当月量/值, 累计量/值, 同比量/值, 上级商品|None)]，千美元。

    版式带层级：首格缩进 0 = 商品组、1 = 类别、2 = 子类、3 = 子子类（见 _indents；2019 年另有「其中(Of which:)」行），
    parent 指向最近的更高级行；同名不同单位的行（如 Fur garments 同时按吨与万件计）给后者冠以单位以保主键唯一。
    """
    out, stack, seen = [], [], set()
    indents = indents or [0] * len(rows)
    for i in range(_data_start(rows, lambda l: l.startswith("Commodity")), len(rows)):
        lab, vals = _split(rows[i])
        if lab is None or lab.startswith("Note") or lab == "Of which:":
            continue
        if len(vals) < 3:
            continue
        level = indents[i] if i < len(indents) else 0
        while stack and stack[-1][0] >= level:
            stack.pop()
        v = _nums(vals[1:])
        if len(v) == 6:
            q_m, v_m, q_c, v_c, yq, yv = v
        elif len(v) == 4:
            q_m, v_m, q_c, v_c, yq, yv = v[0], v[1], v[0], v[1], v[2], v[3]
        else:
            raise ValueError(f"重点商品表列数异常({len(v)}")
        unit = None if vals[0] in ("", "-", "--") else vals[0]
        name = _commodity_name(lab)
        key = (name, level >= 1)
        if key in seen and unit:
            name = f"{name} ({unit})"
        seen.add(key)
        out.append((name, len(out) + 1, unit, q_m, v_m, q_c, v_c, yq, yv, stack[-1][1] if stack else None))
        stack.append((level, name))
    if len(out) < 100:
        raise ValueError(f"重点商品表行数异常({len(out)})")
    return out


def _parse_commodity_regime(rows):
    """表(17)/(18) → [(商品, 监管方式, 单位, 年初累计量/值, 同比量/值)]，千美元。"""
    out = []
    for lab, vals, yoy in _pairs(rows, lambda l: l.startswith(("Customs Regime", "Commodit"))):
        if lab is None or len(vals) != 9:
            raise ValueError(f"重点商品×监管方式表列数异常 {len(vals)}")
        v, y = _nums(vals[1:]), _nums(yoy or [])
        if len(y) not in (0, 8):
            raise ValueError(f"重点商品×监管方式表同比列数异常 {len(y)}")
        for j, reg in enumerate(_REGIMES):
            out.append((_commodity_name(lab), reg, None if vals[0] in ("", "-") else vals[0],
                         v[2 * j], v[2 * j + 1], y[2 * j] if y else None, y[2 * j + 1] if y else None))
    if len(out) < 60:
        raise ValueError(f"重点商品×监管方式表行数异常({len(out)})")
    return out


def _parse_partner_hs(rows, names=None):
    """表(15)/(16) → ({伙伴: TOTAL(当月, 累计)}, [(伙伴, 章, 当月, 累计)], [伙伴名])，千美元。

    伙伴数以数据行宽为准；官网个别页的表头行漏印部分伙伴名（如 2020-12 表 15），由同期另一表的伙伴名补齐。
    """
    head = next((i for i, r in enumerate(rows) if "Sec. & Div." in r), None)
    if head is None or head + 2 >= len(rows):
        raise ValueError("伙伴×HS 表头异常")
    header = [c for c in rows[head][rows[head].index("Sec. & Div.") + 1:] if c]
    data = []
    for r in rows[head + 2:]:
        cells = r[next((i for i, c in enumerate(r) if c), len(r)):]
        if cells and not cells[0].startswith("Note"):
            data.append(cells)
    if not data:
        raise ValueError("伙伴×HS 表无数据行")
    width = len(data[0]) - 1
    if names is not None and len(names) != len(set(names)):
        raise ValueError("补位伙伴名重复")
    if names is None:
        if width == len(header):
            step = 1
        elif width == 2 * len(header):
            step = 2
        else:
            raise ValueError(f"伙伴×HS 表表头仅 {len(header)} 个伙伴名(数据行 {width} 列)")
        names = header
    elif width == len(names):
        step = 1
    elif width == 2 * len(names):
        step = 2
    else:
        raise ValueError(f"伙伴×HS 表列数异常({width} 列 vs {len(names)} 伙伴)")
    if len(names) < 40:
        raise ValueError(f"伙伴×HS 表列数异常({len(names)} 伙伴)")
    partners = [_norm_name(p) for p in names]
    totals, out = {}, []
    for cells in data:
        if len(cells) != 1 + step * len(partners):
            raise ValueError(f"伙伴×HS 表列数异常 {len(cells)}")
        for j, p in enumerate(partners):
            v = parse.parse_num(cells[1 + step * j])
            c = parse.parse_num(cells[2 + step * j]) if step == 2 else v
            if cells[0] == "TOTAL":
                totals[p] = (v, c)
            elif re.fullmatch(r"\d{2}", cells[0]):
                out.append((p, cells[0], v, c))
    if len(totals) < 40:
        raise ValueError("伙伴×HS 表缺 TOTAL 行")
    return totals, out, partners


_PARSERS = {   # (表号, 字母) → 解析函数；键顺序即落库顺序
    (2, ""): _parse_partner, (3, ""): _parse_sitc, (4, ""): _parse_hs, (5, ""): _parse_regime,
    (6, ""): _parse_enttype, (7, ""): _parse_enttype, (8, ""): _parse_location, (9, ""): _parse_location,
    (10, ""): lambda rows: _parse_three(rows, lambda l: l.startswith("Customs Districts")),
    (11, ""): _parse_areas, (12, ""): _parse_fie, (13, ""): _parse_commodity, (14, ""): _parse_commodity,
    (15, ""): None, (16, ""): None,   # 伙伴×HS 两表互相补表头，在 _collect_month 内成对解析
    (17, ""): _parse_commodity_regime,
    (18, ""): _parse_commodity_regime,
}


# ---------------------------------------------------------------- 单月：解析 → 守门 → 落库行集
def _parse_table(key, pg):
    """单表解析，报错时带上表号便于定位。"""
    try:
        if key in ((13, ""), (14, "")):
            return _parse_commodity(pg["rows"], pg.get("indent"))
        return _PARSERS[key](pg["rows"])
    except ValueError as e:
        raise ValueError(f"表({key[0]}{key[1]}): {e}") from None


def _parse_partner_hs_pair(pages):
    """成对解析表(15)/(16) → ({表: 解析结果}, 借用伙伴名的表号集合)。

    官方个别页的表头行漏印部分伙伴名（如 2020-12 表 15），用同期另一表的伙伴名补位重解析，是否可信由守门核对。
    """
    out, borrowed = {}, set()
    for key in ((15, ""), (16, "")):
        if pages[key]["rows"] is not None:
            try:
                out[key] = _parse_partner_hs(pages[key]["rows"])
            except ValueError:
                out[key] = None
    names = next((v[2] for v in out.values() if v), None)
    for key in ((15, ""), (16, "")):
        if key in out and out[key] is None:
            out[key] = _parse_partner_hs(pages[key]["rows"], names)
            borrowed.add(f"{key[0]}")
    return {k: v[:2] for k, v in out.items()}, borrowed


def _close(a, b, tol):
    return a is not None and b is not None and abs(a - b) <= tol


def _agree(refs, keys, tol_rel):
    """跨表守门：各表 TOTAL 读数在给定键上须与首表一致（相对容差；官方「###」溢出格为 None 时不参与比较）。

    refs = [(表名, 读数字典|None)]；每张表至少要有 tol_rel 之外可比较的键，否则视为无法核对。
    """
    base_name, base = refs[0]
    for name, rec in refs[1:]:
        if rec is None:
            continue
        checked = 0
        for k in keys:
            a, b = rec.get(k), base.get(k)
            if a is None or b is None:
                continue
            checked += 1
            if abs(a - b) > max(2.0, abs(b) * tol_rel):
                raise ValueError(f"{name}与{base_name} {k} 不一致({a:,.0f} vs {b:,.0f})")
        if checked == 0:
            raise ValueError(f"{name}与{base_name} 无可比较的读数")


def _same(a, b, tol_rel):
    """单值守门：任一为 None(官方溢出格/占位)时不判定，返回 True。"""
    if a is None or b is None:
        return True
    return abs(a - b) <= max(2.0, abs(b) * tol_rel)


def _collect_month(pages, start):
    """{(表号, 字母): 页面} → (数据月, 发布期, 落库行集)；核心表缺失或任一守门不过即抛错，绝不落半截数据。

    页面 = {"title", "rows", "unit", "published"}；非核心表官方空页/残页（rows 为 None 或经核对判为残页）
    跳过并在行集 missing 留档。数据月以各表标题月份的多数为准（核心表须在其中），个别标题笔误记入 title_outliers。
    """
    for key, pg in pages.items():             # 目录页链接错指到他表页面（如 2020-02 表 1A 指向表 4）视为缺页
        if pg["rows"] is not None and _table_key(pg["title"]) != key:
            if key in _CORE:
                raise ValueError(f"核心表({key[0]}{key[1]})页面标题非本表: {pg['title'][:60]}")
            pg["rows"], pg["mislinked"] = None, True
    absent = sorted(f"{k[0]}{k[1]}" for k in _CORE if pages.get(k, {}).get("rows") is None)
    if absent:
        raise ValueError(f"核心表缺页({','.join(absent)})")
    votes = {}
    for key, pg in pages.items():
        if key in ((1, "A"), (1, "B")):
            continue
        m = _title_ym_re.search(pg["title"])
        if m:
            votes.setdefault(f"{m.group(3)}-{int(m.group(2) or m.group(1)):02d}", []).append(f"{key[0]}{key[1]}")
    if not votes:
        raise ValueError("各表标题均无月份")
    ym = max(votes, key=lambda k: len(votes[k]))
    if any(lab in votes[month] for month in votes if month != ym for lab in ("2", "4")):
        raise ValueError(f"核心表标题月份不在多数月份 {ym} 之列")
    outliers = sorted(lab for month, labs in votes.items() if month != ym for lab in labs)
    m2 = _title_ym_re.search(pages[(2, "")]["title"])
    p_start = f"{m2.group(3)}-{int(m2.group(1)):02d}" if m2 and m2.group(2) else None   # 「,1-2.2020」= 两月合并期
    summary, release = _parse_summary(pages[(1, "B")]["rows"])
    if release != ym:
        raise ValueError(f"总值表发布期({release})与标题月份({ym})不一致")
    summ = next((x for x in summary if x["month"] == ym), None)
    annual = _parse_annual(pages[(1, "A")]["rows"]) if pages[(1, "A")]["rows"] is not None else []
    parsed, missing = {}, []
    for k, fn in _PARSERS.items():
        if fn and pages[k]["rows"] is not None:
            parsed[k] = _parse_table(k, pages[k])
    phs_parsed, borrowed = _parse_partner_hs_pair(pages)
    parsed.update(phs_parsed)
    p_total, partners = parsed[(2, "")]
    h_total, hs = parsed[(4, "")]
    sitc, regime, district, areas, fie = (parsed.get(k) for k in ((3, ""), (5, ""), (10, ""), (11, ""), (12, "")))
    enttype = {f: parsed.get((n, "")) for f, n in (("exp", 6), ("imp", 7))}      # (TOTAL, [(标签, 读数)]) | None
    loc = {b: parsed.get((n, "")) for b, n in (("importer", 8), ("consumer", 9))}
    comm = {f: parsed.get((n, ""), []) for f, n in (("exp", 13), ("imp", 14))}    # [行] (平铺列表)
    phs = {f: parsed.get((n, "")) for f, n in (("exp", 15), ("imp", 16))}
    creg = {f: parsed.get((n, ""), []) for f, n in (("exp", 17), ("imp", 18))}
    items = lambda t: t[1] if t else []              # noqa: E731  可缺表 → 行列表
    heads = lambda t: t[0] if t else None            # noqa: E731  可缺表 → TOTAL 读数
    missing = [f"{k[0]}{k[1]}{'(目录误链)' if pages[k].get('mislinked') else '(官方空页)'}"
               for k in ((1, "A"),) + tuple(_PARSERS) if k not in parsed and pages[k]["rows"] is None]

    # 跨表守门：各维度表的当月与年初累计总值须同口径（页面单位标注仅留档，口径以数值互证为准）
    if not summ:
        raise ValueError("缺 TOTAL 行或总值月记录")
    if not (_same(p_total["exp"], (summ["exp"] or 0) * _K, 2e-5)
            and _same(p_total["imp"], (summ["imp"] or 0) * _K, 2e-5)):
        raise ValueError("国别表当月总值与总值表不一致")
    _agree([("国别表", p_total), ("HS 表", h_total), ("SITC 表", heads(sitc)), ("监管方式表", heads(regime)),
            ("所在地表(经营单位)", heads(loc["importer"])), ("所在地表(消费地)", heads(loc["consumer"])),
            ("关区表", heads(district))],
           ("exp", "exp_cum", "imp", "imp_cum"), 0.001)
    for flow, no, zh in (("exp", 15, "出口"), ("imp", 16, "进口")):
        if enttype[flow] and not _same(heads(enttype[flow])["total"], h_total[f"{flow}_cum"], 0.001):
            raise ValueError(f"企业类型表({zh})年初累计与 HS 表不一致")
        by_name = {}                           # 重点商品×监管方式 与 重点商品表 的商品名重合度(解析对齐校验)
        for name, _reg, _u, _q, v, _yq, _yv in creg[flow]:
            by_name[name] = by_name.get(name, 0) + (v or 0)
        overlap = len(set(by_name) & {x[0] for x in comm[flow]})
        if creg[flow] and comm[flow] and overlap < 8:
            raise ValueError(f"重点商品×监管方式表({zh})与重点商品表仅匹配 {overlap} 项")
        if not phs[flow]:
            continue
        matched, bad = 0, None
        for p, (v, _c) in phs[flow][0].items():
            ref = partners.get(p, {}).get(flow)
            if ref is None or v is None:          # 伙伴名不在国别表 / 官方溢出格
                continue
            matched += 1
            if not _close(v, ref, max(1.0, abs(ref) * 0.005)):
                bad = p
                break
        if bad and f"{no}" in borrowed:           # 表头残缺且数值与国别表错位：官方残页，整表不采
            phs[flow] = None
            missing.append(f"{no}(官方残页:表头缺伙伴名且数值错位)")
            continue
        if bad:
            raise ValueError(f"{zh}伙伴×HS 表 {bad} TOTAL 与国别表不一致")
        if matched < 40:
            raise ValueError(f"{zh}伙伴×HS 表与国别表仅匹配 {matched} 个伙伴")
    missing = sorted(missing)
    if fie and enttype["exp"] and enttype["imp"]:
        _agree([("企业类型表 FIE 列", {"exp": heads(enttype["exp"])["fie"], "imp": heads(enttype["imp"])["fie"]}),
                ("外资企业表", {"exp": heads(fie)["exp_cum"], "imp": heads(fie)["imp_cum"]})], ("exp", "imp"), 0.001)
    for what, tp in [(f"所在地表({b})", items(t)) for b, t in loc.items()] + [
            ("HS 表", hs), ("SITC 表", items(sitc)), ("监管方式表", items(regime)), ("关区表", items(district)),
            ("特殊区域表", items(areas)), ("外资企业表", items(fie))]:
        if tp:
            _unique([(x[0], x[1]) if what == "外资企业表" else x[0] for x in tp], what)
    for flow in ("exp", "imp"):
        _unique([x[0] for x in comm[flow]], "重点商品表")  # 同名不同单位者已冠以单位
        _unique([(x[0], x[1]) for x in creg[flow]], "重点商品×监管方式表")

    return ym, release, {
        "month": ym, "missing": missing, "title_outliers": outliers, "period": p_start or ym,
        "published": pages[(2, "")]["published"],
        "units": {f"{k[0]}{k[1]}": pg["unit"] for k, pg in pages.items()},
        "annual": [(*row, ym) for row in annual],
        "summary": [x for x in summary if x["month"] >= start],
        "partner": [(ym, p, v["kind"], v["block"], _usd(v["exp"]), _usd(v["imp"]), _usd(v["exp_cum"]),
                     _usd(v["imp_cum"]), v["yoy_exp"], v["yoy_imp"]) for p, v in partners.items()],
        "hs": [(ym, h, lvl, name, *_usd_all(r)) for h, lvl, name, r in hs],
        "sitc": [(ym, code, lvl, name, *_usd_all(r)) for code, lvl, name, r in items(sitc)],
        "regime": [(ym, name, *_usd_all(r)) for name, r in items(regime)],
        "enttype": [(ym, flow, name, *[_usd(x) for x in (r["total"], r["soe"], r["fie"], r["poe"], r["other"],
                                                          r["fie_cjv"], r["fie_ejv"], r["fie_foe"])],
                     r["yoy_total"], r["yoy_soe"], r["yoy_fie"], r["yoy_poe"], r["yoy_other"])
                    for flow, tp in enttype.items() for name, r in items(tp)],
        "location": [(ym, basis, name, parent, *_usd_all(r))
                     for basis, tp in loc.items() for name, parent, r in items(tp)],
        "district": [(ym, name, *_usd_all(r, ("total", "total_cum", "exp", "exp_cum", "imp", "imp_cum")))
                     for name, r in items(district)],
        "area": [(ym, name, cat, *_usd_all(r, ("total", "total_cum", "exp", "exp_cum", "imp", "imp_cum")))
                 for name, cat, r in items(areas)],
        "fie": [(ym, name, ent, *_usd_all(r)) for name, ent, r in items(fie)],
        "commodity": [(ym, flow, *_usd_comm(row)) for flow in comm for row in comm[flow]],
        "commodity_regime": [(ym, flow, name, reg, unit, q, _usd(v), yq, yv)
                             for flow in creg for name, reg, unit, q, v, yq, yv in creg[flow]],
        "partner_hs": [(ym, flow, p, h, _usd(v), _usd(c)) for flow in phs if phs[flow] for p, h, v, c in phs[flow][1]],
    }


def _usd_all(r, usd_keys=("exp", "exp_cum", "imp", "imp_cum")):
    """读数字典 → (金额键美元化…, 其余同比键按原顺序原样)。"""
    return (*[_usd(r[k]) for k in usd_keys], *(v for k, v in r.items() if k not in usd_keys))


def _usd_comm(row):
    name, rank, unit, q_m, v_m, q_c, v_c, yq, yv, parent = row
    return (name, rank, unit, q_m, _usd(v_m), q_c, _usd(v_c), yq, yv, parent)


_TABLES = (   # 行集键 → (表名, 列)
    ("partner", "cn_partner_monthly", ["month", "partner", "kind", "block", "exp_usd", "imp_usd", "exp_cum_usd",
                                       "imp_cum_usd", "yoy_exp", "yoy_imp"]),
    ("hs", "cn_hs2_monthly", ["month", "hs", "lvl", "name", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd",
                              "yoy_exp", "yoy_imp"]),
    ("sitc", "cn_sitc_monthly", ["month", "code", "lvl", "name", "exp_usd", "exp_cum_usd", "imp_usd",
                                 "imp_cum_usd", "yoy_exp", "yoy_imp"]),
    ("regime", "cn_regime_monthly", ["month", "regime", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd",
                                     "yoy_exp", "yoy_exp_cum", "yoy_imp", "yoy_imp_cum"]),
    ("enttype", "cn_enttype_monthly", ["month", "flow", "regime", "total_ytd_usd", "soe_ytd_usd", "fie_ytd_usd",
                                       "poe_ytd_usd", "other_ytd_usd", "fie_cjv_ytd_usd", "fie_ejv_ytd_usd",
                                       "fie_foe_ytd_usd", "yoy_total", "yoy_soe", "yoy_fie", "yoy_poe",
                                       "yoy_other"]),
    ("location", "cn_location_monthly", ["month", "basis", "region", "parent", "exp_usd", "exp_cum_usd", "imp_usd",
                                         "imp_cum_usd", "yoy_exp", "yoy_imp"]),
    ("district", "cn_district_monthly", ["month", "district", "total_usd", "total_cum_usd", "exp_usd", "exp_cum_usd",
                                         "imp_usd", "imp_cum_usd", "yoy_total", "yoy_exp", "yoy_imp"]),
    ("area", "cn_area_monthly", ["month", "area", "category", "total_usd", "total_cum_usd", "exp_usd",
                                 "exp_cum_usd", "imp_usd", "imp_cum_usd", "yoy_total", "yoy_exp", "yoy_imp"]),
    ("fie", "cn_fie_monthly", ["month", "region", "ent", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd",
                               "yoy_exp", "yoy_imp"]),
    ("commodity", "cn_commodity_monthly", ["month", "flow", "commodity", "rank", "unit", "qty_m", "value_usd",
                                           "qty_cum", "value_cum_usd", "yoy_qty", "yoy_value", "parent"]),
    ("commodity_regime", "cn_commodity_regime_monthly", ["month", "flow", "commodity", "regime", "unit", "qty_ytd",
                                                         "value_ytd_usd", "yoy_qty", "yoy_value"]),
    ("partner_hs", "cn_partner_hs_monthly", ["month", "flow", "partner", "hs", "value_usd", "value_cum_usd"]),
)


def _write_month(conn, release, data):
    """一个月的全部读数在同一事务内写入；partner_monthly(CN) 取 1B 序列（含历史月修订）。"""
    extra_keys = ("bal", "cum_total", "cum_exp", "cum_imp", "cum_bal", "yoy_total", "yoy_exp", "yoy_imp",
                  "yoy_cum_total", "yoy_cum_exp", "yoy_cum_imp", "mom_total", "mom_exp", "mom_imp")
    pm = []
    for s in data["summary"]:
        extra = {"unit": "USD_M", "src": "GACC 1B", "release": release}
        extra.update({k: s[k] for k in extra_keys if s[k] is not None})
        if s["period"]:                       # 两月合并期(2020-01/02)：只有合计，无单月值
            extra["period"] = f"{s['period']}/{s['month']}"
        pm.append(("CN", s["month"], s["exp"], s["imp"], json.dumps(extra, ensure_ascii=False)))
    n = db.upsert_many(conn, "partner_monthly",
                       ["country", "date", "exp_total", "imp_total", "extra"], pm)
    n += db.upsert_many(conn, "cn_annual",
                        ["year", "total_m", "exp_m", "imp_m", "bal_m", "yoy_total", "yoy_exp", "yoy_imp", "release"],
                        data["annual"])
    n += db.upsert_many(conn, "cn_bulletin_issue",
                        ["month", "p_start", "p_end", "published", "units", "tables"],
                        [(data["month"], data["period"], release, data["published"],
                          json.dumps(data["units"], ensure_ascii=False), len(_WANTED) - len(data["missing"]))])
    for key, table, cols in _TABLES:
        n += db.upsert_many(conn, table, cols, data[key])
    return n


def _fetch_month(links, start):
    """依次抓取一个月的 19 页；返回 (数据月, 发布期, 落库行集)。"""
    pages = {}
    for key in _WANTED:
        page_html = _http(links[key])
        try:
            rows = _table_rows(page_html)
        except ValueError:          # 官方空页（标题在、正文无数据表）：非核心表跳过并留档
            if key in _CORE:
                raise
            rows = None
        pages[key] = {"title": _title(page_html), "rows": rows,
                      "indent": _indents(page_html) if key in ((13, ""), (14, "")) and rows is not None else None,
                      "unit": _meta(page_html, r"Unit:\s*([^<\s][^<]*)"),
                      "published": _meta(page_html, r'<div class="atcl-date">\s*([^<]+?)\s*</div>')}
        net.polite_sleep(_SLEEP)
    return _collect_month(pages, start)


def _current_page_years(months_in_order, prev_ym):
    """当期目录页各链接月份的年份：页面按时间先后列出（跨年时上年月份排在最前），最新链接不晚于 prev_ym。"""
    mons = list(months_in_order)
    if not mons:
        return {}
    py, pm = int(prev_ym[:4]), int(prev_ym[5:7])
    year = py if mons[-1] <= pm else py - 1
    out = {}
    for i in range(len(mons) - 1, -1, -1):
        out[mons[i]] = year
        if i and mons[i - 1] > mons[i]:        # 前一项月份更大 = 跨入上一年（如 Dec → Jan）
            year -= 1
    return out


def run(conn, cfg, backfill=False):
    start = (cfg.get("chinacustoms") or {}).get("start", "2019-01")
    now_ym = time.strftime("%Y-%m")
    prev_ym = _shift(now_ym, -1)            # 当月数据次月才发布
    cur = (conn.execute(_MAX_SQL).fetchone()[0] or "") if not backfill else ""
    lo = start if backfill else max(start, _shift(cur or start, -_REFRESH))
    if lo > prev_ym:
        print(f"[chinacustoms] 目标窗口为空({lo} > {prev_ym})")
        return
    this_year = int(now_ym[:4])
    cands, fetched = {}, {}                 # (年, 月) → {表: URL}
    for year in range(int(lo[:4]), int(prev_ym[:4]) + 1):
        sources = []
        if year < this_year:
            sources.append((_ARCHIVE.format(year=year), (year,)))
        if year >= this_year - 1:
            # 当期页跨年初期仍挂着上年月份：年份按页面顺序与最新发布月判定，不能把当期各月同时按两个年份试探
            sources.append((_INDEX, None))
        for url, label_years in sources:
            if url not in fetched:
                try:
                    fetched[url] = _index_links(_http(url))
                except Exception as e:  # noqa: BLE001 单个目录页失败不中断其余年份
                    fetched[url] = {}
                    print(f"[chinacustoms] 目录页失败 {url}: {e}")
                net.polite_sleep(_SLEEP)
            # 当期页（label_years 为空）各链接的年份由页面顺序决定；往年归档页年份即目录年份
            page_years = {} if label_years else _current_page_years(
                next(iter(fetched[url].values()), {}).keys() if fetched[url] else [], prev_ym)
            for key, months in fetched[url].items():
                for mon, u in months.items():
                    ly = label_years[0] if label_years else page_years.get(mon)
                    if ly is not None and lo <= f"{ly}-{mon:02d}" <= prev_ym:
                        cands.setdefault((ly, mon), {})[key] = u
    # 增量：目录页尚无新月份时只取了目录页即返回；旧月份仅在 新月份入库时 一并回刷
    if cur and cands and max(cands) <= (int(cur[:4]), int(cur[5:7])):
        print(f"[chinacustoms] 目录页无新发布月份(库内最新 {cur})，跳过")
        return
    n, missing = 0, []
    for (year, mon), links in sorted(cands.items()):
        label = f"{year}-{mon:02d}"
        if len(links) != len(_WANTED):
            missing.append(f"{label}(仅 {len(links)}/{len(_WANTED)} 表已发布)")
            continue
        try:
            ym, release, data = _fetch_month(links, start)
        except Exception as e:  # noqa: BLE001
            missing.append(label)
            print(f"[chinacustoms] {label} 失败: {e}")
            continue
        if not lo <= ym <= prev_ym:
            print(f"[chinacustoms] {label} 实为 {ym}，不在目标窗口内，跳过")
            continue
        try:
            got = _write_month(conn, release, data)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        n += 1
        notes = [f"跳过 {','.join(data['missing'])}" if data["missing"] else "",
                 f"标题月份笔误 {','.join(data['title_outliers'])}" if data["title_outliers"] else ""]
        print(f"[chinacustoms] {ym} 入库 {got} 行(发布期 {release}" + (f"，{'；'.join(n for n in notes if n)}" if any(notes) else "") + ")")
    print(f"[chinacustoms] 处理 {n} 个月(目标 {len(cands)} 个)")
    if cands and n == 0:
        raise RuntimeError(
            f"chinacustoms 全部 {len(cands)} 个目标月采集失败({', '.join(missing[:6])},疑英文网不可达)")
    if missing:
        print(f"[chinacustoms] 缺失 {len(missing)} 月(重跑幂等续采): {', '.join(missing)}")
