# Research Agent 开发进度与会话交接记录

- **分支**：`main`（已合并 `feat/research-agent`）
- **最近更新**：2026-12-25
- **总体方案**：见 [RESEARCH_AGENT_PLAN.md](RESEARCH_AGENT_PLAN.md)
- **阶段二全生命周期图谱与研读手册**：见 [RESEARCH_GRAPH_LIFECYCLE.md](RESEARCH_GRAPH_LIFECYCLE.md)
- **阶段二 5 题实盘验证与三层问题归因复盘**：见 [RESEARCH_STAGE2_VALIDATION.md](RESEARCH_STAGE2_VALIDATION.md)
- **Q1–Q5 深度复盘沉淀的 6 项架构优化备忘**：见 [RESEARCH_OPTIMIZATION_BACKLOG.md](RESEARCH_OPTIMIZATION_BACKLOG.md)

---

## 1. 已完成改动清单

### 1.1 LLM 协议层与流式容错（`src/llm/provider.py`）
- **`finish_reason` 透传**：`_parse_tool_message` 提取 `choices[0].finish_reason`，使上层能准确区分正常结束（`stop`）与输出长度截断（`length`）。
- **异常路径 Token 记账修复**：`_parse_json_response`、`_parse_tool_message`、`_consume_sse_response` 在 HTTP 200 正文解析抛异常时，将已解析的 `usage` 附着在 `_partial_usage` 上由 `_run_chat_loop` 补记，避免已扣费调用漏账。
- **SSE 流式 Tool-Calling 支持**：新增 `_consume_sse_tool_response` 与 `call_openai_tools(stream=True)`，按 `delta.tool_calls[i].index` 分片拼装并发 `tool_calls`，实时收集 `reasoning_content`、`content`、`finish_reason` 与 `usage`，并兼容非流式 JSON 网关回退。
- **断流半成品上抛**：`_run_chat_loop` 最终抛出 `RuntimeError` 时保留 `_error_kind`、`_partial_content`、`_partial_reasoning`，供上层会话做断流自愈。
- **多轮完整 Trace 留档**：新增 `_format_tool_messages_for_trace`，使 `scratch/llm-traces/llm-research-*.md` 完整记录每步发送给模型的 `user` / `assistant` / `tool` 中间上下文（单条消息超 4000 字截断并全量脱敏）。

### 1.2 研究引擎与可观测轨迹（`src/research/agent.py`、`src/cli.py`）
- **默认 SSE 流式 + 安全成本封顶**：`ResearchSession` 默认 `stream=True`、`max_tokens=8192`（锁死单次调用最坏输出成本上界，传 `None` 或 CLI `--max-tokens 0` 可放开），支持透传 `extra_body` / `reasoning_effort`（默认不改动思考强度）。
- **全局工具调用硬预算**：新增 `max_tool_calls=12`（CLI `--max-tool-calls`），防止单步发散并发打爆上下文；单步内超预算的 `tool_calls` 不实际执行，但仍按 OpenAI 协议回传配对的 `role=tool` 提示，避免 HTTP 400。
- **两类异常单次自愈（绝不静默伪装成功）**：
  1. **长度截断 / 空正文自愈**：识别 `not content` 或 `finish_reason == "length"`；尚未查工具且有步数额度时保留工具权限重试，已有工具数据时关闭工具并临时解除 `max_tokens` 收口；补救后仍失败则如实返回 `ok=False` 且不污染 `self.messages`。
  2. **网络超时 / 流式断连自愈**：若已有工具数据或已收到流式半成品，在 `agent.py` 上层捕获网络断流并触发最多 1 次重试，将脱敏后的 `partial_content` 或 `partial_reasoning` 草稿片段注入恢复提示（保持原 `max_tokens` 封顶与原思考强度不变）。
- **增强轨迹与落盘**：`_summarize_tool_result` 与 `save_research_report` 记录每步耗时、返回行数/命中数、结束状态及完整 SQL 代码块（全量脱敏）；失败轮次在 `save_report=True` 时也落盘诊断轨迹；CLI 在 `stderr` 输出耗时、工具数、Skill 与 Token 汇总。

