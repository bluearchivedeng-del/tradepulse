---
name: tp-verify
description: 跨模块确定性数据守门技能（无网络、无密钥）：表内不变式与跨表对账，刷新控制台徽章与 verify_report.json。
---

# tp-verify

- **`verifier.py`**：离线执行 `korea_flash`（收支/单调/暂确漂移）、`taiwan`（总量↔`tw_item`）、`vietnam`（表内与 E01/E02 双边）、`korea_cross`（KCS L3 / 半导体 44300）、`freight`（BDI 跳变）、`twse`（台股近 6 期月营收 4 分片完整度 ≥1000 家 + `tw_remark_labels` 枚举与跨字段不变式）与 `eia`（周报商业原油/SPR/进口/产量正值与量级带、库欣 < 同周商业原油、炼厂开工率 (0,105%]、STEO 全球与美/俄/OPEC/非OPEC/中/印产需及 OPEC 剩余产能共 10 条量级带、商业原油库存单周环比 |>15%| 跳变 `needs_review`）七项确定性守门，写入 `cross_verify`、`korea_verify` / `tw_verify` 徽章镜像与 `verify_report.json`（保留 `tp-extract` 写入的 `corrected` / `needs_review` 徽章）。
