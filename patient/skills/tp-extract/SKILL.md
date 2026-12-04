---
name: tp-extract
description: 通用公告文本语义提取技能（HTML→Markdown 缩减 + 零锚定 LLM 盲提 + 三道硬守门 + 全链路审计留痕）。负责全部非结构化官方公告源（korea_flash / motie / vnfast 及后续新增源）的语义提数与落库，并在 llm_extract_log 留存原文、缩减文、完整 Prompt 输入与 LLM 输出，供定期用更强模型审计。
---

# tp-extract：通用公告文本语义提取

本技能将「非结构化公告网页 → 结构化数据库指标」收敛为数据源无关的四步标准流水线（纯 Python 标准库，零第三方依赖）：

1. **`reduce.py`（HTML→MD 缩减）**：读取 `text_archive.raw_content`，剔除脚本/导航/页脚、将 HTML 表格（含 `colspan`/`rowspan`）还原为 GFM 管道表，并按 `ReduceSpec` 裁剪至核心数据章节，同步更新 `text_archive.content`（不动原始 `raw_content`）。
2. **`engine.py`（零锚定盲提 + 三道硬守门）**：
   - Prompt 只提供 `<meta>` 与 XML 隔离的 `<announcement>` 缩减 Markdown（绝不喂旧库值，消除确认偏误）；
   - 强制输出「无符号原生值 + 单位枚举 + 方向符号枚举 + 同句逐字引文」，由 Python 统一执行单位换算与符号合成；
   - 三道硬守门：① 单位线索与量级界（防 100 倍单位错乱）；② 逐字引文（含上下文长度与同行省略号跨度限制，兼容韩/中排版散空格）+ 词边界数字锚定 + 正负号一致性校验；③ 源级业务不变式校验（含 `semis_usd <= exp_usd`）。被拦截字段拒写并记 `needs_review`；必填字段缺失或整条不变式未通过则整条拒写。
3. **`specs.py`（声明式源注册表）**：统一登记 `korea_flash` / `motie` / `vnfast`。
4. **`runner.py`（增量执行 + 全链路审计导出）**：在独立 `extractor` 容器（仅持 `TPA_LLM_*`，无 `FAS_API_KEY`）运行，将原文、缩减 MD、完整 Prompt 输入、LLM 原始 JSON 与守门后结果全量写入 `llm_extract_log`。

## 接入新公告文本源（零正则）

1. 在 `src-<新源>/collector.py` 只做列表发现 + 日期键解析 + 抓网页，调 `parse.strip_scripts(html)` 写入 `text_archive(source, item_key, content, url, fetched_at, title, raw_content)`；
2. 在 `tp-extract/reduce.py` 的 `PRESETS` 登记一份 `ReduceSpec`（起止章节锚点 + 最大字数）；
3. 在 `tp-extract/specs.py` 声明一份 `SourceSpec`（字段/允许原生单位/口径规则/反例/不变式/落库适配器）并加入 `SPECS`。

## 运行与强模型审计导出

```bash
# 日常增量（由 make daily 自动在 collector 之后于 extractor 容器执行）
python3 skills/tp-extract/runner.py

# 指定源 / 定向 key / 重跑待审 / 存量回填（分批控制 --limit）
python3 skills/tp-extract/runner.py --sources vnfast,motie --limit 30
python3 skills/tp-extract/runner.py --sources korea_flash --include-legacy --keys 2019-12-31|M|prelim
python3 skills/tp-extract/runner.py --retry-review --limit 20

# 导出全链路审计包（含原文/缩减MD/完整输入输出/入库结果），供 Vibe Coding 更强模型定期复核
python3 skills/tp-extract/runner.py --export-audit --source vnfast --limit 20 --out /tmp/vnfast_audit.md
python3 skills/tp-extract/runner.py --export-audit --fmt json --limit 50 --out /tmp/extract_audit.json
```
