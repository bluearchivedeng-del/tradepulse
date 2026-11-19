"""USDA FGIS 出口检验采集器(对华装船量的最快官方口径,免 key)。

- FGIS:美国粮食周度出口检验逐笔明细(按日历年全量 CSV,周一覆盖更新,
  滞后约 4 天,含品种/目的国/装船磅数)。
  https://fgisonline.ams.usda.gov/ExportGrainReport/CY{year}.csv
- 传输中断(IncompleteRead 截断)为间歇性坏窗口:同 URL curl/重试一次
  即成功,勿据此判死源——_get 已带 5 次退避重试(2026-11-10 判例)。
- NOAA ONI 采集已于 2026-11-02 二轮大扫除移除(控制台不消费 env_series;
  collect_oni 代码在 git 历史可考)。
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


# 传输级重试等待(秒,配 5 次尝试):共 ~110s 退避窗 + 每次拉取 ~15s,
# 足以跨坏节点轮询窗口;4xx(如缺年 404)不重试快速失败
_WAITS = (5, 15, 30, 60)


def _get(url, timeout=120, retries=5):
    # 2026-11-10 判例:当年 CSV ~10.4MB 连续两次 IncompleteRead 截断于
    # ~2.9MB(14:24/14:39),14:41 同 URL urllib 一次成功、curl 亦全程 200
    # ——与 PortWatch 坏节点轮询同款间歇,加退避重试而非判死源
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
    this_year = date.today().year
    for year in years:
        try:
            text = _get(FGIS_URL.format(year=year))
        except Exception as e:  # noqa: BLE001
            print(f"[context] FGIS CY{year} 拉取失败: {e}")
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
            print(f"[context] FGIS CY{year} 表头与预期列位不符"
                  "(0/8/14 应为 Thursday/Grain/Destination),拒绝入库")
            continue
        for rec in reader:
            # 列位置(实测固定):0=检验周四日期 8=品种 13=磅数 14=目的国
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
        # 完整性守卫:部分网络对 USDA 站滴流,curl/超时截断的年文件只含
        # 8-14 周(2026-10-27 判例,完整年 52-53 周);残缺年入库会静默
        # 污染分位与占比。当年未完结,按已过周数放宽(-4 周缓冲)
        n_weeks = len({k[0] for k in agg})
        if year < this_year:
            need = 45
        else:
            elapsed = date.today().timetuple().tm_yday // 7 + 1
            need = max(8, elapsed - 4)
        if agg and n_weeks < need:
            print(f"[context] FGIS CY{year} 仅 {n_weeks} 周(<{need},"
                  "疑似滴流截断文件),拒绝入库")
            continue
        rows = [(d, g, dest, tons) for (d, g, dest), tons in agg.items()]
        n = db.upsert_many(conn, "fgis_weekly",
                           ["week_end", "grain", "destination", "tons"], rows)
        conn.commit()
        total += n
        print(f"[context] FGIS CY{year} 聚合写入 {n} 组({n_weeks} 周)")
        time.sleep(1)
    return total


def run(conn, cfg=None):
    this_year = date.today().year
    # FGIS 按日历年一份 CSV(当年文件每周滚动追加,历史周会被回头修订)。
    # 拉取策略(2026-10-27 用户裁决:仅拉最新,历史有就不拉、缺失才补):
    #   当年必拉;每年 1-3 月连带上一年(跨年后迟到证书仍会补进上年文件);
    #   历史年仅在库中无该年数据时拉(首次部署自动回填、误删自愈)。
    #   历史年的偶发终校不再例行吸收——需要时删除该年数据重跑即自愈。
    #   起点 config fgis_start_year(默认近两年;现配 2019 与 PortWatch 对齐)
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
