---
name: src-jodi
description: JODI-Oil 世界数据库月度油品库存采集技能（全球 100+ 国含非 OECD 的原油/成品期末库存，免注册直下 annual CSV，供控制台 §九 非 OECD 库存拼图与研究 Agent 消费）。
tables: [jodi_stocks]
tags: [能源, 原油, 库存, 全球库存, 非OECD, 中国, 印度, 中东, 俄罗斯, JODI, energy, crude, stocks, closing stock]
---

# src-jodi

- **`collector.py`（`tp.jodi`）**：直连 `jodidata.org` 年度 primary CSV（当年 `primaryyear{YYYY}.csv`、往年 `{YYYY}.csv`，免注册免 Key），按 config 过滤落 `jodi_stocks`：一是 39 观察国原油期末库存（`CRUDEOIL × CLOSTLV`，只认 `KBBL` 千桶），二是中国隐含平衡流向（`REF_AREA=CN`，`INDPROD`/`TOTIMPSB`/`REFINOBS`，只认 `KBD` 千桶/日，供控制台现算中国隐含原油补库/去库以补齐中国不披露官方库存的盲区）。
- **节律**：月度，各国上报滞后约 1–2 个月且回溯修订频繁；增量在 1–4 月同时覆写 `[上年, 当年]`（吸收上年 11–12 月新报与年终修订，当年初文件尚未上线时 404/空文件优雅跳过），其余月份覆盖当年文件；`backfill` 自 `start_year`（默认 2015）起逐年下载。
- **采集红线**：① **库存只认 `KBBL`、中国隐含流向只认 `KBD`**——`CONVBBL` 是桶/吨密度换算因子不是库存值，其余单位一律跳过；② OBS_VALUE 的 `..`/`-`/`x` 缺失标记不落库；③ 目标年份全部无有效数据时报错拒写（防列名/口径漂移静默吞数据）。
