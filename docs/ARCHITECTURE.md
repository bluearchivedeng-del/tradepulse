# tradepulse 系统架构

> 关联文档：[研究图生命周期](RESEARCH_GRAPH_LIFECYCLE.md) ｜ [CodeAgent 设计](CODEAGENT_DESIGN.md) ｜ [Qdrant Hybrid RAG](RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md) ｜ [Langfuse 部署](LANGFUSE_SETUP_GUIDE.md) ｜ [台股备注标注规范](TW_REMARK_LABELING_SPEC.md)

## 1. 四容器物理隔离边界（`compose.yaml`）

全部容器以非 root `1000:1000`、`cap_drop: ALL`、`no-new-privileges:true`、零 `docker.sock` 运行。

| 服务 | 角色 | 密钥与环境 | 卷挂载 / 权限 | 网络边界 |
|---|---|---|---|---|
| **`orchestrator`** | LangGraph 主控、统一 LLM 调用、自检/单测 | `DEEPSEEK_API_KEY`、一次性 `TPA_RUNNER_TOKEN` / `TPA_SANDBOX_TOKEN`；显式清空 `FAS_API_KEY` / `EIA_API_KEY` | `./src:ro`、`./tests:ro`、`./scripts:ro`、`./runtime:ro`、`./scratch:rw` | `default` 调 `skill-runner:8765` + `sandbox-net` 调 `code-sandbox:8766` + 外网 LLM API |
| **`skill-runner`** | 隔离采集沙箱与 DB 采集写口 | `FAS_API_KEY`（仅注入 `exportsales`）、`EIA_API_KEY`（仅注入 `eia`）、`TPA_DAILY_PROXY`、一次性 `TPA_RUNNER_TOKEN`；零模型密钥 | `./runtime:ro`、`./runtime/data:rw`、`./src/llm/fencing.py:ro` | 仅接 `default` 私网 `:8765`（无宿主机端口）+ 官方数据源外网 |
| **`verifier`** | 确定性守门、静态控制台与库备份 | 零密钥（无 `env_file`） | `./runtime:ro`、`./runtime/data:rw`、`./runtime/reality_console:rw`、`./scratch/reports:ro` | `network_mode: none`（物理断网） |
| **`code-sandbox`** *(profile=sandbox)* | CodeAgent 唯一科学计算容器（`numpy`/`pandas`/`scipy`/`sklearn`/`statsmodels`） | 仅一次性 `TPA_SANDBOX_TOKEN`（每请求 worker 剥离全空环境） | 零卷挂载、`read_only: true`、`tmpfs: /tmp(noexec,nosuid,64m)`、`pids=64`、`mem=768m`、`cpus=2.0` | 仅接 `internal: true` 断网 `sandbox-net`（无外网、无宿主机端口） |

- **可选隔离扩展**：`compose.qdrant.yaml` 与 `compose.langfuse.yaml` 仅绑 `127.0.0.1`、零 `.env` 挂载、`cap_drop: ALL`，通过 `compose.*-bridge.yaml` 仅桥接 `orchestrator`。
- **SQLite 日志模式**：`runtime/skills/kernel/db.py` 保持默认 `DELETE` 模式（不启 WAL）+ `timeout=30s` / `busy_timeout=30000`，以兼容 `orchestrator` 的 `./runtime:ro` 只读挂载。

```mermaid
flowchart LR
    GHA["daily.yml / Makefile"] --> ORCH["orchestrator (持 LLM Key · runtime:ro)"]
    ORCH <-->|"私网 RPC + Bearer"| RUN["skill-runner (零 LLM Key · data:rw)"]
    ORCH -->|"fencing 消毒"| LLM["LLM API"]
    ORCH <-->|"sandbox-net (断网)"| SB["code-sandbox"]
    RUN --> SRC["16 官方源"]
    RUN --> DB[("trade_pulse.db")]
    ORCH -.->|"ro 只读"| DB
    VER["verifier (network_mode: none)"] <--> DB
    VER --> CON["reality_console + backup"]
```

## 2. 每日自动化流水线（`.github/workflows/daily.yml`，UTC 00:23）

1. **快照恢复**：`scripts/snapshot.sh restore` 从 Release `snapshots` 拉取最新 `trade_pulse.db` 与 `scratch/recent_failures.json`。
2. **双容器编排采集（`make daily`）**：生成一次性 256-bit `TPA_RUNNER_TOKEN`，拉起 `skill-runner` 并运行 `orchestrator`（支持手动 `workflow_dispatch` 的 `full` / `verify_only` / `only_modules` 定向模式），`EXIT trap` 结束即销毁沙箱容器。
3. **断网守门与渲染（`make verify`）**：`verifier` 串行执行 `tp-verify/verifier.py` → `tp-console/reality_console.py` → `runtime/main.py backup`。
4. **发布与告警**：`snapshot.sh publish` 更新 Release（`snapshots` 留最新 1 期、`snapshots-archive` 留 14 天）并部署 GitHub Pages；`scripts/alert_issue.py` 对连续失败 ≥3 次、表超期或步骤异常维护唯一告警 Issue（恢复后自动关闭）；`scratch/reports/` 与 `scratch/llm-traces/` 仅作为 30 天 Actions Artifact 留存。

