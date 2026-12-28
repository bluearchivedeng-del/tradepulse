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

-- ===== 东亚外贸快源（韩国·台湾·越南）=====
CREATE TABLE IF NOT EXISTS korea_flash(
  period TEXT NOT NULL, seg TEXT NOT NULL, basis TEXT NOT NULL,
  start_day INTEGER, end_day INTEGER,
  exp_usd REAL, exp_yoy REAL, imp_usd REAL, imp_yoy REAL,
  balance_usd REAL, dayavg_exp_yoy REAL, semis_usd REAL,
  title TEXT, url TEXT, content TEXT,
  PRIMARY KEY(period, seg, basis));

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

-- 文本腿公告原文留档(raw_content 存去脚本完整原文,content 存 tp-extract 缩减后的 Markdown):
-- tp-extract 通用语义提取与强模型审计的数据依据,新表随 SCHEMA 幂等创建。
CREATE TABLE IF NOT EXISTS text_archive(
  source      TEXT NOT NULL,
  item_key    TEXT NOT NULL,
  content     TEXT NOT NULL,
  url         TEXT,
  fetched_at  TEXT,
  title       TEXT,
  raw_content TEXT,
  PRIMARY KEY(source, item_key));

-- tp-extract 全链路语义提取审计日志(记录完整输入/输出/模型/守门结果,供定期强模型复查):
CREATE TABLE IF NOT EXISTS llm_extract_log(
  source         TEXT NOT NULL,
  item_key       TEXT NOT NULL,
  content_hash   TEXT NOT NULL,
  verdict        TEXT NOT NULL,
  raw_json       TEXT,
  checked_at     TEXT NOT NULL,
  model          TEXT,
  system_prompt  TEXT,
  user_prompt    TEXT,
  extracted_json TEXT,
  evidence       TEXT,
  spec_fp        TEXT,        -- 上次裁决所用提示词/规约指纹(engine.spec_fingerprint);NULL=历史无指纹
  PRIMARY KEY(source, item_key));

-- 控制台 §〇 近期更新动态流水（随 db-*.gz 跨日持久化，支持多日异步回溯）:
CREATE TABLE IF NOT EXISTS console_changelog(
  run_date   TEXT PRIMARY KEY,
  base_date  TEXT,
  highlights TEXT NOT NULL,
  routines   TEXT NOT NULL,
  extremes   TEXT NOT NULL,
  updated_at TEXT NOT NULL);

-- ===== 台股月营收（TWSE 公开资讯观测站，src-twse/twse）=====
-- 全市场月度营收面板：每月 4 页(上市/上柜 × 本国/外国KY)合并落此一张表，金额单位千元 TWD；
-- 整月原子写入(任一页失败或『查無資料』空页即整月不落库)，增量=最近 6 个月窗口内缺月+回刷。
CREATE TABLE IF NOT EXISTS tw_revenue_monthly(
  year_month TEXT NOT NULL, market TEXT NOT NULL, registration TEXT NOT NULL,
  code TEXT NOT NULL, name TEXT, industry TEXT,
  rev_current INTEGER, rev_prev_month INTEGER, rev_prev_year_month INTEGER,
  mom_pct REAL, yoy_pct REAL, rev_cum INTEGER, rev_cum_prev_year INTEGER, cum_yoy_pct REAL,
  remark TEXT, has_remark INTEGER, fetched_at TEXT,
  PRIMARY KEY(year_month, market, registration, code));
CREATE INDEX IF NOT EXISTS idx_tw_rev_code_ym ON tw_revenue_monthly(code, year_month);

