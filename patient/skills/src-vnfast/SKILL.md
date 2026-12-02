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
python3 skills/tp-collect/scripts/run_one.py vnfast --backfill
```

## 业务约束与不变式

- 数据年基于 URL 文件夹年月（`/YYYY/MM/`）与月份号推导（`_infer_year`）：1–2 月发布的 12 月/四季度报告（`quy-iv`）自动回退至 `folder_year - 1`，避免跨年归错年，同时避免 slug 中偶发的 `nam-YYYY` 官方笔误。
- **增量模式与 DB 统一档案**：默认 `run(conn, cfg, backfill=False)` 从 `vn_fast_monthly` 载入历史累计档案作为基准，列表分页遇到已归档页即提前止步，仅抓取缺月与近 2 月；`main.py backfill` 传 `backfill=True` 执行全量回扫。
- 仅在 E 表终值未到达时以 `extra.basis='fast'` 补位 `partner_monthly`。
