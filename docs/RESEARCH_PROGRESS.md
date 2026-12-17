# Research Agent 开发进度与会话交接记录

- **分支**：`feat/research-agent`（基于 `main` `fe5ee45`）
- **最近更新**：2026-12-17
- **总体方案**：见 [RESEARCH_AGENT_PLAN.md](RESEARCH_AGENT_PLAN.md)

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

## 3. 下次会话直接续接清单（阶段二：LangGraph 有状态循环图）

下次开启新会话后，先核对分支与环境（`git branch --show-current` 应在 `feat/research-agent`；若新环境无本地库则执行 `make restore-db`），然后按以下顺序推进：

1. **设计并评审 `src/research/schema.py`**：
   - 定义 `EvidenceItem`（`id` / `tool` / `query` / `as_of_date` / `row_count` / `summary` / `rows_excerpt` / `is_error`）、`CriticResult` 与 `ResearchState`（含 LangGraph Reducer、预算计数器与轮次上限）。
   - 敲定节点间上下文隔离策略：`plan_and_route` 持轻量 Skill 目录 → `gather_evidence` 持已加载 `SKILL.md` → `synthesize` / `critic_audit` 仅读结构化 `evidences` 与元数据，剥离冗余 SQL 模板与原始工具噪点。
2. **实现 `src/research/graph.py`（5 节点循环图）**：
   - `plan_and_route`：问题拆解为 `sub_questions` + 检索并去重加载 1~2 个核心 Skill；接受来自 `critic_audit` 的 `critic_feedback` 做精准补查规划。
   - `gather_evidence`：围绕待查 `sub_questions` 执行受控只读工具调用（复用现有 SSE 流式与自愈能力），产出结构化 `EvidenceItem`（`E1/E2...`）。
   - `synthesize`：基于 `evidences` 起草带 `E1/E2...` 溯源编号与各表截止日期的中文研报。
   - `critic_audit`：**确定性规则前置校验 + LLM Critic 审计**（检查空证据、0 命中检索、`cross_verify` 告警遗漏、跨表滞后未声明、关键对照腿缺失与无证据数字）。
   - `finalize`：输出带 SQL/证据溯源附录的最终研报，并在触发 `max_rounds` / `max_tool_calls` 熔断时显式标注局限性。
3. **补齐 0 Token 状态图单测与 CLI 接入**：
   - 覆盖“首轮证据缺口 → Critic `revise` → 第 2 轮精准补查 → `pass`”、超轮次安全熔断及安全围栏不回退；
   - 在 `src/cli.py` 输出节点流转进度（如 `[plan] → [gather] → [synthesize] → [critic: revise] → ...`），用基准题 1 与 2026-12-17 Baseline 做逐项对比。
4. **后续工作（阶段三）**：构建 15~20 题评测集与 `src/research/evals/runner.py`（LLM-as-a-Judge A/B 评测），并按需重构 `src/research/brief.py`（修复与 `verifier` 的时序错位，改为确定性预取 + 轻量生成）。
