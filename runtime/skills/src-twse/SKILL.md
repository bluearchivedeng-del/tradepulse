---
name: src-twse
description: 台湾证交所（TWSE）公开资讯观测站月营收采集技能（上市/上柜全市场月度营收面板，供营收说明文本挖掘与控制台侧写）。
tables: [tw_revenue_monthly]
tags: [台湾, 台股, 月营收, TWSE, MOPS, 上市公司, 上柜, 营收说明]
---

# src-twse

- **`collector.py`（`tp.twse`）**：抓取 `mopsov.twse.com.tw` 旧版静态入口 t21sc03 月营收表 4 页（上市/上柜 × 本国/外国企业 KY，cp950），按『產業別：』分节清洗为 17 列统一面板，整月原子写入 `tw_revenue_monthly`（任一页失败或『查無資料』空页即整月不落库）。法定次月 10 日前申报；增量=最近 6 个月窗口内缺月 + 近 3 个月回刷（迟到申报/修订），`backfill`=自 `config.json` 的 `twse.start` 起全量幂等覆盖；直连可用，无需代理。
