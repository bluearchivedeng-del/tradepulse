---
name: kernel
description: trade-pulse SQLite 数据层技能（db.py：数据库连接、13 张现役表 SCHEMA、幂等写入 upsert_many 与表级新鲜度查询 table_freshness）。调整表结构或排查数据层问题时使用。
---

# kernel：SQLite 数据层（`db.py`）

本技能提供全系统唯一的数据访问层，通过 `tp/` 装载器以 `tp.db` 暴露给全部采集器与控制台生成器：

- `connect()`：打开 `data/trade_pulse.db` 并自动初始化建表。
- `SCHEMA`：13 张现役表的建表定义（12 张由 `table_freshness()` 追踪新鲜度 + 静态表 `ports_meta`）。
- `upsert_many()`：基于 `INSERT OR REPLACE` 的幂等批量写入入口。
- `table_freshness()`：统计各现役表的最新记录日期与行数，供 `main.py status` 与新鲜度哨兵调用。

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
