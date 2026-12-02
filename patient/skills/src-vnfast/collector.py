"""越南 NSO 越语站《月度社会经济报告》快报腿——实体层·伙伴侧最快读数。

2026-11-17 快报腿立项(用户裁决:晴雨表改由快报喂,品目面板保持 E 表
品类级;快报原始观测存档,E 表终值到达后自动修正)。定位:把越南
partner_monthly 的等待窗口从 E 表的 M+3~4 周缩短到 **M+6 天**
(数据月 M 在 M+1 月 6 日前后随月报帖发布),中→越→美转口链的
当月总量/两腿先行读数由此到位。

端点与发布形态判例(2026-11-17 本机实测,全 10 期核过):
- 序列导航页 `/bao-cao-tinh-hinh-kinh-te-xa-hoi-hang-thang/`
  (/page/N/ 翻页,现 10 期=2026-01 起整整一年,更早无存档);
  帖 URL 在 /bai-top/{y}/{mm}/ 或 /tin-tuc-thong-ke/{y}/{mm}/ 下,
  **数据年=URL 年份(文件夹年),数据月=slug 里的 thang-X/quy-X**
  (月名:mot/hai/ba/tu/nam/sau/bay/tam/chin/muoi/muoi-mot/muoi-hai;
  季帖 quy-i/ii/iii=3/6/9 月)——⚠️ 5 月帖 slug 官方笔误写
  "nam-2025-2"而真实数据是 2026-05,故**勿用 slug 里的 nam-YYYY
  取年,以文件夹年为准**;
- 正文为 HTML(非 PDF),句式两代并存:**1 月帖"Kim ngạch …
  tháng 01/2026 đạt"**、**10 月帖省略前缀"Xuất khẩu hàng hóa
  tháng Mười đạt"**——一律按句子分段(句号+&#8211; 条目符)+
  关键词组匹配,取句内首个 "đạt N tỷ USD",N 为越南数字格式
  (点=千分位,逗=小数);"Tổng kim ngạch"(总额句)/"Tính chung"
  (累计句)/"thị trường"(市场句)必须排除,防串行;
- 帖内可得字段:当月出口/进口(十亿$,初步值 sơ bộ)、对美出口
  累计、自华进口累计(Hoa Kỳ 是最大出口市场/Trung Quốc 是最大
  进口来源句式)——**当月对华/对美腿 = 本帖累计 − 上帖累计**
  (1 月帖累计=当月值);差分腿含修订噪声(实测多数 <1%,最差
  4 月 −7.4%),入库仅作补位、终值到位即被覆盖,偏差自愈;
- FDI/内资区拆分为快报独有维度(本轮未入库,渲染需要时再扩)。

写库纪律(修正机制的根基):
- **原始观测存档** vn_fast_monthly(单位十亿$原样,含帖 URL 与
  抓取时间),永不丢档——这就是"历史存档";
- **partner_monthly 只补位**:仅当该月无行、或行 extra.basis=
  'fast' 时才写(extra 带 basis='fast' 标旗,渲染层显示"初步");
  E 表(vietnam.py)INSERT OR REPLACE 整行覆盖后 basis 消失,
  快报腿此后永不回写该月——**YoY 的基期与现期随 E 表逐月到位
  收敛到终值口径**,初步值不会永久滞留库内;
- 幂等:帖内容修订后重跑即刷新档案与快报行(仍只碰未被终值
  接管的月份)。
"""
import json
import re
import time
import urllib.request

from . import db

_BASE = "https://www.nso.gov.vn"
_CAT = "/bao-cao-tinh-hinh-kinh-te-xa-hoi-hang-thang/"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_SLEEP = 0.5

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
_RETRIES = 3


def _get(url, binary=False, retries=_RETRIES):
    last = None
    for a in range(retries):
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            return data if binary else data.decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001 偶发网络抖动退避重试
            last = e
            if a + 1 < retries:
                time.sleep(2 * (a + 1))
    raise RuntimeError(f"NSO 快报请求失败 {url}: {last}")


