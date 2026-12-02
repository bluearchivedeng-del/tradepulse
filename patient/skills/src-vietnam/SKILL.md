---
name: src-vietnam
description: 越南统计总局（nso.gov.vn）月度 E01-E07 .xls 进出口与品目采集技能（partner_monthly VN / vn_item_monthly）。排查越南月度表断源时使用。
---

# src-vietnam：越南 NSO 月度进出口与品目采集器

- **上游接口**：`https://www.nso.gov.vn`（年度 WordPress 帖内 E01-E07 `.xls` 文件）
- **目标表**：`partner_monthly`（`country='VN'`）、`vn_item_monthly`
- **更新节奏**：月度（月末当天发布当月初步值，次月修订覆盖）
- **配置键**：`vietnam`
- **消费节区**：§九 东亚外贸晴雨表（越南）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py vietnam
python3 skills/tp-collect/scripts/run_one.py vietnam --backfill
```

## 业务约束与不变式

- `.xls`（BIFF8）通过纯标准库 `tp.biffread` 解析，不得引入第三方 Excel 库。
- E 表终值到达后会幂等覆盖 `vnfast` 写入的 `basis='fast'` 补位行。
