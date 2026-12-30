# Research Agent LangGraph 生命周期与设计

> 关联文档：[系统架构](ARCHITECTURE.md) ｜ [CodeAgent 设计](CODEAGENT_DESIGN.md) ｜ [Qdrant Hybrid RAG](RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md) ｜ [Langfuse 部署](LANGFUSE_SETUP_GUIDE.md)

## 1. 调用链路与 5 节点拓扑（`src/research/graph.py`）

- **外层入口**：`src/cli.py:cmd_research` 初始化 `AtomicToolkit`（轻量扫描 `SKILL.md` 元数据）→ `run_research_graph()` 编译 5 节点 `StateGraph(ResearchState)` 并执行 `graph.invoke(init_state)` → 脱敏打包 `ResearchTurnResult`（`SAVE=1` 落盘 `scratch/reports/research-*.md`）。

```mermaid
flowchart LR
    S(("START")) --> P["plan_and_route\n0-Token 预取 + 规划 + 按需加载 Skill"]
    P --> G["gather_evidence\n并发只读工具 + run_calc_task"]
    G --> Y["synthesize\n证据汇总 + 按需补算 (≤2次)"]
    Y --> C["critic_audit\n8 条硬规则 + LLM 审校 (+按需复算 ≤1次)"]
    C -->|"revise 且 round < max_rounds 且 used < budget"| P
    C -->|"pass 或触发双熔断"| F["finalize (0-Token)\n熔断披露 + 证据溯源附录"]
    F --> E(("END"))
```

## 2. `State` 与局部 `messages` 隔离

- **全局 `ResearchState`（`src/research/schema.py`）**：跨节点、跨轮次持久保存结构化业务状态（`question`、`loaded_skills`、`evidences`、`evidence_datasets`、`verify_flags`、`draft_answer`、`critic_feedback`、`tool_fingerprints`、`usage`），**不存 `messages` 与思考链**。
- **节点局部 `messages`**：仅在单节点执行期构造并随函数返回销毁；带工具循环节点通过 `src/llm/provider.py:build_assistant_tool_message` 同周期自适应保留 `reasoning_content`（非思考模型省略、网关 400/422 自动剥离缓存）。
- **API Prefill Cache 优化**：4 个 LLM 节点统一按「跨轮不变静态前缀 → 只追加数据块（`loaded_skills_manual`/`evidences`）→ 变动参数（`round`/预算/`critic_feedback`/`draft_answer`）」排列 XML 分节。

### 核心 Reducer（`src/research/schema.py`）

| 字段 | Reducer | 语义 |
|---|---|---|
| `steps` / `node_traces` / `critic_history` | `operator.add` | 跨轮追加 |
| `evidences` | `merge_evidences` | 按 `id`（`E1`/`E2`…）保序去重合并 |
| `loaded_skills` / `tool_fingerprints` / `evidence_datasets` | 字典合并 | 保留历史缓存，空返回不清空 |
| `usage` | `merge_usage_totals` | 各节点返回本步增量，框架跨轮累加 |
| `round` / `sub_questions` / `draft_answer` / `critic_verdict` / `critic_feedback` | 默认覆盖 | 每轮直接刷新 |

## 3. 五节点关键技术点

1. **`plan_and_route`**：
   - 0-Token 预取 10 个研究 Skill 轻量目录（不含正文）、`get_data_catalog` 官方新鲜度/超期状态与 `get_console_snapshot` 告警/极值。
   - LLM 输出 `sub_questions` + `selected_skills`（经 `validate_research_plan` 校验；思考模型自动原样捕获 `plan_thinking`），Python 去重按需 `load_skill`。
2. **`gather_evidence`**：
   - 多轮模式自动为后续返工预留 `min(4, max(2, budget // 3))` 次工具配额；`SKILL.md` 正文仅在本节点注入，出节点即销毁。
   - **三阶段有界并发执行**：Phase 1 主线程预算裁剪与 0-Token 指纹去重 → Phase 2 线程池并发执行只读工具（单槽异常捕获脱敏 + `15s` 墙钟超时熔断），`run_calc_task` 独立串行通道重叠执行 → Phase 3 主线程按原槽序内容哈希去重、同批失败 0-IO 短路、连续编号 `E#` 并回喂紧凑卡片（`query_db` ≤9,000 字符完整直通，超限返回数据轮廓+极值+前 10 行，无静默抽样）。
3. **`synthesize`**：
   - 不含 `SKILL.md` 正文、不持查库/检索工具；按所查表经 `_filter_relevant_verify_flags` 过滤 `cross_verify` 告警；`evidence_datasets` 非空时可按需调 `run_calc_task`（上限 2 次）补算派生指标并注册为新 `E#`。
4. **`critic_audit`（双关混合审校 + 一票否决）**：
   - **8 条 0-Token 硬规则（`_run_deterministic_critic`）**：空证据/全报错、空草稿、0 命中文本检索未换词、漏引/虚构 `[E#]`、未披露相关 `cross_verify` 告警、多表跨源未标截止日期、`stale=false` 误标 STALE、正文 `A → B (±X%)` 算术偏差核验。
   - **LLM Critic（`validate_critic_output`）**：并排审校草稿、原始证据、未完成计算摘要与轻量全局能力地图（`loaded_skills`、`unloaded_skills` 简介、`available_tables`），核查数字忠实度、SQL 逻辑并鉴别「假缺数（打回补查）」与「真·库外缺数（直接放行）」；按需可调 1 次 `run_calc_task` 独立复算（不新增 `E#`）。
5. **`finalize`（0-Token）**：
   - 不调 LLM；若因 `max_rounds` 或 `max_tool_calls` 熔断，自动追加局限性说明并确定性拼接「证据溯源附录」写入 `final_answer`。

## 4. 共享机制、安全与调试

- **隔离 CodeAgent 共享适配（`src/research/code_tasks.py`）**：`gather_evidence` / `synthesize` / `critic_audit` 共用 `run_calc_task`（断网容器 `code-sandbox`），失败不生成 `E#` 并经 `tool_fingerprints` 实施签名去重与跨节点冷却，`ResearchState` 零新增字段。
- **文本检索**：`search_texts`（`src/mcp/tools.py`）透明集成 Qdrant Hybrid RAG 并三级降级至只读 SQL `LIKE`。
- **安全防线**：`query_db.py` `URI mode=ro` + 写关键字拦截 + 5s 超时；`fencing.py` `EXTERNAL_TEXT_FENCE` + `render_sections` 标签转义；`config.redact_secrets()` 全链路脱敏。
- **可观测与 0-Token 单测**：`_wrap_research_node` 零侵入上报 Langfuse SDK v5（State Delta、0-Token 预取、并发工具归属、Critic Guardrail、`input_cached_tokens`）；`tests/test_research_graph.py` 通过 4 节点 LLM 注入钩子 0-Token 回归；端到端质量由 `make eval` V2 客观核查与双向盲评度量。
- **本地排查入口**：
  - 节点完整 `messages`：`scratch/llm-traces/llm-research-YYYYMMDD.md`
  - 耗时/Token/Critic/SQL 报告：`scratch/reports/research-YYYYMMDD-HHMMSS.md`
  - 代码级追踪：`graph.stream(init_state, stream_mode=["updates", "values"])`