def _num(s):
    return float(s.replace(".", "").replace(",", "."))


def _infer_year(folder_year, folder_mm, data_mon):
    """文件夹年与月 → 数据年：12 月报于次年 1–2 月发布时回退上年，仍免疫 5 月 slug 笔误。"""
    if data_mon == 12 and folder_mm <= 2:
        return folder_year - 1
    return folder_year


def _posts(known_months=None):
    """导航页(含翻页)→ [(数据年月, 帖URL)],按数据月升序。
    known_months 非空(增量模式):某页发现的帖子全部已在库且无新月时提前止翻。"""
    out = {}
    for page in range(1, 7):
        url = _BASE + (_CAT if page == 1 else f"{_CAT}page/{page}/")
        try:
            html = _get(url)
        except Exception:  # noqa: BLE001 翻页尽头 404=正常止步
            break
        found = 0
        page_new = 0
        for href, year, folder_mm in _RE_POST.findall(html):
            m = _RE_SLUG.search(href)
            if not m:
                continue
            key = m.group(1) or m.group(2)          # quy 罗马 / thang 月名
            mon = _SLUG_MONTH.get(key.rstrip("-"))
            if not mon:
                continue
            data_y = _infer_year(int(year), int(folder_mm), mon)
            ym = f"{data_y:04d}-{mon:02d}"
            out[(data_y, mon)] = href
            found += 1
            if known_months is None or ym not in known_months:
                page_new += 1
        if not found:
            break
        if known_months is not None and page_new == 0:
            break
        time.sleep(_SLEEP)
    return sorted((f"{y:04d}-{m:02d}", u) for (y, m), u in out.items())


