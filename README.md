# tradepulse

面向全球粮食、海运与东亚外贸快源的**贸易流观测平台与 Agent 驱动编排流水线**。

- **在线控制台**（GitHub Pages，每日 UTC 00:23 / 北京时间 08:23 自动更新）：<https://bluearchivedeng-del.github.io/tradepulse/>
- **核心文档**：[系统架构与运行全过程](docs/ARCHITECTURE.md) ｜ [研究图生命周期](docs/RESEARCH_GRAPH_LIFECYCLE.md) ｜ [独立 CodeAgent 设计](docs/CODEAGENT_DESIGN.md) ｜ [Qdrant Hybrid RAG 实现与消融指南](docs/RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md) ｜ [Langfuse v4 可观测部署](docs/LANGFUSE_SETUP_GUIDE.md)

## 核心功能

- **Agent 驱动的智能编排与分发（`src/orchestrator/`）**：基于 LangGraph 先只读观测 15 个采集器的表新鲜度、分片龄期、待提/待标数与近期失败记忆，由 LLM 菜单自选当日需要运行的采集模块（叠加确定性安全护栏与无 Key 自动降级），按 12 个主机组并行派发至隔离沙箱执行，并预留跨 Skill 局部早触发 `PostHook` 供内容整合扩展。
- **如实错误留档与自动告警**：采集/提取/Hook 任意环节失败时，全量脱敏落盘原始输出与 traceback 至 `scratch/reports/ERRORS-YYYYMMDD.md`（并写入固定序串行留档 `orchestrate-trace-*.md` 与未恢复失败记忆 `recent_failures.json`），附带零 token 确定性表龄期超期提醒；在 Actions 中由 `scripts/alert_issue.py` 对连续失败 ≥ 3 次、表超期或关键步骤异常自动维护唯一置顶告警 Issue，恢复后自动关闭。
- **贸易数据采集与控制台（`runtime/`）**：零第三方依赖（纯 Python 标准库），采集 15 个公开数据源（IMF PortWatch/TradeNow、USDA PSD/FGIS/ESR、航贸运价、乌克兰主权债、政策新闻哨兵，韩/台/越东亚外贸快源，以及台股 TWSE 月营收），写入 SQLite 并生成移动端适配的 9 节静态 HTML 观测台（`runtime/reality_console/index.html`，`§〇 近期更新动态` 按日持久化展示 Action 汇总 Token 消耗及近 14 日纯 SVG 趋势图）与 `summary.json`。
- **通用公告语义提取与台股备注增量标注（`tp-extract`）**：对 2 条非结构化公告源（韩关税厅旬/月报、越 NSO 快报）及台股月营收备注（`twse_remarks` → `tw_remark_labels`）执行双容器两阶段物理隔离提取/标注（沙箱缩减或去重筛新 → 主控围栏调用统一 LLM → 沙箱确定性硬守门落库），公告源留痕 `llm_extract_log`、台股按 `(code, remark_hash)` 去重缓存。
- **动态 Skill 检索、只读原子 MCP、隔离 CodeAgent 与研究循环图（`src/skills/`、`src/mcp/`、`src/codeagent/`、`src/research/`）**：采用「动态按需加载 Skill（`search_skills` / `load_skill`，内置 9 个跨源研究专题 Skill）+ 固定 6 个粗粒度只读原子 MCP 工具（`get_data_catalog` 支持表/视图列结构、全表官方龄期/超期状态、可配置样例行、低基数枚举取值与业务码表，`search_texts` 内部透明集成 Qdrant Hybrid RAG 并支持三级降级至只读 SQL `LIKE` 检索新闻/公告/台股备注）」架构，工具 Schema 恒定 `O(1)`；内置 LangGraph 5 节点研究循环图，具备并发只读工具调度（单槽故障隔离、墙钟超时熔断、同批失败 0-IO 短路与 `retryable` 提示）、4 节点静态前缀前置（优化 API Prefill Cache 命中率）、0-Token 确定性+LLM 混合 Critic 审校与全局能力地图真/假缺数鉴别、0-Token 全生命周期去重、同周期自适应交错思考 `reasoning_content` 与多节点共享隔离 CodeAgent 工具 `run_calc_task`（统一运行于断网科学计算容器 `code-sandbox`），支持标准 MCP `stdio` 客户端（Cursor / Claude Desktop）、`make research` 交互研究与 `make eval` V2 客观离线评测。
- **十亿级同构 Qdrant Hybrid RAG 文本检索引擎（`src/rag/`、`compose.qdrant.yaml`）**：从只读主库按 `(doc_key → UUIDv5, content_hash)` 幂等增量同步并支持断点续传与孤儿墓碑清理（绝不写入主库）；结合 `Qwen3-Embedding-8B` MRL 1024d（`on_disk=True` + SQ8/BQ 量化 Rescore + Query 非对称指令）、零三方依赖中/繁/韩/越/英多语种稀疏词法通道与 Qdrant `Modifier.IDF`、粗粒度 6 槽防稀释 `DocumentContext` 上下文信封、11 项 Filtered HNSW 前置过滤索引（`source` `is_tenant=True`、`date_int` `range=True`）、`Fusion.DBSF` + 0-LLM Multi-Query 外层加权融合、MMR 去重、`Qwen3-Reranker-8B` 严格 Fail-Open 精排与 L3.5 实体防刷屏，配套 35 题 5 基线离线召回评测（`make rag-eval`）、量化压测台（`make rag-bench`）与单变量受控消融（`make rag-ablation`）。
- **可选全链路可观测与评测看板（`src/observability/`、`compose.langfuse.yaml`）**：基于官方 Langfuse Python SDK v5（OpenTelemetry 原生）构建薄适配层，默认关闭零开销，按需对接自托管 Langfuse v4（仅绑 `127.0.0.1` + 私网桥接）；全链路记录主图/子图嵌套瀑布流、State 增量切片、0-Token 预取与 Critic Guardrail、RAG `retriever` Span、工具 Schema 与跨网关 `cached_tokens` 拆分，并注册序列化前 `mask` 与导出期 `mask_otel_spans` 双重脱敏钩子。
- **跨模块确定性守门（`tp-verify`）**：无网络、无密钥执行表内不变式与跨表对账，刷新控制台徽章并收口生成最终控制台与快照。

