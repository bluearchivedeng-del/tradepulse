---
name: energy-stocks-steo-chain
category: research
description: 全球宏观原油研究方法论：美国 EIA 周度库存（商业原油剔SPR/SPR/库欣/汽油/馏分油）、可用天数、炼厂开工与原油进出口、STEO 全球液态燃料供需与 OPEC 剩余产能、布伦特/WTI 期货期限结构月差、日本 PAJ 周度实盘锚、§八 台湾成品油出口/石脑油/亚洲 LNG 进口与台塑化(6505)/塑化月营收备注联动，以及海峡油轮/BDTI/中国 8 大油气港/乌克兰主权债交叉印证。
tags: [能源, 原油, 石油, 库存, 可用天数, 裂解价差, 炼厂, 炼化, 开工率, 库欣, 柴油, 馏分油, 汽油, 成品油, 石脑油, LNG, 液化天然气, 台塑化, 塑化, SPR, 战略储备, OPEC, 剩余产能, 供需, 供需差, 修订, EIA, STEO, WPSR, PAJ, 日本库存, 石連週報, 月差, 期限结构, Backwardation, Contango, Brent-WTI, crack, energy, stocks, crude, oil, refinery, cushing, distillate, gasoline]
tables: [eia_weekly, eia_steo, eia_steo_vintage, paj_weekly, oil_curve_daily, tw_item, tw_revenue_monthly, tw_remark_labels, chokepoints_daily, freight_daily, ports_daily, bond_daily, cross_verify]
tools: [get_console_snapshot, get_data_catalog, query_db, search_texts]
---

# 宏观原油全景：EIA 库存时钟 × STEO 产能平衡 × 期货月差 × 东亚炼化快源 × 油运地缘联动 SOP

## 1. 适用问题
- 判断美国商业原油（剔 SPR）、库欣（WTI 交割地）、汽油、馏分油（柴油）处于 5 年同周紧平衡还是宽松区，并结合 SPR（战略石油储备）收/抛储与原油净进口识别周报单周船期噪音；
- 用「可用天数 = 库存 ÷ 近 4 周均流量」评估真实缓冲厚度，跟踪炼厂开工率与汽柴油表观消费；
- 对比 EIA STEO 最近两期快照的全球产量/消费修订，并拆解 **OPEC 原油产量 / OPEC 剩余产能（安全垫）/ 非 OPEC 液态产量**；
- 透过 **布伦特/WTI 期货期限结构**（`M1−M2` 即期挤仓、`M1−M6` 中期隐含库存、`Brent−WTI` 美油出口套利窗）做 T+0 实时供需验证；
- 结合 **日本 PAJ 石連週報**（亚洲周度实盘库存与炼厂稼働率）、**§八 台湾 MOF 通关品目**（成品油 4 品出口、石脑油进口、亚洲 LNG 进口，滞后 7–8 天）以及 **TWSE 炼化/塑化月营收与备注标签**（`6505 台塑化`、`1326 台化`、`1301 台塑`、`1303 南亞` 及 `supply_tight`/`cost_pass`/`hurt` 备注信号，滞后 ~11 天），穿透东亚成品油裂解景气与顺价传导；
- 透过 **海峡油轮 / BDTI / BCTI / 中国 8 大油气港油轮挂靠** 与 **§七 乌克兰 2029 主权债** 做海运实物买盘与地缘风险溢价交叉印证。