def _parse(html):
    """帖正文 → {exp, imp, cum_us, cum_cn}(十亿$,缺字段为 None)。"""
    text = re.sub(r"<script.*?</script>|<style.*?</style>", "", html,
                  flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", text).split())
    d = {}
    for seg in re.split(r"(?<=\.)\s+|&#8211;", text):
        L = seg.lower()
        if "tính chung" in L or "tổng kim ngạch" in L or "thị trường" in L:
            continue
        if ("xuất khẩu hàng hóa" in L and "tháng" in L and "đạt" in L
                and "exp" not in d):
            mm = _RE_NUM.search(seg)
            if mm:
                d["exp"] = _num(mm.group(1))
        if ("nhập khẩu hàng hóa" in L and "đạt" in L and "imp" not in d):
            mm = _RE_NUM.search(seg)
            if mm:
                d["imp"] = _num(mm.group(1))
    for seg in re.split(r"(?<=\.)\s+|&#8211;", text):
        L = seg.lower()
        if "hoa kỳ là thị trường xuất khẩu lớn nhất" in L and "us" not in d:
            mm = _RE_NUM.search(seg)
            if mm:
                d["us"] = _num(mm.group(1))
        if ("trung quốc là thị trường nhập khẩu lớn nhất" in L
                and "cn" not in d):
            mm = _RE_NUM.search(seg)
            if mm:
                d["cn"] = _num(mm.group(1))
    return {"exp": d.get("exp"), "imp": d.get("imp"),
            "cum_us": d.get("us"), "cum_cn": d.get("cn")}


def run(conn, cfg, backfill=False):
    # 从 SQLite 历史档案加载已有期号，统一以 DB 保存历史、增量只抓缺口与最新 2 期
    db_arch = {
        m: {"exp": e, "imp": i, "cum_us": u, "cum_cn": c}
        for m, e, i, u, c in conn.execute(
            "SELECT month, exp_b, imp_b, cum_exp_us_b, cum_imp_cn_b "
            "FROM vn_fast_monthly"
        )
    }
    posts = _posts(known_months=None if backfill else set(db_arch))
    print(f"[vnfast] 发现月报帖 {len(posts)} 期"
          f"({posts[0][0]}~{posts[-1][0]})" if posts else
          "[vnfast] 未发现月报帖(序列页空?)")
    recent_months = {m for m, _ in posts[-2:]}
    target_posts = (
        posts if backfill
        else [(m, u) for m, u in posts if m not in db_arch or m in recent_months]
    )
    arch = dict(db_arch)
    fetched_n = 0
    now = time.strftime("%Y-%m-%d %H:%M")
    for month, url in target_posts:
        try:
            d = _parse(_get(url))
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
            [(month, d["exp"], d["imp"], d["cum_us"], d["cum_cn"],
              url, now)])
        conn.commit()
        time.sleep(_SLEEP)
    # 差分国别腿:当月腿=本帖累计−上帖累计(1 月累计=当月;上月帖
    # 缺档则该月腿置空,绝不跨月差分——两月和会冒充单月值)
    prev = {}
    n = 0
    for month in sorted(arch):
        py, pm = int(month[:4]), int(month[5:7])
        prev_key = f"{py}-{pm - 1:02d}" if pm > 1 else f"{py - 1}-12"
        contiguous = prev.get("month") == prev_key
        base_us = prev.get("us") if (contiguous and month != f"{py}-01") else (
            0 if month == f"{py}-01" else None)
        base_cn = prev.get("cn") if (contiguous and month != f"{py}-01") else (
            0 if month == f"{py}-01" else None)
        leg_us = leg_cn = None
        if arch[month]["cum_us"] is not None and base_us is not None:
            leg_us = arch[month]["cum_us"] - base_us
        if arch[month]["cum_cn"] is not None and base_cn is not None:
            leg_cn = arch[month]["cum_cn"] - base_cn
        d = arch[month]
        # 补位纪律:该月无行、或仍是快报行(basis=fast)才写;
        # E 表终值整行覆盖后 basis 消失,快报永不回写
        row = conn.execute(
            "SELECT extra FROM partner_monthly WHERE country='VN' "
            "AND date=?", (month,)).fetchone()
        basis = None
        if row and row[0]:
            try:
                basis = json.loads(row[0]).get("basis")
            except ValueError:
                pass
        if row and basis != "fast":
            prev = {"month": month, "us": arch[month]["cum_us"], "cn": arch[month]["cum_cn"]}
            continue
        if not (d["exp"] and d["imp"]):        # 总量缺一不写,防半行
            prev = {"month": month, "us": arch[month]["cum_us"], "cn": arch[month]["cum_cn"]}
            continue
        extra = {"unit": "USD_M", "src": "NSO 月报帖(快报 M+6)",
                 "basis": "fast"}
        if leg_us is not None and leg_us > 0:
            extra["exp_to_us"] = round(leg_us * 1000, 1)
        db.upsert_many(
            conn, "partner_monthly",
            ["country", "date", "exp_total", "imp_total",
             "exp_to_chn", "imp_from_chn", "extra"],
            [("VN", month, round(d["exp"] * 1000, 1),
              round(d["imp"] * 1000, 1), None,
              round(leg_cn * 1000, 1) if leg_cn and leg_cn > 0 else None,
              json.dumps(extra, ensure_ascii=False))])
        conn.commit()
        n += 1
        prev = {"month": month, "us": arch[month]["cum_us"], "cn": arch[month]["cum_cn"]}
    finals = conn.execute(
        "SELECT COUNT(*) FROM partner_monthly WHERE country='VN' "
        "AND (extra IS NULL OR extra NOT LIKE '%\"basis\": \"fast\"%')"
    ).fetchone()[0]
    print(f"[vnfast] 档案 {len(arch)} 期(本轮新抓/刷新 {fetched_n} 期);快报补位写入/刷新 {n} 月"
          f"(终值已锁定 {finals} 月不动)")
