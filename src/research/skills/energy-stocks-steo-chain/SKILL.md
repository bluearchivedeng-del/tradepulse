---
name: energy-stocks-steo-chain
category: research
description: 纯物理宏观原油研究方法论（镜像 USDA WASDE 范式，零盘面价格噪音）：以 EIA STEO 全球与分国别产需历史及预测（OPEC+/非OPEC 美洲硬增量供给、OECD/非OECD 与美欧中印消费、OPEC 剩余产能、OECD 商业库存与可用天数）及跨月修订考古为主轴，以 §一/§二海运油轮船数做高频实体交叉核验。
tags: [能源, 原油, 石油, 库存, 可用天数, OECD, OPEC, 剩余产能, 沙特, 伊朗, 页岩油, 非OPEC, 供需, 供需差, 修订, EIA, STEO, energy, stocks, crude, oil, oecd, opec]
tables: [eia_steo, eia_steo_vintage, dim_eia_steo, v_eia_steo, chokepoints_daily, ports_daily, v_china_ports_daily, cross_verify]
tools: [get_console_snapshot, get_data_catalog, query_db, search_texts]
---

# 纯物理宏观原油研究 SOP：STEO 全球/分国别预测与修订考古 × 实体高频海运

## 1. 适用问题
- 定位全球液态燃料中期平衡：读取 EIA STEO 全球产量、消费、隐含供需差（产−需）、**OPEC 剩余产能（安全垫）**与 **OECD 商业库存（含可用天数）**；
- 对比 `eia_steo_vintage` 最近两期不同月份快照的跨月修订，并拆解驱动来源：**OPEC+ 政治弹性（总盘/原油/沙特/伊朗/俄）**、**非 OPEC 美洲硬增量（总盘/美/加/巴/圭）**与**需求端（OECD vs 非 OECD 及美欧中印四巨头）**（镜像 `§六 USDA WASDE` 重点国家思路）；
- 用 **§一/§二海运油轮纯船数**（霍尔木兹/曼德/博斯普鲁斯海峡、中国主要油气港）高频核验全球原油海运供给咽喉与中国实体进口需求。

## 2. 表结构与单位红线（严防量级错 1000 倍）
- **`eia_steo` / `v_eia_steo` / `dim_eia_steo` & `eia_steo_vintage`**（月度 `YYYY-MM`，含历史实盘与未来 12–24 个月预测，共 20 条序列）：
  - 推荐直查归一化视图 `v_eia_steo`（自动关联 `dim_eia_steo` 带中文 `series_name` 与 `unit`；如遇旧快照暂缺视图可直查 `eia_steo`），或核对已预取的 `code_maps["eia_steo"]`（含 20 序列对照、供需差与 OECD 可用天数公式）；
  - 全球总量与安全垫：`PAPR_WORLD`（全球液态产量）、`PATC_WORLD`（全球液态消费）、`PAPR_OPEC`（OPEC 液态总产量）、`COPR_OPEC`（OPEC 原油产量）、`COPS_OPEC`（OPEC 剩余产能）、`PAPR_NONOPEC`（非 OPEC 总产量），单位均为 `million barrels per day`；`PASC_OECD_T3` 为 OECD 商业石油库存（`million barrels, end-of-period`，除以 `PATC_OECD` 得 OECD 可用天数）；
  - 分国别与阵营拆解（单位均为 `million barrels per day`）：
    - 供给侧（OPEC+ 与美洲硬增量）：`COPR_SA`（沙特）、`COPR_IR`（伊朗）、`PAPR_RS`（俄罗斯）、`PAPR_US`（美国）、`PAPR_CA`（加拿大）、`PAPR_BR`（巴西）、`PAPR_GY`（圭亚那）；
    - 需求侧（发达 vs 新兴与四巨头）：`PATC_OECD`（OECD 发达）、`PATC_NON_OECD`（非 OECD 新兴）、`PATC_US`（美国）、`PATC_OECD_EUROPE`（OECD 欧洲）、`PATC_CH`（中国）、`PATC_IN`（印度）；
  - **隐含供需差 = `PAPR_WORLD − PATC_WORLD`**（负=去库偏紧，正=累库偏松）；修订考古须取 `eia_steo_vintage` 最近两期**不同月份**的 `snapshot_date` 对比，且年度均值须满足 12 个月齐全。

## 3. 标准分析步骤
1. 首轮 `plan_and_route` 已 0-Token 自动预取表新鲜度、`eia_steo`/`eia_steo_vintage`/`v_eia_steo` 列结构样例与 20 序列 `code_maps`，且 `cross_verify(module='eia')` 告警会自动过滤注入下游审校；若需直接读取控制台同口径摘要（纯物理 `regime_verdict`、历史年度基线 `steo_history_annual`、今明两年 OECD 可用天数/历史分位与 16 项国别统计 `steo_countries`），可调 `get_console_snapshot`。
2. 视问题选用下方 SQL 模板 ①–③ 交叉取证（`chokepoints_daily` 与 `v_china_ports_daily` 可同回合并发批查）；涉及跨月全序列修订排序、OECD 多年历史分位或油轮相关性计算时，优先委托 `run_calc_task`（CodeAgent 隔离沙盒）零抄数完成。
3. 如需结合地缘冲突、制裁或航运事件归因，调用 `search_texts(source="news", query="oil|crude|OPEC|Hormuz|sanction|tanker")`（底层透明走 Qdrant Hybrid RAG 四级漏斗，未启 Qdrant 时自动降级 SQL `LIKE`；切勿对仅存韩/越快报的 `source="archive"` 搜原油关键词）。