### 1.3 回归单测与验证状态
- 新增 8 个 0 Token 单测覆盖上述全部路径（`tests/test_llm_trace.py` +1、`tests/test_mcp_and_skills.py` +7）。
- 全量容器回归：`make test` → **`162 passed, 2 skipped`**。

### 1.4 阶段二：LangGraph 5 节点研究循环图与混合 Critic（2026-12-18 完成代码与 0-Token 回归）
- **`src/mcp/tools.py` 多关键词文本检索增强**：`_split_search_terms` 保留纯英文短语完整匹配，同时对中文空格多词（如 `"曼德海峡 红海"`）与显式分隔符（`红海|Red Sea|Bosphorus`）拆分为参数化 `OR` 查询，直击基线 0 命中浪费预算痛点。
- **`src/research/schema.py` 数据契约与 Reducer**：定义 `EvidenceItem`（`E1/E2...` 结构化证据）、`PlanOutput`、`CriticResult`、`NodeTraceItem` 与 `ResearchState`（含 `merge_evidences`、`merge_skill_cache`、`merge_usage_totals` 等纯函数 Reducer），并提供 `validate_research_plan` / `validate_critic_output` 自愈 JSON 校验器。
- **`src/research/graph.py` 5 节点有状态循环图**：
  - `plan_and_route`：首轮 0-Token 确定性预取轻量 Skill 目录、表新鲜度、`cross_verify` 告警与盘面极端摘要，按需拆解子问题并去重缓存加载 1~2 个核心 Skill；第 2 轮起聚焦 `critic_feedback` 精准补查。
  - `gather_evidence`：仅持有已加载 `SKILL.md` 与当前待查子问题，通过 4 个只读数据工具执行受控查询（多轮预留补查工具配额、保留 SSE 流式与截断/断流单次自愈），结果压缩为紧凑管道表/围栏文本并编入 `E1/E2...` 证据池。
  - `synthesize`：彻底隔离 `SKILL.md` 模板与原始工具历史，仅消费结构化 `evidences`、相关表滞后与相关性过滤后的 `verify_flags`，强制输出 `[E#]` 引用与口径/告警说明。
  - `critic_audit`：0-Token 确定性硬规则（空证据、空草稿、0 命中未换词、漏引/虚构 `[E#]`、漏披露相关 `cross_verify` 告警、多源未标日期）+ LLM Critic 深度审计（历史对照腿、逐日断点与事实忠实度），判定 `revise` 时在未达轮次/预算上限前循环回 `plan_and_route`。
  - `finalize`：确定性拼接最终研报、`E1/E2...` 证据溯源附录，并在触发 `max_rounds` / `max_tool_calls` 熔断时显式追加「审校熔断与局限性说明」。
- **CLI 与报告落盘接入（`src/research/agent.py`、`src/research/__init__.py`、`src/cli.py`、`Makefile`）**：`research` 默认启用 `--engine graph --max-rounds 2`（支持 `--engine loop` 回退单循环对比，支持 `make research Q="..." SAVE=1 ENGINE=graph|loop ROUNDS=2`），`stderr` 实时输出 `[plan R1] → [gather R1] → [synthesize R1] → [critic R1] → [finalize]` 进度，落盘报告增补节点流转轨迹与 Critic 审校表。
- **0-Token 回归单测（`tests/test_research_graph.py`，+9 项）**：覆盖 Reducer/校验器、多词文本检索、双轮返工与上下文隔离断言、`max_rounds` 与 `max_tool_calls` 双熔断、确定性 Critic 规则、截断/断流自愈、只读 SQL/外部围栏/脱敏边界及 CLI 进度输出。全量 `make test` 通过（**`171 passed, 2 skipped`**）。

