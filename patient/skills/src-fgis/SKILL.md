---
name: src-fgis
description: USDA FGIS 周度出口检验采集技能（CY{年}.csv），写入 fgis_weekly，供控制台 §五 检验腿消费。装载名为 context。当 §五 检验数据停滞、FGIS 采集失败或 CSV 列结构变化时使用。
---

# src-fgis：USDA FGIS 出口检验（周度）

- **上游接口**：`https://fgisonline.ams.usda.gov/ExportGrainReport/CY{年}.csv`（免 Key 直连；按日历年提供全量 CSV，当年文件每周滚动追加，历史周可能回头修订）。
- **目标表**：`fgis_weekly`（主键 `week_end + grain + destination`，采集时将磅换算为公吨）。
- **更新节奏**：周度（周四截止），次周一覆盖更新，自然滞后约 4 天（哨兵容忍窗 14 天，覆盖周度周期与联邦假期顺延）；拉取策略为当年必拉、1–3 月连带拉取上一年、更早历史年仅在库中缺失时回补。
- **配置键**：`config.json` 中的 `fgis_start_year`。
- **装载名**：`context`。
- **消费节区**：控制台 §五（L1 检验腿、L2 十二周对齐表、传导诊断）及 §八 数据源状态表。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py context
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring → 修改 `collector.py` → 复跑确认周数与 `main.py status` 恢复 → 必要时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与不变式

- **表头列位守卫**：CSV 第 0、8、14 列必须分别为 `Thursday`、`Grain`、`Destination`，列位变化时必须拒绝入库，防止错列静默写入。
- **完整周数守卫**：历史年份少于 45 周或当年少于“已过周数 − 4”时拒绝入库，防止上游截断传输污染统计分位。
- **网络抖动重试**：上游偶发连接超时或 `IncompleteRead` 传输截断，内置退避重试；单次失败优先复现确认而非直接判定断源。
- **真实停买语义**：特定目的地与品种的最新检验周停滞可能是真实贸易停买，而非数据缺口。
