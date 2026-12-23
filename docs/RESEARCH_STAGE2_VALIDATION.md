# Research Agent（阶段二）5 题实盘验证、逐题调优与问题归因复盘

- **分支**：`feat/research-agent`
- **实盘验证日期**：2026-12-22（基线 5 题）｜ 2026-12-23（6 项架构与数据底座优化后 5 题复测；实盘库 `runtime/data/trade_pulse.db` 基准快照 `2026-12-21`，复测在隔离只读迁移副本运行，模型 `glm-5.3-flash` / Z.ai OpenAI 兼容网关）
- **关联文档**：[总体演进方案](RESEARCH_AGENT_PLAN.md) ｜ [开发进度记录](RESEARCH_PROGRESS.md) ｜ [LangGraph 全生命周期图谱](RESEARCH_GRAPH_LIFECYCLE.md) ｜ [架构优化方向备忘](RESEARCH_OPTIMIZATION_BACKLOG.md)

> 本文完整记录阶段二 LangGraph 5 节点研究循环图在 5 道跨源实盘基准题（覆盖全部 8 个研究专题 Skill）上的实测过程、逐题巡检修复，以及面向未来换模型的 **「程序设计底座 vs 模型特性/网关协议 vs 领域 SOP 知识库」** 三层问题归因复盘。

---

## 1. 实盘基准题全景与 5 题总表

### 1.1 5 题覆盖矩阵（8/8 研究 Skill 全覆盖）

| 题号 | 实盘研究问题 | 预期 & 实际激活 Skill | 最终轮次 / 状态 | 耗时 | Token（in / out / total） | 关键实测验证点 |
|---|---|---|---|---:|---|---|
| **Q1** | 最近曼德海峡和博斯普鲁斯海峡通行量处于极端低位，结合航贸运价（BDI/BDTI）与乌克兰主权债走势，这是真实断流风险还是遥测噪音？ | `maritime-chokepoints`, `policy-sovereign-risk`（中版 R2 另动态补载 `data-quality-health-audit`） | 终版 R1 `pass` *(中版曾跑通 R2 `pass`)* | **73.2s** | 42,863 / 3,496 / **46,359** | 12 条黑海停火/康斯坦察/白俄走廊新闻锚 + 海峡逐日无断点/长窗对照 + BDTI 冲高回落 -15% + BDI 12-03 `mismatch` 披露 + `[E1..E5]` 溯源 |
| **Q2** | 台湾 11 月出口环比转弱且计算机整机大降，结合韩国 12 月上旬快报与 KCS 明细，东亚半导体与 AI 硬件链是在降温还是结构分化？ | `eastasia-supply-chain`, `eastasia-destination-collapse` | R1 `pass` | **382.5s** *(synth 因网关拒 `medium` 退回 `high` 占 336s；其余 3 节点合计 45s)* | 50,864 / 21,164 / **72,028** | 精准拆出台湾 ADP 整机 11 月环比 `-18.5%`（非美 `-41.5%` vs 对美 `-3.7%`）、IC 环比 `+2.8%` 且同比加速至 `+55.7%`、韩国 12 月日均同比 `+95.4%` vs 11 月 `+95.9%` 工作日日历效应 |
| **Q3** | 结合 USDA WASDE/PSD 全球与除中国外（World−China）库存时钟，以及美国对华和未知目的地（9990）最新周度大豆、玉米签约（ESR）与装船检验（FGIS），当前全球粮食是供需紧平衡还是采购放缓？ | `grain-wasde-chain`, `global-grain-stocks-clock` | **R2 `pass`** | **151.3s** | 88,820 / 8,110 / **96,930** | **教科书级 Critic 拦错**：R1 草稿出现玉米消费修订方向写反、小麦(`107`)误标为玉米两处硬伤，`critic R1` 15.4s 精准检出并打回 R2 补查 17 年序列与 9990 玉米后全修正通过 |
| **Q4** | 近 30 天中国 72 港分区域（环渤海/长三角/珠三角）与分船型（集装箱/干散货/油轮/滚装）挂靠走势如何分化？与 BDI/BDTI 运价和核心枢纽港静态份额是否相互印证？ | `china-ports-structure`, `maritime-chokepoints` | **R2 `pass`** | **178.8s** | 84,700 / 8,796 / **93,496** | R1→R2 补齐海峡三窗（r30/p30/去年同期）SQL 对照腿与 BDI/BDTI 逐日路径；主动识别 `ports_meta` 份额列量纲异常并诚实降级为排序解读 |
| **Q5** | 做一次平台全量数据健康体检：当前 14 个采集数据源是否存在超期告警，最新 `cross_verify` 校验异常（`mismatch`/`needs_review`）集中在哪些模块，近 14 天公告提取（`llm_extract_log`）与 Action Token 消耗是否稳定？ | `data-quality-health-audit` | R1 `pass` | **70.2s** | 42,652 / 3,251 / **45,903** | 精准定位唯一超期源 `freight_daily`（age 5 > 4）、`cross_verify` 分布（freight 15 / korea_flash 4 / vietnam 3）、`llm_extract_log` 个例与 12-08~13 Token 空值断点及 12-16 峰值 |

