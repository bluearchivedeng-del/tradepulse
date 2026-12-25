# TODO：阶段五 —— Langfuse 可观测与评测看板接入（新窗口接续清单）

- **创建日期**：2026-12-24（**最近更新**：2026-12-25）
- **当前基线**：`main`（`55063a7`，全量单测 `make test`：`293 passed, 3 skipped`；本地 Ubuntu 已实盘跑通 Langfuse v4 首条完整 Research Trace）
- **关联文档**：[AGENTS.md](../AGENTS.md) ｜ [LANGFUSE_SETUP_GUIDE.md](LANGFUSE_SETUP_GUIDE.md) ｜ [RESEARCH_AGENT_PLAN.md](RESEARCH_AGENT_PLAN.md)（阶段五）｜ [RESEARCH_PROGRESS.md](RESEARCH_PROGRESS.md)
- **完成后处理**：本文件为阶段五施工与验收接续清单；阶段五全部验收并同步更新主文档后可直接删除。

---

## 0. 当前已就绪的前置资产（无需重复建设）

| 资产 | 文件 | 说明 |
|---|---|---|
| 本地 6 容器自托管编排 | [compose.langfuse.yaml](../compose.langfuse.yaml) | Langfuse v4（`web:4`/`worker:4`/`postgres:17`/`clickhouse:26.4`/`redis:7`/`cgr.dev/chainguard/minio`），全部端口仅绑 `127.0.0.1`，带 Headless Init |
| 本地私网桥接覆盖 | [compose.langfuse-bridge.yaml](../compose.langfuse-bridge.yaml)、[Makefile](../Makefile) | 检测到本地 `tradepulse-langfuse_default` 网络时自动挂载，原生 Linux 容器直连 `http://langfuse-web:3000` 无需开放 `0.0.0.0:3000` |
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

## 2. 技术选型（已定案：方案 A —— 纯 `httpx` 零新增依赖 + Langfuse v4 原生 OTLP/HTTP JSON）

已落地 **方案 A（`src/observability/langfuse.py`）**：
- 直连 **Langfuse v4** 原生 OTLP/HTTP JSON 接口（`POST /api/public/otel/v1/traces` + Basic Auth + `x-langfuse-ingestion-version: 4`）与 v4 兼容 REST 接口（`POST /api/public/scores`、`POST /api/public/v2/datasets`、`POST /api/public/dataset-items`）；
- 采用标准 32 位 hex `traceId`、16 位 hex `spanId`、纳秒时间戳、`langfuse.observation.type` 原生语义类型（`agent` / `chain` / `tool` / `generation` / `evaluator`）与 v4 原生 `langfuse.experiment.*` 实验绑定属性；
- 零新增第三方依赖（无需安装 OpenTelemetry SDK，无需重建 `tradepulse:latest` 镜像），按需懒启动单条轻量后台 daemon 线程边运行边增量推送（未配置时零线程、零 HTTP），根 Span 退出同步排空，全量前置 `redact_secrets()` 脱敏、`trust_env=False` 与严格 `fail-open`，同时兼容最新自托管 Langfuse v4 与 Langfuse Cloud。

---

## 3. 分步实施 TODO 清单

### Step 1：配置入口与可观测内核（`src/config.py` + `src/observability/`）
- [x] 在 `src/config.py` 补充动态配置读取函数：`langfuse_host()`、`langfuse_public_key()`、`langfuse_secret_key()`、`langfuse_enabled()`（三项皆非空返回 `True`）。
- [x] 在 `src/cli.py:cmd_check` 补充 Langfuse 状态显示（`[6/6]`，仅显示「未配置(关闭，零开销跳过)」或脱敏后的 URL，严禁打印 Key）。
- [x] 新建 `src/observability/__init__.py` 与 `src/observability/langfuse.py`：
  - 基于 `contextvars.ContextVar` 维护当前活跃 `trace_id`、`root_span_id`、实验上下文与观察栈 `parentSpanId`（天然支持多层嵌套且无需污染现有函数签名）；
  - 提供上下文管理器与便捷 API：`trace_scope(...)`、`span_scope(...)`、`record_generation(...)`、`record_score(...)`、`upsert_dataset(...)`、`upsert_dataset_item(...)`、`suppress_tracing()`、`flush()`；
  - 对所有待上报对象递归执行 `config.redact_secrets()` 前置脱敏 + 单字段字符上限截断 + 批量分片；
  - 边运行边轻量后台线程增量推送已完成 Span 至 `/api/public/otel/v1/traces` + root trace 退出短超时同步 `flush()`（`trust_env=False` 避免本地 `host.docker.internal` 误走代理，严格 fail-open 与短时退避）。

