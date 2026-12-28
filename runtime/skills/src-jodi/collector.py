"""JODI-Oil 世界数据库——全球(含非 OECD)月度油品库存(第 19 个采集器 tp.jodi)。

下载地址(免注册、免 Key、直连):
  https://www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/primary/
  当年: primaryyear{YYYY}.csv(年初至今)   历年: {YYYY}.csv(2002 起)
CSV 列: REF_AREA,TIME_PERIOD,ENERGY_PRODUCT,FLOW_BREAKDOWN,UNIT_MEASURE,OBS_VALUE,ASSESSMENT_CODE

量纲红线:UNIT_MEASURE=CONVBBL 是「桶/吨」密度换算因子,不是库存值——实测 US 2026-01:
KBBL=676,671 / KTONS=91,442 / CONVBBL=7,400=1000×(KBBL/KTONS),JP 同构。
本采集器只认 KBBL(千桶),其余单位(含 CONVBBL)一律跳过;OBS_VALUE 的 `..`/`-`/`x`
缺失标记解析为 None 不落库。增量=仅当年文件全量覆盖写入(吸收各国回溯修订),
backfill 自 config.jodi.start_year 起逐年下载。
"""
import csv
import io
import re
import time
from datetime import date

from . import db, net

BASE = ("https://www.jodidata.org/_resources/files/downloads/"
        "oil-data/annual-csv/primary")
UA = "Python-urllib trade-pulse/0.1 (personal research)"
_SLEEP = 1.5                     # backfill 逐年下载间隔(秒)
_TIMEOUT = 300                   # 全年 CSV 数十 MB,放宽单请求超时
_MAX_BYTES = 128 * 1024 * 1024
_COLS = ("ref_area", "energy_product", "flow", "period", "value", "unit", "fetched_at")
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_MISSING = {"", "..", "-", "x", "X", "NA", "N/A"}


def _csv_url(year, today):
    """当年文件为 primaryyear{YYYY}.csv(年初至今),往年为 {YYYY}.csv。"""
    return f"{BASE}/{'primaryyear' if year == today.year else ''}{year}.csv"


def _year_rows(year, areas, products, flows, today):
    """下载单年 primary CSV 并过滤出 (区域, 品目, 流量, 期号, 值) 行;只认 KBBL。"""
    text = net.fetch(_csv_url(year, today), headers={"User-Agent": UA},
                     timeout=_TIMEOUT, retries=3, backoff=5, max_bytes=_MAX_BYTES)
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        if (r.get("UNIT_MEASURE") != "KBBL"
                or r.get("REF_AREA") not in areas
                or r.get("ENERGY_PRODUCT") not in products
                or r.get("FLOW_BREAKDOWN") not in flows):
            continue
        period = str(r.get("TIME_PERIOD") or "")
        raw = str(r.get("OBS_VALUE") or "").strip()
        if not _MONTH_RE.match(period) or raw in _MISSING:
            continue
        try:
            v = float(raw)
        except ValueError:
            continue
        if v == v and v > 0:                       # 剔 NaN/非正占位
            rows.append((r["REF_AREA"], r["ENERGY_PRODUCT"], r["FLOW_BREAKDOWN"],
                         period, v, "KBBL", ""))
    return rows


def run(conn, cfg, backfill=False):
    conf = cfg.get("jodi") or {}
    areas = {str(a).upper() for a in conf.get("areas", [])}
    products = {str(p).upper() for p in conf.get("products", ["CRUDEOIL"])}
    flows = {str(f).upper() for f in conf.get("flows", ["CLOSTLV"])}
    if not areas or not flows:
        print("[jodi] config 未配置 areas/flows,本次跳过采集")
        return 0
    today = date.today()
    start = int(conf.get("start_year", 2015))
    years = list(range(start, today.year + 1)) if backfill else [today.year]
    fetched_at = time.strftime("%Y-%m-%d %H:%M:%S")
    total, hit = 0, 0
    for i, year in enumerate(years):
        if i:
            time.sleep(_SLEEP)
        rows = _year_rows(year, areas, products, flows, today)
        if not rows:
            raise RuntimeError(f"JODI {year} 年文件过滤后为空(疑列名/单位口径变更,拒写空批)")
        total += db.upsert_many(conn, "jodi_stocks", _COLS,
                                [r[:6] + (fetched_at,) for r in rows])
        conn.commit()
        hit += 1
        print(f"[jodi] {year} 年文件写入 {len(rows)} 行(至 {max(r[3] for r in rows)})")
    if not hit:
        print("[jodi] 无可下载年份,跳过")
        return 0
    print(f"[jodi] 共写入 {total} 行({'回填 ' + str(len(years)) + ' 年' if backfill else '增量(当年全覆盖)'}"
          f";单位 KBBL=千桶,CONVBBL 为密度因子不采集)")
    return total
