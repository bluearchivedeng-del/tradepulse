---
name: src-korea
description: 韩国外贸快源双腿采集技能：关税厅旬报原文与 KCS 门户月报明细（供 tp-extract 与控制台 §八.1）。
tables: [korea_flash, korea_verify, korea_kcs_monthly, korea_kcs_item, korea_kcs_partner, text_archive]
tags: [韩国, 旬报, KCS, HS6, 半导体, korea]
---

# src-korea

- **`customs.py`（`tp.koreacustoms`）**：抓取韩国关税厅（KCS）旬/月度快报列表与详情页去脚本原文落 `text_archive(source='korea_flash')`，由 `tp-extract` 提取写 `korea_flash` 并同步镜像徽章至 `korea_verify`。
- **`kcs.py`（`tp.koreakcs`）**：匿名会话直连韩国关税统计门户（`tradedata.go.kr`），采集月度 HS6、성질별 `lvl=3` 品目与国别分解（→ `korea_kcs_monthly`、`korea_kcs_item`、`korea_kcs_partner`）。
