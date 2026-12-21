# TradePulse · 台股月营收备注 LLM 标注规范（`tw_remark_labels`）

> 2026-12-18 随 tw kit 并入 tradepulse（见 `TW_MERGE_20261218.md`）：渲染端为
> `runtime/skills/tp-console/sections/eastasia/twrevenue.py`（§八.2 折叠块），
> 电子细分权威源为 `runtime/skills/tp-console/company_segment_map.json`，本规范继续作为月度增量标注的口径依据。

本规范用于将**全市场 36 个台股行业**的月营收备注一次性结构化标注，同时服务于台湾板块折叠补充（并入位 §八.2）的两个区块：
- **区块 ①**：涨价 / 缺料 / 紧缺信号（全行业，按近 24 期滚动频次区分电子与非电子持续标的）
- **区块 ②**：当月中国大陆相关备注（全行业，精确识别大陆实体与正/中/负倾向）

历史 24 期回填（vibe-coding agent）与后续月度增量（双容器 `twse_remarks` 自动化管线，`runtime/skills/tp-extract/twse_labels.py`）**共用同一张 SQLite 表、同一套 JSON Schema 与同一段提示词**；渲染端保持纯 Python 标准库、零 JS、离线读取，不调用任何外部 API。

---

## 一、实测语料规模（`2024-12` 至 `2026-11`，24 期）

| 指标 | 数值 | 说明 |
| :--- | ---: | :--- |
| 面板总行数 | 47,618 | 全市场 36 行业 × 24 期 |
| 有效非空备注 | 11,764 | `has_remark=1` 且排除空值/`-`/`無`/`不適用`/`N/A`（占比 24.7%） |
| └ 电子 7 大行业（剔除 3 家电信商） | 5,301 | 45.1% |
| └ 非电子行业（含 3 家电信商） | 6,463 | 54.9% |
| 单月平均 / 最小 / 最大 | 490.2 / 341 / 656 | 电子均值 220.9，非电子均值 269.3 |
| 最新单月 `2026-11` | 648 | 电子 324 + 非电子 324 |
| 全局唯一 `remark_hash` 文本 | **5,461** | **去重节省 53.6%**（总字符 308,898 → 170,038） |
| 按 `(code, remark_hash)` 唯一 | **5,569** | 保留公司上下文，去重节省 52.7% |

> **建议去重策略**：按 **`(code, remark_hash)`** 做缓存主键（同一家公司连续数月复制相同模板备注只需标注 1 次，后续月份直接复用标签回写当月行），既避免跨公司语境丢失，又把 24 期回填总量压到 **5,569 条短句**。

---

## 二、SQLite 表结构（`tw_remark_labels`，实际落库为准）

> **演进说明**：本节最初设计为「按月宽表」（`PRIMARY KEY (year_month, code)`，每月写一行标签）；实际回填时
> 落地为**去重缓存表**——按 `(code, remark_hash)` 唯一，一条标签服务该公司所有出现同一备注模板的月份
> （`months_count` 记录覆盖月数）。渲染端 `twrevenue.py` 即按 `(code, remark_hash)` JOIN，与下表一致。

