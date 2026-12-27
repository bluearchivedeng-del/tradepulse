# tradepulse Research Agent 架构演进与开发方案

- **开发分支**：`main`（原开发分支 `feat/research-agent` 已合并至 `main` 并删除）
- **演进目标**：基于现有实盘贸易数据库与 `Skill / MCP` 底座，将 `src/research/` 从单循环 Tool-Calling 引擎演进为基于 **LangGraph 有状态循环图（Cyclic Graph）** 的多技能跨源研究引擎，专注用户按需提问的深度跨源问答，并配套 **LLM-as-a-Judge** 离线量化评测体系。

---

## 1. 现状盘点与线上问题归因

### 1.1 已有底座

| 模块 | 文件 | 核心能力 |
|---|---|---|
| 动态 Skill 检索 | `src/skills/loader.py` | 自动发现并索引 `src/research/skills/*/SKILL.md`（9 个研究专题）与 `runtime/skills/*/SKILL.md`，支持 `search_skills` 轻量检索与 `load_skill` 按需加载。 |
| 固定 6 个只读原子工具 | `src/mcp/tools.py`、`src/mcp/server.py` | `search_skills`、`load_skill`、`get_data_catalog`、`get_console_snapshot`、`query_db`、`search_texts`；工具 Schema 恒定 `O(1)`，全库 `URI mode=ro` 只读，含超时中断与围栏消毒。 |
| 研究执行引擎 | `src/research/graph.py`、`src/research/code_tasks.py`、`src/codeagent/`、`src/research/agent.py` | LangGraph 5 节点研究循环图（含 0-Token 确定性+LLM 混合 Critic 审校、0-Token 去重与多节点共享隔离 CodeAgent 工具 `run_calc_task`，统一运行于断网 `code-sandbox` 科学计算容器），支持 SSE 流式保活、截断/断流自愈、全局工具预算与可观测轨迹落盘（旧版单循环 `loop` 与早期 AST 沙盒 `safe_calc.py` 均已正式退休）。 |
| CLI 与回归单测 | `src/cli.py`、`Makefile`、`tests/test_mcp_and_skills.py`、`tests/test_research_graph.py`、`tests/test_console_integrity_and_skills_eval.py` | 支持 `make research Q="..." SAVE=1`、`make mcp`、`make test`；当前离线单测覆盖协议、检索召回与图状态流转，待补充端到端问答评测集。 |

### 1.2 线上 Trace 暴露的关键问题

1. **思考模型 `max_tokens` 截断导致空正文**：早期小配额（如 `max_tokens=1024`）下思考过程耗尽输出配额后返回 `content=""`、`tool_calls=[]`、`finish_reason="length"`。
2. **截断/空响应误判为正常结束**：原 `agent.py` 仅依据 `not tool_calls` 结束循环，未检查 `finish_reason` 与空正文，也未触发补救或报错。
3. **非流式长考超时与无全局工具预算**：多表深挖时单步并发调用过多会迅速膨胀上下文，且非流式 `timeout=90s` 在最终综合长输出阶段易触发 `ReadTimeout`。

*(注：旧版每日自动盘面速读 `brief.py` 已按需求彻底移除，研究模块全面聚焦用户按需提问场景。)*

---

## 2. 验证方法：基准查询（Golden Query）驱动

开发与回归坚持 **「离线 0 Token 确定性单测 + 固定实盘基准题」** 双轨验证：

- **离线结构验证**：通过注入 mock `llm_fn` 或 SSE mock 客户端验证状态流转、反思打回重查、超限熔断与安全边界，不消耗 API 配额。
- **实盘回归验证**：运行 `make restore-db` 拉取最新 `runtime/data/trade_pulse.db`，用固定基准题持续对比各版本的 SQL 质量、口径严谨度、耗时与 Token 成本。

### 首批基准验证题