## 3. LangGraph 双容器编排关键点（`src/orchestrator/`）

```mermaid
flowchart TD
    S(("START")) --> O["observe_context: 只读新鲜度/分片/待提数/失败记忆/SKILL.md/WASDE·STEO"]
    O --> P["select_skills: LLM 选单 + apply_guardrails (无 Key 降级 deterministic_plan / --only 定向)"]
    P -->|"--dry-run 或空选集"| SUM["step_summarize: 更新失败记忆/超期检测/固定序落盘"]
    P -->|"Send 按 13 主机组并发扇出"| L["run_lane: /run 采集 → 即时两阶段 tp-extract → notify"]
    L -.->|"requires 子集一齐立即触发"| H["早触发 PostHook (SKILL_OUTPUT_FENCE)"]
    L --> PH["run_post_hooks"] --> SUM --> E(("END"))
    H -.-> PH
```

- **菜单观测（`menu.py`）**：按 `TABLE_PARTITIONS` 解析共享表分片（`partner_monthly:TW/VN`）；按规约 `list_keys` 统计 `text_archive` 待提/指纹变更复提数与近 `window_months` 期未缓存 `tw_remark_labels` 新备注数；合入近 3 天 `recent_failures.json` 及 `wasde_release_dates` / `steo_release_dates`。
- **规划与护栏（`planner.py`）**：`validate_plan_output` 校验 16 模块不重不漏；`apply_guardrails` 强制拉回 `daily` 源、`overdue` 源、`failed_recently` 源、WASDE / STEO 发布窗（次日 UTC 起 0–2 天）、`koreakcs` 2–3 月周一/15 日修订窗及 `twse` 12 日后未入库与 15 日/2 月 18 日月中回刷窗；`--only` 定向模式跳过规划器与护栏仅执行白名单模块；采集被跳过但 `pending_extract > 0` 时自动派生 `extract:<source>` 补提通道。
- **主机组并发与沙箱执行（`registry.py`、`skill_runner.py`）**：16 采集器归并 13 主机组（组间并发、组内串行 + 服务端主机锁）；`skill_runner.py` fail-closed Bearer 鉴权（`hmac.compare_digest` + `Connection: close`）、硬编码 `_ENTRIES` 白名单、最小子进程环境清洗（仅 `exportsales` 注入 `FAS_API_KEY`、仅 `eia` 注入 `EIA_API_KEY`）、直连失败按 `_NEED_PROXY` 代理补跑、静默失败关键字检测。
- **两阶段物理隔离提取/标注（`executor.py` ↔ `skill_runner.py` ↔ `tp-extract`）**：
  - `POST /extract/prepare`（沙箱）：缩减公告 Markdown 或筛出未缓存 `(code, remark_hash)`，仅返纯数据（不下发 `system_prompt`）；
  - 主控围栏盲提（`orchestrator`）：本地只读加载 `specs.py`/`engine.py`/`twse_labels.py`，经 `fencing.py` 消毒后调 `src/llm/provider.py:call_openai_json`；
  - `POST /extract/commit`（沙箱）：重算 `content_hash` 防 TOCTOU（冲突返 `409`）+ 确定性硬守门原子落库。
- **留档收口（`runlog.py`、`failure_store.py`）**：并发期仅写线程安全内存缓冲，收口按 `HOST_GROUPS` 固定序落盘 `orchestrate-YYYYMMDD.md`、`orchestrate-trace-*.md`、`run-usage.json`，仅在有故障/超期时落盘 `ERRORS-YYYYMMDD.md`。

## 4. 下游断网守门与控制台（`make verify`）

- **`tp-verify/verifier.py`**：校验 `korea_flash` 收支平衡/旬段单调/暂确漂移、`taiwan`/`vietnam`/`korea_cross` 跨表对账、`freight` BDI 单日 `|>15%|` 跳变、`twse` 近 6 期完整度与 `tw_remark_labels` 不变式、`eia` STEO 全球及供给/需求阵营 19 条物理量级带，结果写 `cross_verify` 表与 `verify_report.json`。
- **`tp-console/reality_console.py`**：生成 10 节静态 HTML（含 `§九 全球原油供需与库存`：`sections/energy/` 纯物理 STEO 7 张月度折线图 + `.en-stat` 高亮条 + 1 行供需增量天平；16 项分国别与 `regime_verdict` 留存后台与 `summary.json` 供研究 Agent 消费；原 `§九 发布状态` 顺延 `§十 #s10`）、内联 SVG（含 `§〇` 近 14 日 Token 堆叠图）、10 张 CSV（含 `eia_steo_vintage.csv`）与 `summary.json`；全字段 HTML 转义、`http/https` 外链白名单、禁脚本 CSP 头。