### 1.2 基准题 1 四版本演进对比（单循环 Baseline vs LangGraph 调优历程）

| 版本 | 引擎 / 状态 | 总耗时 | Token（prompt / completion / total） | Prompt 占比 | 工具数 | 分析深度与核心观测 |
|---|---|---:|---|---:|---:|---|
| 阶段一加固前（12-17） | `loop` / 失败 | 282.0s | 66,935+（超时丢账） | — | 26 | 第 6 步非流式 90s `ReadTimeout` 失败 |
| **阶段一 Baseline（12-17）** | `loop` / 1 轮 OK | **172.4s** | 45,785 / 9,266 / **55,051** | **83.2%** | 12 | 仅查 14 天环比（无法解释极端低位）；中文新闻 0 命中无事件锚；无 `[E#]` 溯源 |
| 阶段二首跑（12-22 调优前） | `graph` / R1 OK（截断自愈 + Critic 3 次失败） | 722.7s | 71,299 / 41,376 / 112,675 | 63.3% | 10 | 查齐 30 天+去年同期+新闻锚，但暴露 `max_terms=6` 截词、`critic 4096` 饿死 3 次与冗余快照拉取 |
| 阶段二中版（深度思考 R2） | `graph` / **2 轮 pass**（截断自愈） | 1549.9s | 125,863 / 92,417 / 218,280 | 57.7% | 15 | 首次跑通 2 轮反思闭环；挖出博斯普鲁斯 11-29/30 毛刺、乌债 `2029D` 报价冻结与 14 条新闻；暴露 `synthesize` 12K 撞墙重跑 |
| **阶段二终版（全调优默认档）** | `graph` / **1 轮 pass**（0 报错 0 截断） | **73.2s** | 42,863 / 3,496 / **46,359** | 92.5% *(极低思考输出)* | **7** | **比单循环 Baseline 快 2.35× 且省 16% Token**；12 条黑海/走廊新闻锚 + 逐日无断点 + 滞后/BDI `mismatch` + `[E1..E5]` 附录 |

> **深度 vs 成本权衡实测结论**：调优后的默认档（节点思考 `low`）把单题耗时压到 **70s–180s**，比单循环 Baseline 更快更省且支持 Q3/Q4 级别的 2 轮 Critic 纠错；遇到重磅深度专题时，可通过 `--reasoning-effort high` 一键切回深挖模式（如中版 Q1 额外挖出单日毛刺与债价冻结细节）。

---

## 2. 逐题巡检流水：每题发现的问题、根因与修复落地

开发坚持 **「跑一题 → 拆完整 Trace → 定位根因 → 修代码/补单测 → 再跑下一题」** 的逐题闭环节奏，5 题累计定位并修复 **12 类真实问题**（均已通过 `make test` **`173 passed, 2 skipped`**）：

### 2.1 Q1 首跑 → 第一次修复