```sql
CREATE TABLE tw_remark_labels (
    id               TEXT NOT NULL,     -- 回传主键，格式 f"{code}_{remark_hash}"
    code             TEXT NOT NULL,     -- 4-6 位台股代码
    name             TEXT,              -- 公司名（缓存复用时的语境）
    industry         TEXT,              -- 官方 36 行业名
    is_elec          INTEGER NOT NULL,  -- 1=7大电子行业(不含2412/3045/4904), 0=其他
    remark_hash      TEXT NOT NULL,     -- SHA-1(TRIM(remark))[:16] 小写十六进制
    months_count     INTEGER NOT NULL,  -- 该 (code, remark_hash) 在标注窗口内覆盖的月份数
    sample_ym        TEXT NOT NULL,     -- 最近一次出现的月份 YYYY-MM
    remark           TEXT NOT NULL,     -- 备注原文（随标签缓存，便于人工复核）
    is_noise         INTEGER NOT NULL,  -- 1=并表/建案交屋/授权里程碑/会计重分类等非经营噪音
    price_type       TEXT NOT NULL,     -- supply_tight | cost_pass | mix_shift | hurt | none
    segment          TEXT NOT NULL,     -- 已弃用：渲染层不读取（电子走静态映射表，非电子用官方行业名），增量标注统一填 ""
    china_related    INTEGER NOT NULL,  -- 1=实质涉及中国大陆市场/工厂/客户/政策/假期
    china_sentiment  TEXT NOT NULL,     -- pos | neu | neg | none
    reason_summary   TEXT NOT NULL,     -- 1句简洁中文摘要或关键原文短语(<=40字)
    needs_review     INTEGER NOT NULL,  -- 1=语意含糊/矛盾/跨期高基期难以确定, 0=明确
    model_id         TEXT NOT NULL,     -- 标注模型标识（本次回填为 local-agent）
    labeled_at       TEXT NOT NULL      -- UTC ISO 时间戳
);
CREATE UNIQUE INDEX idx_rl_pk ON tw_remark_labels(code, remark_hash);
```

枚举约束（`price_type` / `china_sentiment` 等）由落库脚本的 Schema 校验保证，未建 CHECK 约束；
`segment` 字段虽保留在表内，渲染层已完全不读取（见文末弃用说明）。

### 字段语义边界

- **`price_type`**（仅针对**公司自身**营收变动的原因判断）：
  - `supply_tight`：供不应求、产能满载、缺货/缺料/急单拉货、下游客户预期涨价提前备货，或需求驱动主动调价/报价上涨。
  - `cost_pass`：受上游原料（铜/镍/原油/锡/化工等）或运价上涨推动，成本传导型提高售价。
  - `mix_shift`：因产品组合优化、高单价新产品/高阶规格出货占比提升带来的均价上升（非同品提价）。
  - `hurt`：因上游涨价、缺料或终端涨价导致自身成本承压、订单递延或客户拉货放缓/营收下滑。
  - `none`：与涨价/缺料/供需紧缺无关，或仅为「去年同期有较高单价」之类高基期说明。
- **`segment`**：**已弃用**（保留列名兼容历史库，增量标注统一填 `""`；落库校验容忍旧客户端省略或置空，最终写库强制为 `""`）。电子行业细分由静态映射表 `runtime/skills/tp-console/company_segment_map.json` 覆盖，非电子行业直接使用官方 `industry` 名称。
- **`china_related` & `china_sentiment`**：
  - 仅在备注实质提及中国大陆需求、市场、客户、工厂/子公司、关税/政策、黄金周/双十一等事件时标 `1`（单纯列出「上海/深圳」等例行合并子公司清单且未表述经营变化时可标 `0` 或 `neu`）。
  - 当 `china_related=0` 时，`china_sentiment` 必须为 `'none'`。
  - 当 `china_related=1` 时：`pos`（大陆拉货/需求回温/增长/放量）、`neg`（大陆疲软/停工/关厂/下滑/递延）、`neu`（中性陈述或正负抵消）。

---

## 三、批量输出 JSON Schema（严格校验）

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "TwRemarkLabelBatch",
  "type": "array",
  "items": {
    "type": "object",
    "additionalProperties": false,
    "required": [
      "id",
      "is_noise",
      "price_type",
      "segment",
      "china_related",
      "china_sentiment",
      "reason_summary",
      "needs_review"
    ],
    "properties": {
      "id": { "type": "string", "description": "原样回传输入记录的唯一 id（如 code_remark_hash）" },
      "is_noise": { "type": "integer", "enum": [0, 1] },
      "price_type": {
        "type": "string",
        "enum": ["supply_tight", "cost_pass", "mix_shift", "hurt", "none"]
      },
      "segment": { "type": "string", "maxLength": 12 },
      "china_related": { "type": "integer", "enum": [0, 1] },
      "china_sentiment": {
        "type": "string",
        "enum": ["pos", "neu", "neg", "none"]
      },
      "reason_summary": { "type": "string", "maxLength": 60 },
      "needs_review": { "type": "integer", "enum": [0, 1] }
    }
  }
}
```

校验不变量（落库脚本强制断言）：
1. 返回数组长度等于输入批次，且 `id` 一一对应。
2. `china_related == 0` 时，强制 `china_sentiment == "none"`；`china_related == 1` 时，`china_sentiment != "none"`。
3. `is_noise == 1` 时，渲染端自动排除，不进入区块 ① 与区块 ②。

---

## 四、可复用提示词模板（Vibe-Coding 回填 & API 增量通用）

```text
你是台股月营收备注结构化标注员。请逐条阅读输入 JSON 数组中的公司月营收备注（含公司代码、名称、官方行业与原文），仅基于原文事实输出严格符合 JSON Schema 的数组，不要输出任何额外解释、Markdown 代码块或推断。

