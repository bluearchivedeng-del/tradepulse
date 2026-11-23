"""SQLite 存储层:schema 定义与幂等写入。

只声明现役表(采集器写入 + 控制台消费)。历史停采表(stock_daily/
supplydemand_annual/env_series/intl_prices/disruptions_event/
bilateral_monthly[comexstat/SECEX]/cot_weekly[CFTC]/fx_daily)的 SCHEMA
已于停采时摘除,表内数据也于 2026-11-06 用户裁决清库(清前快照
data/backup/db-20261106b.gz 可回滚;grain_daily/wto_monthly/psd_annual
内的停采序列同批清出;BDRY 序列亦于 2026-11-12 二次大扫除清出,TN_/现役 PSD 品种保留)。
freight_daily(东财 BDI 族 6 指数+HARPEX 遗留)已于 2026-11-12 用户裁决
整体清库删除——2026-11-22 同名表新浪源复活(BCI/BSI/BDI/BCTI/BDTI 五指数
日度,§一 运价参考子区;FRO 股价代理同日退役清出 grain_daily,
§一 AIS 失真自动判定撤销改直接成图并读,git 可考);
bond_daily 内 EAVEX 周频序列(无 D 后缀)2026-11-11 停采、2026-11-12 清库
(清前快照 db-purge-20261112-152841.gz;现役=MI 日频 D 后缀序列)。
"""
import sqlite3
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DB_PATH = REPO_ROOT / "data" / "trade_pulse.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS chokepoints_daily(
  date TEXT NOT NULL, portid TEXT NOT NULL, portname TEXT,
  n_total INTEGER, n_container INTEGER, n_tanker INTEGER, n_dry_bulk INTEGER,
  n_roro INTEGER, n_general_cargo INTEGER, n_cargo INTEGER,
  capacity REAL, capacity_container REAL, capacity_tanker REAL,
  capacity_dry_bulk REAL, capacity_roro REAL,
  PRIMARY KEY(date, portid));

CREATE TABLE IF NOT EXISTS ports_daily(
  date TEXT NOT NULL, portid TEXT NOT NULL, portname TEXT, country TEXT,
  portcalls INTEGER, portcalls_container INTEGER, portcalls_dry_bulk INTEGER,
  portcalls_tanker INTEGER, portcalls_roro INTEGER,
  import_total REAL, export_total REAL,
  imports_dry_bulk REAL, exports_dry_bulk REAL,
  imports_roro REAL, exports_roro REAL,
  PRIMARY KEY(date, portid));

CREATE TABLE IF NOT EXISTS wto_monthly(
  series_id TEXT NOT NULL, date TEXT NOT NULL, value REAL,
  PRIMARY KEY(series_id, date));

CREATE TABLE IF NOT EXISTS grain_daily(
  series_id TEXT NOT NULL, date TEXT NOT NULL, value REAL,
  PRIMARY KEY(series_id, date));

-- 航贸运价指数(2026-11-22 新浪源复活:BCI/BSI/BDI/BCTI/BDTI 五指数日度,
-- §一 运价参考子区消费;旧东财版同表 11-12 禁源清库,沿革见 src-freight
-- SKILL.md;grain_daily.FRO 股价代理同日退役清出)
CREATE TABLE IF NOT EXISTS freight_daily(
  index_id TEXT NOT NULL, date TEXT NOT NULL, value REAL,
  PRIMARY KEY(index_id, date));

-- 事件哨兵(⑮ 2026-10-30):Google News RSS 白名单过滤后的政策/贸易事件,
-- 滚动窗口(采集时清理),不是长期档案;published 为 ISO 时分。
CREATE TABLE IF NOT EXISTS news_event(
  eventid TEXT PRIMARY KEY, published TEXT, title TEXT, title_cn TEXT,
  publisher TEXT, domain TEXT, link TEXT, group_id TEXT, group_label TEXT,
  fetched_on TEXT);

CREATE TABLE IF NOT EXISTS psd_annual(
  commodity TEXT NOT NULL, attribute TEXT NOT NULL, country TEXT NOT NULL,
  marketing_year TEXT NOT NULL, value REAL, unit TEXT,
  PRIMARY KEY(commodity, attribute, country, marketing_year));

