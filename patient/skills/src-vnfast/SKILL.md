---
name: src-vnfast
description: 越南统计总局（nso.gov.vn）越语站月度社会经济报告快报采集技能（vn_fast_monthly / partner_monthly VN 补位）。排查越南快报补位断源时使用。
---

# src-vnfast：越南 NSO 越语站快报采集器

- **上游接口**：`https://www.nso.gov.vn`（越语站《月度社会经济报告》HTML 正文）
- **目标表**：`vn_fast_monthly`、`partner_monthly`（`country='VN'`, `extra.basis='fast'` 补位）
- **更新节奏**：月度（M+6 天）
- **配置键**：`vietnam`
- **消费节区**：§九 东亚外贸晴雨表（越南快报补位）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py vnfast
```

## 业务约束与不变式

- 数据年必须取自 URL 文件夹年（slug 中的 `nam-YYYY` 偶有官方笔误，不得使用）。
- 仅在 E 表终值未到达时以 `extra.basis='fast'` 补位 `partner_monthly`。
