---
name: twse-revenue-signals
category: research
description: 台股上市/上柜全市场月营收与备注语义标签（涨价/紧缺/大陆关联）增量追踪、行业轮动及台湾 MOF 出口交叉印证方法论。
tags: [台股, 台湾, 月营收, 营收备注, 涨价, 紧缺, 缺料, 成本传导, 大陆需求, 半导体, 电子股, 台积电, 鸿海, 晶圆代工, 封测, 存储, 内存, DRAM, 玻纤, PCB, CCL, 被动元件, MLCC, 上市, 上柜, TWSE, TPEX, MOPS, twse, tw_revenue_monthly, tw_remark_labels]
tables: [tw_revenue_monthly, tw_remark_labels, v_tw_revenue_labeled, dim_twse_segments, partner_monthly, tw_item, tw_item_partner]
tools: [get_data_catalog, get_console_snapshot, query_db, search_texts]
---

# 台股月营收增量追踪与备注语义信号分析 SOP

## 1. 适用问题
- 追踪最新一期台股（TWSE 上市 + TPEX 上柜，本国 + 外国企业 KY 全市场 36 行业）月营收同比/环比增量变化与行业强弱轮动；
- 挖掘公司月营收备注中的**涨价/供需偏紧**（`supply_tight`、`cost_pass`）与**上游成本承压**（`hurt`）扩散主线，识别持续高频信号标的；
- 统计最新一期**中国大陆关联备注**（`china_related=1`）的正/中/负情绪结构及环比变化；
- 将台股电子行业月营收与台湾财政部（MOF）出口数据（`partner_monthly` `country='TW'`、`tw_item`、`tw_item_partner`）做交叉验证；
- 核查月度增量采集与 `tw_remark_labels` 增量标注覆盖情况（是否存在尚未标注的新增备注）。

## 2. 单位与口径红线（严防错算）
| 表名 | 粒度 / 发布节奏 | 关键字段 | **真实单位 / 口径** | 常见坑点 |
|---|---|---|---|---|
| `tw_revenue_monthly` | 月度（法定次月 10 日前申报，11 日起 `tp.twse` 自动增量抓取） | `rev_current`, `rev_prev_month`, `rev_prev_year_month`, `rev_cum`, `rev_cum_prev_year` | **千元新台币（千元 TWD）** | 折算 **亿 TWD** 须除以 `1e5`；严禁与 `partner_monthly`（百万美元 M USD）或 `tw_item`（美元 USD）直接加减 |
| `tw_remark_labels` | 按 `(code, remark_hash)` 去重缓存（`twse_remarks` 增量标注） | `is_noise`, `price_type`, `china_related`, `china_sentiment`, `reason_summary`, `is_elec` | `is_elec=1` 为 7 大电子硬件行业（剔除 `2412`/`3045`/`4904` 三家电信商） | SQL 中可直接 `JOIN tw_remark_labels l ON l.code = r.code AND l.remark = TRIM(r.remark)`，或直查归一化只读视图 `v_tw_revenue_labeled`（已自动关联 `tw_remark_labels` 与 `dim_twse_segments` 并附带 `rev_yi_twd` 与 `verified_segment`）；所有信号统计必须过滤 `is_noise = 0`；原 `segment` 列已弃用 |
| `v_tw_revenue_labeled` / `dim_twse_segments` | 只读分析视图 / 56 家电子细分维表（随 `db.ensure_schema` 与 `company_segment_map.json` 幂等同步） | `rev_yi_twd`, `price_type`, `china_related`, `china_sentiment`, `verified_segment` | `rev_yi_twd` 已折算为**亿 TWD** | 推荐直接用于单表筛选、电子细分聚合与跨期追踪 |
| `partner_monthly` / `tw_item` | 月度（次月 7–8 日发布） | `exp_total`（M USD）/ `value_usd`（USD） | 美元口径 | 与台股新台币营收交叉对比时只比**同比增速（YoY%）与拐点方向**，不直接比绝对金额 |

