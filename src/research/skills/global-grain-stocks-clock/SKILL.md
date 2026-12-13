---
name: global-grain-stocks-clock
category: research
description: 全球六大农产品（小麦/玉米/稻米/大豆/食糖/棕榈油）PSD 库存消费比、可用月数时钟与除中国外（World−China）紧平衡研究方法论。
tags: [库存时钟, 库消比, 可用月数, 除中国外, 棕榈油, 食糖, 稻米, 小麦, 玉米, 大豆, 紧平衡, PSD, stocks-clock, palmoil, sugar]
tables: [psd_annual, psd_vintage, circular_issue]
tools: [get_data_catalog, query_db]
---

# 全球粮食库存时钟与除中国外紧平衡研究 SOP

## 1. 适用问题
- 计算 6 大品种（`wheat`, `corn`, `rice`, `soybean`, `sugar`, `palmoil`）的全球、主产出口国及**除中国外（World − China）**期末库存可用月数；
- 识别全球库存水位处于历史低分位且同比继续去库的高风险品种与国家；
- 核对 FAS 官方报告（`circular_issue`：grain / oilseeds / sugar）最新发布日期。

## 2. 核心口径与公式
- **库存可用月数（Months of Supply）**：`12.0 * ending_stocks / domestic_consumption`（部分年度若缺 `domestic_consumption`，按 `total_supply - exports - ending_stocks` 近似）；
- **为什么必须单算「除中国外（Ex-China）」**：中国国储库存占比极高且不参与国际自由流通，只看 `World` 容易掩盖国际可交易库存的真实紧张度，必须扣除 `China` 单独观察；
- **6 品种与属性名**：`commodity` 为 `wheat`/`corn`/`rice`/`soybean`/`sugar`/`palmoil`；`attribute` 含 `production`, `imports`, `exports`, `ending_stocks`, `domestic_consumption`, `total_supply`（展示时务必标明 `unit`）。

## 3. 常用只读 SQL 模板
- **六大品种最新营销年全球与除中国外可用月数估算**：
```sql
WITH piv AS (
  SELECT commodity, country, marketing_year,
         MAX(CASE WHEN attribute = 'ending_stocks' THEN value END) AS stocks,
         MAX(CASE WHEN attribute = 'domestic_consumption' THEN value END) AS cons,
         MAX(CASE WHEN attribute = 'total_supply' THEN value END) AS supply,
         MAX(CASE WHEN attribute = 'exports' THEN value END) AS exp_v
  FROM psd_annual
  WHERE country IN ('World', 'China')
  GROUP BY commodity, country, marketing_year
),
calc AS (
  SELECT commodity, country, marketing_year, stocks,
         COALESCE(cons, supply - exp_v - stocks) AS eff_cons
  FROM piv
)
SELECT w.commodity, w.marketing_year,
       ROUND(12.0 * w.stocks / NULLIF(w.eff_cons, 0), 2) AS world_months,
       ROUND(12.0 * (w.stocks - COALESCE(c.stocks, 0)) / NULLIF(w.eff_cons - COALESCE(c.eff_cons, 0), 0), 2) AS ex_china_months
FROM calc w
LEFT JOIN calc c ON c.commodity = w.commodity AND c.marketing_year = w.marketing_year AND c.country = 'China'
WHERE w.country = 'World'
ORDER BY w.commodity, w.marketing_year DESC
LIMIT 36
```
- **查看 FAS 官方报告（circular_issue）最新挂网日期**：
```sql
SELECT series, MAX(published) AS latest_published, COUNT(*) AS issues_tracked
FROM circular_issue
GROUP BY series
ORDER BY series
```
