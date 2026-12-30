"""SQLite 存储层：表结构定义、幂等写入与新鲜度查询。"""
import json
import sqlite3
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DB_PATH = REPO_ROOT / "data" / "trade_pulse.db"
CONFIG_PATH = REPO_ROOT / "config.json"
SEGMENT_MAP_PATH = REPO_ROOT / "skills" / "tp-console" / "company_segment_map.json"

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

-- ===== 中国海关总署(GACC)英文统计月报（src-china/chinacustoms）=====
-- 金额列 *_usd 一律为公报美元值(源表 US$1,000 ×1000 入库)，不做任何汇率换算；
-- 当月与年初累计(_cum)均为该月发布期的首发布值，总量修订由 partner_monthly(country='CN')
-- 的 1B 月度序列覆盖。国别/商品为海关总署英文原名(仅归一全角标点与空白，国别旧译名映射为新名)。
-- 官网未发布月份：2020-01(当年 1–2 月合并为 2020-02 期)、2024-09 与 2024-10，分项表留空。
CREATE TABLE IF NOT EXISTS cn_partner_monthly(
  month TEXT NOT NULL, partner TEXT NOT NULL,
  kind TEXT NOT NULL,              -- country | group(大洲小计) | aggregate(ASEAN/EU/APEC/RCEP/BRI)
  block TEXT,                      -- 所属大洲(country 行)
  exp_usd REAL, imp_usd REAL, exp_cum_usd REAL, imp_cum_usd REAL,
  yoy_exp REAL, yoy_imp REAL,
  PRIMARY KEY(month, partner));

CREATE TABLE IF NOT EXISTS cn_hs2_monthly(
  month TEXT NOT NULL, hs TEXT NOT NULL,
  lvl INTEGER NOT NULL,            -- 1=HS 类(罗马数字 I..XXII) 2=章(两位数字)
  name TEXT,
  exp_usd REAL, exp_cum_usd REAL, imp_usd REAL, imp_cum_usd REAL,
  yoy_exp REAL, yoy_imp REAL,
  PRIMARY KEY(month, hs));

CREATE TABLE IF NOT EXISTS cn_commodity_monthly(
  month TEXT NOT NULL, flow TEXT NOT NULL, commodity TEXT NOT NULL,
  rank INTEGER NOT NULL,           -- 源表行序(层级仅由名称体现，无显式层级列)
  unit TEXT,
  qty_m REAL, value_usd REAL, qty_cum REAL, value_cum_usd REAL,
  yoy_qty REAL, yoy_value REAL,
  parent TEXT,                    -- 2019–2020 年版式的「其中」子项所属顶层商品(平铺版式为 NULL)
  PRIMARY KEY(month, flow, commodity));

CREATE TABLE IF NOT EXISTS cn_partner_hs_monthly(
  month TEXT NOT NULL, flow TEXT NOT NULL, partner TEXT NOT NULL, hs TEXT NOT NULL,
  value_usd REAL, value_cum_usd REAL,
  PRIMARY KEY(month, flow, partner, hs));
CREATE INDEX IF NOT EXISTS idx_cn_phs_partner ON cn_partner_hs_monthly(flow, partner, hs);
CREATE INDEX IF NOT EXISTS idx_cn_commodity_name ON cn_commodity_monthly(flow, commodity);

CREATE TABLE IF NOT EXISTS cn_sitc_monthly(
  month TEXT NOT NULL, code TEXT NOT NULL,
  lvl INTEGER NOT NULL,            -- 1=类(G1 初级产品/G2 工业制成品) 2=SITC 章(一位) 3=SITC 分章(两位)
  name TEXT,
  exp_usd REAL, exp_cum_usd REAL, imp_usd REAL, imp_cum_usd REAL,
  yoy_exp REAL, yoy_imp REAL,
  PRIMARY KEY(month, code));

-- 海关监管方式(表 5)：值行与同比行成对出现
CREATE TABLE IF NOT EXISTS cn_regime_monthly(
  month TEXT NOT NULL, regime TEXT NOT NULL,
  exp_usd REAL, exp_cum_usd REAL, imp_usd REAL, imp_cum_usd REAL,
  yoy_exp REAL, yoy_exp_cum REAL, yoy_imp REAL, yoy_imp_cum REAL,
  PRIMARY KEY(month, regime));

