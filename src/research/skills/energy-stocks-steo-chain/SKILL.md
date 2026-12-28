---
name: energy-stocks-steo-chain
category: research
description: 全球宏观原油研究方法论：美国 EIA 周度库存（商业原油剔SPR/SPR/库欣/汽油/馏分油与北美天然气）、可用天数、炼厂开工与原油进出口、STEO 全球液态燃料供需与 OPEC 剩余产能、三机构（EIA/IEA/OPEC）月报对照、JODI 非 OECD 库存与中国隐含原油补库、日本 PAJ 周度锚、布伦特/WTI 期货期限结构月差，以及海峡油轮/BDTI/中国油气港交叉印证。
tags: [能源, 原油, 石油, 天然气, 库存, 可用天数, 炼厂, 开工率, 库欣, 柴油, 馏分油, 汽油, SPR, 战略储备, 剩余产能, 供需, 供需差, 修订, EIA, STEO, WPSR, IEA, OPEC, OMR, MOMR, 月报, 三机构, 分歧度, JODI, 非OECD, 中国隐含补库, PAJ, 日本库存, 石連週報, 月差, 期限结构, Backwardation, Contango, Brent-WTI, consensus, energy, stocks, crude, oil, natural gas, refinery, cushing, distillate, gasoline]
tables: [eia_weekly, eia_steo, eia_steo_vintage, oil_balance_snapshot, jodi_stocks, paj_weekly, oil_curve_daily, chokepoints_daily, freight_daily, ports_daily, cross_verify]
tools: [get_console_snapshot, get_data_catalog, query_db, search_texts]
---

# 宏观原油全景：EIA 库存时钟 × STEO 产能平衡 × JODI/PAJ 全球拼图 × 期货月差 × 油运联动 SOP

## 1. 适用问题
- 判断美国商业原油（剔 SPR）、库欣（WTI 交割地）、汽油、馏分油（柴油）处于 5 年同周紧平衡还是宽松区，并结合 SPR（战略石油储备）收/抛储与原油净进口识别周报单周噪音；
- 用「可用天数 = 库存 ÷ 近 4 周均流量」评估真实缓冲厚度，跟踪炼厂开工率与汽柴油表观消费；
- 对比 EIA STEO 最近两期快照的全球产量/消费修订，并拆解 **OPEC 原油产量 / OPEC 剩余产能（安全垫）/ 非 OPEC 液态产量**；
- 将 EIA STEO 与 IEA OMR、OPEC MOMR 三机构隐含平衡并排对比方向与分歧度；
- 透过 **JODI-Oil** 追踪非 OECD 国家原油库存及**中国隐含原油补库/去库（产量 + 进口 − 炼厂加工量）**，并用 **日本 PAJ 石連週報** 观察亚洲周度实盘库存与炼厂稼働率；
- 透过 **布伦特/WTI 期货期限结构**（`M1−M2` 即期挤仓、`M1−M6` 中期隐含库存、`Brent−WTI` 美油出口套利窗）与海峡油轮/BDTI/中国 8 大油气港挂靠做高频交叉印证。

## 2. 表结构与单位红线（严防量级错 1000 倍）
- **`eia_weekly`**（周度，主键 `series_id, week_end`）：`week_end` 为**周五**截止日，**单位看 `unit` 列**：
  - 库存类 `MBBL` = **千桶**（÷1e5 得亿桶）：`WCESTUS1` 商业原油（剔 SPR）、`WCSSTUS1` 战略石油储备（SPR）、`W_EPC0_SAX_YCUOK_MBBL` 库欣、`WGTSTUS1` 汽油、`WDISTUS1` 馏分油；
  - 北美天然气 `BCF`（十亿立方英尺）：`NW2_EPG0_SWO_R48_BCF` Lower 48 地下工作库存（**仅北美 Henry Hub 区域口径，勿外推欧亚气价**）；
  - 流量类 `MBBL/D` = **千桶/日**（÷1000 得百万桶/日）：`WCRRIUS2` 炼厂原油投入、`WCRFPUS2` 原油产量、`WCRIMUS2` 原油进口、`WCREXUS2` 原油出口（净进口 = `WCRIMUS2 − WCREXUS2`）、`WGFUPUS2` 汽油表观消费、`WDIUPUS2` 馏分油表观消费；
  - 比率类 `%`：`WPULEUS3` 炼厂开工率（百分数，96.9 即 96.9%）。
  - **可用天数 = 库存(MBBL) ÷ 同周截止近 4 周均流量(MBBL/D)**（单位同为千桶与千桶/日才可直接相除得天）。
