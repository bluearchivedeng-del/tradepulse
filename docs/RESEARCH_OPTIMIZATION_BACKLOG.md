# Research Agent 架构优化方向与动机备忘（Q1–Q5 深度复盘沉淀）

- **日期**：2026-12-23
- **分支**：`feat/research-agent`
- **关联文档**：[总体演进方案](RESEARCH_AGENT_PLAN.md) ｜ [开发进度记录](RESEARCH_PROGRESS.md) ｜ [阶段二 5 题实盘验证复盘](RESEARCH_STAGE2_VALIDATION.md) ｜ [LangGraph 全生命周期图谱](RESEARCH_GRAPH_LIFECYCLE.md)

> 本文源于对阶段二实盘基准题 **Q1–Q5** 逐题拆解报告、SQL 原文与完整 Trace（`scratch/llm-traces/llm-research-20261222.md`）后的深度复盘。目标是把**为什么需要这 6 项优化、当时到底踩了什么真坑、准备怎么改、以及哪些边界暂不硬修**用通俗清晰的语言沉淀下来，方便日后阅读、排期与落地。

---

## 总览：6 条优化方向速查表

| # | 优化方向 | 所属层级 | 状态 | 直接对应的 Q1–Q5 实盘翻车案例 | 核心收益 |
|---|---|---|---|---|---|
| **1** | 数据底座归一化与大表二级索引 | `runtime/` 数据层 | **已完成 (2026-12-23 Phase B)** | **Q3**（`701` 无品种名被猜成小麦，实为高粱）；**Q4**（无 `region` 用纬度把青岛划进长三角、按港口名静默丢 4 港、107 万行全表扫 4.14s 险撞 5s 超时） | 从数据根源消灭区域划错、丢港、猜码与超时风险 |
| **2** | MCP 表元数据增强 +「查表先看表结构与前几行」0-Token 预喂 | `src/mcp/` + `src/research/` | **已完成 (2026-12-23 Phase A)** | **Q2**（猜错 3 个列名、用中文查英文品名）；**Q3**（猜错 `701` 码值）；**Q4**（把已是百分数的 `10.44` 乘 100 成 `1044`）；**Q5**（猜 `table_name` 报错） | AI 写第一条 SQL 前就看清列名、值语言、量纲与码表，一步写对 |
| **3** | 废除「2000 字窄上限 + 静默抽样」→ 改为「8K–10K 直通 + 超限轮廓提醒」 | `src/research/graph.py` | **已完成 (2026-12-23 Phase A)** | **Q1**（等距抽样跳过博斯普鲁斯 11-29/30 毛刺日）；**Q2**（抽样切掉 ADP/IC 最近两月，省 700 Token 反亏 10,000 Token 补查）；**Q3 / Q5**（关键行被抽丢） | 95% 正常查询一行不丢；真超限时透明提醒模型自查，绝不暗中丢数据 |
| **4** | 向 `synthesize` 与 `critic_audit` 透传紧凑 `sql` 原文 | `src/research/graph.py` | **已完成 (2026-12-23 Phase A)** | **Q4** 一次性放过 3 个 SQL 逻辑错：`E6` 自己 `*100` 反冤枉库、`E4` 错写 `'+0 year'` 假同比、`E3` 仅查 6 港却写成“全国 72 港” | 下游写稿口径严丝合缝，Critic 真正具备审计 SQL 逻辑的能力 |
| **5** | `ResearchState` 全生命周期外部资料去重合并 | `src/research/schema.py` + `graph.py` | **已完成 (2026-12-23 Phase A)** | **Q1**（多份 `SKILL.md` 重复要求前置工具、跨轮重复新闻）；**Q4**（R1 `E1` 与 R2 `E8` 重复查 `ports_meta` 目录） | 0-Token 代码层硬兜底，下游证据池绝对零重复，不依赖模型听话程度 |
| **6** | `gather_evidence → synthesize` 交接便签（Handoff Notes） | `src/research/graph.py` | **已完成 (2026-12-23 Phase A)** | **Q1**（`gather_r1_s3` 花 11.4s 写出 516 Token 停机总结却被直接丢弃，且下游写稿看不到 `SKILL.md` 口径提醒） | 零额外调用，利用停机检查步把行业口径与查库线索无损交给写稿节点 |

