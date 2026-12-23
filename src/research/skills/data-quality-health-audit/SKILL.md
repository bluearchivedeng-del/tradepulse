---
name: data-quality-health-audit
category: research
description: 平台数据新鲜度体检、跨表守门告警（cross_verify）溯源、公告提取审计日志（llm_extract_log）复核与 Action Token 历史开销复盘方法论。
tags: [体检, 健康, 异常排查, 数据质量, 审计, 新鲜度, 超期, 校验告警, Token, 开销, health-audit, quality, extract-log]
tables: [cross_verify, korea_verify, tw_verify, llm_extract_log, text_archive, console_changelog, tw_revenue_monthly, tw_remark_labels]
tools: [get_data_catalog, get_console_snapshot, query_db, search_texts]
---

# 平台数据健康体检与提取审计复盘 SOP

## 1. 适用问题
- 全面体检 15 个现役数据源当前是否新鲜、哪张表超龄、是否存在 `mismatch` 或 `needs_review` 校验告警；
- 核查韩/越公告语义提取（`llm_extract_log`）与台股月营收备注增量标注（`tw_remark_labels` / `get_data_catalog` 的 `twse_label_status`）是否存在待复核或未标注缺口；
- 复盘近 14 天每日 Action 的数据变更频率与 Token 消耗趋势（`console_changelog.token_usage`）。

## 2. 标准分析步骤
1. 调用 `get_data_catalog()` 读取全部现役表最新期号、`stale_alerts` 超期清单与 `twse_label_status` 标注覆盖；查陌生表前传 `tables=[...]` 核实列结构与前几行样例（注意结合各源天然滞后判断真断采 vs 正常节律）。
2. 调用 `get_console_snapshot(include_changelog_days=14, include_verify_flags=True)` 获取全部 `cross_verify` 告警与近 14 天更新日志/Token 消耗。
3. 使用 `query_db` 查 `llm_extract_log` 核对近期 `needs_review` 条目，必要时用 `search_texts` 对照 `text_archive` 原文。
4. **表列与口径提醒**：`cross_verify` 列为 `module, item_key, metric, db_value, verdict, evidence, checked_at`（**无 `table_name` 列**）；`korea_flash` 金额/差额单位为**百万美元 (M USD)**（非千美元）。

## 3. 常用只读 SQL 模板
- **近 15 条公告语义提取审计日志（优先看非 verified/extracted 条目）**：
```sql
SELECT source, item_key, verdict, model, checked_at, substr(evidence, 1, 200) AS evidence_head
FROM llm_extract_log
ORDER BY CASE WHEN verdict = 'needs_review' THEN 0 ELSE 1 END, checked_at DESC
LIMIT 15
```
- **近 14 天每日 Action 更新与 Token 消耗流水**：
```sql
SELECT run_date, base_date, updated_at, token_usage
FROM console_changelog
ORDER BY run_date DESC
LIMIT 14
```
- **按模块统计当前跨表校验 verdict 分布**：
```sql
SELECT module, verdict, COUNT(*) AS cnt, MAX(checked_at) AS last_checked
FROM cross_verify
GROUP BY module, verdict
ORDER BY module, verdict
```
