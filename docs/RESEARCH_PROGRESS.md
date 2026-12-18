# Research Agent 开发进度与会话交接记录

- **分支**：`feat/research-agent`（基于 `main` `fe5ee45`）
- **最近更新**：2026-12-18
- **总体方案**：见 [RESEARCH_AGENT_PLAN.md](RESEARCH_AGENT_PLAN.md)
- **阶段二全生命周期图谱与研读手册**：见 [RESEARCH_GRAPH_LIFECYCLE.md](RESEARCH_GRAPH_LIFECYCLE.md)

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

---

## 2. 实盘基线观测（2026-12-17 · 基准题 1）

- **测试题**：*“最近曼德海峡和博斯普鲁斯海峡通行量处于极端低位，结合航贸运价（BDI/BDTI）与乌克兰主权债走势，这是真实断流风险还是遥测噪音？”*
- **实盘库**：`db-20261217.gz`（本地 `runtime/data/trade_pulse.db`，142MB，已忽略不入库）
- **本地留档位置**（`scratch/` 已忽略，仅存于当前工作区）：
  - 基线研报：`scratch/reports/research-20261217-075419.md`
  - 完整交互 Trace：`scratch/llm-traces/llm-research-20261217.md`（SSE 实测记录从 L872 起）

### 实测前后对比（`glm-5.3-flash`）

| 指标 | 加固前（非流式 90s / 无工具上限） | 加固后（SSE 流式 / `max_tokens=8192` / `max_tool_calls=12`） |
|---|---|---|
| 结果 | 第 6 步 90.35s `ReadTimeout` 失败 | `OK (finish_reason=stop)` 完整出稿 |
| 命中 Skill | 1 个（漏 `policy-sovereign-risk`） | 2/2 精准命中（`maritime-chokepoints` + `policy-sovereign-risk`） |
| 工具调用次数 | 26 次（1 条 SQL 报错，输入 42,618 字） | 12 次（0 报错，输入 26,159 字） |
| 总耗时 | 4m42s（失败） | 2m53s（172.4s，其中末步 SSE 流式稳跑 122.85s / 6,508 out tokens） |
| Token 用量 | 66,935+（末步超时丢账） | 55,051（prompt=45,785 / completion=9,266 / 5 calls） |

### 基线暴露的 4 个核心改进靶点（直接驱动下一阶段设计）

1. **检索无效消耗预算**：用带空格的中文复合词（如 `"曼德海峡 红海"`）调 `search_texts` 触发整串 `LIKE` 0 命中，浪费 2 个工具名额且无自动换词补查机制。
2. **历史窗口对照缺口**：仅对比近 14 天 vs 前 14 天，未自动复核 30 天 vs 去年同期/历史百分位，无法解释控制台“极端低位”标记与 14 天环比走高（+7.3%）之间的表面矛盾。
3. **异常波动未深挖路径**：乌债仅比对了 30 天首尾两点（-12%~-15%），未自动追查逐日曲线排查是否存在单日数据源断点。
4. **Prompt Token 占比高达 83%（45,785 / 55,051）**：单对话历史每步重复重发两份 `SKILL.md` 与原始 JSON，亟需结构化证据池与节点级上下文隔离。

---

## 3. 下一步推进清单（实盘对比验证 → 阶段三评测与速读重构）

1. **实盘 A/B 对比验证（基准题 1、2 及扩充题）**：
   - 使用本地实盘库 `runtime/data/trade_pulse.db` 运行 `make research Q="..." SAVE=1`（新 LangGraph 循环图），与 2026-12-17 单循环 Baseline 逐项对比：Prompt Token 占比、工具调用命中率、30 天历史对照腿/乌债逐日路径完整性、告警披露与总耗时。
2. **阶段三：LLM-as-a-Judge 离线评测、Langfuse 可视化可观测与 `brief.py` 每日速读重构**：
   - 构建 15~20 题评测集 `src/research/evals/questions.json`（覆盖全部 8 个研究专题 Skill）与 `src/research/evals/runner.py`；
   - 接入开源自托管 **Langfuse**（可选本地开发态开启，上报前全量 `redact_secrets` 脱敏），可视化展示 LangGraph 节点流转、局部 `messages`、工具 SQL、Token 瀑布流与 A/B 评测打分对比；
   - 执行单循环基线 vs LangGraph 循环反思架构的量化 A/B 评测并归档；
   - 重构 `src/research/brief.py`（确定性预取 + `max_rounds=1` 轻量生成，修复与 `verifier` 生成 `summary.json` 的执行时序错位）。