---

## 方向 1：数据底座归一化与大表二级索引

### 为什么需要（实盘翻车案例）
1. **Q4 区域划错**：`ports_meta` 表里没有 `region`（环渤海/长三角/珠三角/东南/西南）字段，72 港官方区域归属只写在 `runtime/config.json` 的 `ports` 中。AI 在 Q4 `E2` 里被迫自己按纬度写 `CASE WHEN`（`lat>=38` 环渤海、`28~38` 长三角、`<25` 珠三角），结果把**青岛（36°）、日照（35.4°）、烟台（37.5°）**这些环渤海干散核心港全划进了「长三角」，把广西钦州、海南港口划进了「珠三角」，区域结论直接失真。
2. **Q4 按港口名过滤静默丢港**：PortWatch 原始 `portname` 带括号或别名（例如广州叫 `Guangzhou (Huangpu)`）。Q4 `E6` 用 `portname IN (...)` 查 10 个核心港，只匹配回来 6 个，**悄无声息丢掉了青岛、天津、广州、唐山**；`E3` 想查 6 大核心港，实际只算了上海、宁波、盐田 3 个港。
3. **Q4 107 万行全表扫描险撞 5 秒超时**：只读排查确认 `ports_daily` 存的是**全球 374 个港口共 1,072,664 行**（中国占 208,944 行），但 [runtime/skills/kernel/db.py](../runtime/skills/kernel/db.py) 中 `ports_daily` 仅有联合主键 `(date, portid)`，没有任何二级索引。AI 在 `E3` 中写成 `WITH b AS (SELECT MAX(date) d FROM ports_daily) ... FROM ports_daily p, b WHERE p.date > date(b.d, '-30 days')`，经 `EXPLAIN QUERY PLAN` 核实触发了 `MATERIALIZE b` + 107 万行全表扫（`SCAN p`），单条 SQL 耗时 **4.14 秒**（距离 `query_db` 5.0 秒超时红线仅差 0.86 秒）。
4. **Q3 整数编码无自解释名称**：[runtime/skills/kernel/db.py](../runtime/skills/kernel/db.py) 中 `esr_weekly` 只存整数 `commodity_code`（`401`/`701`/`801`）和 `country_code`（`5700`/`9990`），无品种名列。Q3 里 R1 把 `701` 猜成玉米、Critic R1 拦住后自己凭记忆错猜成小麦——查 `runtime/config.json` 才确认 `701` 实际是**高粱（SORGHUM）**。

### 根因
底层采集表直接沿用了外部数据源的原始不规范形态（缺区域标签、港口名不统一、纯数字码、大表缺二级索引），把“替脏数据擦屁股”的负担全部压给了 LLM。

### 目标方案
- **维度归一化**：
  - 在 `ports_meta`（经 `_MIGRATIONS` 平滑迁移）补齐官方 `region` 与标准简称 `label`（从 `runtime/config.json` 同步写入），或提供只读视图 `v_china_ports_daily` 直接关联中国 72 港 + 官方 `region` + `label`；
  - 为 `esr_weekly` 补齐品种/国别维度表或只读视图（同步 `runtime/config.json` 中的 `801=SOYBEANS / 401=CORN / 701=SORGHUM`、`5700=China / 9990=Unknown`）。
- **索引与 SQL 模板提速**：
  - 给 `ports_daily` 增加二级索引 `(portid, date)` 与 `(country, date)`；
  - 修订 `china-ports-structure/SKILL.md` 等模板中易诱发 SQLite 全表扫的 `WITH bounds ... FROM ports_daily p, bounds b` 写法，统一改用走主键区间索引的标量子查询 `WHERE date > (SELECT date(MAX(date), '-30 days') FROM ports_daily)`，将 4.14 秒查询压至几十毫秒。
- **边界约束**：严守 `AGENTS.md` 红线（`runtime/` 零第三方依赖、迁移幂等不破坏历史库数据）。

