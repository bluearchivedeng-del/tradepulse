# Qdrant Hybrid RAG 技术架构与实验手册

> 关联文档：[系统架构](ARCHITECTURE.md) ｜ [研究图生命周期](RESEARCH_GRAPH_LIFECYCLE.md) ｜ [Langfuse 部署](LANGFUSE_SETUP_GUIDE.md)

## 1. 整体架构

严格遵循 `runtime/` 零三方依赖、主库 `trade_pulse.db` 严格只读（`ro_connect`）、对外 MCP 保持固定 6 个原子工具。

```mermaid
flowchart TD
    subgraph Ingest["离线增量摄取 (src/rag/ingest.py + context.py)"]
        DB["只读主库 trade_pulse.db (mode=ro)"] --> CLEAN["三源提取 + 模板噪声清洗 + 600/100 滑动切块"]
        CLEAN --> CTX["6 槽通用上下文信封 DocumentContext (≤140字)"]
        CTX --> IDEM["UUIDv5 主键 + SHA-256 指纹 + rag_sync_state.json 断点续传/墓碑清理"]
        IDEM --> VEC["Dense: Qwen3-Embedding-8B MRL 1024d (L2) + Sparse: 纯标准库多语种词法"]
    end
    VEC --> QDR["Qdrant v1.21.0 (gRPC :6334 · Collection: tradepulse_texts_v1)\ndense: 1024d Cosine, on_disk=True, HNSW(m=16, ef_construct=128), SQ8(always_ram)\nsparse: Modifier.IDF | payload: on_disk_payload=True + 11 项前置过滤索引"]
    subgraph Online["在线四级检索漏斗 (src/rag/retriever.py + query_transform.py)"]
        Q["查询 (中/繁/韩/英/越)"] --> L0["L0: 0-LLM Multi-Query 拆解 → 单次批量 Embedding (LRU+Keep-Alive) + Sparse + Filtered HNSW"]
        L0 --> L1["L1: Qdrant 单往返 Prefetch(Dense Top-60 SQ8 2x+Rescore, Sparse Top-60 IDF) → Fusion.DBSF"]
        L1 --> L2["L2: 外层加权累加 DBSF (1.0/0.7) → parent_id 去重 → 零盘读 MMR(λ=0.80) → Top-15"]
        L2 --> L3["L3: Qwen3-Reranker-8B (6s Fail-Open) → L3.5 实体防刷屏 (cos≥0.85 折叠, 单实体≤3)"]
        L3 --> L4["L4: EXTERNAL_TEXT_FENCE + redact_secrets() + Langfuse retriever Span → search_texts"]
    end
    QDR <--> L1
```

## 2. 模块与关键技术点

| 模块 | 关键技术点 |
|---|---|
| `src/rag/schema.py` | `RagDocument` / `SearchFilters` / `RagHit` / `RetrievalMeta`；UUIDv5 确定性主键；`YYYYMMDD` 整数日期；SHA-256 24 位内容指纹 |
| `src/rag/context.py` | 通用 6 槽 `DocumentContext`（`corpus` / `source_type` / `publisher` / `domain` / `time` / `subject`，上限 `140` 字防向量稀释）；声明式 `SourceContextSpec` 注册表与 `register_source_context`；内部代号转人类可读描述；双轨写入文本头与 Qdrant `KeywordIndex` |
| `src/rag/tokenizer.py` | 纯标准库 `SparseTokenizer`：200+ 简繁映射、两岸电子术语桥接、CJK 2/3-gram、韩文 2-gram、越语去重音、型号/股票代码拆分、31-bit blake2b 哈希、子线性 TF（`1 + ln(tf)`），配合服务端 `Modifier.IDF` |
| `src/rag/providers.py` | `EmbeddingClient`：MRL 1024d（400 自动剥离 `dimensions`）、非对称 Query 指令、L2 归一、Keep-Alive 连接池、256 条/600s LRU 查询缓存、429/5xx 退避；`RerankerClient`：DeepInfra/Standard 双协议、`6.0s` Fail-Open |
| `src/rag/qdrant_store.py` | `VectorStore` 协议 + `QdrantVectorStore`（`on_disk=True`、`on_disk_payload=True`、`fp32/sq8/bq`、`hnsw_ef=128`、`source(is_tenant=True)`、`date_int(range=True)`、11 项 Payload 索引、`Fusion.DBSF/RRF`、`FormulaQuery` 时效衰减、gRPC 优先、维度防混写）+ `InMemoryVectorStore`（0-Token 单测） |
| `src/rag/ingest.py` | 只读提取 `news_event` / `text_archive`（仅现役 `korea_flash` & `vnfast`） / `tw_revenue_monthly`（聚合成唯一备注并关联标签与电子细分）；官网页眉清洗 `clean_archive_content`；600/100 滑动切块；每批原子落盘断点续传与孤儿墓碑清理 |
| `src/rag/query_transform.py` | `expand_multi_query`（0-LLM 复合句正则拆解）与可选 `generate_hyde_passage`（Fail-Open，实测已默认关闭） |
| `src/rag/retriever.py` | `HybridRetriever` L0→L4 漏斗：批量多分支编码、DBSF 内层融合、外层 `1.0/0.7` 加权累加、去重 + MMR、Rerank（支持自适应短路）、L3.5 `diversify_entities`；三级降级：Reranker 故障→融合排序、Embedding 故障→BM25、Qdrant 不可达→只读 SQL `LIKE` |
| `src/mcp/tools.py` & `observability/` | `search_texts` 非空查询优先 Hybrid RAG、空查询走 SQL 快路，强制 `EXTERNAL_TEXT_FENCE` + `redact_secrets()`；Langfuse `start_retriever_span()` 脱敏上报 |
| `src/rag/eval_rag.py` / `scripts/` | 35 题 × 5 基线离线召回评测（`eval_dataset.json`）、单变量/组合消融台（`scripts/ablation_rag.py`）、量化压测台（`scripts/bench_qdrant.py`） |

