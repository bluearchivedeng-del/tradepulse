# tradepulse 全仓只读审计报告与清理路线图

> **审计日期**：2026-12-07
> **基准提交**：`308b878`（`main`）
> **覆盖范围**：129 / 129 个 Git 受控文件（约 17,637 行：84 `.py`、17 `.md`、10 `.json`、4 `.sh`、3 `.yml` 及容器/构建配置）
> **文档性质**：跨会话续接用只读审计底稿（本次提交未修改任何源码与配置；全部清理项收口后可直接删除本文件）

---

## 一、全量审查方法、约束红线与局限说明

### 1.1 审查方法（四阶段）

1. **自动化静态初筛（全库 129 文件）**
   - 仅针对 `git ls-files` 跟踪文件扫描（天然隔离 `.env`、`*.key`、`*.pem`、`*.db`）。
   - `flake8` 语义检查：
     ```bash
     flake8 --select=F,E711,E712,E713,E714,E721,E722,E741,W605 src patient tests
     ```
   - AST 静态体检：`patient/` 零第三方依赖核验、未引用顶层符号/类方法、未用函数形参、重复函数名与 7+ 行重复代码块、`patient/config.json` 键消费核验、`krzh_dict.json` 完整性核验、以及含历史迁移措辞（`原从/已收口/历史/旧版/兼容/迁自/附录` 等）注释检索。
2. **按业务域分 6 批逐文件只读精读**
   - 全部 129 个受控文件严格切分为 6 批（无重叠、无遗漏）：
     | 批次 | 范围 | 文件数 | 完全干净 |
     |---|---|---:|---:|
     | 批次 1 | 基础设施、脚本、配置与全部 Markdown 文档 | 36 | 21 |
     | 批次 2 | 诊断 Agent 核心（`src/`，不含夹具） | 25 | 8 |
     | 批次 3 | `patient/` 核心内核与支撑技能（`main.py`/`tp/`/`kernel/`/`tp-extract/`/`tp-verify/`/`tp-collect/`） | 13 | 1 |
     | 批次 4 | 8 个数据源域共 14 个采集器（`patient/skills/src-*/`） | 14 | 3 |
     | 批次 5 | 控制台与展示层（`patient/skills/tp-console/`） | 16 | 2 |
     | 批次 6 | 测试套件与离线评测夹具（`tests/`、`src/evals/fixtures/`） | 25 | 7 |
     | **合计** | **全仓库受控文件** | **129** | **42** |
   - 严格遵守 `AGENTS.md` 阅读纪律：超过 600 行的两份文件均按行号分段读完——`patient/skills/tp-console/sections/grain.py`（743 行，分 `1–400`、`401–743` 两段）与 `patient/skills/tp-console/krzh_dict.json`（1277 行，分 `1–450`、`451–900`、`901–1277` 三段）。
3. **隐性契约交叉核验与误报剔除**
   - 结合 `patient/tp/__init__.py` 动态懒加载、`src/tools/read_runbook.py` 运行期解析与全部 18 个测试文件中的 `monkeypatch` 挂点，逐条剔除静态误报，沉淀为第六节“切勿误删的隐性契约清单”。
4. **按风险分级输出可执行路线图**
   - **P0**：顺带检出的真实 Bug、数据口径偏差与安全边界加固（建议优先修）。
   - **L1**：低风险纯减法（未用导入、确定性死代码、未关句柄、失实/历史迁移注释，零行为变化）。
   - **L2**：中风险局部收敛与去重（退役死分支、同域重复逻辑、基建与测试样板收口）。
   - **L3**：可选结构重构与次要卫生项（拆分大文件、常量下沉、旧文档章节号清理等）。

### 1.2 本次审计的局限与下次改码纪律

- 本次由 6 个并行只读子 Agent 分批全文阅读，主控亲自二次原文复核了 14 处高危/Bug 项；其余低风险项及“完全干净”文件采信子 Agent 结论，细碎主观措辞冗余或跨批次隐性重复仍可能存在少量漏网。
- 本次审计在纯只读环境下未执行容器内 `make test` 动态运行验证。
- **下次会话改码硬约束**：修改任何文件前，**必须先完整重读目标文件全文**（超 600 行分段读完），每批改动控制在单一风险级别内，改完立即执行全量验证：
  ```bash
  make test   # 或容器/依赖就绪环境：python3 -m pytest tests -q && python3 -m src.cli replay
  ```
  改动安全边界或提示词渲染须确保 `tests/test_security_hardening.py`、`tests/test_prompt_render.py`、`tests/test_registry.py` 全绿；改动控制台层建议配合 `bash patient/skills/tp-console/scripts/accept.sh` 核验。

---

## 二、红线体检总览与健康度结论

| 检查项 | 现状 |
|---|---|
| `patient/` 零第三方依赖 | ✅ 0 违规（全量 AST 核验仅标准库与 `tp`/同域模块） |
| 出站白名单 & `FAS_API_KEY` 请求头隔离 | ✅ 14 采集器出站主机全在 `src/registry.py` 白名单内，Key 仅走 `X-Api-Key` |
| 安全防线（环境变量清洗/只读 SQL/转义/CSP） | ⚠️ 主体完好，但检出 **4 处可顺手加固的边角**（见 P0 #4、#5、#6） |
| 仓库整体清爽度 | 良好：全部 17 份 Markdown 仅 271 行，**42 / 129** 个文件完全干净无需改动；主要问题集中在 18 处未用导入、退役功能遗留分支、跨文件样板重复、过时历史注释及 9 处顺带检出的真实 Bug/数据偏差 |

---

## 三、P0 清单：顺带检出的真实 Bug、数据偏差与安全加固（9 项）

> 强烈建议在正式做代码瘦身前，先把这 9 项确认为首个独立 Commit（`Commit 1`）。

