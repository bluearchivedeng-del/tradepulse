---
name: maritime-chokepoints
category: research
description: 全球关键海峡通行量、中国 72 港日度吞吐、五大航贸运价指数（BDI/BCI/BSI/BDTI/BCTI）与 IMF TradeNow 月度物量联动研究方法论。
tags: [海运, 航运, 海峡, 红海, 霍尔木兹, 苏伊士, 巴拿马, 马六甲, 港口, 中国港口, 运价, BDI, BDTI, BCI, BSI, BCTI, TradeNow, maritime, chokepoint, freight]
tables: [chokepoints_daily, v_china_ports_daily, dim_china_ports, ports_daily, ports_meta, freight_daily, wto_monthly, cross_verify, news_event]
tools: [get_console_snapshot, get_data_catalog, query_db, search_texts]
---

# 海运咽喉、中国港口与运价联动研究 SOP

## 1. 适用问题
- 评估 8 大战略海峡（苏伊士、曼德海峡/红海、霍尔木兹、巴拿马、马六甲、博斯普鲁斯等）通行船次与运力异常；
- 追踪中国 72 个港口（按集装箱、干散货、油轮、滚装）的挂靠与进出口吞吐变化；
- 联动验证物理海运通行量（PortWatch）与金融/现货运价（BDI/BCI/BSI/BDTI/BCTI）及宏观物量（IMF TradeNow）是否共振或背离。

## 2. 口径与滞后提醒
- **`chokepoints_daily` / `ports_daily`**：IMF PortWatch 日频数据，**天然存在约 8–10 天滞后**；日度数据噪声大，分析趋势务必用 **7 日滚动均值** 或 **近 14/30 天均值 vs 历史同期/前 30 天**，避免拿单日波动下结论。
- **`freight_daily`**：日频实时运价（滞后 1–2 天），`index_id` 包含干散货（`BDI`/`BCI`/`BSI`）与油轮（`BDTI` 原油 / `BCTI` 成品油）；`cross_verify` 会标记 `BDI` 单日跳变 `|>15%|`。
- **`wto_monthly`**：`series_id LIKE 'TN_%'` 为 IMF TradeNow 国别月度物量，天然滞后 3–4 周。
- **跨源对齐注意**：`freight_daily` 比 `chokepoints_daily` 领先约一周，做因果归因时必须分别注明两者的最新有效日期。

## 3. 标准分析步骤
1. 先调用 `get_console_snapshot` 获取控制台已算好的 `chokepoints` / `tradenow` 极端异常清单与近期异动，锁定重点海峡/国家。
2. 调用 `get_data_catalog(tables=["chokepoints_daily", "v_china_ports_daily", "freight_daily"])` 核实各表/视图最新有效日期、列结构与前几行真实样例。
3. 使用 `query_db` 计算关键海峡近 14 天 vs 前 14 天（或近 30 天 vs 去年同期）分船型变化，叠加同期 `freight_daily` 与中国港口挂靠/吞吐趋势。
4. 如发现显著骤降或运价跳变，调用 `search_texts(source="news")` 核对是否存在地缘冲突或政策冲击。

## 4. 常用只读 SQL 模板
- **各海峡最近 14 天日均通行与运力 vs 前 14 天对比**：
```sql
WITH bounds AS (SELECT MAX(date) AS max_d FROM chokepoints_daily),
win AS (
  SELECT c.portname,
         CASE WHEN c.date > date(b.max_d, '-14 days') THEN 'recent_14d' ELSE 'prev_14d' END AS period,
         AVG(c.n_total) AS avg_ships,
         AVG(c.n_container) AS avg_cont,
         AVG(c.n_tanker) AS avg_tanker,
         AVG(c.n_dry_bulk) AS avg_bulk,
         AVG(c.capacity) AS avg_cap
  FROM chokepoints_daily c, bounds b
  WHERE c.date > date(b.max_d, '-28 days')
  GROUP BY c.portname, period
)
SELECT * FROM win ORDER BY portname, period DESC
```
- **五大航贸运价近 30 个交易日走势**：
```sql
SELECT index_id, date, value
FROM freight_daily
WHERE date >= date((SELECT MAX(date) FROM freight_daily), '-45 days')
ORDER BY index_id, date DESC
LIMIT 150
```
- **中国 72 港按周汇总挂靠与干散货/进出口吞吐（走索引标量子查询 + 归一化视图）**：
```sql
SELECT strftime('%Y-W%W', date) AS iso_week,
       COUNT(DISTINCT date) AS days,
       ROUND(SUM(portcalls), 0) AS portcalls,
       ROUND(SUM(import_total), 0) AS imp_total,
       ROUND(SUM(export_total), 0) AS exp_total,
       ROUND(SUM(imports_dry_bulk), 0) AS imp_dry_bulk
FROM v_china_ports_daily
WHERE date >= (SELECT date(MAX(date), '-90 days') FROM ports_daily)
GROUP BY iso_week
ORDER BY iso_week DESC
```
