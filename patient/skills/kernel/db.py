"""SQLite 存储层：表结构定义、幂等写入与新鲜度查询。"""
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

CREATE TABLE IF NOT EXISTS freight_daily(
  index_id TEXT NOT NULL, date TEXT NOT NULL, value REAL,
  PRIMARY KEY(index_id, date));

CREATE TABLE IF NOT EXISTS news_event(
  eventid TEXT PRIMARY KEY, published TEXT, title TEXT, title_cn TEXT,
  publisher TEXT, domain TEXT, link TEXT, group_id TEXT, group_label TEXT,
  fetched_on TEXT);

CREATE TABLE IF NOT EXISTS psd_annual(
  commodity TEXT NOT NULL, attribute TEXT NOT NULL, country TEXT NOT NULL,
  marketing_year TEXT NOT NULL, value REAL, unit TEXT,
  PRIMARY KEY(commodity, attribute, country, marketing_year));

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

CREATE TABLE IF NOT EXISTS esr_weekly(
  commodity_code INTEGER NOT NULL, country_code INTEGER NOT NULL,
  week_end TEXT NOT NULL, market_year INTEGER NOT NULL,
  gross_new REAL, net_sales REAL, weekly_exports REAL,
  outstanding REAL, accum_exports REAL,
  nextmy_net REAL, nextmy_outstanding REAL,
  PRIMARY KEY(commodity_code, country_code, week_end));

CREATE TABLE IF NOT EXISTS ports_meta(
  portid TEXT PRIMARY KEY, portname TEXT, country TEXT, ISO3 TEXT,
  lat REAL, lon REAL,
  vessel_count_total INTEGER, vessel_count_dry_bulk INTEGER,
  industry_top1 TEXT, industry_top2 TEXT, industry_top3 TEXT,
  share_country_maritime_import REAL, share_country_maritime_export REAL,
  LOCODE TEXT);

CREATE TABLE IF NOT EXISTS circular_issue(
  series TEXT NOT NULL, published TEXT NOT NULL, fetched_at TEXT,
  PRIMARY KEY(series, published));

-- ===== 东亚外贸快源（韩国·台湾·越南，迁自 ship-pulse）=====
CREATE TABLE IF NOT EXISTS korea_flash(
  period TEXT NOT NULL, seg TEXT NOT NULL, basis TEXT NOT NULL,
  start_day INTEGER, end_day INTEGER,
  exp_usd REAL, exp_yoy REAL, imp_usd REAL, imp_yoy REAL,
  balance_usd REAL, dayavg_exp_yoy REAL, semis_usd REAL,
  title TEXT, url TEXT, content TEXT,
  PRIMARY KEY(period, seg, basis));

CREATE TABLE IF NOT EXISTS korea_motie(
  month TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
  value_usd REAL, yoy REAL,
  PRIMARY KEY(month, kind, name));

CREATE TABLE IF NOT EXISTS korea_verify(
  period TEXT NOT NULL, seg TEXT NOT NULL, basis TEXT NOT NULL,
  verdict TEXT, evidence TEXT, dom TEXT, checked_at TEXT,
  ai TEXT,
  PRIMARY KEY(period, seg, basis));

CREATE TABLE IF NOT EXISTS tw_verify(
  date TEXT NOT NULL,
  verdict TEXT, evidence TEXT, dom TEXT, checked_at TEXT,
  PRIMARY KEY(date));

CREATE TABLE IF NOT EXISTS partner_monthly(
  country TEXT NOT NULL, date TEXT NOT NULL,
  exp_total REAL, imp_total REAL,
  exp_to_chn REAL, imp_from_chn REAL,
  extra TEXT,
  PRIMARY KEY(country, date));

CREATE TABLE IF NOT EXISTS korea_kcs_monthly(
  month TEXT NOT NULL, hs TEXT NOT NULL,
  exp_usd REAL, imp_usd REAL,
  PRIMARY KEY(month, hs));

CREATE TABLE IF NOT EXISTS korea_kcs_item(
  month TEXT NOT NULL, flow TEXT NOT NULL, code TEXT NOT NULL,
  lvl INTEGER, name TEXT, usd REAL,
  PRIMARY KEY(month, flow, code));

CREATE TABLE IF NOT EXISTS korea_kcs_partner(
  month TEXT NOT NULL, hs TEXT NOT NULL, cnty TEXT NOT NULL,
  cnty_nm TEXT, exp_usd REAL, imp_usd REAL,
  PRIMARY KEY(month, hs, cnty));

CREATE TABLE IF NOT EXISTS vn_item_monthly(
  flow TEXT NOT NULL, goods TEXT NOT NULL, dest TEXT NOT NULL,
  month TEXT NOT NULL, value_usd_m REAL, qty_t REAL,
  PRIMARY KEY(flow, goods, dest, month));

CREATE TABLE IF NOT EXISTS vn_fast_monthly(
  month TEXT NOT NULL, exp_b REAL, imp_b REAL,
  cum_exp_us_b REAL, cum_imp_cn_b REAL,
  url TEXT, fetched_at TEXT,
  PRIMARY KEY(month));

CREATE TABLE IF NOT EXISTS tw_item(
  month TEXT NOT NULL, flow TEXT NOT NULL, item TEXT NOT NULL,
  value_usd REAL,
  PRIMARY KEY(month, flow, item));

CREATE TABLE IF NOT EXISTS tw_item_partner(
  month TEXT NOT NULL, flow TEXT NOT NULL, item TEXT NOT NULL,
  partner TEXT NOT NULL, value_usd REAL,
  PRIMARY KEY(month, flow, item, partner));

CREATE TABLE IF NOT EXISTS cross_verify (
    module     TEXT NOT NULL,
    item_key   TEXT NOT NULL,
    metric     TEXT NOT NULL,
    db_value   TEXT,
    verdict    TEXT NOT NULL,
    evidence   TEXT,
    dom        TEXT,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (module, item_key)
);

-- 文本腿公告原文留档(korea_flash 自带 content 列,motie/vnfast 落此表):
-- tp-verify 复核与回放的数据依据,新表随 SCHEMA 幂等创建,无需迁移旧库。
CREATE TABLE IF NOT EXISTS text_archive(
  source     TEXT NOT NULL,
  item_key   TEXT NOT NULL,
  content    TEXT NOT NULL,
  url        TEXT,
  fetched_at TEXT,
  PRIMARY KEY(source, item_key));
"""


def connect(init_schema=True):
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.execute("PRAGMA busy_timeout = 30000")
    if init_schema:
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
    """查询各现役表的最新日期与行数。"""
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
                            ("bond_daily", "date"),
                            ("korea_flash", "period"),
                            ("korea_motie", "month"),
                            ("korea_kcs_monthly", "month"),
                            ("korea_kcs_item", "month"),
                            ("korea_kcs_partner", "month"),
                            ("korea_verify", "period"),
                            ("partner_monthly", "date"),
                            ("tw_verify", "date"),
                            ("tw_item", "month"),
                            ("tw_item_partner", "month"),
                            ("vn_item_monthly", "month"),
                            ("vn_fast_monthly", "month")]:
        row = conn.execute(
            f"SELECT MAX({date_col}), COUNT(*) FROM {table}").fetchone()
        out[table] = {"latest": row[0], "rows": row[1]}
    return out
