---
name: tp-verify
description: 跨模块确定性数据守门技能（无网络、无密钥）：表内不变式与跨表对账，刷新控制台徽章与 verify_report.json。
tables: [cross_verify, korea_verify, tw_verify]
tags: [校验, 守门, 对账, tp-verify]
---

# tp-verify

- **`verifier.py`**：离线执行 `korea_flash`（收支/单调/暂确漂移）、`taiwan`（总量↔`tw_item`）、`vietnam`（表内与 E01/E02 双边）、`korea_cross`（KCS L3 / 半导体 44300）、`freight`（BDI 跳变）、`twse`（台股近 6 期月营收 4 分片完整度 ≥1000 家 + `tw_remark_labels` 枚举与跨字段不变式）与 `eia`（STEO 全球、供给阵营[OPEC/非OPEC/沙特/伊朗/美/俄/加/巴/圭]与需求阵营[OECD/非OECD/美/欧/中/印]及 OPEC 剩余产能共 19 条物理量级带）七项确定性守门，写入 `cross_verify`、`korea_verify` / `tw_verify` 徽章镜像与 `verify_report.json`（保留 `tp-extract` 写入的 `corrected` / `needs_review` 徽章）。
