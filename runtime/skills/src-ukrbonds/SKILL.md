---
name: src-ukrbonds
description: Onvista 公共快照 API 乌克兰主权债日频收盘价采集技能（供控制台 §七）。
tables: [bond_daily]
tags: [乌克兰, 乌债, 主权债, Onvista, bond]
---

# src-ukrbonds

- **`collector.py`（`tp.ukrbonds`，入口 `run_onvista`）**：通过 Onvista 公开 `/snapshot` JSON 接口采集乌克兰 2024 重组主权债（2029/2034/2035/2036，按 ISIN）斯图加特交易所日频收盘价（`UKRBOND_*D` → `bond_daily`，优先 BTP 日终定价，每次覆盖近 2 个交易日；受限网络可选代理）。
