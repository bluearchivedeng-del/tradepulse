# 新窗口实施交接文档：Research Agent 6 项架构优化（Phase A → Phase B）

- **创建日期**：2026-12-23
- **工作分支**：`feat/research-agent`
- **背景与动机详录**：请先阅读 [RESEARCH_OPTIMIZATION_BACKLOG.md](RESEARCH_OPTIMIZATION_BACKLOG.md)（逐条记录了 Q1–Q5 实盘踩坑案例与为什么需要这 6 项优化）与 [AGENTS.md](../AGENTS.md)（仓库边界、安全红线与验证命令）。
- **执行节奏（用户明确要求，严格按序推进）**：
  1. **Phase A（纯 `src/` 层）**：完成 **优化 #2、#3、#4、#5、#6** → 补齐 0-Token 单元测试 → 跑通全量 `make test`；
  2. **Phase B（`runtime/` 数据层 + SOP 模板）**：确认 Phase A 全量测试通过后，再完成 **优化 #1** → 补齐单元测试 → 跑通全量 `make test`。

---

## 0. 全局红线与阅读纪律（动手前必看）

1. **安全与仓库边界（见 `AGENTS.md`）**：
   - **严禁**读取、输出、提交 `.env`、`runtime/.env`、`*.key`、`*.pem`；
   - **严禁**改写、清空或提交生产库 `runtime/data/trade_pulse.db`（所有 SQLite 写/迁移测试必须在 pytest `tmp_path` 隔离库运行；如需对本地库生效，请在最终汇报中告知用户由其自行决定或随下次 `make daily` 自动触发 `ensure_schema`）；
   - **`runtime/` 严格零第三方依赖**：Phase B 改动 `runtime/` 下任何 Python 文件只能使用 Python 标准库；
   - **保持 MCP 工具总数固定为 6 个**：扩展 `get_data_catalog`，不要新增第 7 个原子工具；
   - **围栏消毒与密钥脱敏不可削弱**：新增的样例行、码表、`sql` 透传、交接便签、去重指针均须经 `EXTERNAL_TEXT_FENCE` 消毒或 `config.redact_secrets()` 脱敏；严禁弱化或跳过 `tests/test_security_hardening.py`、`tests/test_prompt_render.py`。
2. **大文件分段阅读纪律**：
   - `src/research/graph.py`（约 1817 行）与 `src/mcp/tools.py`（约 638 行）均超过 600 行，修改前务必按行号范围分段读完。

---

## 1. Phase A：完成优化 #2 – #6（纯 `src/` 层，先做并跑通 `make test`）

涉及核心文件：
- `src/mcp/tools.py`
- `src/research/schema.py`
- `src/research/graph.py`
- 单测：`tests/test_mcp_and_skills.py`、`tests/test_research_graph.py`

### 任务 A1（对应优化 #2）：MCP `get_data_catalog` 增强 + 0-Token 自动预喂表结构与样例行

**目标**：落实「查表前先看表结构 + 前 2–3 行样例 + 关联码表」，让 `gather` 写第一条 SQL 前就看清列名、值语言（如台湾英文 MOF 品名）、数值量纲（如 `ports_meta` 已是 0–100 百分数）和编码字典（如 `esr_weekly` 的 `801/401/701`）。

