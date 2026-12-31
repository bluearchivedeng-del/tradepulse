# AGENTS.md

AI 编程助手与自动化 Agent 的仓库边界、安全红线与验证入口。

## 模块边界

- **`src/`（控制面与 AI 底座）**：
  - `orchestrator/`：LangGraph 菜单自选并行调度、双容器 RPC 客户端、跨 Skill `PostHook`、错误留档、超期提醒与 `--only` 定向模式。
  - `skills/`、`mcp/`：动态 Skill 按需加载；固定 6 个只读原子工具与标准 MCP `stdio` 服务端（`search_texts` 透明集成 Hybrid RAG 并三级降级至 SQL `LIKE`）。
  - `rag/`：Qdrant Hybrid RAG 引擎（`schema.py` UUIDv5/指纹、`context.py` 6 槽上下文信封、`tokenizer.py` 纯标准库多语种稀疏编码、`providers.py` MRL 1024d Embedding 与 Fail-Open Reranker、`qdrant_store.py` `on_disk` + `SQ8/BQ` 量化重算 + `Modifier.IDF` + `is_tenant` 聚簇 + 维度防混写、`ingest.py` 只读增量断点续传与墓碑清理、`query_transform.py` 0-LLM Multi-Query、`retriever.py` L0→L4 漏斗与实体防刷屏、`eval_rag.py` 35 题 5 基线评测）。
  - `codeagent/`：独立私有 `StateGraph(checkpointer=False)`（严格 `result` 通道、`abort_task` 反作弊、错误指纹、墙钟联动），唯一计算后端为断网容器 `code-sandbox`（`sandbox_server.py` + `DockerSandboxBackend`）。
  - `research/`：LangGraph 5 节点只读研究图（并发工具故障隔离、静态前缀缓存前置、Critic 全局能力地图与 SQL 审计、`code_tasks.py` 计算适配、V2 客观离线评测 `evals/` 与 10 个研究 Skill）。
  - `observability/`：Langfuse SDK v5 / OTel 原生薄适配层（默认关闭零开销、Fail-Open、`mask` + `mask_otel_spans` 双钩子脱敏、`start_retriever_span`）。
  - `tools/`、`llm/`、`registry.py`、`config.py`、`cli.py`：只读观测（`query_db`/`freshness`/`failure_store`）、统一 OpenAI JSON/Tool Calling（自适应交错思考、`cached_tokens` 统计、`fencing.py` 围栏脱敏）、16 个采集器单一事实源与 CLI 入口。
- **`runtime/`（贸易观测与隔离执行面）**：`skills/` 含 10 个数据源域目录（16 采集器）+ `kernel/`、`tp-extract/`、`tp-verify/`、`tp-collect/`、`tp-console/`（十节控制台；见 `runtime/skills/README.md`）；`tp/__init__.py` 懒加载桥接；`config.json`；`tools/skill_runner.py` 隔离沙箱内网 RPC。
- **`tests/`**：单元测试、编排回归与安全加固回归。

## 工程约束与安全红线

1. **`runtime/` 零第三方依赖**：`runtime/` 下 Python 代码仅允许使用 Python 标准库。
2. **密钥与敏感文件隔离**：
   - 严禁读取、输出、硬编码或提交 `.env`、`.env.langfuse`、`runtime/.env`、`*.key`、`*.pem`。
   - 仅允许只读核验 `*.db` / `*.sqlite*`，严禁提交数据库到 Git 或改写/清空生产库。
   - `FAS_API_KEY` 与 `EIA_API_KEY` 仅通过 HTTP `X-Api-Key` 请求头传递，禁止拼入 URL 查询参数；`EIA_API_KEY` 只注入 `eia` 采集子进程（`orchestrator` / `verifier` 显式置空，未配置时 `eia` 以中性措辞跳过而非报错）；日志与留档不得绕过 `src/config.py` 脱敏逻辑。
3. **安全防线不可削弱**：
   - 保留 `runtime/tools/skill_runner.py` 子进程最小白名单环境清洗与 fail-closed Bearer 鉴权；`src/codeagent/sandbox_server.py` fail-closed Bearer 鉴权、`strict_result` 与零密钥 worker（`compose.yaml` 中 `code-sandbox` 仅接 `internal: true` 的 `sandbox-net`、零卷挂载、`read_only: true`、`cap_drop: ALL`、无 `docker.sock`）；`src/codeagent/docker_backend.py` fail-closed 不降级主控执行。
   - 保留 `src/tools/query_db.py` 只读 SQL、`src/codeagent/` 私有 `StateGraph(checkpointer=False)` 零状态泄漏、`src/llm/fencing.py` / `src/llm/provider.py` 与 `tp-extract/engine.py` / `tp-extract/twse_labels.py` 围栏消毒防注入、`src/observability/langfuse.py` 默认关闭/Fail-Open/双钩子脱敏、`compose.langfuse.yaml` 与 `compose.qdrant.yaml` 仅绑定 `127.0.0.1`（零 `.env` 挂载、`cap_drop: ALL`，桥接网络仅接入 `orchestrator`）。
   - 保留 `runtime/skills/tp-console/` 全字段 HTML 转义、`http/https` 外链校验与禁脚本 CSP 头。
   - 禁止删除、弱化或跳过 `tests/test_security_hardening.py` 等安全回归测试。
4. **同步约定**：新增/调整采集器须同步更新 `src/registry.py`、`runtime/skills/tp-collect/collectors.md`（保留 `(装载名)` 与 `## 停采档案`，两者均由 `tests/test_registry.py` 同步校验）、`runtime/config.json` 及对应 `SKILL.md`；skill-runner 容器零 `src/` 挂载，`runtime/tools/skill_runner.py` 的 `_ENTRIES/_NEED_PROXY/_NEED_FAS_KEY/_NEED_EIA_KEY/_DEFAULT_TIMEOUTS/_HOST_GROUP` 与 `runtime/skills/tp-collect/scripts/run_one.py` 的 `_PROXY_MODS` 为 registry 派生表的手工镜像，须一并同步（由 `tests/test_registry.py` 镜像守卫校验）。
5. **本地预览边界**：伺服静态控制台须限定 `--directory runtime/reality_console`，切勿伺服仓库根目录。

## 验证命令

```bash
make test        # Docker 全量验证（单元测试与安全回归）
make check       # 容器、挂载、数据库、权限与模型环境自检
make only ONLY=eia            # 定向只跑指定采集器及其关联提取，随后 verify
make orchestrate-dry          # 编排菜单预演（不触网、不写库）
make verify                   # 断网守门、控制台生成与库备份
bash runtime/skills/tp-console/scripts/accept.sh   # 控制台零孤儿 SVG、CSV 幂等与 summary.json 校验
```

已安装 `docker/requirements.txt` 依赖的环境中等价执行：`python3 -m pytest tests -q`。改动安全边界或提示词渲染须完整通过 `tests/test_security_hardening.py` 与 `tests/test_prompt_render.py`。

## 代码阅读纪律

- 阅读超过 600 行的文件须按行号范围分段读完，禁止仅凭前几百行推测后半段逻辑。