-- 企业类型×监管方式(表 6 出口/表 7 进口)：源表仅给年初累计(_ytd)，当月值须相邻月差分；
-- 2019–2020 年外资企业细分 CJV/EJV/FOE，2021 年起不再发布(为 NULL)
CREATE TABLE IF NOT EXISTS cn_enttype_monthly(
  month TEXT NOT NULL, flow TEXT NOT NULL, regime TEXT NOT NULL,
  total_ytd_usd REAL, soe_ytd_usd REAL, fie_ytd_usd REAL, poe_ytd_usd REAL, other_ytd_usd REAL,
  fie_cjv_ytd_usd REAL, fie_ejv_ytd_usd REAL, fie_foe_ytd_usd REAL,
  yoy_total REAL, yoy_soe REAL, yoy_fie REAL, yoy_poe REAL, yoy_other REAL,
  PRIMARY KEY(month, flow, regime));

-- 所在地(表 8 经营单位所在地 basis=importer / 表 9 消费地 basis=consumer)：region 为省级行，
-- 其后各行(parent=所属省)为省内城市与开发区/高新区等子区域
CREATE TABLE IF NOT EXISTS cn_location_monthly(
  month TEXT NOT NULL, basis TEXT NOT NULL, region TEXT NOT NULL,
  parent TEXT,
  exp_usd REAL, exp_cum_usd REAL, imp_usd REAL, imp_cum_usd REAL,
  yoy_exp REAL, yoy_imp REAL,
  PRIMARY KEY(month, basis, region));

CREATE TABLE IF NOT EXISTS cn_district_monthly(
  month TEXT NOT NULL, district TEXT NOT NULL,
  total_usd REAL, total_cum_usd REAL, exp_usd REAL, exp_cum_usd REAL, imp_usd REAL, imp_cum_usd REAL,
  yoy_total REAL, yoy_exp REAL, yoy_imp REAL,
  PRIMARY KEY(month, district));

-- 特殊监管区域(表 11)：无 TOTAL 行，category 为区域类型小计行，area 为其下各区域
CREATE TABLE IF NOT EXISTS cn_area_monthly(
  month TEXT NOT NULL, area TEXT NOT NULL, category TEXT NOT NULL,
  total_usd REAL, total_cum_usd REAL, exp_usd REAL, exp_cum_usd REAL, imp_usd REAL, imp_cum_usd REAL,
  yoy_total REAL, yoy_exp REAL, yoy_imp REAL,
  PRIMARY KEY(month, area));

-- 外资企业(表 12)：2019–2020 年每个地区下按企业类型细分(ent=cjv/ejv/foe)，2021 年起仅有合计(ent=all)
CREATE TABLE IF NOT EXISTS cn_fie_monthly(
  month TEXT NOT NULL, region TEXT NOT NULL, ent TEXT NOT NULL,
  exp_usd REAL, exp_cum_usd REAL, imp_usd REAL, imp_cum_usd REAL,
  yoy_exp REAL, yoy_imp REAL,
  PRIMARY KEY(month, region, ent));

-- 重点商品×主要监管方式(表 17 出口/表 18 进口)：仅年初累计(_ytd)，regime ∈ ordinary/processing/bonded/other
CREATE TABLE IF NOT EXISTS cn_commodity_regime_monthly(
  month TEXT NOT NULL, flow TEXT NOT NULL, commodity TEXT NOT NULL, regime TEXT NOT NULL,
  unit TEXT,
  qty_ytd REAL, value_ytd_usd REAL, yoy_qty REAL, yoy_value REAL,
  PRIMARY KEY(month, flow, commodity, regime));

-- 年度总值(表 1A，1981 年起，百万美元)：历年值随最新发布期修订，只保留最新一版
CREATE TABLE IF NOT EXISTS cn_annual(
  year INTEGER PRIMARY KEY, total_m REAL, exp_m REAL, imp_m REAL, bal_m REAL,
  yoy_total REAL, yoy_exp REAL, yoy_imp REAL, release TEXT NOT NULL);

