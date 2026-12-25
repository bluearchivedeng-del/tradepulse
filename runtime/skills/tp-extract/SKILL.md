---
name: tp-extract
description: 通用公告文本语义提取与台股月营收备注增量标注技能：HTML→Markdown 缩减、围栏防注入 LLM 调用、确定性硬守门与全链路审计留痕（orchestrator 主控调用统一 LLM + skill-runner 硬守门落库）；现役公告源含韩国旬报、越南快报与 IEA OMR / OPEC MOMR 月报三机构供需快照。
---

# tp-extract

- **`reduce.py`**：HTML→GFM Markdown 缩减器（保留 `colspan`/`rowspan` 与嵌套数据表），按声明式 `ReduceSpec` 裁剪公告核心章节。
- **`engine.py`**：零锚定盲提 Prompt 编译（复用 `src/llm/fencing.py` 围栏消毒防注入）、三道硬守门（单位线索与量级界、逐字引文+词边界原值/正负号锚定、源级业务不变式；引文须为原文连续片段，省略须用 `…`，` | ` 跳列仅限同一原文表行）与规约指纹 `spec_fingerprint`（提示词/规约变更即变化，`needs_review` 据此自动重提一次）；另有两个默认关闭的可选扩展——`SourceSpec.check_quotes`（数值守门表达不了的源级引文复核，如串年防护、英文方向词与正负号一致，返回的字段拒写并记 `needs_review`）与 `SourceSpec.text_fields`（`TextFieldSpec` 原文摘录型字段：值必须是缩减原文的连续片段且不超长，模型不得自由撰写）。
- **`specs.py`**：公告文本源声明式注册表：`korea_flash` / `vnfast`（字段口径、反例、不变式与落库适配器）与 `iea_omr` / `opec_momr`（IEA《Oil Market Report》/ OPEC《Monthly Oil Market Report》月报 → `oil_balance_snapshot`）。月报源一份留档（`item_key`=报告期号 `YYYY-MM`）按「报告期|目标年份」拆成两个提取条目（2–12 月刊为当年与下一年，1 月刊为上年与当年）；四项数值（供需年均水平 ∈ [50,150]、同比变化量 ∈ [−15,15] 百万桶/日）须原文逐字出现并通过引文锚定，`check_quotes` 再做串年防护（引文须含目标年份或 `this year` / `next year`，1 月刊不接受相对表述）与方向词一致性；`balance = supply − demand` 与修订量由代码现算，证据句由代码从原文定位（含目标年份且命中最多所提数值），`key_note` 为 ≤160 字符的原文连续片段；原文未给出的年份留空，禁止心算或倒推；同一报告相邻两年须满足「水平差 ≈ 同比变化」（容差 0.15）。反例句式取自各机构公开摘要的真实写法，但数值刻意改写——不得把任何一期的答案写进常驻提示词（零锚定）。
- **`runner.py`**：`llm_extract_log` 共享审计落库辅助函数、可注入回调的离线测试入口与 `--export-audit` 审计包导出。
- **`twse_labels.py`**：台股月营收备注增量标注模块（`twse_remarks`）：近 6 期去重筛选未命中 `tw_remark_labels` 缓存的新 `(code, remark_hash)`、`<twse_remarks>` 外部文本围栏消毒、按批次调用统一 LLM 并在沙箱侧回查原文与 Schema/跨字段不变式后原子写库（另提供 `--export-pending` / 状态只读核查 CLI）。
