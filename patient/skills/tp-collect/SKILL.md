---
name: tp-collect
description: 数据采集单源复现脚本与 15 个现役采集器速查表（供人工排障与诊断 Agent 运行期读取）。
---

# tp-collect

- **`collectors.md`**：15 个现役采集器的端点、落表、关键约束与 `## 停采档案` 速查表（由诊断 Agent `read_runbook` 运行期读取并与 `src/registry.py` 同步校验）。
- **`scripts/run_one.py`**：单源采集器复现脚本（支持 `--list` / `--proxy` / `--backfill`，跑完自动回显各表新鲜度）。