| 发现现象 | Trace 根因 | 修复文件与改动 | 修复效果 |
|---|---|---|---|
| `E3` 传 15 个中英文词查 `news_event` 返回 0 命中，但库内明明有 `Black Sea`/`Ukraine` | [src/mcp/tools.py](../src/mcp/tools.py) `_split_search_terms(max_terms=6)` 静默截断了第 7–15 个关键词 | `max_terms` `6 → 18`，补长词串单测 | 重跑 Q1 时 `E6` 首检即命中 **14 条**黑海/乌克兰新闻 |
| `critic_audit` 连续 3 次 `JSONDecodeError` 失败，空耗 47,421 Token / 198.7s | [src/research/graph.py](../src/research/graph.py) 把 `json_max_tokens` 硬压在 `4096`，思考模型耗尽额度返回空正文；[src/llm/provider.py](../src/llm/provider.py) `call_openai_json` 在 `raw_content=""` 时不做任何调整原样重发 3 次 | `call_openai_json` 空正文重试自动解除 `max_tokens` 并追加精简提示；`critic_audit` 放开至 `eff_max_tokens`、`plan` 升至 `6144` | 重跑 Q1 时 `critic R1/R2` 均 **1 次成功**（87.5s / 69.2s），随后降思考档压至 **5–15s** |
| `synthesize` 撞 `max_tokens=8192` 触发截断重跑 | 思考链 + 3,000 字研报实需 >10K 输出 Token | `DEFAULT_MAX_TOKENS` 升至 `12288`（[agent.py](../src/research/agent.py)、[cli.py](../src/cli.py)），精简 Prompt 思考约束 | 配合下一轮 `synth_max_tokens=24576` 后彻底消除撞墙 |
| `gather` 重复调用 `get_console_snapshot`(16KB) 与 `get_data_catalog`，且把无关的越南/韩国告警灌进海运题 Prompt | `plan` 已预取但未告知 `gather` 免重调且未提炼 `summary.anomalies` 关键分位；`_filter_relevant_verify_flags` 因快照挂 `cross_verify` 表名放行了全量告警；Google News 超长 base64 跳转串占满新闻摘录 | `_extract_console_extremes` 预取分位/同比；区分业务查询与显式审计查询（`_collect_domain_tables_and_audit_flag`）；正则压缩 Google News 跳转串；`GATHER_SYSTEM_PROMPT` 禁无参重调 | 重跑 Q1 彻底消除 2 次冗余元数据调用与无关告警噪音 |

### 2.2 Q1 中版（2 轮反思）→ 第二次修复

| 发现现象 | Trace 根因 | 修复文件与改动 | 修复效果 |
|---|---|---|---|
| `synthesize R1` 与 `R2` 两次撞 `12288` 截断重跑，白耗 422s / 54.8K Token | 无约束思考模式下 `synthesize` 需 ~16K completion tokens | `node_synthesize` 单独设 `synth_max_tokens = max(eff_max_tokens, 24576)` | Q2–Q5 彻底 **0 截断** |
| `E7` 用 9 个中英文宽词查 `archive` 返回 0 命中，硬规则仍强行打回 R2 复查 `E11` | `text_archive` 仅存韩/越海关公告；硬规则未豁免已用 `>=4` 个 OR 宽词的 0 命中检索 | [tools.py](../src/mcp/tools.py) 与 `GATHER_SYSTEM_PROMPT` 标明 `archive` 仅限韩/越公告；`_run_deterministic_critic` 对 `>=4` 宽词 0 命中不再误打回 | 消除无效 R2 文本重试 |
| `gather R1` 仍手写 `SELECT ... FROM cross_verify`，且 R2 把上轮别名 `tk` 当原列名报 `E9` 错；12 条证据撑胖 Prompt | 摘录单条上限 `2800` 偏宽；未提醒勿把 SQL 别名当原列名、勿重查已预取 `cross_verify` | `_format_query_rows_excerpt` 默认上限 `2800 → 2000`；`GATHER_SYSTEM_PROMPT` 补齐两项纪律 | Q3–Q5 均未再重查 `cross_verify` |

### 2.3 Q2 首跑（失败）→ 第三次修复

