---
name: src-eia
description: 美国能源信息署（EIA）Open Data API v2 全球能源供需与库存时钟采集技能（周度石油/天然气库存、炼厂开工与实体流动 + STEO 全球液体燃料供需与修订快照，供控制台 §九 与研究 Agent 消费）。
tables: [eia_weekly, eia_steo, eia_steo_vintage]
tags: [能源, 原油, 石油, 天然气, 库存, 库存时钟, 炼厂, 开工率, 库欣, 柴油, 馏分油, 汽油, 储气库, EIA, STEO, WPSR, energy, crude, oil, refinery, distillate, natgas, stocks]
---

# src-eia

- **`collector.py`（`tp.eia`）**：经 `X-Api-Key` 请求头调用 EIA Open Data API v2（`api.eia.gov/v2/`），拉取 13 条周度实盘序列（商业原油库存剔 SPR / SPR 战略储备 / 库欣 / 车用汽油 / 馏分油库存、炼厂开工率与原油投入、原油产量 / 进口 / 出口、汽柴油表观消费、Lower 48 地下工作天然气库存 → `eia_weekly`）与 6 条 STEO 月度序列（全球液态燃料产量 / 消费、OECD 商业库存、OPEC 原油产量 / 剩余产能、非 OPEC 液态燃料产量 → `eia_steo`），并按双触发（月首基线 + 数值变更）归档不可回补快照 `eia_steo_vintage`（镜像 `src-usda/psd.py`）。
- **节律**：周报周五截止、石油周三 / 天然气周四 10:30 ET 发布（UTC 次日晨跑起可见）；STEO 每月 7–13 日 12:00 ET 发布（`config.json` 的 `steo_release_dates`）。增量=最近 16 周 / 36 个月（幂等吸收回溯修订），`backfill` 自 `2016-01-01` / `2021-01` 起全史。
- **采集红线**：① `EIA_API_KEY` 仅走请求头、绝不拼入 URL，错误文本只含 HTTP 状态码与 EIA 错误码；② User-Agent 必须以 `Python-urllib/` 开头——Akamai 边缘只放行已知 HTTP 库前缀 UA 的带有效 Key 请求，自定义 UA（`net.TP_UA`）会被拦为 Access Denied；③ 必须显式 `sort[0][column]=period&sort[0][direction]=asc`（默认排序非时间序）与 `data[]=value`（否则无 `value` 列）；④ 单位口径守卫：周报 `units` / STEO `unit` 与 `config.json` 预期不符即拒写并报错；⑤ 未配置 Key 时打印中性跳过日志返回 0（不触发 skill-runner 静默失败标记）。
