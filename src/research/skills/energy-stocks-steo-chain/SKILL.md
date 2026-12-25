---
name: energy-stocks-steo-chain
category: research
description: 美国 EIA 能源周度库存（商业原油/库欣/汽油/馏分油/天然气）、可用天数、炼厂开工与 STEO 全球液态燃料供需平衡及其月度修订联动，以及 EIA / IEA OMR / OPEC MOMR 三机构全球供需平衡对照研究方法论。
tags: [能源, 原油, 石油, 天然气, 库存, 可用天数, 炼厂, 开工率, 库欣, 柴油, 馏分油, 汽油, 供需, 供需差, 修订, EIA, STEO, WPSR, IEA, OPEC, OMR, MOMR, 月报, 三机构, 分歧度, consensus, energy, stocks, crude, oil, natural gas, refinery, cushing, distillate, gasoline]
tables: [eia_weekly, eia_steo, eia_steo_vintage, oil_balance_snapshot, chokepoints_daily, freight_daily, cross_verify]
tools: [get_console_snapshot, get_data_catalog, query_db, search_texts]
---

# 能源库存时钟 × STEO 供需平衡 × 三机构月报对照 × 油轮实体流动联动研究 SOP

## 1. 适用问题
- 判断美国商业原油（剔 SPR）、库欣（WTI 交割地）、汽油、馏分油（柴油）与天然气储库处于 5 年同周的紧平衡还是宽松区；
- 用「可用天数 = 库存 ÷ 近 4 周均流量」评估真实缓冲厚度（比库存绝对值更可比、更抗季节性）；
- 跟踪炼厂开工率、原油产量/出口与成品油表观消费的 4 周均同比，识别「炼厂抢货」与「出口放大」对油轮吨海里的传导；
- 对比 EIA STEO 最近两期快照的全球产量/消费修订，判断全球隐含供需差在收紧还是转松；
- 把 EIA STEO 与 IEA《Oil Market Report》、OPEC《Monthly Oil Market Report》的全球供需隐含平衡并排，判断三机构方向是否一致、分歧度是否扩大。

## 2. 表结构与单位红线（严防量级错 1000 倍）
- **`eia_weekly`**（周度，主键 `series_id, week_end`）：`week_end` 为**周五**数据截止日；`value` 为字符串转数值的观测值，**单位看 `unit` 列**：
  - 库存类 `MBBL` = **千桶**（÷1e5 得亿桶）：`WCESTUS1` 商业原油（剔 SPR）、`W_EPC0_SAX_YCUOK_MBBL` 库欣、`WGTSTUS1` 汽油、`WDISTUS1` 馏分油；
  - 天然气 `BCF`（十亿立方英尺）：`NW2_EPG0_SWO_R48_BCF` Lower 48 地下工作库存；
  - 流量类 `MBBL/D` = **千桶/日**（÷1000 得百万桶/日）：`WCRRIUS2` 炼厂原油投入、`WCRFPUS2` 原油产量、`WCREXUS2` 原油出口、`WGFUPUS2` 汽油表观消费、`WDIUPUS2` 馏分油表观消费；
  - 比率类 `%`：`WPULEUS3` 炼厂开工率（百分数，96.9 即 96.9%）。
  - **可用天数 = 库存(MBBL) ÷ 同周截止的近 4 周均流量(MBBL/D)**：原油用 `WCESTUS1 ÷ WCRRIUS2`，汽油 `WGTSTUS1 ÷ WGFUPUS2`，馏分油 `WDISTUS1 ÷ WDIUPUS2`；单位同为「千桶」与「千桶/日」才可直接相除得「天」。
- **`eia_steo`**：最新一期 STEO 镜像，`period` 为 `YYYY-MM`（含预测期），`unit` 为 `million barrels per day`（产量/消费）或 `million barrels, end-of-period`（OECD 商业库存 `PASC_OECD_T3`）；`PAPR_WORLD` 全球液态燃料产量、`PATC_WORLD` 全球液态燃料消费，**隐含供需差 = 产量 − 消费**（负=去库·利多，正=累库·利空）。
- **`eia_steo_vintage`**：每期 STEO 发布后首个采集日落一份当日全量快照（`snapshot_date`），同月重跑不新增快照（幂等）；修订考古须取「最近两期**不同月份**」的快照对比。
- **发布滞后**：周报数据周五截止，石油周三 10:30 ET、天然气周四 10:30 ET 发布，UTC 次日晨跑起可见；STEO 每月 6–13 日 12:00 ET 发布（日历见 `config.json` 的 `steo_release_dates`），发布次日可见。
- **`oil_balance_snapshot`**（IEA OMR / OPEC MOMR 月报快照，主键 `source, report_month, period`）：`source` 为 `iea_omr` / `opec_momr`；`report_month` 为报告期号（=发布月 `YYYY-MM`）；`period` 为日历年 `YYYY`（一份报告给出当年与下一年，1 月刊为上年与当年）。各列单位均为**百万桶/日**：`supply_mmbd` / `demand_mmbd` 为年均水平，`balance_mmbd = supply − demand`（负=去库·利多，正=累库·利空，由代码现算），`supply_chg_yoy_mmbd` / `demand_chg_yoy_mmbd` 为同比变化量，`rev_balance_mmbd` 为本期平衡较上一期报告同年的修订。数值与同比均为月报原文**逐字出现**的数字（经 tp-extract 引文/量级/串年守门）；`NULL` 表示**原文未给出**（常见于「当年」只有同比、没有水平），**不得用代码或心算倒推补齐**。`key_note` / `evidence_quote` 为原文连续片段，可作引用出处。三家口径不同（EIA 为「全球液态燃料」，IEA/OPEC 为「世界石油」），只看方向与量级。

