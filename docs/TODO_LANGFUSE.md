# TODO：阶段五 —— Langfuse 可观测与评测看板接入（新窗口接续清单）

- **创建日期**：2026-12-24
- **基线提交**：`main`（`9544e59`，全量单测 `make test`：`282 passed, 3 skipped`）
- **关联文档**：[AGENTS.md](../AGENTS.md) ｜ [LANGFUSE_SETUP_GUIDE.md](LANGFUSE_SETUP_GUIDE.md) ｜ [RESEARCH_AGENT_PLAN.md](RESEARCH_AGENT_PLAN.md)（阶段五）｜ [RESEARCH_PROGRESS.md](RESEARCH_PROGRESS.md)
- **完成后处理**：本文件为阶段五施工待办；阶段五全部验收并同步更新主文档后可直接删除。

---

## 0. 当前已就绪的前置资产（无需重复建设）

| 资产 | 文件 | 说明 |
|---|---|---|
| 本地 6 容器自托管编排 | [compose.langfuse.yaml](../compose.langfuse.yaml) | Langfuse v3（`web`/`worker`/`postgres`/`clickhouse`/`redis`/`minio`），全部端口仅绑 `127.0.0.1`，带 Headless Init |
| 密钥模板与强随机生成器 | [.env.langfuse.example](../.env.langfuse.example)、[scripts/init_langfuse_env.py](../scripts/init_langfuse_env.py) | `make langfuse-init` 自动生成 `.env.langfuse`（权限 `600`，已 gitignore） |
| 主控容器访问宿主机网络 | [compose.yaml](../compose.yaml) | `orchestrator` 已配 `extra_hosts: host.docker.internal:host-gateway` |
| 客户端环境变量预留 | [.env.example](../.env.example) | 已预留 `LANGFUSE_HOST`、`LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY` |
| 脱敏红线前置 | [src/config.py](../src/config.py) | `redact_secrets()` 已内置擦除 `LANGFUSE_SECRET_KEY` 与 `Authorization: Basic` |
| 运维命令与安装手册 | [Makefile](../Makefile)、[docs/LANGFUSE_SETUP_GUIDE.md](LANGFUSE_SETUP_GUIDE.md) | `make langfuse-init` / `langfuse-up` / `langfuse-down` / `langfuse-status` |

---

## 1. 工程红线与必须守住的不变式

1. **默认关闭、零开销**：`LANGFUSE_HOST`、`LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY` 任意一项为空时完全跳过（不建 HTTP 连接、不启后台线程、不影响 CI/Codespace 耗时）。
2. **严格 Fail-Open**：Langfuse 服务不可达、超时或返回 HTTP 4xx/5xx 时，仅吞掉上报异常（最多记一条轻量 stderr 警告），**绝不拖垮或阻塞 `research` / `eval` / `orchestrate` / `codeagent` 主流程**。
3. **全量前置脱敏**：任意 Trace / Span / Generation 的 `input`、`output`、`metadata`（含 Prompt、SQL、Python 脚本、思考链 `reasoning_content`、报错信息）在序列化与发送前，必须统一经 `config.redact_secrets()` 脱敏，严禁外泄 `.env` / `DEEPSEEK_API_KEY` / `FAS_API_KEY` / `TPA_RUNNER_TOKEN` / `TPA_SANDBOX_TOKEN` / `LANGFUSE_SECRET_KEY` / `Authorization` 头。
4. **状态隔离不破坏**：
   - `ResearchState` 字段集合保持不变（零新增字段，守门单测不改弱）；
   - `src/codeagent/` 继续保持 `StateGraph(checkpointer=False)` 且 `CodeResult` 绝不携带失败脚本与思考链——失败试错脚本只进本地私有 trace 与 Langfuse 嵌套子 Span，绝不回流父图状态。
5. **`runtime/` 保持零第三方依赖**：全部可观测代码仅放在 `src/` 下。
6. **保留本地 Markdown Trace**：现有 `scratch/llm-traces/*.md` 与 `codeagent-*.md` 留档继续独立工作，与 Langfuse 互补不冲突。

---

## 2. 动手前先确认的一个技术选型

当前 [docker/requirements.txt](../docker/requirements.txt) 仅含 4 个轻量依赖（`langgraph`、`httpx`、`python-dotenv`、`pytest`，零 LangChain）：

- **方案 A（推荐）：基于现有 `httpx` 实现轻量零新增依赖 Langfuse v3 客户端（`src/observability/langfuse.py`）**
  - 直接对接 Langfuse v3 公开 REST API（`POST /api/public/ingestion` 批量上报 `trace-create` / `span-create` / `generation-create`，`POST /api/public/scores`、`POST /api/public/v2/datasets` / `dataset-items` / `dataset-run-items`）。
  - 优势：零新增依赖（不引入 OpenTelemetry / protobuf 整套重栈、无需重装大体积依赖）、对脱敏/超长截断/fail-open 超时/单测 `httpx.MockTransport` 拥有 100% 掌控力，且自托管 v3 与 Langfuse Cloud 完全通用。
