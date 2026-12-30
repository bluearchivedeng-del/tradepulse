# 台股月营收备注 LLM 标注规范（`tw_remark_labels`）

- **渲染端**：`runtime/skills/tp-console/sections/eastasia/twrevenue.py`（§八.2 折叠块，纯标准库离线读取）
- **增量管线**：`runtime/skills/tp-extract/twse_labels.py`（双容器 `twse_remarks` 两阶段提取）
- **电子细分权威源**：`runtime/skills/tp-console/company_segment_map.json`（非电子行业使用官方 `industry`；表内 `segment` 列已弃用，增量统一填 `""`）

## 1. SQLite 表结构（去重缓存表）

按 `(code, remark_hash)` 去重缓存（同公司复用的模板备注仅标 1 次，渲染端按 `(code, remark_hash)` JOIN）。

```sql
CREATE TABLE tw_remark_labels (
    id               TEXT NOT NULL,     -- f"{code}_{remark_hash}"
    code             TEXT NOT NULL,     -- 4-6 位台股代码
    name             TEXT,
    industry         TEXT,              -- 官方 36 行业名
    is_elec          INTEGER NOT NULL,  -- 1=电子7大行业(不含2412/3045/4904), 0=其他
    remark_hash      TEXT NOT NULL,     -- SHA-1(TRIM(remark))[:16] 小写十六进制
    months_count     INTEGER NOT NULL,  -- 标注窗口内覆盖月数
    sample_ym        TEXT NOT NULL,     -- 最近出现月份 YYYY-MM
    remark           TEXT NOT NULL,     -- 备注原文
    is_noise         INTEGER NOT NULL,  -- 1=并表/建案交屋/授权里程碑/会计重分类等非经营噪音
    price_type       TEXT NOT NULL,     -- supply_tight | cost_pass | mix_shift | hurt | none
    segment          TEXT NOT NULL,     -- 已弃用，增量写库强制填 ""
    china_related    INTEGER NOT NULL,  -- 1=实质涉及中国大陆市场/工厂/客户/政策/假期
    china_sentiment  TEXT NOT NULL,     -- pos | neu | neg | none
    reason_summary   TEXT NOT NULL,     -- 1句简体中文摘要 (<=40字)
    needs_review     INTEGER NOT NULL,  -- 1=语意含糊/矛盾难确定, 0=明确
    model_id         TEXT NOT NULL,
    labeled_at       TEXT NOT NULL      -- UTC ISO 时间戳
);
CREATE UNIQUE INDEX idx_rl_pk ON tw_remark_labels(code, remark_hash);
```

## 2. 字段语义与校验不变量

- **`price_type`（仅判定对本公司自身营收的影响）**：
  - `supply_tight`：供不应求、满载、缺货/缺料、急单拉货、下游预期涨价备货、需求驱动调价。
  - `cost_pass`：受铜/镍/原油/锡/化工/运价等成本推动传导调涨售价。
  - `mix_shift`：产品组合优化或高阶/高单价新品占比提升（非同品提价）。
  - `hurt`：上游涨价/缺料或终端涨价致自身成本承压、订单递延或拉货放缓。
  - `none`：无关，或仅「去年同期高单价」高基期对比。
- **`china_related` & `china_sentiment`**：仅实质提及中国大陆需求/市场/客户/工厂/政策/假期时标 `1`（例行合并子公司清单不标）；`pos`（拉货/回温/增长）、`neg`（疲软/停工/下滑/递延）、`neu`（中性或抵消）。
- **落库硬守门不变量**：
  1. 返回数组长度与输入批次一致，且 `id` 一一对应。
  2. `china_related == 0` 必为 `china_sentiment == "none"`；`china_related == 1` 必为 `china_sentiment != "none"`。
  3. 强制 `segment = ""`，由沙箱回查库内真实行业与代码重算 `is_elec`、`months_count`、`sample_ym`。
  4. `is_noise == 1` 在渲染端自动排除。

## 3. 输出 JSON Schema

顶层支持 `{"items": [...]}`（适配 `response_format={"type": "json_object"}`）与裸数组，单项契约如下：

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["id", "is_noise", "price_type", "segment", "china_related", "china_sentiment", "reason_summary", "needs_review"],
  "properties": {
    "id": { "type": "string" },
    "is_noise": { "type": "integer", "enum": [0, 1] },
    "price_type": { "type": "string", "enum": ["supply_tight", "cost_pass", "mix_shift", "hurt", "none"] },
    "segment": { "type": "string", "maxLength": 12 },
    "china_related": { "type": "integer", "enum": [0, 1] },
    "china_sentiment": { "type": "string", "enum": ["pos", "neu", "neg", "none"] },
    "reason_summary": { "type": "string", "maxLength": 60 },
    "needs_review": { "type": "integer", "enum": [0, 1] }
  }
}
```

## 4. 标注提示词模板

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
严格输出如下顶层 JSON 对象：
{"items": [{"id": "<输入id>", "is_noise": 0, "price_type": "none", "segment": "", "china_related": 0, "china_sentiment": "none", "reason_summary": "<简短中文摘要>", "needs_review": 0}]}
```

## 5. 增量执行流与渲染口径

- **月度增量**：每月 11 日起 `tp.twse` 落库后（或 `menu.py` 检出近 `window_months=6` 期有未缓存新备注时）自动触发双容器 `twse_remarks` 管线：`skill-runner /extract/prepare` 筛出未入库 `(code, remark_hash)` → `orchestrator` 按 `batch_size=30` + `max_tokens=8192` 经 `<twse_remarks>` 围栏调统一 LLM → `skill-runner /extract/commit` 硬守门原子入库（已命中旧模板零写库）。
- **只读分析接入**：研究 Skill `src/research/skills/twse-revenue-signals/SKILL.md`；MCP `get_data_catalog` 暴露 `twse_label_status` 与 56 家电子细分词典，`search_texts(source="tw_remarks")` 支持围栏检索。
- **控制台渲染（`twrevenue.py` §八.2）**：
  - 缺表/空表优雅降级提示，不阻塞 §八；
  - 区块 ①（涨价/紧缺）：筛 `is_noise=0 AND price_type IN ('supply_tight', 'cost_pass')`，拆电子 7 业 / 非电子两组，主表展示近 24 期 ≥3 次标的，1–2 次折叠；
  - 区块 ②（中国大陆相关）：筛 `is_noise=0 AND china_related=1`，展示提及数、环比、分位及 `pos/neu/neg` 分布。
