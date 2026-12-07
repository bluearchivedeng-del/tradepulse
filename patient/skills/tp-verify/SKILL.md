---
name: tp-verify
description: 跨模块确定性数据守门技能（无网络、无模型密钥、零成本）。检查表内不变式与跨表对账，刷新 cross_verify / korea_verify / tw_verify 控制台徽章并输出 reality_console/verify_report.json；与采集阶段的通用文本语义提取（tp-extract）彻底解耦。
---

# tp-verify：跨模块确定性数据守门

本技能专注采集与提取完成后的**确定性质量守门**（不调用 LLM、不修改业务表，只产生对账结论与告警；公告文本的语义提数已独立收口到 `tp-extract`）：

- `korea_flash`：`balance ≈ exp−imp`（±150M 舍入带）、同月 `P1≤P2≤M` 单调、M 段 `prelim↔final` 漂移 >10%；
- `taiwan`：`partner_monthly ↔ tw_item Total`（±1%，镜像 `tw_verify`）；
- `vietnam`：`vn_fast_monthly` 的 `exp!=imp` 与单月量级带（10~95B）、`vn_fast ↔ E01/E02` 双边终值对账（±3%）；
- `motie`：品目合计占 KCS 月出口覆盖率带；
- `korea_cross`：`flash(M,final) ↔ Σkcs_item lvl3` 比率中位带（±2pp）、`semis ↔ kcs_item 44300`（±5%）；
- `freight`：BDI 日环比 |>15%| 跳变标记。

## 运行方式

```bash
make verify                                                  # verifier 容器执行守门、刷新控制台徽章并更新本地库备份
python3 skills/tp-verify/verifier.py                         # 等价直跑（仅执行守门写表与报告）
python3 skills/tp-verify/verifier.py --modules korea_flash,taiwan  # 限定守门模块
```

## 输出产物

- `cross_verify`（module, item_key 主键）：每条目守门结论——`verified / mismatch / needs_review`。
- `korea_verify` / `tw_verify` 镜像（控制台 §九 徽章：✓ / ✓* / · / ✗）。
- `reality_console/verify_report.json`：counts 与待审告警清单。