**具体改动**：
1. **`src/mcp/tools.py`（`AtomicToolkit._tool_get_data_catalog`）**：
   - 当调用传入非空 `tables=[...]` 时，在原有 `schemas`（`PRAGMA table_info`）基础上，为每张存在表补充：
     - **`sample_rows`**：只读查询该表最新 **2–3 行**样例（若该表在日期列映射 `FRESHNESS_TABLES` / `_EXTRA_DATE_COLS` 中，可按该日期列 `ORDER BY <date_col> DESC LIMIT 2`，否则 `LIMIT 2`；返回紧凑字典或 `[columns, rows]`，单格长文本截断至约 `80` 字符，且必须经 `EXTERNAL_TEXT_FENCE.sanitize_value(..., max_chars=80)` 消毒防提示词注入）。
     - **`code_maps`**：实时从 `self.tp_root / "config.json"`（单一事实源）读取与请求表直接相关的码表映射，只附加命中的表：
       - `esr_weekly`：`exportsales.commodities`（`801=SOYBEANS, 401=CORN, 701=SORGHUM`）与 `exportsales.countries`（`5700=CHINA, 9990=UNKNOWN`）；
       - `ports_daily` / `ports_meta`：`ports` 清单的紧凑映射（每港仅保留 `id / name / label / region`，避免过长，可控制紧凑格式）；
       - `chokepoints_daily`：`chokepoints`（`name / label`）；
       - `freight_daily`：`freight.indices`（`index_id / col`）；
       - `bond_daily`：`ukrbonds.isins`。
   - 同步更新 `get_data_catalog` 的工具描述文案（标注传入 `tables` 时会返回列结构、样例行与相关码表）。
2. **`src/research/schema.py` & `src/research/graph.py`（0-Token 自动预喂）**：
   - `ResearchState` 新增缓存字段（如 `prefetched_table_context: Annotated[dict[str, Any], ...]` 或字典合并 Reducer），记录已预取的表结构、样例行与码表（跨轮次去重复用）；
   - `node_plan_and_route` 在加载新选中的 Skill 后，从 `skill_catalog` 中读取本次新加载 Skill 声明的 `tables` 字段（去重过滤出真实库表，上限如 10 张），**0-Token 自动调用一次 `tk.call("get_data_catalog", {"tables": new_tables})`**，将 `schemas`、`sample_rows`、`code_maps` 存入 `state["prefetched_table_context"]`；
   - `node_gather_evidence` 将 `prefetched_table_context` 注入初始 `gather_payload`（如 `<table_schemas_and_samples>`），并同步更新 `GATHER_SYSTEM_PROMPT`：
     - 标明已选 Skill 涉及表的列名、样例行与码表已在起手上下文预喂好，无需重调；
     - 若查询清单之外的新表，第一步必须先调 `get_data_catalog(tables=["新表"])` 看结构与样例行后再写 SQL。
   - **重要联动**：`_build_evidence_item` 中 `get_data_catalog` 在 `focused` 模式的截断上限（原 `3600` 字符）须同步放宽至 `8000`–`10000` 字符，确保显式调用时 `schemas + sample_rows + code_maps` 不被截断。

---

### 任务 A2（对应优化 #3）：废除 2000 字静默等距抽样 → 改为「8K–10K 高阈值直通 + 超限显式轮廓提醒」

**目标**：彻底消灭“暗中抽丢关键行/异常毛刺日/最新月份”的问题；95% 正常查询 100% 完整直通，真正超限时透明告知模型让其判断是否写漏过滤条件。

**具体改动（`src/research/graph.py` & `src/research/schema.py`）**：
1. 放宽 `_format_query_rows_excerpt` 的默认 `max_chars`：从 `2000` 提升至 **`9000`**（或可配置常量 `DEFAULT_QUERY_EXCERPT_MAX_CHARS = 9000`，介于 `8000–10000` 之间，确保小于工具层总防爆阀 `16_000`；注意 `_build_evidence_item` 直接消费 `raw_res["rows"]` 不受 `tool_text` 字符截断影响）。
2. **当完整管道表长度 `<= max_chars` 时**：全量返回，一行不丢（若 `truncated_by_db=True`，保留末尾提示 SQLite 已按 `limit` 截断）。
3. **当完整管道表长度 `> max_chars` 时（废除原头/中/尾等距抽样！）**：
   - 返回结构化「**超限轮廓（Profile）**」，包含：
     1. 明确警示头：`⚠️ 查询结果超出单条直通上限({max_chars} 字符，共 {len(rows)} 行 / 约 {len(full)} 字符)，未完整展示！请核实是否漏写筛选条件（如时间窗口/国家/品类过滤），或改用 SQL 聚合 / 分段查询。`
     2. **确定性 0-Token 数据轮廓**：
        - 日期类列（列名含 `date/month/period/week/year`）的 `min ~ max` 范围；
        - 主要数值列的 `min` 与 `max`（尽量附带该极值所在行的标识字段如日期/港口/品名，确保类似 Q1 博斯普鲁斯 `11-29: 1艘` 的异常点绝不被隐藏）；
     3. **前 10 行预览**（严格控制在安全字符预算内）。