- **1–2 月春节平滑口径**：遇到 `-01` / `-02` 期号，单月 `yoy_pct` 易受春节错月干扰，必须同时核对累计口径（`rev_cum` 与 `cum_yoy_pct`）。
- **正面信号与承压信号隔离**：正面涨价/紧缺主线仅含 `price_type IN ('supply_tight', 'cost_pass')`；`mix_shift`（产品结构优化）与 `hurt`（上游涨价导致自身承压）必须分开列示，绝不混入正面涨价计数。
- **简繁字符与视图降级提示**：`tw_revenue_monthly` 中的 `name`/`industry`/`remark` 为**繁体中文**（如 `台積電`、`半導體業`、`電子零組件業`、`記憶體`），SQL 过滤公司或行业名时优先用 `code` 或繁体全名；`tw_remark_labels.reason_summary` 与 `dim_twse_segments.segment` 为**简体中文**；`search_texts(source="tw_remarks")` 与 `get_data_catalog(lookup_term=...)` 已内置简繁互查。若遇到未执行视图升级的旧快照（`v_tw_revenue_labeled` 暂不存在），直接回退使用下方 `tw_revenue_monthly JOIN tw_remark_labels` 模板。

## 3. 标准增量分析步骤
1. 调用 `get_data_catalog(tables=["tw_revenue_monthly", "tw_remark_labels", "v_tw_revenue_labeled"], lookup_term=细分或公司关键词)` 核实最新营收期号、`twse_label_status` 未标注缺口、真实样例行与 `code_maps`（含口径枚举与 56 家核验电子细分映射；如需查看全部行业或 `price_type` 取值可传 `include_distinct=True`）。
2. 调用 `get_console_snapshot()` 读取 `summary.json` 中 `twse_revenue` 同口径摘要（高频涨价标的家数、大陆命中数、已标期数与未标注数）。
3. 使用 `query_db` 执行下方只读 SQL 模板，对比最新一期与上一期的行业营收增速、涨价/承压标的增量（新进/持续）以及大陆需求情绪变化。
4. 如需引用公司原始备注原文佐证，优先调用 `search_texts(source="tw_remarks", query=关键词, since_date="YYYY-MM")`（自动经外部文本围栏消毒防注入）。

