---
name: src-portwatch
description: IMF PortWatch 海峡通行、中国港口日度与 TradeNow 国别月度物量采集技能（供控制台 §一~§四）。
tables: [chokepoints_daily, ports_daily, ports_meta, wto_monthly]
tags: [海峡, 港口, TradeNow, PortWatch, 航运, maritime]
---

# src-portwatch

- **`collector.py`（`tp.portwatch`）**：采集 IMF PortWatch ArcGIS 三个图层（8 大海峡日度通行 → `chokepoints_daily`、中国 72 港日度活动 → `ports_daily`、港口静态属性 → `ports_meta`），支持增量重叠窗与小块分页回填。
- **`tradenow.py`（`tp.tradenow`）**：复用 `tp.portwatch` 通道采集 IMF `Monthly_TradeNow` 13 国 34 条干散货/集装箱月度物量（`TN_` 前缀 → `wto_monthly`）。
