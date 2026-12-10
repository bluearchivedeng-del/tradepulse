---
name: tp-extract
description: 通用公告文本语义提取技能：HTML→Markdown 缩减、零锚定 LLM 盲提、三道硬守门与全链路审计留痕（extractor 容器运行）。
---

# tp-extract

- **`reduce.py`**：HTML→GFM Markdown 缩减器（保留 `colspan`/`rowspan` 与嵌套数据表），按声明式 `ReduceSpec` 裁剪公告核心章节。
- **`engine.py`**：零锚定盲提 Prompt 编译（复用 `src/llm/fencing.py` 围栏消毒防注入）与三道硬守门（单位线索与量级界、逐字引文+词边界原值/正负号锚定、源级业务不变式）。
- **`specs.py`**：公告文本源声明式注册表（`korea_flash` / `vnfast` 字段口径、反例、不变式与落库适配器）。
- **`runner.py`**：按 `content_hash` 增量执行提取、写全链路审计表 `llm_extract_log`；支持 `--keys`、`--include-legacy`、`--retry-review` 与 `--export-audit` 审计包导出。