1. **基准题 1（海运 × 运价 × 主权风险）**
   > “最近曼德海峡和博斯普鲁斯海峡通行量处于极端低位，结合航贸运价（BDI/BDTI）与乌克兰主权债走势，这是真实断流风险还是遥测噪音？”
   - **预期激活 Skill**：`maritime-chokepoints` + `policy-sovereign-risk`
   - **核心核查维度**：跨 4 张表（`chokepoints_daily`、`freight_daily`、`bond_daily`、`news_event`），对齐各表天然滞后窗口，披露 `cross_verify` 告警。
2. **基准题 2（东亚供应链 × 去向崩塌）**
   > “台湾 11 月出口环比转弱且计算机整机大降，结合韩国 12 月上旬快报与 KCS 明细，东亚半导体与 AI 硬件链是在降温还是结构分化？”
   - **预期激活 Skill**：`eastasia-supply-chain` + `eastasia-destination-collapse`
   - **核心核查维度**：韩/台/越口径单位（百万美元 vs 亿美元）与发布滞后差异、分国别去向分化核查。

---

## 3. 演进路线

### 阶段一：协议层加固、可观测增强与单循环基线（已完成）

- [x] 修复 `src/llm/provider.py` 与 `src/research/agent.py` 协议与容错边界：
  - `_parse_tool_message` 透传 `finish_reason`；HTTP 200 解析异常时保留 `usage` 记账；
  - `call_openai_tools` 新增 SSE 流式保活（按 `index` 分片拼装并发 `tool_calls`、思考链、`finish_reason` 与 `usage`）及异常半成品传递；
  - `ResearchSession` 默认启用 SSE 流式、合理安全封顶 `max_tokens=8192`、支持透传 `extra_body`/`reasoning_effort`、全局 `max_tool_calls=12` 协议安全硬上限，以及截断/断流单次自愈（断流时注入抢救到的半成品正文/思考草稿）。
- [x] 增强轨迹留档与可观测性：`save_research_report` 记录每步耗时、返回行数/命中数与完整 SQL 代码块；`llm-research-*.md` 完整记录多轮中间 `assistant`/`tool` 上下文。
- [x] 通过全量回归单测（`make test`），并在实盘库上跑通基准题 1 产出单循环 Baseline 研报留档。

---

### 阶段二：LangGraph 有状态循环图 + Critic 反思校验（已完成）

#### 目标图结构（Cyclic Graph）

```mermaid
flowchart TD
    START(["用户输入 question"]) --> PLAN["plan_and_route\n意图拆解 + 动态检索/加载 1~2 个 Skill"]
    PLAN --> GATHER["gather_evidence\n围绕子问题调用 query_db / search_texts\n结果写入结构化 evidences 证据池"]
    GATHER --> SYNTH["synthesize\n基于 evidences 起草带引用编号的结论"]
    SYNTH --> CRITIC["critic_audit\n规则校验 + LLM 审计\n检查: 时间窗对齐 / 告警披露 / 证据缺口"]
    CRITIC -->|"verdict == revise 且 round < max_rounds"| PLAN
    CRITIC -->|"verdict == pass 或触发预算/轮次熔断"| FINAL(["finalize\n输出带 SQL 溯源与口径声明的最终研报"])
```

#### 核心 `ResearchState` 设计（`src/research/schema.py`）

- `question: str` — 原始用户问题
- `sub_questions: list[str]` — 拆解出的待查证子问题清单
- `loaded_skills: dict[str, str]` — 已按需加载的 Skill 正文（去重缓存，节点间按需裁剪隔离上下文）
- `evidences: list[EvidenceItem]` — 结构化证据池（每条绑定 `id`、`tool`、`sql_or_query`、`as_of_date`、`summary_rows`、`is_error`），**结论须引用 `E1/E2...` 编号**
- `draft_answer: str` — 当前轮次研报草稿
- `critic_verdict: Literal["pass", "revise"]` — 审核结论
- `critic_feedback: list[str]` — 具体缺口清单（供下一轮精准补查）
- `round: int` / `max_rounds: int` — 反思循环计数器（默认 `max_rounds=2` 或 `3`，防死循环）
- `tool_calls_used: int` / `max_tool_calls: int` — 全局工具调用硬上限
- `usage: dict[str, int]` — 累计 Token 与 API 调用统计

