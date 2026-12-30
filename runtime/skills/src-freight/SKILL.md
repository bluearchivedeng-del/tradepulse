---
name: src-freight
description: 新浪财经宏观库航贸运价五指数日度采集技能（供控制台 §一）。
tables: [freight_daily]
tags: [运价, BDI, BDTI, BCTI, BCI, BSI, freight]
---

# src-freight

- **`collector.py`（`tp.freight`）**：直连新浪财经宏观库（`vMacExcle.php`，GBK CSV）全量幂等采集波罗的海五大运价指数（`BDTI`、`BCTI`、`BCI`、`BSI`、`BDI` → `freight_daily`）。