### 1.5 阶段二实盘 5 题验证与逐题巡检调优（2026-12-22 完成，阶段二闭环）
在实盘库（`runtime/data/trade_pulse.db`，2026-12-21）上跑通覆盖全部 8 个研究 Skill 的 5 道基准/扩充题，每题结束后逐份拆解 Trace 并落地修复（全量回归 `make test` → **`173 passed, 2 skipped`**）：
- **程序底座修复（模型无关的长期资产）**：
  - `src/mcp/tools.py`：`_split_search_terms` `max_terms` `6 → 18`（修复长多词 OR 静默截掉后半段关键词导致 0 命中）；`_EXTRA_DATE_COLS` 补 `llm_extract_log: checked_at`；说明 `source="archive"` 仅存韩/越官方公告。
  - `src/llm/provider.py`：`call_openai_json` 遇到空正文时自动解除 `max_tokens` 并追加精简重试反馈（根治思考模型撞墙 3 次相同重试）；`call_openai_tools` SSE 总时长上限对齐至 `600s`（空闲读超时保持 `90s`）。
  - `src/research/graph.py`：`get_data_catalog(tables/lookup_term)` 优先序列化 `schemas` 与 `dictionary_matches` 防被 32 表清单截断；修复 `_filter_relevant_verify_flags` 防 `get_console_snapshot` 放行无关模块告警；压缩 Google News 超长跳转 URL；`_extract_tables_from_sql` 补齐审计/辅表白名单；确定性硬规则对已用 `>=4` 个 OR 宽词仍 0 命中不再误打回；R2 `synthesize` 失败优雅降级保留 R1 有效草稿；预取 `summary.anomalies` 关键分位与同比减少 `gather` 冗余查元数据。
- **思考模型参数与节点分层适配（换模型可配）**：
  - `DEFAULT_MAX_TOKENS` 升至 `12288`，`synthesize` 安全封顶 `24576`，`critic` 不再被 `4096` 硬截死；
  - 针对默认开启无限思考的模型，在 `graph.py` 启用节点级默认 `reasoning_effort="low"`（Z.ai 实测仅支持 `low`/`high`/`max`，传不支持值时由 `provider.py` 自动剥离重试；用户显式传 `--reasoning-effort high` 可一键切深度模式）。
- **SOP/知识库口径补齐**：
  - `eastasia-supply-chain` & `eastasia-destination-collapse`：补明 `tw_item`/`tw_item_partner` 的 `item` 列存英文 MOF 原名、`korea_flash` 无 `semis_yoy`、`korea_kcs_item` 金额列为 `usd`。
  - `china-ports-structure`：补明 `ports_meta` 的 `share_country_maritime_*` 已是 `0–100` 百分数，严禁再乘 100。
  - `data-quality-health-audit`：补明 `cross_verify` 无 `table_name` 列与 `korea_flash` 百万美元口径。

### 1.6 Q1–Q5 深度复盘 6 项架构优化（2026-12-23 完成 Phase A + Phase B）
按 [RESEARCH_OPTIMIZATION_BACKLOG.md](RESEARCH_OPTIMIZATION_BACKLOG.md) 分两阶段落地全部 6 项优化，全量 0-Token 回归 **`181 passed, 2 skipped`**：
- **Phase A（纯 `src/` 层，优化 #2–#6）**：
  - **#2 表元数据增强与 0-Token 预喂**：`src/mcp/tools.py` 的 `get_data_catalog(tables=...)` 同步返回最新 2 条围栏消毒/先脱敏再截断的 `sample_rows` 与实时读取 `runtime/config.json` 的 `code_maps`（ESR 品种/国别码、中国 72 港官方区域、海峡/运价/乌债/PSD），保持 MCP 6 工具总数不变；`plan_and_route` 0-Token 按新加载 Skill 声明的 `tables` 自动预喂 `<table_schemas_and_samples>` 至 `gather_evidence`，并将 `focused` 截断上限同步放宽至 `9000` 字符。
  - **#3 废除 2000 字静默等距抽样**：`_format_query_rows_excerpt_info` 直通上限提升至 `DEFAULT_QUERY_EXCERPT_MAX_CHARS = 9000`；超出上限时不再静默丢行，改返显式警示 + 0-Token 数据轮廓（总行数、日期范围、数值 `min/max` 附异常行定位标签、前 10 行预览）并透传 `truncated_profile=true`。
  - **#4 下游透传紧凑 SQL 原文**：`_structured_evidences_for_llm` 对 `query_db` 保留脱敏/消毒后的单行 `sql`（上限 600 字），并同步更新 `SYNTHESIZE_SYSTEM_PROMPT` 与 `CRITIC_SYSTEM_PROMPT` 核查 SQL 时间偏移、单位换算与 `WHERE` 过滤范围。
  - **#5 `ResearchState` 全生命周期 0-Token 去重合并**：新增 `tool_fingerprints`、`result_fingerprints`、`seen_text_keys` 纯函数 Reducer；调用前拦截已预取元数据与同参重调（不扣预算、不增 `E#`、异参 100% 放行），返回后对 `query_db` 按 `(tables, rows)` SHA-256 去重映射原 `E#`，对 `search_texts` 按新闻/公告主键剔重合并。
  - **#6 `gather → synthesize` 交接便签**：`GATHER_SYSTEM_PROMPT` 规范停机输出 4~6 条交接便签，经脱敏与围栏消毒后写入 `gather_notes` 并以 `<gather_handoff_notes>` 传给 `synthesize`，明确“数值以 `<evidences>` 为准、告警以 `<relevant_verify_flags>` 为准”信任红线。