| # | 文件与行号 | 现象与影响 | 修复建议与风险核验 |
|---|---|---|---|
| **P0-1** | `patient/skills/tp-console/indicators.py:58-67` | **月度序列同比误取 13 个月前**：`obs` 按日期升序，循环判断 `if abs(key - target_key) <= 1: ... break`，连续月度序列必先命中 `target_key - 1`（13 个月前）并立即 `break`，永远走不到去年同月（直接影响 §三 TradeNow 全部连续月度同比）。 | 改为优先精确匹配 `key == target_key`，无精确同月时再回退 `abs(key - target_key) == 1`；建议补 1 条月度同比单测锁定。 |
| **P0-2** | `patient/skills/tp-console/console_ui.py:235-251` | **主图漏传 `ma_window`**：`_fig()` 第 251 行放大图传了 `ma_window=ma_window`，但第 239 行主图 `charts.line_chart(rows, title, p)` 漏传该参数（走默认 7），导致 TradeNow（标称 3 月均线）与 FGIS/ESR（标称 4 周均线）主图实际绘制 7 期均线，与文案及放大图口径不一致。 | 第 239 行补传 `ma_window=ma_window`。 |
| **P0-3** | `patient/skills/tp-console/summary.py:11-18` | **`summary.json` 泄漏原始 `<figure>` HTML 与死分支**：`_serialize_anomaly` 对字典原样返回，把完整 HTML 字符串 `"fig"` 与内部排序键 `"dev"` 直接序列化进 `summary.json`（违背首行“避免 AI 侧解析 HTML”契约）；下方元组分支为死代码（`_reg` 始终写 dict）。 | 显式投影结构化字段（`cat`、`title`、`pri`、`st` 等，剔除 `"fig"` 与 `"dev"`），删除过时元组分支。全仓无单测绑定旧字段。 |
| **P0-4** | `patient/skills/tp-console/sections/eastasia/korea.py:26-32`<br>`patient/skills/tp-console/sections/eastasia/twvn.py:242-244` | **验证徽章 HTML 实体截断 + 跨文件不一致**：`korea.py:32` 对已由 `_EscapedConn` 转义的值执行 `v[:2]`，会将 `&lt;...` 截成破损片段 `&l`；`twvn.py` 徽章字典漏了 `"needs_review": "<b>✗</b>"`（而 `verifier.py:259` 会在 `tw_verify` 保留 `needs_review`）。 | 在 `sections/eastasia/common.py` 抽取统一 `_verify_cell(v)`，补齐 `"needs_review": "<b>✗</b>"`，未知值统一回退 `"<span class='note'>—</span>"`。 |
| **P0-5** | `compose.yaml:76-94` | **`verifier` 容器未强制 `network_mode: none`**：`README.md:9`、`tp-verify/SKILL.md:3` 与 `compose.yaml:76` 均宣称 `verifier`“无网络”，但未在容器层启用网络隔离。 | 在 `verifier` 服务块内增加 `network_mode: none`。已核查 `verifier.py`、`reality_console.py`、`main.py:cmd_backup` 均零网络调用。 |
| **P0-6** | `patient/skills/tp-console/sections/signals.py:167`<br>`src/llm/provider.py:45-50` | **2 处转义纵深防线可加固**：① `signals.py:167` 直接插值 `{(v or '—')[:10]}`（外部表日期未走 `_esc`）；② `provider.py:45-50` 仅对 `isinstance(val, str)` 转义 `</{key}>`，未覆盖 JSON 序列化后的 `<evidence>`/`<past_incidents>`。 | ① `signals.py:167` 改为 `{_esc((v or '—')[:10])}`；② `provider.py` 将 `.replace(f"</{key}>", f"&lt;/{key}&gt;")` 移至 `if/else` 之后（更简洁且同步加固非字符串节区）。 |
| **P0-7** | `patient/skills/tp-console/charts.py:258-266` | **双折线图避让标注把圆点拉离折线 15px**：避让时直接修改 `marks[...][1]`，导致 `<circle cy=...>` 与 `<text y=...>` 一并下移 15px 脱离折线末端。 | 拆分点坐标 `my_` 与标签坐标 `ty_`，避让仅偏移 `ty_`。 |
| **P0-8** | `patient/skills/src-korea/kcs.py:203-207` | **末次失败误打印“冷却 45s 重试 3/2”**：`attempt == 3`（末次）先打印冷却重试日志，随后 `if attempt < _RETRIES:` 为假并不会重试直接抛错。 | 将“冷却…重试…”日志移入 `if attempt < _RETRIES:` 内，末次失败仅打印终态失败（**注意保留 `失败(` 关键词**兼容 `src/tools/run_one.py:_SILENT_FAIL_MARKERS`）。 |
| **P0-9** | `patient/config.json:161-164`<br>`patient/skills/tp-console/krzh_dict.json:446,693,852-887,937,972` | **配置临期 + 词典 3 处映射缺陷**：① `wasde_release_dates` 仅排到 `2026-12-10`（跨入 2027 年即失效）；② `krzh_dict.json` 缺 HS4 `"7408"`（104 个 HS4 中唯一缺失）；`"854460": "光缆"` 疑似误译（与 `854470` 重名，实为 >1000V 电导体/高压电缆）；`X_SI2HS["45100"]` 与 `["45200"]` 完全重复（另 `841582` 同时挂在 `43300` 与 `44100`）。 | 补充 2027 年 USDA WASDE 官方发布日期；词典补 `"7408": "铜丝/铜线(HS4)"` 并核定 `854460` 与 `X_SI2HS["45100"/"45200"]` 拆分。 |

---

## 四、L1 清单：低风险纯减法（32 项，零行为变化）

### 4.1 18 处未使用导入（`F401`）与 2 处变量命名（`E741`）

> 全部已做全仓交叉核验，确认无模块属性动态访问或单测 `monkeypatch` 依赖。

- `src/diagnosis/models.py:6`：删 `import re`
- `src/tools/run_one.py:10`：删 `from pathlib import Path`
- `patient/skills/src-newswatch/collector.py:8`：删 `import time`
- `patient/skills/src-ukrbonds/collector.py:7`：删 `import time`
- `patient/skills/src-vietnam/monthly.py:11`：删 `import time`
- `patient/skills/src-taiwan/monthly.py:11`：删 `from datetime import date as _date, timedelta as _td`
- `patient/skills/src-freight/collector.py:26, 42`：歧义单字母变量 `l` 改为 `line`（`E741`）
- `patient/skills/tp-console/console_ui.py:4, 8`：删 `timedelta as _td`、`import re`
- `patient/skills/tp-console/sections/grain.py:5, 6, 19`：删 `charts`、`console_ui as ui`、`_safe_url`
- `patient/skills/tp-console/sections/maritime.py:4, 5, 12`：删 `charts`、`console_ui as ui`、`_esc`
- `patient/skills/tp-console/sections/signals.py:3, 7`：删 `import json`、`_fig`（**务必保留第 6 行 `import console_ui as ui`**）
- `tests/test_security_hardening.py:6`：删 `import pytest`