- **方案 B：引入官方 `langfuse` Python SDK v3**
  - 需往 `docker/requirements.txt` 添加 `langfuse` 并 `make build` 重建 `tradepulse:latest` 镜像。

> 新窗口启动时先向用户简短确认采用 **方案 A（推荐，纯 `httpx` 零新增依赖）** 还是 **方案 B（官方 SDK）**，再开始编码。

---

## 3. 分步实施 TODO 清单

### Step 1：配置入口与可观测内核（`src/config.py` + `src/observability/`）
- [ ] 在 `src/config.py` 补充动态配置读取函数：`langfuse_host()`、`langfuse_public_key()`、`langfuse_secret_key()`、`langfuse_enabled()`（三项皆非空返回 `True`）。
- [ ] 在 `src/cli.py:cmd_check` 补充 Langfuse 状态显示（仅显示「未配置(关闭)」或脱敏后的 URL，严禁打印 Key）。
- [ ] 新建 `src/observability/__init__.py` 与 `src/observability/langfuse.py`：
  - 基于 `contextvars.ContextVar` 维护当前活跃 `trace_id` 与观察栈 `parent_observation_id`（天然支持嵌套且无需污染现有函数签名）；
  - 提供上下文管理器与便捷 API：`trace_scope(...)`、`span_scope(...)`、`record_generation(...)`、`record_score(...)`、`flush()`；
  - 对所有待上报对象递归执行 `config.redact_secrets()` + 单字段字符上限截断（防单次大结果把 ingestion body 撑爆）；
  - 批量缓冲并在 root trace 退出时以短超时（如 `timeout=3.0s`，`trust_env=False` 避免本地 `host.docker.internal` 误走代理）执行一次 fail-open flush。

### Step 2：主图、CodeAgent 嵌套子图与统一 LLM 层接入
- [ ] **`src/llm/provider.py`**：在 `_run_chat_loop` 收口 `finally` 中（紧邻 `_write_llm_trace`），若当前存在活跃 Langfuse trace，自动上报一条 `generation`（包含 `name=label`、`model`、脱敏后 `input`/`output`/`reasoning_content`、`usage`（prompt/completion/total）、耗时、`level="ERROR"`（若失败）、重试次数与 400 剥离标记）。
- [ ] **`src/research/graph.py`**：
  - `run_research_graph` 外层包一层 root `trace_scope(name="research_graph", input={"question": ...}, tags=["research", f"rounds:{max_rounds}"])`，退出时写入 `output`（终稿摘要/状态/熔断标志/loaded_skills）与汇总 metadata；
  - 5 个节点（`plan_and_route` / `gather_evidence` / `synthesize` / `critic_audit` / `finalize`）分别包一层 `span_scope`，记录轮次、耗时、摘要与关键状态变化；
  - 工具调用（`query_db`、`search_texts`、`get_data_catalog`、`get_console_snapshot`、`load_skill`、`run_calc_task`）上报轻量 tool `span`（含 SQL/参数、行数、是否去重、是否报错）。
- [ ] **`src/codeagent/graph.py`**：
  - `run_code_task` 自动挂在当前活跃 `parent_observation_id`（即 `run_calc_task` tool span）之下创建嵌套 `span_scope(name="codeagent.run_code_task")`；
  - 5 个私有节点（`prepare` / `generate` / `execute` / `validate` / `finalize`）作为子 Span 上报（含每次尝试的脱敏代码、错误指纹、校验 issues），使 Langfuse 瀑布流完整呈现隔离排错过程，同时保持 `CodeResult` 零泄露。
- [ ] **（可选顺手）`src/orchestrator/graph.py`**：给每日编排 `run_orchestrator` 挂 root trace + 节点 span（在 Actions 未配 Key 时 0 开销跳过，本地排障打开即可看双容器时间线）。

### Step 3：V2 离线评测 Dataset / Scores 联动（`src/research/evals/runner.py`）
- [ ] 保持离线默认零侵入：仅当 Langfuse 已启用（且可通过 `--no-langfuse` 显式关闭，或用 `--langfuse-dataset <name>` 指定数据集名）时触发上报。
- [ ] 同步 `src/research/evals/questions.json` 题目到 Langfuse Dataset（幂等 upsert 题号、标题、分组、`expected_skills`、`required_tables`、`must_check_points`）。
- [ ] 每道评测题的候选运行自动绑定到对应 Dataset Item Run，并把 V2 确定性 + 客观裁判指标写入 Langfuse Scores：
  - `skill_f1`、`table_recall`、`tool_error_rate`、`citation_ok`、`rubric_score`、`task_pass`、`claim_supported_rate`、`elapsed_s`、`total_tokens`；
  - 若开启 `--pairwise`，将双向 Swap-Testing 胜负与一致率一并上报。