---

## 方向 2：MCP 表元数据增强 +「查表前先看表结构与前几行」0-Token 预喂

### 为什么需要（实盘翻车案例）
1. **Q2 猜错列名 & 中文查英文品名**：`tw_item.item` 存的是英文 MOF 品名（如 `Automatic Data Processing Machines and Units Thereof`），Q2 首跑两轮用 `LIKE '%電腦%'` 全返回空；Q2 重跑开局又猜错 `korea_flash.semis_yoy` 和 `korea_kcs_item.exp_usd` 报错，多绕两步（浪费 ~16.5K Token）。
2. **Q3 码表信息根本无工具可查**：`get_data_catalog` 的词典功能目前仅读取韩/越词典 `krzh_dict.json`，未暴露 `runtime/config.json` 中的 USDA ESR 码表，导致模型与 Critic 双双盲猜 `701`。
3. **Q4 看完表结构仍把份额乘 100**：Q4 连续调了两次 `get_data_catalog(tables=["ports_meta"])`，但只返回了 `share_country_maritime_export: REAL`，**没有样例行**。AI 误以为存的是 `0~1` 小数，把库内本已是百分数的 `10.44` 乘成 `1044.0`，反过来怀疑数据库量纲出错。
4. **Q5 猜错列名**：`E3` 猜 `cross_verify.table_name` 与 `delta_pct` 报错。

### 根因
1. [src/mcp/tools.py](../src/mcp/tools.py) 的 `get_data_catalog(tables=[...])` 只返 `PRAGMA table_info`（列名+类型），不返样例行，也不返 `config.json` 里的码表映射；
2. `plan_and_route` 选完 Skill 后只预取了无参 `get_data_catalog()`（只有最新日期，没有目标表结构），导致 `gather` 开局盲写 SQL。

### 目标方案（不增加 MCP 6 工具总数）
1. **增强 `get_data_catalog(tables=[...])` 返回内容**：对每张请求表，除 `schemas` 外同步返回：
   - **`sample_rows`**：最新 2–3 条真实样例行（单格长文本截断至 ~80 字符，且经 `EXTERNAL_TEXT_FENCE` 围栏消毒防注入）；
   - **`code_maps`**：实时从 `runtime/config.json` 读取该表关联的编码字典（如 `esr_weekly` 的 `exportsales` 品种/国别码、`ports_daily`/`ports_meta` 的 `ports` 中国 72 港 `[id, name, label, region]`）。
2. **落地「查表前先看一眼表结构与前几行」黄金规则（0-Token 预喂 + 按需兜底）**：
   - `plan_and_route` 选定 1–2 个 Skill 后，直接按 Skill 头部声明的 `tables` 清单，在后台纯 Python（几毫秒、0 额外 LLM 调用）预取上述 `schemas + sample_rows + code_maps`，直接喂入 `gather` 初始上下文；
   - 若 `gather` 临时决定查询清单之外的新表，再调用增强版 `get_data_catalog(tables=["新表"])` 看清后再写 SQL。
3. **投入产出比**：每张表紧凑元信息 + 2 行样例仅约 150–250 Token（3–5 张表合计 < 1,000 Token），却能省掉猜错一次 SQL 返工动辄 8,000–15,000 Token 的开销，且减少对人工维护 `SKILL.md` 细节背书的依赖。

---

## 方向 3：废除「2000 字窄上限 + 静默等距抽样」→ 改为「8K–10K 高阈值直通 + 超限轮廓提醒」