## 5. 核心模块速查

| 模块 | 核心技术点 | 调用方 |
|---|---|---|
| `src/llm/fencing.py` | 纯标准库外部文本围栏（剥零宽/双向/标签字符、不动点防嵌套逃逸、中和伪造轮次） | `provider.py`、`tp-extract`、`orchestrator/graph.py`、`mcp/tools.py` |
| `src/llm/provider.py` | OpenAI JSON/Tool Calling、SSE 流式保活、自适应交错思考（400 自动剥离缓存）、跨网关 `cached_tokens` 统计、Schema 重试、`trace.py` 脱敏留档 | `planner.py`、`executor.py`、`research/graph.py`、`codeagent/llm.py`、`evals/runner.py` |
| `src/observability/langfuse.py` | Langfuse SDK v5 / OTel 原生适配，默认关闭、Fail-Open、`mask` + `mask_otel_spans` 双钩子脱敏、`start_retriever_span` | `provider.py`、`research/graph.py`、`codeagent/graph.py`、`orchestrator/graph.py`、`mcp/tools.py`、`rag/eval_rag.py`、`evals/runner.py` |
| `src/skills/` & `src/mcp/` | 动态 Skill 检索加载 + 固定 6 只读原子工具与标准 MCP `stdio` 服务端（`search_texts` 集成 Hybrid RAG 并三级降级） | `cli.py:cmd_mcp`、`research/graph.py` |
| `src/rag/` | Qdrant Hybrid RAG（UUIDv5 增量同步、6 槽 `DocumentContext`、多语种稀疏编码、`on_disk` + `SQ8/BQ`、`Modifier.IDF`、`Fusion.DBSF` + Multi-Query + Fail-Open Reranker、35 题评测） | `mcp/tools.py:search_texts`、`cli.py:cmd_rag`、`scripts/ablation_rag.py` |
| `src/codeagent/` | 私有 5 节点 `StateGraph(checkpointer=False)` + `DockerSandboxBackend` / `sandbox_server.py`（断网容器 fail-closed） | `src/research/code_tasks.py` |
| `src/research/` | 5 节点研究循环图、并发工具容错、静态前缀缓存、混合 Critic、V2 离线评测 `evals/`、10 个研究 Skill | `cli.py:cmd_research`、`cli.py:cmd_eval` |
| `src/tools/` & `src/registry.py` | `freshness.py` / `query_db.py`（`mode=ro` + 5s 超时） / `failure_store.py`；16 现役 + 17 停采单一事实源 | `orchestrator/*`、`mcp/tools.py`、`cli.py`、`tests/test_registry.py` |
| `runtime/` | 纯标准库：16 采集器（`skills/src-*`）、`kernel/`、`tp-extract/`、`tp-verify/`、`tp-console/`、`tp/__init__.py`、`tools/skill_runner.py` | `skill-runner` / `verifier` 容器 |

## 6. 产物路径速查

| 路径 | 写入方 | 持久化去向 |
|---|---|---|
| `runtime/data/trade_pulse.db` | `skill-runner` / `verifier` | Release `snapshots`（不进 Git） |
| `runtime/reality_console/*` | `verifier` | GitHub Pages |
| `scratch/reports/{orchestrate,ERRORS,orchestrate-trace}-*.md`、`run-usage.json` | `orchestrator` | Actions `reports-*` Artifact（30 天）；`run-usage.json` 写入 `console_changelog` |
| `scratch/llm-traces/llm-*.md`、`codeagent-*.md` | `orchestrator` | Actions `llm-traces-*` Artifact（30 天，不公开） |
| `scratch/recent_failures.json` | `orchestrator` | Release `snapshots` |
| `scratch/rag_sync_state.json`、`scratch/evals/*` | `orchestrator` | 本地持久化（不进 Git） |

## 7. 扩展点速查

1. **新增/调整采集器**：同步 4 处——`runtime/skills/src-<域>/` + `runtime/tp/__init__.py` + `runtime/main.py`、`src/registry.py`、`runtime/skills/tp-collect/collectors.md`（保留 `(装载名)` 与 `## 停采档案`）、`runtime/config.json`（及 `skill_runner.py` 映射），以 `make test` 验证。
2. **新增公告语义提取源**：在 `runtime/skills/tp-extract/specs.py` 注册 `SourceSpec`，在 `src/registry.py` 绑定 `extract_source`。
3. **跨 Skill 早触发 `PostHook`**：调用 `src.orchestrator.register_post_hook(PostHook(name, requires, description, handler))`，`ctx["fenced_tails"]` 已自动经 `SKILL_OUTPUT_FENCE` 消毒。
4. **新增动态研究 Skill**：在 `src/research/skills/<名>/SKILL.md` 添加带 YAML frontmatter（`name/category/description/tags/tables/tools`）的文档，零代码自动发现。
