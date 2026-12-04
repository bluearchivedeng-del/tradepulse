---
name: tp-verify
description: 跨模块数据复核技能（确定性守门 + LLM 复核）。采集后运行：表内不变式与跨表对账零成本先行，文本腿（韩 KCS 旬/月报、韩 MOTIE 月报、越 NSO 月报帖）的公告原文与库内值渲染为 markdown 交 OpenAI 兼容接口逐字段复核，修正仅在确定性界内自动落库并留痕（cross_verify / korea_verify / tw_verify 与 reality_console/verify_report.json）。
---

# tp-verify：跨模块数据复核（守门 + LLM）

本技能将数据真实性验证从「外部媒体标题核对」改为「原文复核 + 确定性不变式」：
正则从公告文本提数的归因错误（如把 연간/누계 年累计当月度值、环比误当同比、
品目数值错位）只有回看原文才能定位，而水位值对错用表内/跨表不变式即可判定。

## 两道闸（修正只在确定性界内落库）

1. **确定性守门**（无网络、无 key、必跑）：
   - `korea_flash`：`balance ≈ exp−imp`（억 舍入带 ±150M，修正推导值即此差）、
     同月 `P1≤P2≤M` 单调、M 段 prelim↔final 漂移 >10% 标记；
   - 跨表对账：TW `partner_monthly ↔ tw_item Total`（±1%）、`vn_fast ↔ E01 终值`
     （±3%，信息级）、`flash(M,final) ↔ Σkcs_item lvl3` 比率对历史中位 ±2pp、
     `semis ↔ kcs_item 44300`（±5%）、BDI 日环比 |>15%| 跳变标记。
2. **LLM 复核**（仅文本腿，需 `TPA_LLM_API_KEY`）：korea_flash.content 列与
   motie/vnfast 的 `text_archive` 留档渲染为 markdown → 逐字段
   `agree / corrected / unclear`。**corrected 只在两种情况下落库**：
   值等于某不变式推导值，或数字可在留档原文中定位；否则记 `needs_review`。
   无 key 时降级为纯守门，退出码 0，不阻塞采集产出。

## 运行方式

```bash
make verify                                                  # 日常档(compose verifier 容器,修正后重生成控制台)
python3 skills/tp-verify/verifier.py                         # 等价直跑(默认 daily)
python3 skills/tp-verify/verifier.py --mode det-only         # 纯守门,零 token
python3 skills/tp-verify/verifier.py --mode backfill --sample 40   # 回填放大抽样
python3 skills/tp-verify/verifier.py --modules korea_flash,taiwan  # 限定守门模块
```

环境变量（由 compose.yaml `verifier` 服务从 `.env` 的 `DEEPSEEK_API_KEY` /
`TPA_BASE_URL` / `TPA_MODEL` 映射）：`TPA_LLM_API_KEY` / `TPA_LLM_BASE_URL` /
`TPA_LLM_MODEL`。密钥仅经 Authorization 头传递，绝不进 URL、日志或留档。

## 输出产物

- `cross_verify`（module, item_key 主键）：每条目最终 verdict——
  `verified / corrected / mismatch / needs_review`；修正项 evidence 记
  「原值 → 修正值 ← 原文引文」。
- `korea_verify` / `tw_verify` 镜像（控制台 §九 徽章：✓ / ✓* / · / ✗）。
- `reality_console/verify_report.json`：counts、corrections 明细与待审清单。

## 判例背景

- 2026-12 数据审计：korea_flash 的 2018-2021 四行 12 月 balance 把全年顺差
  （연간 무역수지 N억 흑자）存成当月顺差——`exp−imp` 不变式即可拦截并给出
  正确值；同年 12 月收官公报年累计句前置，采集器已加 `_monthly_search`
  年累计语境防护（src-korea/customs.py），本技能为第二道保险。
