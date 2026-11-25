---
name: kernel
description: trade-pulse 数据底件技能(db.py:连接/SCHEMA 建表/upsert/新鲜度)。改表结构、加新表、查 freshness 逻辑、或排查"新建库缺表"时使用。SCHEMA 是 13 张现役表的唯一真相(12 张 freshness 追踪表 + ports_meta);改 SCHEMA 必须内存库 executescript 验证(py_compile 不查字符串)。红线:psd_vintage 与 data/backup/ 勿断勿删。
---

# kernel:数据底件(db.py)

**角色**:全项目唯一的数据层——`db.connect()`(SQLite 连接,落 `data/trade_pulse.db`)、`SCHEMA`(13 张现役表的 CREATE 语句,新建库即建全;原 grain_daily 空壳已随 FRO 退役摘除)、`upsert_many()`(幂等 INSERT OR REPLACE,全部采集器的写入通道)、`table_freshness()`(status/新鲜度清单)、`REPO_ROOT`。
**依赖方**:全部 src-* 采集器 + tp-console 生成器(经 `tp/__init__.py` 装载器以 `tp.db` 名字访问)。

## 改 SCHEMA 的规程(判例固化)

1. 只增不删优先(删列=老库报错);新表加 CREATE TABLE IF NOT EXISTS;
2. **改完必须内存库验证**:`python3 -c "import sqlite3,sys;sys.path.insert(0,'.');from tp import db;c=sqlite3.connect(':memory:');c.executescript(db.SCHEMA);print([r[0] for r in c.execute(\"SELECT name FROM sqlite_master WHERE type='table'\")])"` 核对表清单——py_compile 不查 SCHEMA 字符串(判例:误删建表头成孤儿行,内存库才炸);
3. freshness 清单同步(增表不加=新表永远不上 status);
4. 停采表摘 SCHEMA 时数据留库(历史判例口径)。

## 红线

- `psd_vintage` 与 `data/backup/` 勿断勿删;`freight_daily` 旧东财版已于 2026-11-12 禁源清库,2026-11-22 以新浪源复活(勿再引入东财源);
- 删数据的测试只允许内存库(`:memory:`),生产库数据不删;
- 库文件不进 git(data/ 已 gitignore),唯一备份=data/backup/ 每日快照(14 份轮换)。
