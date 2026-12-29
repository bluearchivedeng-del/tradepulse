# tradepulse 演进路线与 TODO

> 当前基线已完成：四容器物理隔离与 15 源每日编排、动态 Skill + 固定 6 工具只读 MCP、LangGraph 5 节点研究循环图（并发只读工具容错、4 节点静态前缀前置以利 API Prefill Cache、0-Token + LLM 混合 Critic 与能力地图）、独立断网科学计算容器 `code-sandbox` 与 CodeAgent 私有子图、V2 客观离线评测、官方 Langfuse SDK v5（OTel 原生）可观测接入，以及 Qdrant 十亿级同构 Hybrid RAG（MRL 1024d + SQ8/BQ 量化 + `Modifier.IDF` + DBSF + Multi-Query + Cross-Encoder Rerank + 35 题 5 基线评测与受控消融）。
>
> 关联文档：[系统架构全景](ARCHITECTURE.md) ｜ [研究图生命周期](RESEARCH_GRAPH_LIFECYCLE.md) ｜ [CodeAgent 设计](CODEAGENT_DESIGN.md) ｜ [RAG 架构设计](RAG_ARCHITECTURE_DESIGN.md) ｜ [RAG 学习与消融手册](RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md) ｜ [Langfuse 部署指南](LANGFUSE_SETUP_GUIDE.md)

---

## 工程约束（适用于全部后续演进）

1. **`runtime/` 严格零第三方依赖**：RAG 索引、向量客户端、LangGraph Checkpointer / Store 等新增能力均位于 `src/` 下，严禁向 `runtime/` 引入三方包。
2. **只读生产库边界**：生产库 `runtime/data/trade_pulse.db` 保持只读访问；检索索引与记忆存储落盘至独立的派生库/目录（不改写主库 Schema 与数据）。
3. **对外 MCP 工具数保持 `O(1)`**：固定 6 个只读原子工具不变（Hybrid RAG 作为 `search_texts` 内部检索引擎升级）。
4. **状态隔离与安全防线不削弱**：`src/codeagent/` 始终保持 `StateGraph(checkpointer=False)`；全部召回文本与长期记忆读写强制经 `EXTERNAL_TEXT_FENCE` 消毒与 `config.redact_secrets()` 脱敏；全量通过 `tests/test_security_hardening.py` 与 `tests/test_prompt_render.py`。

---

## 1. 已完成基线：Qdrant Hybrid RAG 混合文本检索与召回评测

**设计定位**：结构化时序表（~160 万行）继续走确定性 SQL，研究与采集 `SKILL.md` 继续走轻量索引与渐进式披露；Hybrid RAG 聚焦实库中高价值非结构化长尾文本（`tw_revenue_monthly.remark` 2.59 万去重繁体供应链与财报备注、`news_event` 政策与行业新闻、`text_archive` 官方快报公告），在不增加外部工具数量的前提下全面升级 `search_texts` 的召回精度与语义覆盖率（演进方向见 §3.5 / §3.6）。

### 已落地清单
- [x] **1.1 离线派生只读索引层（`src/rag/` + `compose.qdrant.yaml`）**
  - 经只读主库按 `(doc_key → UUIDv5, content_hash)` 幂等增量同步至本地 Qdrant（`127.0.0.1` 隔离、零 `.env` 挂载、断点续传落盘 `scratch/rag_sync_state.json` 与孤儿墓碑清理），绝不写入 `runtime/data/trade_pulse.db`。
  - **双路通道与统一上下文**：`Qwen3-Embedding-8B` MRL 1024d（`on_disk=True` + SQ8/BQ 量化 Rescore + 仅 Query 英文非对称指令）+ 纯标准库多语种稀疏词法通道配合 Qdrant `Modifier.IDF` + 粗粒度 6 槽防稀释 Contextual 信封（`src/rag/context.py`）与 11 项 Payload 前置过滤索引（`source` `is_tenant=True`、`date_int` `range=True`）。
  - **融合与精排**：Qdrant 原生 `Fusion.DBSF` + 0-LLM Multi-Query 复合拆解（外层按 1.0/0.7 加权累加内层 DBSF 分）+ 去重/MMR + `Qwen3-Reranker-8B` 严格 Fail-Open + L3.5 精排后实体防刷屏（`diversify_entities`）。
