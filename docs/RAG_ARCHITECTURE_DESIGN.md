# tradepulse 十亿级同构 Qdrant Hybrid RAG 架构设计与实施交接文档

> **用途**：本文档既是 `feat/qdrant-hybrid-rag` 分支的正式架构设计说明书，也是跨会话无缝接续开发的完整交接基线。
>
> **新窗口接续指令**：直接阅读本文档后，核对 `git status` 与 [§1 当前进度](#1-当前进度与已验通基线)，从 **Step 2** 开始逐模块实施并跑通全部验证。

---

## 0. 目标定位与工程红线

### 0.1 目标定位
- **架构标尺**：对标**十亿级（$10^9$）海量多语种企业生产 RAG 系统**（简体中文、台湾繁体、韩语、英语、越南语跨语种检索），采用**架构同构（Scale-Invariant Architecture）**设计——严禁因为当前实库文本仅 ~2.6 万条而降级为单机暴力扫描或玩具方案。
- **核心能力全开**：`Dense (MRL 1024d + on_disk)` + `Sparse (Qdrant Modifier.IDF BM25)` 双表示存储、`SQ8 / 1-bit BQ` 量化压缩与 `Oversampling + Rescore` 两阶段重算、`is_tenant=True` 单 Collection 物理聚簇、严格元数据前置过滤（Filtered HNSW）、RRF + MMR 去重、独立解耦 Cross-Encoder Reranker（Fail-Open）、Langfuse `retriever` Span 可观测、离线召回评测（`Recall@K / MRR / NDCG@K`）以及十亿级量化压测实验台。

### 0.2 仓库硬约束（严禁违反）
1. **`runtime/` 严格零第三方依赖**：全部 RAG 代码与依赖必须位于 `src/rag/` 与 `docker/requirements.txt`，绝不触碰 `runtime/`。
2. **只读生产库边界**：`runtime/data/trade_pulse.db` 严格只读访问（`src/tools/query_db.py:ro_connect`），派生同步状态落 `scratch/rag_sync_state.json`，索引落 Qdrant 命名卷 `qdrant_storage`，绝不写入或改写主库。
3. **密钥隔离与防泄漏**：严禁读取、输出、硬编码或提交 `.env`；新增全部密钥变量（`DEEPINFRA_API_KEY`、`TPA_EMBEDDING_API_KEY`、`TPA_RERANK_API_KEY`、`TPA_QDRANT_API_KEY`）已纳入 `src/config.py:redact_secrets()`；Qdrant 容器严禁挂载 `.env`、严禁暴露 `0.0.0.0`、严禁传递空串 `QDRANT__SERVICE__API_KEY`。
4. **固定 6 个原子 MCP 工具不变**：不新增外部工具，Hybrid RAG 作为 `src/mcp/tools.py:search_texts` 的内部检索引擎无缝升级，保持原有入参/出参签名 100% 向后兼容与三级优雅降级。
5. **安全围栏与状态隔离不削弱**：全部召回文本强制经 `EXTERNAL_TEXT_FENCE` 围栏消毒与 `config.redact_secrets()` 脱敏；`src/codeagent/` 保持 `StateGraph(checkpointer=False)`；改动须全量通过 `make test`、`tests/test_security_hardening.py` 与 `tests/test_prompt_render.py`。

---

## 1. 当前进度与已验通基线

### 1.1 分支与工作区状态
- **当前分支**：`feat/qdrant-hybrid-rag`（基于 `main@ff65bef` 切出；Step 1 基础设施改动在当前工作区尚未 commit）。
- **只读实库摸底（`runtime/data/trade_pulse.db`，190.6 MB）**：
  - `tw_revenue_monthly.remark`：非空 237,832 行（剔除占位符后 ~5.5 万行），**去重独立备注 25,447 条**（可 LEFT JOIN `tw_remark_labels` 与 `dim_twse_segments`）。
  - `news_event`：**93 条**。
  - `text_archive`：**23 条**（仅索引现役源 `korea_flash` / `vnfast`，排除已停采 `motie`）。

### 1.2 Step 1 已完成改动与验收证据（全部绿灯）

| 改动文件 | 已完成内容 |
|---|---|
| `compose.qdrant.yaml` | 独立按需 Qdrant `v1.21.0` 单容器编排：仅绑 `127.0.0.1:6333/6334`、零 `.env` 挂载、`cap_drop: ALL`、`no-new-privileges:true`、`mem_limit: 2g`、禁用遥测、命名卷 `qdrant_storage`、无外部工具依赖的 `bash /dev/tcp` `/readyz` 健康检查 |
| `compose.qdrant-bridge.yaml` | 私网桥接覆写：仅将 `orchestrator` 接入 `tradepulse-qdrant_default` 并注入 `TPA_QDRANT_URL=http://qdrant:6333`，绝不触碰 `code-sandbox` / `verifier` / `skill-runner` |
| `Makefile` | 统一 `BRIDGE_COMPOSE_ARGS` 自动叠加 Langfuse 与 Qdrant 私网桥接；新增 `qdrant-up` / `qdrant-down` / `qdrant-status` 目标 |
| `docker/requirements.txt` | 新增官方 SDK `qdrant-client>=1.13.0,<2`，已重建 `tradepulse:latest`（Python 3.15-slim） |
| `src/config.py` | 新增 Qdrant / Embedding / Reranker 全套配置 getter（支持 `DEEPINFRA_API_KEY` 自动回退），全部密钥已纳入 `redact_secrets()` |
| `src/cli.py` | `cmd_check` 升级为 `[1/7] ~ [7/7]`，包含 Qdrant `/readyz` 探活与 Emb/Rerank Key 就绪检查 |
| `.env.example` | 补充可选 Qdrant / DeepInfra 配置模板 |
| `tests/test_security_hardening.py` | 新增 `test_qdrant_security_boundaries_localhost_only_no_secrets_and_redaction` |

**已实测验通的真实环境事实（新窗口无需重复探测）：**
1. **本地 Qdrant 容器**：`make qdrant-up` 已拉起 `tradepulse-qdrant-qdrant-1`（`qdrant/qdrant:v1.21.0`，`Healthy`），Web Dashboard 为 `http://127.0.0.1:6333/dashboard`。
2. **`make check`**：自动激活 `compose.qdrant-bridge.yaml`，输出 `[7/7] Qdrant 向量检索 : ✓ 已启用且可达 (http://qdrant:6333, col=tradepulse_texts_v1, quant=sq8, Emb=已配Key, Rerank=已配Key)`。
3. **`qdrant-client` 端到端冒烟**：已在容器内验证 `Dense(on_disk=True)` + `ScalarQuantization(INT8, always_ram=True)` + `SparseVectorParams(modifier=Modifier.IDF)` + `KeywordIndexParams(is_tenant=True)` + `IntegerIndexParams(range=True)` + `Prefetch` 双路并行 + `Fusion.RRF` + `query_filter` 前置过滤，临时集合已清理。*(注意：`recreate_collection` 已 deprecated，正式代码必须用 `collection_exists` + `create_collection`。)*
4. **DeepInfra 真实推理探针（余额与 Key 均已生效）**：
   - **Embedding (`Qwen/Qwen3-Embedding-8B`)**：`POST https://api.deepinfra.com/v1/openai/embeddings`，请求 `{"model": "Qwen/Qwen3-Embedding-8B", "input": ..., "encoding_format": "float", "dimensions": 1024}` $\rightarrow$ 实测 **HTTP 200**，原生返回精确 **`1024` 维**且已单位球面归一化 **`l2_norm = 1.0`**。
   - **Reranker (`Qwen/Qwen3-Reranker-8B`)**：`POST https://api.deepinfra.com/v1/inference/Qwen/Qwen3-Reranker-8B`，请求 `{"queries": [q], "documents": [d1, d2, ...], "instruction": "..."}`（官方确认 `queries` 传单元素列表自动广播配对多文档）$\rightarrow$ 实测 **HTTP 200**，返回 `{"scores": [0.9898, 0.000002], "input_tokens": ...}`。
5. **全量回归**：`make test` 当前基线 **`302 passed, 3 skipped`**。

---

## 2. 总体架构与四级检索漏斗

```text
只读生产库 trade_pulse.db (:ro)
   │
   ▼  离线增量摄取管道 (src/rag/ingest.py)
   ├─ 1. 三源归一化 + 确定性零 Token Contextual Header + 长公告 Parent-Child 滑动切块
   ├─ 2. 确定性 UUIDv5 主键 + content_hash 幂等增量比对 + 孤儿墓碑删除 (scratch/rag_sync_state.json)
   ├─ 3. 批量并发 Embedding (DeepInfra Qwen3-Embedding-8B, MRL 1024d, 兜底 L2 归一, 指数退避重试)
   └─ 4. 多语种 Sparse 词法编码 (简繁归一 + 两岸术语扩展 + CJK/韩/英/代码词元 → TF 稀疏向量)
   │
   ▼  Qdrant 容器 (tradepulse_texts_v1 · 仅 127.0.0.1 / Docker 私网)
      • dense:  1024d Cosine, on_disk=True, HNSW(m=16, ef_construct=128) + 可切换 fp32 | sq8 | bq
      • sparse: Modifier.IDF (服务端全库动态维护 DF/IDF 的 BM25 稀疏倒排)
      • payload index: source(is_tenant=True), date_int(range=True), code, industry, price_type, china_sentiment, lang
   │
   ▼  在线四级检索漏斗 (src/rag/retriever.py)
   ├─ L0 路由与前置过滤：解析 source / since_date / 可选元数据构造 Qdrant Filter；Query 拼英文指令前缀 + Sparse 编码
   ├─ L1 粗排多路召回（单次 query_points 往返）：
   │    ├─ prefetch[0]: dense Top-60 (开启 rescore=True；bq 档位开启 oversampling=4.0)
   │    └─ prefetch[1]: sparse Top-60 (Qdrant Modifier.IDF BM25)
   ├─ L2 融合与去重：Qdrant Fusion.RRF (或显式 RRF k=60) → 按 parent_id / text_item_dedup_key 去重 → 可选 MMR 多样性去重 → Top-25
   ├─ L3 精排与韧性兜底：DeepInfra Qwen3-Reranker-8B (超时 4s / 异常 Fail-Open 自动退回 L2 RRF) → Top-K
   └─ L4 安全围栏与可观测：EXTERNAL_TEXT_FENCE 消毒 + config.redact_secrets() + Langfuse retriever Span → search_texts
```

---

## 3. 待实施模块精确规格（Step 2 ~ Step 4）

### Step 2：`src/rag/` 核心模块实现

#### 3.1 `src/rag/schema.py`
- 数据契约（`dataclass`）：
  - `RagDocument`：`doc_key`（稳定业务键）、`point_id`（`uuid.uuid5(NAMESPACE, doc_key)`）、`section`（`news` / `archive` / `tw_remarks`）、`source`（`news` / `korea_flash` / `vnfast` / `tw_remarks`）、`parent_id`、`chunk_index`、`date_str`、`date_int`（`YYYYMMDD` 整数，月度如 `2025-11` 规范为 `20251101`）、`embed_text`（含确定性 Contextual Header，供 Dense + Sparse 索引）、`rerank_text`（供 Reranker 精读）、`content_hash`（SHA-256 前 24 位）、`payload`（含还原 `search_texts` 原始字段所需的全部字段 + `code`/`industry`/`price_type`/`china_sentiment`/`lang`/`dedup_key`）。
  - `SearchFilters`：`source`（兼容 `all`/`news`/`archive`/`korea_flash`/`vnfast`/`tw_remarks`）、`since_date`、`until_date`、`code`、`industry`、`price_type`、`china_sentiment`。
  - `RagHit`：`doc_key`、`section`、`source`、`score`、`rrf_score`、`rerank_score`、`item`（与现有 `search_texts` 单条输出结构完全兼容）。
  - `RetrievalMeta`：`mode`（`hybrid_rerank` / `hybrid_rrf` / `sparse_only` / `dense_only` / `sql_like_fallback`）、`degraded`、`degrade_reason`、`dense_hits`、`sparse_hits`、`fused_hits`、`returned_hits`、`latency_ms`（拆 `embed_ms` / `qdrant_ms` / `rerank_ms` / `total_ms`）。

#### 3.2 `src/rag/tokenizer.py`（零重依赖多语种 Sparse Tokenizer）
- **目标**：为 Qdrant `Modifier.IDF` 稀疏向量通道生成稳定、跨语种、跨繁简的高召回 TF 稀疏向量 `(indices: list[int], values: list[float])`。
- **关键规则**：
  1. **简繁归一 + 两岸术语规范化**：复用与 `src/mcp/tools.py` 一致的简繁字符表（`_TW_TC_TO_SC`）与两岸高频电子/贸易短语（如 `記憶體→内存`、`伺服器→服务器`、`晶片→芯片`、`矽晶圓→硅晶圆`、`光收發模組→光模块`），同时保留原词与规范词以兼顾精确命中。
  2. **多语种切词策略**（纯 Python 标准库，无 jieba/mecab 重依赖）：
     - **中文/汉字（CJK）**：提取连续汉字串的 **2-gram + 3-gram**（单字仅在词长为 1 时保留），既无需大词典，又能精准命中繁体财报专词、公司简称与供应链表述；
     - **韩文（Hangul `\uac00-\ud7af`）**：按空格/标点切词，长词补 2-gram 提升韩文助词粘着语召回；
     - **英文/型号/股票代码（`[a-z0-9][a-z0-9._-]*`）**：转小写保留完整型号/代码（如 `hbm3e`、`cowos`、`2330`、`hs8542`、`bdi`），剔除极短英文停用词。
  3. **词项到 `uint32` 确定性哈希**：用 `zlib.crc32` 或 `blake2b(digest_size=4)` 映射到无符号 31/32 位整数槽位，按槽位累加词频 TF（可用 `1 + log(tf)` 或子线性 TF），排序输出严格递增的 `indices` 与对应 `values`。

#### 3.3 `src/rag/providers.py`（DeepInfra 双模型客户端 + 双协议自适应）
- 复用 `httpx.Client`（注意设置 `trust_env=False` 或仅按 `config.PROXY` 显式配置，避免容器环境意外劫持）。
- **`EmbeddingClient`**：
  - `embed_documents(texts: list[str]) -> list[list[float]]`：原文直出（**不加** Query Instruction），自动按 `batch_size=32`（可配）分批，单批超限或 429/5xx 时执行指数退避重试；
  - `embed_query(query: str) -> list[float]`：自动拼接 Qwen3 官方英文任务指令前缀：
    `Instruct: Given a trade and supply-chain research query, retrieve relevant passages that answer the query\nQuery: {query}`；
  - **防御性 MRL 处理**：请求同时传 `encoding_format="float"` 和 `dimensions=self.dim`（默认 1024）；若兼容网关返回 `400` 不认 `dimensions` 则去掉参数重试一次；收到向量后检查长度，若超过 `self.dim` 则客户端截取前 `self.dim` 维并重新做 L2 归一化，最后断言非零有限数。
- **`RerankerClient`**：
  - `rerank(query: str, documents: list[str], *, top_n: int | None = None, instruction: str = "") -> list[tuple[int, float]]`：返回 `(原文档索引, 相关性得分)` 按得分降序排列；
  - **`provider == "deepinfra"`**：`POST {base_url}`，body 为 `{"queries": [query], "documents": documents, "instruction": instruction or DEFAULT_INSTRUCTION}`，解析响应 `scores` 数组；
  - **`provider == "standard"`**：兼容 OpenRouter / Jina / Cohere / SiliconFlow 标准 `/v1/rerank`，body 为 `{"model": model, "query": query, "documents": documents, "top_n": top_n}`，解析 `results[*].{index, relevance_score}`；
  - **严格 Fail-Open**：超时默认 `4.0s`，任何网络/鉴权/402/5xx 异常不抛出到业务主链路，返回 `None` 供上层回退到 L2 RRF 并记录 `degrade_reason`。

#### 3.4 `src/rag/qdrant_store.py`（十亿级同构 Qdrant 存储抽象）
- 定义抽象协议 `VectorStore`（便于 0-Token 单测 Mock 与未来扩展 `PgVectorStore` / `MilvusStore`）。
- 实现 `QdrantVectorStore`（基于官方 `qdrant-client`）：
  - **`ensure_collection(quant_profile=None, recreate=False)`**：
    - 使用 `collection_exists` + `create_collection`（禁用已废弃的 `recreate_collection`）；
    - `vectors_config={"dense": VectorParams(size=dim, distance=Distance.COSINE, on_disk=True, hnsw_config=HnswConfigDiff(m=16, ef_construct=128))}`；
    - `sparse_vectors_config={"sparse": SparseVectorParams(modifier=Modifier.IDF)}`；
    - 量化配置按 `quant_profile` 分支：
      - `fp32`：`quantization_config=None`
      - `sq8`：`ScalarQuantization(scalar=ScalarQuantizationConfig(type=ScalarType.INT8, quantile=0.99, always_ram=True))`
      - `bq`：`BinaryQuantization(binary=BinaryQuantizationConfig(always_ram=True))`
    - 幂等创建全部 Payload 索引：`source`（`KeywordIndexParams(type="keyword", is_tenant=True)`）、`date_int`（`IntegerIndexParams(type="integer", range=True)`）、`code` / `industry` / `price_type` / `china_sentiment` / `lang`（`KeywordIndexParams`）；
    - **维度与模型防混写校验**：若已存在集合的 `dense.size != configured_dim`，立即抛出明确可读错误提示新建版本集合（如 `_v2`），绝不静默写入错维向量。
  - **`search_hybrid(...)`**：
    - 根据 `SearchFilters` 构造 Qdrant `Filter(must=[...])`（支持 `source="archive"` 映射 `MatchAny(any=["korea_flash", "vnfast"])`、`since_date` 转 `Range(gte=date_int)`）；
    - 量化搜索参数：`sq8` 设 `QuantizationSearchParams(rescore=True)`；`bq` 设 `QuantizationSearchParams(rescore=True, oversampling=4.0)`；
    - 支持 3 种检索模式供生产降级与评测对比复用：
      - `hybrid`：单次 `query_points(prefetch=[dense_prefetch, sparse_prefetch], query=FusionQuery(fusion=Fusion.RRF), ...)`；
      - `sparse_only`：单路 `query_points(using="sparse", ...)`；
      - `dense_only`：单路 `query_points(using="dense", ...)`（并支持 `exact=True` 给压测台跑真值基准）。
  - **`upsert_points(...)` & `delete_points(...)` & `collection_stats()`**：分批写入（如每批 100~200 点），支持读取 `points_count`、`indexed_vectors_count`、`segments_count`、`status`。

#### 3.5 `src/rag/ingest.py`（只读主库 → 增量 Contextual 摄取管道）
- 从 `config.live_db()` 以只读连接提取三源语料：
  1. **`tw_remarks`**：读取 `tw_revenue_monthly` LEFT JOIN `tw_remark_labels` LEFT JOIN `dim_twse_segments`，过滤占位符，按 `(code, TRIM(remark))` 聚合（保留最新 `year_month`、最大绝对营收变化代表行及覆盖月份数/最近期号），拼装确定性 Contextual Header：`[台股月营收备注] 公司: {code} {name} | 行业: {industry} | 细分: {segment} | 期间: {year_month} | 备注: {remark}`。*(这样 23.7 万行收敛为 ~2.5 万条高信息密度唯一文档，全量 Embedding 仅约 200 万 tokens / ~$0.02 美元。)*
  2. **`news_event`**：拼接 `[贸易新闻] 日期: {published} | 板块: {group_label} | 来源: {publisher} | 标题: {title_cn} / {title}`。
  3. **`text_archive`**（仅 `source IN ('korea_flash', 'vnfast')`）：对长公告按段落/句边界做 **结构感知滑动切块**（`chunk_chars=600, overlap=100`），每块带文档级 Contextual Header（`[官方快报] 来源: {source} | 期号: {item_key} | 标题: {title} | 片段 {i}/{n}: ...`）与 `parent_id` 元数据。
- **幂等增量与断点续传**：
  - 读 `scratch/rag_sync_state.json`（记录 `collection`、`embed_model`、`embed_dim`、`docs: {doc_key: {point_id, content_hash}}`）；
  - 若 `collection`/`embed_model`/`embed_dim` 变更则视为全新集合全量同步；
  - 仅对新增或 `content_hash` 变化的文档调用 `EmbeddingClient` + `SparseTokenizer` 并分批 `upsert`，每完成一个批次即原子刷新状态文件（支持中途 Ctrl-C 断点续传，不浪费已花掉的 Embedding 费用！）；
  - 源库中已消失的 `doc_key` 执行 `delete_points` 清理墓碑；
  - 支持 `--sources`、`--limit`（便于首次用 200 条小批量端到端试跑）、`--full-rebuild`、`--sparse-only`（无 Embedding Key 也可先建 BM25 稀疏库！）。

#### 3.6 `src/rag/retriever.py`（四级漏斗检索器 + MMR + 优雅降级）
- 封装 `HybridRetriever`：
  - **L0**：查询为空（`query == ""`）时直接走 SQL 时间倒序快路径（保持 `search_texts` 留空拉最新条目的既有行为，零向量开销！）；
  - **L1**：按 `source` 与 `since_date` 构造 `SearchFilters`；调 `EmbeddingClient.embed_query`（失败则自动降级为 `sparse_only`）+ `SparseTokenizer.encode_query` → 调 `QdrantVectorStore.search_hybrid(limit=60)`；
  - **L2**：按 `parent_id` / `text_item_dedup_key` 合并去重（同一长公告多个切块命中时保留最高分片段并附上下文摘要），可选 **MMR（Maximal Marginal Relevance, `lambda=0.75`）** 抑制同质新闻/备注刷屏，收敛到 `rerank_candidates=25`；
  - **L3**：若配置了 `RerankerClient` 且 `len(candidates) > 1`，调 `Qwen3-Reranker-8B` 精排并按得分重排取前 `limit` 条；超时/失败时 Fail-Open 保留 L2 顺序并记录 `degraded=True, degrade_reason=...`；
  - **L4**：汇总 `RetrievalMeta`，向上层返回与 `search_texts` 兼容的分 section `payload`（`news` / `archive` / `tw_remarks`）与追踪元信息。

---

### Step 3：接入 `search_texts`、Langfuse 可观测与 CLI/Makefile

1. **`src/mcp/tools.py`**：
   - 保持固定 6 个原子工具与 `search_texts` Schema 向后兼容；
   - `_query_texts_payload` 在满足条件时（`query` 非空 + 配置了 `TPA_QDRANT_URL` + `Qdrant` 可达且目标集合有数据）优先走 `HybridRetriever`；任何连接失败、空集合或未配置场景无缝回退到既有 SQL `LIKE` 路径；
   - 保持 `call_search_texts_deduped` 围栏前条目级去重与 `EXTERNAL_TEXT_FENCE` 强制消毒不变。
2. **`src/observability/langfuse.py`**：
   - 新增轻薄上下文/辅助方法 `start_retriever_span(...)`（`observation_type="retriever"`），在 `search_texts` 检索时上报：`query`（先脱敏）、`filters`、`mode`、`dense_hits`、`sparse_hits`、`fused_hits`、`returned_hits`、`top_scores`、`degraded`、`latency_ms`；严格 Fail-Open，未开启 Langfuse 时零开销空操作。
3. **`src/cli.py` & `Makefile`**：
   - 新增 `rag` CLI 子命令组：
     - `python3 -m src.cli rag status`（查看集合统计、量化配置、同步状态与延迟）
     - `python3 -m src.cli rag sync [--sources ...] [--limit N] [--quant fp32|sq8|bq] [--sparse-only] [--full-rebuild]`
     - `python3 -m src.cli rag search "查询词" [--source all|news|archive|tw_remarks] [--since YYYY-MM-DD] [--mode hybrid|sparse|dense] [--no-rerank] [--limit 8]`
     - `python3 -m src.cli rag eval [--dataset ...] [--no-langfuse]`
   - `Makefile` 新增快捷命令：`make rag-status`、`make rag-sync`、`make rag-eval`、`make rag-bench`。

---

### Step 4：离线评测、十亿级量化压测实验台与全量回归

1. **业务离线召回评测（`src/rag/eval_rag.py` + `src/rag/eval_dataset.json`）**：
   - 基于真实只读生产库样本构造 **30~40 道**代表性评测题，覆盖 5 类高价值场景：
     - ① 简体中文搜台股繁体供应链备注（如“AI 服务器液冷/玻纤布紧缺涨价”“CoWoS 封装扩产”）；
     - ② 中文搜韩国海关/越南快报/英文贸易新闻（跨语种对齐）；
     - ③ 同义/隐含因果表述（原文不含查询字面词，纯 `LIKE` 必漏）；
     - ④ 强元数据过滤（指定时间窗 + 来源）；
     - ⑤ 抗间接提示注入样本（验证围栏不失守）。
   - 自动横向评测 5 条基线：`SQL LIKE` vs `Sparse BM25` vs `Dense Only` vs `Hybrid (RRF)` vs `Hybrid + Reranker`，计算 **`Recall@5` / `Recall@20` / `MRR` / `NDCG@5` / `NDCG@10` / `P95 延迟`**，输出 Markdown 对比报表落 `scratch/evals/` 并可选上报 Langfuse Scores。
2. **十亿级同构算法压测台（`scripts/bench_qdrant.py`）**：
   - 可配置规模（默认 `50,000` 快速验证，支持 `--n 200000` ~ `--n 1000000`）与维度（`1024d`），一键创建 4 个对照临时 Collection（压测完可自动清理或保留供 Dashboard 观摩）：
     1. `bench_exact`（`exact=True` 真值基准，Recall = 100%）
     2. `bench_hnsw_fp32`（标准 HNSW `m=16, ef_construct=128`）
     3. `bench_hnsw_sq8`（Int8 SQ8 `always_ram=True` + `on_disk=True` + `rescore=True`）
     4. `bench_hnsw_bq`（1-bit BQ `always_ram=True` + `on_disk=True` + `oversampling=4.0` + `rescore=True`）
   - 量化输出对比表：**建索引耗时、Qdrant RAM/磁盘占用、Recall@10 vs Exact 折损、P50/P95/P99 查询延迟**。
3. **单元测试与安全回归（`tests/test_rag.py` + `tests/test_security_hardening.py`）**：
   - 全量 0-Token 单测覆盖：多语种简繁 Sparse Tokenizer、Embedding MRL 截断与 L2 归一、DeepInfra/Standard Reranker 协议解析与 Fail-Open、Qdrant Schema 维度防混写检查、增量同步幂等与断点续传、四级漏斗去重与三级降级、`search_texts` 围栏防注入对抗与 Langfuse Retriever Span 脱敏；
   - 最终执行 `make test` 与 `tests/test_prompt_render.py` 全量绿灯验收。

---

## 4. 环境配置参考（密钥严禁写入文档或提交）

用户本地 `.env` 已配置 DeepInfra 有效 Key 且余额充足；变量清单如下（见 `.env.example`）：

| 变量名 | 默认值 / 示例 | 说明 |
|---|---|---|
| `TPA_QDRANT_URL` | `http://127.0.0.1:6333`（容器内经桥接自动覆盖为 `http://qdrant:6333`） | Qdrant HTTP 地址 |
| `TPA_QDRANT_COLLECTION` | `tradepulse_texts_v1` | 版本化 Collection 名（换模型升版本蓝绿切换） |
| `TPA_QDRANT_QUANT_PROFILE` | `sq8`（可选 `fp32` / `sq8` / `bq`） | 十亿级向量量化档位 |
| `TPA_EMBEDDING_API_KEY` | *(本地 `.env` 已配置)* | DeepInfra Key（可回退 `DEEPINFRA_API_KEY`） |
| `TPA_EMBEDDING_BASE_URL` | `https://api.deepinfra.com/v1/openai` | OpenAI 兼容端点 |
| `TPA_EMBEDDING_MODEL` | `Qwen/Qwen3-Embedding-8B` | 100+ 语种 MRL Embedding |
| `TPA_EMBEDDING_DIM` | `1024` | MRL 裁剪维度（实测服务端原生返回 1024d, L2=1.0） |
| `TPA_RERANK_API_KEY` | *(本地 `.env` 已配置)* | DeepInfra Key（可回退 `DEEPINFRA_API_KEY`） |
| `TPA_RERANK_BASE_URL` | `https://api.deepinfra.com/v1/inference/Qwen/Qwen3-Reranker-8B` | DeepInfra 原生精排端点 |
| `TPA_RERANK_MODEL` | `Qwen/Qwen3-Reranker-8B` | 100+ 语种精排模型 |
| `TPA_RERANK_PROVIDER` | `deepinfra`（可选 `standard` 兼容 `/v1/rerank`） | Reranker 协议适配器 |

---

## 5. 推荐执行节奏（供新窗口按步推进）

1. **阶段 A（核心模块 + 0-Token 单测）**：实现 `src/rag/{__init__,schema,tokenizer,providers,qdrant_store,ingest,retriever}.py` 与 `tests/test_rag.py`，确保 `make test` 全绿。
2. **阶段 B（主系统集成）**：接入 `src/mcp/tools.py`、`src/observability/langfuse.py`、`src/cli.py`、`Makefile`，先用 `make rag-sync LIMIT=200` 端到端小批试跑 + `make rag-search` 实测效果，再跑全量 2.5 万条同步（约 ~$0.02）。
3. **阶段 C（评测 + 十亿级压测 + 收尾）**：构建 `src/rag/eval_rag.py` 跑出 5 条基线量化对比表 + `scripts/bench_qdrant.py` 跑出 `exact/fp32/sq8/bq` 压测表，补齐文档与安全回归，全量 `make test` 通过后提交分支。

---

## 6. 阶段 A / B / C 实施验收结果（已全部完成）

> 面向初学者的完整原理、代码拆解、工业标准对标与 Qdrant vs 上层优化边界指南见：[RAG 原理、实现与实战学习指南](RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md)。

- **实库全量同步**：`26,118` 条文档（`news: 93`, `korea_flash: 8`, `vnfast: 57`, `tw_remarks: 25,960`）已入库 `tradepulse_texts_v1`（`status=green`, `indexed_vectors=51,662`, `quant=sq8`, `dim=1024`），消耗 `2,061,541` Embedding tokens（~$0.02），支持每批原子断点续传与 0-Token 幂等增量。
- **35 题 × 5 基线离线召回评测**（`make rag-eval NO_LANGFUSE=1`，含通用 6 槽 `DocumentContext` 上下文信封）：
  - `sql_like`：`Recall@5=0.314` / `Recall@20=0.388` / `Hit@5=0.314` / `MRR=0.237` / `NDCG@10=0.268`
  - `sparse_bm25`：`Recall@5=0.761` / `Recall@20=0.877` / `Hit@5=0.943` / `MRR=0.847` / `P50=5.5ms`
  - `dense_only`：`Recall@5=0.811` / `Recall@20=0.884` / `Hit@5=0.971` / `MRR=0.887` / `NDCG@10=0.842`
  - `hybrid_rrf`：`Recall@5=0.774` / `Recall@20=0.915` / `Hit@5=0.914` / `MRR=0.888` / `P50=602.1ms`
  - `hybrid_rerank`：**`Recall@5=0.798` / `Recall@20=0.915` / `Hit@5=0.971` / `MRR=0.950` / `NDCG@5=0.827` / `NDCG@10=0.848` / `P50=1534.1ms` / 抗注入围栏 `3/3`**（`sc_to_tw_supply` / `cross_lingual` / `filtered_metadata` / `injection_resilience` 四大场景 MRR 全部 `1.000`）
- **50,000 × 1024d Qdrant 四档量化压测**（`make rag-bench`）：
  - `bench_exact`：`Recall@10=100.00%`, `P50=13.44ms`, `1B RAM=3814.7 GB`
  - `bench_hnsw_fp32`：`Recall@10=100.00%`, `P50=9.33ms`, `1B RAM=3814.7 GB`
  - `bench_hnsw_sq8`：**`Recall@10=99.80%`, `P50=2.16ms`, `P99=4.29ms`, `1B RAM=953.7 GB`（4× 省内存、4.3× 提速、仅损 0.2% 召回）**
  - `bench_hnsw_bq`：`Recall@10=88.80%`, `P50=2.32ms`, `P99=4.41ms`, `1B RAM=119.2 GB`（32× 省内存）
