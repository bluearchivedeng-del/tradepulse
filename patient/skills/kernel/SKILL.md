---
name: kernel
description: patient 纯标准库公共内核（SQLite 数据层、HTTP 重试、ODS/BIFF8/HTML 解析与 SSE 流式 JSON 客户端）。
---

# kernel

- **`db.py`**：SQLite 现役表 `SCHEMA`、幂等建表迁移（`ensure_schema`）、批量写入（`upsert_many`）与表新鲜度查询（`table_freshness`）。
- **`biffread.py`**：纯标准库 BIFF8（`.xls`）读取器，供 `src-vietnam` 解析月度表。
- **`net.py`**：统一 HTTP 抓取、指数退避重试、代理 opener 缓存与礼貌间隔（`polite_sleep`）。
- **`parse.py`**：ODS 表格解析、数值清洗、HTML 去脚本/去标签（`strip_scripts`/`strip_html`）与年月工具。
- **`llmc.py`**：纯标准库 OpenAI 兼容 JSON 客户端（Bearer 鉴权 + SSE 流式保活），供 `tp-extract` 调用。
