# AGENTS.md

AI 编程助手与自动化 Agent 的仓库边界、安全红线与验证入口。

## 模块边界

- **`src/`（LangGraph 技能编排、动态 Skill/MCP 底座、Qdrant Hybrid RAG 与统一 LLM 层）**：含 `orchestrator/`（技能菜单自选并行调度、双容器 RPC 客户端、跨 Skill `PostHook`、原始错误留档与超期提醒）、`skills/`（动态 Skill 检索与按需加载）、`mcp/`（固定 6 个只读原子工具与标准 MCP `stdio` 服务端，其中 `search_texts` 内部透明集成 Hybrid RAG 与三级优雅降级）、`rag/`（十亿级同构 Qdrant Hybrid RAG：`schema.py` 确定性 UUIDv5/指纹、`context.py` 粗粒度 6 槽通用上下文信封与声明式数据源注册表、`tokenizer.py` 零依赖中繁韩越英多语种稀疏编码、`providers.py` DeepInfra MRL 1024d Embedding 与 Fail-Open Cross-Encoder Reranker + Keep-Alive 连接池/LRU 缓存、`qdrant_store.py` `on_disk` + `SQ8/BQ` 量化重算 + `Modifier.IDF` + `is_tenant` 聚簇 + `corpus/source_type` 索引 + 维度防混写、`ingest.py` 只读主库增量断点续传与孤儿墓碑清理、`retriever.py` L0→L4 四级漏斗与实体防刷屏、`eval_rag.py` + `eval_dataset.json` 35 题 5 基线离线召回评测）、`codeagent/`（独立私有 `StateGraph` 隔离计算子图：`checkpointer=False`、严格结果通道、`abort_task` 反作弊、细粒度错误指纹、墙钟联动、通用挂载助手，以及唯一计算后端 `code-sandbox` 断网科学计算容器服务端 `sandbox_server.py` 与 `DockerSandboxBackend`）、`research/`（LangGraph 5 节点只读研究循环图、并发只读工具单槽故障隔离/超时熔断/同批错误短路、4 节点静态前缀前置以利 API Prefill Cache、Critic 全局能力地图真/假缺数鉴别与 SQL 逻辑审计、`code_tasks.py` 多节点共享计算适配与防接力死磕护栏、V2 客观离线评测 `evals/` 与 9 个跨源方法论 Skill）、`observability/`（官方 Langfuse Python SDK v5 / OTel 原生薄适配层：默认关闭零开销、Fail-Open、`mask` + `mask_otel_spans` 双钩子纵深脱敏与 `start_retriever_span`）、`tools/`（确定性只读观测与轻量失败记忆：`query_db.py`、`freshness.py`、`failure_store.py`）、`llm/`（统一 OpenAI JSON/Tool Calling 调用、自适应交错思考 `reasoning_content` 同周期透传与 400 自动剥离缓存、跨网关 `cached_tokens` 提取与全进程 Token 累加、`fencing.py` 外部文本围栏与脱敏留档）、`registry.py`（15 个采集器单一事实源）、`config.py`、`cli.py`。
- **`runtime/`（贸易观测与隔离执行面）**：`skills/` 含 9 个数据源域目录（15 个采集器）+ `kernel/`、`tp-extract/`、`tp-verify/`、`tp-collect/`、`tp-console/`（目录索引见 `runtime/skills/README.md`）；`tp/__init__.py` 懒加载桥接；`config.json` 配置；`tools/skill_runner.py` 隔离执行沙箱内网 RPC。
- **`tests/`**：单元测试、编排端到端回归与安全加固回归。

## 工程约束与安全红线

1. **`runtime/` 零第三方依赖**：`runtime/` 下 Python 代码仅允许使用 Python 标准库。
2. **密钥与敏感文件隔离**：
   - 严禁读取、输出、硬编码或提交 `.env`、`.env.langfuse`、`runtime/.env`、`*.key`、`*.pem`。
   - 仅允许以只读方式核验 `*.db` / `*.sqlite*`，严禁提交数据库到 Git 或改写/清空生产库。
   - `FAS_API_KEY` 仅通过 HTTP `X-Api-Key` 请求头传递，禁止拼入 URL 查询参数；日志与留档不得绕过 `src/config.py` 脱敏逻辑。
3. **安全防线不可削弱**：
   - 保留 `runtime/tools/skill_runner.py` 子进程最小白名单环境变量清洗与 Bearer Token 鉴权（fail-closed）、`src/codeagent/sandbox_server.py` 独立断网计算容器 Bearer Token 鉴权（fail-closed）、严格结果通道 `strict_result` 与 worker 零密钥环境清洗（`compose.yaml` 中 `code-sandbox` 仅接 `internal: true` 的 `sandbox-net`、零卷挂载、`read_only: true`、`cap_drop: ALL`、无 `docker.sock`）、`src/codeagent/docker_backend.py` fail-closed 绝不降级至主控进程执行、`src/tools/query_db.py` 只读 SQL、`src/codeagent/` 私有 `StateGraph(checkpointer=False)` 零状态泄漏与围栏脱敏、`src/llm/fencing.py` / `src/llm/provider.py` 与 `tp-extract/engine.py` / `tp-extract/twse_labels.py` 围栏消毒防注入、`src/observability/langfuse.py` 默认关闭/Fail-Open/双钩子脱敏、`compose.langfuse.yaml` 与 `compose.qdrant.yaml` 仅绑定 `127.0.0.1`（零 `.env` 挂载、`cap_drop: ALL`，`compose.qdrant-bridge.yaml` 仅桥接 `orchestrator`）。
   - 保留 `runtime/skills/tp-console/` 全字段 HTML 转义、`http/https` 外链校验与禁脚本 CSP 头。
   - 禁止删除、弱化或跳过 `tests/test_security_hardening.py` 等安全回归测试。
4. **同步约定**：新增/调整采集器须同步更新 `src/registry.py`、`runtime/skills/tp-collect/collectors.md`（保留 `(装载名)` 与 `## 停采档案` 供单测同步校验）、`runtime/config.json` 及对应 `SKILL.md`。
5. **本地预览边界**：伺服静态控制台须限定 `--directory runtime/reality_console`，切勿伺服仓库根目录。

## 验证命令

```bash
make test        # Docker 全量验证（单元测试与安全回归）
make check       # 容器、挂载、数据库、权限与模型环境自检
```

已安装 `docker/requirements.txt` 依赖的环境中等价执行：`python3 -m pytest tests -q`。改动安全边界或提示词渲染须完整通过 `tests/test_security_hardening.py` 与 `tests/test_prompt_render.py`。

## 代码阅读纪律

- 阅读超过 600 行的文件须按行号范围分段读完，禁止仅凭前几百行推测后半段逻辑。