-- 月营收备注 LLM 语义标注去重缓存（键 code+sha1(remark)[:16]，一条标签服务同模板所有月份；
-- 由编排/研究侧按 docs 标注规范写入，runtime 只读消费——控制台 §八.2 台股侧写的数据源）。
CREATE TABLE IF NOT EXISTS tw_remark_labels(
  id               TEXT NOT NULL,
  code             TEXT NOT NULL,
  name             TEXT,
  industry         TEXT,
  is_elec          INTEGER NOT NULL,
  remark_hash      TEXT NOT NULL,
  months_count     INTEGER NOT NULL,
  sample_ym        TEXT NOT NULL,
  remark           TEXT NOT NULL,
  is_noise         INTEGER NOT NULL,
  price_type       TEXT NOT NULL,
  segment          TEXT NOT NULL,
  china_related    INTEGER NOT NULL,
  china_sentiment  TEXT NOT NULL,
  reason_summary   TEXT NOT NULL,
  needs_review     INTEGER NOT NULL,
  model_id         TEXT NOT NULL,
  labeled_at       TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS idx_rl_pk ON tw_remark_labels(code, remark_hash);

-- ===== 全球能源供需与库存时钟（EIA API v2，src-eia/eia）=====
-- 1. 周度石油与天然气实盘序列（商业原油剔 SPR/库欣/汽柴油库存、炼厂开工与投入、原油产销出口、Lower 48 储气库）
--    周期统一为周五截止的 week_end；EIA 回溯修订由增量窗口幂等覆盖吸收
CREATE TABLE IF NOT EXISTS eia_weekly(
  series_id  TEXT NOT NULL,
  week_end   TEXT NOT NULL,     -- YYYY-MM-DD（每周五截止）
  value      REAL,
  unit       TEXT,              -- 如 MBBL / MBBL/D / PCT / BCF
  fetched_at TEXT,
  PRIMARY KEY(series_id, week_end));
CREATE INDEX IF NOT EXISTS idx_eia_weekly_week ON eia_weekly(week_end);

-- 2. STEO 月度全球液体燃料供需与 OECD 库存最新状态
CREATE TABLE IF NOT EXISTS eia_steo(
  series_id TEXT NOT NULL,
  period    TEXT NOT NULL,      -- YYYY-MM（含历史实绩与未来 12-24 个月预测）
  value     REAL,
  unit      TEXT,
  PRIMARY KEY(series_id, period));

-- 3. STEO 不可回补月度版本快照（镜像 psd_vintage，用于「STEO 修订考古」）
CREATE TABLE IF NOT EXISTS eia_steo_vintage(
  snapshot_date TEXT NOT NULL,  -- YYYY-MM-DD（采到变更或月首快照的 UTC 日期）
  series_id     TEXT NOT NULL,
  period        TEXT NOT NULL,  -- YYYY-MM
  value         REAL,
  unit          TEXT,
  PRIMARY KEY(snapshot_date, series_id, period));
CREATE INDEX IF NOT EXISTS idx_eia_steo_v_snap ON eia_steo_vintage(snapshot_date);

-- ===== 三机构全球石油供需平衡对照：IEA OMR / OPEC MOMR 月报（src-oil/reports）=====
-- 原文留档复用 text_archive(source='iea_omr'|'opec_momr', item_key=报告期号 YYYY-MM)，
-- 防重复提取与审计沿用 llm_extract_log（按缩减后正文 content_hash 去重）。
-- 每行=一份月报对一个日历年(period)的供需快照，由 tp-extract 两阶段提取 + 硬守门产出：
-- 供需水平与同比变化为原文逐字数值（原文未给则 NULL，禁止心算补出）；balance = supply − demand
-- 由确定性代码现算，LLM 不做任何加减。
CREATE TABLE IF NOT EXISTS oil_balance_snapshot(
  source              TEXT NOT NULL,   -- iea_omr | opec_momr
  report_month        TEXT NOT NULL,   -- YYYY-MM（报告期号=发布月）
  period              TEXT NOT NULL,   -- YYYY（报告给出当年与下一年；1 月刊为上年与当年）
  supply_mmbd         REAL,            -- 全球石油供给（百万桶/日）
  demand_mmbd         REAL,            -- 全球石油需求（百万桶/日）
  balance_mmbd        REAL,            -- supply − demand（任一缺失则 NULL）
  demand_chg_yoy_mmbd REAL,            -- 同比变化（百万桶/日，可负）
  supply_chg_yoy_mmbd REAL,
  rev_balance_mmbd    REAL,            -- 本期平衡较上一期报告同 period 平衡的修订
  key_note            TEXT,            -- ≤80 字原文连续片段
  evidence_quote      TEXT NOT NULL,   -- 逐字证据句（空白归一化后须命中原文）
  release_date        TEXT,            -- YYYY-MM-DD
  source_url          TEXT,
  fetched_at          TEXT,
  PRIMARY KEY(source, report_month, period));

-- ===== 全球库存拼图与原油期限结构（src-jodi / src-paj / src-oilcurve，2026-12-27 接入）=====
-- 1. JODI-Oil 世界数据库:全球(含非 OECD)月度油品期末库存,唯一覆盖中国/印度/中东/俄罗斯
--    的免费官方库存口径;单位固定 KBBL(千桶)——CONVBBL 是桶/吨密度因子,不是库存值
CREATE TABLE IF NOT EXISTS jodi_stocks(
  ref_area       TEXT NOT NULL,        -- ISO2 国家/地区码（CN/IN/SA/AE/RU/JP/...）
  energy_product TEXT NOT NULL,        -- CRUDEOIL 等
  flow           TEXT NOT NULL,        -- CLOSTLV=期末库存水平
  period         TEXT NOT NULL,        -- YYYY-MM（各国上报滞后 1-2 月）
  value          REAL,                 -- 千桶（KBBL）
  unit           TEXT,
  fetched_at     TEXT,
  PRIMARY KEY(ref_area, energy_product, flow, period));

-- 2. 日本石油连盟石連週報:美国之外唯一高频官方原油库存锚(全国口径,原油不含洋上在库)
CREATE TABLE IF NOT EXISTS paj_weekly(
  series_id  TEXT NOT NULL,            -- CRUDE_STOCK_KL / CRUDE_RUNS_KL / REFINERY_UTIL_PCT / SEMI_STOCK_KL
  week_end   TEXT NOT NULL,            -- YYYY-MM-DD（対象週周末）
  value      REAL,
  unit       TEXT,                     -- KL / PCT
  fetched_at TEXT,
  PRIMARY KEY(series_id, week_end));

-- 3. 新浪外盘期货分月合约日频快照:布伦特/WTI 下月起连续 12 月,渲染端现算 M1-M6 月差
CREATE TABLE IF NOT EXISTS oil_curve_daily(
  product TEXT NOT NULL,               -- brent | wti
  month   TEXT NOT NULL,               -- YYYY-MM 合约月
  date    TEXT NOT NULL,               -- 行情日（报价过期即不落库）
  price   REAL,                        -- 美元/桶
  PRIMARY KEY(product, month, date));
CREATE INDEX IF NOT EXISTS idx_oil_curve_date ON oil_curve_daily(date);
"""

_MIGRATIONS = (
    ("text_archive", "title", "TEXT"),
    ("text_archive", "raw_content", "TEXT"),
    ("llm_extract_log", "model", "TEXT"),
    ("llm_extract_log", "system_prompt", "TEXT"),
    ("llm_extract_log", "user_prompt", "TEXT"),
    ("llm_extract_log", "extracted_json", "TEXT"),
    ("llm_extract_log", "evidence", "TEXT"),
    ("llm_extract_log", "spec_fp", "TEXT"),
    ("console_changelog", "token_usage", "TEXT"),
    ("console_changelog", "daily_brief", "TEXT"),
)


def ensure_schema(conn):
    """幂等建表并对历史旧库平滑补齐新增审计列（绝不破坏存量数据）。"""
    conn.executescript(SCHEMA)
    for tbl, col, typ in _MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {typ}")
    conn.commit()


def connect(init_schema=True, db_path=None):
    target = Path(db_path) if db_path is not None else DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30.0)
    conn.execute("PRAGMA busy_timeout = 30000")
    if init_schema:
        ensure_schema(conn)
    return conn


def upsert_many(conn, table, columns, rows):
    if not rows:
        return 0
    placeholders = ",".join("?" * len(columns))
    sql = (f"INSERT OR REPLACE INTO {table}({','.join(columns)}) "
           f"VALUES ({placeholders})")
    conn.executemany(sql, rows)
    return len(rows)


def upsert_verify_mirror(conn, mirror, verdict, evidence, checked_at, *,
                         dom=None, preserve_extract=False):
    """写入控制台徽章镜像表（korea_verify / tw_verify），由调用方控制 commit。"""
    if not mirror:
        return
    tbl, key_cols, key_vals = mirror
    cols = list(key_cols) + ["verdict", "evidence", "dom", "checked_at"]
    ph = ",".join("?" * len(cols))
    conflict = ",".join(key_cols)
    where = (
        f" WHERE {tbl}.verdict NOT IN ('corrected', 'needs_review')"
        " OR excluded.verdict IN ('mismatch', 'needs_review')"
        if preserve_extract else ""
    )
    conn.execute(
        f"INSERT INTO {tbl}({','.join(cols)}) VALUES({ph}) "
        f"ON CONFLICT({conflict}) DO UPDATE SET "
        "verdict=excluded.verdict, evidence=excluded.evidence, "
        f"dom=excluded.dom, checked_at=excluded.checked_at{where}",
        (*key_vals, verdict, evidence, dom, checked_at))


def upsert_text_archive(conn, source, item_key, raw_content, url, fetched_at, title):
    """幂等归档公告原文至 text_archive（原文未变时保留 tp-extract 已回写的缩减 Markdown）。"""
    conn.execute(
        "INSERT INTO text_archive"
        "(source, item_key, content, url, fetched_at, title, raw_content)"
        " VALUES(?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(source, item_key) DO UPDATE SET "
        "url=excluded.url, fetched_at=excluded.fetched_at, title=excluded.title, "
        "raw_content=excluded.raw_content, "
        "content=CASE WHEN text_archive.raw_content = excluded.raw_content "
        "THEN text_archive.content ELSE excluded.content END",
        (source, item_key, raw_content, url, fetched_at, title, raw_content))


FRESHNESS_TABLES = (
    ("chokepoints_daily", "date"),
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
    ("korea_kcs_monthly", "month"),
    ("korea_kcs_item", "month"),
    ("korea_kcs_partner", "month"),
    ("korea_verify", "period"),
    ("partner_monthly", "date"),
    ("tw_verify", "date"),
    ("tw_item", "month"),
    ("tw_item_partner", "month"),
    ("vn_item_monthly", "month"),
    ("vn_fast_monthly", "month"),
    ("tw_revenue_monthly", "year_month"),
    ("eia_weekly", "week_end"),
    ("eia_steo_vintage", "snapshot_date"),
    ("oil_balance_snapshot", "report_month"),
    ("jodi_stocks", "period"),
    ("paj_weekly", "week_end"),
    ("oil_curve_daily", "date"),
)


def table_freshness(conn):
    """查询各现役表的最新日期与行数。"""
    out = {}
    for table, date_col in FRESHNESS_TABLES:
        row = conn.execute(
            f"SELECT MAX({date_col}), COUNT(*) FROM {table}").fetchone()
        out[table] = {"latest": row[0], "rows": row[1]}
    return out
