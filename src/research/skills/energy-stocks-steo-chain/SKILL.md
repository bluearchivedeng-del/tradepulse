---
name: energy-stocks-steo-chain
category: research
description: 纯物理宏观原油研究方法论（镜像 USDA WASDE 范式，零盘面价格噪音）：以 EIA STEO 全球与分国别产需历史及预测（美/俄/OPEC/非OPEC 产量、美/中/印 消费、OPEC 剩余产能、OECD 商业库存）与跨月修订考古为主轴，以美国 EIA 周报实盘与 §一/§二海运油轮船数做按需交叉核验。
tags: [能源, 原油, 石油, 库存, 可用天数, 炼厂, 开工率, 库欣, 柴油, 馏分油, 汽油, SPR, 战略储备, OPEC, 剩余产能, 供需, 供需差, 修订, EIA, STEO, WPSR, energy, stocks, crude, oil, refinery, cushing, distillate, gasoline]
tables: [eia_steo, eia_steo_vintage, eia_weekly, chokepoints_daily, ports_daily, cross_verify]
tools: [get_console_snapshot, get_data_catalog, query_db, search_texts]
---

# 纯物理宏观原油研究 SOP：STEO 全球/分国别预测与修订考古 × 实体高频流向

## 1. 适用问题
- 定位全球液态燃料中期平衡：读取 EIA STEO 全球产量、消费、隐含供需差（产−需）、**OPEC 剩余产能（安全垫）**与 **OECD 商业库存**；
- 对比 `eia_steo_vintage` 最近两期不同月份快照的跨月修订，并拆解驱动来源：**美国/俄罗斯/OPEC/非OPEC 供给修订**与**美国/中国/印度需求修订**（镜像 `§六 USDA WASDE` 重点国家思路）；
- 用美国 EIA 周报 4 项全球宏观核验锚（商业原油可用天数、美国原油产量、原油净进口/出口、SPR 政策阀；已去除库欣/汽柴油/炼厂开工等本土短线噪音）兜底 STEO 月度盲区并甄别单周船期假去库；
- 用 **§一/§二海运油轮纯船数**（霍尔木兹/曼德/博斯普鲁斯海峡、中国 8 大油气港）高频核验全球原油海运供给咽喉与中国实体进口需求。

## 2. 表结构与单位红线（严防量级错 1000 倍）
- **`eia_steo` & `eia_steo_vintage`**（月度 `YYYY-MM`，含未来 12–24 个月预测，共 20 条序列）：
  - 全球总量与安全垫：`PAPR_WORLD`（全球液态产量）、`PATC_WORLD`（全球液态消费）、`PAPR_OPEC`（OPEC 液态总产量）、`COPR_OPEC`（OPEC 原油产量）、`COPS_OPEC`（OPEC 剩余产能）、`PAPR_NONOPEC`（非 OPEC 总产量），单位均为 `million barrels per day`；`PASC_OECD_T3` 为 OECD 商业石油库存（`million barrels, end-of-period`，除以 `PATC_OECD` 得 OECD 可用天数）；
  - 分国别与阵营拆解（单位均为 `million barrels per day`）：
    - 供给侧（OPEC+ 与美洲硬增量）：`COPR_SA`（沙特）、`COPR_IR`（伊朗）、`PAPR_RS`（俄罗斯）、`PAPR_US`（美国）、`PAPR_CA`（加拿大）、`PAPR_BR`（巴西）、`PAPR_GY`（圭亚那）；
    - 需求侧（发达 vs 新兴与四巨头）：`PATC_OECD`（OECD 发达）、`PATC_NON_OECD`（非 OECD 新兴）、`PATC_US`（美国）、`PATC_OECD_EUROPE`（OECD 欧洲）、`PATC_CH`（中国）、`PATC_IN`（印度）；
  - **隐含供需差 = `PAPR_WORLD − PATC_WORLD`**（负=去库偏紧，正=累库偏松）；修订考古须取 `eia_steo_vintage` 最近两期**不同月份**的 `snapshot_date` 对比，且年度均值须满足 12 个月齐全。
- **`eia_weekly`**（周度全球原油核验锚，主键 `series_id, week_end`）：`week_end` 为**周五**截止日（周三 10:30 ET 发布，周四 UTC 可见），仅采集 6 条可映射全球的纯原油序列（不再采集库欣、汽柴油与炼厂开工率），**单位看 `unit` 列**：
  - 库存类 `MBBL` = **千桶**（÷1e5 得亿桶）：`WCESTUS1` 商业原油（剔 SPR）、`WCSSTUS1` 战略石油储备（SPR）；
  - 流量类 `MBBL/D` = **千桶/日**（÷1000 得百万桶/日）：`WCRRIUS2` 炼厂原油投入（仅作商业原油可用天数分母）、`WCRFPUS2` 原油产量、`WCRIMUS2` 原油进口、`WCREXUS2` 原油出口（净进口 = `WCRIMUS2 − WCREXUS2`）；
  - **可用天数 = 商业原油库存(`WCESTUS1`, MBBL) ÷ 同周截止近 4 周均炼厂原油投入(`WCRRIUS2`, MBBL/D)**（单位同为千桶与千桶/日才可直接相除得天）。

