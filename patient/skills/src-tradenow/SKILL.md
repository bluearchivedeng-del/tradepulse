---
name: src-tradenow
description: IMF PortWatch Monthly_TradeNow 国别月度物量采集技能，写入 wto_monthly（TN_ 前缀 34 序列），供控制台 §三 与 §四 消费。当 §三 数据停滞或 TradeNow 端点变更时使用。
---

# src-tradenow：IMF TradeNow 国别月度物量

- **上游接口**：IMF PortWatch `Monthly_TradeNow` FeatureServer（与 `src-portwatch` 同属一个 ArcGIS 组织，通过 `import tp.portwatch` 复用其分页与分块基础设施）。
- **目标表**：`wto_monthly`，写入 `TN_` 前缀的 34 条国别月度进出口干散货/集装箱吨位序列。
- **更新节奏**：月度数据，自然滞后 3–4 周（M 月数据通常于 M+1 月下旬发布）；日常采集执行全量覆盖幂等写入。
- **配置键**：`config.json` 中的 `tradenow`（`iso3` × 指标：`imp_dry`、`exp_dry`、`imp_box`、`exp_box`）。
- **消费节区**：控制台 §三 国别月度物量（国家级贸易量判断基准）及 §四 异常聚焦注册。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py tradenow
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring → 修改 `collector.py` → 复跑确认写入与 `main.py status` 正常 → 必要时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与不变式

- **全量覆盖幂等**：本源为全量覆盖写入（非增量），重跑安全；在无月度上新时日跑仅做幂等刷新。
- **前缀边界**：`wto_monthly` 的新鲜度统计与消费以 `TN_` 前缀序列为准，不可混入非 `TN_` 前缀数据干扰最新月份判断。
- **分位门槛**：新增国别或指标历史样本少于 30 期时，控制台 §三 按约定展示「样本积累中」，不强行输出分位。