- **Phase B（`runtime/` 数据层 + SOP 模板，优化 #1）**：
  - **维度表与只读视图归一化**：`runtime/skills/kernel/db.py`（保持纯标准库零三方依赖）新增 `dim_china_ports`（72 港官方 `region`/`label`/`role`/`grain`）、`dim_esr_codes`（`801/401/701` 与 `5700/9990`）及只读视图 `v_china_ports_daily`、`v_esr_weekly`，在 `ensure_schema` 中幂等调用 `sync_reference_dims` 与 `runtime/config.json` 同步（独立于 `ports_meta`，不受全量 `INSERT OR REPLACE` 覆盖影响）。
  - **`ports_daily` 二级索引**：幂等创建 `idx_ports_daily_port_date(portid, date)` 与 `idx_ports_daily_country_date(country, date)`，`EXPLAIN QUERY PLAN` 单测验证标量子查询与按港/按国过滤均走索引 `SEARCH`。
  - **只读工具与 SOP 模板联动**：`src/tools/query_db.py` 新增 `existing_views`，`get_data_catalog` 暴露 `views` 并支持探测视图列结构与样例行；修订 `china-ports-structure/SKILL.md`、`grain-wasde-chain/SKILL.md` 与 `maritime-chokepoints/SKILL.md`，全面改用走索引标量子查询及归一化视图。
  - **6 项优化后 Q1–Q5 隔离副本实盘复测（2026-12-23）**：5/5 全通、0 截断、0 断流，总耗时由 **856.0s 降至 599.9s（-29.9%）**（Q2 提速 3.8×、Q4 由 R2 收敛为 R1 提速 38% 且 107 万行港口 SQL 从 4.14s 压至 0.01–0.10s）；Q1 博斯普鲁斯 11-29/30 毛刺、Q2 列名/115 行全保留、Q3 `701=SORGHUM`、Q4 官方 5 区域/72 港/`10.44%` 量纲/SQL 窗口审计、Q5 零错全量明细均一次达成（详录见 [RESEARCH_STAGE2_VALIDATION.md](RESEARCH_STAGE2_VALIDATION.md) §5）。
  - *(注：本次未触碰生产库 `runtime/data/trade_pulse.db`，下次采集或运行 `db.ensure_schema` 时将自动幂等建索引并同步维度表与视图。)*