- [ ] 预留难例沉淀出口（或文档约定）：在 Langfuse UI 对失败/低分 Trace 打标签（如 `hard_case`），供下一阶段（阶段六 RSI）导出为 `Train / Holdout` 题集。

### Step 4：0-Token 确定性单测与安全回归（Codespace 无需拉起 6 容器即可全绿）
- [ ] 新建 `tests/test_langfuse.py`：
  1. **默认关闭零开销测试**：未设 3 个环境变量时，不触发任何 HTTP 调用；
  2. **嵌套瀑布流结构测试**：用 `httpx.MockTransport` 捕获发往 `/api/public/ingestion` 的批量事件，断言 `research_graph` root trace → `gather_evidence` span → `run_calc_task` span → `codeagent.run_code_task` span → `_node_generate` generation 的 `traceId` 一致且 `parentObservationId` 层级链 100% 正确；
  3. **Fail-Open 容错测试**：模拟 Langfuse 端口拒连、HTTP 500、超时，断言 `run_research_graph` 与 `run_code_task` 仍正常返回 `ok=True`；
  4. **密钥纵深脱敏测试**：在问题、数据集、报错与环境变量中注入 `DEEPSEEK_API_KEY`、`TPA_SANDBOX_TOKEN`、`LANGFUSE_SECRET_KEY`、`Authorization: Basic ...`，断言捕获到的所有上报 JSON 中均被替换为 `[REDACTED]`，绝无明文泄露；
  5. **评测 Dataset / Scores 上报契约测试**：验证 V2 评测运行器在 mock transport 下正确写入 dataset item run 与核心分数。
- [ ] 在 `tests/test_security_hardening.py` 增补守门断言（如验证 `compose.langfuse.yaml` 仅绑 `127.0.0.1`、Langfuse 未配置时默认不激活、脱敏不可绕过）。
- [ ] 运行全量 `make test`（须 100% 通过）与 `make check`。

### Step 5：真机实盘验收与文档收口
- [ ] 在本地高配机按 [docs/LANGFUSE_SETUP_GUIDE.md](LANGFUSE_SETUP_GUIDE.md) 执行 `make langfuse-init` → `make langfuse-up` 并写入 `.env`（或 Codespace 配 Langfuse Cloud 免费档）。
- [ ] 实跑 1 条含计算的 `make research Q="..."` 与 1 条 `make eval SUITE=seed IDS=Q01`，在 Langfuse UI 核验：
  - 主图 5 节点耗时/Token 瀑布流清晰；
  - `run_calc_task` 下能展开 `codeagent` 嵌套子图与 LLM 思考/生成明细；
  - 全链路无任何明文密钥；
  - 评测分数出现在 Dataset Runs 面板。
- [ ] 同步更新 `AGENTS.md`、`README.md`、`docs/ARCHITECTURE.md`、`docs/RESEARCH_AGENT_PLAN.md`、`docs/RESEARCH_PROGRESS.md`，并删除本文件 `docs/TODO_LANGFUSE.md`。

---

## 4. 后续可顺带回顾的其余待办（非本次阶段五范围）

- **阶段四收尾 `5.3`**：在 [src/research/evals/questions.json](../src/research/evals/questions.json) 增补 6~8 道确定性答案的统计/计量/ML 计算题基准（可放在阶段五完成之后，直接进 Langfuse Dataset 追踪跑分）。
- **阶段六（受控离线 RSI）**：基于阶段五在 Langfuse 沉淀的难例 + `Train / Holdout` 盲测集，离线分三层优化 Skill 路由、MCP 工具描述与 `SKILL.md` 正文。
- **代码结构可选优化**：拆分 3,400 行 `src/research/graph.py`（`prompts.py` / `critic_rules.py` / `evidence.py` / `graph.py`）；为 `plan_and_route` / `critic_audit` 增加可选 `TPA_FAST_MODEL` 轻量路由。
- **独立数据源规划**：[docs/P1_EIA_ENERGY_DESIGN.md](P1_EIA_ENERGY_DESIGN.md)（全球能源供需与库存时钟 EIA）。

---

## 5. 新窗口开场可直接复制的提示词

```text
请先阅读 AGENTS.md、docs/TODO_LANGFUSE.md 和 docs/LANGFUSE_SETUP_GUIDE.md。
本次我们要推进阶段五：接入 Langfuse 可观测与评测看板。
1. 先按 docs/TODO_LANGFUSE.md 第 2 节和我确认技术选型（纯 httpx 零新增依赖 vs 官方 langfuse SDK）；
2. 确认后按第 3 节 Step 1 -> Step 4 逐步实现（严格遵守默认关闭零开销、fail-open、全量 redact_secrets 脱敏、ResearchState 零新增字段、runtime/ 零三方依赖），并补齐 0-Token 单测跑通 make test；
3. 如本地已拉起 Langfuse v3，再配合完成 Step 5 实盘 Trace 验收与文档收口。
```