### 4.2 确定性死代码 / 不可达分支 / 未关句柄 / 冗余规则

1. `src/diagnosis/nodes.py:1-10`：`from functools import partial` 写在模块 docstring 前导致 `nodes.__doc__ is None`，移至 docstring 后。
2. `patient/skills/kernel/biffread.py:172-173`：`read_workbook()` 返回前 `if pending: sst = _parse_sst(...)` 为 100% 死赋值（`sst` 未再读取），删除。
3. `patient/skills/src-usda/esr.py:62-75`：`_fetch()` 中 L63 `last = e` 与 L74-75 `if isinstance(last, urllib.error.HTTPError):` 数学上不可达；L62 精确异常无需 `# noqa: BLE001`。
4. `patient/skills/src-vietnam/monthly.py:12, 74`：`_get()` 统一抛 `RuntimeError`，L74 捕获 `urllib.error.HTTPError` 不可达，删 `import urllib.error` 并简化 L74。
5. `patient/skills/tp-console/sections/grain.py:239-247, 362, 389-393, 401`：L240–246 在 `if not hist:` 后对同表加更严条件查 `ever`，100% 不可达死分支；L362 重复 `sorted`；L389–393/L401 冗余过滤与排序。
6. `patient/skills/tp-console/sections/eastasia/__init__.py:20, 29`：`.dim{color:#94a3b8}` 与 `.mtx td.dim{color:#94a3b8}` 重复 CSS 规则，保留其一。
7. `patient/skills/tp-console/sections/eastasia/twvn.py:80-81, 217, 236`：`_tw_dest` 中 `"Total"` 映射无消费方；L217/236 对同一行重复两次 `json.loads(r[3])`。
8. `patient/skills/tp-console/krzh.py:14-15`：`X_SI2HS`/`M_SI2HS` 类型注解错误（写为 `dict[str, str]`，实为 `dict[str, list[str]]`）。
9. `patient/skills/tp-console/krzh_dict.json:9`：`CAT_CN` 中唯一非韩文键 `"DP": "显示面板"` 为退役 `koreamotie` 残留（核实 KCS 无此品名后可删）。
10. `patient/skills/tp-collect/scripts/run_one.py:60` 与 `patient/skills/tp-console/reality_console.py:133`：`json.load(open(...))` 缺少 `with` 上下文管理器关闭句柄。
11. `scripts/snapshot.sh:61-66, 212-217, 251, 269, 294, 300`：`release_assets_by_id` 输出的第三列 `created` 全脚本未用；L212–217 空 `then :; else` 简化为 `if ! ...`；确认线上 Release 无存量后可删 L270–271 遗留 `llm-*.md` 正则。
12. `tests/test_eastasia_migration.py:271-280`：删除全文件零调用死函数 `_load_patient_tp()` 与 L280 重复局部 `from src import registry`。
13. `tests/test_diagnosis_upgrades.py:219-221`：删除未用变量 `bad_sql_ev` 与仅为消 lint 的 `assert bad_sql_ev`（完整保留 L220 只读 SQL 拒绝断言）。
14. 根配置微小清理：`.dockerignore:2` 删除不存在的 `docs/`（注：如本审计报告暂存 `docs/` 则待删本报告后再清理该行）；`.gitignore:21` 按需移除个人 IDE `.zcode/`；`patient/tools/daily.sh:29` 去除命令中间 5 个多余空格；`.github/workflows/ci.yml:6-14` 的 `paths-ignore` 可补充 `"AGENTS.md"`；`.devcontainer/bootstrap.sh:37` 冗余 `TPA_PROXY` 置空。
15. `patient/skills/tp-console/sections/maritime.py:109, 190`：`(pct or 50)` 改为 `pct if pct is not None else 50`（防 `0.0` falsy 陷阱，与其他模块统一）。

### 4.3 冗余 / 失实 / 历史迁移文字说明（纯注释与文档校准）

- **基础设施与技能文档**：
  - `compose.yaml:2`：删除 `# 项目名固定为品牌名,不再随仓库目录名(历史遗留 tp-agent)变化`。
  - `Makefile:10`：`auto/mock 双模式判例回放` 校准为 `离线判例回放`（与 `src/cli.py`、`AGENTS.md` 一致）。
  - `.github/workflows/daily.yml:94`：`采集档未走到生成步` 校准为 `守门/生成步未完成`。
  - `patient/skills/README.md:17-21`：统一表格写法，去掉与第 3 行重复的 `SKILL.md` 枚举，并在 `tp-console` 行补列 `scripts/accept.sh`。
  - `patient/skills/tp-collect/collectors.md:13`：ESR Key 优先级说明补全首位 `环境变量 → .env → config → DEMO_KEY`（**不动第 1 列与 `## 停采档案`**）。
  - `patient/skills/src-korea/SKILL.md:8`：补充 `korea_flash` 写入同时镜像徽章至 `korea_verify`。
- **`src/` 过时注释与 docstring**：
  - `src/diagnosis/nodes.py:204-207`：`# ---- 六大节点独立实现` 改为五大节点（退役 `propose` 残留），规范空行。
  - `src/registry.py:1-3, 11, 28, 135, 174, 179-184`：修正 5 处过时说明（“只改此文件”与 `AGENTS.md` 同步约定冲突、“六项元数据”漏列 `replay_timeout`/`extra_hosts`、“沙箱验证”已退役、误称 `config` 引用、`nodes.reproduce` 实为 `nodes.node_reproduce`），收敛 `RETIRED` 上方 6 行日期流水账注释。
  - `src/tools/read_runbook.py:8, 23, 32, 51`、`src/tools/run_one.py:1`、`src/tools/freshness.py:2`、`src/evals/__init__.py:1`、`src/config.py:5, 56`、`src/tools/read_log.py:6, 76, 83`：清理“原从挂载 import tp 读 _SOURCES,已收口”“第 3 步:验证”“提案依据”“2026-11-16 继任落地”“附录 C”“daily.sh ②②b②c”等过时历史措辞与 L83 冗余 f-string。
