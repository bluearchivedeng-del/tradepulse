---
name: src-twse
description: 台湾证交所（TWSE）公开资讯观测站月营收采集技能（上市/上柜全市场月度营收面板，落库后自动触发 twse_remarks 增量备注语义标注，供 §八.2 折叠侧写与研究 Agent 消费）。
tables: [tw_revenue_monthly, tw_remark_labels]
tags: [台湾, 台股, 月营收, TWSE, MOPS, 上市公司, 上柜, 营收说明, 增量标注]
---

# src-twse

- **`collector.py`（`tp.twse`）**：抓取 `mopsov.twse.com.tw` 旧版静态入口 t21sc03 月营收表 4 页（上市/上柜 × 本国/外国企业 KY，cp950），按『產業別：』分节清洗为 17 列统一面板，整月原子写入 `tw_revenue_monthly`（任一页失败或『查無資料』空页即整月不落库）。法定次月 10 日前申报；增量=最近 6 个月窗口内缺月 + 近 3 个月回刷（迟到申报/修订），`backfill`=自 `config.json` 的 `twse.start` 起全量幂等覆盖；直连可用，无需代理。
- **增量备注语义标注（`twse_remarks`）**：采集落库后（或库内近 6 期存在未标注新备注时），由 LangGraph 编排器触发双容器隔离 `tp-extract/twse_labels.py` 仅对未命中 `tw_remark_labels` 缓存的新 `(code, remark_hash)` 批量标注并硬守门落库。