### Step 2：主图、CodeAgent 嵌套子图与统一 LLM 层接入
- [x] **`src/llm/provider.py`**：在 `_run_chat_loop` 收口 `finally` 中（紧邻 `_write_llm_trace`），若当前存在活跃 Langfuse trace，自动上报一条 `generation`（包含 `name=label`、`model`、结构化 chat messages `input`、脱敏后 `output`/`reasoning_content`/`tool_calls`、`usage`（prompt/completion/total）、耗时、`level="ERROR"`（若失败）、重试次数与 400 剥离标记）。
- [x] **`src/research/graph.py`**：
  - `run_research_graph` 独立运行时外层包 root `trace_scope(name="research_graph", ...)`（在 `eval` 内运行时自动降为嵌套 `span_scope`），退出时写入终稿摘要/状态/熔断标志/loaded_skills/usage；
  - 5 个节点（`plan_and_route` / `gather_evidence` / `synthesize` / `critic_audit` / `finalize`）零侵入包装 `span_scope`，记录**入场 State 切片 + 本节点 State Delta 变动 + 退场水位与 `state_delta_keys`**（`ResearchState` 零新增字段）；
  - 工具调用（`query_db`、`search_texts`、`get_data_catalog`、`get_console_snapshot`、`load_skill`、`run_calc_task` 及去重命中）上报子 `span`。
- [x] **`src/codeagent/graph.py`**：
  - `run_code_task` 自动挂在当前活跃 `parent_observation_id`（即 `tool:run_calc_task` span）之下创建嵌套 `span_scope(name="codeagent.run_code_task")`（独立调用时自动升为 root trace）；
  - 5 个私有节点（`prepare` / `generate` / `execute` / `validate` / `finalize`）作为子 Span 上报（含每次尝试的脱敏代码、错误指纹、校验 issues），使 Langfuse 瀑布流完整呈现隔离排错过程，同时保持 `CodeResult` 与父图 `ResearchState` 零泄露。
- [x] **`src/orchestrator/graph.py`**：给每日编排 `run_orchestrator` 挂上 `orchestrator_daily` root trace + 5 节点 span（在 Actions 未配 Key 时 0 开销跳过，本地排障打开即可看双容器时间线）。

### Step 3：V2 离线评测 Dataset / Scores 联动（`src/research/evals/runner.py` + `Makefile`）
- [x] 保持离线默认零侵入：仅当 Langfuse 已启用且未传 `--no-langfuse`（Makefile `NO_LANGFUSE=1`）时激活，支持 `--langfuse-dataset`（Makefile `LANGFUSE_DATASET=...`）指定数据集名。
- [x] 同步 `src/research/evals/questions.json` 题目到 Langfuse Dataset（幂等 upsert 题号、标题、分组、`expected_skills`、`required_tables`、`must_check_points`）。
- [x] 每道评测题的候选运行经 Langfuse v4 原生 OTLP `langfuse.experiment.*` 属性自动绑定对应 Dataset Item 与实验 Run（`root_observation_id == root spanId`），`eval_judge` 标为 `evaluator`，并把 V2 确定性 + 客观裁判指标写入 `POST /api/public/scores`（含 `skill_f1`、`table_coverage`、`tool_error_rate`、`valid_citation_rate`、`rubric_score`、`task_pass`、`claim_support_rate`、`elapsed_s`、`total_tokens`；开启 `--pairwise` 时同步上报 `pairwise_win` 与 `pairwise_position_consistent`）。