- **`patient/` 与 `tests/` 过时注释**：
  - `patient/skills/tp-console/console_ui.py:402`：`# ---- CSV 导出与各章节渲染器 ----` → `# ---- CSV 导出 ----`。
  - `patient/skills/tp-console/sections/eastasia/__init__.py:72, 76`：告警提示 `krzh.py` → `krzh_dict.json`，统一 L70/72 谚文正则区间。
  - `patient/skills/tp-extract/runner.py:273-274`：注释 `8000` 校准为实际截断值 `12000`。
  - `patient/skills/kernel/biffread.py:1`（去日期标签）、`patient/skills/kernel/db.py:80`（去 `迁自 ship-pulse`）、`patient/skills/src-korea/kcs.py:278-281`（精简 `_verify()` 评审流水账，不动模块顶层 docstring）。
  - 4 个测试文件首行文档串校准（不动任何断言）：`tests/test_security_hardening.py:1`（去掉已退役的“AST 静态审计”，补“控制台 XSS/CSP 防护”）、`tests/test_eastasia_migration.py:5, 138`（去掉已移除的“静默失败措辞”，“12 张”→“11 张”）、`tests/test_text_extract.py:10, 255`（“第 4 个”→“第 3 个”）、`tests/test_diagnosis_upgrades.py:1-4`（对齐当前 5 个用例）。

---

## 五、L2 清单：中风险局部收敛与去重（21 项）

### 5.1 退役功能遗留死分支与模块边界收敛

1. **`src/diagnosis/models.py:13, 26-32, 42-44`**：`_FAST_NODES` 与 `PROMPTS` 全部键重合，`is_fast` 恒为 `True`，删除 `propose` 退役遗留的不可达 `else` 分支。
2. **`src/diagnosis/graph.py:58, 64-78, 92`**：`_diagnose_one` 返回 dict 中 `full_error`/`reproduce_ok`/`reproduce_ran`/`conclusion`/`report`/`kind`/`llm` 全部零消费且异常分支结构不对称；`_fan_out` 传 `"evidence": []` 未被读，收敛为最小对称字段。
3. **`src/tools/__init__.py:1, 7, 9`**：删除第 9 行急切重导出（当前导入任意轻量纯标准库子模块都会强制加载 `httpx`），并修正“六个诊断工具模块”失实文档。
4. **`src/diagnosis/` & `src/tools/` 局部去重**：
   - `src/diagnosis/nodes.py:306, 416`：抽取 `_investigate_budget(state)` 统一两处不一致的预算下界（`max(1, ...)` vs 无下界）；
   - `src/diagnosis/nodes.py:65-67, 240-242`：删除单行透传 `_has_silent_degradation` 并改为 `if/elif/else` 避免重复执行 `detect_silent_failure`；
   - `src/tools/http_probe.py:42-44, 169`：删除单行透传 `_proxy_hosts()`；
   - `src/tools/freshness.py:114-116`：内联或私有化仅在 L126 调用一次的 `age_text`（移除过时的 `cli watchdog` 注释）。
5. **`patient/skills/tp-extract/engine.py:34-35, 58, 64-65, 118-126, 377-500` & `runner.py:170, 194, 205`**：
   - `koreamotie` 退役后约 50 行 `shape == "items"` 子系统全仓零调用零测试（**待人类决策**：直接删除，或保留并补单测）；
   - 删除含 3 个死键的 `_RANK` 状态字典，改用直白 `if`；
   - 移除 `runner.py` 冗余 `all_changes` 列表（等价于 `sum(r["updates"] ...)`），可选同步精简 `engine.py` 的 `changes`。
6. **`patient/skills/tp-verify/verifier.py:52-87, 265`**：合并 L52–65 重复判断、精简 `by_month_basis`/`by_month_m` 未用元组槽；移除未用形参 `cfg`（**必须同步移除 `tests/test_cross_verify.py:56, 87, 108, 141` 的 `{}` 实参**）。
7. **`patient/skills/tp-extract/specs.py:40, 45`**：`_kf_load_item` 两条 `SELECT` 移除从未读取的 `url` 列（同步调整列索引）。

### 5.2 跨文件 / 文件内重复逻辑收敛

8. **台湾双采集器（~50 行重复）** — `patient/skills/src-taiwan/monthly.py:101-196` & `items.py:20-25, 46, 51-63, 146-191`：在 `monthly.py` 抽取共享 `_service_ods_url`、`_fetch_ods_bytes`、`_run_months` 供 `items.py` 复用；同步移除 `monthly.py:66-86` 恒被调用方丢弃的 `date_m` 解析、`items.py:46` 必被 `b"PK"` 拒绝的 `\.xls$` 匹配，以及 `items.py:20-25` 未用首列 `"t6".."t9"`。
9. **PortWatch 分块回填与 `_pull`** — `patient/skills/src-portwatch/collector.py:166-174, 197-204, 218-219`：合并 `collect_chokepoints`/`collect_ports` 的分块循环；`collect_ports_meta` 直接调用已定义的 `_pull()`。
10. **越南快报重复归档循环与二次查库** — `patient/skills/src-vietnam/fast.py:99-148`：抽取 `_archive_post` 复用新帖与老帖补档写入（保留 `ON CONFLICT ... CASE WHEN` 语义）；删 L124–125 与 `known_arch` 等价的冗余查询。
11. **韩国关税厅无用返回与回填查库** — `patient/skills/src-korea/customs.py:113-127, 154-163`：`_list_page()` 改为返回 2 元组（删未用 `_newest`）；`backfill=True` 时跳过两条被丢弃的全表扫描。
12. **`patient/main.py` 与 `tp-collect/scripts/run_one.py` 对齐** — `patient/main.py:23-44, 89, 110-111, 141-152, 200` & `patient/skills/tp-collect/scripts/run_one.py:17, 40, 48, 60-74`：去掉 `_GROUPS` 冗余布尔位 `has_bf`（统一 `inspect.signature`），从 `_GROUPS` 派生默认入口避免 `main.py run ukrbonds` 报 `AttributeError`，并校验 `args.module in tp._COLLECTORS`；合并 `run_one.py` 重复硬编码两次的代理清单并复用配置/入口/新鲜度逻辑（保留 `[run_one] 各表新鲜度:` 输出格式）。
13. **`tp-extract/runner.py` 与 `tp-verify/verifier.py` 重复徽章镜像 upsert** — `runner.py:93-106` & `verifier.py:247-261`：可在 `kernel/db.py` 抽无内置 `commit` 的 `upsert_verify_mirror(..., preserve_extract=...)`（务必保留 `verifier` 的防覆盖 `WHERE` 条件）。
14. **`tp-extract/reduce.py` 重复文本行归一化** — `reduce.py:75-85` & `250-257`：抽取 `_normalize_lines(text)`。
15. **控制台层局部收敛**：
    - `console_ui.py:212-221`：精简 `_stats_note` 从未使用的回退参数；
    - `charts.py:183-196, 224-238, 279-292`：三图表函数抽取共享 `_make_axes` 坐标轴闭包；
    - `sections/maritime.py:89-166`：`_render_ports` 合并 3 次 `ports_daily` 扫描为 1 次；
    - `sections/grain.py:34-46, 71-143, 489-503, 565-616, 688-716`：删数值被丢弃的 `_psd_stu_series`、将 `psd_live` 延迟到 `if pend_n:` 按需渲染、抽 `_vintage_diff_count` 收口 4 处重复自连接 SQL 与 ESR 共用分位辅助；
    - `sections/eastasia/korea.py:44-50, 66-238, 300-318` & `twvn.py:127-187, 222-226, 248-250`：抽取公共“本月贡献第一”与“品类自同比榜”、合并 `korea_kcs_item`/`korea_kcs_partner` 重复查库、移除 `_top_tbl` 恒定形参 `base_m`，并补齐 `/100.0` 前的 `is not None` 防御；
    - `tp-console/scripts/accept.sh:16, 29`：补 `summary.json` 验收、首次无基线容错及 `ls *.svg` 过滤。

