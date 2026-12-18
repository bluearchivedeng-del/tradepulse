# tw/ — 已并入 tradepulse（2026-12-18）

本工具包已整体并入主仓，**本目录仅存迁移源数据**：

- 并入过程与 debug 指南：[docs/TW_MERGE_20261218.md](../docs/TW_MERGE_20261218.md)
- 采集器：`runtime/skills/src-twse/`（`tp.twse`，第 15 个采集器）
- 控制台：`runtime/skills/tp-console/sections/eastasia/twrevenue.py`（§八.2 台湾板块折叠块）
- 标注规范：`docs/TW_REMARK_LABELING_SPEC.md`
- 数据：已迁入生产库 `runtime/data/trade_pulse.db` 并随 `db-*.gz` 走 GitHub Release

## 保留物

`data/trade_pulse.db`（44MB，已被 .gitignore 忽略）——迁移源存档。生产库异常时可按
留档第三节重放 ATTACH 迁移；确认 Release 快照可靠后可删除本目录。
