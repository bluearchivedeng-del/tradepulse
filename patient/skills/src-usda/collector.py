"""USDA PSD 供需平衡表采集器(PSD Online 内部查询接口,免 key)。

端点 POST https://apps.fas.usda.gov/PSDOnlineApi/api/query/RunQuery
(PSD Online 网页自用的查询服务,开放访问;官方 OpenData API 需免费 key,
 本端点与其同数据)。请求体格式参照 openbb-government-us 源码(psd_codes)。
随 WASDE 月更(约 10-12 日发布);采集默认每次运行都请求、幂等覆盖(2026-10-27 用户裁决),上次拉取时间见 data/.psd_fetch_state。
2026-10-27 起为本台唯一供需源(用户裁决:控制台供需节弃跨机构对照,
PSD=全球粮油供需公认基准);psd_start_year=2010(2010/11 起 17 个营销年,
窗口经三轮裁决从 1960 全史→1995/96→2010/11 收窄——保留 2012 前后危机
参照与中国收储富足段;API 可回溯 1960/61,改 config 即可扩窗)。
历年数值=当前修订口径(随 WASDE 逐月更新)。
属性代码:production=28, exports=88, ending_stocks=176, imports=57,
total_supply=86, domestic_consumption=125(2026-11-19 用户裁决顶替
beginning_stocks 20——生成器零消费且恒等可复得(ts−28−57);官方消费
直取免去生成器自算,请求数不变。切换前全矩阵实测官方 125 ≡ 自算
(总供给−出口−期末):5 品种 × 12 国 × 2010/11-2027/28 共 1,003 格零偏差)。
食糖无 125 属性(探针实测,PSD 不发布糖消费),保 20 维持供给侧完整,
糖消费继续由生成器自算(糖官方需求侧锚=总分配 178−期末,口径详见 docs)。
"""

import csv
import json
import re
import time
import urllib.request
from datetime import datetime

from . import db

URL = "https://apps.fas.usda.gov/PSDOnlineApi/api/query/RunQuery"
_HEADERS = {
    "User-Agent": "trade-pulse/0.1 (personal research)",
    "Content-Type": "application/json",
}
_YEAR_KEY = re.compile(r"^(\d{4})/(\d{4})$")


def _payload(commodity_code, attr_ids, country_codes, years):
    return {
        "queryId": 0,
        "commodityGroupCode": None,
        "commodities": [commodity_code],
        "attributes": attr_ids,
        "countries": country_codes,
        "marketYears": years,
        "chkCommoditySummary": False,
        "chkAttribSummary": False,
        "chkCountrySummary": False,
        "commoditySummaryText": "",
        "attribSummaryText": "",
        "countrySummaryText": "",
        "optionColumn": "year",
        "chkTopCountry": False,
        "topCountryCount": "",
        "chkfileFormat": False,
        "chkPrevMonth": False,
        "chkMonthChange": False,
        "chkCodes": False,
        "chkYearChange": False,
        "queryName": "",
        "sortOrder": "Commodity/Attribute/Country",
        "topCountryState": False,
    }


def fetch_psd(commodity_code, attr_ids, country_codes, years, retries=3):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                URL, data=json.dumps(_payload(
                    commodity_code, attr_ids, country_codes, years)
                ).encode("utf-8"), headers=_HEADERS, method="POST")
            with urllib.request.urlopen(req, timeout=120) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            return payload.get("queryResult") or []
        except Exception as e:  # noqa: BLE001
            last_err = e
        if attempt < retries:
            time.sleep(attempt * 3)
    raise last_err


def _parse_rows(commodity, rows):
    """把 '2025/2026' 列式响应转为长表行。

    该 API 只在每个分组的首行填 attribute/country 等组名字段,
    同组后续行为 null(实测:按国家字母序,阿根廷总在首行)——
    逐属性请求 + 组名前向填充保证字段完整。
    """
    out = []
    last_attr = ""
    for r in rows:
        raw_attr = (r.get("attribute") or "").strip()
        if raw_attr:
            last_attr = raw_attr.lower().replace(" ", "_")
        attribute = last_attr
        country = (r.get("country") or "").strip() or "World"
        unit = (r.get("unit Description") or "").strip()
        for k, v in r.items():
            m = _YEAR_KEY.match(k)
            if m and v is not None:
                out.append((commodity, attribute, country,
                            f"{m.group(1)}/{m.group(2)[2:]}", float(v), unit))
    return out


ATTR_IDS = [28, 88, 176, 57, 86, 125]
# 食糖例外:无官方消费 125,保留 beginning_stocks 20(见模块 docstring)
SUGAR_ATTR_IDS = [28, 88, 176, 57, 86, 20]

# —— FAS 官方报告 circular 发布日登记(2026-11-19 用户裁决接入§六;同日
# 三轮改版:外链制不下载 PDF)——HEAD 读 Last-Modified(挂网日)判新,只把
# 发布日登记进 circular_issue,页面链接直达源站;日常零流量。节奏:月刊族
# grain/oilseeds 随每月 WASDE(10-12 日),糖报 5/11 月半年刊;家族另有
# cotton/dairy/coffee/citrus(探针 200,2026-11-19 用户裁决不加)。同名 URL
# 每次发布整份覆盖(链接永远开当前期),历史期源头即逝——取舍用户知悉。
CIRC_URL = "https://apps.fas.usda.gov/psdonline/circulars/{}.pdf"