### 5.3 基础设施与测试套件收敛

16. **`compose.yaml:9-16, 32-44, 55-67, 78-90`**：用 `x-base` / `x-patient` YAML 锚点消除四服务重复的 ~35 行镜像/权限/卷基线（**`environment` 必须继续显式独立，严禁共享**）。
17. **`.github/workflows/daily.yml:52-61`**：停止剔除并硬编码回写已在 `.env.example` 定义的 `TPA_BASE_URL`/`TPA_MODEL` 与无效 `grep` 项，保持 `.env.example` 为单一事实源。
18. **`docker/Dockerfile:8`**：移除 `COPY tests/ /app/tests/`（`make test` 始终经 `compose.yaml` 只读挂载 `./tests`，移出避免改单测触发每日镜像重打）。
19. **`scripts/snapshot.sh:95, 248, 260-286, 311-349`**：确认公开 Release 双层切换完成后退役一次性存量迁移分支，并消除单次发布的重复 `latest_db_gz` 与重复 `archive_release_id` API 调用（**待人类确认线上状态**）。
20. **`patient/config.json:177, 184`**：历史占位键 `exportsales.api_key: "DEMO_KEY"` 与 `taiwan.proxy: ""`（**待人类决策**；若移除须同步调整 `esr.py`、`src-taiwan/monthly.py` 及 `.env.example`/`collectors.md`）。
21. **新增 `tests/conftest.py` 收口三大跨测试重复样板**：
    - 8 个测试文件的 `patient` 路径与 `sys.path` 注入样板 + 2 处重复的 `reality_console.py` 动态加载；
    - 4 个测试文件的 `isolated_store` fixture；
    - `test_diagnosis_upgrades.py:269-304` 与 `test_llm_trace.py:23-57, 153-166` 重复的假 `httpx.Client` 类，以及 `test_llm_trace.py:193-220` 局部 `_call_json(**overrides)` 辅助函数（不减任何断言，兼容单文件 `pytest` 运行）。

---

## 六、L3 清单：可选结构重构与次要卫生项（12 项，建议延后单独做）

1. **拆分 743 行的 `patient/skills/tp-console/sections/grain.py`**：拆为 `sections/grain/{__init__,china,psd}.py`，扁平化 `_render_psd` 内 13 个嵌套闭包，对外导出签名零变化。
2. **单节私有常量从 `console_ui.py` 下沉至对应 section**（`FGIS_CN`、`_FREIGHT_META` 等）；旧节号 `.s6-*`/`.s7-*` CSS 重命名会影响 `accept.sh` diff，优先级最低。
3. **跨仓清理已删除设计文档的失效章节号**：`附录 C` / `§7b` / `§8 判例`（分布于 `src/diagnosis/models.py:78,91,104,111`、`src/diagnosis/graph.py:168`、`tests/test_prompt_render.py:1`、`tests/test_transient_rule.py:3,52,76` 及 `001`–`004` 四个 evals fixture——**仅去括号内章节号，完整保留全部判例事实**）。
4. **`src/` 微量清理**：`daily_ops.py:14,18-31`（复用 `config._clean_env`、删永为 `True` 的 `dedup` 参数）；`rules.py:81,145-153`（`try_ingest_transient_close` 提前拦 `kind != "error"`、`CADENCE.values()`）；`evals/runner.py:15,48`（合并顶层 `DeepSeekLLM` 导入）；`http_probe.py:174`（移除恒等于输入且无消费的 `final_url`）；`incident_store.py:148,169-181`（精简无消费的 `by_verdict`/`by_module`/`active_days` 查询）。
5. **`patient/` 内核微量清理**：`llmc.py:41,78,99,103`（精简冗余 `if` 与重复 `max(1, retries)`）；`net.py:36`（未用 `direct=True` 分支）；`parse.py:46`（恒真 `isinstance(v, str)`）；`reduce.py:265`（未用 `drop_line_patterns`）；`runner.py:125,90/106/184`（`all(_llm_conf())` 补检 `base_url` + 单篇合并 `commit`）；`specs.py:165,200,254,325-337`（抽 `_VN_BILLION_REQUIRE` 与复用 `parse.shift_ym`）；`verifier.py:29-30,262,279-302`（合并提交与单遍统计，`_VERDICTS` 按报告 JSON 兼容需要决定）；`engine.py:143-157,205,256,414-465`（局部归一化/正则去重与循环外建 `field_map`）。
6. **采集器微量清理**：`src-taiwan/monthly.py:17-21`（合并 `_MONTH`/`_MONTH_FIX`）；`src-korea/customs.py:189-190`（循环不变量外提）；`src-newswatch/collector.py:18,100-101,124,151-161`（省 `_HEADERS` 拷贝与内层重复计算）；`src-vietnam/fast.py:18,34-36`（精简 `_get` 未用默认形参）；`src-vietnam/monthly.py:71`（删恒假 `startswith("http")`）。
7. **测试补强与卫生**：`tests/test_freshness.py:54-56` `test_non_calendar_key_skipped` 实际未喂非日历键（建议补传 `psd_annual="2026/27"` 覆盖跳过分支）；`tests/test_annual_context_guard.py` 文件名与现役内容漂移；2 处旧别名 `models as deepseek`；2 个夹具 JSON（`003`、`010`）补齐末尾换行符。
8. **DevContainer 镜像版本对齐**：`.devcontainer/devcontainer.json:8` 仍为 Python 3.12（Dockerfile/CI 已升 3.14）。