| 发现现象 | Trace 根因 | 修复文件与改动 | 修复效果 |
|---|---|---|---|
| `gather` 调了 `get_data_catalog(tables=[...], lookup_term="计算机")`，却仍猜错 `sa_mof_item` 被迫手查 `pragma_table_info` | `_build_evidence_item` 对 `get_data_catalog` 按 `[:2200]` 截断，排在前面的 32 表全量清单把排在后面的 `schemas` 与 `dictionary_matches` 全部切掉 | [graph.py](../src/research/graph.py) 显式查 `tables`/`lookup_term` 时优先仅序列化 `schemas`、`dictionary_matches` 与请求表统计（上限 3600） | 重跑 Q2 时 `E5` 秒回精确 Schema，全 `gather` 仅用 **26.7s** |
| 两轮查 `tw_item` 都用 `LIKE '%電腦%'` 只返回 `Total`，无法核验“计算机整机大降” | 生产库 `tw_item` / `tw_item_partner` 的 `item` 列存的是 **英文 MOF 原名**（如 `Automatic Data Processing Machines and Units Thereof`），SOP 未写明 | [eastasia-supply-chain/SKILL.md](../src/research/skills/eastasia-supply-chain/SKILL.md) 与 [eastasia-destination-collapse/SKILL.md](../src/research/skills/eastasia-destination-collapse/SKILL.md) 补齐核心英文品名映射 | 重跑 Q2 首条 SQL (`E1`) 立刻精准算出 ADP `-18.5%`、IC `+2.8%` |
| `synthesize R2` 两次触发 `ReadTimeout: SSE stream exceeded 300s`，直接抛错丢弃 R1 已写好的 5,400 字草稿 | [provider.py](../src/llm/provider.py) `call_openai_tools` SSE 总墙钟仅 300s（而 `call_openai_json` 为 600s）；`node_synthesize` R2 失败无降级逻辑 | `call_openai_tools` 总墙钟对齐至 `600s`（空闲读超时保持 `90s`）；R2 `synthesize` 失败时优雅降级保留 R1 有效草稿并附 `synthesize_fallback` 熔断说明 | 杜绝长流误杀与多轮成果全丢 |
| 全流程动辄 25–33 分钟 | 99.8% 时间耗在 `glm-5.3-flash` 默认无限长思考（30–60 tok/s） | 探针实测网关支持 `reasoning_effort="low"`（单次提速 2.8×、输出省 6.7×），在 `graph.py` 引入节点级默认思考强度（支持 `--reasoning-effort` 显式覆写） | Q2 `plan/gather/critic` 合计从 **507s 骤降至 45s（提速 11×）** |

### 2.4 Q2 重跑 → 第四次修复

| 发现现象 | Trace 根因 | 修复文件与改动 | 修复效果 |
|---|---|---|---|
| Q2 `plan/gather/critic` 共 45s，唯独 `synthesize` 占 336s（88%） | 拆 Trace 发现 Z.ai 对 `reasoning_effort="medium"` 返回 HTTP 400（提示仅支持 `low`/`high`/`max`），`provider.py` 自动剥离后退回默认 `high` 烧了 19K 思考 Token | `_default_node_effort["synthesize"]` 改为网关通用支持的 `low`（需极深推演可传 `--reasoning-effort high`） | Q3 整题 2 轮 **151.3s**、Q4 整题 2 轮 **178.8s**、Q5 **70.2s**、Q1 终版 **73.2s** |
| Q2 首查 `korea_flash.semis_yoy` 与 `korea_kcs_item.exp_usd` 报错 | SOP 未点明 `korea_flash` 无 `semis_yoy` 且 `korea_kcs_item` 金额列为 `usd` | 更新 [eastasia-supply-chain/SKILL.md](../src/research/skills/eastasia-supply-chain/SKILL.md) 列名对照表 | 消除后续东亚题同类 SQL 试错 |

### 2.5 Q3 / Q4 / Q5 巡检 → 收尾修复

- **Q3（粮食库存时钟 × 对华采购链）**：2 轮 151.3s，0 报错 0 截断，Critic 15.4s 成功拦下两处事实硬伤 → **无程序 Bug**。
- **Q4（中国 72 港结构 × 运价）**：2 轮 178.8s，0 报错 0 截断；实盘暴露 `ports_meta` 的 `share_country_maritime_import/export` **本身已是 `0–100` 百分数**（如上海 `10.44` 表示 `10.44%`），模型因未标单位而乘 `100` 得到 `1044`。已更新 [china-ports-structure/SKILL.md](../src/research/skills/china-ports-structure/SKILL.md) 明确禁止乘 100 并注明 `country = 'China'`。
- **Q5（平台全量健康体检）**：1 轮 70.2s；实盘暴露 3 个收尾小瑕疵并立即修补：
  1. [src/mcp/tools.py](../src/mcp/tools.py) `_EXTRA_DATE_COLS` 补 `"llm_extract_log": "checked_at"`（此前 `get_data_catalog` 返回空期号）；
  2. [src/research/graph.py](../src/research/graph.py) `_extract_tables_from_sql` 补齐审计/辅表白名单 `_EXTRA_KNOWN_TABLES`，修复附录中 `E4`（查 `llm_extract_log`）涉及表显示 `-`；
  3. [data-quality-health-audit/SKILL.md](../src/research/skills/data-quality-health-audit/SKILL.md) 注明 `cross_verify` 无 `table_name` 列且 `korea_flash` 单位为百万美元。