## 4. 常用只读 SQL 模板
- **① STEO 跨月修订考古（全球总量 + 分国别产需驱动）**：
```sql
WITH snaps AS (SELECT DISTINCT snapshot_date FROM eia_steo_vintage),
pick AS (
  SELECT snapshot_date AS cur_s,
         (SELECT MAX(snapshot_date) FROM snaps
           WHERE substr(snapshot_date, 1, 7) <> substr(s.snapshot_date, 1, 7)) AS prev_s
  FROM snaps s
  ORDER BY snapshot_date DESC
  LIMIT 1
),
yr AS (
  SELECT v.snapshot_date AS snap, v.series_id, substr(v.period, 1, 4) AS y,
         COUNT(*) AS n_months, AVG(v.value) AS avg_val
  FROM eia_steo_vintage v
  WHERE v.snapshot_date IN (SELECT cur_s FROM pick UNION SELECT prev_s FROM pick)
    AND v.series_id IN ('PAPR_WORLD','PATC_WORLD','PAPR_OPEC','COPR_OPEC','COPS_OPEC','COPR_SA','COPR_IR','PAPR_NONOPEC','PAPR_US','PAPR_RS','PAPR_CA','PAPR_BR','PAPR_GY','PATC_OECD','PATC_NON_OECD','PATC_US','PATC_OECD_EUROPE','PATC_CH','PATC_IN')
  GROUP BY v.snapshot_date, v.series_id, y
  HAVING COUNT(*) = 12
)
SELECT c.y AS year, c.series_id,
       ROUND(c.avg_val, 2) AS now_mmbd,
       ROUND(p.avg_val, 2) AS prev_mmbd,
       ROUND(c.avg_val - p.avg_val, 2) AS rev_mmbd
FROM yr c
JOIN yr p ON p.y = c.y AND p.series_id = c.series_id AND p.snap = (SELECT prev_s FROM pick)
WHERE c.snap = (SELECT cur_s FROM pick)
ORDER BY c.y, c.series_id
```
- **② STEO 全球年度总账与 OECD 可用天数（全史实盘 + 预测年度）**：
```sql
WITH ann AS (
  SELECT substr(period, 1, 4) AS year,
         AVG(CASE WHEN series_id = 'PAPR_WORLD' THEN value END) AS world_prod,
         AVG(CASE WHEN series_id = 'PATC_WORLD' THEN value END) AS world_cons,
         AVG(CASE WHEN series_id = 'COPS_OPEC' THEN value END) AS opec_spare,
         AVG(CASE WHEN series_id = 'PATC_OECD' THEN value END) AS oecd_cons,
         MAX(CASE WHEN series_id = 'PASC_OECD_T3' AND substr(period, 6, 2) = '12' THEN value END) AS oecd_stocks_eoy,
         COUNT(DISTINCT CASE WHEN series_id = 'PAPR_WORLD' THEN period END) AS n_months
  FROM eia_steo
  GROUP BY year
  HAVING n_months = 12
)
SELECT year,
       ROUND(world_prod, 2) AS prod_mmbd,
       ROUND(world_cons, 2) AS cons_mmbd,
       ROUND(world_prod - world_cons, 2) AS balance_mmbd,
       ROUND(opec_spare, 2) AS opec_spare_mmbd,
       ROUND(oecd_stocks_eoy, 1) AS oecd_stocks_mmb,
       ROUND(oecd_stocks_eoy / NULLIF(oecd_cons, 0), 1) AS oecd_days
FROM ann
ORDER BY year
```
- **③ STEO 月度供需差 × 海峡油轮日均通行量（霍尔木兹 / 博斯普鲁斯，月度对齐）**：
```sql
WITH st AS (
  SELECT period AS ym,
         MAX(CASE WHEN series_id = 'PAPR_WORLD' THEN value END) AS world_prod,
         MAX(CASE WHEN series_id = 'PATC_WORLD' THEN value END) AS world_cons
  FROM eia_steo
  WHERE series_id IN ('PAPR_WORLD', 'PATC_WORLD')
  GROUP BY period
),
tank AS (
  SELECT substr(date, 1, 7) AS ym,
         AVG(CASE WHEN portname = 'Strait of Hormuz' THEN n_tanker END) AS hormuz_tankers,
         AVG(CASE WHEN portname = 'Bosporus Strait' THEN n_tanker END) AS bosporus_tankers
  FROM chokepoints_daily
  WHERE portname IN ('Strait of Hormuz', 'Bosporus Strait')
  GROUP BY ym
)
SELECT t.ym,
       ROUND(st.world_prod - st.world_cons, 2) AS steo_balance_mmbd,
       ROUND(t.hormuz_tankers, 1) AS hormuz_tankers_avg,
       ROUND(t.bosporus_tankers, 1) AS bosporus_tankers_avg
FROM tank t
JOIN st ON st.ym = t.ym
ORDER BY t.ym DESC
```

## 5. 解读红线
- `cross_verify` 中 `module = 'eia'` 出现 `mismatch` 时，说明 STEO 量级带被破坏（如量级错 1000 倍），**相关数值不得直接引用**。
- 研判原油须以 **STEO 全球供需差 + 跨月修订 + OPEC 剩余产能 + OECD 商业库存及可用天数**定中期大方向，再以霍尔木兹/博斯普鲁斯海峡与中国油气港油轮船数做高频实体核验；原油周期领先下游炼化与股市月营收，研判原油不引入滞后的台股/东亚下游金额口径。
- 跨源存在发布时滞（STEO 月度快照、海峡/港口 8–10 天），归因时必须分别标注各源「数据至」日期。