#### 开发任务
- [x] 新建 `src/research/schema.py` 与 `src/research/graph.py`，基于 `langgraph.graph.StateGraph` 实现 5 个核心节点与条件循环边。
- [x] 采用 **确定性硬规则 + LLM Critic 混合审计**：
  - 确定性前置规则：`evidences` 为空或全错直接 `revise`；若相关表存在 `cross_verify` 告警（`mismatch` / `needs_review`）检查草稿是否披露；检测空命中检索（如 `search_texts` 0 命中）提示换词补查；校验 `[E#]` 引用完整且无虚构编号、跨源截止日期标注；
  - LLM Critic 审计：检查跨源截止日期标注、对照腿完整性（如历史同期/百分位核验、数据断点排查）与无证据数字拦截。
- [x] 补齐 0 Token 单测覆盖首轮打回补查、最大轮次/工具预算安全熔断与围栏/只读边界（`tests/test_research_graph.py`）。
- [x] 在 `src/cli.py`（及 `Makefile`）接入新图引擎并输出紧凑节点流转进度（默认 `--engine graph`，保留 `--engine loop` 供基线对比）；
- [x] 使用基准题 1、2 及扩充题（共 5 题，覆盖全部 8 个研究 Skill）与阶段一 Baseline 实测对比并完成逐题巡检调优（详录见 [RESEARCH_STAGE2_VALIDATION.md](RESEARCH_STAGE2_VALIDATION.md) 与 [RESEARCH_PROGRESS.md](RESEARCH_PROGRESS.md)）。

---

### 阶段三：LLM-as-a-Judge 离线量化评测与 A/B 回归体系

- [x] 构建跨源贸易评测集（`src/research/evals/questions.json`，18 题，覆盖全部 **9 个研究专题 Skill** 含台股 `twse-revenue-signals`；含 `seed5`（原 Q1–Q5）、`seed`（Q1–Q6 全 9 技能精简包）与 `full` 分组），标注 `expected_skills`、`required_tables`、`must_check_points`。
- [x] 实现 V2 行业高标准评测脚本 `src/research/evals/runner.py` 与 `src/cli.py eval` / `make eval` 入口（彻底废除主观 1–10 / 1–5 印象分，防 7 分塌缩）：
  1. **轨迹与效率（Trajectory Grader，阅卷 0 额外 Token）**：Skill 召回率 / 精确率 / F1 / 多选清单 `extra_skills`、核心表覆盖率（含归一化视图等价）与表查询精确率、重复工具调用、`[E#]` 引用合规率、耗时/Token/Critic 返工率；
  2. **客观核查裁判（Objective Rubric Grader，CoT-First + 防路径偏置）**：逐条事实核查账本（`claim_audit`：`supported/unsupported/contradicted`）+ 严格二元业务采分点（`pass/fail`）+ 3 道客观硬门禁，Python 端确定性汇总 `rubric_score` / `task_pass` 并执行事实矛盾硬封顶，支持 `--atomic-judge` 3 次独立原子调用消光环效应；
  3. **匿名双向位置交换盲评（`--pairwise` Swap-Testing）**：Pass 1 (A前B后) + Pass 2 (B前A后) 剥离标签盲评，反转自动判平并输出位置一致率；
  4. **跨家族独立裁判 + 稳定性 + 人工校准**：支持 `--judge-base-url` / `--judge-api-key-env` / `--judge-model`、`--trials k`（`pass@k` / `pass^k`）、`--export-blind` 真匿名盲审模板与 `--calibrate`（一致率 + Cohen's Kappa）。
