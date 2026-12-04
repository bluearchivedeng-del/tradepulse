---
name: kernel
description: tradepulse 纯标准库公共内核（db.py 数据层与现役表 SCHEMA、biffread.py BIFF8 读取器、net.py HTTP 重试原语、parse.py ODS/数值/去脚本/年月工具、llmc.py 纯标准库 SSE 流式 OpenAI JSON 客户端）。调整表结构或排查公共解析/采集内核问题时使用。
---

# kernel：纯标准库数据与采集内核

本技能提供全系统公共内核，通过 `tp/` 装载器以 `tp.<name>` 暴露给全部采集器与控制台生成器：

- `db.py`：`connect(init_schema=True)`、`ensure_schema()`、`SCHEMA`（现役业务表 + `cross_verify` / `text_archive` / `llm_extract_log`）、`upsert_many()`、`table_freshness()`。
- `biffread.py`：纯标准库 BIFF8（`.xls`）读取器，供 `src-vietnam` 使用。
- `net.py`：统一 HTTP 重试退避与代理 opener 缓存（无自定义代理时直调 `urllib.request.urlopen`）。
- `parse.py`：ODS 表格解析（支持 `covered-table-cell` 与重复列上限守卫）、数值清洗、`strip_scripts`、`strip_html` 与年月运算。
- `llmc.py`：纯标准库 OpenAI 兼容 JSON 客户端（仅走 Bearer 头，支持 SSE 流式保活与代码块剥离），供 `tp-extract` 使用。

## 表结构变更规范

1. 优先只增不删，新表使用 `CREATE TABLE IF NOT EXISTS`，避免破坏既有库兼容性。
2. 变更 `SCHEMA` 后须在内存库验证建表语句语法与表清单完整性：
   ```bash
   python3 -c "import sqlite3,sys;sys.path.insert(0,'.');from tp import db;c=sqlite3.connect(':memory:');c.executescript(db.SCHEMA);print([r[0] for r in c.execute(\"SELECT name FROM sqlite_master WHERE type='table'\")])"
   ```
3. 新增需监控新鲜度的表时，须同步更新 `table_freshness()` 清单。

## 数据保护约束

- `psd_vintage` 历史快照表与 `data/backup/` 目录不可中断或删除（月度修订轨迹不可回补）。
- `data/trade_pulse.db` 不纳入版本控制，日常备份依赖 `data/backup/` 滚动快照（保留 14 份）。
- 数据结构变更验证仅在 `:memory:` 内存库中进行，禁止直接删除生产库记录。