def collect_circulars(conn, cfg):
    import email.utils
    series = cfg.get("circulars") or ["grain", "oilseeds", "sugar"]
    n_new = 0
    for s in series:
        url = CIRC_URL.format(s)
        try:
            last = conn.execute(
                "SELECT MAX(published) FROM circular_issue WHERE series=?",
                (s,)).fetchone()[0]
            req = urllib.request.Request(
                url, method="HEAD",
                headers={"User-Agent": _HEADERS["User-Agent"]})
            with urllib.request.urlopen(req, timeout=60) as resp:
                lm = resp.headers.get("Last-Modified")
            if not lm:
                print(f"[usda] circular {s}:响应无 Last-Modified 头,跳过")
                continue
            pub = email.utils.parsedate_to_datetime(lm).strftime("%Y-%m-%d")
            if pub == last:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO circular_issue VALUES (?,?,?)",
                (s, pub, datetime.now().strftime("%Y-%m-%d %H:%M")))
            conn.commit()
            n_new += 1
            print(f"[usda] circular {s} 新刊挂网 {pub}(登记发布日,不下载)")
        except Exception as e:  # noqa: BLE001 单系列隔离,不拖 PSD 腿
            print(f"[usda] circular {s} 采集失败:{e}")
    return n_new

# 上次拉取时间戳(data/ 已 gitignore):2026-10-27 用户裁决——默认每次运行
# 都请求(幂等覆盖,节假日漏跑的日子下次运行自然补上);每次运行开头核对
# 上次拉取时间并打印,成功后更新,漏跑与否一眼可查。(同日早前的月度门闩
# 设计已被此裁决推翻,勿复加。)
_STATE_FILE = db.REPO_ROOT / "data" / ".psd_fetch_state"


def _last_fetch():
    try:
        return _STATE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "从未"


def _backup_csvs(conn):
    """PSD 两表的 CSV 旁路备份(⑮ 用户裁决:防未来库结构调整/误删事故)。
    每次成功采集后全量重写 data/backup/*.csv——与表结构解耦,恢复时按
    表头重建即可;psd_annual 可由源头重拉,psd_vintage 不可回补(重点保护)。"""
    bdir = db.REPO_ROOT / "data" / "backup"
    bdir.mkdir(parents=True, exist_ok=True)
    for table in ("psd_annual", "psd_vintage"):
        cur = conn.execute(f"SELECT * FROM {table}")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        path = bdir / f"{table}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            w.writerows(rows)
        print(f"[usda] CSV 备份 {table} → data/backup/{path.name}({len(rows)} 行)")


def _monthly_snapshot(conn):
    """psd_annual 全量快照归档(⑭ WASDE 修订轨迹),双触发(2026-11-03 合入,
    外部审计建议"变更即快照",取代纯月度门闩):
      ① 月度基线:每月首采必归档(与历史节奏兼容);
      ② 变更触发:本月已有快照但 psd_annual 与之存在数值差异 → 追加当日快照
        ——WASDE 发布当天 collect 即入档,修订表当日晚间可见,不必等下月首采。
    幂等:当日已有快照则跳过。同月多份快照属预期(展示层按需取首/末份);
    历史月份不可回补,归档须持续勿中断。"""
    today = datetime.now().strftime("%Y-%m-%d")
    latest = conn.execute(
        "SELECT MAX(snapshot_date) FROM psd_vintage").fetchone()[0]
    if latest == today:
        return
    reason = "月度基线(每月首采)"
    if latest and latest[:7] == today[:7]:
        # 本月已有快照:与当前 psd_annual 逐行比对,无差异则不归档
        n_diff = conn.execute(
            "SELECT COUNT(*) FROM psd_annual a LEFT JOIN psd_vintage v "
            "ON v.snapshot_date=? AND v.commodity=a.commodity "
            "AND v.attribute=a.attribute AND v.country=a.country "
            "AND v.marketing_year=a.marketing_year "
            "WHERE v.commodity IS NULL OR v.value <> a.value",
            (latest,)).fetchone()[0]
        if not n_diff:
            return
        reason = f"检测到数值变更({n_diff} 行异于 {latest})"
    conn.execute(
        "INSERT OR REPLACE INTO psd_vintage SELECT ?, commodity, attribute, "
        "country, marketing_year, value, unit FROM psd_annual", (today,))
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM psd_vintage WHERE snapshot_date "
                     "= ?", (today,)).fetchone()[0]
    print(f"[usda] WASDE 修订快照归档 {today}({reason}):{n} 行 → psd_vintage")


def run(conn, cfg):
    print(f"[usda] 上次拉取:{_last_fetch()};本次拉取(每次运行都请求,"
          "幂等覆盖)")
    start_year = cfg.get("psd_start_year", 2015)
    years = list(range(start_year, datetime.now().year + 2))
    countries = cfg.get("psd_countries", ["R00"])
    results = {}
    for e in cfg.get("psd", []):
        parsed = []
        for attr_id in (SUGAR_ATTR_IDS if e["id"] == "sugar"
                        else ATTR_IDS):  # 逐属性请求,规避批量响应的空字段
            rows = fetch_psd(e["code"], [attr_id], countries, years)
            parsed.extend(_parse_rows(e["id"], rows))
            time.sleep(0.5)
        conn.execute("DELETE FROM psd_annual WHERE commodity=?", (e["id"],))
        db.upsert_many(conn, "psd_annual",
                       ["commodity", "attribute", "country",
                        "marketing_year", "value", "unit"], parsed)
        conn.commit()
        results[e["id"]] = len(parsed)
        n_countries = len({r[2] for r in parsed})
        print(f"[usda] {e['name']}({e['id']}) 写入 {len(parsed)} 条"
              f"({n_countries} 国别)")
    if results:
        _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STATE_FILE.write_text(datetime.now().strftime("%Y-%m-%d %H:%M"),
                               encoding="utf-8")
        _monthly_snapshot(conn)
        _backup_csvs(conn)
    collect_circulars(conn, cfg)
    return results
