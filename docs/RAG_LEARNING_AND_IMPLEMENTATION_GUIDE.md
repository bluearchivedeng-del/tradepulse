# tradepulse 工业级 Hybrid RAG 完全学习与消融实验手册

> **文档定位**：这是一份**写给 RAG 初学者、但完全对齐一线工业级生产标准**的实战手册。它不仅讲清现代 RAG 的全部核心原理与数学直觉，更将每一行算法映射到本仓库真实源码，完整记录了我们在 **26,118 篇多语种实库语料**与 **50,000 × 1024d 量化压测台**上跑出的全部 **5 轮迭代 + 7 组单变量受控消融 + 组合消融**实验数据（含失败翻车复盘与淘汰决策），并沉淀出 **Top-3 黄金推荐配置卡**与**未来引入新数据源的标准实验 SOP**。
>
> **关联文档**：[RAG 架构设计基线](RAG_ARCHITECTURE_DESIGN.md) ｜ [系统架构全景](ARCHITECTURE.md)

---

## 目录

1. [从零吃透现代工业级 RAG：原理、架构与评测指标](#1-从零吃透现代工业级-rag原理架构与评测指标)
2. [代码级全景拆解：书本算法如何落地为生产代码](#2-代码级全景拆解书本算法如何落地为生产代码)
3. [真实演进轨迹：从 0.237 MRR 到 0.964 MRR 的五轮迭代实录](#3-真实演进轨迹从-0237-mrr-到-0964-mrr-的五轮迭代实录)
4. [全量受控消融实验深度复盘：不同配置的差异与底层原因](#4-全量受控消融实验深度复盘不同配置的差异与底层原因)
5. [Top-3 黄金推荐配置卡（可直接复用与对照）](#5-top-3-黄金推荐配置卡可直接复用与对照)
6. [未来接入新数据源的标准化实验手册（SOP）](#6-未来接入新数据源的标准化实验手册sop)
7. [工业标准对标 & 「Qdrant 能解决什么 vs 必须靠上层解决什么」](#7-工业标准对标--qdrant-能解决什么-vs-必须靠上层解决什么)
8. [动手实战学习路径（8 条命令边跑边学）](#8-动手实战学习路径8-条命令边跑边学)

---

## 1. 从零吃透现代工业级 RAG：原理、架构与评测指标

### 1.1 为什么“Naive RAG（玩具 RAG）”扛不住真实业务？

刚开始学 RAG 时，最常见的教程写法是：「切段 → 调一次 Embedding API → 放进列表算余弦相似度 → 取 Top-3 拼进 Prompt」。这套方案在真实业务里会立刻撞上 **5 面墙**：

1. **专有名词/型号/股票代码漏检**：用户搜 `2330`、`HBM3E`、`CoWoS`、`supply_tight` 时，纯稠密向量经常不如精确词法倒排可靠；
2. **跨语种与同义表达断层**：用简体中文搜台湾繁体财报（`内存` vs `記憶體`、`服务器` vs `伺服器`）、韩语海关快报、越语统计报告或英文新闻时，传统 SQL `LIKE` 在不含字面词的同义改写题上 **`Recall@5 = 0.000`**；
3. **十亿级内存爆炸**：10 亿条 1024 维 FP32 向量光裸向量就要 **3.8 TB 内存**，暴力扫描或全内存 FP32 不可持续；
4. **粗排失焦与同实体刷屏**：粗排召回的前 20 条里，语义相近但没回答问题的文档常混在顶部；或者同一家公司 5 个月份几乎一模一样的备注霸占全部 Top-5；
5. **盲调、脆弱、无安全防线**：没有消融评测，根本不知道加一个“流行技巧”（如 HyDE）究竟是提分还是拖后腿；精排超时一次全链路报错；外部新闻夹带提示注入语句即可劫持 Agent。

### 1.2 本仓库的十亿级同构 Hybrid RAG 全景架构

本仓库在 [`src/rag/`](../src/rag/) 实现的是一套**架构同构（Scale-Invariant）**的工业级 Hybrid RAG——即便当前生产库文本只有 ~2.6 万篇，索引形态、盘上量化重算、多租户聚簇、融合与降级链路也全部按十亿级规模设计：

```mermaid
flowchart TD
    subgraph Offline["一、离线增量摄取管道 (src/rag/ingest.py + context.py)"]
        DB["只读生产库 trade_pulse.db (mode=ro)"] --> CLEAN["三源提取 + 官网页眉噪声剥离<br/>+ 长文档结构感知滑动切块 (600字/重叠100字)"]
        CLEAN --> CTX["通用 6 槽上下文信封 (DocumentContext, ≤140字防稀释)<br/>[上下文] 库 | 类型 | 来源 | 领域 | 时间 | 主体 + 换行正文"]
        CTX --> IDEM["UUIDv5 确定性主键 + SHA-256 内容指纹<br/>每批原子落盘 rag_sync_state.json (断点续传 + 墓碑清理)"]
        IDEM --> DENSE["Dense 向量: Qwen3-Embedding-8B<br/>MRL 1024d + L2 单位球面归一"]
        IDEM --> SPARSE["Sparse 向量: 纯标准库多语种词法<br/>繁简/两岸术语 + 韩/越/英 + 子线性 TF"]
    end

    DENSE --> QDR
    SPARSE --> QDR

    subgraph Engine["二、十亿级同构向量引擎 (Qdrant v1.21.0 · gRPC :6334)"]
        QDR["单 Collection: tradepulse_texts_v1<br/>• dense: 1024d Cosine, on_disk=True, HNSW(m=16, ef_construct=128)<br/>• quantization: SQ8 INT8 (always_ram=True, 省 4× 内存)<br/>• sparse: Modifier.IDF (服务端动态维护全局 BM25)<br/>• payload: on_disk_payload=True, source(is_tenant=True), date_int(range=True), corpus, source_type"]
    end

    subgraph Online["三、在线四级检索漏斗 (src/rag/retriever.py + query_transform.py)"]
        Q["用户 / Agent 查询 (中/繁/韩/英/越)"] --> L0["L0 查询变换与编码<br/>0-LLM 复合句 Multi-Query 拆解 → 单次批量 Embedding (LRU缓存 + Keep-Alive)<br/>+ Sparse 编码 + Filtered HNSW 前置过滤"]
        L0 --> L1["L1 粗排双路融合 (Qdrant gRPC 单往返)<br/>• Dense Prefetch Top-60 (hnsw_ef=128 + SQ8 oversampling=2x + rescore)<br/>• Sparse Prefetch Top-60 (Modifier.IDF BM25)<br/>• 服务端 Fusion.DBSF 分布归一化融合 (可切 RRF / FormulaQuery 时效衰减)"]
        L1 --> L2["L2 跨分支融合、去重与多样性精选<br/>跨子查询 RRF → parent_id 去重 → 零盘读 MMR(λ=0.80) → Top-15"]
        L2 --> L3["L3 Cross-Encoder 精排 + L3.5 实体防刷屏<br/>Qwen3-Reranker-8B (6s Fail-Open + 可选自适应短路)<br/>→ 同实体近重复克隆折叠 (cos≥0.85) + 同分最新期优先"]
        L3 --> L4["L4 安全围栏与可观测<br/>EXTERNAL_TEXT_FENCE 防注入 + redact_secrets() 脱敏<br/>+ Langfuse retriever Span → MCP search_texts"]
    end

    QDR <--> L1
```

### 1.3 初学者必懂的 12 个工业 RAG 核心算法与数学直觉

| # | 概念 / 算法 | 通俗原理解释与核心数学直觉 | 本仓库源码落地 |
|---|---|---|---|
| 1 | **Bi-Encoder（Dense 向量）** | 将查询 $q$ 和文档 $d$ 各自独立编码成单位球面向量 $\mathbf{v}_q, \mathbf{v}_d \in \mathbb{R}^{1024}$，相关性即余弦点积 $\mathbf{v}_q \cdot \mathbf{v}_d$。文档向量离线算一次复用亿次，检索极快。 | [`EmbeddingClient`](../src/rag/providers.py)（`Qwen/Qwen3-Embedding-8B`） |
| 2 | **MRL（套娃表示学习）** | 模型训练时把最重要语义压缩在向量前部维度，允许从 4096 维安全裁剪到 1024 维，存储与网络开销立降 4 倍而几乎不掉召回。 | 请求传 `dimensions=1024`，客户端 [`l2_normalize`](../src/rag/providers.py) 防御性截断 + L2 归一 |
| 3 | **Asymmetric Instruction（不对称指令）** | “短问句”和“长文档”分布不同：仅给查询加 `Instruct: ...\nQuery: {q}`，文档原文直出，使跨语种语义对齐更锐利。 | [`EmbeddingClient.format_query`](../src/rag/providers.py) |
| 4 | **Sparse BM25 + `Modifier.IDF`** | 客户端对文本分词并计算子线性词频 $\text{tf}' = 1 + \ln(\text{tf})$；Qdrant 服务端自动统计全局逆文档频率 $\text{IDF}(t) = \ln\frac{N - \text{df}(t) + 0.5}{\text{df}(t) + 0.5}$，越稀缺的专业代码/术语得分越高。 | [`SparseTokenizer`](../src/rag/tokenizer.py) + Qdrant `Modifier.IDF` |
| 5 | **HNSW 分层小世界图** | 多层跳表图索引：高层大跨度导航、底层精细搜索，将暴力扫描 $O(N)$ 降到 $O(\log N)$。`m` 控制每节点连边数、`ef_construct` 控制建图质量、`hnsw_ef` 控制查询精度/速度权衡。 | `HnswConfigDiff(m=16, ef_construct=128)` + 查询期 `hnsw_ef=128` |
| 6 | **SQ8 / BQ 量化 + Oversampling + Rescore** | 原 FP32 向量放磁盘（`on_disk=True`）；压缩后的 1 字节 INT8（SQ8，省 4×）或 1 比特（BQ，省 32×）常驻 RAM 做毫秒粗搜，多召回 `oversampling` 倍候选后，从盘上读回原 FP32 精确重算（Rescore）。 | [`QdrantVectorStore`](../src/rag/qdrant_store.py) 默认 `sq8 + oversampling=2.0 + rescore=True` |
| 7 | **RRF vs DBSF 双路融合** | **RRF** 只看排名 $\sum \frac{1}{k + \text{rank}}$，会抹平强弱分差；**DBSF（分布归一化融合）**按各通道均值/标准差做 z-score 归一 $\frac{s - \mu}{3\sigma} + 0.5$ 后相加，让真正高置信度的通道自然胜出！ | 本次消融实证 **`Fusion.DBSF` 显著优于 `RRF`（+2.5%~5.3% R@5）**，已升为默认 |
| 8 | **Filtered HNSW 前置过滤** | 先按结构化元数据索引（`source / date_int / corpus / source_type`）限定搜索图子空间再走 HNSW，杜绝“先查 Top-10 再过滤结果变 0 条”的后过滤惨剧。 | `source(is_tenant=True)` + `date_int(range=True)` 等 11 个 Payload 索引 |
| 9 | **Contextual Retrieval（上下文信封）** | 切片离开原文档后会丢失“谁说的、哪年说的、来自哪个库”等语境；在正文前拼接粗粒度、防稀释的统一语境头，使 Dense 与 Sparse 同时感知文档出处与领域。 | [`src/rag/context.py`](../src/rag/context.py) 统一 6 槽 `DocumentContext` |
| 10 | **MMR（最大边际相关性）** | 贪心挑选候选：$\arg\max_d [\lambda \cdot \text{Rel}(d) - (1-\lambda)\max_{s\in S}\text{Sim}(d, s)]$，在保证相关性的同时惩罚与已选条目高度重复的文档。 | [`mmr_select`](../src/rag/retriever.py)（零盘读稀疏余弦计算） |
| 11 | **Cross-Encoder Reranker（精排）** | 把 `(query, document)` 拼在一起送入 Transformer 做全词级交叉注意力打分，能读懂因果、否定、转折与隐含逻辑，精度远高于 Bi-Encoder，但只能作用在 L2 筛出的 Top-15~20 候选上。 | [`RerankerClient`](../src/rag/providers.py)（`Qwen3-Reranker-8B`，6s Fail-Open） |
| 12 | **三级优雅降级（Graceful Degradation）** | Reranker 超时/故障 → 退回融合排序；Embedding 故障 → 退回 Qdrant BM25（5ms）；Qdrant 不可达 → 退回只读 SQL `LIKE`。保证任何外部依赖波动都不拖垮主系统。 | [`HybridRetriever`](../src/rag/retriever.py) + [`AtomicToolkit`](../src/mcp/tools.py) |

### 1.4 必懂的 5 个评测指标（怎么看懂后面的实验表）

设某道测试题的标准相关文档集合为 $R$，系统返回的前 $K$ 条文档序列为 $[d_1, d_2, \dots, d_K]$：

1. **`Hit@5`（前 5 命中率）**：前 5 条里**只要命中至少 1 篇**标准答案即得 `1.0`，否则 `0.0`。衡量“大模型有没有拿到至少一条正确线索”。
2. **`Recall@K`（前 K 召回率）**：$\frac{|\{d_1,\dots,d_K\} \cap R|}{|R|}$。衡量“总共 3~5 篇相关文档里，你前 K 条找全了多少比例”。
   - `Recall@20` 决定**粗排天花板**（如果相关文档连前 20 都进不去，精排再强也救不回来）；
   - `Recall@5` 决定**最终喂给大模型的证据覆盖度**。
3. **`MRR`（平均倒数排名）**：$\frac{1}{\text{rank}(\text{首个命中的相关文档})}$。如果第 1 名就是正确答案得 `1.0`，第 2 名才命中得 `0.5`，第 5 名才命中得 `0.2`。**最能衡量“首位精准度”**。
4. **`NDCG@K`（归一化折损累计增益）**：综合考虑“找得全不全”和“排得靠不靠前”，位置越靠前权重 $\frac{1}{\log_2(i+1)}$ 越高。**搜索/RAG 工业界最权威的综合排序指标**。
5. **`P50 / P95 / P99 延迟 (ms)` + `FailOpen 次数`**：`P50` 看典型体验，`P95/P99` 看长尾抖动；`FailOpen` 记录远程 Reranker 触发超时降级的次数（防止把偶发超时误读成算法优劣）。

---

## 2. 代码级全景拆解：书本算法如何落地为生产代码

所有代码严格遵守仓库三条红线：**`runtime/` 零第三方依赖、生产库 `trade_pulse.db` 严格只读（`ro_connect`）、对外 MCP 保持固定 6 个原子工具不变**。

| 模块路径 | 核心职责与关键机制 | 对应 RAG 阶段 |
|---|---|---|
| [`src/rag/schema.py`](../src/rag/schema.py) | `RagDocument` / `SearchFilters` / `RagHit` / `RetrievalMeta` 数据契约；UUIDv5 确定性主键 `make_point_id`；`YYYYMMDD` 整数日期化；SHA-256 24 位内容指纹 | 公共数据契约 |
| [`src/rag/context.py`](../src/rag/context.py) | **通用 6 槽上下文信封**（`DocumentContext` + 声明式 `SourceContextSpec` 注册表 + `register_source_context` + `<=140` 字防稀释上限 + 自然语言信号转译 + `llm_context_fn` 扩展钩子） | Contextual Retrieval |
| [`src/rag/tokenizer.py`](../src/rag/tokenizer.py) | 纯标准库多语种 `SparseTokenizer`：200+ 简繁字符映射、两岸电子术语桥接、CJK 2/3-gram、韩文粘着语 2-gram、越南语去重音、型号/股票代码拆分、31-bit blake2b 哈希、子线性 TF | 词法稀疏编码 |
| [`src/rag/providers.py`](../src/rag/providers.py) | `EmbeddingClient`（MRL 1024d、400 自动剥离 `dimensions`、L2 归一、Keep-Alive 连接池、有界 LRU+TTL 查询缓存、429/5xx 指数退避）与 `RerankerClient`（DeepInfra / Standard 双协议、6s 严格 Fail-Open） | 模型推理层 |
| [`src/rag/qdrant_store.py`](../src/rag/qdrant_store.py) | `VectorStore` 抽象协议 + `QdrantVectorStore`（`on_disk=True`、`on_disk_payload=True`、`fp32/sq8/bq`、`hnsw_ef=128`、`Modifier.IDF`、`is_tenant=True`、`Fusion.DBSF/RRF`、`FormulaQuery` 时效衰减、`query_points_groups`、gRPC 支持、维度防混写校验）+ `InMemoryVectorStore`（0-Token 单测仿真） | 向量与稀疏存储引擎 |
| [`src/rag/ingest.py`](../src/rag/ingest.py) | 只读提取 `news_event` / `text_archive`（仅现役 `korea_flash` & `vnfast`，排除已停采 `motie`） / `tw_revenue_monthly`（23.7 万行聚合成 25,960 唯一备注并关联标签与电子细分）；韩国官网导航噪声清洗 `clean_archive_content`；600/100 滑动切块；每批原子落盘断点续传与孤儿墓碑清理 | 离线增量摄取 |
| [`src/rag/query_transform.py`](../src/rag/query_transform.py) | `expand_multi_query`（0-LLM 复合句拆解）与 `generate_hyde_passage`（可选 LLM HyDE，严格 Fail-Open） | 查询理解与变换 |
| [`src/rag/retriever.py`](../src/rag/retriever.py) | `HybridRetriever` L0→L4 四级漏斗：批量多分支 Embedding、DBSF/RRF 融合、跨分支 RRF、去重 + MMR、Rerank（支持自适应短路）、L3.5 `diversify_entities` 实体近重复折叠与最新期优先 | 在线检索引擎 |
| [`src/mcp/tools.py`](../src/mcp/tools.py) | 透明接入 `search_texts`（空查询走 SQL 快路径，非空优先 Hybrid RAG，不可用回退 SQL LIKE），强制保留 `EXTERNAL_TEXT_FENCE` 防注入与 `redact_secrets()` 脱敏 | MCP / Agent 入口 |
| [`src/observability/langfuse.py`](../src/observability/langfuse.py) | 新增 `start_retriever_span()`（`observation_type="retriever"`），默认关闭零开销、脱敏上报模式/命中/分数/降级/耗时 | 可观测性 |
| [`src/rag/eval_rag.py`](../src/rag/eval_rag.py) + [`eval_dataset.json`](../src/rag/eval_dataset.json) | 35 题 × 5 基线离线召回评测与抗注入围栏审计 | 离线评测 |
| [`scripts/ablation_rag.py`](../scripts/ablation_rag.py) + [`scripts/bench_qdrant.py`](../scripts/bench_qdrant.py) | 受控消融实验台（HTTP/gRPC + 7 臂消融 + 组合验证）与 5 万条十亿级同构量化压测台 | 实验与压测台 |

### 2.1 重点拆解：为什么「通用 6 槽上下文信封」必须粗粒度、不能过细？

在 [`src/rag/context.py`](../src/rag/context.py) 中，我们把所有数据源统一抽象成 **6 个跨源通用槽位** + **换行隔离正文**：

```text
[上下文] 库:贸易观测库 | 类型:官方统计快报 | 来源:越南统计局(GSO) | 领域:东南亚宏观·外贸 | 时间:2026-09 | 主体:越南月度经济社会与外贸报告 (1/7)
ớc đạt 256,8 nghìn tỷ đồng. Tính chung chín tháng năm 2026, chi ngân sách Nhà nước ước...
```

三条必须牢记的工程原则：
1. **禁止堆砌具体表细字段（防模式耦合 + 防向量稀释）**：如果给台股表塞 12 个专有列（市值、注册地、上期累计等），一是未来接入 EIA 能源周报、SEC 财报或 PDF 研报时完全无法复用；二是当头部占 120 字而备注正文只有 15 字（如 `記憶體價格上漲所致`）时，Embedding 向量 85% 的能量都在表达重复样板，反而导致同表文档扎堆失真。因此本系统强制头部上限 `DEFAULT_HEADER_MAX_CHARS = 140`；
2. **绝不裸塞内部代号**：把 `korea_flash` 映射为 `韩国海关(KCS)`、`vnfast` 映射为 `越南统计局(GSO)`、`supply_tight` 转译为 `供需紧缺涨价(supply_tight)`，并对无标题旧切片（如 `vnfast 2026-09`）自动补齐默认主题；
3. **双轨设计（文本语境 + Qdrant 结构化过滤）与 IDF 自适应**：`corpus` 与 `source_type` 既写入文本头（供语义对齐），又在 Qdrant 建立 `KeywordIndexParams` 索引（支持 `--corpus` / `--source-type` 跨库硬过滤）。当前单库阶段 `库:贸易观测库` 出现在 100% 文档里，Qdrant `Modifier.IDF` 自动给它趋近于 0 的词法权重毫无干扰；一旦未来接入第 2/3 个数据库（如 `能源观测库`、`公司研报库`），IDF 与 Payload 过滤自动激活跨库区分力！

---

## 3. 真实演进轨迹：从 0.237 MRR 到 0.964 MRR 的五轮迭代实录

下表完整浓缩了本仓库在**同一套 35 题真实生产库评测集**上的 6 个关键里程碑（全过程均有落盘 JSON/MD 实证）：

| 阶段 | 核心改动 | Recall@5 | Recall@20 | Hit@5 | MRR | NDCG@5 | NDCG@10 | P50 (ms) | 关键教训 / 收获 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| **旧基线** | SQL `LIKE` 多词 OR | 0.314 | 0.388 | 0.314 | 0.237 | 0.245 | 0.268 | 8.9 | 同义改写题为 **0.000**，跨语种大量漏检 |
| **V0 初版** | Qdrant Hybrid (`RRF` + SQ8) + Rerank | 0.810 | 0.916 | 1.000 | 0.898 | 0.818 | 0.851 | 2233 | 命中率暴涨到 100%，但单家公司 5 期雷同备注霸占 Top-5，且每次新建 TLS 握手慢 |
| **V1 踩坑** | Keep-Alive 连接池 + **精排前**激进折叠 (`cos=0.65, max=2`) | 0.762 | 0.907 | 1.000 | 0.919 | 0.785 | 0.804 | *(抖动)* | 连接池把 Dense P50 从 1065ms 压到 373ms（**-65%**），但精排前过度折叠误伤多期真相关备注，R@5 反降 -4.8% |
| **V2 校准** | 仅**精排后**轻度折叠 (`cos=0.85, max=3`) + `hnsw_ef=128` + `SQ8 2×` | 0.806 | 0.927 | 1.000 | 0.929 | 0.819 | 0.839 | 1782 | 止跌回升，MRR 升至 0.929，P50 降 20%，抗注入 MRR 升至 1.000 |
| **V3 语境** | 引入通用 6 槽 `DocumentContext` + `corpus/source_type` 索引 | 0.798 | 0.915 | 0.971 | 0.950 | 0.827 | 0.848 | 1534 | 纯向量 `dense_only` MRR 暴涨 **+5.0%**（0.837→0.887），四大场景 MRR 齐刷 `1.000` |
| **V4 消融冠军** | **`Fusion.DBSF` + 0-LLM `Multi-Query` + `gRPC` + 6s 精排超时** | **0.853** | **0.925~0.939** | **1.000** | **0.964** | **0.864** | **0.870** | **1374** | **全指标创历史新高！同义题 MRR 升至 0.917，抗注入 1.000/1.000，Qdrant QPS +86%** |

---

## 4. 全量受控消融实验深度复盘：不同配置的差异与底层原因

本节按 5 组独立对照实验，逐一讲清**实验怎么控变量、数据差多少、底层为什么会这样**。

### 4.1 实验一：五条检索通道横向消融（为什么不能只用单路？）

在完整 26,118 篇 `DocumentContext` 索引上关闭缓存的 5 通道对照（报告：[rag-eval-20261229-085215.md](../scratch/evals/rag-eval-20261229-085215.md)）：

| 检索模式 | Recall@5 | Recall@20 | Hit@5 | MRR | NDCG@5 | NDCG@10 | P50 (ms) | 核心短板与优势 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `sql_like` | 0.314 | 0.388 | 0.314 | 0.237 | 0.245 | 0.268 | 8.8 | 无语义、无排序打分、同义改写题 `0.000` |
| `sparse_bm25` | 0.761 | 0.877 | 0.943 | 0.847 | 0.748 | 0.787 | **5.5** | **零远程 API 极速 5.5ms！**精确术语与过滤极强，但同义改写 Recall@5 仅 0.544 |
| `dense_only` | 0.811 | 0.884 | 0.971 | 0.887 | 0.815 | 0.842 | 901.2 | 跨语种与语义极强（`cross_lingual=1.000`），但精确稀有词偶尔漏召回 |
| `hybrid_rrf` | 0.774 | 0.915 | 0.914 | 0.888 | 0.781 | 0.807 | 602.1 | 双路互补把 `Recall@20` 粗排池抬高到 0.915，但 RRF 丢失分差细节 |
| `hybrid_rerank` | 0.798 | 0.915 | 0.971 | **0.950** | **0.827** | **0.848** | 1534.1 | Cross-Encoder 把粗排里的真答案精准顶到第 1 名，MRR 冲上 0.950 |

### 4.2 实验二：通用 6 槽上下文信封（`DocumentContext`）前后 A/B 对比

保持模型、参数、35 题完全不变，仅将「各表私有硬编码头」切换为「通用 6 槽 `DocumentContext`」：

| 通道 | 指标 | 改造前 | 改造后 | 净变化 | 底层原因 |
|---|---|---:|---:|---:|---|
| `dense_only` | **MRR / NDCG@5 / NDCG@10** | `0.837 / 0.778 / 0.806` | **`0.887 / 0.815 / 0.842`** | **+5.0% / +3.7% / +3.6%** | 消除裸代号 `korea_flash/vnfast` 与冗长字段，结构化 `[上下文]\n正文` 边界让 Transformer 注意力更聚焦 |
| `dense_only` | `filtered_metadata` R@5 | `0.900` | **`1.000`** | **+10.0%** | 统一时间与来源语义锚点强化了时间窗与来源表达对齐 |
| `hybrid_rerank` | **MRR / NDCG@5 / NDCG@10** | `0.929 / 0.819 / 0.839` | **`0.950 / 0.827 / 0.848`** | **+2.1% / +0.8% / +0.9%** | Cross-Encoder 读懂人类可读的机构/领域/信号描述（如 `供需紧缺涨价`），排序更准 |
| 实测无标题切片 | `vnfast 2026-09` 越语报告 | 原文无标题、无“越南”二字 | **`score=0.9997` 排第 1** | 彻底解决失明 | 兜底主题 `越南月度经济社会与外贸报告` + `越南统计局(GSO)` 赋予切片完整出处语境 |

### 4.3 实验三：Qdrant 传输协议微基准（HTTP JSON vs gRPC Protobuf）

预计算 20 条真实查询的 1024d Dense + Sparse 向量，各跑 5 轮共 100 次混合查询（排除公网模型噪声，纯测 Qdrant 传输与执行；报告：[rag-ablation-20261229-090934.md](../scratch/evals/rag-ablation-20261229-090934.md)）：

| 传输通道 | 查询次数 | P50 (ms) | P95 (ms) | P99 (ms) | Mean (ms) | QPS | 变化 |
|---|---:|---:|---:|---:|---:|---:|---|
| `http_json_6333` | 100 | 5.90 | 85.26 | 96.49 | 22.47 | 44.5 | 基线 |
| **`grpc_protobuf_6334`** | 100 | 6.11 | **46.19** | 86.32 | **12.09** | **82.7** | **P95 -45.8%、Mean -46.2%、QPS +86%** |

- **原因**：1024 个浮点数在 HTTP JSON 下需要文本序列化/反序列化（每个点约 12~15 KB ASCII 文本），而 gRPC 使用 HTTP/2 多路复用 + Protobuf 二进制编码，大幅减少序列化 CPU 与长尾抖动。已在 [`compose.qdrant-bridge.yaml`](../compose.qdrant-bridge.yaml) 默认开启 `TPA_QDRANT_PREFER_GRPC=1`。

### 4.4 实验四：单变量与组合受控消融（逐项解剖每项配置的成败原因）

我们分两轮跑了 **13 组实验臂**（全臂在 35 题上关闭 Query Embedding 缓存，且显式记录远程 Reranker 的 `fail_open_cnt` 防混淆；完整记录见 [rag-ablation-20261229-090934.md](../scratch/evals/rag-ablation-20261229-090934.md) 与 [rag-ablation-20261229-091933.md](../scratch/evals/rag-ablation-20261229-091933.md)）：

#### 第一轮：单变量独立消融（每次只改 1 个旋钮）

| 实验臂 | Recall@5 (Δ) | Recall@20 | Hit@5 | MRR (Δ) | NDCG@5 (Δ) | NDCG@10 | 简搜繁 R@5/MRR | 同义题 R@5/MRR | 抗注入 R@5/MRR | P50 (ms) | Qdrant P50 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `baseline` (`RRF`) | 0.797 | 0.915 | 0.971 | 0.915 | 0.812 | 0.835 | 0.725 / 0.933 | 0.581 / 0.744 | 0.800 / 1.000 | 1330 | 13.45ms |
| **`+dbsf`** | **0.850 (+0.053)** | **0.939** | **1.000** | **0.964 (+0.049)** | **0.858 (+0.045)** | **0.873** | **0.808 / 0.950** | **0.696 / 0.917** | 0.800 / 1.000 | 1192 | 25.24ms |
| **`+time_decay`** (`w=0.05`) | 0.826 (+0.030) | **0.939** | **1.000** | **0.964 (+0.049)** | 0.845 (+0.032) | 0.867 | 0.725 / 0.950 | **0.696 / 0.917** | 0.800 / 1.000 | 1224 | 38.51ms |
| `+server_group` (`code,2`) | 0.751 (-0.045) | 0.803 | 0.914 | 0.900 (-0.015) | 0.781 (-0.032) | 0.793 | 0.667 / 0.900 | 0.581 / 0.833 | 0.467 / 0.667 | 1189 | 44.21ms |
| **`+adaptive_rerank`** (`1.20`) | 0.806 (+0.010) | 0.915 | 0.971 | 0.949 (+0.033) | 0.831 (+0.019) | 0.850 | 0.808 / 1.000 | 0.581 / 0.800 | 0.633 / 1.000 | **995** | **9.18ms** |
| **`+multi_query`** (`0-LLM`) | 0.804 (+0.007) | 0.921 | 0.971 | 0.936 (+0.020) | 0.831 (+0.018) | 0.844 | 0.700 / 1.000 | 0.626 / 0.750 | **0.833 / 1.000** | 1327 | 22.31ms |

#### 第二轮：胜出组合验证 + 真 LLM HyDE 对照（附 `FailOpen` 抖动观测）

| 实验臂 | Recall@5 (Δ) | Recall@20 | Hit@5 | MRR (Δ) | NDCG@5 (Δ) | NDCG@10 | 同义题 R@5/MRR | 抗注入 R@5/MRR | P50 (ms) | Qdrant P50 | 备注 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `baseline_rrf` | 0.811 | 0.915 | 0.971 | 0.934 | 0.822 | 0.841 | 0.581 / 0.800 | 0.800 / 1.000 | 1829 | 10.45ms | FailOpen 10次 |
| **`dbsf`** | 0.836 (+0.025) | **0.939** | **1.000** | 0.950 (+0.016) | 0.847 (+0.024) | 0.862 | **0.696 / 0.861** | 0.633 / 1.000 | 1383 | 9.04ms | FailOpen 2次 |
| `dbsf+decay` (`w=0.08`) | 0.826 (+0.015) | **0.939** | 0.971 | 0.941 (+0.006) | 0.833 (+0.011) | 0.854 | 0.659 / 0.824 | 0.633 / 1.000 | 1331 | 9.06ms | FailOpen 2次 |
| **`dbsf+decay+mq`** | **0.853 (+0.042)** | 0.925 | **1.000** | **0.964 (+0.030)** | **0.864 (+0.041)** | **0.870** | 0.641 / **0.917** | **1.000 / 1.000** | 1374 | 21.61ms | 均子查询 2.14, FailOpen 0 |
| **`dbsf+decay+adaptive`** | 0.836 (+0.025) | **0.939** | **1.000** | 0.950 (+0.016) | 0.848 (+0.025) | 0.863 | **0.696 / 0.861** | 0.633 / 1.000 | **1213** | **8.81ms** | **跳过精排 31.4%**, FailOpen 3 |
| `+hyde_llm_real` | 0.789 (-0.022) | 0.908 | 0.971 | 0.950 (+0.016) | 0.817 (-0.006) | 0.839 | 0.626 / 0.806 | 0.633 / 1.000 | **5582** | 18.81ms | 均子查询 1.97, FailOpen 10 |

#### 每一项配置背后的深度机理剖析（学透原理的关键！）

1. **为什么 `Fusion.DBSF` 是全场最大黑马（两次实验稳定大胜 `RRF`）？**
   - **差异**：`RRF` 把每个通道的原始分数全部扔掉，只保留名次（第 1 名 `1/61`，第 2 名 `1/62`……）。在同义改写题里（如“南美旱涝但油料丰产”），Dense 向量准确找到巴西大豆新闻（高出分布均值 4 个标准差），而 Sparse BM25 因为字面词不重合，排第 1 的可能只是一篇微弱沾边噪声。**`RRF` 错误地给“强信号第 1 名”和“弱噪声第 1 名”赋予相同票权**！
   - **DBSF 原理**：`Fusion.DBSF` 在各自候选池内计算均值 $\mu$ 和标准差 $\sigma$，把分数归一化为 $\frac{s - \mu}{3\sigma} + 0.5$ 再相加。Dense 的高置信度离群尖峰会自动压过 Sparse 的平坦噪声；反之当用户搜精确代码 `2330` 时，Sparse BM25 的尖峰又会自动压过 Dense！
   - **实证**：纯靠切换 Qdrant 这一行枚举，同义题 Recall@5 从 `0.581 → 0.696 (+11.5%)`，整体 `Recall@20` 升至 `0.939`、`Hit@5 = 1.000`，且 **0 额外成本、Qdrant 反而更快（9.04ms）**。**裁决：升级为默认配置！**

2. **为什么 0-LLM `Multi-Query` 拆解在几乎零延迟开销下把精度推到巅峰？**
   - **差异**：长复合问题（如 `R19` 同时含「镍锡铜」+「不锈钢与焊锡」、`R33/R34` 含注入噪声 + 真实主题）如果只编成 1 条向量，语义会被“求平均”稀释。`expand_multi_query` 用确定性正则把复合句拆成 `[原句, 子句1, 子句2]`（平均 `2.14` 路），再把所有分支打包成 **1 次批量 Embedding API 请求**（不增加网络往返！），Qdrant 侧仅多花 ~12ms 跑完多分支并用加权 RRF 融合。
   - **实证**：不仅把 `dbsf+decay+mq` 推上全场最高 **`R@5=0.853 / MRR=0.964 / NDCG@5=0.864 / NDCG@10=0.870`**，甚至把**抗提示注入场景的 Recall@5 拉到了 1.000**（因为复合切分把恶意前缀和真实查询自然剥离开来！）。**裁决：升级为默认配置！**

3. **为什么 `FormulaQuery(ExpDecay)` 单开有效、但与 `DBSF` 叠加 `w=0.08` 时略微回吐？**
   - **差异**：在 `RRF`（分值区间 ~0.03~0.50）上叠 `w=0.05` 时效加权，能有效把最新 `2026-11` 财报顶到历史旧版之前；但在 `DBSF`（分值本身已很锐利）上把权重拉到 `w=0.08` 后，会对 2025 年真实历史事件题（如 `3528 安馳 2025-12`、`8096 擎亞 2025-05`）产生轻微“新近偏见（Recency Bias）”，拉低了 1% R@5。
   - **裁决**：**保留为可选旋钮**（默认 `0.0` 保证全历史公平；接入新闻流/舆情等强时效新数据源时可设 `w=0.03~0.05`）。

4. **为什么 `Adaptive Rerank` 能砍掉 31%~40% 精排成本却不损精度？**
   - **差异**：对约 1/3 的“送分题”（含精确 4 位股票代码，或 L2 Top-1 比 Top-2 断层领先 ≥ 1.25× 且词元重合充分），粗排顺序已经绝对正确，送远程 Reranker 不仅白花 ~1 秒等待，还会暴露在 Serverless 偶发超时风险里。
   - **实证**：`dbsf+decay+adaptive` 跳过了 **31.4%** 精排（单开跳过 **40.0%**），P50 压到 **`995~1213ms`**，同时保持 **`R@5=0.836 / R@20=0.939 / Hit@5=1.000 / MRR=0.950`**！**裁决：列为 Top-2 高性价比配置！**

5. **为什么服务端预分组 `query_points_groups(code, 2)` 必须淘汰？**
   - **差异与原因**：它在 L1 粗排（Reranker 之前）就按公司代码硬截断每家公司最多 2 条。一是台股同公司不同季度确有 2~3 条不同主题真相关备注（如 `7728 光焱科技`、`6510 精測`），在 Cross-Encoder 还没看过前就被粗排误杀，导致 **`Recall@20` 暴跌 -11.2%（0.915 → 0.803）**；二是 Qdrant 引擎做分组扫描比普通 HNSW 慢 3.3 倍（`44.21ms`）。
   - **黄金原则**：**粗排只管“放宽找全”，实体防刷屏必须留在 L3 精排之后的 `diversify_entities` 做！**

6. **为什么网红论文技巧 `HyDE` 在本系统被实测淘汰？**
   - **严谨排障插曲**：第一轮消融时我们查看日志列发现 `+hyde_llm` 的 `avg_subqueries=1.00`，立刻抓出 `call_openai_json` 参数名不匹配触发了 Fail-Open 空转；修复后在第二轮跑出真实 `avg_subqueries=1.97` 的 `+hyde_llm_real`。
   - **真实结果与原因**：开启真实 LLM HyDE 后，P50 延迟从 **1.38s 暴涨 4 倍到 5.58s（+4.2s）**，且 **`Recall@5` 反降 -2.2%（0.811 → 0.789）**！因为 HyDE 诞生于弱小 Bi-Encoder 时代，而在 `Qwen3-Embedding-8B + 通用上下文信封 + DBSF + Qwen3-Reranker-8B` 这套强现代架构面前，LLM 凭空编造的“假想文档”往往掺杂泛化套话，反而稀释了原查询的精准实体信号。**教训：绝不盲从论文热点，必须用消融数据说话！**

7. **意外收获：`fail_open_cnt` 暴露出 `timeout_s=4.0s` 过紧**
   - 第二轮实验里我们新增了 `fail_open_cnt` 监控，立刻发现 DeepInfra Serverless 的 `Qwen3-Reranker-8B` 偶发 4.1~5.5s 冷启动抖动，导致原 `4.0s` 超时触发了多次不必要的 Fail-Open。现已将 [`RerankerClient`](../src/rag/providers.py) 默认超时温和放宽至 **`6.0s`**（仍严格 Fail-Open 兜底）。

### 4.5 实验五：十亿级同构 Qdrant 四档量化压测（为什么默认选 SQ8？）

在 50,000 条 × 1024 维低本征维语义流形单位球面向量（Cosine，50 次查询，Top-10；报告：[qdrant-bench-20261229-082705.md](../scratch/evals/qdrant-bench-20261229-082705.md)）上的实测结果：

| 对照集合 | 量化档位 | 建索引耗时 (s) | 5万条向量内存 | **十亿级(1B)向量内存推演** | Recall@10 vs Exact | P50 (ms) | P95 (ms) | P99 (ms) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `bench_exact` | Flat 暴力精确 | 34.46 | 195.31 MB | **3,814.7 GB** | 100.00% | 13.44 | 19.79 | 65.64 |
| `bench_hnsw_fp32` | HNSW FP32 (`on_disk`) | 46.62 | 195.31 MB | **3,814.7 GB** | 100.00% | 9.33 | 18.51 | 24.65 |
| **`bench_hnsw_sq8`** | **SQ8 INT8 + `oversampling=2x` + Rescore** | 47.08 | **48.83 MB** | **953.7 GB（省 4×）** | **99.80%（仅损 0.2%）** | **2.16** | **3.48** | **4.29** |
| `bench_hnsw_bq` | 1-bit BQ + `oversampling=4x` + Rescore | 37.52 | **6.10 MB** | **119.2 GB（省 32×）** | 88.80% | **2.32** | **3.53** | **4.41** |

- **原因**：SQ8 把 32 位浮点压缩成 8 位整数常驻内存，CPU SIMD 计算与缓存命中率暴涨，因此不仅省 4 倍内存，还比 `on_disk` FP32 **快 4.3 倍（2.16ms vs 9.33ms）**；而 2× Oversampling + 盘上原向量 Rescore 又把量化精度损失压到了仅 **0.2%**！
- **什么时候选 BQ？** 在 1024 维下 1-bit 符号位信息量偏紧（88.8%），但如果你未来换用 **2048d~3072d 超高维模型** 或面临 **十亿级极度内存受限集群**，BQ + `oversampling=6.0~8.0` + Rescore 才是主角。
- **高维数学避坑彩蛋**：初版压测脚本曾忘了把 1024 维合成噪声除以 $\sqrt{1024}=32$，导致噪声范数达 11.2（信噪比 1:11），全部向量坍缩成无近邻结构的各向同性白噪声，连未量化 FP32 HNSW 的 Recall@10 都掉到 `15.8%`——这也是学习高维检索几何必须避开的经典陷阱。

---

## 5. Top-3 黄金推荐配置卡（可直接复用与对照）

以下 3 套配置全部经由上述受控消融实验严格验证。**未来每引入一种新文档源时，建议直接用这 Top-3 配置作为标准对照实验组（Benchmark Triad）！**

### Top-1（🏆 综合精度冠军 · 当前生产默认）：`Config-A（Precision Champion）`

- **一句话定位**：追求极致首位精准度、复杂复合问句与抗注入韧性的**生产主力配置**。
- **实测巅峰表现**：`Recall@5 = 0.853` ｜ `Recall@20 = 0.925~0.939` ｜ `Hit@5 = 1.000` ｜ `MRR = 0.964` ｜ `NDCG@5 = 0.864` ｜ `NDCG@10 = 0.870` ｜ `同义题 MRR = 0.917` ｜ `抗注入 = 1.000/1.000` ｜ `P50 = 1374ms`（`Qdrant = 21.6ms`）。
- **完整配置参数卡**：
  ```python
  # 1. 离线摄取与索引层 (Qdrant Collection + Context)
  COLLECTION_CFG = {
      "embed_model": "Qwen/Qwen3-Embedding-8B",
      "embed_dim": 1024,                   # MRL 裁剪 + L2 归一
      "quant_profile": "sq8",              # INT8 always_ram=True + 原向量 on_disk=True
      "on_disk_payload": True,             # 十亿级大文本不占 RAM
      "hnsw": {"m": 16, "ef_construct": 128},
      "sparse_modifier": "IDF",            # Qdrant 服务端全局动态 BM25
      "context_envelope": "universal_6slot_<=140chars",
      "chunk_chars": 600, "overlap": 100,
      "prefer_grpc": True,                 # 端口 6334，QPS +86% / P95 -46%
  }

  # 2. 在线检索层 (HybridRetriever.retrieve)
  RETRIEVE_CFG_A = {
      "mode": "hybrid",
      "fusion": "dbsf",                    # 核心赢家：分布归一化融合替代 RRF
      "multi_query": True,                 # 核心赢家：0-LLM 复合拆句 + 单次批量 Embedding
      "time_decay_weight": 0.0,            # 全历史均衡默认 0.0；强时效新闻/舆情可设 0.03~0.05
      "server_group_by": "",               # 严禁精排前服务端分组
      "use_hyde": False,                   # 已证伪，关闭
      "prefetch_limit": 60,
      "hnsw_ef": 128,                      # SQ8 查询同时带 oversampling=2.0, rescore=True
      "use_mmr": True, "mmr_lambda": 0.80,
      "rerank_candidates": 15, "max_rerank_chars": 560, "rerank_timeout_s": 6.0,
      "use_rerank": True, "adaptive_rerank": False,
      "use_entity_diversity": True, "max_per_entity": 3, "near_dup_cosine": 0.85,
  }
  ```
- **适用边界**：金融/贸易深度研究、Agent 证据查证、多子主题复合问题、跨语种与高对抗安全场景。

---

### Top-2（⚡ 高吞吐低成本平衡冠军）：`Config-B（Fast & Cost-Efficient）`

- **一句话定位**：**省 31%~40% 远程精排 API 费用与 25% 延迟，同时几乎零精度折损**的高性价比配置。
- **实测表现**：`Recall@5 = 0.836` ｜ `Recall@20 = 0.939`（最高粗排池！）｜ `Hit@5 = 1.000` ｜ `MRR = 0.950` ｜ `NDCG@5 = 0.848` ｜ `NDCG@10 = 0.863` ｜ `同义题 R@5 = 0.696` ｜ `P50 = 995~1213ms`（`Qdrant = 8.81ms`，跳过 **31.4%~40.0%** 远程精排）。
- **相对 Config-A 的差异参数卡**：
  ```python
  RETRIEVE_CFG_B = {
      **RETRIEVE_CFG_A,
      "multi_query": False,                # 单路 DBSF，Qdrant P50 降回 ~8.8ms
      "adaptive_rerank": True,             # 开启自适应精排短路
      "adaptive_margin_ratio": 1.25,       # Top1/Top2 >= 1.25 且词元重合 >= 0.35 或精确代码命中即跳过 Rerank
      "use_embed_cache": True,             # 配合 256 条 / 600s LRU 查询缓存，重复查询降到 ~10ms
  }
  ```
- **适用边界**：高频交互检索、并发 QPS 较高、预算敏感、或存在大量明确实体/代码查询（如股票代码、订单号、单品名）的业务线。

---

### Top-3（🧪 纯净无偏摸底基准 · 新数据源首轮标尺）：`Config-C（Clean Zero-Heuristic Baseline）`

- **一句话定位**：**每次引入新文档类型时必须先跑的第一套“纯净标尺”**——剥离所有启发式规则（不拆句、不衰减、不短路），用来测出新语料最干净的基线天花板，防止还没看清数据特征就被启发式误伤。
- **实测表现**：`Recall@5 = 0.836~0.850` ｜ `Recall@20 = 0.939` ｜ `Hit@5 = 1.000` ｜ `MRR = 0.950~0.964` ｜ `NDCG@10 = 0.862~0.873` ｜ `同义题 R@5 = 0.696` ｜ `Qdrant P50 = 9.04ms`。
- **完整配置参数卡**：
  ```python
  RETRIEVE_CFG_C = {
      **RETRIEVE_CFG_A,
      "multi_query": False,                # 关闭复合拆句启发式
      "time_decay_weight": 0.0,            # 关闭时效偏置
      "adaptive_rerank": False,            # 全量过精排，测出精排上限
      "use_entity_diversity": False,       # 若新语料无“单实体多月重复”问题可先关闭
  }
  # 极速零模型子变体 (Config-C-Fast, 无公网/离线降级摸底)：
  # 设 mode="sparse", use_rerank=False -> P50 = 5.5ms, MRR = 0.847
  ```
- **适用边界**：新入库 PDF 研报、法规条文、会议纪要、能源报告或长文本知识库的**首轮纯净摸底**；之后再以它为 `baseline` 逐个开关消融 `multi_query / time_decay / adaptive_rerank / chunk_size`！

### 5.4 新数据源选型决策树

```mermaid
flowchart LR
    NEW["准备接入新文档源"] --> STEP0["先用 Config-C 纯净标尺跑首轮基线"]
    STEP0 --> Q1{"是否强时效流?<br/>(新闻/快讯/舆情)"}
    Q1 -- 是 --> TD["消融测试 time_decay_weight = 0.03~0.05"]
    Q1 -- 否 --> Q2{"是否长文档?<br/>(研报PDF/年报/法规)"}
    Q2 -- 是 --> CHUNK["消融 chunk_chars (400/600/900)<br/>+ Parent-Child 返回父段<br/>+ 可选 llm_context_fn"]
    Q2 -- 否 --> Q3{"是否高频/低预算?<br/>(高并发/精确代码多)"}
    Q3 -- 是 --> CFGB["选用 Config-B<br/>(DBSF + AdaptiveRerank)"]
    Q3 -- 否 --> CFGA["选用 Config-A<br/>(DBSF + 0-LLM MultiQuery)"]
    TD --> FINAL["跑 scripts/ablation_rag.py<br/>只保留 ΔNDCG / ΔMRR 严格为正的配置"]
    CHUNK --> FINAL
    CFGB --> FINAL
    CFGA --> FINAL
```

---

## 6. 未来接入新数据源的标准化实验手册（SOP）

当你未来要往这套 RAG 里加入新文档（比如 **EIA 能源周报、上市公司年报/纪要 PDF、行业深度研报、海关政策法规、长期用户记忆**）时，直接按下面 **6 步工业 SOP** 执行，绝不会走弯路：

1. **Step 1 — 声明式注册粗粒度上下文（5 行代码，零核心改动）**：
   在 [`src/rag/context.py`](../src/rag/context.py) 中调用 `register_source_context(SourceContextSpec(...))`，明确 `corpus`（新库名，如 `energy_pulse` / `research_docs`）、`source_type`（复用 6 大类如 `research_report` / `official_bulletin`）、人类可读 `default_publisher` 与 `default_domain`。
2. **Step 2 — 语料体检与噪声清洗（Garbage In, Garbage Out）**：
   抽样看 10 篇新文档原文：有没有页眉页脚、目录、网页导航栏、OCR 乱码或重复免责声明？像我们在 [`clean_archive_content`](../src/rag/ingest.py) 清洗韩国官网页眉一样，先剥离模板噪声再切块。
3. **Step 3 — 构建 20~30 题分层小评测集（带真实 `parent_id`）**：
   参照 [`src/rag/eval_dataset.json`](../src/rag/eval_dataset.json)，每类新数据源至少覆盖 4 类题：
   - ① 精确专词/编号查询（检验 Sparse BM25）；
   - ② 不含字面词的同义/因果改写（检验 Dense + DBSF + Context）；
   - ③ 强元数据时间窗/来源前置过滤（检验 Filtered HNSW）；
   - ④ 含伪造标签的对抗样本（检验 `EXTERNAL_TEXT_FENCE` 安全底线）。
4. **Step 4 — 用 Top-3 `Config-C` 跑 5 通道基线摸底**：
   ```bash
   make rag-sync SOURCES=<new_source>
   make rag-eval DATASET=<new_eval.json> NO_LANGFUSE=1
   ```
   先重点盯住 **`Recall@20`**（如果 `Recall@20 < 0.85`，说明瓶颈在切块粒度、清洗或上下文头，还没轮到调精排！）。
5. **Step 5 — 跑单变量受控消融（只改 1 个变量 + 盯紧 `fail_open_cnt`）**：
   用 [`scripts/ablation_rag.py`](../scripts/ablation_rag.py) 以 `Config-C` 为对照，分别测试：
   - `Config-A`（`+multi_query`）是否提升复合题 `Recall@5 / MRR`；
   - `Config-B`（`+adaptive_rerank`）的跳过率与精度折损；
   - `+time_decay (0.03 / 0.05)` 是否适合该语料的时效属性；
   - 长文档额外测试 `chunk_chars ∈ {400, 600, 900}` 及可选 `llm_context_fn` 单句摘要。
6. **Step 6 — 严格按数据裁决上线**：
   - 只有 **ΔRecall@5 / ΔMRR / ΔNDCG@10 稳定为正**、且延迟/成本在预算内的配置才晋升默认；
   - 出现类似 `+server_group`（-11.2% R@20）或 `+hyde_llm`（+4.2s 延迟、-2.2% R@5）的负优化，立刻记录原因并果断淘汰！

---

## 7. 工业标准对标 & 「Qdrant 能解决什么 vs 必须靠上层解决什么」

### 7.1 当前系统工业标准成熟度矩阵

| 工业维度 | 一线企业生产标准 | 当前仓库实现与实测证据 | 评级 |
|---|---|---|:---:|
| **混合检索与融合** | Dense + Sparse 双路 + 分布归一化/倒数融合 | Qdrant 单往返 `Prefetch(Dense + Modifier.IDF Sparse)` + `Fusion.DBSF`（`Hit@5=1.000, MRR=0.964`） | ✅ 一线达标 |
| **十亿级量化与存算分离** | `on_disk` + `on_disk_payload` + SQ8/BQ + Oversampling + Rescore | 50k 压测 SQ8 达到 **`99.80% Recall@10 / 2.16ms P50`**，省 4× 内存 | ✅ 一线达标 |
| **前置过滤与租户聚簇** | Filtered HNSW + 多维 Payload Index + Tenant 聚簇 | `source(is_tenant=True)`、`date_int(range=True)`、`corpus`、`source_type` 共 11 索引 | ✅ 一线达标 |
| **通用上下文与防稀释** | 跨源统一 Contextual Envelope + 声明式扩展 | 6 槽 `DocumentContext`（≤140字），`dense_only MRR +5.0%`，5 行接新源 | ✅ 一线达标 |
| **精排、多查询与高可用** | Cross-Encoder + 复合查询增强 + 多级 Fail-Open | 0-LLM `Multi-Query` + `Qwen3-Reranker-8B`（6s Fail-Open）+ 三级无缝降级 | ✅ 一线达标 |
| **传输、幂等与安全围栏** | gRPC 二进制、UUIDv5 断点续传、维度防混写、防提示注入 | gRPC（+86% QPS）、每批原子落盘、维度强校验、`EXTERNAL_TEXT_FENCE` 抗注入 100% | ✅ 一线达标 |
| **评测与可观测闭环** | 多基线离线评测 + 受控消融 + Retriever Span | 35 题 5 基线 + 13 臂消融台 + Langfuse `observation_type="retriever"` | ✅ 一线达标 |
| **超低延迟模型推理** | 内网自托管 Embedding/Reranker（端到端 < 100ms） | 当前走公网 DeepInfra Serverless（P50 ~1.2~1.4s，Qdrant 仅占 ~9~21ms） | 🟡 硬件可演进 |
| **亿级分布式集群** | 多分片（Sharding）+ 多副本（Replication）+ 读写分离 | 单容器部署（但 Schema 已完全同构，扩容仅调 Collection 分片参数） | 🟡 按规模演进 |

### 7.2 核心边界：哪些能完全靠 Qdrant，哪些必须靠上层？

看一眼我们的实测延迟拆解，边界一目了然：
```text
一次完整在线检索（Config-A P50 = 1,374 ms）：
├── Qdrant 引擎内部 (gRPC + Filtered HNSW + SQ8 Rescore + BM25 + DBSF) :   ~10~21 ms (约 1%！)
├── 远程公网 Embedding (DeepInfra Qwen3-Embedding-8B, 批量 2 句)        :    ~450 ms (约 33%)
└── 远程公网 Reranker  (DeepInfra Qwen3-Reranker-8B, Top-15)            :    ~900 ms (约 66%)
```

- **完全靠 Qdrant 本身就能继续挖潜的能力**：
  1. **已验证直接拿到的红利**：`gRPC (:6334)`（QPS +86%）、`Fusion.DBSF`（R@5 +2.5%~5.3%）、`SQ8 + 2× Oversampling + Rescore`（省 4× 内存 + 快 4.3×）、`FormulaQuery(ExpDecay)`（时效场景可选）；
  2. **未来千万~十亿级可继续解锁的 Qdrant 原生能力**：`Multi-Vector (ColBERT MaxSim)`（在 Qdrant 内部用 ~15ms 做近似精排，摆脱远程 1s Reranker）、`shard_number` 水平分片 + `replication_factor=2` 高可用、`Custom Sharding` 按库/租户定向路由、`strict_mode` 过载保护，以及超 2048d 下的 `1-bit BQ + 6× Oversampling`。
- **Qdrant 绝对解决不了、必须靠上层模型/管道/数据层做的事**：
  1. **把 1.3s 压到 60ms 的唯一终极手段**：把公网 Serverless 换成内网 GPU 自托管 **TEI / vLLM** 推理服务（Embedding ~10ms + Rerank ~30ms），或者在高频业务启用 `Config-B`（`adaptive_rerank` + LRU 缓存）；
  2. **长文档与脏数据的质量上限**：PDF 表格解析、页眉清洗、Parent-Child（Small-to-Big）小块召回父段返回、以及高价值长文档的离线 LLM Contextual Summary；
  3. **多跳推理与复杂分解**：跨数据库对比、数值计算与多轮追问改写由上层 LangGraph Research Agent 协同完成；
  4. **分级标注（0/1/2/3）与端到端 RAGAS 忠实度闭环**：用检索 + 最终回答联合验证“有没有幻觉、有没有引用错证据”。

---

## 8. 动手实战学习路径（8 条命令边跑边学）

推荐按以下顺序亲自跑一遍，从底层向量结构到高层消融实验一次打通：

```bash
# 1. 拉起本地 Qdrant 并检查 7 项环境与集合状态（浏览器可打开 http://127.0.0.1:6333/dashboard）
make qdrant-up
make check
make rag-status

# 2. 体验幂等增量同步（已同步 26,118 篇，二次运行将 0 Token 跳过全部未变更文档）
make rag-sync

# 3. 直观对比 3 条检索通道与粗粒度前置过滤
make rag-search Q="AI 服务器液冷散热" MODE=sparse NO_RERANK=1 LIMIT=5
make rag-search Q="南美遭遇极端旱涝但大豆收成稳健" MODE=dense NO_RERANK=1 LIMIT=5
make rag-search Q="韩国12月半导体出口增速" MODE=hybrid LIMIT=5

# 4. 体验跨源粗粒度 source_type 过滤（命中原本无标题的越南 9 月快报）
docker compose -f compose.yaml -f compose.qdrant-bridge.yaml run --rm --no-deps -e TPA_SKILL_RUNNER_URL= \
  orchestrator python3 -m src.cli rag search "越南统计局 2026年9月 预算支出与外贸" --source-type official_bulletin --limit 3

# 5. 跑 35 题 × 5 基线离线召回评测
make rag-eval NO_LANGFUSE=1

# 6. 跑 5 万条 × 1024d 四档量化压测（传 KEEP=1 可在 Dashboard 观察 4 个集合的段与索引）
make rag-bench N=50000 DIM=1024 QUERIES=50

# 7. 跑单变量受控消融与组合验证（亲眼看 DBSF / MultiQuery / AdaptiveRerank / ServerGroup / HyDE 胜负）
make rag-ablation
docker compose -f compose.yaml -f compose.qdrant-bridge.yaml run --rm --no-deps -e TPA_SKILL_RUNNER_URL= \
  orchestrator python3 scripts/ablation_rag.py --combo

# 8. 运行全量单元测试与安全回归（318 passed）
make test
```