### 1.7 阶段四收口：唯一容器沙盒实测、Critic 能力地图与自适应交错思考（2026-12-24）
- **AST 全面退役与 `code-sandbox` 唯一后端收口（`d909efb`）**：删除 `src/research/safe_calc.py`、`AstSubprocessBackend` 与 `TPA_CALC_BACKEND` 双开关；统一 3 处重复递归脱敏消毒函数至 `src/codeagent/profile.py`；将 `code-sandbox` 调优至 `cpus: 2.0`、`DEFAULT_TIMEOUT_S=25s`（上限 `45s`）、`LOKY_MAX_CPU_COUNT=1`、`CodeBudget(exec_timeout_s=25s, wall_timeout_s=150s)`。实盘复杂 ML 题（台股前 100 营收公司 K-Means K=3 + Silhouette + 5 折分层 CV 逻辑回归）**1/1 一次通过、总耗时 101.66s、96,767 Token**（对比旧 AST 0/7 失败、924.05s、423,221 Token）。
- **Critic 全局能力地图 + SQL 陷阱审计 + 并行批查（`8bea836`）**：向 `critic_audit` 注入轻量 `loaded_skills`、`unloaded_skills`（仅名称/简介/表名）与 `available_tables`（零 `ResearchState` 膨胀），使 Critic 精准区分「选错 Skill 导致的假缺数（打回 R2 补载）」与「真·库外缺数（R1 直接放行）」；`CRITIC_SYSTEM_PROMPT` 新增 SQLite 漏 `GROUP BY` 静默汇总与 Top-N 辅查范围对齐检查；`GATHER_SYSTEM_PROMPT` 新增同回合并发只读批查指引。
- **自适应交错思考（`reasoning_content` 同周期透传 + HTTP 400 降级缓存）**：`src/llm/provider.py` 新增 `build_assistant_tool_message` 与线程安全进程级兼容性缓存 `_NO_REASONING_INPUT_TARGETS`——思考模型在 `gather_evidence` / `synthesize` / `critic_audit` 及 `codeagent._node_generate` 工具循环内自动保留 `reasoning_content` 保持排错连贯，出节点/子图立即销毁防上下文污染；非思考模型零改动；对拒收输入 `reasoning_content` 的网关遇 HTTP 400/422 自动剥离重试并在成功后缓存跳过。
- **代码去重与全仓文档对齐**：删除已完成的一次性交接稿 `docs/RESEARCH_HANDOFF_OPT6.md`；在 `src/research/graph.py` 抽出 `_has_twse_table` 与跨 3 节点复用的 `_run_and_record_calc_call`；在 `src/codeagent/graph.py` 合并 `_node_generate` 5 处工具拒收分支（同时修复 `bad_args`/`unknown_tool`/`empty_code` 未重置 `no_tool_streak` 的边界问题）；`src/codeagent/errors.py` 清除旧 AST 报错正则并升级 CPython `AttributeError` 模块属性近似名推荐；全面对齐 `AGENTS.md`、`README.md`、`.env.example` 与 `docs/*.md`（含修正 `RESEARCH_GRAPH_LIFECYCLE.md` 全部行号锚点）。全量回归 `make test` → **`282 passed, 3 skipped`**。

---

## 2. 实盘基线观测与阶段二 5 题实测汇总

### 2.1 基准题 1 四版本演进对比（`glm-5.3-flash`）

- **测试题**：*“最近曼德海峡和博斯普鲁斯海峡通行量处于极端低位，结合航贸运价（BDI/BDTI）与乌克兰主权债走势，这是真实断流风险还是遥测噪音？”*

| 版本 | 引擎 / 轮次 | 总耗时 | Token（prompt / out / total） | 工具数 | 核心观测 |
|---|---|---:|---|---:|---|
| 阶段一加固前（12-17） | `loop` / 失败 | 282s | 66,935+（丢账） | 26 | 第 6 步非流式 90s 超时失败 |
| **阶段一 Baseline（12-17）** | `loop` / 1 轮 OK | **172.4s** | 45,785 / 9,266 / **55,051**（Prompt 83.2%） | 12 | 仅 14 天环比；中文新闻 0 命中无事件锚；无 `[E#]` 溯源 |
| 阶段二首跑（12-22 调优前） | `graph` / R1 OK | 722.7s | 71,299 / 41,376 / 112,675 | 10 | 30 天+去年同期+新闻锚，但暴露 `max_terms=6` 与 `critic 4096` 失败 3 次 |
| 阶段二中版（深度思考 R2） | `graph` / **2 轮 pass** | 1549.9s | 125,863 / 92,417 / 218,280 | 15 | 首次跑通 2 轮反思；挖出 11-29 毛刺、乌债 2029D 报价冻结与 14 条黑海新闻 |
| **阶段二终版（全调优默认档）** | `graph` / **1 轮 pass** | **73.2s** | 42,863 / 3,496 / **46,359** | **7** | **比 Baseline 快 2.35× 且省 16% Token**；0 报错 0 截断，12 条新闻锚 + `[E1..E5]` 完整溯源 |