## 3. 标准分析步骤
1. 调用 `get_console_snapshot`：直接取 `summary.energy`（`crude_ex_spr_days`、`crude_pct_5y` / `distillate_pct_5y` / `natgas_pct_5y`、`refinery_util_pct`、`steo_global_balance_mmbd` 等现算指标），并检查 `verify_flags` 是否有 `module='eia'` 的量级带/跳变告警——**命中告警时引用相关数值必须如实披露**。
   涉及三机构对照时再取 `summary.energy.consensus_balance_mmbd`（按年给出 `eia` / `iea_omr` / `opec_momr` 各自平衡、`n_sources`、`mean` 与 `range`；均值/极差仅在 ≥2 家有平衡值时出数），并检查 `verify_flags` 中 `module='oil_consensus'` 的记录。
2. 调用 `get_data_catalog` 核实 `eia_weekly` 最新 `week_end` 与 `eia_steo_vintage` 最新 `snapshot_date`，回答中标注「数据至」日期；月报类须同时标注 `report_month`（IEA/OPEC 月报各取最新一期，发布约在每月 10–15 日）。
3. 用下方模板 ① 读库存周环比与近 4 周均变化；用模板 ② 做 STEO 修订考古；涉及油轮运价/海峡通行时用模板 ③ 对齐周度能源与日度海运（各源有效日期不同，须分别注明）；需要三机构对照明细时用模板 ④。
4. 出现极端分位（≤15% 或 ≥80%）或供需差大幅修订时，调用 `search_texts(source="news")` 核对 OPEC+ 减产、战略储备释放、飓风检修等地缘/政策背景。

## 4. 常用只读 SQL 模板
- **① 最新一周全部序列：周环比、近 4 周均 vs 前 4 周均（去库为负/累库为正；含炼厂开工率）**：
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
- **② STEO 修订考古：最近两期不同月份快照的年度产量/消费/隐含供需差修订**（仅一份快照时返回 0 行，表示修订考古待命）：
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
- **③ 能源周报 × 海峡油轮通行 × 油轮运价对齐**（周截止日 ±7 天窗口内取日度均值；周度与日度源有效日期不同，NULL 表示该周无对齐数据）：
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
- **④ 三机构对照明细：IEA OMR / OPEC MOMR 各取最新一期月报快照**（`NULL` = 月报原文未给出，不得倒推；EIA 一侧的年度隐含平衡取 `summary.energy.consensus_balance_mmbd`，它由 STEO 当年 12 个月齐全的月度均值现算；某源整列为空表示该机构本期月报尚未留档）：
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

## 5. 解读红线
- `cross_verify` 中 `module='eia'` 的 `stocks|latest` / `refinery|latest` / `steo|*` 为 `mismatch` 时，说明量级或物理不变式被破坏（如量级错 1000 倍、库欣 ≥ 商业原油），**相关数值不得直接引用**；`crude_jump|*` 为 `needs_review` 表示单周环比 |>15%|，须核对是否缺周错位或上游修订。
- `cross_verify` 中 `module='oil_consensus'`：`iea_omr|*` / `opec_momr|*` 为 `mismatch` 表示月报快照越出量级带、平衡恒等式被破坏或证据句未命中原文，**该期数值不得引用**；`consensus|<年>` 为 `needs_review` 表示三机构隐含平衡方向相反或极差 > 1.5 百万桶/日——这是口径差异留痕而非故障，引用时必须并列三家数值并说明各自口径，不得只挑一家下结论。
- 美国库存只是全球供需的一角：紧平衡结论须同时参考 STEO 隐含供需差方向与 OECD 商业库存趋势，不可单凭一周库存下降下结论。
- 周报与海运/运价源存在 1–2 周发布差，做传导归因时必须分别标注各源「数据至」日期，不得把同期相关表述为因果。
