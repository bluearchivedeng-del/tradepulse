# tradepulse

面向全球粮食、海运、原油供需与东亚外贸快源的贸易流观测平台与 Agent 编排流水线。

- **在线控制台**（GitHub Pages，每日 UTC 00:23 自动更新）：<https://bluearchivedeng-del.github.io/tradepulse/>
- **技术文档**：[系统架构](docs/ARCHITECTURE.md) ｜ [研究图生命周期](docs/RESEARCH_GRAPH_LIFECYCLE.md) ｜ [CodeAgent 设计](docs/CODEAGENT_DESIGN.md) ｜ [Qdrant Hybrid RAG](docs/RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md) ｜ [Langfuse 部署](docs/LANGFUSE_SETUP_GUIDE.md) ｜ [台股备注标注规范](docs/TW_REMARK_LABELING_SPEC.md)

## 核心技术点

- **采集与静态控制台（`runtime/`）**：纯 Python 标准库零三方依赖；16 个现役采集器（含美国 EIA STEO 月度全球/分国别原油产需与 OECD 商业库存）写入 SQLite，生成 10 节静态 HTML 控制台（`runtime/reality_console/index.html`）与 `summary.json`。
- **LangGraph 双容器编排（`src/orchestrator/`）**：只读观测表新鲜度、待提/待标数与近期失败记忆 → LLM 菜单自选 + 确定性护栏（无 Key 自动降级，另支持 `make only ONLY=<采集器>` 定向模式）→ 按 13 主机组并发派发至 `skill-runner` → 局部早触发 `PostHook` → 脱敏留档 `ERRORS-*.md` 与 `scripts/alert_issue.py` 自动维护告警 Issue。
- **两阶段隔离提取与标注（`tp-extract`）**：韩/越官方公告（`korea_flash` / `vnfast`）与台股月营收备注（`twse_remarks` → `tw_remark_labels`）采用「沙箱缩减/筛新 → 主控围栏调用 LLM → 沙箱校验与硬守门落库」。
- **动态 Skill + 固定 MCP + 研究图（`src/skills/`、`src/mcp/`、`src/research/`）**：按需加载 10 个研究 Skill（含原油 `energy-stocks-steo-chain`）+ 固定 6 个只读原子 MCP 工具（`stdio`）；5 节点 LangGraph 研究循环图支持并发只读工具故障隔离、静态前缀缓存优化、0-Token+LLM 混合 Critic 与 V2 客观离线评测（`make eval`）。
- **隔离科学计算（`src/codeagent/`）**：独立私有 `StateGraph(checkpointer=False)`，`run_calc_task` 统一经断网计算容器 `code-sandbox`（`numpy`/`pandas`/`scipy`/`sklearn`/`statsmodels`）严格 `result` 通道执行，支持 `abort_task` 反作弊与错误指纹熔断。
- **Qdrant Hybrid RAG 检索引擎（`src/rag/`、`compose.qdrant.yaml`）**：只读主库按 `(UUIDv5, content_hash)` 增量同步与断点续传；`Qwen3-Embedding-8B` MRL 1024d（`on_disk` + `SQ8/BQ` 量化重算）+ 纯标准库多语种稀疏词法（Qdrant `Modifier.IDF`）+ 6 槽 `DocumentContext` + `Fusion.DBSF` + 0-LLM Multi-Query + `Qwen3-Reranker-8B` Fail-Open 精排，透明集成进 `search_texts` 并三级降级至 SQL `LIKE`。
- **可选可观测（`src/observability/`、`compose.langfuse.yaml`）**：Langfuse SDK v5 / OTel 原生薄适配层，默认关闭零开销、Fail-Open、序列化/导出双钩子脱敏，支持自托管 Langfuse v4。
- **断网确定性守门（`tp-verify`）**：无网络、无密钥执行跨表对账与 7 项确定性守门（含 EIA STEO 19 条物理量级带）、刷新徽章与本地库备份。

## 项目结构