- [x] 补齐 0-Token 确定性单测（`tests/test_research_evals.py`：题库 9 Skill & 真实 Schema 守门、候选规格解析、确定性指标、Judge 校验与静态围栏、A/B/重评/跨文件对比与脱敏）。
- [x] 执行实盘 `loop` vs `graph`（`SUITE=seed` 6 题覆盖全 9 技能）V2 零主观打分 + 双向 Swap-Testing A/B 验收并归档结果（`graph` **5 胜 0 负 1 平**、位置一致率 100%、客观达成率 `48.0% → 70.8%`、`task_pass` `0% → 50%`、二元采分点 `54.2% → 79.2%`、Skill F1 `77.8% → 91.7%`）；随即正式退休并删除旧版单循环 `loop` 引擎。
- [x] 基于实盘评测暴露的 3 类计算/阈值硬伤，落地零 Prompt 补丁的确定性代码防线与 CodeAgent 风格双层沙盒计算：
  - `get_data_catalog` 与图预取直出全表官方 `age_days`/`max_age_days`/`stale`；`v_esr_weekly` 补充预折算 `*_wan_t` 万吨列并支持存量库幂等升级；
  - `_run_deterministic_critic` 新增 0-Token 官方超期防误报与内联涨跌幅算术核验；
  - 早期过渡双层 AST 沙盒（原 `src/research/safe_calc.py`）：阶段三落地用于零抄数验证，已于阶段四全面替换为物理隔离断网容器 `code-sandbox` 并彻底删除。

*(原规划中的「每日速读 `brief.py` 重构」已按产品定位取消，相关代码与控制台展示位已彻底移除。)*

---

### 阶段四（原阶段五，提前执行）：专职独立 CodeAgent 计算演进

建设独立可复用的私有子图模块 `src/codeagent/`（详见 [CODEAGENT_DESIGN.md](CODEAGENT_DESIGN.md)），面向跨表统计、滚动窗口、相关性、计量回归、聚类/分类与贡献度拆解等计算任务，并已正式退役早期 AST 沙盒与双开关，统一收口到物理隔离断网容器 `code-sandbox`：

- [x] **5.1a 独立 CodeAgent 私有子图骨架（`src/codeagent/`）**：5 节点私有 `StateGraph(checkpointer=False)`（`prepare → generate → execute → validate → finalize`），`SandboxBackend` / `ExecOutcome` 协议、严格 `result` 通道与运行期行号、`abort_task` 0-Token 反作弊、细粒度错误指纹、全链路 `deadline` 墙钟联动、`seed_code` 快速通道、私有脱敏 trace 与通用挂载助手（`calc_tool_schema` / `handle_calc_tool_call`）。
- [x] **5.1b 研究图薄适配层与多节点共享（`src/research/code_tasks.py`）**：以 `run_calc_task` 统一开放给 `gather_evidence`、`synthesize`（最多 2 次补算生成 `E#`）与 `critic_audit`（最多 1 次独立复算不污染 `evidences`）；`ResearchState` 零新增字段（失败签名、同数据集跨节点失败冷却防接力死磕、委托上限与失败披露全部复用 `tool_fingerprints`），失败不生成 `E#`、不泄露失败脚本，支持 `transform` 输出链式写入 `evidence_datasets`。
- [x] **5.4 物理容器级计算沙盒（唯一后端 `code-sandbox`，AST 正式退役）**：落地 `docker/Dockerfile.sandbox`（Python 3.12 + `numpy`/`pandas`/`scipy`/`scikit-learn`/`statsmodels`）、自包含服务端 `src/codeagent/sandbox_server.py` 与客户端 `src/codeagent/docker_backend.py`；在 `compose.yaml` 中配置 `internal: true` 的 `sandbox-net`（零外网、零卷、零密钥、`read_only: true`、`cap_drop: ALL`、`pids_limit/mem_limit/cpus`、无 `docker.sock`、与 `skill-runner` 网络隔离）；删除 `src/research/safe_calc.py`、`AstSubprocessBackend` 与 `TPA_CALC_BACKEND` / `--calc-backend` 双开关，并取消原 5.2 AST 表格算子计划；`Makefile` 的 `make research` / `make eval` 自动拉起并回收 `code-sandbox`，不可用时严格 fail-closed 绝不降级。
- [x] **研究图审校与推理协议精进（阶段四配套）**：向 `critic_audit` 注入轻量全局能力地图（`loaded_skills` / `unloaded_skills` / `available_tables`，零 `ResearchState` 膨胀）以精准鉴别「假缺数（选错 Skill → 打回 R2）」与「真·库外缺数（1 轮放行）」，同步强化 SQLite 漏 `GROUP BY`/Top-N 范围审计与同回合并发批查；在统一 LLM 层（`src/llm/provider.py`）落地自适应交错思考（`build_assistant_tool_message` 同周期保留 `reasoning_content`、出节点销毁、遇网关 HTTP 400/422 自动剥离重试并进程级缓存）。
- [ ] **5.3 计算专项评测与安全对抗回归**：在评测集中增补 6~8 道确定性标准答案跨表统计/计量/ML 基准题，度量准确率、Token 与耗时，并在 `tests/test_security_hardening.py` 持续覆盖容器隔离、DoS 与鉴权回归。