### Step 4：0-Token 确定性单测与安全回归（Codespace 无需拉起 6 容器即可全绿）
- [x] 新建 `tests/test_langfuse.py`（10 项测试）：覆盖默认关闭零开销、全链路嵌套瀑布流 + State Delta + CodeAgent 失败脚本隔离零泄露、`provider.py` Generation/思考链/400 剥离、边运行边增量异步上报、3 类 Fail-Open 容错、纵深密钥脱敏、V2 评测 Dataset/Run Items/Scores/Pairwise & 抑制、每日编排追踪与 `cli check` 脱敏展示。
- [x] 在 `tests/test_security_hardening.py` 增补守门断言（验证 `compose.langfuse.yaml` 仅绑 `127.0.0.1`、无硬编码密钥、默认关闭、截断边界前置脱敏不可绕过）。
- [x] 运行全量 `make test` 与 `make check` 全绿。

### Step 5：真机实盘验收、界面深度精读与文档收口（进行中）
- [x] **本地 Ubuntu 环境搭建与连通验收（2026-12-25 完成）**：
  - 本地已构建 `tradepulse:latest` 与 `tradepulse-sandbox:latest`，完成 `make langfuse-init` → `make langfuse-up`（6 容器 `Langfuse v4.105.0 OSS` 全部健康，监听 `127.0.0.1:3000`）；
  - 经 `compose.langfuse-bridge.yaml` 私网直连 `http://langfuse-web:3000`，`make check` `[6/6]` 显示 `✓ 已启用且可达`（Codespace 侧保持未配置、零开销）。
- [x] **首条含 CodeAgent 计算的实盘 `make research` Trace 跑通（2026-12-25 完成）**：
  - **Trace ID**：`dcdf7fbde1234f0798133418cf2e0b71`
  - **测试题**：*“曼德海峡和博斯普鲁斯海峡近期通行量与BDI/BDTI及乌债走势是否背离？”*
  - **实测结果**：1 轮 `pass`｜总耗时 `65.5s`（UI `1m 04s`）｜`30` 条 Observations｜`7` 次 `glm-5.3`（全程 `reasoning_effort=low`）调用共 `89,069` tokens（in `84,033` / out `5,036`）｜`9` 条证据（`E1–E9`）；
  - **关键验证点已确认**：
    - 4 层嵌套瀑布流清晰：`research_graph → synthesize[R1] → tool:run_calc_task → codeagent.run_code_task → codeagent.{prepare,generate#1,research_codeagent,execute#1,validate#1,finalize}`；
    - 错误捕获清晰：`E3`（`freight_daily` 全表 `CASE WHEN` 聚合 `>5.0s` 超时）准确标红 `ERROR`，下一步 `research_gather_r1_s2` 在 `reasoning_content` 中识别超时并自动改写简单查询 `E5` 自救；
    - 全链路无明文密钥泄露。
- [ ] **下一次会话首要任务：完整精读本次实盘 Trace（`dcdf7fbde1234f0798133418cf2e0b71`）并掌握 Langfuse v4 全界面**：
  1. **总览与列表页**：`Home` 看板、`Observability → Tracing`（Traces / Observations 切换、按 Tag / Level=ERROR / Model 筛选）、`Sessions`；
  2. **Trace 4 种结构视图**：`Tree`（4 层嵌套树）、`Timeline`（甘特图看耗时瓶颈）、`Graph`（拓扑图）、`Log View`（时间线流水账）；
  3. **详情 4 页签实战**：`Preview`（Formatted vs Raw 对话气泡/SQL/Python 代码）、`Metadata`（`state_delta_keys` 看每步 `ResearchState` 变动、`usage`、`model.parameters`、重试/400 剥离）、`Scores`（自动评测分 vs 人工 Annotate）、`Log View`；
  4. **逐节点走读 5 个核心环节**：
     - `plan_and_route[R1]`（拆 4 个子问题 + 选 `maritime-chokepoints` / `policy-sovereign-risk` + 0-Token 预喂 10 表结构样例）；
     - `gather_evidence[R1]`（并发查询、`E3` 超时标红与 `research_gather_r1_s2` 自救改写 `E5`）；
     - `synthesize[R1] → tool:run_calc_task → codeagent.run_code_task`（4 层嵌套如何将 `E1/E4/E5` 注入断网沙盒生成 `pandas` 代码并校验返回 12 项指标）；
     - `critic_audit[R1]`（核验数字/SQL 口径/`cross_verify` 告警后给出 `pass`）；
     - `finalize`（零 LLM 成本确定性拼接终稿与证据溯源附录）。
