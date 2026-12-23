---
name: src-taiwan
description: 台湾财政部（MOF）月度总量与品目/伙伴级贸易采集技能（供控制台 §八.2）。
tables: [partner_monthly, tw_item, tw_item_partner]
tags: [台湾, MOF, 出口, 品目, taiwan]
---

# src-taiwan

- **`monthly.py`（`tp.taiwan`）**：解析台湾 MOF 枢纽页及 `service.mof.gov.tw` 兜底直链的 Table 2 `.ods`，写入月度总量与对陆/对美读数（→ `partner_monthly` `TW`；受限网络需代理）。
- **`items.py`（`tp.taiwanitem`）**：复用 `src-taiwan` 通道解析 Table 6–9 `.ods`，写入品目级及 `CHN`/`USA` 伙伴分解（→ `tw_item`、`tw_item_partner`）。