-- WASDE 修订轨迹(⑭ 2026-10-27):psd_annual 是"最新 vintage 覆盖式",
-- 当季逐月演变会被改写丢失;本表每月首采追加一份全量快照,用于"本季
-- 预估逐月演变"图与斜率/拐点判读。历史月份不可回补,归档须持续。
CREATE TABLE IF NOT EXISTS psd_vintage(
  snapshot_date TEXT NOT NULL, commodity TEXT NOT NULL,
  attribute TEXT NOT NULL, country TEXT NOT NULL,
  marketing_year TEXT NOT NULL, value REAL, unit TEXT,
  PRIMARY KEY(snapshot_date, commodity, attribute, country, marketing_year));

CREATE TABLE IF NOT EXISTS fgis_weekly(
  week_end TEXT NOT NULL, grain TEXT NOT NULL, destination TEXT NOT NULL,
  tons REAL,
  PRIMARY KEY(week_end, grain, destination));

CREATE TABLE IF NOT EXISTS bond_daily(
  series_id TEXT NOT NULL, date TEXT NOT NULL,
  price REAL, ytm REAL,
  PRIMARY KEY(series_id, date));

-- 美国周度出口销售(FAS ESR,2026-11-04 复活:签约未装船,领先 FGIS 检验
-- 4-8 周;country_code 5700=中国 9990=未知目的地;负净签约=洗船)
CREATE TABLE IF NOT EXISTS esr_weekly(
  commodity_code INTEGER NOT NULL, country_code INTEGER NOT NULL,
  week_end TEXT NOT NULL, market_year INTEGER NOT NULL,
  gross_new REAL, net_sales REAL, weekly_exports REAL,
  outstanding REAL, accum_exports REAL,
  nextmy_net REAL, nextmy_outstanding REAL,
  PRIMARY KEY(commodity_code, country_code, week_end));

-- 美国日度出口销售公告(FAS newsroom,2026-11-05 接入本体:单日 ≥10 万吨
-- 大单须 24h 内公告,次日发布;逐条活动行(品种/吨/目的地/营销年);取消
-- 不公告——洗船仍看 esr_weekly 周四净签约)
CREATE TABLE IF NOT EXISTS esr_daily(
  slug TEXT NOT NULL, published TEXT NOT NULL,
  commodity TEXT, tons INTEGER, dest TEXT, market_year TEXT,
  title TEXT, raw TEXT,
  PRIMARY KEY(slug, commodity, dest));

CREATE TABLE IF NOT EXISTS ports_meta(
  portid TEXT PRIMARY KEY, portname TEXT, country TEXT, ISO3 TEXT,
  lat REAL, lon REAL,
  vessel_count_total INTEGER, vessel_count_dry_bulk INTEGER,
  industry_top1 TEXT, industry_top2 TEXT, industry_top3 TEXT,
  share_country_maritime_import REAL, share_country_maritime_export REAL,
  LOCODE TEXT);

-- USDA FAS 官方报告 circular(2026-11-19 用户裁决接入§六;同日三轮改版:
-- 外链制不下载 PDF——本表只登记各系列发布日(HEAD Last-Modified 判新,
-- 日常零流量),页面链接直达源站当前期;同名 URL 每期整份覆盖,历史期
-- 源头即逝,该取舍用户已知悉。月刊族 grain/oilseeds 随 WASDE(10-12 日),
-- 糖报 5/11 月半年刊。
CREATE TABLE IF NOT EXISTS circular_issue(
  series TEXT NOT NULL, published TEXT NOT NULL, fetched_at TEXT,
  PRIMARY KEY(series, published));
"""


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    return conn


def upsert_many(conn, table, columns, rows):
    if not rows:
        return 0
    placeholders = ",".join("?" * len(columns))
    sql = (f"INSERT OR REPLACE INTO {table}({','.join(columns)}) "
           f"VALUES ({placeholders})")
    conn.executemany(sql, rows)
    return len(rows)


def table_freshness(conn):
    """各表最新日期,用于 status 与报告头。"""
    out = {}
    for table, date_col in [("chokepoints_daily", "date"),
                            ("ports_daily", "date"),
                            ("wto_monthly", "date"),
                            ("freight_daily", "date"),
                            ("news_event", "published"),
                            ("psd_annual", "marketing_year"),
                            ("psd_vintage", "snapshot_date"),
                            ("circular_issue", "published"),
                            ("fgis_weekly", "week_end"),
                            ("esr_weekly", "week_end"),
                            ("esr_daily", "published"),
                            ("bond_daily", "date")]:
        row = conn.execute(
            f"SELECT MAX({date_col}), COUNT(*) FROM {table}").fetchone()
        out[table] = {"latest": row[0], "rows": row[1]}
    return out