## 2. 表结构与单位红线（严防量级错 1000 倍）
- **`eia_weekly`**（周度，主键 `series_id, week_end`）：`week_end` 为**周五**截止日（周三 10:30 ET 发布，周四 UTC 可见），**单位看 `unit` 列**：
  - 库存类 `MBBL` = **千桶**（÷1e5 得亿桶）：`WCESTUS1` 商业原油（剔 SPR）、`WCSSTUS1` 战略石油储备（SPR）、`W_EPC0_SAX_YCUOK_MBBL` 库欣、`WGTSTUS1` 汽油、`WDISTUS1` 馏分油；
  - 流量类 `MBBL/D` = **千桶/日**（÷1000 得百万桶/日）：`WCRRIUS2` 炼厂原油投入、`WCRFPUS2` 原油产量、`WCRIMUS2` 原油进口、`WCREXUS2` 原油出口（净进口 = `WCRIMUS2 − WCREXUS2`）、`WGFUPUS2` 汽油表观消费、`WDIUPUS2` 馏分油表观消费；
  - 比率类 `%`：`WPULEUS3` 炼厂开工率（百分数，96.9 即 96.9%）；
  - 现货价类（周均，来自 `petroleum/pri/spt/data/`）：`RWTC`（WTI 原油，`$/BBL`）、`RBRTE`（Brent 原油，`$/BBL`）、`EER_EPMRU_PF4_RGC_DPG`（美湾常规汽油，`$/GAL`）、`EER_EPD2DXL0_PF4_RGC_DPG`（美湾超低硫柴油，`$/GAL`）；
  - **美湾 3-2-1 裂解价差（$/桶）= `(2 × 美湾汽油 + 1 × 美湾柴油) × 42 / 3 − WTI`**（1 桶=42 加仑，渲染时现算不落库）；
  - **可用天数 = 库存(MBBL) ÷ 同周截止近 4 周均流量(MBBL/D)**（单位同为千桶与千桶/日才可直接相除得天）。
- **`eia_steo` & `eia_steo_vintage`**（月度 `YYYY-MM`，含未来 12–24 个月预测）：
  - `PAPR_WORLD`（全球液态产量）、`PATC_WORLD`（全球液态消费）、`COPR_OPEC`（OPEC 原油产量）、`COPS_OPEC`（OPEC 剩余产能）、`PAPR_NONOPEC`（非 OPEC 液态产量），单位均为 `million barrels per day`；`PASC_OECD_T3` 为 OECD 商业石油库存（`million barrels, end-of-period`）；
  - **隐含供需差 = `PAPR_WORLD − PATC_WORLD`**（负=去库·利多，正=累库·利空）；修订考古须取 `eia_steo_vintage` 最近两期**不同月份**的 `snapshot_date` 对比。
- **`oil_curve_daily`**（新浪外盘期货分月合约日频快照，主键 `product, month, date`）：`product` 为 `brent` / `wti`，`month` 为合约月 `YYYY-MM`，`price` 为美元/桶。计算 `M1−M6` / `M1−M2` 必须按**真实合约月历差（+5 月 / +1 月）**匹配，不可按排序下标硬减；正值=Backwardation（近月升水·现货紧·利多），负值=Contango（近月贴水·过剩·利空）。
- **`paj_weekly`**（日本石油连盟石連週報，主键 `series_id, week_end`，対象周至周六截止、免费版次周三正午开放）：
  - `CRUDE_STOCK_KL`（原油周末库存，**不含洋上在库**）、`SEMI_STOCK_KL`（半制品+装置原料）、`CRUDE_RUNS_KL`（周间原油处理量）：单位均为 **`KL`（千升）**，换算红线 **`1 kl = 6.2898 桶`**（库存 `× 6.2898e-6` 得百万桶；周处理量 `× 6.2898 / 7e6` 得百万桶/日）；
  - `REFINERY_UTIL_PCT`（常压蒸馏实稼働率，`%`）。
- **`tw_item`**（台湾 MOF 通关品目月报，滞后 7–8 天，`value_usd` 单位美元，÷1e8 得亿美元）：
  - 成品油出口（`flow='X'`）：`Diesel Fuel`、`Gasoline`、`Fuel Oil`、`Kerosene Type Jet Fuel`；
  - 亚洲石化/能源进口（`flow='M'`）：`Naphtha, Mineral`（轻油/石脑油，单月易受船期扰动须看近 3 月均）、`Liquefied Natural Gas`（亚洲 LNG 账单）。
- **`tw_revenue_monthly` & `tw_remark_labels`**（台股月营收，滞后 ~11 天，`rev_current` 单位**千新台币**，÷1e5 得亿 NT$）：
  - 聚焦 `industry IN ('油電燃氣業', '塑膠工業')` 与龙头 `6505 台塑化`、`1326 台化`、`1301 台塑`、`1303 南亞`，结合 `tw_remark_labels.price_type`（`supply_tight` / `cost_pass` / `hurt`）检验油价上涨是需求共振顺价还是成本挤压。

