---
name: src-usda
description: USDA 粮食供需平衡、出口检验与周度签约全系采集技能（供控制台 §五~§六）。
tables: [psd_annual, psd_vintage, circular_issue, fgis_weekly, esr_weekly]
tags: [USDA, WASDE, PSD, FGIS, ESR, 粮食, 大豆, 玉米, 小麦]
---

# src-usda

- **`psd.py`（`tp.usda`）**：采集 USDA PSD 6 大品种年度供需（→ `psd_annual`）、维护不可回补的修订版本快照（→ `psd_vintage`），并以 `HEAD` 追踪 FAS 官方报告发布日（→ `circular_issue`）。
- **`fgis.py`（`tp.context`）**：采集 USDA FGIS 按年周度出口检验 CSV，经列位与完整周数守卫后落库 `fgis_weekly`。
- **`esr.py`（`tp.exportsales`）**：经 `X-Api-Key` 请求头调用 USDA FAS ESR 周度出口销售 API（中国 `5700` / 未知目的地 `9990` → `esr_weekly`）。