### 2.2 阶段二 5 题实盘全覆盖验收（覆盖全部 8 个研究 Skill，2026-12-22）

| 题号 | 专题与激活 Skill | 引擎 / 轮次 / 状态 | 耗时 | Token（in / out / total） | 实盘亮眼验证点与巡检收获 |
|---|---|---|---:|---|---|
| **Q1** | 海峡 × 运价 × 乌债（`maritime-chokepoints`, `policy-sovereign-risk`） | `graph` R1 `pass`（终版） | **73.2s** | 42,863 / 3,496 / **46,359** | 12 条黑海/康斯坦察/白俄走廊新闻锚 + 滞后/BDI `mismatch` 披露；调优前中版曾触发 R2 反思并暴露 7 处底座/思考上限问题 |
| **Q2** | 东亚半导体 × AI 硬件链（`eastasia-supply-chain`, `eastasia-destination-collapse`） | `graph` R1 `pass`（修后） | **382.5s** *(synth 仍退回 high 占 336s；其余 3 节点共 45s)* | 50,864 / 21,164 / **72,028** | 精准拆出台湾 ADP `-18.5%`（非美 `-41.5%` vs 美国 `-3.7%`）、IC 加速至 `+55.7%`、韩国日均同比 `+95.4%` 日历效应；暴露 `get_data_catalog` 截断、`tw_item` 英文名与 Z.ai 不支持 `medium` |
| **Q3** | 粮食库存时钟 × 对华采购链（`grain-wasde-chain`, `global-grain-stocks-clock`） | `graph` **R2 `pass`** | **151.3s** | 88,820 / 8,110 / **96,930** | **教科书级 Critic 拦错**：R1 草稿把玉米消费下修写反成上修、小麦(107)误标玉米，被 `critic R1` 15s 精准打回 R2 全部修准 |
| **Q4** | 中国 72 港分化 × 运价（`china-ports-structure`, `maritime-chokepoints`） | `graph` **R2 `pass`** | **178.8s** | 84,700 / 8,796 / **93,496** | R1→R2 补齐海峡三窗对照腿并核查 BDI/BDTI 逐日路径；主动发现 `ports_meta` 份额列已是 `0–100` 百分数，推动补齐 SOP |
| **Q5** | 全平台数据健康体检（`data-quality-health-audit`） | `graph` R1 `pass` | **70.2s** | 42,652 / 3,251 / **45,903** | 精准定位唯一超期 `freight_daily`、`cross_verify` 分布及 Token 空值断点；推动补齐 `llm_extract_log` 识别与日期列 |

*(注：本地实盘留档均位于已忽略的 `scratch/reports/research-20261222-*.md` 与 `scratch/llm-traces/llm-research-20261222.md`。)*

---

## 3. 阶段三完成归档与下一步清单（→ 阶段五 Langfuse → 阶段六 RAG → 阶段七 Memory → 阶段八 RSI）

