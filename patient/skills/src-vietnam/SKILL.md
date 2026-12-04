---
name: src-vietnam
description: 越南统计总局(NSO)月度贸易全系采集技能（monthly.py E01/E02/E04-E07 终值表、fast.py 越语站 M+6 快报补位），共享 nso.gov.vn 源站，供控制台 §九.3 消费。
---

# src-vietnam：越南 NSO 月度进出口与品目采集器

- **上游接口**：`https://www.nso.gov.vn`（年度 WordPress 帖内 E01/E02/E04–E07 `.xls` 文件，跳过未消费的 E03）
- **目标表**：`partner_monthly`（`country='VN'`）、`vn_item_monthly`（仅入库控制台 §九 消费的 `WORLD` / `China, PR` / `United States` 三目标）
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
- 年度帖路径优先从 `/en/import-export/` 列表动态发现并回退模板 URL；1–3 月当年新帖未建时 404 静默跳过，4–12 月若上年 12 月在 `partner_monthly` 与 `vn_item_monthly` 均已定稿则增量跳过上年重下。
- E 表终值到达后会幂等覆盖 `vnfast` 写入的 `basis='fast'` 补位行。

---

# src-vnfast：越南 NSO 越语站快报采集器

- **上游接口**：`https://www.nso.gov.vn`（越语站《月度社会经济报告》HTML 正文）
- **目标表**：`vn_fast_monthly`、`partner_monthly`（`country='VN'`, `extra.basis='fast'` 补位）；帖正文同步留档 `text_archive`，source='vnfast'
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
- 站点 `/page/N/` 深层列表页与首页同内容（分页失效），翻页仅覆盖最新约 10 帖窗口；更早的历史帖由 run 的老帖补档腿按 `vn_fast_monthly` 记录 URL 直抓补 `text_archive`（已留档月份零开销跳过）。
- **增量模式与 DB 统一档案**：默认 `run(conn, cfg, backfill=False)` 从 `vn_fast_monthly` 载入历史累计档案作为基准，列表分页遇到已归档页即提前止步，仅抓取缺月与近 2 月；`main.py backfill` 传 `backfill=True` 执行全量回扫。
- 仅在 E 表终值未到达时以 `extra.basis='fast'` 补位 `partner_monthly`。