## 3. 核心实验数据与结论

评测基座：26,118 篇多语种实库文本、35 题分层评测集（含精确代码、简搜繁、跨语种、同义改写、元数据过滤与提示注入对抗），关闭 Query Embedding 缓存。

### 3.1 五通道基线对比

| 模式 | Recall@5 | Recall@20 | Hit@5 | MRR | NDCG@5 | NDCG@10 | P50 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `sql_like` | 0.314 | 0.388 | 0.314 | 0.237 | 0.245 | 0.268 | 8.8 |
| `sparse_bm25` | 0.761 | 0.877 | 0.943 | 0.847 | 0.748 | 0.787 | **5.5** |
| `dense_only` | 0.811 | 0.884 | 0.971 | 0.887 | 0.815 | 0.842 | 901.2 |
| `hybrid_rrf` | 0.774 | 0.915 | 0.914 | 0.888 | 0.781 | 0.807 | 602.1 |
| `hybrid_rerank` (DBSF+MQ 默认) | **0.853** | **0.925~0.939** | **1.000** | **0.964** | **0.864** | **0.870** | 1374 |

- **6 槽 `DocumentContext` A/B 收益**：`dense_only` MRR `+5.0%`（0.837→0.887）、`filtered_metadata` R@5 `+10.0%`（0.900→1.000）；`hybrid_rerank` MRR `+2.1%`。
- **gRPC vs HTTP（100 次混合查询微基准）**：gRPC `:6334` 相比 HTTP JSON `:6333`，P95 `-45.8%`（85.26→46.19ms）、Mean `-46.2%`（22.47→12.09ms）、QPS `+86%`（44.5→82.7），已在 `compose.qdrant-bridge.yaml` 默认开启 `TPA_QDRANT_PREFER_GRPC=1`。

### 3.2 受控消融与淘汰决策

| 消融项 | 实测影响（vs RRF 基线） | 裁决 |
|---|---|---|
| **`Fusion.DBSF`** | R@5 `+2.5%~5.3%`、R@20→`0.939`、Hit@5→`1.000`、同义题 R@5 `+11.5%` | **默认开启**：保留分布分差，避免 RRF 等权放大弱通道噪声 |
| **0-LLM `Multi-Query` + 外层加权 DBSF** | 叠加后达峰值 `R@5=0.853 / MRR=0.964 / NDCG@10=0.870`、抗注入 `1.000/1.000` | **默认开启**：单次批量 Embedding 零额外往返，外层按 `1.0/0.7` 累加保留分差 |
| **`Adaptive Rerank` (`margin=1.25`)** | 跳过 `31.4%~40.0%` 精排、P50 降至 `995~1213ms`，保持 `R@5=0.836 / MRR=0.950` | **高性价比可选**（Config-B） |
| **`FormulaQuery(ExpDecay)`** | 强时效有益，但在全历史题上 `w=0.08` 引发轻微新近偏见（R@5 `-1.0%`） | **默认 `0.0`**；新闻/舆情等强时效源可设 `0.03~0.05` |
| **服务端预分组 `query_points_groups`** | 精排前硬截断致 R@20 暴跌 `-11.2%`（0.915→0.803），Qdrant 慢 `3.3×` | **淘汰**：实体防刷屏仅在 L3 精排后执行（`cos≥0.85, max=3`） |
| **LLM `HyDE`** | P50 暴涨至 `5582ms`（`+4.2s`），R@5 反降 `-2.2%` | **淘汰**：强 Embedding+Reranker 下假想文档反而稀释精确实体信号 |