1. **阶段三：V2 零主观打分离线评测、A/B 验收、`loop` 退休与确定性防线/沙盒计算升级（2026-12-23 完成闭环）**：
   - [x] 完成 18 题标准评测集 `src/research/evals/questions.json`（`seed5` 原 Q01–Q05、`seed` Q01–Q06 覆盖全 9 技能、`full` Q01–Q18）及 V2 零主观打分运行器 `src/research/evals/runner.py`（轨迹 Recall/Precision/F1 + CoT-First 事实账本/二元 Checklist/硬封顶 + `--atomic-judge` + `--pairwise` 双向 Swap-Testing + 跨家族独立裁判 + `pass@k`/`pass^k` + 真匿名盲审 Cohen's Kappa 校准）。
   - [x] **实盘 `loop` vs `graph` A/B 验收（冻结只读快照 `scratch/eval_snapshot_ro.db`，`SUITE=seed` 6 题覆盖全 9 技能，独立跨家族强裁判逐字对照库表核查）**：
     - **双向 Swap-Testing 胜负**：`graph` **5 胜 0 负 1 平（Q05）**，位置一致率 **100%**；
     - **核心指标对比（`loop` → `graph`）**：Skill F1 `77.8% → 91.7%`（+13.9%）、核心表覆盖 `91.7% → 95.8%`、工具报错率 `3.5% → 2.1%`、事实支持率 `75.0% → 87.5%`、零冲突率 `16.7% → 50.0%`（+33.3%）、二元采分点 `54.2% → 79.2%`（+25.0%）、确定性客观达成率 `48.0% → 70.8%`（+22.8%）、严格达标率 `task_pass` `0.0% → 50.0%`（3/6 达标）。
   - [x] **正式退休并删除旧版单循环 `loop` 引擎**：精简 `src/research/agent.py`（仅留共享结果结构与报告落盘辅助）、`src/cli.py`、`Makefile` 与 `src/research/evals/runner.py`（A/B 对比全面聚焦 `graph` 的多模型/多配置对比）。
   - [x] **确定性防线升级（零 `SKILL.md` 补丁）与 CodeAgent 风格双层沙盒计算**：
     - **官方超期状态直出**：`src/tools/freshness.py:evaluate_all` 与 `src/mcp/tools.py:get_data_catalog` 对全受控表直接输出 `age_days`/`max_age_days`/`stale`（并修复 `partner_monthly:VN` 分片归属），`graph.py` 0-Token 预取并注入 `<table_freshness_status>`；
     - **视图免换算列**：`runtime/skills/kernel/db.py` 的 `v_esr_weekly` 增补 `net_sales_wan_t`/`weekly_exports_wan_t`/`outstanding_wan_t`/`accum_exports_wan_t`（万吨）并支持存量库 `ensure_schema` 幂等升级（零三方依赖）；
     - **0-Token 确定性 Critic 守门**：`_run_deterministic_critic` 新增 `freshness_false_stale_guard`（拦截误报非超期表为 STALE）与 `inline_pct_change_arithmetic_guard`（拦截正文内联 `A → B (±X%)` 明显心算误差）；
     - **早期双层 AST 沙盒（`src/research/safe_calc.py`，已于阶段四正式退役删除）**：阶段三曾作为过渡方案落地，后在阶段四被物理隔离断网容器 `code-sandbox` 全面替代并清除。