## 3. 标准分析步骤
1. 调用 `get_console_snapshot`：直接读取 `summary.energy`（涵盖顶部纯规则 `regime_verdict`、美国原油可用天数/分位、3-2-1 裂解价差与 Brent 现货 5 年分位、SPR、净进口、STEO 供需差与 OPEC 剩余产能、布伦特 M1−M6 / M1−M2 / Brent−WTI、PAJ 日本原油库存、台湾成品油出口与 LNG 进口、台塑化 6505 月营收同比与炼化/塑化备注计数、BDTI / 霍尔木兹油轮 / 中国 8 大油气港与乌克兰 2029 主权债），并检查 `verify_flags` 中 `module IN ('eia','paj','oilcurve')` 的告警。
2. 调用 `get_data_catalog` 核实各表最新日期（期货 T+0、运价/乌债 1–2 天、EIA/PAJ 周频 4–6 天、台湾 MOF 7–8 天、海峡/港口 8–10 天、TWSE 月营收 ~11 天），回答时分别标明「数据至」日期。
3. 视问题选用下方 SQL 模板 ①–⑥ 交叉取证。

## 4. 常用只读 SQL 模板
- **① 最新一周 EIA 序列：周环比与近 4 周均变化（含 SPR 与原油进口/出口）**：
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
SELECT w.series_id,
       w.week_end,
       w.value,
       w.unit,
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
- **② STEO 修订考古：最近两期不同月份快照的年度产量/消费/隐含供需差修订**：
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
  SELECT v.snapshot_date AS snap, substr(v.period, 1, 4) AS y,
         AVG(CASE WHEN v.series_id = 'PAPR_WORLD' THEN v.value END) AS prod,
         AVG(CASE WHEN v.series_id = 'PATC_WORLD' THEN v.value END) AS cons
  FROM eia_steo_vintage v
  WHERE v.snapshot_date IN (SELECT cur_s FROM pick UNION SELECT prev_s FROM pick)
  GROUP BY v.snapshot_date, y
)
SELECT c.y AS year,
       (SELECT cur_s FROM pick) AS current_snapshot,
       (SELECT prev_s FROM pick) AS previous_snapshot,
       ROUND(c.prod, 3) AS prod_now,
       ROUND(p.prod, 3) AS prod_prev,
       ROUND(c.prod - p.prod, 3) AS prod_revision,
       ROUND(c.cons, 3) AS cons_now,
       ROUND(p.cons, 3) AS cons_prev,
       ROUND(c.cons - p.cons, 3) AS cons_revision,
       ROUND((c.prod - c.cons) - (p.prod - p.cons), 3) AS balance_revision
FROM yr c
JOIN yr p ON p.y = c.y AND p.snap = (SELECT prev_s FROM pick)
WHERE c.snap = (SELECT cur_s FROM pick)
ORDER BY c.y
```
- **③ 能源周报 × 海峡油轮通行 × 油轮运价对齐**（±7 天窗日均）：
```sql
WITH wk AS (
  SELECT week_end,
         MAX(CASE WHEN series_id = 'WCESTUS1' THEN value END) AS crude_stock,
         MAX(CASE WHEN series_id = 'WCREXUS2' THEN value END) AS crude_export,
         MAX(CASE WHEN series_id = 'WPULEUS3' THEN value END) AS refinery_util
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
),
fr AS (
  SELECT date,
         MAX(CASE WHEN index_id = 'BDTI' THEN value END) AS bdti,
         MAX(CASE WHEN index_id = 'BCTI' THEN value END) AS bcti
  FROM freight_daily
  GROUP BY date
)
SELECT w.week_end,
       ROUND(w.crude_stock, 0) AS crude_stock_mbbl,
       ROUND(w.crude_export, 0) AS crude_export_mbpd,
       ROUND(w.refinery_util, 1) AS refinery_util_pct,
       (SELECT AVG(t.hormuz) FROM tank t
         WHERE t.date > date(w.week_end, '-7 days') AND t.date <= date(w.week_end, '+7 days')) AS hormuz_tankers_7d,
       (SELECT AVG(t.bosporus) FROM tank t
         WHERE t.date > date(w.week_end, '-7 days') AND t.date <= date(w.week_end, '+7 days')) AS bosporus_tankers_7d,
       (SELECT AVG(f.bdti) FROM fr f
         WHERE f.date > date(w.week_end, '-7 days') AND f.date <= date(w.week_end, '+7 days')) AS bdti_7d,
       (SELECT AVG(f.bcti) FROM fr f
         WHERE f.date > date(w.week_end, '-7 days') AND f.date <= date(w.week_end, '+7 days')) AS bcti_7d