- **`eia_steo` & `eia_steo_vintage`**（月度 `YYYY-MM`，含预测期）：
  - `PAPR_WORLD`（全球液态产量）、`PATC_WORLD`（全球液态消费）、`COPR_OPEC`（OPEC 原油产量）、`COPS_OPEC`（OPEC 剩余产能）、`PAPR_NONOPEC`（非 OPEC 液态产量），单位均为 `million barrels per day`；`PASC_OECD_T3` 为 OECD 商业石油库存（`million barrels, end-of-period`）；
  - **隐含供需差 = `PAPR_WORLD − PATC_WORLD`**（负=去库·利多，正=累库·利空）；修订考古须取 `eia_steo_vintage` 最近两期**不同月份**的 `snapshot_date` 对比。
- **`oil_balance_snapshot`**（IEA OMR / OPEC MOMR 月报快照，主键 `source, report_month, period`）：各列单位**百万桶/日**，`balance_mmbd = supply − demand`；`NULL` 表示原文未给出，**严禁心算倒推补齐**；三家统计边界不同，只看方向与量级。
- **`jodi_stocks`**（JODI-Oil 世界数据库，主键 `ref_area, energy_product, flow, period`，滞后 1–2 月）：
  - `flow='CLOSTLV'`：原油期末库存，**unit 固定 `KBBL`（千桶，÷1000 得百万桶）**；**绝不含 `CONVBBL`**（密度因子）；**中国与俄罗斯不披露库存水平**；
  - `ref_area='CN'` 且 `flow IN ('INDPROD','TOTIMPSB','REFINOBS')`：**unit 固定 `KBD`（千桶/日，÷1000 得百万桶/日）**，用于现算 **中国隐含原油补库/去库 = `(INDPROD + TOTIMPSB − REFINOBS) / 1000`**（百万桶/日）。
- **`paj_weekly`**（日本石油连盟石連週報，主键 `series_id, week_end`，対象周至周六截止、免费版次周三正午开放）：
  - `CRUDE_STOCK_KL`（原油周末库存，**不含洋上在库**）、`SEMI_STOCK_KL`（半制品+装置原料）、`CRUDE_RUNS_KL`（周间原油处理量）：单位均为 **`KL`（千升）**，换算红线 **`1 kl = 6.2898 桶`**（库存 `× 6.2898e-6` 得百万桶；周处理量 `× 6.2898 / 7e6` 得百万桶/日）；
  - `REFINERY_UTIL_PCT`（常压蒸馏实稼働率，`%`）。
- **`oil_curve_daily`**（新浪外盘期货分月合约日频快照，主键 `product, month, date`）：`product` 为 `brent` / `wti`，`month` 为合约月 `YYYY-MM`，`price` 为美元/桶。计算 `M1−M6` / `M1−M2` 必须按**真实合约月历差（+5 月 / +1 月）**匹配，不可按排序下标硬减；正值=Backwardation（近月升水·现货紧·利多），负值=Contango（近月贴水·过剩·利空）。

