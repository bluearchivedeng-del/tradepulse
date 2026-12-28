---
name: src-eia
description: 美国能源信息署（EIA）Open Data API v2 全球原油供需与库存时钟采集技能（周度石油周报 WPSR 原油/成品油/SPR 库存、炼厂开工与实体流动 + STEO 全球液体燃料供需、OPEC 剩余产能与修订快照，供控制台 §九 与研究 Agent 消费）。
tables: [eia_weekly, eia_steo, eia_steo_vintage]
tags: [能源, 原油, 石油, 库存, 库存时钟, 炼厂, 开工率, 库欣, 柴油, 馏分油, 汽油, SPR, OPEC, 剩余产能, EIA, STEO, WPSR, energy, crude, oil, refinery, distillate, stocks]
---

# src-eia

- **`collector.py`（`tp.eia`）**：经 `X-Api-Key` 请求头调用 EIA Open Data API v2（`api.eia.gov/v2/`），拉取 16 条周度实盘序列（12 条 WPSR 库存/流量/SPR 序列 + 4 条 `petroleum/pri/spt/data/` 周频现货价 `RWTC`/`RBRTE`[$/BBL] 与美湾汽柴油 `EER_EPMRU_PF4_RGC_DPG`/`EER_EPD2DXL0_PF4_RGC_DPG`[$/GAL]，显式透传 `frequency=weekly` 供渲染端现算 3-2-1 裂解价差与现货 5 年分位 → `eia_weekly`）与 6 条 STEO 月度序列（全球液态燃料产量 / 消费、OECD 商业库存、OPEC 原油产量 / 剩余产能、非 OPEC 液态燃料产量 → `eia_steo`），并按双触发（月首基线 + 数值变更）归档不可回补快照 `eia_steo_vintage`（镜像 `src-usda/psd.py`）。
- **节律**：石油周报 WPSR 周五截止、周三 10:30 ET 发布（周四 UTC 晨跑起可见）；STEO 每月 7–13 日 12:00 ET 发布（`config.json` 的 `steo_release_dates`）。增量=最近 16 周 / 36 个月（幂等吸收回溯修订），`backfill` 自 `2016-01-01` / `2021-01` 起全史。
- **采集红线**：① `EIA_API_KEY` 仅走请求头、绝不拼入 URL，错误文本只含 HTTP 状态码与 EIA 错误码；② User-Agent 必须以 `Python-urllib/` 开头——Akamai 边缘只放行已知 HTTP 库前缀 UA 的带有效 Key 请求，自定义 UA（`net.TP_UA`）会被拦为 Access Denied；③ 必须显式 `sort[0][column]=period&sort[0][direction]=asc`（默认排序非时间序）与 `data[]=value`（否则无 `value` 列）；④ 单位口径守卫：周报 `units` / STEO `unit` 与 `config.json` 预期不符即拒写并报错；⑤ 未配置 Key 时打印中性跳过日志返回 0（不触发 skill-runner 静默失败标记）。
