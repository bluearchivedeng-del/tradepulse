"""USDA FGIS 周度出口检验采集器（CY{year}.csv，免 Key）。

按日历年拉取全量 CSV（周四截止、周一更新），校验表头列位与周数完整性后
聚合写入 fgis_weekly（磅换算为公吨）。
"""
import csv
import io
import time
import urllib.error
import urllib.request
from datetime import date

from . import db

FGIS_URL = "https://fgisonline.ams.usda.gov/ExportGrainReport/CY{year}.csv"
_HEADERS = {"User-Agent": "trade-pulse/0.1 (personal research)"}


# 传输级退避等待（秒），4xx 不重试
_WAITS = (5, 15, 30, 60)


def _get(url, timeout=120, retries=5):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code < 500:
                raise
            last_err = e
        except Exception as e:  # noqa: BLE001 传输中断(IncompleteRead/超时)
            last_err = e
        if attempt < retries:
            time.sleep(_WAITS[attempt - 1])
    raise last_err


def collect_fgiss(conn, years):
    total = 0
    errs = []
    this_year = date.today().year
    for year in years:
        try:
            text = _get(FGIS_URL.format(year=year))
        except Exception as e:  # noqa: BLE001
            print(f"[context] FGIS CY{year} 拉取失败: {e}")
            errs.append(f"CY{year}: {e}")
            continue
        agg = {}
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        # 结构守卫:按固定列位取数(0/8/13/14),表头变了必须人工适配,
        # 否则会静默取错列——错列比报错危险得多
        if (not header or len(header) <= 14
                or header[0].strip() != "Thursday"
                or header[8].strip() != "Grain"
                or header[14].strip() != "Destination"):
            msg = f"FGIS CY{year} 表头与预期列位不符(0/8/14 应为 Thursday/Grain/Destination)"
            print(f"[context] {msg},拒绝入库")
            errs.append(msg)
            continue
        for rec in reader:
            # 固定列位：0=检验周四日期 8=品种 13=磅数 14=目的国
            if len(rec) <= 14 or rec[0][:1] not in "12":
                continue
            try:
                d = f"{rec[0][:4]}-{rec[0][4:6]}-{rec[0][6:8]}"
                grain = rec[8].strip().upper()
                pounds = float(rec[13])
                dest = rec[14].strip().upper()
            except (ValueError, IndexError):
                continue
            if not grain or pounds <= 0 or not dest:
                continue
            key = (d, grain, dest)
            agg[key] = agg.get(key, 0) + pounds * 0.00045359237
        # 完整周数守卫：防止截断文件入库污染统计分位
        n_weeks = len({k[0] for k in agg})
        if year < this_year:
            need = 45
        else:
            elapsed = date.today().timetuple().tm_yday // 7 + 1
            need = max(8, elapsed - 4)
        if agg and n_weeks < need:
            msg = f"FGIS CY{year} 仅 {n_weeks} 周(<{need},疑似滴流截断文件)"
            print(f"[context] {msg},拒绝入库")
            errs.append(msg)
            continue
        rows = [(d, g, dest, tons) for (d, g, dest), tons in agg.items()]
        n = db.upsert_many(conn, "fgis_weekly",
                           ["week_end", "grain", "destination", "tons"], rows)
        conn.commit()
        total += n
        print(f"[context] FGIS CY{year} 聚合写入 {n} 组({n_weeks} 周)")
        time.sleep(1)
    if errs:
        raise RuntimeError("; ".join(errs))
    return total


def run(conn, cfg=None):
    this_year = date.today().year
    # 拉取当年、1-3 月连带上一年，以及库中缺失的历史年
    start = (cfg or {}).get("fgis_start_year", this_year - 1)
    years = {this_year}
    if date.today().month <= 3:
        years.add(this_year - 1)
    for y in range(start, this_year + 1):
        if not conn.execute(
                "SELECT 1 FROM fgis_weekly WHERE week_end LIKE ? LIMIT 1",
                (f"{y}-%",)).fetchone():
            years.add(y)
    collect_fgiss(conn, sorted(years))