FROM wk w
ORDER BY w.week_end DESC
```
- **④ PAJ 日本周度原油库存/炼厂开工（换算桶口径）与最新日布伦特/WTI 期货期限结构**：
```sql
WITH paj_lat AS (SELECT MAX(week_end) AS wk FROM paj_weekly),
cur_lat AS (SELECT MAX(date) AS dt FROM oil_curve_daily)
SELECT 'PAJ' AS src, series_id AS item, week_end AS as_of,
       CASE WHEN series_id = 'CRUDE_RUNS_KL' THEN ROUND(value * 6.2898 / 7000000.0, 2)
            WHEN unit = 'KL' THEN ROUND(value * 6.2898 / 1000000.0, 2)
            ELSE ROUND(value, 1) END AS val,
       CASE WHEN series_id = 'CRUDE_RUNS_KL' THEN 'MMBD'
            WHEN unit = 'KL' THEN 'MMB'
            ELSE unit END AS unit
FROM paj_weekly
WHERE week_end = (SELECT wk FROM paj_lat)
UNION ALL
SELECT 'CURVE' AS src, product || ':' || month AS item, date AS as_of,
       ROUND(price, 2) AS val, 'USD/BBL' AS unit
FROM oil_curve_daily
WHERE date = (SELECT dt FROM cur_lat)
ORDER BY src, item
LIMIT 40
```
- **⑤ §八 联动：台湾 MOF 成品油出口与石脑油/亚洲 LNG 进口（亿美元）**：
```sql
WITH lat AS (
  SELECT MAX(month) AS lm FROM tw_item
  WHERE item IN ('Diesel Fuel','Gasoline','Fuel Oil','Kerosene Type Jet Fuel','Naphtha, Mineral','Liquefied Natural Gas')
)
SELECT flow, item, month, ROUND(value_usd / 1e8, 2) AS usd_100m
FROM tw_item
WHERE month >= printf('%04d-%02d', CAST(substr((SELECT lm FROM lat),1,4) AS INT) - 1, CAST(substr((SELECT lm FROM lat),6,2) AS INT))
  AND (
    (flow = 'X' AND item IN ('Diesel Fuel','Gasoline','Fuel Oil','Kerosene Type Jet Fuel'))
    OR (flow = 'M' AND item IN ('Naphtha, Mineral','Liquefied Natural Gas'))
  )
ORDER BY month DESC, flow, value_usd DESC
LIMIT 40
```
- **⑥ §八 联动：台股油電燃氣業/塑膠工業月营收龙头（6505 台塑化、台塑四宝）与行业汇总**：
```sql
WITH lm AS (
  SELECT MAX(year_month) AS ym FROM tw_revenue_monthly
  WHERE industry IN ('油電燃氣業', '塑膠工業')
)
SELECT code, name, industry, year_month,
       ROUND(rev_current / 1e5, 1) AS rev_yi_ntd,
       mom_pct, yoy_pct, substr(remark, 1, 80) AS remark_head
FROM tw_revenue_monthly
WHERE year_month = (SELECT ym FROM lm)
  AND industry IN ('油電燃氣業', '塑膠工業')
ORDER BY rev_current DESC
LIMIT 20
```

## 5. 解读红线
- `cross_verify` 中 `module IN ('eia','paj','oilcurve')` 出现 `mismatch` 时，说明量级或物理不变式被破坏（如量级错 1000 倍、库欣 ≥ 商业原油、期货价格越带），**相关数值不得直接引用**；`needs_review`（如周环比 `|>15%|`、期货相邻月跳变）须在结论中如实披露。
- 美国库存只是全球供需的一角：紧平衡结论须交叉验证 STEO 供需差 + OPEC 剩余产能、布伦特 M1−M6 期限结构、PAJ 亚洲周度锚、台湾成品油/LNG 与台塑化月营收、以及中国 8 大油气港油轮挂靠与乌债地缘信号，不可单凭一周库存下结论。
- 跨源存在发布时滞（期货当日、运价/乌债 1–2 天、EIA/PAJ 周频 4–6 天、台湾 MOF 7–8 天、海峡/港口 8–10 天、TWSE 月营收 ~11 天），归因时必须分别标注各源「数据至」日期。