---

## 七、切勿误删的隐性契约与误报保护清单

> 下次会话清理时，以下 7 类项在静态扫描中易被误判为冗余，经全仓核验均为运行期/单测强依赖，**绝对不可删除**：

1. **`patient/skills/tp-collect/collectors.md` 语法契约**：第 9–22 行 `src-xxx(装载名)` 括号格式（被 `src/tools/read_runbook.py:123` 检索）与 `## 停采档案` 首段 `·` 分隔表（被 `_retired_from_runbook` 解析并由 `tests/test_registry.py:51-53` 强制同步校验）。
2. **全部 14 个采集器顶部模块 docstring**：由 `read_runbook.docstring()` 读取注入诊断 LLM Prompt；逐篇核验全部准确凝练，**不得清空或过度删减**。
3. **动态入口与统一回调签名**：
   - `src-ukrbonds/collector.py:16` `run_mi`（动态字符串入口）；
   - `src-vietnam/fast.py:84` `run(conn, cfg, backfill)` 的 `cfg`；
   - `sections/eastasia/__init__.py:48` `render_section(conn, cfg, charts_dir)` 的 `cfg`；
   - `tp-extract/specs.py` 三个统一回调签名（`_kf_check_invariants`、`_vn_list_keys`、`_vn_write_values`）及公开扩展钩子 `register_spec`；
   - `patient/main.py` 各 `cmd_*(_args)` 与 `src/llm/provider.py:27` `LLMProvider.decide` 协议声明。
4. **单测 `monkeypatch` 与边界校验挂点**：
   - `src/diagnosis/nodes.py:31-33` `transient_episode_reported`（`test_transient_rule.py` 依赖注入 `_module_fresh_enough`）；
   - `src/llm/provider.py:54-55` `_write_llm_trace`（`test_llm_trace.py:209` 打桩）；
   - `src/tools/read_runbook.py:128` `_retired_from_runbook` 与 `src/registry.py:140-146` `COLLECTOR_SECONDARY_HOSTS`（`test_registry.py` 校验）；
   - `tp-console/reality_console.py:28-37` `_sync_output_dirs()` 与 `sections/signals.py:6` `import console_ui as ui`；
   - 采集器内 `_get`/`_fetch`/`_translate`/`_fetch_items`/`_page_size`/`_layer_limit_cache`、`src-vietnam/fast.py:110-119` 的 `ON CONFLICT ... CASE WHEN` 保 MD 逻辑。
5. **日志与告警字符串契约**：`patient/tools/daily.sh:13` 的 `本地日常采集开始` / `[ERROR]` / `[daily] ...跳过`（`read_log.py` 与 `freshness.py:chain_alive` 依赖）；采集器失败日志的 `失败:` / `失败(`（`src/tools/run_one.py:_SILENT_FAIL_MARKERS`）；`tp-collect/scripts/run_one.py:71` 的 `[run_one] 各表新鲜度:`。
6. **刻意解耦与环境/数据原貌**：
   - `kernel/llmc.py`（纯标准库）与 `src/llm/provider.py`（`httpx`）不可合并；`tp-collect/scripts/run_one.py` 与 `src/tools/run_one.py` 职责隔离不可合并；`tp-extract/specs.py` 与 `tp-verify/verifier.py` 业务阈值刻意解耦；
   - `daily.yml:69-75` 的 `scratch/logs` 宿主机属主切分与 `compose.yaml:74` 的 `$${TPA_SKIP_POST:-0}` 双 `$` 转义不可简化；
   - `krzh_dict.json` 中越南 NSO 原生错拼键（`fibrics`/`glasware`/`pocessed`/`Casava`/`transort`/`Electronical`）为官方 Excel 原拼写，**不可“纠错”**；
   - `006 -> 010` 评测夹具跳号建议保留以维持历史提交追溯；`kernel/db.py` 存量兼容列与 `_MIGRATIONS` 不可删；`CONSOLE_CSS` 动态类 `.s6-pill--struct`/`.s7-cell-red` 等非死样式；`grain.py:149-152` `fgis_by_grain` 全品种扫描不可加 `AND grain='SOYBEANS'`。

---

## 八、完全干净无需修改的文件清单（42 / 129）

- **基础设施与文档（21）**：`.env.example`、`LICENSE`、`.github/dependabot.yml`、`AGENTS.md`、`README.md`、`docker/requirements.txt`、`patient/data/.gitkeep`、`patient/reality_console/.gitkeep`、`scratch/.gitkeep`、`patient/skills/{kernel,src-freight,src-newswatch,src-portwatch,src-taiwan,src-ukrbonds,src-usda,src-vietnam,tp-collect,tp-console,tp-extract,tp-verify}/SKILL.md`。
- **`src/`（8）**：`src/__init__.py`、`src/cli.py`、`src/diagnosis/__init__.py`、`src/diagnosis/prompts.py`、`src/diagnosis/schema.py`、`src/llm/__init__.py`、`src/llm/trace.py`、`src/tools/query_db.py`。
- **`patient/`（6）**：`patient/tp/__init__.py`、`patient/skills/src-portwatch/tradenow.py`、`patient/skills/src-usda/psd.py`、`patient/skills/src-usda/fgis.py`、`patient/skills/tp-console/sections/__init__.py`、`patient/skills/tp-console/sections/eastasia/common.py`。
- **`tests/` 与夹具（7）**：`tests/test_correlate.py`、`tests/test_mock_taxonomy.py`、`tests/test_read_log.py`、`tests/test_registry.py`、`tests/test_validate.py`、`src/evals/fixtures/005-portwatch-inner-hole.json`、`src/evals/fixtures/006-comexstat-retired-noise.json`。

---

## 九、下次会话续接指南

### 9.1 待确认决策（开工前先拍板）

