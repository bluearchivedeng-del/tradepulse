---
name: src-korea
description: 韩国外贸快源三腿采集技能：关税厅旬报原文、MOTIE 月报原文与 KCS 门户月报（供 tp-extract 与控制台 §八.1）。
---

# src-korea

- **`customs.py`（`tp.koreacustoms`）**：抓取韩国关税厅（KCS）旬/月度快报列表与详情页去脚本原文落 `text_archive(source='korea_flash')`，由 `tp-extract` 提取写 `korea_flash`。
- **`motie.py`（`tp.koreamotie`）**：抓取韩国 MOTIE 月度《수출입동향》去脚本原文落 `text_archive(source='motie')`（`--backfill` 补抓缺档原文），由 `tp-extract` 提取写 `korea_motie`。
- **`kcs.py`（`tp.koreakcs`）**：匿名会话直连韩国关税统计门户（`tradedata.go.kr`），采集月度 HS6、성질별 `lvl=3` 品目与国别分解（→ `korea_kcs_monthly`、`korea_kcs_item`、`korea_kcs_partner`）。