### 为什么需要（实盘翻车案例）
1. **Q2 省小钱亏大钱**：Q2 重跑 `E1` 查台湾 4 个英文品名 × 14 个月 = 56 行，完整文本仅 ~4,500 字符（约 1,400 Token）。因为当前 `_format_query_rows_excerpt` 硬压在 `2000` 字符并按全局“保头 1/3 + 中段等距 + 保尾 1/3”抽样成 22 行，**把夹在中间最关键的 ADP 整机与 IC 最近两个月（2026-10 / 2026-11）全切丢了**。表面省了 ~700 Token，实际逼得模型多跑了一整步 `s4 (E8)` 补查，**倒亏 10,000 Token**！
2. **Q1 终版静默漏掉核心异常日**：Q1 终版 `E1` 拉回 100 行，被 2000 字符上限等距抽成 37 行，刚好跳过博斯普鲁斯 11-29（`tot=1`）/ 11-30（`tot=6`）两天孤立遥测毛刺，导致终版报告得出“博斯普鲁斯 36–71 艘/日无异常波动”的片面结论。
3. **Q3 / Q5 同样受损**：Q3 `E3(60行)`、`E5(50行)` 被抽样后诱发 R2 补查 `E7`/`E8`；Q5 `E4(23行)` 抽成 14 行、`E6(22行)` 抽成 12 行。

### 根因
- 2000 字符对现代 128K+ 上下文模型过于苛刻，常规 30–100 行表全都在 4,000–7,000 字符内；
- **静默等距抽样在严肃数据分析场景是有害的**：它既对异常极值不敏感、对多分组排序不友好，还会让下游模型误以为自己看到了完整数据。

### 目标方案（对齐主流 SQL/数据 Agent 最佳实践）
1. **为什么不彻底取消上限**：上限是防爆保险丝——防止模型手滑写 `SELECT *` 或笛卡尔积瞬间灌进几十万字符、打爆成本并引发长上下文“中间迷失（Lost in the Middle）”。
2. **大幅放宽单条直通上限至 `8,000–10,000` 字符**（约 2.5K–3K Token，配合 `query_db` 默认 `limit=100` 行，衔接工具层 `16,000` 字符总防爆阀）：95% 的正常查询（包括 Q1 的 100 行、Q2 的 56 行、Q3/Q5 全部表）**100% 完整直通，一行不丢**。
3. **真超限时彻底废除静默抽样，改为「显式超限提示 + 数据轮廓（Profile）」**：
   - 不偷偷丢行，而是返回：**总行数 + 日期起止 + 数值列 `min/max`（带对应行）+ 前 10 行预览**，并明确提示模型：*“本次查询结果超出单条 10,000 字符上限未完整展示，请先确认是否漏写筛选条件（如时间窗口/国家过滤），或改用 SQL 聚合 / 分段重查。”*
   - 模型确认取错了 → 写精准 SQL 重查；确认没取错确实都要 → 分段拉取，信息 100% 透明。

---

## 方向 4：向 `synthesize` 与 `critic_audit` 透传紧凑 `sql` 原文

### 为什么需要（实盘翻车案例）
在 [src/research/graph.py](../src/research/graph.py) 的 `_structured_evidences_for_llm` 中，当前只把 `id / tool / tables / as_of_date / row_count / summary / rows_excerpt` 传给写稿和审校节点，**剥离了 `query`（SQL 原文）**。在 Q4 实盘中，这一盲区一次性让 **3 个严重 SQL 逻辑错**畅通无阻地通过了写稿和审校：
1. **`E6` 自己 `* 100` 反冤枉数据库**：`gather` 在 SQL 里手写了 `share_country_maritime_import * 100` 把 `10.44` 乘成 `1044`，下游看不到 SQL，以为数据库单位坏了，在报告里大书“量纲异常”并让 R2 白查了一遍 `E8` 目录。
2. **`E4` 把去年同期写成 `'+0 year'`（假同比）**：`gather` 手滑把 `'-1 year'` 写成了 `'+0 year'`（拿今年最近 31 天跟今年最近 30 天比），算出 BDI/BDTI/BCI/BCTI 全部“同比持平（+0.4%/+0.5%）”。下游只看到结果列名写着 `last_year`，信以为真写进了报告核心结论。
3. **`E3` 只查了 6 个港口却写成“全国 72 港”**：`gather` 的 SQL 里写了 `WHERE portname IN ('Shanghai', ... 共6港)`，下游看不到 `WHERE` 条件，直接将其当成“全国 72 港 15 天短窗环比”写入结论。

### 根因
把“结果表”与“产生结果的 SQL 口径”割裂了——再强的审校官只看输出数字、不看计算公式和过滤条件，也不可能发现 `'+0 year'`、`* 100` 或样本范围缩水。