判定规则：
1. is_noise：建案交屋、完工入账、营建工程进度、新药授权金/里程碑、并购/新增合并子公司、处分股权、会计重分类等非主业经营性波动标 1，其余标 0。
2. price_type（仅判断对“本公司”营收的影响方向，严格五选一）：
   - supply_tight：供不应求、产能满载、缺货/缺料、急单拉货、客户预期涨价提前备货，或需求驱动的售价/报价上涨。
   - cost_pass：因铜/镍/原油/锡/化工/运价等原料或成本上涨而传导调涨售价。
   - mix_shift：产品组合优化或高单价/高阶产品出货比重提高（并非同品涨价）。
   - hurt：受上游涨价/缺料或终端涨价影响，导致本公司订单递延、客户拉货放缓或营收下滑。
   - none：与涨价/紧缺无关，或仅提及“去年同期有较高单价”之类高基期对比。
3. segment：已弃用（电子行业由静态映射表覆盖、非电子使用官方行业名），统一填 ""。
4. china_related & china_sentiment：
   - 原文实质提及中国大陆市场、需求、客户、工厂、政策或假期（如双十一/十一长假/以旧换新）标 china_related=1，否则标 0。
   - china_related=0 时 china_sentiment 必为 "none"；china_related=1 时按原文倾向选 "pos" / "neu" / "neg"。
5. reason_summary：用 1 句简短简体中文概括核心原因（不超过 40 字），不添加原文没有的推测。
6. needs_review：语意极简含糊（如仅写“受市場供需影響”无方向）、正负并存难判断时标 1，否则标 0。