---

## 3. 架构级复盘：哪些归模型，哪些归程序设计？

> 模型未来一定会换（DeepSeek / Claude / GPT / Gemini / 新版 GLM），但**程序架构底座与知识库 SOP 是沉淀下来的永久资产**。把今天踩的所有坑按归属拆清如下：

### 3.1 程序设计与工程底座问题（模型无关，修完永久受益）

这类问题**换再强的模型都会踩**，根源完全在我们的代码设计：

1. **工具摘要压缩未按调用意图排序**（`get_data_catalog` 截掉 `schemas` / `dictionary_matches`）。
2. **检索工具隐式上限过紧且静默丢词**（`_split_search_terms` `max_terms=6` 悄悄扔掉后半段关键词）。
3. **上下文隔离的盲区**（顺手调 `get_console_snapshot` 穿通告警过滤、未压缩 300 字符 Google News 跳转 URL、未把预取指标显式交接给 `gather` 导致重复查库）。
4. **硬规则假阳性**（对已充分用 `>=4` 个宽词 OR 检索仍 0 命中的调用强行打回）。
5. **容错与降级链路缺口**（`call_openai_json` 空正文原样死磕重试、两套调用入口 SSE 墙钟上限不对齐、多轮图 R2 失败丢弃 R1 已有成果）。
6. **元数据注册遗漏**（`llm_extract_log` 缺日期列与已知表白名单）。

**核心教训**：0-Token 剧本桩测试能保状态机逻辑正确，但**真实数据体积、真实截断位置、真实列值分布**必须靠实盘 Golden Query 逐题拆 Trace 才能暴露。

### 3.2 模型特性与网关协议问题（随模型变化，程序必须做成“可配 + 自适应”）

这类问题来自当前 `glm-5.3-flash` + Z.ai 网关特性，换模型时表现会变化：

1. **无限长思考占用 `max_tokens`**：思考模型把 `reasoning_content` 计入 `max_tokens`，导致原先按非思考模型设的 `4096`/`8192` 频频返空。程序应对是**留足输出天花板 + 空正文自动提额重试**（对所有推理模型通用，非思考模型也无副作用）。
2. **吞吐速度与多节点串行耗时**：30–60 tok/s 叠加 8–10 次串行调用放大总时长。程序应对是**分离空闲读超时（90s）与总墙钟上限（600s）**，以及允许**按节点配置不同思考强度或不同模型**。
3. **扩展参数枚举差异**：Z.ai 强制开启思考且仅接受 `reasoning_effort ∈ {low, high, max}`，传 `medium` 报 400。程序应对是默认选最通用的 `low` + `provider.py` 遇 HTTP 400 自动剥离扩展参数重试。
4. **思考深度的质量/速度权衡**：`low` 档 70–180s 已全面超越单循环 Baseline 且支持 2 轮 Critic 纠错；`high` 档能挖出更细微的边缘异常但慢 5–10 倍。通过 CLI `--reasoning-effort` 暴露给使用者按场景选择。
5. **偶发事实/方向口误（Q3 消费方向写反、小麦误标玉米；Q1 R2 别名当原列名）**：任何 LLM 都有非零概率犯此类错——这恰恰证明了 **LangGraph 独立 `critic_audit` 循环**的架构不可替代性。

### 3.3 领域知识库 / `SKILL.md` SOP 问题（数据事实显性化，换模型永不贬值）

数据库里的反直觉约定（`tw_item.item` 存英文原名、`ports_meta` 份额列已是 0–100 百分数、`korea_flash` 无 `semis_yoy`、`korea_kcs_item` 用 `usd`、`cross_verify` 无 `table_name`、`text_archive` 仅存韩/越公告）靠换模型无法根治，**写进对应 `SKILL.md` 后对任何模型都是零成本永久收益**。

---

## 4. 未来换模型迁移清单（Model-Swap Checklist）

后续将研究引擎切换到新模型/新网关时，按以下 4 步即可在 5 分钟内完成标定：