- [ ] **可选体验 `Evaluation` 板块**：本地运行 1 道单题评测 `make eval SUITE=seed IDS=Q01`，核验 `Evaluation → Datasets / Experiments / Scores` 面板与 `eval_judge` 节点。
- [ ] **文档收口**：同步更新 `AGENTS.md`、`README.md`、`docs/ARCHITECTURE.md`、`docs/RESEARCH_AGENT_PLAN.md`、`docs/RESEARCH_PROGRESS.md`，并删除本文件 `docs/TODO_LANGFUSE.md`。

> **本地机操作备忘**：
> - 上次收工若已执行 `make langfuse-down`，下次先在本地执行 `make langfuse-up`，浏览器打开 `http://localhost:3000`（Docker 卷已持久化 Trace `dcdf7fbde1234f0798133418cf2e0b71`）。
> - 本地原有的 P1 EIA 能源未提交改动已安全保存在本地分支 `wip/eia-energy-local`（非远端分支），待后续按需合入。

---

## 4. 后续演进路线与其余待办（非本次阶段五范围，详案见 [RESEARCH_AGENT_PLAN.md](RESEARCH_AGENT_PLAN.md)）

- **阶段六（Hybrid RAG 混合文本检索）**：结构化时序表（~160 万行）与 23 份 `SKILL.md` 继续走 SQL/词法匹配；`tw_revenue_monthly.remark` 存有 **55,832 条非空 / 25,442 条去重**繁体供应链/财报备注（`tw_remark_labels` 仅覆盖约 22%），在阶段五收口后将 `search_texts` 升级为 **Hybrid RAG**（SQLite FTS5 BM25 + 本地向量检索 + 元数据过滤 + RRF + 召回率离线评测，全程接入 Langfuse 观测）。
- **阶段七（LangGraph 分层 Memory 记忆管理）**：在阶段六打通混合检索读路径后，基于 LangGraph `Checkpointer`（短期多轮续研 + 长对话 Compaction）与 `BaseStore`（长期异步 `Extract → Retrieve → Consolidate`、`ADD/UPDATE/DELETE/NOOP` 冲突消解、双时态软过期、多租户命名空间硬隔离与可遗忘治理，可按需融合 `LangMem` / `Mem0` 等开源思路）建设现代分层记忆系统，并补齐冲突/误记离线评测与 Langfuse 观测。
- **阶段八（受控离线 RSI，原阶段六）**：基于阶段五在 Langfuse 沉淀的难例、阶段六/七的检索与记忆信号及 `Train / Holdout` 盲测集，离线分三层优化 Skill 路由、MCP 工具描述与 `SKILL.md` 正文。
- **其余支线待办**：
  - **合并本地 EIA 能源分支**：梳理并合入本地 `wip/eia-energy-local` 分支（参见 [docs/P1_EIA_ENERGY_DESIGN.md](P1_EIA_ENERGY_DESIGN.md)）。
  - **阶段四收尾 `5.3`**：在 [src/research/evals/questions.json](../src/research/evals/questions.json) 增补 6~8 道确定性答案的统计/计量/ML 计算题基准（直接进 Langfuse Dataset 追踪跑分）。
  - **代码结构可选优化**：拆分 `src/research/graph.py`（`prompts.py` / `critic_rules.py` / `evidence.py` / `graph.py`）；为 `plan_and_route` / `gather_evidence` 增加可选 `TPA_FAST_MODEL` 大小模型分层路由。

---

## 5. 下一次新窗口开场可直接复制的提示词

```text
请先阅读 AGENTS.md 和 docs/TODO_LANGFUSE.md。
我已经把本地的 Langfuse v4（make langfuse-up）拉起来了，准备细看上次跑通的那条完整 Trace（dcdf7fbde1234f0798133418cf2e0b71）。
请你按 docs/TODO_LANGFUSE.md Step 5 的精读路线，一步一步带我把 Langfuse v4 界面里所有能看到的内容（左侧模块、Tree/Timeline/Graph/Log View、Preview/Metadata/Scores）以及这条 Trace 的 5 个核心环节完整看懂；我会边看界面边把截图或文字发给你一起拆解。
```