---

### 阶段五（原阶段四，置于后续能力与 RSI 前）：Langfuse 开源自托管可观测与评测可视化看板（进行中，详见 [TODO_LANGFUSE.md](TODO_LANGFUSE.md)）

- [x] 本地开发态部署开源自托管 **Langfuse v4**（可选开启，仅在配置 `LANGFUSE_HOST` / Key 时激活；默认关闭、零开销跳过，不侵入生产主链路与 `runtime/`）。
- [x] 接入官方 `langfuse` Python SDK（v5 / OpenTelemetry 原生）薄适配层：全链路可视化追踪主图节点、`run_code_task` 嵌套子图 Span、`State` 增量摘要、工具 SQL、沙盒计算脚本、局部 `messages`（经官方 `mask` + `mask_otel_spans` 全量 `config.redact_secrets()` 脱敏）、Token 与耗时瀑布流，并已在本地跑通首条含 CodeAgent 的实盘 Trace。
- [x] 实现阶段三/四的基准评测集与多版本 A/B 跑分写入 Langfuse Dataset / Scores（待本地实盘界面精读、可选单题 `eval` 体验与文档收口；后续日常真实提问暴露的难例将持续沉淀为阶段八 `Train / Holdout` 题库）。

---

### 阶段六：Hybrid RAG 文本混合检索与召回评测（先于 Memory）

坚持克制选型：结构化时序表（~160 万行）继续走确定性 SQL，23 份 `SKILL.md` 继续走轻量词法与渐进式披露；聚焦实库高价值非结构化长尾文本（`tw_revenue_monthly.remark` 55,832 条非空 / 25,442 条去重繁体供应链与财报备注，及公告/新闻语料），在不突破固定 6 个 MCP 工具总数的前提下升级 `search_texts`：

- [ ] **双路混合检索底座（仅位于 `src/`，严守 `runtime/` 零三方依赖与只读原库红线）**：离线派生独立检索索引（绝不改写生产 SQLite 主库），融合 **SQLite FTS5 BM25 词法召回 + 向量语义检索 + 元数据前置过滤（时间/公司/行业/来源）+ RRF（Reciprocal Rank Fusion）重排**，兼顾繁简异体词与隐含供应链语义。
- [ ] **安全围栏与 Langfuse 观测打通**：召回文本强制经 `EXTERNAL_TEXT_FENCE` 消毒与 `redact_secrets()` 脱敏；检索耗时、双路命中与 RRF 排序作为子 Span 接入 Langfuse。
- [ ] **RAG 专项离线评测闭环**：构建繁体财报/供应链长尾检索评测集，量化对比 `LIKE` vs `FTS5 BM25` vs `Hybrid RAG` 的 `Recall@K`、`MRR/NDCG`、端到端忠实度与延迟，跑分写入 Langfuse Dataset / Scores。

---

### 阶段七：基于 LangGraph 的分层 Memory 记忆管理体系（复用阶段六 RAG 底座）

现代长期 Memory 本质上是「动态可写 + 冲突消解 + 带时效 + 租户隔离的 RAG」。在阶段六打通混合检索与评测后，复用读路径底座并在 LangGraph 之上落地主流/前沿记忆架构（兼顾 `make research` 多轮续研与面向多客户商用 Agent 的工程实践）：