- [ ] **执行范围**：`P0 + L1`（最稳妥） / `P0 + L1 + L2`（推荐） / 另加部分 `L3`
- [ ] **`tp-extract/engine.py` 的 `shape == "items"`（~50 行退役无测子系统）**：直接删除，还是保留并补 1 条回归单测？
- [ ] **`scripts/snapshot.sh` 的双层 Release 存量迁移分支 & `llm-*.md` 正则**：线上 `snapshots` Release 是否已切换完成可安全退役？
- [ ] **`patient/config.json`**：是否补充 2027 年 USDA WASDE 发布日期？是否移除 `exportsales.api_key` 与 `taiwan.proxy` 两个占位键？

### 9.2 推荐分批 Commit 路线（每批独立提交 + 全量 `make test`）

1. **Commit 1（P0）**：修复 9 项真实 Bug、数据口径偏差与安全边界加固（并补月度同比回归单测）。
2. **Commit 2（L1）**：纯减法清理（18 处未用导入 + 2 处变量名 + 全部确定性死码/未关句柄 + 全部过时/失实注释与文档对齐）。
3. **Commit 3（L2 · 代码去重）**：收口 `src/` 退役死分支、`patient/` 台湾双腿/PortWatch/越南快报/韩国关税厅、`tp-extract`/`tp-verify`/`tp-console` 局部去重与 `main.py`/`run_one.py` 对齐。
4. **Commit 4（L2 · 基建与测试）**：收口 `compose.yaml` 锚点、`daily.yml`、`Dockerfile`、`snapshot.sh` 与共享 `tests/conftest.py`。
5. **收尾 / 可选 PR（L3）**：评估是否拆分 `grain.py`、下沉常量、清理失效章节号；全部完成后删除 `docs/FULL_AUDIT_20261207.md`。

### 9.3 下次会话可直接使用的开场指令

> 请先完整阅读 `docs/FULL_AUDIT_20261207.md` 与 `AGENTS.md`。本轮按路线图执行 **Commit 1（P0）+ Commit 2（L1）**（或改为你选的范围），要求：修改每个文件前先完整重读该文件，严守文档第七节的隐性契约红线，每完成一个 Commit 运行 `make test` 验证并汇报 `git diff --stat`。


---

## 十、执行记录、决策汇总与收尾 TODO（2026-12-07 补录）

> 说明：上文（§一～§九）保留原始全量审计基线一字未改；本节记录 P0 + L1 + L2 + L3 全部落地提交、9 项工程决策依据、验证结果与剩余收尾 TODO，便于统一审计。

### 10.1 执行批次与 Commit 对照（`fef199f..6d4a0d3`，共 6 批）

| 批次 | Commit | 变更量 | 落地内容摘要 |
|---|---|---:|---|
| Commit 1（P0） | `77eb66e` | `16 files, +280/-56` | 修复全部 9 项 P0（月度同比精确匹配同月、`_fig` 透传 `ma_window`、`summary.json` 去 HTML/内部键、东亚徽章统一且防实体截断、`verifier` 强制 `network_mode: none`、`signals.py` 与 `provider.py` 转义补齐、双折线圆点防偏移、`kcs.py` 末次重试日志校准、`config.json` 补 2027 WASDE 日历与 `krzh_dict.json` 修正），新增 `tests/test_console_p0.py` |
| Commit 2（L1） | `c819a2b` | `43 files, +95/-149` | 移除全部 18 处 `F401` 未用导入与 2 处 `E741`；修复 `nodes.py` docstring 位置；清理 `biffread.py`/`esr.py`/`src-vietnam/monthly.py`/`grain.py`/`twvn.py`/`maritime.py` 等处确定性死码、未关句柄与重复 CSS；对齐全仓过时注释与文档 |
| Commit 3（L2·代码） | `204fffa` | `33 files, +511/-624` | 收口 `src/` 退役死分支与工具重复；删 `tp-extract/engine.py` 无用 `shape == "items"` 子系统与 `_RANK`；在 `kernel/db.py` 抽共享 `upsert_verify_mirror`；收敛台湾双采集器、PortWatch、越南快报、韩国关税厅与 `main.py`/`run_one.py`；收敛控制台多处重复查询并加固 `accept.sh` |
| Commit 4（L2·基建测试） | `19ecfc3` | `17 files, +274/-424` | `compose.yaml` 抽 `x-base`/`x-patient` YAML 锚点（各服务 `environment` 保持完全独立）；`daily.yml` 保持 `.env.example` 为单一事实源；`Dockerfile` 移除冗余 `COPY tests/`；`snapshot.sh` 进程内缓存草稿归档 ID 与去重 `latest_db_gz`；新增 `tests/conftest.py` 收口 12 个测试文件重复样板 |
| Commit 5（L3·结构） | `9d73e36` | `7 files, +836/-828` | 将原 726 行 `sections/grain.py` 拆分为 `sections/grain/{__init__,china,psd}.py` 并扁平化 `_render_psd` 全部嵌套闭包；将单节私有常量（`FGIS_CN`、`_FREIGHT_META`、`_REGION_KEY`、`_TN_DRY_MIXED`、`_GRAN_*`、`_ATTR_CN`、`_CTY_CN`、`_CIR_CN`）及 `_s6_spark` 从 `console_ui.py` 下沉至对应 section；同步更新 `tp-console/SKILL.md` |
| Commit 6（L3·卫生） | `6d4a0d3` | `31 files, +125/-148` | 清理跨仓失效设计文档章节号（`附录 C`/`§7b`/`§8 判例`/`§5`），完整保留全部判例事实；`src/` 与 `patient/` 内核/采集器微量卫生收敛；补强 `tests/test_freshness.py` 非日历键用例、去 2 处 `models as deepseek`、`test_annual_context_guard.py` 重命名为 `test_announcement_archive.py`、补齐 `003`/`010` fixture 末尾换行；`.devcontainer/devcontainer.json` 对齐 Python 3.14 |

> 累计代码改动（`fef199f..6d4a0d3`）：`93 files changed, 2049 insertions(+), 2157 deletions(-)`（含新增回归测试 `tests/test_console_p0.py` 与 `tests/conftest.py` 后仍净减 108 行）。

### 10.2 全过程 9 项自主决策明细（供集中审计）