-- 各期发布档案：period 为该期"当月"列覆盖的月份区间(2020-02 期为 1–2 月合并，无 1 月单月)，
-- units 记录各表页面标注单位原样(2025 年表 13 误标 RMB，经表 17 逐项核对实为千美元)
CREATE TABLE IF NOT EXISTS cn_bulletin_issue(
  month TEXT PRIMARY KEY, p_start TEXT NOT NULL, p_end TEXT NOT NULL,
  published TEXT, units TEXT, tables INTEGER);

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

-- ===== 维度归一化表与只读分析视图（与 runtime/config.json 及静态映射表幂等同步）=====
CREATE TABLE IF NOT EXISTS dim_china_ports(
  portid   TEXT PRIMARY KEY,
  portname TEXT,
  label    TEXT,
  region   TEXT,
  role     TEXT,
  grain    INTEGER DEFAULT 0);

CREATE TABLE IF NOT EXISTS dim_esr_codes(
  kind TEXT NOT NULL,
  code INTEGER NOT NULL,
  name TEXT NOT NULL,
  PRIMARY KEY(kind, code));

CREATE TABLE IF NOT EXISTS dim_twse_segments(
  code    TEXT PRIMARY KEY,
  name    TEXT,
  segment TEXT);

-- ports_daily 全球大表二级索引（按港口/国别 + 日期区间走索引，避免百万行全表扫）:
CREATE INDEX IF NOT EXISTS idx_ports_daily_port_date ON ports_daily(portid, date);
CREATE INDEX IF NOT EXISTS idx_ports_daily_country_date ON ports_daily(country, date);

CREATE VIEW IF NOT EXISTS v_china_ports_daily AS
SELECT p.date, p.portid, p.portname, d.label, d.region, d.role, d.grain,
       p.country, p.portcalls, p.portcalls_container, p.portcalls_dry_bulk,
       p.portcalls_tanker, p.portcalls_roro,
       p.import_total, p.export_total,
       p.imports_dry_bulk, p.exports_dry_bulk,
       p.imports_roro, p.exports_roro
FROM ports_daily p
JOIN dim_china_ports d ON d.portid = p.portid;

CREATE VIEW IF NOT EXISTS v_esr_weekly AS
SELECT e.commodity_code,
       COALESCE(dc.name, CAST(e.commodity_code AS TEXT)) AS commodity_name,
       e.country_code,
       COALESCE(dn.name, CAST(e.country_code AS TEXT)) AS country_name,
       e.week_end, e.market_year,
       e.gross_new, e.net_sales, e.weekly_exports,
       e.outstanding, e.accum_exports,
       e.nextmy_net, e.nextmy_outstanding,
       ROUND(e.net_sales / 1e4, 2) AS net_sales_wan_t,
       ROUND(e.weekly_exports / 1e4, 2) AS weekly_exports_wan_t,
       ROUND(e.outstanding / 1e4, 2) AS outstanding_wan_t,
       ROUND(e.accum_exports / 1e4, 2) AS accum_exports_wan_t
FROM esr_weekly e
LEFT JOIN dim_esr_codes dc ON dc.kind = 'commodity' AND dc.code = e.commodity_code
LEFT JOIN dim_esr_codes dn ON dn.kind = 'country' AND dn.code = e.country_code;

CREATE VIEW IF NOT EXISTS v_tw_revenue_labeled AS
SELECT r.year_month, r.market, r.registration, r.code, r.name, r.industry,
       r.rev_current, r.rev_prev_month, r.rev_prev_year_month,
       ROUND(COALESCE(r.rev_current, 0) / 1e5, 2) AS rev_yi_twd,
       r.mom_pct, r.yoy_pct, r.rev_cum, r.rev_cum_prev_year, r.cum_yoy_pct,
       r.has_remark, r.remark,
       CASE
           WHEN r.industry IN (
               '半導體業','電腦及週邊設備業','光電業','通信網路業',
               '電子零組件業','電子通路業','其他電子業'
           ) AND r.code NOT IN ('2412','3045','4904') THEN 1
           ELSE 0
       END AS is_elec,
       l.is_noise, l.price_type,
       l.china_related, l.china_sentiment, l.reason_summary, l.needs_review,
       s.segment AS verified_segment