- [ ] **短期工作记忆与多轮续研（LangGraph `Checkpointer` + Compaction）**：按需挂载 `SqliteSaver`（可扩展 `PostgresSaver`），按 `thread_id` 持久化多轮会话与既有 `evidences` 证据池（追问免重查旧 SQL）；超长会话支持滑动窗口 + 增量摘要压缩，同时维持 `src/codeagent/` `checkpointer=False` 物理隔离边界不变。
- [ ] **长期语义/情景记忆写入流水线（`BaseStore` + 异步冲突消解）**：基于 LangGraph `BaseStore`（可结合 `LangMem` / `Mem0` 等开源生态模式）实现异步 `Extract → Retrieve → Consolidate` 流水线——过滤一次性任务噪声、检索同命名空间相似旧记忆并执行 **`ADD / UPDATE / DELETE / NOOP`** 决策，维护 `valid_from / valid_to` 软过期轨迹而非盲覆盖。
- [ ] **多租户硬隔离、时效加权召回与可遗忘治理**：在存储/索引层强制按 `(tenant_id, user_id, memory_type)` 隔离防串话；采用「少量常驻核心画像 + 动态混合召回（`相似度 × 时间衰减 × 置信度`）+ 当前轮次优先护栏」；提供查看/编辑/彻底遗忘（Inspect / Edit / Forget）治理接口并全程脱敏。
- [ ] **Memory 离线评测与 Langfuse 观测**：参考 **LongMemEval / LoCoMo** 构造多轮偏好变更、一次性误导与遗忘测试用例，量化度量**召回准确率、冲突更新正确率、防误记率**，将异步提取、冲突判别与召回链路接入 Langfuse。

---

### 阶段八（原阶段六）：受控离线 RSI（Recursive Self-Improvement）演化闭环

复用阶段三 V2 客观评测器（`skill_f1` / `tool_error_rate` / `rubric_score` / `task_pass`）、阶段五 Langfuse 沉淀的真实难例，以及阶段六/七积累的检索与记忆观测信号，建设**仅限离线分支 + PR 审阅制**（严禁运行态在线自改、严禁触碰安全红线代码）的分层自我改进闭环：

- [ ] **严格防过拟合的数据划分与门禁**：拆分 `Train`（诊断演化集）与 `Holdout`（优化器不可见的盲测验收集），强约束候选变更须同时通过 `make test` 全绿（含安全加固回归）+ `Train` 客观提分 + `Holdout` 及跨模型回归不退化 + 文本长度预算上限（鼓励精炼、防止 Prompt 膨胀）。
- [ ] **第 1 层（优先落地）：Skill 检索与路由命中率 RSI** — 离线演化 9 份 `SKILL.md` 的 YAML `description`/`tags`、`src/skills/loader.py` 同义词词典与 `PLAN_SYSTEM_PROMPT`，冲刺 `Skill F1` 与 Top-2 召回率（近 0 成本、跨模型通用）。
- [ ] **第 2 层：MCP 工具描述与参数命中率 RSI** — 演化 6 个固定原子工具及 `run_calc_task` 的 Schema 描述与 `GATHER_SYSTEM_PROMPT`，压低 SQL/参数报错率，同时惠及外部 MCP 客户端。
- [ ] **第 3 层（审慎受控）：`SKILL.md` 正文精炼** — 仅允许沉淀跨多题复现的通用数据口径与陷阱，坚持“能用确定性代码/视图/Critic 根治的绝不靠 Prompt 补丁”的工程原则。

---

## 4. 安全与工程红线

1. **`runtime/` 零第三方依赖**：LangGraph 与研究引擎代码均位于 `src/research/`，严禁向 `runtime/` 引入第三方包。
2. **只读数据库边界**：所有查数统一经 `src/mcp/tools.py` → `src/tools/query_db.py`（`URI mode=ro`、单条 `SELECT/WITH`、超时保护）。
3. **防提示词注入与脱敏**：外部新闻/公告与数据库文本字段保留 `EXTERNAL_TEXT_FENCE` 消毒，研报/轨迹/评测报告落盘前均经 `config.redact_secrets()` 脱敏。
4. **敏感文件隔离**：严禁读取、打印或提交 `.env`、`*.db`、`*.sqlite*`；本地实验产物仅放入已忽略的 `scratch/`。
