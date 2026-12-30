---
name: grain-wasde-chain
category: research
description: 全球粮食供需平衡（WASDE/PSD 版本修订快照）与美国对华周度签约（ESR 洗船）、装船检验（FGIS）三表联动研究方法论。
tags: [粮食, 大豆, 玉米, 小麦, 大米, 食糖, WASDE, USDA, PSD, 修订, ESR, 签约, 洗船, FGIS, 装船, grain, soybean, corn, wheat]
tables: [psd_annual, psd_vintage, circular_issue, v_esr_weekly, esr_weekly, dim_esr_codes, fgis_weekly, news_event]
tools: [get_data_catalog, query_db, search_texts]
---

# 全球粮食供需与对华采购链研究 SOP

## 1. 适用问题
- 追踪 USDA WASDE 逐月预期修正轨迹（如中国大豆进口、巴西/阿根廷产量、全球期末库存如何逐期上调/下调）；
- 核查美国对华（`country_code=5700`）及未知目的地（`country_code=9990`）周度净签约、洗船（`net_sales < 0`）、在手未装与实际装船进度；
- 交叉印证“纸面预期（PSD）→ 商业签约（ESR）→ 物理装船（FGIS）→ 出口政策事件（news_event）”。

## 2. 关键表口径与注意事项
- **`psd_annual`**：最新一期全球/国别年度供需平衡（按 `commodity`, `attribute`, `country`, `marketing_year`），核心 `attribute` 含 `production`, `imports`, `exports`, `ending_stocks`, `domestic_consumption`, `total_supply`；**务必展示 `unit` 列**。
- **`psd_vintage`（独家不可回补快照）**：按 `snapshot_date` 留存历史各期 WASDE 读数，可直接对比相邻快照之间的修订差值（Δ）。注意 WASDE 每月美东 10–12 日发布、UTC 次日入库。
- **`esr_weekly` / `v_esr_weekly` / `dim_esr_codes`**：每周四发布上周四截止数据（单位：公吨 MT）；**品种码：`801=SOYBEANS`（大豆）、`401=CORN`（玉米）、`701=SORGHUM`（高粱，注意不是小麦！）**；**国别码：`5700=CHINA`（中国）、`9990=UNKNOWN`（未知目的地，常作为对华采购前瞻/隐蔽通道）**。推荐直接查询已归一化的只读视图 `v_esr_weekly`（自带 `commodity_name` 与 `country_name`）或关联 `dim_esr_codes`，严禁凭记忆猜测整数码值；`net_sales < 0` 代表取消订单（洗船）；`outstanding` 为已签约未装船余额。
- **`fgis_weekly`**：每周一发布上周四截止的实际出口检验装船量（单位：`tons` 公吨），按 `grain` 与 `destination` 分组。

## 3. 标准分析步骤
1. 调用 `get_data_catalog(tables=["psd_vintage", "esr_weekly", "fgis_weekly"])` 核实三表最新日期与可用字段。
2. 查 `psd_vintage` 对比近 2–4 个 `snapshot_date` 的目标品种/国别/营销年（如 `2025/26`、`2026/27`）修订方向与幅度。
3. 查 `esr_weekly`（同时看 `5700` 与 `9990`）与 `fgis_weekly` 检验高频实盘节奏是否印证供需预期，重点标记 `net_sales < 0` 的洗船周。
4. 如有异常或大米/棕榈油/小麦出口禁令疑问，补调 `search_texts(source="news", query=品种)` 查政策事件。

## 4. 常用只读 SQL 模板
- **查看 `psd_vintage` 最近各期修订轨迹（示例：大豆）**：
```sql
SELECT snapshot_date, country, marketing_year, attribute, value, unit
FROM psd_vintage
WHERE lower(commodity) LIKE '%soybean%'
  AND country IN ('World', 'China', 'Brazil', 'United States')
  AND attribute IN ('production', 'imports', 'exports', 'ending_stocks')
ORDER BY marketing_year DESC, country, attribute, snapshot_date DESC
LIMIT 80
```
- **美国对华及未知目的地周度签约与洗船追踪（ESR 归一化视图 `v_esr_weekly`）**：
```sql
SELECT week_end, commodity_code, commodity_name, country_code, country_name,
       market_year, gross_new, net_sales, weekly_exports, outstanding, accum_exports
FROM v_esr_weekly
WHERE country_code IN (5700, 9990)
ORDER BY week_end DESC, commodity_code, country_code
LIMIT 40
```
- **FGIS 周度实际装船检验（按目的地与谷物）**：
```sql
SELECT week_end, grain, destination, ROUND(SUM(tons), 1) AS total_tons
FROM fgis_weekly
WHERE upper(destination) LIKE '%CHINA%'
GROUP BY week_end, grain, destination
ORDER BY week_end DESC, total_tons DESC
LIMIT 40
```