1. **5 秒参数探针**：测新网关对 `stream=True`、`response_format={"type":"json_object"}`、`reasoning_effort`（`low`/`medium`/`high`）及思考开关的实际支持情况（防止 400 静默退回重思考）。
2. **标定节点级思考/模型分层**：在 [src/research/graph.py](../src/research/graph.py) 的 `_default_node_effort`（或未来节点级多模型配置）中，保持 `plan`/`critic` 走低延迟轻量档，按新模型吞吐决定 `gather`/`synthesize` 用 `low` 还是 `medium`/`high`。
3. **校核 `max_tokens` 与墙钟阈值**：非思考模型可将 `synth_max_tokens` 收紧回 `8192`；长思考模型保留 `24576` 与 `call_openai_json` 空正文提额自愈。
4. **跑 5 题种子回归（进入阶段三后直接跑 `evals/runner.py`）**：用 Q1–Q5（及后续 15–20 题评测集）对照耗时、Token、Critic 触发率与 Judge 评分确认无退化。

---

## 5. 6 项架构与数据底座优化后 Q1–Q5 实盘复测对照（2026-12-23）

针对上述复盘沉淀的 6 项架构优化（详见 [RESEARCH_OPTIMIZATION_BACKLOG.md](RESEARCH_OPTIMIZATION_BACKLOG.md) 与提交 `52955a5`），于 2026-12-23 在同日数据快照的隔离迁移副本（含 `dim_china_ports`、`dim_esr_codes`、`v_china_ports_daily`、`v_esr_weekly` 与 `ports_daily` 双二级索引；原库 `runtime/data/trade_pulse.db` 保持零改动）上重跑完全相同的 **Q1–Q5**，结果与阶段二基线逐题对照如下。

### 5.1 复测总表（优化前 vs 优化后）

| 题号 | 专题 | 阶段二基线（轮次 / 耗时 / Token） | **6 项优化后（轮次 / 耗时 / Token / 调用）** | 耗时变化 | 核心质量与根因修复实证 |
|---|---|---|---:|---:|---|
| **Q1** | 海峡 × 运价 × 乌债 | R1 `pass` · 73.2s · 46,359 *(漏 11-29/30 毛刺)* | **R1 `pass` · 97.3s · 88,508** *(in 83,814 / out 4,694 / 6 calls)* | +32.9% | **优化 #3 立功**：9K 完整直通保留 `E6` 70 行逐日路径，默认低思考 R1 即检出**博斯普鲁斯 11-29/11-30 遥测毛刺**（此前需 1,549.9s / 218K 深度模式才发现）；0 次冗余目录/快照重调 |
| **Q2** | 东亚半导体 × AI 链 | R1 `pass` · 382.5s · 72,028 *(3 列名错 + 抽丢近2月)* | **R1 `pass` · 100.7s · 55,242** *(in 50,101 / out 5,141 / 5 calls)* | **-73.7%** | **优化 #2 + #3 完胜**：预喂 10 表结构样例，**8/8 SQL 一次性 0 报错**（0 猜列名、0 目录返工）；`E1` 115 行含 `Total/ADP/IC/DRAM` 零抽丢，Token 省 23.3% |
| **Q3** | 粮食时钟 × 对华采购 | R2 `pass` · 151.3s · 96,930 *(R1/Critic 双猜错 701)* | **R2 `pass` · 200.2s · 148,837** *(in 137,934 / out 10,903 / 11 calls)* | +32.3% | **优化 #1 + #2 + #6 立功**：`E2`/`E6` 直查 `v_esr_weekly`，首轮精准识别 **701 = 高粱 (SORGHUM)**（消灭猜玉米/小麦）；7/7 查询 0 报错；R1 Critic 14.5s 精准纠偏 FGIS 峰值（10-22 `165.2` 万吨）并促成 R2 补齐 2025 同期对照 |
| **Q4** | 中国 72 港 × 运价 | R2 `pass` · 178.8s · 93,496 *(划错区/丢港/4.14s/`*100`/假同比)* | **R1 `pass` · 110.2s · 91,317** *(in 85,762 / out 5,555 / 7 calls)* | **-38.4%** | **6 项优化全面通关**：① 精准汇总官方 5 区域 72 港（长三角 29 港 8,352 / 环渤海 22 港 5,075 / 珠三角 8 港 2,311 / 东南 7 港 1,377 / 西南 6 港 1,016），青岛/日照/烟台全归环渤海、0 丢港；② 107 万行港口 SQL 耗时由 **4.14s 压至 0.01s–0.10s（40×–400× 提速）**；③ 静态份额 `10.44%`/`10.56%` 零 `*100` 误算；④ Critic 借助优化 #4 透传 SQL 核验 `-30/-395~-366` 窗口并透明披露 30 天 vs 29 天窗口不对称 |
| **Q5** | 平台全量健康体检 | R1 `pass` · 70.2s · 45,903 *(猜 `table_name` + 抽丢明细)* | **R1 `pass` · 91.5s · 53,071** *(in 48,470 / out 4,601 / 6 calls)* | +30.3% | **优化 #2 + #3 + #5 立功**：6/6 工具 0 报错（零列名猜错）；`get_console_snapshot(14d)` 异参 100% 放行不误杀；22 条 `cross_verify` + 14 天 `console_changelog` 完整直通零抽丢、零截断 |
| **合计** | **5 题全景** | **856.0s**（均 171.2s）· **354,716** Token | **599.9s**（均 120.0s）· **436,975** Token | **-29.9%** | **5/5 全通、0 截断、0 断流**；旧版 6 大类核心数据/口径/超时/漏行顽疾全部清零 |