FROM tw_revenue_monthly r
LEFT JOIN tw_remark_labels l ON l.code = r.code AND l.remark = TRIM(r.remark)
LEFT JOIN dim_twse_segments s ON s.code = r.code;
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
)


def sync_reference_dims(conn, cfg_path=None, segment_map_path=None):
    """从 runtime/config.json 与台股电子细分映射表幂等同步参考维表（纯标准库，不触碰历史业务表）。"""
    path = Path(cfg_path) if cfg_path is not None else CONFIG_PATH
    port_rows = []
    esr_rows = []
    if path.is_file():
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = None
        if isinstance(cfg, dict):
            for p in cfg.get("ports") or ():
                if not isinstance(p, dict) or not p.get("id"):
                    continue
                port_rows.append((
                    str(p["id"]).strip(),
                    str(p.get("name") or "").strip(),
                    str(p.get("label") or "").strip(),
                    str(p.get("region") or "").strip(),
                    str(p.get("role") or "").strip(),
                    1 if p.get("grain") else 0,
                ))
            if port_rows:
                conn.execute("DELETE FROM dim_china_ports")
                conn.executemany(
                    "INSERT OR REPLACE INTO dim_china_ports(portid, portname, label, region, role, grain) "
                    "VALUES(?, ?, ?, ?, ?, ?)",
                    port_rows,
                )

            es = cfg.get("exportsales")
            if isinstance(es, dict):
                for kind, key in (("commodity", "commodities"), ("country", "countries")):
                    for item in es.get(key) or ():
                        if not isinstance(item, dict) or item.get("code") is None or not item.get("id"):
                            continue
                        esr_rows.append((kind, int(item["code"]), str(item["id"]).strip()))
            if esr_rows:
                conn.execute("DELETE FROM dim_esr_codes")
                conn.executemany(
                    "INSERT OR REPLACE INTO dim_esr_codes(kind, code, name) VALUES(?, ?, ?)",
                    esr_rows,
                )

    seg_candidates = []
    if segment_map_path is not None:
        seg_candidates.append(Path(segment_map_path))
    else:
        if cfg_path is not None:
            seg_candidates.append(Path(cfg_path).parent / "skills" / "tp-console" / "company_segment_map.json")
        seg_candidates.append(SEGMENT_MAP_PATH)

    seg_rows = []
    for sp in seg_candidates:
        if not sp.is_file():
            continue
        try:
            raw_seg = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        segs = raw_seg.get("segments", raw_seg) if isinstance(raw_seg, dict) else {}
        if not isinstance(segs, dict):
            continue
        for code, val in segs.items():
            code_s = str(code).strip()
            if not code_s or code_s.startswith("_"):
                continue
            if isinstance(val, dict):
                name_s = str(val.get("name") or "").strip()
                seg_s = str(val.get("segment") or "").strip()
            else:
                name_s, seg_s = "", str(val or "").strip()
            if seg_s:
                seg_rows.append((code_s, name_s, seg_s))
        if seg_rows:
            break
    if seg_rows:
        conn.execute("DELETE FROM dim_twse_segments")
        conn.executemany(
            "INSERT OR REPLACE INTO dim_twse_segments(code, name, segment) VALUES(?, ?, ?)",
            seg_rows,
        )

    return {
        "ports": len(port_rows),
        "esr_codes": len(esr_rows),
        "twse_segments": len(seg_rows),
    }