| # | 决策项 | 裁决 | 涉及文件 | 决策依据与审计说明 |
|---|---|---|---|---|
| 1 | `tp-extract/engine.py` 的 `shape == "items"` 子系统 | **删除** | `patient/skills/tp-extract/engine.py`、`runner.py` | 经全仓核查零 `SourceSpec` 声明、零调用方、零测试覆盖，系已退役 `koreamotie` 残留死代码，按“确认无用即删”原则移除（见 Commit 3 `204fffa`）。 |
| 2 | `patient/config.json` 占位键 `exportsales.api_key` 与 `taiwan.proxy` | **删除** | `patient/config.json`、`src-usda/esr.py`、`src-taiwan/monthly.py`、`.env.example`、`tp-collect/collectors.md` | 两个历史占位键（`"DEMO_KEY"` 与 `""`）在现役采集器与控制台均无真实依赖；移除后密钥/代理完全以环境变量与 `.env` 为单一事实源，无 Key 时 `esr.py` 仍内置回退 `DEMO_KEY`（见 Commit 3 `204fffa`）。 |
| 3 | `scripts/snapshot.sh` 双层 Release 存量迁移分支与 `llm-*.md` 正则 | **暂留迁移逻辑，收口重复 API 调用** | `scripts/snapshot.sh` | 双层 Release 提交 `6e7411f` 刚于 2026-12-07 `08:02 UTC` 合入（晚于当日 `02:33 UTC` 定时任务），为防首次切换丢失 14 天历史快照，本次保留 `prune_latest()` 存量迁移分支与遗留 `llm-*.md` 正则；同时改为进程内缓存 `load_archive_release_id` 并复用 `db_gz`，消除单次发布中的重复分页 API 查询（见 Commit 4 `19ecfc3`）。 |
| 4 | `console_ui.py` 旧节号 CSS 类名（`.s6-*` / `.s7-*`） | **保留未改名** | `patient/skills/tp-console/console_ui.py`、`sections/grain/{china,psd}.py` | `.s6-*`（§五）与 `.s7-*`（§六）类名虽源自历史节号，但全仓自洽；改名仅引入大面积纯样式 HTML diff 且会破坏 `accept.sh` 基线比对，收益为负，故维持现状。 |
| 5 | `tp-verify/verifier.py` `_VERDICTS` 6 键计数结构 | **保留 6 键，改为单遍统计** | `patient/skills/tp-verify/verifier.py` | 保留 `verify_report.json` 中 `counts` 的 6 个固定键以保证下游消费 schema 兼容；同步将 8 次重复列表扫描优化为单遍计数，并将逐行 `commit` 合并为按模块提交（见 Commit 6 `6d4a0d3`）。 |
| 6 | `kernel/net.py` `direct=False` 与 `tp-extract/reduce.py` `drop_line_patterns` | **删除** | `patient/skills/kernel/net.py`、`patient/skills/tp-extract/reduce.py` | 全仓核验均无任何调用方、无预设配置、无单测依赖，属于未启用的死分支与冗余配置项（见 Commit 6 `6d4a0d3`）。 |
| 7 | `src/tools/incident_store.py` 未消费查询字段（`by_verdict`/`by_module`/`active_days`） | **删除** | `src/tools/incident_store.py` | `daily_ops.py` 与全部单测仅读取 `stats()` 的 `total`/`tokens` 及 `recurrence()` 的 `module`/`count`/`last`/`hypothesis`；精简后 `stats()` 减少 2 次无用 `GROUP BY` 查询（见 Commit 6 `6d4a0d3`）。 |
| 8 | `tests/test_annual_context_guard.py` 文件名与内容漂移 | **重命名为 `tests/test_announcement_archive.py`** | `tests/test_announcement_archive.py` | 原文件全部 4 条用例均测 `koreacustoms`/`vnfast` 公告抓取与原文留档，与旧文件名无关；全仓无任何脚本/CI 硬引用旧路径，重命名实现 100% 语义对齐（见 Commit 6 `6d4a0d3`）。 |
| 9 | `.dockerignore` 的 `docs/` 与 `.gitignore` 的 `.zcode/` | **保留** | `.dockerignore`、`.gitignore` | `docs/` 当前仍存放本审计报告，保留可防止审计文档打入镜像；`.zcode/` 属个人 IDE 忽略配置，不擅自移除。 |

### 10.3 最终验证记录

- **Docker 全量回归（`make test`）**：`131 passed, 1 skipped`（容器内未挂载 `compose.yaml` 导致 `test_verifier_service_enforces_network_none` 跳过，该断言已在宿主机单独核验通过）；离线判例回放 `7/7` 通过（`0 token`）。
- **单文件隔离兼容**：12 个接入 `tests/conftest.py` 的测试文件均已逐一单文件运行 `pytest <file> -q` 全部通过。
- **静态与边界校验**：
  - `flake8 --select=F,E711,E712,E713,E714,E721,E722,E741,W605 src patient tests`：0 告警；
  - `patient/` 全量 Python AST 校验：100% 仅依赖 Python 标准库（零第三方依赖）；
  - `sections/grain/` 拆分验证：合成多表数据库渲染输出 `33,351` 字节 HTML 逐字节一致；
  - `compose.yaml` 锚点验证：`docker compose config` 展开后全部 4 个服务配置逐行一致；
  - `bash -n scripts/snapshot.sh` 与 `patient/skills/tp-console/scripts/accept.sh`：全部通过；
  - `src/evals/fixtures/*.json`：全部合法 JSON 且含末尾换行，全仓无残留失效设计文档章节号。

### 10.4 剩余收尾 TODO

#### A. 人工审计与合入阶段（待你确认）
- [ ] 对照本报告与 `git log --stat fef199f..6d4a0d3` 审阅 6 个提交及 §10.2 中的 9 项决策，确认是否需要调整或回退任一项；
- [ ] （可选）在有生产库 `patient/data/trade_pulse.db` 的环境中跑一次 `bash patient/skills/tp-console/scripts/accept.sh` 核验真实控制台页面；
- [ ] 审计完成后删除本临时审计文档 `docs/FULL_AUDIT_20261207.md`（若 `docs/` 目录为空，同步移除 `.dockerignore` 第 2 行的 `docs/`）；
- [ ] 确认无误后推送至远端仓库（当前 6 个提交仅在本地 `main`，尚未 `git push`）。

#### B. 线上定时任务切换完成后的延后收尾
- [ ] 待 `.github/workflows/daily.yml` 至少跑通一次双层 Release 发布、并确认公开 Release `snapshots` 不再含存量旧 `db-*.gz` 与历史 `llm-*.md` 资产后，移除 `scripts/snapshot.sh` 中 `prune_latest()` 的一次性存量迁移分支与遗留 `llm-*.md` 清理正则；
- [ ] 若不再使用个人 IDE 目录，按需清理 `.gitignore` 中的 `.zcode/`。