## 项目结构

```text
.
├── src/                        # LangGraph 技能编排、动态 Skill/MCP 底座、Hybrid RAG 与统一 LLM 层
│   ├── orchestrator/           # LangGraph 技能菜单自选并行调度、即时提取、PostHook 与原始错误留档
│   ├── skills/                 # 动态 Skill 自动发现、关键词检索与按需加载引擎（渐进式披露）
│   ├── mcp/                    # 固定 6 个只读原子工具集（search_texts 透明集成 Hybrid RAG）与纯标准库 MCP stdio 服务端
│   ├── rag/                    # 十亿级同构 Qdrant Hybrid RAG（schema / context / tokenizer / providers / qdrant_store / ingest / query_transform / retriever / eval_rag）
│   ├── codeagent/              # 独立私有 StateGraph(checkpointer=False) 隔离计算子图，统一经断网科学计算容器 code-sandbox RPC 执行
│   ├── research/               # LangGraph 5 节点只读研究循环图（并发工具容错与静态前缀缓存优化）、CodeAgent 适配、V2 离线评测及 9 个专题 Skill
│   ├── observability/          # 官方 Langfuse SDK v5（OTel 原生）薄适配层（默认关闭零开销、双钩子纵深脱敏、Fail-Open、Retriever Span）
│   ├── tools/                  # 确定性只读观测与轻量失败记忆（freshness / query_db / failure_store）
│   ├── llm/                    # 统一 OpenAI 兼容调用（JSON / Tool Calling / 自适应交错思考 / cached_tokens 解析）、外部文本围栏（fencing.py）与脱敏留档
│   ├── registry.py             # 15 个现役采集器元数据、节律与主机组单一事实源
│   └── config.py & cli.py      # 配置脱敏与命令行入口（check / orchestrate / mcp / research / eval / rag）
├── runtime/                    # 贸易流观测与采集执行面（纯标准库，支持持续扩展新数据源与技能）
│   ├── skills/                 # 9 个数据源域技能 + 5 个支撑技能（总览见 runtime/skills/README.md）
│   ├── tp/__init__.py          # 技能懒加载装载器（tp.<模块名>）
│   ├── main.py                 # 运维 CLI（backfill / collect / run / backup / status）
│   ├── config.json             # 监控海峡、港口、品种、国别与新闻关键词配置
│   └── tools/skill_runner.py   # 隔离执行沙箱内网 RPC（零模型密钥、白名单采集与硬守门落库）
├── scripts/                    # snapshot.sh、alert_issue.py、init_langfuse_env.py、bench_qdrant.py 与 ablation_rag.py
├── docs/                       # 系统架构、研究图生命周期、CodeAgent 设计、Hybrid RAG 指南、Langfuse 部署指引与数据标注规范
├── .github/workflows/          # CI 校验（ci.yml）与每日自动流水线（daily.yml，UTC 00:23 / 北京 08:23）
├── compose.yaml                # 四容器最小权限与物理密钥隔离（orchestrator / skill-runner / verifier + 按需 code-sandbox）
├── compose.qdrant.yaml         # 可选本地 Qdrant 向量数据库编排（仅绑定 127.0.0.1，零 .env 挂载，配套私网桥接 compose.qdrant-bridge.yaml）
├── compose.langfuse.yaml       # 可选本地自托管 Langfuse v4 6 容器可观测编排（仅绑定 127.0.0.1，配套私网桥接 compose.langfuse-bridge.yaml）
├── Makefile                    # 核心运维入口
└── tests/                      # 单元测试、编排回归与安全加固回归
```

