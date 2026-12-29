# RAG 理论与架构学习进度档案

> **新会话快速接续指令**：请先阅读本文档，确认学习节奏与已完成节点，从 **【下一站】第二阶 · 第 6 块** 开始，延续**“每次只讲 1 小块 + 配可心算数字例子 + 讲完停下来等提问确认再继续”**的节奏！
>
> 关联文档：[RAG 原理与消融实战手册](RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md) ｜ [RAG 架构设计基线](RAG_ARCHITECTURE_DESIGN.md) ｜ [演进 TODO](TODO.md)

---

## 一、学习者基础画像与教学偏好

- **已有前置基础（Day 1 已学）**：Embedding、BM25、RRF、Cross-Encoder Rerank、Recall 指标、HNSW（已校准拼写与“多层跳表 + `ef` 队列避免陷入局部最优”）、Contextual Retrieval；并自主拍板选型 `Qdrant + Qwen3-Embedding-8B + Qwen3-Reranker-8B`。
- **教学节奏约定（严格遵守）**：
  1. **严禁一次塞太多块**：每次只讲 **1 小块**，讲完立刻停下来等理解与追问；
  2. **多用迷你数字例子 / 手算对比**（如 4 维→2 维 L2 归一化、6 词宇宙稀疏向量、10 篇文档手算 DBSF vs RRF）；
  3. **结合本仓库真实代码与实测消融数据**，坦诚讲清每个超参数/权衡的真实由来，绝不糊弄。

---

## 二、进度总览（已完成 5 / 11 块）

### ✅ 第一阶：核心算法进阶（5 / 5 全部通关）

| # | 知识点 | 状态 | 关键掌握点 & 今日碰撞出的精华成果 |
|---|---|---|---|
| 1 | **Embedding 进阶**：MRL 套娃降维 + L2 归一 + 非对称指令 | ✅ 已吃透 | 理解 MRL 是模型原生嵌套训练支持（直接舍弃后 3072 维省 4× 资源）；用 4D→2D 手算看懂截断后必须重做 L2 归一；彻底区分“Python 写死 Query 固定前缀模板（文档不加）”与“LLM 生成文本（HyDE）”，并延伸出以文搜文（切模板或回归对称编码）与 L0 任务路由 |
| 2 | **无 ES 多语种稀疏检索**：Sparse Vector + Feature Hashing + 子线性 TF + 服务端 `Modifier.IDF` | ✅ 已吃透 | 用 6 词宇宙看透稀疏向量“逻辑=整个词表维度、物理存储=去重 token 数”、`PointStruct` 左右双通道（Dense 走模型，Sparse 纯本地）、IDF 在入库记账 `N/df` 而在查询瞬间实时相乘。<br/>**💡 两项高价值发现**：① 亲自指出代码实际是「子线性 TF-IDF（缺原版 BM25 的 `avgdl` 文档长度归一化）」；② 明确不喜手工语种/术语预处理，已记入 [`TODO.md` 3.5](TODO.md)（升级多语种 BPE / `BGE-M3 Sparse`） |
| 3 | **融合理论升级**：`DBSF`（3-sigma 分布标准分）vs `RRF` | ✅ 已吃透 | 用 10 篇候选手算看透 RRF 丢失断层尖峰（0.0164 vs 0.0325 惨败）而 DBSF 精准翻盘（1.50 vs 1.22） |
| 4 | **多样性重排**：MMR 公式 + “精排后实体折叠”铁律 | ✅ 已吃透 | 看懂 MMR `λ` 与 `near_dup_cosine` 是业务调优旋钮；讨论了近似去重误伤关键差异词的风险及“精排后由高到低扫 + 同分最新期优先”的缓解机制 |
| 5 | **查询变换**：0-LLM `Multi-Query` vs `HyDE` 失效边界 | ✅ 已吃透 | 拆解“1 次批量 Embedding 拿回 3 条独立向量 → Qdrant 独立搜 3 趟 → 带权合并（`1.0 / 0.7`）”与权重上下界。<br/>**🏆 今日实战大胜**：质疑“为什么外层又用 RRF 而不用 DBSF”→ 当场跑 35 题受控消融（`fail_open=0`）→ 实证**直接按 `1.0 / 0.7` 加权累加内层 DBSF 分（不二次套娃）**粗排 MRR **`+7.5%`**、端到端 `R@5 +1.0% / R@15 +3.1% / R@20 +1.4% / NDCG@10 +1.3%`，已正式合入 [`src/rag/retriever.py`](../src/rag/retriever.py)！<br/>**💡 架构洞察**：独立想到“语义矩阵分解”直觉对应 Qdrant 原生 **ColBERT Multi-Vector (`MaxSim`)**，并补充了 **LangGraph `plan_and_route` 规划层语义拆句**，已双双记入 [`TODO.md` 3.6](TODO.md) |

---

### 🔜 第二阶：Qdrant 专属大规模底层理论（0 / 3 —— 明天从这里开始！）

- [ ] **第 6 块（👉 下一站）**：**向量量化（SQ8 / BQ）+ 存算分离（`on_disk`）+ 两阶段 Oversampling & Rescore**（配压测 5 万×1024d 数据与一点高维几何直觉）
- [ ] **第 7 块**：**Filtered HNSW（前置过滤）与多租户物理聚簇（`is_tenant=True`）**（后过滤为何会空集、Qdrant 图遍历如何结合 11 个 Payload 索引）
- [ ] **第 8 块**：**Contextual Retrieval 工程深化**：防稀释预算（≤140 字）与单/多库 `Modifier.IDF` 自适应

---

### ⏳ 第三阶：评测、实验与生产系统思维（0 / 3）

- [ ] **第 9 块**：**位置敏感评测指标**：`MRR`、`NDCG@K` 与 `Recall@20 vs Recall@5` 漏斗定位法
- [ ] **第 10 块**：**严谨的消融实验与延迟/成本工程**：关缓存、`fail_open_cnt`、置信度早退 `Adaptive Rerank`、延迟归因与 gRPC vs HTTP
- [ ] **第 11 块**：**RAG 数据治理、高可用与安全红线**：向量空间不可混写（蓝绿换 Collection）、UUIDv5 幂等/墓碑、三级 Fail-Open 降级、间接提示注入与 `EXTERNAL_TEXT_FENCE`
