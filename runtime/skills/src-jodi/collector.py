"""JODI-Oil 世界数据库——全球(含非 OECD)月度油品库存与中国隐含平衡流向(第 19 个采集器 tp.jodi)。

下载地址(免注册、免 Key、直连):
  https://www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/primary/
  当年: primaryyear{YYYY}.csv(年初至今)   历年: {YYYY}.csv(2002 起)
CSV 列: REF_AREA,TIME_PERIOD,ENERGY_PRODUCT,FLOW_BREAKDOWN,UNIT_MEASURE,OBS_VALUE,ASSESSMENT_CODE

量纲红线:UNIT_MEASURE=CONVBBL 是「桶/吨」密度换算因子,不是库存值——实测 US 2026-01:
KBBL=676,671 / KTONS=91,442 / CONVBBL=7,400=1000×(KBBL/KTONS),JP 同构。
本采集器:
  - 库存流向(flows,默认 CLOSTLV)只认 KBBL(千桶),v > 0;
  - 中国隐含流向(cn_implied_flows,默认 INDPROD/TOTIMPSB/REFINOBS,仅 REF_AREA=CN)只认 KBD(千桶/日),v >= 0,
    供控制台现算「中国隐含原油补库/去库 = 产量 + 进口 − 炼厂加工量」(弥补中国不披露官方库存的盲区);
  - 其余单位(含 CONVBBL)一律跳过;OBS_VALUE 的 `..`/`-`/`x` 缺失标记不落库。
增量窗口:JODI 上报滞后 1-2 个月,1-4 月同时覆盖 [上年, 当年](吸收上年 11-12 月新报与年终修订,
当年文件尚未上线时若返回 404/空文件则中性跳过不报错);其余月份覆盖当年文件;backfill 自 start_year 起逐年下载。
"""
import csv
import io
import re
import time
import urllib.error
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


def _today():
    """当前日期（单测可 monkeypatch）。"""
    return date.today()


def _csv_url(year, today):
    """当年文件为 primaryyear{YYYY}.csv(年初至今),往年为 {YYYY}.csv。"""
    return f"{BASE}/{'primaryyear' if year == today.year else ''}{year}.csv"


def _year_rows(year, areas, products, flows, today, *, cn_implied_flows=frozenset()):
    """下载单年 primary CSV 并过滤出 (区域, 品目, 流量, 期号, 值, 单位, '') 行;
    库存流向只认 KBBL,中国隐含流向只认 KBD,CONVBBL 等其余单位一律跳过。"""
    text = net.fetch(_csv_url(year, today), headers={"User-Agent": UA},
                     timeout=_TIMEOUT, retries=3, backoff=5, max_bytes=_MAX_BYTES)
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        prod = r.get("ENERGY_PRODUCT")
        if prod not in products:
            continue
        area = r.get("REF_AREA")
        flow = r.get("FLOW_BREAKDOWN")
        unit = r.get("UNIT_MEASURE")
        is_stock = (area in areas and flow in flows and unit == "KBBL")
        is_cn_flow = (bool(cn_implied_flows) and area == "CN"
                      and flow in cn_implied_flows and unit == "KBD")
        if not (is_stock or is_cn_flow):
            continue
        period = str(r.get("TIME_PERIOD") or "")
        raw = str(r.get("OBS_VALUE") or "").strip()
        if not _MONTH_RE.match(period) or raw in _MISSING:
            continue
        try:
            v = float(raw)
        except ValueError:
            continue
        if v != v:                                 # 剔 NaN
            continue
        if is_stock and v <= 0:                    # 库存水平剔非正占位
            continue
        if is_cn_flow and v < 0:                   # 产量/进口/炼厂加工量剔负值异常
            continue
        rows.append((area, prod, flow, period, v, unit, ""))
    return rows


def run(conn, cfg, backfill=False):
    conf = cfg.get("jodi") or {}
    areas = {str(a).upper() for a in conf.get("areas", [])}
    products = {str(p).upper() for p in conf.get("products", ["CRUDEOIL"])}
    flows = {str(f).upper() for f in conf.get("flows", ["CLOSTLV"])}
    cn_implied = {str(f).upper() for f in conf.get("cn_implied_flows", [])}
    if not areas or not flows:
        print("[jodi] config 未配置 areas/flows,本次跳过采集")
        return 0
    today = _today()
    start = int(conf.get("start_year", 2015))
    if backfill:
        years = list(range(start, today.year + 1))
    elif today.month <= 4:
        # JODI 滞后 1-2 月:每年 1-4 月同时覆写上年与当年,吸收上年 11-12 月新报与年终修订
        years = [max(start, today.year - 1), today.year] if today.year > start else [today.year]
    else:
        years = [today.year]
    fetched_at = time.strftime("%Y-%m-%d %H:%M:%S")
    total, hit = 0, 0
    for i, year in enumerate(years):
        if i:
            time.sleep(_SLEEP)
        # 每年 1-3 月当年 primaryyear{YYYY}.csv 可能尚未上线(404)或仅含空表头:
        # 只要上年数据已正常入库,当年文件暂缺属预期等待,不抛错中断
        early_cur_year = (year == today.year and today.month <= 3 and len(years) > 1)
        try:
            rows = _year_rows(year, areas, products, flows, today, cn_implied_flows=cn_implied)
        except urllib.error.HTTPError as exc:
            if early_cur_year and exc.code == 404:
                print(f"[jodi] {year} 年文件尚未上线(HTTP 404,年初正常滞后),等待后续发布")
                continue
            raise
        if not rows:
            if early_cur_year:
                print(f"[jodi] {year} 年文件暂无已发布月份(年初正常滞后),等待后续发布")
                continue
            raise RuntimeError(f"JODI {year} 年文件过滤后为空(疑列名/单位口径变更,拒写空批)")
        total += db.upsert_many(conn, "jodi_stocks", _COLS,
                                [r[:6] + (fetched_at,) for r in rows])
        conn.commit()
        hit += 1
        print(f"[jodi] {year} 年文件写入 {len(rows)} 行(至 {max(r[3] for r in rows)})")
    if not hit:
        raise RuntimeError(f"JODI 本轮目标年份 {years} 全部无有效数据,拒写空批")
    mode_txt = (f"回填 {hit}/{len(years)} 年" if backfill
                else f"增量({','.join(str(y) for y in years)} 全覆盖)")
    print(f"[jodi] 共写入 {total} 行({mode_txt}"
          f";库存单位 KBBL=千桶,中国隐含流向单位 KBD=千桶/日,CONVBBL 为密度因子不采集)")
    return total
