---
name: src-ukrbonds
description: Markets Insider 乌克兰主权债日频收盘价采集技能（供控制台 §七）。
---

# src-ukrbonds

- **`collector.py`（`tp.ukrbonds`，入口 `run_mi`）**：采集 Markets Insider 乌克兰重组主权债（2029/2034/2035/2036）日频收盘价（`UKRBOND_*D` → `bond_daily`；受限网络需代理）。
