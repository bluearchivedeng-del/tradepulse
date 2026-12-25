---
name: tp-verify
description: 跨模块确定性数据守门技能（无网络、无密钥）：表内不变式与跨表对账，刷新控制台徽章与 verify_report.json。
---

# tp-verify

- **`verifier.py`**：离线执行 `korea_flash`（收支/单调/暂确漂移）、`taiwan`（总量↔`tw_item`）、`vietnam`（表内与 E01/E02 双边）、`korea_cross`（KCS L3 / 半导体 44300）、`freight`（BDI 跳变）`twse`（台股近 6 期月营收 4 分片完整度 ≥1000 家 + `tw_remark_labels` 枚举与跨字段不变式）与 `eia`（周报库存/产量正值与量级带、库欣 < 同周商业原油、炼厂开工率 (0,105%]、STEO 全球产需 [50,150] 百万桶/日、商业原油库存单周环比 |>15%| 跳变 `needs_review`）与 `oil_consensus`（IEA OMR / OPEC MOMR 月报快照最新一期：供需 [50,150] 与同比 [−15,15] 量级带、`balance = supply − demand`、证据句与摘要句须在留档原文命中；同一报告期三机构隐含平衡——EIA 取 STEO 当年 12 个月齐全的年均——方向相反或极差 > 1.5 百万桶/日记 `needs_review`，属口径差异留痕而非故障）八项确定性守门，写入 `cross_verify`、`korea_verify` / `tw_verify` 徽章镜像与 `verify_report.json`（保留 `tp-extract` 写入的 `corrected` / `needs_review` 徽章）。