### 目标方案
- 在 `_structured_evidences_for_llm` 中为 `query_db` 证据保留压成紧凑单行的 **`sql` 字段**（6 条 SQL 合计仅约 400–600 Token，成本极低）；
- 在 `SYNTHESIZE_SYSTEM_PROMPT` 强调按 `sql` 真实过滤条件准确表述样本范围（如“6 大核心港”而非“全国”）；
- 在 `CRITIC_SYSTEM_PROMPT` 增加一条显式审计项：**核对 `sql` 的时间偏移、单位乘除与 `WHERE` 范围是否与草稿口径一致**。

---

## 方向 5：`ResearchState` 全生命周期外部资料去重合并

### 为什么需要（实盘翻车案例）
1. **多份 `SKILL.md` 重复要求调用同一前置工具**：为了兼容无预取层的单循环模式（`--engine loop`），多份专题 Skill（如 `maritime-chokepoints` 与 `policy-sovereign-risk`）都在步骤里写着“先调 `get_console_snapshot` / `get_data_catalog` / 查 `cross_verify`”。虽然目前靠 `GATHER_SYSTEM_PROMPT` 软指令压制住了，但**纯 Prompt 约束在换模型时并不可靠**。
2. **`evidences` 目前是“只追加、不去重”的流水账**：
   - Q4 中 R1 已调 `E1 get_data_catalog(tables=[..., "ports_meta"])`，R2 又重复调了一遍 `E8 get_data_catalog(tables=["ports_meta"])`；
   - 跨轮换词检索新闻时，重叠命中的多条相同新闻会在证据池里存两份，反复喂给下游 `synthesize` 和 `critic`；
   - Q3 中 `E2` 忘加过滤条件拉了 100 行阿根廷旧年份废数据，正文一次没引用，却一直在证据池里被 R1/R2 反复读了 4 遍。

### 根因
LangGraph 的 `ResearchState` 已经把 `loaded_skills`、`table_freshness` 做成了全生命周期单份状态，但对 `gather` 查回来的外部资料（证据池）还没有做统一的状态归一化与 0-Token 去重。

### 目标方案（全程纯 Python，0 LLM 调用）
把 `ResearchState` 升级为**全生命周期外部资料仓库**，形成「Prompt 源头提醒 + 代码层 0-Token 硬去重」双保险：
1. **调用前指纹拦截（防同参重调）**：
   - 在 `State` 中维护 `(tool_name, 规范化参数) -> ref_id` 索引（`plan` 预取的无参目录/快照提前登记）；
   - 命中重复调用时**不真的重跑工具、不扣工具预算、不新增重复 `E#` 入证据池**，仅按 OpenAI Tool-Calling 协议给该 `tool_call_id` 返回 ~40 字短指针（如 `{"deduplicated": true, "ref": "E1", "note": "该结果已在上下文中，直接复用"}`）；
   - **不同参数绝不误杀**：例如同工具一个查同比、一个查环比，或 `get_data_catalog` 查不同表/词典，规范化参数不同，100% 正常放行。
2. **返回后按内容去重合并（防换 SQL 写法查出同一份资料）**：
   - 新闻/公告按 `(published, title)` 主键去重合并，只保留新增条目；
   - 数据库查询若返回的结果行内容与历史某条 `E#` 完全一致（即使 SQL 别名或日期边界写法略有不同），纯 Python 直接去重并映射到原 `E#` 编号，不污染下游证据池。

---

## 方向 6：`gather_evidence → synthesize` 交接便签（Handoff Notes，做法 B）