- [x] **1.2 `search_texts` 无缝升级与三级优雅降级（`src/mcp/tools.py`）**
  - 保持固定 6 个原子 MCP 工具签名不变，非空查询优先走 Qdrant Hybrid RAG；Reranker 超时退回 L2 融合、Embedding 异常退回 Qdrant Sparse BM25、Qdrant 不可达或空集无缝退回只读 SQL `LIKE`；召回正文统一强制经过 `EXTERNAL_TEXT_FENCE` 围栏消毒与 `config.redact_secrets()` 脱敏。
- [x] **1.3 Langfuse Retriever 可观测接入（`src/observability/langfuse.py`）**
  - 挂接 `start_retriever_span`（`observation_type="retriever"`）记录查询过滤条件、双路命中、融合/返回条数、降级原因与分阶段延迟，并复用 `mask` / `mask_otel_spans` 双钩子脱敏。
- [x] **1.4 RAG 专项离线评测、压测与安全回归（`src/rag/eval_rag.py`、`scripts/ablation_rag.py`、`scripts/bench_qdrant.py`、`tests/`）**
  - 构建 35 题 5 场景实库评测集（`src/rag/eval_dataset.json`），完成 5 基线对比、gRPC vs HTTP 基准、50k×1024d `exact/fp32/sq8/bq` 量化压测与单变量受控消融；补齐 0-Token 单测（`tests/test_rag.py`）及围栏抗注入/隔离安全回归（`tests/test_security_hardening.py`）。

---

## 2. 紧接推进：基于 LangGraph 的分层 Memory 记忆管理体系

**设计定位**：在 Hybrid RAG 混合检索底座之上构建「短期工作记忆 + 长期语义/情景记忆」双层记忆架构，既支持 `make research` 的多轮追问续研（复用既有证据池，免重复查库），也支持跨会话的用户偏好、关注标的/口径习惯与历史研究结论沉淀，同时严守多租户隔离、时效衰减与可遗忘治理。

### 任务拆解
- [ ] **2.1 短期工作记忆与多轮续研（LangGraph `Checkpointer` + Compaction）**
  - 为 `build_research_graph` 增加可选 `checkpointer` 挂载能力（默认轻量持久化 `SqliteSaver`，接口兼容 `PostgresSaver`），按 `thread_id` 持久化会话状态与 `evidences` / `loaded_skills` 证据缓存，支持多轮追问增量续查。
  - 实现长对话上下文压缩（滑动窗口 + 结构化摘要 Compaction），防止多轮续研导致上下文无限膨胀；同时通过单测强守门确保 `src/codeagent/` 继续保持 `checkpointer=False` 零泄漏。
  - 在 `src/cli.py research` 支持 `--thread-id` 续研与新开会话管理。
- [ ] **2.2 长期记忆存储与异步冲突消解（LangGraph `BaseStore`）**
  - 设计 `src/memory/` 模块，基于 LangGraph `BaseStore` 实现异步 `Extract → Retrieve → Consolidate` 写入流水线（旁路执行，不阻塞主问答响应）。
  - 区分**核心用户偏好/口径画像**与**情景研究记忆**，过滤一次性临时查询噪声；写入前检索同命名空间相似历史记忆，执行确定性校验包裹的 **`ADD / UPDATE / DELETE / NOOP`** 冲突消解决策。
  - 维护双时态字段（`valid_from` / `valid_to` / `superseded_by`），偏好或结论变更时执行软过期留痕而非盲目覆盖。
- [ ] **2.3 多租户硬隔离、时效加权召回与可遗忘治理**
  - 在存储与索引层强制按 `(tenant_id, user_id, memory_type)` 命名空间硬隔离，严禁跨用户/跨租户召回。
  - 复用 Hybrid RAG 底座实现「少量常驻核心画像 + 动态混合召回（`相似度 × 时间衰减 × 置信度`）」，并施加**当前轮次指令优先护栏**（历史记忆不得覆盖用户当轮显式要求）。
  - 提供完整的记忆治理接口（Inspect / Edit / Forget 彻底删除），全链路执行 `config.redact_secrets()` 脱敏，严禁将密钥或敏感凭证写入记忆库。