4. `EvidenceItem` 可选新增 `is_truncated_profile: bool` 字段；当 `is_truncated_profile=True` 时，在回喂给 `gather` 的 `compact_tool_reply` 中显式包含 `"truncated_profile": true`，便于模型决定是否重查。

---

### 任务 A3（对应优化 #4）：向 `synthesize` 与 `critic_audit` 透传紧凑 `sql` 原文

**目标**：消除 Q4 暴露的“下游看不到 SQL 导致放过 `* 100`、`+0 year` 假同比、6 港写成全国”盲区。

**具体改动（`src/research/graph.py`）**：
1. `_structured_evidences_for_llm`：对 `tool == "query_db"` 的证据条目保留紧凑单行 `"sql"` 字段（将连续空白/换行折叠为单空格，安全上限如 `600` 字符，已经过 `config.redact_secrets` 脱敏）。
2. 更新 `SYNTHESIZE_SYSTEM_PROMPT`：提示在撰写口径与样本范围时，核对每条证据的 `sql` 真实过滤条件（如实际只查了 6 个核心港则不得写成“全国 72 港”）。
3. 更新 `CRITIC_SYSTEM_PROMPT`：在审计维度 1（事实忠实与数字核验）明确加入：**核查 `query_db` 证据的 `sql` 逻辑（时间偏移如 `-1 year` vs `+0 year`、单位换算乘除、过滤条件范围）是否与草稿口径一致**。

---

### 任务 A4（对应优化 #5）：`ResearchState` 全生命周期 0-Token 外部资料去重合并

**目标**：把 `ResearchState` 升级为全生命周期统一外部资料库，不依赖模型服从度，纯 Python 0-Token 杜绝重复前置调用与跨轮重复数据进入下游证据池。

**具体改动（`src/research/schema.py` & `src/research/graph.py`）**：
1. **`ResearchState` 新增去重状态字段（带纯函数 Reducer）**：
   - `tool_fingerprints: Annotated[dict[str, str], merge_dict]`：记录 `normalized_request_key -> ref_id`（例如 `E1`、`prefetched:catalog`、`prefetched:console_snapshot`、`prefetched:schema:ports_meta`）；
   - `result_fingerprints: Annotated[dict[str, str], merge_dict]`：记录 `query_db` 成功返回结果内容哈希（基于规范化 `columns + rows` 值，忽略 SQL 空白与列别名差异）`-> eid`；
   - `seen_text_keys: Annotated[list[str], merge_unique_str_list]`：记录 `search_texts` 已入池的新闻主键（`news:<published>|<title>`）与公告主键（`archive:<source>|<item_key>`）。
2. **调用前指纹拦截（0 LLM 调用、不误杀不同参数）**：
   - `plan_and_route` 预取完成时自动登记指纹：
     - 无参 `get_data_catalog({})` → `prefetched:table_freshness`；
     - 已预喂表的 `get_data_catalog(tables=[...])`（若请求表全部已在 `prefetched_table_context` 中且无 `lookup_term`）→ `prefetched:table_schemas_and_samples`；
     - `get_console_snapshot`（当 `include_changelog_days <= 5` 且仅常规查询）→ `prefetched:console_extremes`；
     - **注意不同参数必须放行**：如 `get_console_snapshot(include_changelog_days=14)`（Q5 体检）、`get_data_catalog(lookup_term="8542")`、`get_data_catalog(tables=["未预喂新表"])`、或同表不同条件的 `query_db`（同比 vs 环比），规范化指纹不同，**100% 正常执行**。
   - `gather_evidence` 执行每条 `tool_call` 前先查 `tool_fingerprints`：
     - 命中时：**不实际执行工具、不扣 `calls_this_round` / `tool_calls_used`、不新增重复 `EvidenceItem` 入 `state["evidences"]`**；
     - 按 OpenAI 协议向 `messages` 回传配对 `role="tool"` 短指针 JSON（约 40–80 字）：`{"ok": true, "deduplicated": true, "ref": "<ref_id>", "note": "该信息已存在于当前会话上下文/证据池，请直接复用，无需重复查证"}`。