## 3. 标准分析步骤
1. 调用 `get_console_snapshot`：直接读取 `summary.energy`（涵盖美国原油可用天数/分位、SPR、净进口、STEO 供需差与 OPEC 剩余产能、三机构对照、JODI 沙特/非美合计/中国隐含补库、PAJ 日本原油库存、布伦特 M1−M6 / M1−M2 / Brent−WTI、BDTI 与霍尔木兹油轮），并检查 `verify_flags` 中 `module IN ('eia','oil_consensus','jodi','paj','oilcurve')` 的告警。
2. 调用 `get_data_catalog` 核实各表最新日期（周报周五、PAJ 周六、STEO 快照日、JODI 月份、期货交易日、海运滞后 8–10 天），回答时分别标明「数据至」日期。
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
- **④ 三机构对照明细：IEA OMR / OPEC MOMR 各取最新一期月报快照**：
```sql
WITH latest AS (
  SELECT source, MAX(report_month) AS rm
  FROM oil_balance_snapshot
  GROUP BY source
)
SELECT o.source,
       o.report_month,
       o.period AS year,
       o.supply_mmbd,
       o.demand_mmbd,
       o.balance_mmbd,
       o.supply_chg_yoy_mmbd,
       o.demand_chg_yoy_mmbd,
       o.rev_balance_mmbd,
       o.key_note,
       o.release_date
FROM oil_balance_snapshot o
JOIN latest l
  ON l.source = o.source AND l.rm = o.report_month
ORDER BY o.period, o.source
```
- **⑤ JODI 非 OECD 主要上报国最新原油库存（百万桶）与中国隐含原油补库（百万桶/日）**：
```sql
WITH latest_stk AS (
  SELECT ref_area, MAX(period) AS p
  FROM jodi_stocks
  WHERE energy_product = 'CRUDEOIL' AND flow = 'CLOSTLV' AND unit = 'KBBL'
    AND ref_area IN ('IN','SA','AE','IQ','JP','KR','NL','US')
  GROUP BY ref_area
),
cn_bal AS (
  SELECT period,
         MAX(CASE WHEN flow = 'INDPROD' THEN value END) / 1000.0 AS prod_mmbd,
         MAX(CASE WHEN flow = 'TOTIMPSB' THEN value END) / 1000.0 AS imp_mmbd,
         MAX(CASE WHEN flow = 'REFINOBS' THEN value END) / 1000.0 AS ref_mmbd
  FROM jodi_stocks
  WHERE ref_area = 'CN' AND energy_product = 'CRUDEOIL' AND unit = 'KBD'
  GROUP BY period
)
SELECT s.ref_area AS area, s.period, ROUND(s.value / 1000.0, 1) AS value_metric, 'MMB_STOCK' AS metric_type
FROM jodi_stocks s
JOIN latest_stk l ON l.ref_area = s.ref_area AND l.p = s.period
WHERE s.energy_product = 'CRUDEOIL' AND s.flow = 'CLOSTLV' AND s.unit = 'KBBL'
UNION ALL
SELECT 'CN' AS area, period, ROUND(prod_mmbd + imp_mmbd - ref_mmbd, 2) AS value_metric, 'CN_IMPLIED_BUILD_MMBD' AS metric_type
FROM cn_bal
WHERE prod_mmbd IS NOT NULL AND imp_mmbd IS NOT NULL AND ref_mmbd IS NOT NULL
ORDER BY metric_type, area, period DESC
LIMIT 20
```
- **⑥ PAJ 日本周度原油库存/炼厂开工（换算桶口径）与最新日布伦特/WTI 期货期限结构**：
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

## 5. 解读红线
- `cross_verify` 中 `module IN ('eia','oil_consensus','jodi','paj','oilcurve')` 出现 `mismatch` 时，说明量级或物理不变式被破坏（如量级错 1000 倍、库欣 ≥ 商业原油、JODI 混入 `CONVBBL`、期货价格越带），**相关数值不得直接引用**；`needs_review`（如周环比 `|>15%|`、三机构方向相反或极差 `>1.5`、期货相邻月跳变）须在结论中如实披露。
- 美国库存只是全球供需的一角：紧平衡结论须交叉验证 STEO 供需差 + OPEC 剩余产能、JODI 非 OECD 库存/中国隐含补库、PAJ 亚洲周度锚与布伦特 M1−M6 期限结构，不可单凭一周库存或单一机构下结论。
- 跨源存在发布时滞（期货当日、运价 1–2 天、EIA/PAJ 周频 4–6 天、海峡/港口 8–10 天、JODI 滞后 1–2 月），归因时必须分别标注各源「数据至」日期。
