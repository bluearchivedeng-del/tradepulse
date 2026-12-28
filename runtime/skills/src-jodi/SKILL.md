---
name: src-jodi
description: JODI-Oil 世界数据库月度油品库存采集技能（全球 100+ 国含非 OECD 的原油/成品期末库存，免注册直下 annual CSV，供控制台 §九 非 OECD 库存拼图与研究 Agent 消费）。
tables: [jodi_stocks]
tags: [能源, 原油, 库存, 全球库存, 非OECD, 中国, 印度, 中东, 俄罗斯, JODI, energy, crude, stocks, closing stock]
---

# src-jodi

- **`collector.py`（`tp.jodi`）**：直连 `jodidata.org` 年度 primary CSV（当年 `primaryyear{YYYY}.csv`、往年 `{YYYY}.csv`，免注册免 Key），按 config 过滤国家/品目/流量后落 `jodi_stocks`。默认 `CRUDEOIL × CLOSTLV`（原油期末库存），覆盖 IN/SA/AE/IQ/JP/KR/NL 等 30 余个上报国——这是美国 EIA 之外唯一覆盖非 OECD 的免费官方全球库存口径;**中国与俄罗斯不披露库存水平**(中国仅报产量/炼厂/进出口,俄罗斯已停报)。
- **节律**：月度，各国上报滞后约 1–2 个月且回溯修订频繁；增量=当年文件全量覆盖写入（幂等吸收修订），`backfill` 自 `start_year`（默认 2015）起逐年下载。
- **采集红线**：① **UNIT_MEASURE 只认 `KBBL`（千桶）**——`CONVBBL` 是桶/吨密度换算因子不是库存值（实测 US 2026-01：KBBL=676,671 / KTONS=91,442 / CONVBBL=7,400=1000×KBBL÷KTONS），其余单位一律跳过；② OBS_VALUE 的 `..`/`-`/`x` 缺失标记不落库；③ 过滤后为空的年文件直接报错拒写（防列名/口径漂移静默吞数据）。
