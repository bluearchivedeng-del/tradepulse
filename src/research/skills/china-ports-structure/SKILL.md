---
name: china-ports-structure
category: research
description: 中国 72 港分区域（环渤海/长三角/珠三角/东南/西南）与分船型（集装箱/干散货/油轮/滚装）日度吞吐及静态份额结构研究方法论。
tags: [中国港口, 港口, 环渤海, 长三角, 珠三角, 东南沿海, 西南沿海, 集装箱, 干散货, 滚装, 上海, 宁波, 青岛, 盐田, ports, china-ports]
tables: [v_china_ports_daily, dim_china_ports, ports_daily, ports_meta, chokepoints_daily, freight_daily]
tools: [get_data_catalog, query_db]
---

# 中国 72 港区域与船型结构研究 SOP

## 1. 适用问题
- 比较环渤海（铁矿/煤炭/大豆为主）、长三角（集装箱+江海联运）、珠三角（外贸集装箱）、东南/西南沿海的港口活跃度分化；
- 区分集装箱（外贸制成品）、干散货（铁矿/煤炭/粮食）、滚装船（汽车出口）与油轮挂靠走势；
- 结合 `ports_meta` 的港口静态份额（`share_country_maritime_import` / `export`）与主导货类（`industry_top1`..`3`）判断核心枢纽港异动。

## 2. 口径与注意事项
- **维度归一化表与视图（优先使用）**：
  - `dim_china_ports`：与 `runtime/config.json` 同步的中国 72 个官方监控港维表，含 `portid`、`portname`、`label`（中文标准简称）、`region`（官方区域：`环渤海`/`长三角`/`珠三角`/`东南沿海`/`西南沿海`）、`role`、`grain`。
  - `v_china_ports_daily`：只读分析视图（`ports_daily JOIN dim_china_ports`），已自动过滤至中国 72 港并附带官方 `region` 与 `label`。
  - **严格禁令**：**严禁按 `lat` 纬度手写 `CASE WHEN` 划分区域**（会把青岛/日照/烟台错划进长三角）；**严禁按不完整英文 `portname IN (...)` 筛选港口**（PortWatch 原始名含括号别名如 `Guangzhou (Huangpu)`、`Qingdao Port`，极易静默丢港），请统一使用 `v_china_ports_daily` 的 `region` 或 `dim_china_ports.portid` / `label`。
- **`ports_daily`（全球大表性能红线）**：IMF PortWatch 日频数据（含全球 374 港、百万级行），天然滞后 8–10 天；建有主键 `(date, portid)` 及二级索引 `(portid, date)`、`(country, date)`。**禁止使用 `WITH bounds AS (SELECT MAX(date) d FROM ports_daily) ... FROM ports_daily p, bounds b WHERE p.date > date(b.d, ...)`**（易触发 SQLite 物化全表扫描撞 5s 超时），**必须改用走索引的标量子查询** `WHERE date > (SELECT date(MAX(date), '-30 days') FROM ports_daily)`。
- **`ports_meta`**：静态港口属性表，含 `portid`, `portname`, `country`, `ISO3`, `industry_top1`..`3`, `share_country_maritime_import`, `share_country_maritime_export`（**注意：份额列本身已是 `0–100` 百分数**，如上海 `10.44` 表示 `10.44%`，**严禁再乘 100**；关联中国 72 港请按 `portid` 关联 `dim_china_ports`）。
- **去噪原则**：港口日度数据受台风/锚地排队影响极大，趋势对比务必按 **周（`strftime('%Y-W%W', date)`）** 或 **近 14/30 天均值** 聚合，并注明最新有效日期。

## 3. 常用只读 SQL 模板
- **近 30 天中国五大官方区域（环渤海/长三角/珠三角/东南/西南）挂靠与吞吐汇总**：
```sql
SELECT region,
       COUNT(DISTINCT portid) AS ports_cnt,
       COUNT(DISTINCT date) AS active_days,
       ROUND(SUM(portcalls), 0) AS portcalls_30d,
       ROUND(SUM(portcalls_container), 0) AS box_calls_30d,
       ROUND(SUM(portcalls_dry_bulk), 0) AS bulk_calls_30d,
       ROUND(SUM(import_total), 0) AS imp_30d,
       ROUND(SUM(export_total), 0) AS exp_30d,
       ROUND(SUM(exports_roro), 0) AS exp_roro_30d
FROM v_china_ports_daily
WHERE date > (SELECT date(MAX(date), '-30 days') FROM ports_daily)
GROUP BY region
ORDER BY imp_30d + exp_30d DESC
```
- **近 30 天中国核心港口按进出口吞吐排名（按 `portid` 关联官方区域与静态份额/货类）**：
```sql
SELECT v.portid, v.label, v.portname, v.region,
       COUNT(DISTINCT v.date) AS active_days,
       ROUND(SUM(v.portcalls), 0) AS portcalls_30d,
       ROUND(SUM(v.import_total), 0) AS imp_30d,
       ROUND(SUM(v.export_total), 0) AS exp_30d,
       ROUND(SUM(v.exports_roro), 0) AS exp_roro_30d,
       m.share_country_maritime_import,
       m.share_country_maritime_export,
       m.industry_top1
FROM v_china_ports_daily v
LEFT JOIN ports_meta m ON m.portid = v.portid
WHERE v.date > (SELECT date(MAX(date), '-30 days') FROM ports_daily)
GROUP BY v.portid, v.label, v.portname, v.region,
         m.share_country_maritime_import, m.share_country_maritime_export, m.industry_top1
ORDER BY imp_30d + exp_30d DESC
LIMIT 20
```
- **中国 72 港近 14 天 vs 前 14 天分船型挂靠与吞吐对比（走主键区间索引）**：
```sql
SELECT CASE
         WHEN date > (SELECT date(MAX(date), '-14 days') FROM ports_daily) THEN 'recent_14d'
         ELSE 'prev_14d'
       END AS win,
       COUNT(DISTINCT date) AS days,
       ROUND(SUM(portcalls_container), 0) AS box_calls,
       ROUND(SUM(portcalls_dry_bulk), 0) AS bulk_calls,
       ROUND(SUM(portcalls_tanker), 0) AS tanker_calls,
       ROUND(SUM(portcalls_roro), 0) AS roro_calls,
       ROUND(SUM(imports_dry_bulk), 0) AS imp_dry_bulk,
       ROUND(SUM(exports_roro), 0) AS exp_roro
FROM v_china_ports_daily
WHERE date > (SELECT date(MAX(date), '-28 days') FROM ports_daily)
GROUP BY win
ORDER BY win DESC
```