每条输出必须原样回传输入 id。
严格输出如下顶层 JSON 对象（适配 `response_format={"type": "json_object"}`，落库校验器同时兼容裸 JSON 数组）：
{"items": [{"id": "<输入id>", "is_noise": 0, "price_type": "none", "segment": "", "china_related": 0, "china_sentiment": "none", "reason_summary": "<简短中文摘要>", "needs_review": 0}]}
```

**输入批次示例（`twse_label.batch_size` 默认每批 30 条，配合 `max_tokens=8192` 避免输出截断）：**
```json
[
  {
    "id": "5289_a1b2c3d4e5f60718",
    "code": "5289",
    "name": "宜鼎",
    "industry": "電腦及週邊設備業",
    "remark": "本月營收及本年累計營收較去年同期增加係因出貨量增加及銷售單價上漲所致"
  }
]
```

---

## 五、回填与增量执行流

1. **历史 24 期回填（vibe-coding agent，已完成 2026-12-17，model_id=local-agent）**：
   - 从 `tw_revenue_monthly` 读取 `2024-12`–`2026-11` 所有有效非空备注，按 `(code, remark_hash)` 去重导出待标清单（共 **5,569 条**）。
   - 每批 50 条调用上述提示词 → JSON Schema 校验（失败最多重试 2 次）→ 保存中间 JSONL 缓存。
   - 将标签连同公司语境（name/industry/原文）与覆盖统计（`months_count`/`sample_ym`）原子写入去重缓存表
     `tw_remark_labels`（`INSERT OR REPLACE`，唯一键 `(code, remark_hash)`）。
2. **月度增量更新（已接入双容器 LangGraph 自动化管线：`twse_remarks`）**：
   - 每月 11 日起 `tp.twse` 采集新月份并回刷近 3 期后，编排器自动在 `twse` 通道内即时触发两阶段物理隔离标注（`runtime/skills/tp-extract/twse_labels.py` + `skill-runner` `/extract/prepare` & `/extract/commit` + `orchestrator` `src/llm/provider.py`）；若采集被跳过但近 6 期仍有未标注新备注，`menu.py` 会自动挂出 `extract_only: ["twse_remarks"]` 补跑。
   - 仅查询近 `twse_label.window_months`（默认 6）期中 `(code, remark_hash)` **不在 `tw_remark_labels` 历史缓存中**的新备注（预计每月仅 ~150–300 条新唯一文本，按每批 `batch_size=30` 条 + `max_tokens=8192` 走 `<twse_remarks>` 围栏调用统一 LLM）。
   - 已命中的旧模板**无需任何写库**——渲染端按 `(code, remark_hash)` 直接命中历史标签；仅新备注经 Schema 与跨字段不变式硬守门后原子入库（`segment=""`，`is_elec` 与 `months_count`/`sample_ym` 由沙箱回查库内原文确定性计算）。
   - **增量只读分析（MCP / Research Skill）**：新增研究方法论 Skill `src/research/skills/twse-revenue-signals/SKILL.md`，并在固定 6 个只读原子 MCP 工具中扩展 `get_data_catalog`（`twse_label_status` 覆盖率 + 56 家电子细分词典映射）、`get_console_snapshot`（`summary.json` `twse_revenue` 摘要）与 `search_texts(source="tw_remarks")`（围栏消毒后的台股备注与标签检索）。

---

## 六、渲染端读取口径（全行业版，`twrevenue.py` §八.2 折叠块）

- **缺失可见，不拖垮 §八**：`tw_revenue_monthly` 空/缺表时整块跳过；`tw_remark_labels` 缺表或空表时 `twrevenue.py` 优雅降级为折叠提示行「标注表缺失，待按规范回填 tw_remark_labels」；有标注时页眉常驻展示「已标注窗口 N 期 · 当月匹配 X 条 · 未标注 Y 条」。
- **区块 ①（全行业涨价 / 紧缺信号，纯事实与 24 期频次）**：
  - 筛选 `is_noise = 0 AND price_type IN ('supply_tight', 'cost_pass')`（`mix_shift` 与 `hurt` 可按需单独折叠备查，绝不混入正面涨价主表）。
  - 分为两个清晰子分组：**电子 7 大行业** / **非电子与传统行业**；每个分组内：
    - 主表显示 **近 24 期 ≥ 3 次**的高频持续标的（电子 7 大行业附 `company_segment_map.json` 静态细分标签、非电子行业按官方 `industry` 归组；含 `price_type`、`X/24` 频次条、营收、同比Δ、YoY%、MoM%、`reason_summary` + 原文）。
    - `<details>` 默认折叠 `1–2/24` 低频 / 新进标的。
- **区块 ②（当月中国大陆相关备注，全市场 36 行业）**：
  - 直接读取 `is_noise = 0 AND china_related = 1`，彻底取代原有大陆正则与机械倾向判定；顶部保留提及数、较上月增减、历史分位、电子/非电子拆分及 `pos/neu/neg` 计数，下方分组展示高亮备注原文。

> **电子行业细分权威源补充**：对于官方 7 大电子行业，渲染层 `twrevenue.py` 已改用核验后的静态映射表 `runtime/skills/tp-console/company_segment_map.json` 覆盖 `segment` 字段（未收录则留空 `—`）；后续月度 LLM API 增量调用无需再对电子公司猜测 `segment`。

> **全行业 `segment` 弃用说明**：渲染层 `twrevenue.py` 已完全不再读取 LLM 生成的 `segment` 字段——电子行业使用核验后的 `runtime/skills/tp-console/company_segment_map.json`，非电子行业直接使用官方 `industry` 名称；后续月度 LLM API 增量调用可忽略 `segment`（统一填 `""` 即可）。