3. **返回后按内容去重（解决“换种 SQL 写法查出同一结果”与“跨轮重复新闻”）**：
   - **`query_db`**：执行成功且返回非空行后，对 `(tuple(columns_or_types), rows_values)` 计算确定性 SHA-256 摘要（仅比较行值矩阵，这样即使两句 SQL 别名不同、写法不同，只要查出完全相同的数据行也能识别）；若已命中 `result_fingerprints`，则不追加重复 `EvidenceItem`，回传指向原 `E#` 的短指针。
   - **`search_texts`**：在解析 `news`/`archive` 结果条目后，剔除已在 `seen_text_keys` 中出现过的重复条目，仅保留新增条目进入 `rows_excerpt`（同时更新 `seen_text_keys`）；若命中条目 100% 重复，则标注已全部在历史证据中，不重复撑胖证据池。
   - **安全注意**：保留 `tests/test_research_graph.py` 现有双轮测试预期（确保不同查询/补查仍正常生成新 `E#`，且 `steps` 记录清晰可观测）。

---

### 任务 A5（对应优化 #6）：`gather_evidence → synthesize` 交接便签（Handoff Notes，做法 B）

**目标**：零额外 LLM 调用，把 `gather` 停机步（`tool_calls=[]`）产出的精炼口径与线索便签传给不读 `SKILL.md` 的 `synthesize`。

**具体改动（`src/research/schema.py` & `src/research/graph.py`）**：
1. `ResearchState` 新增 `gather_notes: str`（每轮查证停机时更新为最新精炼便签；或按轮保留带轮次标题的合并便签，总长上限约 `1500` 字符）。
2. 更新 `GATHER_SYSTEM_PROMPT` 第 5 条（收口纪律）：
   - 改为明确要求：所有子问题查证完毕、停止调用工具后，输出一份 **4–6 条精炼交接便签**（禁止撰写完整长篇研报），内容聚焦：① 各子问题对应的 `[E#]`；② 来自 `SKILL.md` 的关键单位/口径/滞后提醒；③ 查证中发现的缺口、0 命中或异常线索。
3. `node_gather_evidence`：当正常停机（`not tool_calls` 且 `content` 非空）时，经 `config.redact_secrets` 与 `EXTERNAL_TEXT_FENCE.sanitize_text`（或脱敏截断至 1500 字）写入返回字典 `"gather_notes"`。
4. `node_synthesize`：若 `state.get("gather_notes")` 非空，注入 `synth_payload["gather_handoff_notes"]`；并在 `SYNTHESIZE_SYSTEM_PROMPT` 显式写明信任红线：
   - `<gather_handoff_notes>` 仅作口径提示与查证线索参考；**所有具体数值必须以 `<evidences>` 原始数据为准、所有校验告警必须以 `<relevant_verify_flags>` 为准（`gather` 未见告警明细），严禁盲抄便签数字**。

---

### Phase A 验证关卡（必须全绿后再进 Phase B！）