## 4. 常用只读 SQL 模板
- **最新一期各行业月营收规模（亿 TWD）与同比增速排行**：
```sql
WITH latest AS (
    SELECT MAX(year_month) AS ym FROM tw_revenue_monthly
)
SELECT r.year_month, r.industry, COUNT(*) AS firms,
       ROUND(SUM(COALESCE(r.rev_current, 0)) / 1e5, 2) AS rev_yi_twd,
       ROUND(SUM(COALESCE(r.rev_prev_year_month, 0)) / 1e5, 2) AS py_yi_twd,
       CASE WHEN SUM(COALESCE(r.rev_prev_year_month, 0)) > 0
            THEN ROUND(100.0 * (SUM(COALESCE(r.rev_current, 0)) - SUM(COALESCE(r.rev_prev_year_month, 0)))
                       / SUM(COALESCE(r.rev_prev_year_month, 0)), 2)
            ELSE NULL END AS ind_yoy_pct
FROM tw_revenue_monthly r
JOIN latest ON r.year_month = latest.ym
GROUP BY r.year_month, r.industry
ORDER BY rev_yi_twd DESC
LIMIT 20
```
- **最新一期涨价/紧缺（`supply_tight`/`cost_pass`）与上游承压（`hurt`）非噪音标的及近 24 期命中频次**：
```sql
WITH latest AS (
    SELECT MAX(year_month) AS ym FROM tw_revenue_monthly
),
win24 AS (
    SELECT DISTINCT year_month FROM tw_revenue_monthly ORDER BY year_month DESC LIMIT 24
),
hist_hits AS (
    SELECT r.code, COUNT(DISTINCT r.year_month) AS hit_months
    FROM tw_revenue_monthly r
    JOIN win24 w ON w.year_month = r.year_month
    JOIN tw_remark_labels l ON l.code = r.code AND l.remark = TRIM(r.remark)
    WHERE l.is_noise = 0 AND l.price_type IN ('supply_tight', 'cost_pass')
    GROUP BY r.code
)
SELECT r.year_month, r.code, r.name, r.industry, l.is_elec, l.price_type,
       COALESCE(h.hit_months, 0) AS hit_months,
       ROUND(COALESCE(r.rev_current, 0) / 1e5, 2) AS rev_yi_twd,
       r.yoy_pct, r.mom_pct, l.reason_summary, l.needs_review
FROM tw_revenue_monthly r
JOIN latest ON r.year_month = latest.ym
JOIN tw_remark_labels l ON l.code = r.code AND l.remark = TRIM(r.remark)
LEFT JOIN hist_hits h ON h.code = r.code
WHERE l.is_noise = 0 AND l.price_type IN ('supply_tight', 'cost_pass', 'hurt')
ORDER BY CASE WHEN l.price_type = 'hurt' THEN 1 ELSE 0 END,
         hit_months DESC, COALESCE(r.rev_current, 0) - COALESCE(r.rev_prev_year_month, 0) DESC
LIMIT 60
```
- **最新一期中国大陆关联备注（`china_related=1`）正/中/负情绪与明细**：
```sql
WITH latest AS (
    SELECT MAX(year_month) AS ym FROM tw_revenue_monthly
)
SELECT r.year_month, r.code, r.name, r.industry, l.china_sentiment,
       ROUND(COALESCE(r.rev_current, 0) / 1e5, 2) AS rev_yi_twd,
       r.yoy_pct, l.reason_summary, r.remark
FROM tw_revenue_monthly r
JOIN latest ON r.year_month = latest.ym
JOIN tw_remark_labels l ON l.code = r.code AND l.remark = TRIM(r.remark)
WHERE l.is_noise = 0 AND l.china_related = 1
ORDER BY ABS(COALESCE(r.rev_current, 0) - COALESCE(r.rev_prev_year_month, 0)) DESC
LIMIT 40
```
- **使用归一化视图 `v_tw_revenue_labeled` 按核验电子细分/行业直查最新一期涨价/承压与大陆信号**：
```sql
SELECT year_month, code, name, industry, COALESCE(verified_segment, industry) AS seg_label,
       rev_yi_twd, yoy_pct, mom_pct, price_type, china_related, china_sentiment, reason_summary
FROM v_tw_revenue_labeled
WHERE year_month = (SELECT MAX(year_month) FROM tw_revenue_monthly)
  AND is_noise = 0
  AND (price_type IN ('supply_tight', 'cost_pass', 'hurt') OR china_related = 1)
ORDER BY rev_yi_twd DESC
LIMIT 50
```
- **近 6 期增量采集与备注标注覆盖体检（检查是否存在待标注缺口）**：
```sql
WITH recent_yms AS (
    SELECT DISTINCT year_month FROM tw_revenue_monthly ORDER BY year_month DESC LIMIT 6
)
SELECT r.year_month,
       COUNT(*) AS total_firms,
       SUM(CASE WHEN TRIM(COALESCE(r.remark, '')) NOT IN ('', '-', '—', '無', '无', '不適用', 'N/A', 'n/a', 'NA', '0')
                THEN 1 ELSE 0 END) AS valid_remarks,
       SUM(CASE WHEN l.id IS NOT NULL THEN 1 ELSE 0 END) AS labeled_rows,
       SUM(CASE WHEN TRIM(COALESCE(r.remark, '')) NOT IN ('', '-', '—', '無', '无', '不適用', 'N/A', 'n/a', 'NA', '0')
                     AND l.id IS NULL THEN 1 ELSE 0 END) AS unlabeled_rows
FROM tw_revenue_monthly r
JOIN recent_yms y ON y.year_month = r.year_month
LEFT JOIN tw_remark_labels l ON l.code = r.code AND l.remark = TRIM(r.remark)
GROUP BY r.year_month
ORDER BY r.year_month DESC
```