## 3. 标准分析步骤
1. 调用 `get_console_snapshot`：直接读取 `summary.energy`（涵盖纯物理 `regime_verdict`、STEO 全球供需差与跨月修订、历史年度基线 `steo_history_annual`、OPEC 剩余产能、OECD 今明两年期末商业库存 `steo_oecd_stocks_mmb`/`steo_oecd_next_mmb`、分国别产需预测 `steo_countries`、美国商业原油可用天数/产量/净进口/SPR），并检查 `verify_flags` 中 `module='eia'` 的告警；如需海运油轮船数可按下方模板 ③ 跨查 `chokepoints_daily` / `ports_daily`。
2. 调用 `get_data_catalog` 核实各表最新日期（EIA 周报 5 天、海峡/港口 8–10 天、STEO 月度），回答时分别标明「数据至」日期。
3. 视问题选用下方 SQL 模板 ①–③ 交叉取证。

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
- **② 最新一周 EIA 纯物理周报（周环比与近 4 周均变化，含 SPR 与原油进出口）**：
```sql
WITH latest AS (SELECT MAX(week_end) AS wk FROM eia_weekly),
last4 AS (
  SELECT series_id, AVG(value) AS avg4
  FROM eia_weekly
  WHERE week_end > date((SELECT wk FROM latest), '-28 days')
  GROUP BY series_id
),
prev4 AS (
  SELECT series_id, AVG(value) AS avg4_prev
  FROM eia_weekly
  WHERE week_end > date((SELECT wk FROM latest), '-56 days')
    AND week_end <= date((SELECT wk FROM latest), '-28 days')
  GROUP BY series_id
)
SELECT w.series_id, w.week_end, w.value, w.unit,
       ROUND(w.value - p.value, 1) AS wow_change,
       ROUND(l.avg4 - v.avg4_prev, 1) AS change_4w_avg
FROM eia_weekly w
JOIN latest ON w.week_end = latest.wk
LEFT JOIN eia_weekly p
  ON p.series_id = w.series_id AND p.week_end = date(w.week_end, '-7 days')
LEFT JOIN last4 l ON l.series_id = w.series_id
LEFT JOIN prev4 v ON v.series_id = w.series_id
ORDER BY w.series_id
```
- **③ 能源周报 × 海峡油轮纯船数对齐（±7 天窗日均）**：
```sql
WITH wk AS (
  SELECT week_end,
         MAX(CASE WHEN series_id = 'WCESTUS1' THEN value END) AS crude_stock,
         MAX(CASE WHEN series_id = 'WCRFPUS2' THEN value END) AS crude_prod,
         MAX(CASE WHEN series_id = 'WCREXUS2' THEN value END) AS crude_export
  FROM eia_weekly
  WHERE week_end >= date((SELECT MAX(week_end) FROM eia_weekly), '-112 days')
  GROUP BY week_end
),
tank AS (
  SELECT date,
         SUM(CASE WHEN portname = 'Strait of Hormuz' THEN n_tanker END) AS hormuz,
         SUM(CASE WHEN portname = 'Bosporus Strait' THEN n_tanker END) AS bosporus
  FROM chokepoints_daily
  GROUP BY date
)
SELECT w.week_end,
       ROUND(w.crude_stock, 0) AS crude_stock_mbbl,
       ROUND(w.crude_prod, 0) AS crude_prod_mbpd,
       ROUND(w.crude_export, 0) AS crude_export_mbpd,
       (SELECT AVG(t.hormuz) FROM tank t
         WHERE t.date > date(w.week_end, '-7 days') AND t.date <= date(w.week_end, '+7 days')) AS hormuz_tankers_7d,
       (SELECT AVG(t.bosporus) FROM tank t
         WHERE t.date > date(w.week_end, '-7 days') AND t.date <= date(w.week_end, '+7 days')) AS bosporus_tankers_7d
FROM wk w
ORDER BY w.week_end DESC
```

## 5. 解读红线
- `cross_verify` 中 `module = 'eia'` 出现 `mismatch` 时，说明量级或物理不变式被破坏（如量级错 1000 倍、STEO 越带），**相关数值不得直接引用**；`needs_review`（如周环比 `|>15%|`）须在结论中如实披露。
- 严防把美国夏季例行去库误读为全球结构性紧缺：必须以 **STEO 全球供需差 + 跨月修订 + OPEC 剩余产能**定中期大方向，再以美国产量/净进口、霍尔木兹与中国油气港油轮船数做高频核验；原油周期领先下游炼化与股市月营收，研判原油不引入滞后的台股/东亚下游金额口径。
- 跨源存在发布时滞（EIA 周报 5 天、海峡/港口 8–10 天、STEO 月度），归因时必须分别标注各源「数据至」日期。