*(本次复测留档位于已忽略的 `scratch/reports/research-20261223-071629.md` ~ `072713.md` 与 `scratch/llm-traces/llm-research-20261223.md`。)*

### 5.2 6 项优化逐项实盘验效

1. **优化 #1（维度归一化 + `ports_daily` 双二级索引 + 标量子查询模板）**：107 万行 `v_china_ports_daily` 30 天官方 5 区域汇总实测仅 **32.8ms**（Q4 全部 5 条有效港口 SQL 耗时 **0.01s–0.10s**，较旧版 4.14s 提速 40×–400×）；`v_esr_weekly` 彻底消除 `701` 整数码盲猜。
2. **优化 #2（`get_data_catalog` 样例行/码表 + `plan` 0-Token 自动预喂）**：Q2/Q3/Q5 全部达成 **0 次列名猜错**，5 题全程触发 0 次冗余 `get_data_catalog` 或常规 `get_console_snapshot` 调用；Q4 样例行直接暴露 `10.44` 百分数量纲，零 `*100` 翻车。
3. **优化 #3（9,000 字直通上限 + 显式超限轮廓）**：本次 5 题全部正常查询（最大 145 行运价、115 行台湾品目、100 行 ESR/FGIS、70 行海峡逐日）均在 9K 内 100% 完整直通（`ov=0`），直接把 Q1 博斯普鲁斯 11-29/30 毛刺与 Q2/Q5 完整明细无损交到下游。
4. **优化 #4（向 `synthesize` / `critic_audit` 透传紧凑 SQL 原文）**：Q4 `critic R1` 实测直接核验了 SQL 同比窗口表达式与样本范围，并和 `synthesize` 共同透明披露 30 天 vs 29 天窗口差。
5. **优化 #5（全生命周期 0-Token 去重合并）**：0-Token 预喂已从源头避免重复目录/快照调用，同时 Q5 的 `get_console_snapshot(include_changelog_days=14)` 异参正常放行未误杀。
6. **优化 #6（`gather → synthesize` 交接便签）**：5 题全部正常传递 `<gather_handoff_notes>`，终稿严格遵守“具体数值以 `<evidences>` 为准、告警以 `<relevant_verify_flags>` 为准”的信任红线。

### 5.3 复测新观察（记录备查，暂无需过度裁剪）

- **Prompt Token 增长归因（354.7K → 437.0K，+23.2%）**：主要来自 9K 完整直通替代 2K 抽样（Q1 70+145 行、Q3 R1/R2 各 100 行）以及 `maritime-chokepoints` 顺带预喂 `ports_daily` 72 港映射（~3.1KB）。单次仍在 8K–10K 字符健康水位内，以合理上下文成本换取零漏行与高准确率，当前保持不变。
- **可选轻量打磨项（后续顺手可做）**：
  1. `GATHER_SYSTEM_PROMPT` 交接便签可补充“总长 <= 400 字”提示，避免停机步偶尔输出 ~1,200 tok 并撞上 1,500 字截断边界；
  2. `china-ports-structure/SKILL.md` 可将 `exports_roro` 模板别名改为 `exp_roro_tons`，避免下游偶尔误猜成美元单位；
  3. `policy-sovereign-risk/SKILL.md` 可进一步弱化非体检题手查 `cross_verify` 的表述（Q1 `E4` 仍手查了一次全表，所幸下游正确排除了无关模块告警）。
