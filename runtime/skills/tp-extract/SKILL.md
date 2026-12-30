---
name: tp-extract
description: 通用公告文本语义提取与台股月营收备注增量标注技能：HTML→Markdown 缩减、围栏防注入 LLM 调用、确定性硬守门与全链路审计留痕（orchestrator 主控调用统一 LLM + skill-runner 硬守门落库）；现役公告源含韩国旬报与越南快报。
tables: [text_archive, llm_extract_log, korea_flash, vn_fast_monthly, tw_remark_labels]
tags: [公告提取, 语义提取, 备注标注, tp-extract]
---

# tp-extract

- **`reduce.py`**：HTML→GFM Markdown 缩减器（保留 `colspan`/`rowspan` 与嵌套数据表），按声明式 `ReduceSpec` 裁剪公告核心章节。
- **`engine.py`**：零锚定盲提 Prompt 编译（复用 `src/llm/fencing.py` 围栏消毒防注入）、三道硬守门（单位线索与量级界、逐字引文+词边界原值/正负号锚定、源级业务不变式；引文须为原文连续片段，省略须用 `…`，` | ` 跳列仅限同一原文表行）与规约指纹 `spec_fingerprint`（提示词/规约变更即变化，`needs_review` 据此自动重提一次）；另保留默认关闭的源级扩展能力（`SourceSpec.check_quotes` 与 `TextFieldSpec`）供未来文本源复用。
- **`specs.py`**：公告文本源声明式注册表：`korea_flash` / `vnfast`（字段口径、反例、不变式与落库适配器）。
- **`runner.py`**：`llm_extract_log` 共享审计落库辅助函数、可注入回调的离线测试入口与 `--export-audit` 审计包导出。
- **`twse_labels.py`**：台股月营收备注增量标注模块（`twse_remarks`）：近 6 期去重筛选未命中 `tw_remark_labels` 缓存的新 `(code, remark_hash)`、`<twse_remarks>` 外部文本围栏消毒、按批次调用统一 LLM 并在沙箱侧回查原文与 Schema/跨字段不变式后原子写库（另提供 `--export-pending` / 状态只读核查 CLI）。