1. 在 `tests/test_mcp_and_skills.py` 与 `tests/test_research_graph.py` 补齐 0-Token 单元测试，逐条覆盖 A1–A5：
   - `get_data_catalog(tables=[...])` 返回 `schemas + sample_rows`（验证长文本截断与外部围栏消毒）+ `code_maps`（验证 `esr_weekly` 的 `801/401/701` 与 `ports_meta` 的 72 港区域映射）；
   - `plan_and_route` 0-Token 自动预喂选中 Skill 的表结构与样例行；
   - `_format_query_rows_excerpt`：9000 字符以内全量直通；超出上限时返回显式超限 Profile（含总行数、日期范围、数值 `min/max` 与前 10 行），不再静默等距抽样；
   - `_structured_evidences_for_llm` 保留紧凑单行 `sql`（脱敏且无换行）；
   - `ResearchState` 去重：同参重复调用返短指针且不扣预算、异参调用（如不同表/不同 SQL/14 天 changelog）正常放行、换 SQL 写法查出相同结果行自动去重、`search_texts` 跨轮重叠新闻剔重；
   - `gather_notes` 经脱敏传入 `synthesize`（`<gather_handoff_notes>`）。
2. 执行全量测试：
   ```bash
   make test
   ```
   （如当前容器/环境已安装 `docker/requirements.txt` 且无 Docker daemon，可运行 `python3 -m pytest tests -q`；确认包含 `tests/test_security_hardening.py`、`tests/test_prompt_render.py`、`tests/test_research_graph.py`、`tests/test_mcp_and_skills.py` **全部通过**。）

---

## 2. Phase B：完成优化 #1（`runtime/` 数据底座归一化与大表二级索引）

> **前提**：Phase A 全部单测与回归通过后再开始 Phase B。

涉及核心文件：
- `runtime/skills/kernel/db.py`
- `runtime/skills/src-portwatch/collector.py`（仅当选择更新 `ports_meta` 列时需同步）
- `src/research/skills/china-ports-structure/SKILL.md`
- `src/research/skills/grain-wasde-chain/SKILL.md`
- 单测：新增或扩充 `tests/` 下的 SQLite 归一化/索引/采集回归单测

### 具体设计要求（已规避已知陷阱）

1. **陷阱预警：`collect_ports_meta` 使用 `INSERT OR REPLACE`**
   - [runtime/skills/src-portwatch/collector.py](../runtime/skills/src-portwatch/collector.py) 的 `collect_ports_meta` 执行 `db.upsert_many(conn, "ports_meta", cols, rows)`（`INSERT OR REPLACE`）。
   - **强烈推荐方案（零覆盖风险、最干净）**：
     - 在 `runtime/skills/kernel/db.py` 的 `SCHEMA` 中新增轻量只读维度表 + 视图：
       1. `dim_china_ports(portid TEXT PRIMARY KEY, portname TEXT, label TEXT, region TEXT, role TEXT, grain INTEGER)` — 从 `runtime/config.json` 的 `ports` 幂等同步；
       2. `dim_esr_codes(kind TEXT NOT NULL, code INTEGER NOT NULL, name TEXT NOT NULL, PRIMARY KEY(kind, code))` — 从 `runtime/config.json` 的 `exportsales.commodities`（`kind='commodity'`）与 `exportsales.countries`（`kind='country'`）幂等同步；
       3. 只读视图 `v_china_ports_daily`（`ports_daily JOIN dim_china_ports USING(portid)`，自带官方 `region`、`label`、`role`）与 `v_esr_weekly`（`esr_weekly` 左联 `dim_esr_codes`，自带 `commodity_name`、`country_name`）。
     - 在 `ensure_schema(conn)` 中以纯 Python 标准库（`json`）幂等执行 `sync_reference_dims(conn, cfg_path=...)`（若 `config.json` 存在则刷新两张维度表，不影响历史业务表）。
   - *注*：由于 `dim_china_ports` / `dim_esr_codes` 独立于 `ports_meta`，即使 `collect_ports_meta` 全量 `INSERT OR REPLACE` 也不会抹掉 `region`/`label`；同时检查 `src/tools/query_db.py`、`src/tools/freshness.py`、`src/mcp/tools.py`（`existing_tables` 是否包含 `VIEW`？注意 SQLite `sqlite_master WHERE type='table'` 默认不含 `view`——如需让 `get_data_catalog` 也能展示新表/视图，请一并核查 `src/tools/query_db.py` 的 `existing_tables` 与 `src/research/graph.py` 的 `_EXTRA_KNOWN_TABLES`）。
