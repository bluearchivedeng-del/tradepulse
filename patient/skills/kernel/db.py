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

CREATE TABLE IF NOT EXISTS circular_issue(
  series TEXT NOT NULL, published TEXT NOT NULL, fetched_at TEXT,
  PRIMARY KEY(series, published));
"""


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.execute("PRAGMA busy_timeout = 30000")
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
                            ("esr_daily", "published"),
                            ("bond_daily", "date")]:
        row = conn.execute(
            f"SELECT MAX({date_col}), COUNT(*) FROM {table}").fetchone()
        out[table] = {"latest": row[0], "rows": row[1]}
    return out
