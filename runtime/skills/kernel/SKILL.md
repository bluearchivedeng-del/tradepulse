---
name: kernel
description: runtime 纯标准库公共内核（SQLite 数据层、HTTP 重试与 ODS/BIFF8/HTML 解析）。
tables: [dim_china_ports, dim_esr_codes, dim_twse_segments, dim_eia_steo, v_china_ports_daily, v_esr_weekly, v_tw_revenue_labeled, v_eia_steo]
tags: [内核, SQLite, 维表, 视图, kernel]
---

# kernel

- **`db.py`**：SQLite 现役表 `SCHEMA`、幂等建表迁移（`ensure_schema`）、批量写入（`upsert_many`）、公告原文归档（`upsert_text_archive`）与表新鲜度单一清单/查询（`FRESHNESS_TABLES` / `table_freshness`）。
- **`biffread.py`**：纯标准库 BIFF8（`.xls`）读取器，供 `src-vietnam` 解析月度表。
- **`net.py`**：统一 HTTP 抓取、指数退避重试、代理 opener 缓存与礼貌间隔（`polite_sleep`）。
- **`parse.py`**：ODS 表格解析、数值清洗、HTML 去脚本/去标签（`strip_scripts`/`strip_html`）与年月工具。