2. **`ports_daily` 二级索引（解决 Q4 4.14 秒全表扫）**：
   - 在 `runtime/skills/kernel/db.py` 的 `SCHEMA`（或 `ensure_schema`）幂等增加：
     ```sql
     CREATE INDEX IF NOT EXISTS idx_ports_daily_port_date ON ports_daily(portid, date);
     CREATE INDEX IF NOT EXISTS idx_ports_daily_country_date ON ports_daily(country, date);
     ```
3. **修订 `SKILL.md` SQL 模板**：
   - `src/research/skills/china-ports-structure/SKILL.md`：
     - 将易诱发 SQLite `MATERIALIZE` 全表扫的 `WITH bounds AS (SELECT MAX(date) AS d FROM ports_daily) ... FROM ports_daily p, bounds b WHERE p.date > ...` 模板统一改为走主键索引的标量子查询：`WHERE p.date > (SELECT date(MAX(date), '-30 days') FROM ports_daily)`；
     - 示范关联 `dim_china_ports`（或 `v_china_ports_daily`）按官方 `region` 汇总与按 `portid`/`label` 定位港口，明确禁止用 `lat` 纬度手切区域、禁止用不完整英文 `portname IN (...)`。
   - `src/research/skills/grain-wasde-chain/SKILL.md`：
     - 明确写出 `esr_weekly` 品种码（`801=SOYBEANS 大豆 / 401=CORN 玉米 / 701=SORGHUM 高粱`）与 `dim_esr_codes` / `v_esr_weekly` 用法。
4. **不要触碰生产库 `runtime/data/trade_pulse.db`**：
   - 仅在 `tmp_path` 测试库验证全部逻辑；
   - 完成后在回复里说明：下次采集/运行 `db.ensure_schema` 会自动为本地库幂等建索引、同步维度表与视图。

### Phase B 验证关卡

1. 新增 0-Token 单元测试验证：
   - `db.ensure_schema` 幂等建索引（检查 `PRAGMA index_list('ports_daily')`）、幂等同步 `dim_china_ports`（72 港含官方 `region`）与 `dim_esr_codes`（`801/401/701`、`5700/9990`）；
   - `EXPLAIN QUERY PLAN` 验证按标量子查询日期过滤与按 `portid` 查询走索引（`SEARCH` 而非全表 `SCAN`）；
   - 只读 `query_db` 可正常查询 `dim_china_ports`、`dim_esr_codes`、`v_china_ports_daily`、`v_esr_weekly`；
   - `runtime/` 零第三方依赖检查与安全单测全过。
2. 运行全量 `make test` 通过，并同步更新 `docs/RESEARCH_PROGRESS.md` 与 `docs/RESEARCH_OPTIMIZATION_BACKLOG.md` 的完成状态。

---

## 3. 新窗口开场可直接复制的提示词

```text
请先阅读 AGENTS.md、docs/RESEARCH_OPTIMIZATION_BACKLOG.md 和 docs/RESEARCH_HANDOFF_OPT6.md，严格按交接文档执行 6 项优化：
1. 先做 Phase A（优化 #2、#3、#4、#5、#6），补齐 0-Token 单元测试并跑通全量测试（make test 或 pytest）；
2. 确认 Phase A 测试全部通过后，再做 Phase B（优化 #1：数据底座归一化与 ports_daily 二级索引 + SKILL.md SQL 模板修订），补齐单测并跑通全量测试；
3. 严禁修改生产库 runtime/data/trade_pulse.db 与读取 .env，修改完后汇总改动文件、测试结果与是否需要提交。
```
