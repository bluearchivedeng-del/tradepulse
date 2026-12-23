---
name: tp-collect
description: 15 个现役采集器速查表与单源手工调试脚本（供手工排查与注册表同步校验）。
tags: [采集器, 注册表, 调试, tp-collect]
---

# tp-collect

- **`collectors.md`**：15 个现役采集器的端点、落表、关键约束与 `## 停采档案` 速查表（与 `src/registry.py` 同步校验）。
- **`scripts/run_one.py`**：单源采集器手工调试脚本（支持 `--list` / `--proxy` / `--backfill`，跑完自动回显各表新鲜度）。