_V_ESR_WEEKLY_SQL = """
CREATE VIEW v_esr_weekly AS
SELECT e.commodity_code,
       COALESCE(dc.name, CAST(e.commodity_code AS TEXT)) AS commodity_name,
       e.country_code,
       COALESCE(dn.name, CAST(e.country_code AS TEXT)) AS country_name,
       e.week_end, e.market_year,
       e.gross_new, e.net_sales, e.weekly_exports,
       e.outstanding, e.accum_exports,
       e.nextmy_net, e.nextmy_outstanding,
       ROUND(e.net_sales / 1e4, 2) AS net_sales_wan_t,
       ROUND(e.weekly_exports / 1e4, 2) AS weekly_exports_wan_t,
       ROUND(e.outstanding / 1e4, 2) AS outstanding_wan_t,
       ROUND(e.accum_exports / 1e4, 2) AS accum_exports_wan_t
FROM esr_weekly e
LEFT JOIN dim_esr_codes dc ON dc.kind = 'commodity' AND dc.code = e.commodity_code
LEFT JOIN dim_esr_codes dn ON dn.kind = 'country' AND dn.code = e.country_code;
"""


_V_TW_REVENUE_LABELED_SQL = """
CREATE VIEW v_tw_revenue_labeled AS
SELECT r.year_month, r.market, r.registration, r.code, r.name, r.industry,
       r.rev_current, r.rev_prev_month, r.rev_prev_year_month,
       ROUND(COALESCE(r.rev_current, 0) / 1e5, 2) AS rev_yi_twd,
       r.mom_pct, r.yoy_pct, r.rev_cum, r.rev_cum_prev_year, r.cum_yoy_pct,
       r.has_remark, r.remark,
       CASE
           WHEN r.industry IN (
               '半導體業','電腦及週邊設備業','光電業','通信網路業',
               '電子零組件業','電子通路業','其他電子業'
           ) AND r.code NOT IN ('2412','3045','4904') THEN 1
           ELSE 0
       END AS is_elec,
       l.is_noise, l.price_type,
       l.china_related, l.china_sentiment, l.reason_summary, l.needs_review,
       s.segment AS verified_segment
FROM tw_revenue_monthly r
LEFT JOIN tw_remark_labels l ON l.code = r.code AND l.remark = TRIM(r.remark)
LEFT JOIN dim_twse_segments s ON s.code = r.code;
"""


def ensure_schema(conn, cfg_path=None, segment_map_path=None):
    """幂等建表、建二级索引、平滑补齐新增审计列与升级分析视图并同步维度参考表（绝不破坏存量数据）。"""
    conn.executescript(SCHEMA)
    for tbl, col, typ in _MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {typ}")
    esr_view_cols = {r[1] for r in conn.execute("PRAGMA table_info(v_esr_weekly)")}
    if "net_sales_wan_t" not in esr_view_cols:
        conn.execute("DROP VIEW IF EXISTS v_esr_weekly")
        conn.executescript(_V_ESR_WEEKLY_SQL)
    tw_view_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name='v_tw_revenue_labeled'"
    ).fetchone()
    if tw_view_row is None or "CASE" not in str(tw_view_row[0] or "").upper():
        conn.execute("DROP VIEW IF EXISTS v_tw_revenue_labeled")
        conn.executescript(_V_TW_REVENUE_LABELED_SQL)
    sync_reference_dims(conn, cfg_path=cfg_path, segment_map_path=segment_map_path)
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
    ("cn_partner_monthly", "month"),
    ("cn_hs2_monthly", "month"),
    ("cn_commodity_monthly", "month"),
    ("cn_partner_hs_monthly", "month"),
    ("cn_sitc_monthly", "month"),
    ("cn_regime_monthly", "month"),
    ("cn_enttype_monthly", "month"),
    ("cn_location_monthly", "month"),
    ("cn_district_monthly", "month"),
    ("cn_area_monthly", "month"),
    ("cn_fie_monthly", "month"),
    ("cn_commodity_regime_monthly", "month"),
    ("cn_bulletin_issue", "month"),
    ("cn_annual", "release"),
    ("vn_item_monthly", "month"),
    ("vn_fast_monthly", "month"),
    ("tw_revenue_monthly", "year_month"),
)


def table_freshness(conn):
    """查询各现役表的最新日期与行数。"""
    out = {}
    for table, date_col in FRESHNESS_TABLES:
        row = conn.execute(
            f"SELECT MAX({date_col}), COUNT(*) FROM {table}").fetchone()
        out[table] = {"latest": row[0], "rows": row[1]}
    return out
