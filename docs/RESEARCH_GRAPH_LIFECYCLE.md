# Research Agent LangGraph 全生命周期数据流动与设计手册

> 本文档说明研究引擎（LangGraph 有状态循环图 `build_research_graph()`）的完整运行机制、节点级上下文隔离、并发工具容错与状态流转设计。  
> 关联文档：[系统架构全景](ARCHITECTURE.md) ｜ [CodeAgent 设计](CODEAGENT_DESIGN.md) ｜ [Hybrid RAG 实现与消融指南](RAG_LEARNING_AND_IMPLEMENTATION_GUIDE.md) ｜ [Langfuse 可观测部署](LANGFUSE_SETUP_GUIDE.md)

---

## 0. 先看边界：单次研究问答的完整进程生命周期 vs LangGraph 生命周期

LangGraph 状态机是核心推理引擎（下方 **③**），外面还包着 CLI 启动初始化、底层 `provider.py` 流式与 Trace 留档、以及报告落盘收口：

```text
① CLI 启动与准备层  [src/cli.py → cmd_research]
   ├─ 读取配置与脱敏规则 [src/config.py]，绑定 Trace 标签 ("research")
   ├─ 初始化 AtomicToolkit：扫描全部 SKILL.md 建轻量内存索引（此时不加载正文）
   └─ 解析命令行参数（--max-rounds、--max-tool-calls、--save 等）

② 图包装层  [src/research/graph.py → run_research_graph]
   ├─ 调用 build_research_graph() 编译 5 节点 LangGraph 状态机
   ├─ 构造 init_state（question、max_rounds、max_tool_calls、空缓存、空证据池）
   │
   │   ┌────────────────────────────────────────────────────────────────────┐
   │   │ ③ LangGraph 生命周期  graph.invoke(init_state)                      │
   │   │    START → plan_and_route → gather_evidence → synthesize           │
   │   │                                                 ↓                  │
   │   │               ▲── (revise 且未触及双熔断) ── critic_audit          │
   │   │                                                 ↓ (pass 或熔断)    │
   │   │                                              finalize → END        │
   │   │                                                                    │
   │   │    ★ 节点内每次调用大模型，穿插【底层 provider 生命周期】：          │
   │   │      [src/llm/provider.py] SSE 流式保活 → 400/异常重试 →           │
   │   │      全进程 Token 累加 → finally 自动脱敏写入 scratch/llm-traces/   │
   │   └────────────────────────────────────────────────────────────────────┘
   │
   ├─ 打包统一结果 ResearchTurnResult（全字段脱敏 + 总耗时 / Token / 轨迹）
   └─ 若启用 SAVE=1：写入 scratch/reports/research-YYYYMMDD-HHMMSS.md

④ 输出与退出 / REPL 交互  [src/cli.py]
   ├─ stdout 打印最终研报；stderr 打印实时节点进度与汇总指标
   └─ 单问模式直接退出（返回码 0/1）；交互 REPL 模式下，每问一题独立开一次新图
```

*(补充：整个仓库共有 4 套独立生命周期——每日采集编排 LangGraph [`src/orchestrator/graph.py`](../src/orchestrator/graph.py)、断网守门与控制台容器 `verifier`、只读研究图 [`src/research/graph.py`](../src/research/graph.py)、以及只读 MCP 服务端 [`src/mcp/server.py`](../src/mcp/server.py)。本文聚焦研究 Agent 的单次问答全数据流。)*

---

## 1. LangGraph 4 个核心零件速查（全文件真正的框架 API 仅 14 行）