2. **阶段四（原里程碑 5，提前执行）：独立 CodeAgent 计算演进（5.1a + 5.1b 多节点共享 + 5.4 `code-sandbox` 容器沙盒已于 2026-12-24 落地，AST 后端已正式退役删除，设计见 [CODEAGENT_DESIGN.md](CODEAGENT_DESIGN.md)）**：
   - [x] **5.1a 独立包 `src/codeagent/`**：5 节点私有 `StateGraph(checkpointer=False)`（`prepare → generate → execute → validate → finalize`），`SandboxBackend`/`ExecOutcome` 协议、严格 `result` 通道与运行期行号、`abort_task` 0-Token 反作弊、细粒度错误指纹、全链路墙钟 `deadline` 联动、`seed_code` 快速通道、私有脱敏 trace 与通用挂载助手（`calc_tool_schema` / `handle_calc_tool_call`）；新增 0-Token 单元测试（`tests/test_codeagent.py`）与安全对抗回归（`tests/test_security_hardening.py`）。
   - [x] **5.1b 研究图薄适配层、多节点共享与防接力死磕护栏（`src/research/code_tasks.py`）**：以 `run_calc_task` 统一开放给 `gather_evidence`、`synthesize`（最多 2 次补算新增 `E#`）与 `critic_audit`（最多 1 次独立复算不污染 `evidences`，且强制保留末尾 `tools=[]` 轮次防 JSON 失败）；`ResearchState` 零新增字段（失败签名防死磕、同数据集跨节点失败冷却护栏、委托上限与失败披露全部复用 `tool_fingerprints`），失败不生成 `E#` 且不泄露失败脚本，支持 `transform` 输出注册入 `evidence_datasets` 链式复用。
   - [x] **5.4 唯一计算后端：断网科学计算容器（`code-sandbox` + `DockerSandboxBackend`）与 AST 退役**：落地 `docker/Dockerfile.sandbox`（Python 3.12 + `numpy`/`pandas`/`scipy`/`scikit-learn`/`statsmodels`）、自包含纯标准库 RPC 服务端 `src/codeagent/sandbox_server.py`（Bearer Token fail-closed + 每请求短命 `python3 -I` 零密钥 worker + `RLIMIT_CPU/FSIZE` + 墙钟强杀 + `strict_result`）与客户端 `src/codeagent/docker_backend.py`；`compose.yaml` 演进为四容器物理隔离（`code-sandbox` 仅接 `internal: true` 的 `sandbox-net`、与 `skill-runner` 隔离、零卷/零密钥/`read_only: true`/`cap_drop: ALL`/`pids_limit`/`mem_limit`）；全面删除 `src/research/safe_calc.py`、`AstSubprocessBackend`、`TPA_CALC_BACKEND` / `--calc-backend` 双开关与 `make research-sandbox`，统一由 `make research` / `make eval` 自动拉起并回收 `code-sandbox`，不可用时严格 fail-closed 绝不降级；并取消原 5.2 AST 表格算子计划。
   - [ ] **5.3（后续）**：计算专项评测集（基于 `code-sandbox` 实盘验收与 A/B 对比）。
3. **阶段五（原里程碑 4，进行中，详见 [TODO_LANGFUSE.md](TODO_LANGFUSE.md)）：Langfuse v4 开源自托管可观测与评测可视化看板**：
   - 已迁移至官方 `langfuse` Python SDK（v5 / OpenTelemetry 原生）薄适配层（`mask` + `mask_otel_spans` 纵深 `redact_secrets` 脱敏、默认关闭零开销、strict fail-open）、V2 评测 Dataset/Scores 联动与本地首条含 CodeAgent 的实盘 Trace 跑通；待完成 Step 5 界面精读、可选单题 `eval` 体验与文档收口。
4. **阶段六（新增，先于 Memory）：Hybrid RAG 混合文本检索与召回评测**：
   - 结构化时序表与 23 份 `SKILL.md` 继续保持确定性 SQL 与词法渐进式披露；针对 `tw_revenue_monthly.remark` 等非结构化长尾文本升级 `search_texts` 为 `SQLite FTS5 BM25 + 向量语义检索 + 元数据过滤 + RRF 重排`，配套 `Recall@K` / `MRR` 离线评测并全程接入 Langfuse 观测。
5. **阶段七（新增，复用阶段六 RAG 底座）：基于 LangGraph 的分层 Memory 记忆管理体系**：
   - 基于 LangGraph `Checkpointer`（短期多轮续研 + 长对话 Compaction）与 `BaseStore`（长期异步 `Extract → Retrieve → Consolidate`、`ADD/UPDATE/DELETE/NOOP` 冲突消解、`valid_from/valid_to` 时效轨迹、`(tenant_id, user_id, memory_type)` 存储层硬隔离、可遗忘治理），配套 LongMemEval 思路冲突/误记离线评测与 Langfuse 追踪（同时保持 `src/codeagent/` `checkpointer=False` 物理隔离）。
6. **阶段八（原阶段六，顺延）：受控离线 RSI（递归自我改进）演化闭环**：
   - 复用阶段三/四 V2 客观评测、阶段五 Langfuse 沉淀的 `Train / Holdout` 题库及阶段六/七检索与记忆观测信号，按「Skill 检索与路由（第 1 层）→ MCP 工具描述（第 2 层）→ 受控 `SKILL.md` 精炼（第 3 层）」离线演化候选补丁，严格经 `make test` + 盲测 `Holdout` + 跨模型回归 + 人工 PR 审阅合入，严禁在线自改。