## 快速开始

前置：Docker 与 Docker Compose（配置项见 [.env.example](.env.example)）。

```bash
cp .env.example .env            # 按需填写 DEEPSEEK_API_KEY（规划与提取共用，留空自动降级）与 FAS_API_KEY
make build                      # 构建全部容器镜像（orchestrator / skill-runner / verifier + code-sandbox）
make sandbox-build              # 仅重新构建断网科学计算沙箱镜像（code-sandbox：numpy/pandas/scipy/sklearn/statsmodels）
make check                      # 环境自检
make restore-db                 # 拉取最新快照（历史按日恢复：make restore-db FORCE=1 DATE=YYYYMMDD）
make daily                      # 双容器 LangGraph 菜单自选采集与即时公告提取（预演：make orchestrate-dry）
make verify                     # 跨模块确定性守门、控制台生成与本地库备份（无网络、无密钥）
make mcp                        # 启动只读 MCP stdio 服务端（动态 Skill + 6 个固定原子工具）
make research                   # 只读交互式贸易研究（自动拉起断网 code-sandbox 科学计算容器；单问：make research Q="问题" SAVE=1；免 Key 检索：make research SEARCH="半导体"）
make eval                       # Research Agent V2 客观离线评测与 A/B 对比（运行问答时自动拉起 code-sandbox；题单：make eval LIST=1）
make qdrant-up                  # 可选：启动本地 Qdrant 向量数据库（停止：make qdrant-down；状态：make qdrant-status）
make rag-sync                   # 可选：从只读主库增量同步文本语料至 Qdrant（诊断：make rag-status；检索：make rag-search Q="关键词"）
make rag-eval                   # 可选：运行 35 题 × 5 基线 RAG 离线召回评测（压测：make rag-bench；消融：make rag-ablation）
make langfuse-init              # 可选：首次生成本地自托管 Langfuse v4 强随机密钥 .env.langfuse（详见 docs/LANGFUSE_SETUP_GUIDE.md）
make langfuse-up                # 可选：启动本地 Langfuse v4 可观测看板（停止：make langfuse-down）
make test                       # 全量单元测试与安全回归
```

预览静态控制台（仅伺服产物子目录）：

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory runtime/reality_console
```

## 安全与隔离边界

- **四容器物理隔离与最小权限**：均以非 root（`1000:1000`）、`cap_drop: ALL` 运行且不挂载 `docker.sock`；`orchestrator` 持模型密钥且对 `./runtime` 只读并剥离 `FAS_API_KEY`，`skill-runner` 零模型密钥且仅对 `default` 私网开放白名单 RPC 负责采集与硬守门写库，`verifier` 断网无密钥，按需启用的 `code-sandbox` 仅接 `internal: true` 断网 `sandbox-net`（零卷挂载、只读根文件系统、零业务/模型密钥，且每请求 worker 剥离全部环境变量）；可选的 `compose.qdrant.yaml` 与 `compose.langfuse.yaml` 仅绑 `127.0.0.1`、零 `.env` 挂载并仅经桥接网络向 `orchestrator` 开放。
- **围栏消毒、只读查询与 XSS 防护**：`src/llm/fencing.py` 统一消毒外部不可信输入（零宽/控制符、同形字、特权标签与伪造轮次）；`src/tools/query_db.py` 仅允许单条只读 SQL；控制台全字段 HTML 转义并附加禁脚本 CSP 头。

## 开源许可

[MIT License](LICENSE)