真正属于 LangGraph 框架编排的骨架位于 [`src/research/graph.py#L4240-L4253`](../src/research/graph.py#L4240-L4253)：

```python
g = StateGraph(ResearchState)                                              # 1. 声明共享状态白板
g.add_node("plan_and_route", _wrap_research_node("plan_and_route", node_plan_and_route))  # 2. 注册 5 个节点（零侵入包装可选 Langfuse Span）
g.add_node("gather_evidence", _wrap_research_node("gather_evidence", node_gather_evidence))
g.add_node("synthesize", _wrap_research_node("synthesize", node_synthesize))
g.add_node("critic_audit", _wrap_research_node("critic_audit", node_critic_audit))
g.add_node("finalize", _wrap_research_node("finalize", node_finalize))

g.add_edge(START, "plan_and_route")                                        # 3. 固定边：决定串行顺序
g.add_edge("plan_and_route", "gather_evidence")
g.add_edge("gather_evidence", "synthesize")
g.add_edge("synthesize", "critic_audit")
g.add_conditional_edges("critic_audit", route_after_critic, ["plan_and_route", "finalize"])  # 4. 条件边：成环或收口
g.add_edge("finalize", END)
return g.compile()
```

### 关键设计：`State`（长生命周期白板）与 `messages`（短生命周期局部窗口）彻底分离

| 维度 | 节点外：全局 `State`（[`ResearchState`](../src/research/schema.py#L191-L244)） | 节点内：局部 `messages` |
|---|---|---|
| **存在时间** | 从 `START` 活到 `END`，跨所有节点、所有轮次持久存在 | **只在单个节点函数运行期间存在**，函数 `return` 即刻销毁 |
| **存什么** | 结构化业务字段（`question`、`loaded_skills`、`evidences`、`verify_flags`、`draft_answer`、`critic_feedback`、`usage`），**不存 `messages` 也不存思考链** | 当次发给大模型 `/chat/completions` 的 `[system, user, ...]` 列表；带工具循环的节点内通过 [`build_assistant_tool_message`](../src/llm/provider.py#L53-L75) **同周期自适应保留** `reasoning_content`（非思考模型省略、网关 400/422 自动剥离缓存），出节点即丢弃；4 个节点统一将跨轮不变/只增前缀前置以提升 API Prefill Cache 命中率 |
| **怎么更新** | 节点只 `return` 局部补丁字典；普通字段默认**覆盖**，`Annotated[..., reducer]` 字段按 Reducer **合并** | 每次进节点现从 `State` 挑 2~4 个必需 key 现拼（含工具调用的节点仅在当轮小循环中临时 `append` `assistant`/`tool`，出节点即扔） |

### 本项目核心 Reducer（[`src/research/schema.py#L64-L188`](../src/research/schema.py#L64-L188)）

| 字段定义 | 合并函数 | 跨轮效果 |
|---|---|---|
| `steps` / `node_traces` / `critic_history` | `operator.add` | 列表追加，完整保留各轮轨迹与审校历史 |
| `evidences` | `merge_evidences` | 按 `id`（`E1`/`E2`...）保序去重合并；R2 仅返回 `[E3, E4]` 时自动合成 `[E1, E2, E3, E4]` |
| `loaded_skills` | `merge_skill_cache` | 字典合并 `{**old, **new}`；R2 返回 `{}` 时不会清空 R1 缓存的 `SKILL.md` 正文 |
| `usage` | `merge_usage_totals` | 每个节点只返回**本节点消耗增量** `node_usage`，LangGraph 自动跨节点、跨轮累加总 Token 与 `calls` |

*(其余未标注 `Annotated` 的字段如 `round`、`sub_questions`、`draft_answer`、`critic_verdict`、`critic_feedback` 均走默认**覆盖**语义。)*

---

## 2. 全局数据流总览与 `State` 逐帧演变表

```mermaid
flowchart LR
    S0["START\ninit_state\nround=0, E=[], usage=0"] --> P1["R1: plan_and_route\n局部 msgs: 2条 (无SKILL正文)\n写入: round=1, loaded_skills, verify_flags"]
    P1 --> G1["R1: gather_evidence\n局部 msgs: 2→5条 (含SKILL正文)\n追加: E1(1行), E2(0命中)"]
    G1 --> Y1["R1: synthesize\n局部 msgs: 2条 (无SKILL正文!)\n覆盖: draft_answer (69字, 漏告警)"]
    Y1 --> C1["R1: critic_audit\n硬规则抓2错 + 局部 msgs: 2条\n输出: verdict=revise (3项反馈)"]
    C1 -->|"route_after_critic:\nrevise & R1<2 & used 2<10"| P2["R2: plan_and_route\n局部 msgs: 2条 (带反馈+E1/E2摘要)\n复用Skill缓存, round=2"]
    P2 --> G2["R2: gather_evidence\n局部 msgs: 2→5条 (含SKILL正文)\n追加: E3(1命中), E4(2行)"]
    G2 --> Y2["R2: synthesize\n局部 msgs: 2条 (无SKILL正文!)\n覆盖: draft_answer (219字, 全齐)"]
    Y2 --> C2["R2: critic_audit\n硬规则0错 + 局部 msgs: 2条\n输出: verdict=pass"]
    C2 -->|"route_after_critic:\nverdict == pass"| F["finalize (0 Token)\n无 messages!\n拼装终稿+E1..E4溯源附录"]
    F --> E(["END"])
```

### 真实 `stream_mode="values"` 全局 `State` 逐帧快照

**实跑问题**：`分析韩国 11 月出口与东亚供应链最新态势`（`max_rounds=2, max_tool_calls=10`）

| 阶段（节点执行完成后） | `round` *(覆盖)* | `tool_calls_used` *(覆盖)* | `loaded_skills` *(字典合并)* | `evidences` *(按ID追加)* | `draft_answer` *(覆盖)* | `critic_verdict` *(覆盖)* | `critic_feedback` *(覆盖)* | `usage.total` *(累加)* | `usage.calls` *(累加)* |
|---|---:|---:|---|---|---|---:|---:|---:|---:|
| **0. `START` 初始态** | `0` | `0` | `{}` | `[]` | `""` (0字) | `None` | `0` 条 | `0` | `0` |
| **1. `plan_and_route` (R1)** | **`1`** | `0` | **`{"eastasia-supply-chain": "2895字"}`** | `[]` | `""` | `None` | `0` 条 | **`495`** (+495) | `1` |
| **2. `gather_evidence` (R1)** | `1` | **`2`** | `{"eastasia-supply-chain": ...}` | **`[E1, E2]`** | `""` | `None` | `0` 条 | **`2875`** (+2380) | `3` |
| **3. `synthesize` (R1)** | `1` | `2` | `{"eastasia-supply-chain": ...}` | `[E1, E2]` | **`69字` (漏告警)** | `None` | `0` 条 | **`3715`** (+840) | `4` |
| **4. `critic_audit` (R1)** | `1` | `2` | `{"eastasia-supply-chain": ...}` | `[E1, E2]` | `69字` | **`"revise"`** | **`3` 条** | **`4360`** (+645) | `5` |
| **5. `plan_and_route` (R2)** | **`2`** | `2` | `{"eastasia-supply-chain": ...}` *(返回 `{}` 不清空)* | `[E1, E2]` | `69字` | `"revise"` | `3` 条 | **`4855`** (+495) | `6` |
| **6. `gather_evidence` (R2)** | `2` | **`4`** | `{"eastasia-supply-chain": ...}` | **`[E1, E2, E3, E4]`** | `69字` | `"revise"` | `3` 条 | **`7235`** (+2380) | `8` |
| **7. `synthesize` (R2)** | `2` | `4` | `{"eastasia-supply-chain": ...}` | `[E1, E2, E3, E4]` | **`219字` (完整版)** | `"revise"` | `3` 条 | **`8515`** (+1280) | `9` |
| **8. `critic_audit` (R2)** | `2` | `4` | `{"eastasia-supply-chain": ...}` | `[E1, E2, E3, E4]` | `219字` | **`"pass"`** | **`0` 条** | **`9405`** (+890) | `10` |
| **9. `finalize`** | `2` | `4` | `{"eastasia-supply-chain": ...}` | `[E1, E2, E3, E4]` | `219字` | `"pass"` | `0` 条 | **`9405`** (+0) | `10` |

---

## 3. 逐节点显微镜：每个节点内部的 `messages` 生死与 `return` 补丁

### 第 1 步：`plan_and_route`（R1）— [`graph.py#L1808-L2139`](../src/research/graph.py#L1808-L2139)

1. **0-Token 确定性预取（Python 直查只读库，不调 LLM）**：
   - 扫出全部 9 个研究 Skill 轻量目录（仅名称/描述/标签/表名，**不含正文**）；
   - 调 `get_data_catalog` 拿 `table_freshness`（如 `korea_flash: 2026-11-30`）及各表官方 `age_days`/`max_age_days`/`stale`；
   - 调 `get_console_snapshot` 拿 `verify_flags`（如 `korea_flash/2026-11-drift (needs_review)`）与 `console_extremes`。
2. **节点内局部 `messages`（2 条，于 [`provider.py#L822-L825`](../src/llm/provider.py#L822-L825) 创建）**：
   - `[0] system`：`PLAN_SYSTEM_PROMPT`
   - `[1] user`：XML 分节（静态前置以复用跨轮前缀缓存）：`<question>` + `<max_rounds>2` + `<skill_catalog>`（9 条简介）+ `<table_freshness>` + `<console_extremes>` + `<loaded_skills>[]` + `<round>1` + `<remaining_tool_budget>10`
3. **LLM 输出 JSON（经 `validate_research_plan` 校验；不再要求事后 `rationale`，若为思考模型则由 `provider.py` 从 `reasoning_content`/`reasoning`/`<think>` 自动原样捕获至 `plan_thinking` 与 Langfuse，非思考模型则不保存）**：
   ```json
   {
     "sub_questions": ["查韩国 11 月全月出口与半导体规模", "检索最新相关新闻事件"],
     "selected_skills": ["eastasia-supply-chain"]
   }
   ```
4. **Python 按需去重加载 Skill**：执行 `load_skill("eastasia-supply-chain")` 读出 2,895 字 SOP 正文。
5. **局部 `messages` 销毁** → **`return` 补丁**（16 个 key）：`round=1`、`sub_questions`、`loaded_skills={"eastasia-supply-chain": "..."}`、`table_freshness`、`verify_flags`、`steps`、`usage={total: 495, calls: 1}` 等。

---

### 第 2 步：`gather_evidence`（R1）— [`graph.py#L2143-L3316`](../src/research/graph.py#L2143-L3316)

> 多轮预算预留（[`graph.py#L2163-L2168`](../src/research/graph.py#L2163-L2168)）：因 `round(1) < max_rounds(2)`，自动为 R2 预留 3 个配额，本轮 `<round_tool_budget>7`。

1. **节点内 `step#1` 局部 `messages`（2 条，于 [`graph.py#L2210-L2213`](../src/research/graph.py#L2210-L2213) 创建）**：
   - `[0] system`：`GATHER_SYSTEM_PROMPT`（806 字）
   - `[1] user`（3,500 字，**`has_skill_md = True`**，静态/只增前置）：`<question>` + `<table_freshness>` + `<console_extremes>` + **`<loaded_skills_manual>`（2,895 字 `eastasia-supply-chain` 正文）** + `<table_schemas_and_samples>` + `<round>1` + `<round_tool_budget>7` + `<sub_questions>`
   - **LLM 输出**：并发 2 条 `tool_calls` → `query_db("SELECT period, exp_usd, semis_usd FROM korea_flash WHERE seg='M'")` + `search_texts(query="毫无命中的词", source="news")`
2. **三阶段有界并发执行与单槽故障隔离（[`graph.py#L2659-L3262`](../src/research/graph.py#L2659-L3262)）**：
   - Phase 1（主线程预检锁槽）：做预算裁剪、0-Token 指纹去重与同批重复去重，不提前写死 `E#`；
   - Phase 2（有界线程池并发）：4 个只读工具全并发（每槽捕获未预期异常并脱敏、单槽墙钟超时熔断 `15s` 防止拖垮同批），`run_calc_task` 走独立串行通道与只读工具重叠执行；
   - Phase 3（主线程确定性收口）：按原始槽位序做内容哈希去重、同批失败 0-IO 短路、连续分配 `E1/E2...`、附带 `retryable` 标记并将紧凑卡片回喂 `messages`。
   - 示例产出：`E1`（1 行紧凑管道表）、`E2`（0 命中围栏摘要）。
3. **节点内 `step#2` 局部 `messages`（仅在本函数内部临时增长为 5 条）**：
   - `[0] system`（806 字）
   - `[1] user`（3,500 字，含 `SKILL.md`）
   - `[2] assistant`（带 `tool_calls: [g1, g2]`）
   - `[3] tool (query_db)`：**仅 198 字紧凑卡片**（不回喂 16KB 原始 JSON）
   - `[4] tool (search_texts)`：**仅 180 字围栏摘要**
   - **LLM 输出**：`"第 1 轮已查完韩国快报与新闻检索。"`（无 `tool_calls` → 退出内部小循环！）
4. **这 5 条含 `SKILL.md` 的局部 `messages` 彻底销毁！** → **`return` 补丁**：`tool_calls_used=2`、`evidences=[E1, E2]`（Reducer 追加）、`steps`、`usage={total: 2380, calls: 2}`（累计至 `2875`）。

---

### 第 3 步：`synthesize`（R1）— [`graph.py#L3320-L3645`](../src/research/graph.py#L3320-L3645)

1. **节点内全新局部 `messages`（初始 2 条，`has_skill_md = False`！于 [`graph.py#L3375-L3378`](../src/research/graph.py#L3375-L3378) 创建）**：
   - `[0] system`：`SYNTHESIZE_SYSTEM_PROMPT`
   - `[1] user`（2,251 字，静态/只追加前置）：仅含干净 XML 块：`<question>`、`<stale_alerts>`、`<console_extremes_context>`、`<evidences>`（`E1, E2`）、`<relevant_table_freshness>`、`<table_freshness_status>`、`<relevant_verify_flags>`（已按本轮所查表过滤，仅保留 `korea_flash` 相关告警）、`<sub_questions>`、`<gather_handoff_notes>`、`<round>`
   - **不含 `SKILL.md` 正文，也不持有数据库/文本检索工具**；但当 `evidence_datasets` 非空时可按需调用 **`run_calc_task`（上限 2 次）** 对已有数据集精确补算派生指标（算出的结果自动注册为新 `E#` 并入 `evidences`），无需补算时单步直接产出草稿。
2. **LLM 输出**（本示例故意模拟遗漏告警的首轮草稿）：
   > `首轮草稿：韩国 2026-11 出口 58,000 M USD，半导体 12,500 M USD [E1]（截止 2026-11-30）。`
3. **局部 `messages` 销毁** → **`return` 补丁**：`draft_answer`（覆盖）、`usage={total: 840, calls: 1}`（累计 `3715`）。

---

### 第 4 步：`critic_audit`（R1）+ 条件边路由 — [`graph.py#L3649-L3997`](../src/research/graph.py#L3649-L3997)

1. **第一关：0-Token Python 确定性硬规则（无 `messages`）**：当场检出 2 条缺陷：
   - `文本检索 E2 (source=news, query='毫无命中的词') 返回 0 命中...`
   - `相关数据源存在未披露的 cross_verify 校验告警（korea_flash/2026-11-drift(needs_review)）...`
2. **第二关：LLM Critic 全新局部 `messages`（初始 2 条，按需可调 1 次 `run_calc_task` 独立复算而不新增 `E#`）**：
   - `[0] system`：`CRITIC_SYSTEM_PROMPT`
   - `[1] user`（静态/只追加前置）：`<question>` + `<max_rounds>2` + `<available_tables>` + `<evidences>` + `<loaded_skills>` / `<unloaded_skills>` + `<relevant_verify_flags>` + `<round>1` + `<remaining_tool_budget>8` + `<deterministic_issues>` + `<draft_answer>`
   - **LLM 输出（经 `validate_critic_output` 校验）**：`verdict="revise"`, `feedback=["补充台湾与越南同月出口对照腿以判断东亚整体趋势"]`
3. **一票否决融合 & 局部 `messages` 销毁** → **`return` 补丁**：`critic_verdict="revise"`、`critic_feedback`（合并去重 3 条）、`critic_history=[R1]`、`usage={total: 645, calls: 1}`（累计 `4360`）。
4. **条件边 [`route_after_critic`](../src/research/graph.py#L3987-L3997) 判定**：
   - `ok=True` 且 `verdict=="revise"` 且 `round(1) < max_rounds(2)` 且 `used(2) < budget(10)` → **跳回 `plan_and_route` 进入 R2！**

---

### 第 5~8 步：第 2 轮精准补查闭环（R2）

| 节点 (R2) | 局部 `messages` 相比 R1 的精确变化 | 产出与 `State` 合并结果 |
|---|---|---|
| **5. `plan_and_route` (R2)** | 全新 2 条 `messages`，新增 `<loaded_skills>["eastasia-supply-chain"]`、`<critic_feedback>`(3条)、`<existing_evidences>`(仅 `E1/E2` 一行摘要，**不含表格正文**) | 输出 `selected_skills=[]`（不重复加载）+ 1 条补查子问题；`round` 覆盖成 `2`，`loaded_skills` 经 Reducer 完整保留 R1 缓存 |
| **6. `gather_evidence` (R2)** | `step#1`(2条) → `step#2`(5条)；`<round_tool_budget>8` 放开全部剩余配额；携带 `<critic_feedback>` + `<existing_evidences>` 避免重查 | 查出 `E3`（`search_texts("rice \| 大米")` → 1 命中）和 `E4`（`partner_monthly` TW/VN → 2 行）；`evidences` 经 Reducer 追加为 **`[E1, E2, E3, E4]`**；`tool_calls_used` 覆盖成 `4` |
| **7. `synthesize` (R2)** | 全新 2 条 `messages`（依然**无 `SKILL.md`**），比 R1 多了 `<critic_feedback>`、`<previous_draft>` 及完整的 `E1..E4` | `draft_answer` **覆盖**为 219 字终版（含 `[E1]/[E3]/[E4]`、各表日期、披露 `needs_review` 告警） |
| **8. `critic_audit` (R2)** | 6 条硬规则检出 `[]`（0 缺陷）；LLM Critic 局部 `messages`（2 条，`user` 2,248 字）返回 `verdict="pass"` | `critic_verdict` 覆盖为 `"pass"`，`critic_feedback` 清空为 `[]`，`critic_history` 累加为 `[R1, R2]`；条件边判定 `pass` → **放行进入 `finalize`** |

---

### 第 9 步：`finalize`（0 Token）— [`graph.py#L4001-L4083`](../src/research/graph.py#L4001-L4083)

- **完全不构造 `messages`，不调 LLM（+0 Token）**。
- 读取 `state["draft_answer"]` + `state["evidences"]`（`E1..E4`）：
  - 若此前因 `max_rounds` 或 `max_tool_calls` 触发熔断，自动追加 **「⚠️ 审校熔断与局限性说明」** 列出未补齐的 `critic_feedback`；
  - 确定性拼接 **「### 证据溯源附录」** 表格写入 `state["final_answer"]`（676 字），流程抵达 **`END`**。

---

## 4. 核心工程机制速查（设计取舍备忘）

1. **`verify_flags`（`cross_verify` 告警）从哪来？**
   - 不是模型生成的，而是上游离线守门器 [`verifier.py`](../runtime/skills/tp-verify/verifier.py)（及 `tp-extract`）每日写入 SQLite `cross_verify` 表的数据体检告警（如韩国收支差额/暂确漂移 `needs_review`、台越跨表对账偏差 `mismatch`、BDI 单日跳变 `|>15%|` 或跨源点位分歧）。
   - `plan_and_route` 首轮 0-Token 预取全量告警，到 `synthesize` / `critic_audit` 时经 [`_filter_relevant_verify_flags`](../src/research/graph.py#L938-L972) 按本轮实际所查表过滤并按日期倒序，去噪且不漏报。
2. **混合审校 `critic_audit` 分工（代码底线 vs 模型语义）**：
   - **不用模型（8 条 Python 硬规则，一票否决）**（[`_run_deterministic_critic`](../src/research/graph.py)）：① 空证据/全报错、② 空草稿、③ 0 命中文本检索未换词（同一源换词重试 `>=2` 次、留空宽检或单轮 `>=4` 词宽检后不再误报）、④ 漏引 `[E#]` 或虚构不存在编号（如 `[E99]`）、⑤ 相关 `cross_verify` 告警未披露、⑥ 多表跨源不同截止日期未标日期、⑦ 官方超期阈值防误报（禁止将 `stale=false` 正常表标为 STALE）、⑧ 正文内联 `A → B (±X%)` 涨跌幅算术偏差核验。
   - **用模型（事实锚定的 LLM Critic）**：把草稿与原始 `evidences`（含紧凑 SQL 与 `run_calc_task` 最终校验脚本）、未完成计算摘要 `calc_failures`、相关告警、硬规则检出项，以及轻量**全局能力地图**（`loaded_skills`、`unloaded_skills` 简介与表名、全库 `available_tables` 表名清单，不含 `SKILL.md` 正文）并排递入，按 `CRITIC_SYSTEM_PROMPT` 核查数字忠实度、SQL 逻辑（含漏 `GROUP BY` 与 Top-N 范围对齐）、历史对照腿、逐日断点，并精准鉴别「假缺数（R1 选错 Skill/漏查库内表 → 打回 R2 补载）」与「真·库外缺数（1 轮直接放行）」，最后由 [`validate_critic_output`](../src/research/schema.py) 强制输出可执行 JSON。
3. **数据直通、隔离 CodeAgent 子图与预算预留**：
   - [`_format_query_rows_excerpt_info`](../src/research/graph.py) 将 SQL 结果转为紧凑管道表（9,000 字符内 100% 完整直通；超限时返回显式警示 + 0-Token 数据轮廓/极值定位/前 10 行预览，废除静默抽样）。
   - `gather_evidence`、`synthesize`（≤2 次）与 `critic_audit`（≤1 次）通过薄适配层 [`src/research/code_tasks.py`](../src/research/code_tasks.py) 共享开放 **`run_calc_task`**，调用独立私有子图 [`src/codeagent/`](../src/codeagent/)（`checkpointer=False`，统一经断网科学计算容器 `code-sandbox` 严格 `result` 通道 + 零密钥 worker 子进程执行）。内部试错脚本与报错仅写入私有 trace，绝不污染 `ResearchState`；校验通过时仅新增 1 条 `E#`（`transform` 模式结果自动注册入 `evidence_datasets` 供链式复用），失败不生成 `E#` 并记住防死磕签名与跨节点冷却计数（对外 MCP 仍严守固定 6 工具）。
   - 多轮模式下 `gather_evidence` 自动为后续返工轮预留 `min(4, max(2, budget // 3))` 次工具配额；`search_texts`（[`src/mcp/tools.py`](../src/mcp/tools.py)）内部透明集成 Qdrant Hybrid RAG（支持跨语种语义与稀疏混合检索 + 三级降级回退只读 SQL `LIKE` 多词 `OR` 匹配，同时保留纯英文短语不误拆）。
4. **全生命周期共享安全防线**：
   - 只读门禁（[`query_db.py`](../src/tools/query_db.py) `URI mode=ro` + 写关键字拦截 + 5s 超时）+ 三道防注入围栏（[`fencing.py`](../src/llm/fencing.py) `EXTERNAL_TEXT_FENCE` + `provider.render_sections` XML 闭合标签转义 + 硬规则一票否决）+ 全链路密钥脱敏（[`config.py`](../src/config.py) `redact_secrets`）。
5. **前缀缓存友好布局与全链路可观测**：
   - 4 个 LLM 节点均按「跨轮不变静态前缀 → 只追加数据块（`loaded_skills_manual` / `evidences`）→ 每轮变动参数（`round` / 预算 / `critic_feedback` / `draft_answer`）」排序，使 `R1→R2` 及同轮多步 `s1→sN` 均可最大化复用 API Prefill Cache；
   - 可选接入官方 Langfuse SDK v5（[`src/observability/langfuse.py`](../src/observability/langfuse.py)）：通过 `_wrap_research_node` 零侵入记录每个节点的入场切片与 State Delta、0-Token 预取 Span、并发工具父子归属、Critic Guardrail、`plan_thinking` 与 `input_cached_tokens` 拆分（未配置环境变量时零开销跳过）。
6. **0-Token 剧本桩测试（[`tests/test_research_graph.py`](../tests/test_research_graph.py)）**：
   - 通过 `planner_llm_fn` / `gather_llm_fn` / `synthesize_llm_fn` / `critic_llm_fn` 4 个依赖注入钩子，用脚本化返回值替代模型 HTTP 请求，离线快速验证整套 LangGraph 状态机、Reducer、真实 SQLite 查询、并发容错、前缀稳定性、硬规则、双熔断、自愈与安全围栏；端到端研究质量由 `make eval` V2 客观离线评测与双向盲评持续度量。

---

## 5. 实盘运行时如何自己查看全链路数据流动？

1. **查看每个节点发给真实大模型的完整 `messages`（含思考过程与响应）**：
   运行 `make research Q="..." SAVE=1` 后，打开 `scratch/llm-traces/llm-research-YYYYMMDD.md`，按节点标签即可逐段对照：`research_plan_r1` → `research_gather_r1_s1` → `research_synthesize_r1` → `research_critic_r1` → `research_plan_r2` ...
2. **查看节点耗时、Token 拆分、Critic 审校记录与 `[E#]` 对应 SQL 明细**：
   打开 `scratch/reports/research-YYYYMMDD-HHMMSS.md`。
3. **在 Python 里逐节点监听 `State` 补丁与快照**：
   ```python
   for mode, chunk in graph.stream(init_state, stream_mode=["updates", "values"]):
       # mode == "updates": 刚跑完节点 return 的局部补丁 dict
       # mode == "values":  LangGraph 执行完覆盖/Reducer 后的最新全局 state
       ...
   ```