### 3.3 Qdrant 量化压测（50,000 × 1024d Cosine，Top-10）

| 档位 | 建索引 (s) | 5 万条向量内存 | 压缩比 | Recall@10 vs Exact | P50 (ms) | P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `exact` (Flat) | 34.46 | 195.31 MB | 1× | 100.00% | 13.44 | 19.79 |
| `fp32` (HNSW `on_disk`) | 46.62 | 195.31 MB | 1× | 100.00% | 9.33 | 18.51 |
| **`sq8` (INT8 + `2×` Oversampling + Rescore)** | 47.08 | **48.83 MB** | **4×** | **99.80%** | **2.16** | **3.48** |
| `bq` (1-bit + `4×` Oversampling + Rescore) | 37.52 | **6.10 MB** | **32×** | 88.80% | 2.32 | 3.53 |

- 默认选用 **`sq8`**：省 4× 内存、比 `on_disk` FP32 快 `4.3×` 且 Recall@10 仅损 `0.2%`；`bq` 适合 ≥2048d 或极度内存受限场景（配 `oversampling=6~8`）。
- 端到端延迟构成（Config-A P50 `1374ms`）：Qdrant 仅占 `~10~21ms`（~1%），其余为公网 DeepInfra Embedding（~450ms）与 Reranker（~900ms）；进一步降延迟须将模型推理迁至内网 TEI/vLLM 或启用 `Config-B`。

## 4. 三套推荐配置卡

- **Config-A（默认 · 精度优先）**：`sq8` + `prefer_grpc=True` + `fusion="dbsf"` + `multi_query=True` + `time_decay_weight=0.0` + `use_mmr=True(0.80)` + `use_rerank=True(top15, 6s)` + `use_entity_diversity=True(max=3, cos=0.85)`；实测 `R@5=0.853 / MRR=0.964 / P50=1374ms`。
- **Config-B（吞吐与成本平衡）**：基于 Config-A 改 `multi_query=False`、`adaptive_rerank=True(margin=1.25)`、`use_embed_cache=True`；省 31%~40% 精排调用，`R@5=0.836 / R@20=0.939 / MRR=0.950 / P50=995~1213ms`。
- **Config-C（新源摸底纯净基线）**：基于 Config-A 改 `multi_query=False`、`time_decay_weight=0.0`、`adaptive_rerank=False`、`use_entity_diversity=False`（离线零模型降级变体：`mode="sparse", use_rerank=False`，`P50=5.5ms, MRR=0.847`）。

## 5. 接入新数据源 SOP

1. 在 `src/rag/context.py` 调用 `register_source_context(SourceContextSpec(...))` 注册 `corpus` / `source_type` / 来源与领域。
2. 抽样清洗模板页眉/导航/噪声后再按 `600/100` 切块。
3. 参照 `src/rag/eval_dataset.json` 构造 20–30 题分层评测集（精确词、同义改写、元数据过滤、对抗注入）。
4. 先用 **Config-C** 跑 `make rag-sync` + `make rag-eval`，优先核查 `Recall@20`（<0.85 先优化清洗/切块/上下文）。
5. 用 `scripts/ablation_rag.py` 逐项验证 `multi_query`、`adaptive_rerank`、`time_decay` 与 `chunk_chars`，同步监控 `fail_open_cnt`，仅上线 ΔNDCG/ΔMRR 稳定为正的配置。

## 6. 常用命令

```bash
make qdrant-up / qdrant-status / qdrant-down     # 启停本地 Qdrant（Dashboard: http://127.0.0.1:6333/dashboard）
make rag-status                                  # 集合统计、量化档位与同步状态
make rag-sync                                    # 只读主库增量同步（可选 SOURCES= LIMIT= QUANT= SPARSE_ONLY=1 REBUILD=1）
make rag-search Q="韩国半导体出口增速"             # 检索诊断（可选 SOURCE= SINCE= MODE=hybrid|dense|sparse NO_RERANK=1 JSON=1）
make rag-eval NO_LANGFUSE=1                      # 35 题 × 5 基线离线召回评测
make rag-bench N=50000 DIM=1024 QUERIES=50       # Qdrant 四档量化压测（传 KEEP=1 保留集合）
make rag-ablation                                # 单变量受控消融（组合验证传 --combo 调 scripts/ablation_rag.py）
```
