---
name: src-vietnam
description: 越南统计总局（NSO）月度终值表与越语站 M+6 快报原文采集技能（供 tp-extract 与控制台 §八.3）。
tables: [partner_monthly, vn_item_monthly, vn_fast_monthly, text_archive]
tags: [越南, NSO, 快报, 品目, vietnam]
---

# src-vietnam

- **`monthly.py`（`tp.vietnam`）**：下载 NSO 年度帖 E01/E02/E04–E07 `.xls`（纯标准库 `tp.biffread` 解析），写入月度终值与品目/伙伴分解（→ `partner_monthly` `VN`、`vn_item_monthly`）。
- **`fast.py`（`tp.vnfast`）**：抓取越语站《月度社会经济报告》去脚本原文落 `text_archive(source='vnfast')`（含老帖按库内 URL 自愈补档），由 `tp-extract` 提取写 `vn_fast_monthly` 并补位 `partner_monthly`。