### 为什么需要（实盘翻车案例）
- 按 Tool-Calling 循环机制，模型调完最后一条工具后，**必须**把新结果再喂给模型看一眼，由模型确认数据无报错、无遗漏后发出“不再调工具（`tool_calls=[]`）”的停止信号（这是合理且必需的判断）。
- 但在 Q1 终版 Trace 中，`gather_r1_s3` 做出停止判断的同时，花了 **11.4 秒**、输出了 **516 Token** 的查证总结——而 [src/research/graph.py](../src/research/graph.py) 的 `node_gather_evidence` 目前**直接丢弃了这段正文**，没有传给下游。
- 更关键的是：为了节省 Prompt，我们做了节点上下文隔离——**全链路中只有 `gather_evidence` 读过 `SKILL.md` 领域 SOP，下游写研报的 `synthesize` 不读 `SKILL.md`**。把 `gather` 停机时已经花钱算出来的上下文直接扔掉，等于人为切断了「行业口径/单位陷阱 + 查库踩坑线索」的交接。

### 目标方案（零额外 LLM 调用）
采用主流多 Agent 架构中的 **交接便签（Handoff Notes）** 模式：
1. **规范停机输出格式**：在 `GATHER_SYSTEM_PROMPT` 收口指令中，要求 `gather` 确认查证完毕、停止调工具时，输出精炼的 **4–6 条交接便签**（而非长篇研报草稿），只包含：
   - 各子问题对应的 `[E#]` 证据索引；
   - 来自 `SKILL.md` 的关键单位、口径与天然滞后提醒；
   - 查证中遇到的缺失、0 命中或需要下游留意的异常线索。
2. **写入 `ResearchState` 并划清信任红线**：
   - 将便签存入 `state["gather_notes"]`，以 `<gather_handoff_notes>` 传给 `synthesize`；
   - 在 `SYNTHESIZE_SYSTEM_PROMPT` 明确硬约束：**交接便签仅作口径与线索参考，所有具体数值必须以 `<evidences>` 原始数据为准、所有校验告警必须以 `<relevant_verify_flags>` 为准（`gather` 未见告警明细），严禁盲抄便签数字**；并由下游 `critic_audit` 对着 `<evidences>` 兜底核验。

---

## 附：明确划出范围的“模型能力/速度权衡项”（暂不靠代码硬修）

复盘中以下现象属于默认 `low` 轻思考档下模型自身的细心度边界，与程序设计无关，**暂不在代码层做过度特化补丁**（重磅场景可通过 `--reasoning-effort high` 或未来换更强模型解决）：
- Q1 终版把曼德海峡 `28.1 vs 26.6` 绝对差值 `+1.5` 艘粗心写成“环比 `+1.5%`”（实为 `+5.6%`），且轻思考 Critic 未揪出；
- Q1 终版写 `E1` SQL 时定义了 `bounds` 却忘加 `AND c.date > date(b.max_d, '-30 days')`；
- Q2 重跑 `E1` 查台湾 4 个科技子品类时漏加了 `item='Total'`；
- Q5 `E5` 模型自己写的 `substr(token_usage, 1, 80)` 截断了 JSON 尾部少数字符。

---

## 建议落地批次（2026-12-23 已全部完成代码落地与 0-Token 回归）

1. **第一批（Phase A，纯 `src/` 层升级 — ✅ 已完成，177 passed, 2 skipped）**：
   - **方向 2**（`get_data_catalog` 补样例行与 `config.json` 码表 + `plan` 0-Token 自动预喂）
   - **方向 3**（单条直通上限提至 `9,000` 字符 + 超限显式轮廓提醒，废除静默抽样）
   - **方向 4**（`_structured_evidences_for_llm` 透传紧凑单行 `sql` 原文）
   - **方向 5**（`ResearchState` 全生命周期 0-Token 去重合并）
   - **方向 6**（`gather_notes` 交接便签传给 `synthesize`）
   - *后续建议*：可用 Q1–Q5 实盘复测对照耗时、Token 与 SQL/结论准确率。
2. **第二批（Phase B，`runtime/` 数据底座治理 + SOP 模板 — ✅ 已完成，181 passed, 2 skipped）**：
   - **方向 1**（`dim_china_ports` / `dim_esr_codes` 幂等同步 + 只读视图 `v_china_ports_daily` / `v_esr_weekly` + `ports_daily` 双二级索引 + `SKILL.md` 标量子查询模板修订；未改写本地生产库，下次采集或运行 `db.ensure_schema` 时自动幂等生效）。