- [ ] **2.4 Memory 离线评测与 Langfuse 观测**
  - 参考 LongMemEval / LoCoMo 评估维度构造多轮偏好变更、跨会话召回、一次性噪声防误记与遗忘后零残留测试集。
  - 量化度量**召回准确率、冲突更新正确率、防误记率与遗忘合规率**；将异步记忆提取、冲突决策与检索召回链路接入 Langfuse Trace / Scores。

---

## 3. 后续演进与可选扩展

- [ ] **3.1 计算专项基准评测补全**：在 `src/research/evals/questions.json` 增补 6–8 道带确定性标准答案的跨表统计/计量/ML 计算题，度量 CodeAgent + `code-sandbox` 准确率、耗时与 Token 成本。
- [ ] **3.2 受控离线 RSI（Recursive Self-Improvement）闭环**：复用 V2 客观评测与 Langfuse 沉淀的真实难例，严格划分 `Train` 与不可见 `Holdout` 盲测集，仅通过离线分支 + PR 人工审阅（严禁在线自改与触碰安全红线）分层优化：① Skill 路由描述/同义词（`Skill F1`）；② MCP 工具描述与参数命中率；③ `SKILL.md` 通用口径精炼。
- [ ] **3.3 全球能源供需与库存时钟（EIA）接入**：按 [P1_EIA_ENERGY_DESIGN.md](P1_EIA_ENERGY_DESIGN.md) 接入第 16 个采集器 `src-eia`、控制台 `§九` 5 年季节带与第 10 个研究 Skill（合并既有本地能源开发分支）。
- [ ] **3.4 研究引擎工程打磨**：拆分 `src/research/graph.py` 为高内聚子模块（`prompts.py` / `critic_rules.py` / `evidence.py` / `graph.py`）；按需评估 `plan_and_route` / `gather_evidence` 的大小模型分层路由；结合实盘 Langfuse `cache_hit_rate` 评估 `synthesize`/`critic` 禁工具轮次的 `tool_choice="none"` 兼容性优化。
- [ ] **3.5 RAG 稀疏通道免手工预处理升级（替换 `src/rag/tokenizer.py` 手工语种/术语规则）**：消除新增语种或新业务域时需手工维护字符映射/同义词表的负担，按 [RAG 学习与消融手册 §6](RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md) 走受控消融与蓝绿换集合（如 `tradepulse_texts_v2`，严禁原地混写稀疏槽位空间）对比两条候选路线：
  - **轻量无 GPU 路线（推荐优先验证）**：用轻量多语种通用 Subword BPE 分词器（如 `XLM-RoBERTa` / `Qwen` 的 `tokenizer.json`，原生覆盖 100+ 语种、纯 CPU `<0.5ms`、直接产出词表 ID 免 Hash）配合 Qdrant 服务端 `Modifier.IDF`，同时保留断网/无公网极速降级能力。
  - **模型驱动路线（Learned Sparse 上限）**：评估 `BGE-M3 (Sparse)` / `SPLADE++` / `Qdrant/bm42` 等多语种神经稀疏编码器，验证其在跨语种召回与推理延迟/容器体积间的权衡。
- [ ] **3.6 RAG 免手工正则拆句升级（替代 `src/rag/query_transform.py` 正则 Multi-Query）**：消除正则按连接词硬切带来的误切风险（如对抗标签 `|` 或无连接词复合句），按场景分层演进：
  - **LangGraph `plan_and_route` 规划层语义拆解（研究主链路优先落地）**：强化 `src/research/` 规划节点提示词与路由规范，引导 LLM 在规划阶段将包含多主题/上下游传导的复合问题直接拆解为多条干净、单主题的并发 `search_texts` 工具调用，零额外基础设施成本并天然过滤噪声。
  - **Qdrant 原生 ColBERT Multi-Vector 语义矩阵路线（底层根治，可与 3.5 `BGE-M3` 联合升级）**：以词级语义矩阵替代单向量平均池化，配合 Qdrant 原生 `MultiVectorConfig(comparator=MaxSim)` 做二阶段精排（单向量+稀疏粗捞 Top-100 → Qdrant 内 ~15ms MaxSim 精排），彻底告别手工拆句规则；须走独立版本集合蓝绿切换与受控消融验证存储/延迟/NDCG 收益。
  - **可选轻量 LLM Query Rewriter**：针对绕过研究图的直连检索入口（CLI / 独立 MCP），按需评估快速小模型语义拆句与对抗清洗，并以受控消融确认 ΔNDCG 与延迟权衡。
