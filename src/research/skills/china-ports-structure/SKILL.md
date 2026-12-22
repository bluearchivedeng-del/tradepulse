---
name: china-ports-structure
category: research
description: 中国 72 港分区域（环渤海/长三角/珠三角/东南/西南）与分船型（集装箱/干散货/油轮/滚装）日度吞吐及静态份额结构研究方法论。
tags: [中国港口, 港口, 环渤海, 长三角, 珠三角, 东南沿海, 西南沿海, 集装箱, 干散货, 滚装, 上海, 宁波, 青岛, 盐田, ports, china-ports]
tables: [ports_daily, ports_meta, chokepoints_daily, freight_daily]
tools: [get_data_catalog, query_db]
---

# 中国 72 港区域与船型结构研究 SOP

## 1. 适用问题
- 比较环渤海（铁矿/煤炭/大豆为主）、长三角（集装箱+江海联运）、珠三角（外贸集装箱）、东南/西南沿海的港口活跃度分化；
- 区分集装箱（外贸制成品）、干散货（铁矿/煤炭/粮食）、滚装船（汽车出口）与油轮挂靠走势；
- 结合 `ports_meta` 的港口静态份额（`share_country_maritime_import` / `export`）与主导货类（`industry_top1`..`3`）判断核心枢纽港异动。

## 2. 口径与注意事项
- **`ports_daily`**：IMF PortWatch 日频数据，天然滞后 8–10 天；包含 72 个监控港口的 `portcalls*`（挂靠船次）与 `import_total` / `export_total` / `imports_dry_bulk` / `exports_dry_bulk` / `imports_roro` / `exports_roro`（吨位估算）。
- **`ports_meta`**：静态港口属性表，含 `portid`, `portname`, `country`, `ISO3`, `industry_top1`..`3`, `share_country_maritime_import`, `share_country_maritime_export`（**注意：份额列本身已是 `0–100` 百分数**，如上海 `10.44` 表示 `10.44%`，**严禁再乘 100**；仅看中国大陆港口时用 `country = 'China'`）。
- **去噪原则**：港口日度数据受台风/锚地排队影响极大，趋势对比务必按 **周（`strftime('%Y-W%W', date)`）** 或 **近 14/30 天均值** 聚合，并注明最新有效日期。

## 3. 常用只读 SQL 模板
- **近 30 天中国核心港口按出口/进口吞吐排名（关联静态货类属性）**：
```sql
WITH maxd AS (SELECT MAX(date) AS d FROM ports_daily)
SELECT p.portid, p.portname,
       COUNT(DISTINCT p.date) AS active_days,
       ROUND(SUM(p.portcalls), 0) AS portcalls_30d,
       ROUND(SUM(p.import_total), 0) AS imp_30d,
       ROUND(SUM(p.export_total), 0) AS exp_30d,
       ROUND(SUM(p.exports_roro), 0) AS exp_roro_30d,
       m.industry_top1
FROM ports_daily p
JOIN maxd ON p.date > date(maxd.d, '-30 days')
LEFT JOIN ports_meta m ON m.portid = p.portid
GROUP BY p.portid, p.portname, m.industry_top1
ORDER BY imp_30d + exp_30d DESC
LIMIT 20
```
- **中国港口近 14 天 vs 前 14 天分船型挂靠与吞吐对比**：
```sql
WITH bounds AS (SELECT MAX(date) AS d FROM ports_daily)
SELECT CASE WHEN p.date > date(b.d, '-14 days') THEN 'recent_14d' ELSE 'prev_14d' END AS win,
       COUNT(DISTINCT p.date) AS days,
       ROUND(SUM(p.portcalls_container), 0) AS box_calls,
       ROUND(SUM(p.portcalls_dry_bulk), 0) AS bulk_calls,
       ROUND(SUM(p.portcalls_tanker), 0) AS tanker_calls,
       ROUND(SUM(p.portcalls_roro), 0) AS roro_calls,
       ROUND(SUM(p.imports_dry_bulk), 0) AS imp_dry_bulk,
       ROUND(SUM(p.exports_roro), 0) AS exp_roro
FROM ports_daily p, bounds b
WHERE p.date > date(b.d, '-28 days')
GROUP BY win
ORDER BY win DESC
```