```text
.
├── src/                        # 编排控制面、MCP/Skill、Hybrid RAG、CodeAgent、研究图与统一 LLM 层
│   ├── orchestrator/           # LangGraph 菜单编排、RPC 客户端、PostHook 与运行留档
│   ├── skills/                 # 动态 Skill 自动发现、检索与按需加载
│   ├── mcp/                    # 固定 6 个只读原子工具与标准 MCP stdio 服务端
│   ├── rag/                    # Qdrant Hybrid RAG（schema/context/tokenizer/providers/qdrant_store/ingest/query_transform/retriever/eval_rag）
│   ├── codeagent/              # 私有 StateGraph 计算子图与断网容器 code-sandbox 服务端/客户端
│   ├── research/               # 5 节点研究循环图、CodeAgent 适配、V2 评测与 10 个研究 Skill
│   ├── observability/          # Langfuse SDK v5 / OTel 适配层
│   ├── tools/                  # 只读观测工具（freshness / query_db / failure_store）
│   ├── llm/                    # OpenAI 兼容调用（JSON/Tools/交错思考/cached_tokens）、fencing 围栏与 Trace
│   └── registry.py / config.py / cli.py
├── runtime/                    # 贸易采集与控制台执行面（纯标准库）
│   ├── skills/                 # 10 个数据源域技能 + 5 个支撑技能（见 runtime/skills/README.md）
│   ├── tp/__init__.py          # 采集器懒加载桥接
│   ├── main.py & config.json   # 运维 CLI 与监控配置
│   └── tools/skill_runner.py   # 隔离执行沙箱内网 RPC
├── scripts/                    # snapshot.sh / alert_issue.py / init_langfuse_env.py / bench_qdrant.py / ablation_rag.py
├── docs/                       # 技术设计、规范与部署文档
├── compose*.yaml & Makefile    # 容器编排与运维入口
└── tests/                      # 单元测试、编排回归与安全加固回归
```

## 常用命令

前置：Docker 与 Docker Compose（环境变量见 [.env.example](.env.example)）。

```bash
cp .env.example .env            # 按需配置 DEEPSEEK_API_KEY / FAS_API_KEY / EIA_API_KEY（留空则 eia 采集中性跳过）
make build                      # 构建全量镜像（orchestrator / skill-runner / verifier + code-sandbox）
make check                      # 环境与服务连通自检
make restore-db                 # 拉取最新库快照（按日：FORCE=1 DATE=YYYYMMDD）
make daily                      # 双容器编排采集与提取（预演：make orchestrate-dry；定向：make only ONLY=eia[,mod2]）
make verify                     # 断网确定性守门、静态控制台生成与库备份
make mcp                        # 启动只读 MCP stdio 服务端
make research                   # 交互式只读研究（单问：Q="问题" SAVE=1；检索 Skill：SEARCH="词"）
make eval                       # Research Agent V2 离线评测（题单：LIST=1）
make qdrant-up / rag-sync       # 可选：启动 Qdrant 与增量同步（检索：make rag-search Q="词"）
make rag-eval / rag-bench / rag-ablation  # 可选：RAG 离线评测 / 量化压测 / 消融实验
make langfuse-init / langfuse-up          # 可选：初始化并启动本地 Langfuse v4
make test                       # 容器内全量单元测试与安全回归
```

本地预览静态控制台（仅伺服产物目录）：

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory runtime/reality_console
```

## 安全与隔离边界

- **四容器物理隔离**：均以非 root `1000:1000`、`cap_drop: ALL`、无 `docker.sock` 运行；`orchestrator` 持模型密钥且 `./runtime:ro`、清空 `FAS_API_KEY` / `EIA_API_KEY`；`skill-runner` 零模型密钥且仅开放内网白名单 RPC（`FAS_API_KEY` 仅注入 `exportsales`、`EIA_API_KEY` 仅注入 `eia`，均经 `X-Api-Key` 请求头出站）；`verifier` 物理断网零密钥；`code-sandbox` 仅接 `internal: true` 断网 `sandbox-net`、零卷挂载、`read_only: true`、零密钥 worker。
- **可选扩展隔离**：`compose.qdrant.yaml` 与 `compose.langfuse.yaml` 仅绑 `127.0.0.1`、零 `.env` 挂载，仅经私网桥接供 `orchestrator` 访问。
- **输入输出防护**：`src/llm/fencing.py` 统一围栏消毒外部文本；`src/tools/query_db.py` 强制单条只读 SQL；控制台全字段 HTML 转义与禁脚本 CSP。

## 开源许可

[MIT License](LICENSE)
