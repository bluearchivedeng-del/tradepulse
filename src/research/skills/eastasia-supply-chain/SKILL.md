---
name: eastasia-supply-chain
category: research
description: 东亚外贸晴雨表（韩/台/越）与半导体、转口链交叉研究方法论：口径换算、滞后对齐、HS6 归因与公告溯源。
tags: [东亚, 韩国, 台湾, 越南, 半导体, 芯片, 转口, 抢出口, HS6, 旬报, eastasia, korea, taiwan, vietnam]
tables: [korea_flash, korea_kcs_monthly, korea_kcs_item, korea_kcs_partner, partner_monthly, tw_item, tw_item_partner, vn_fast_monthly, vn_item_monthly, text_archive, cross_verify]
tools: [get_data_catalog, get_console_snapshot, query_db, search_texts]
---

# 东亚外贸晴雨表与转口链研究 SOP

## 1. 适用问题
- 韩国旬报/月报出口动能、日均出口增速与半导体景气追踪；
- 韩国（HS6 311 码 + 17 核心转口码分国别）、台湾（MOF 品目与伙伴）、越南（快报与终值）的交叉背离与转口链检验；
- 官方快报数字出现波动或 `mismatch`/`needs_review` 告警时，回查原始公告引文；
- 若需进一步下钻台湾上市/上柜公司月营收与涨价/大陆需求备注侧写，请同步加载 `twse-revenue-signals` Skill（`tw_revenue_monthly` / `tw_remark_labels`）。

## 2. 单位与口径红线（严防数量级错算）
| 表名 | 粒度 / 滞后 | 关键金额列 | **真实单位** | 常见坑点 |
|---|---|---|---|---|
| `korea_flash` | 旬/月，滞后 1–2 天 | `exp_usd`, `imp_usd`, `balance_usd`, `semis_usd`, `exp_yoy`, `dayavg_exp_yoy` | **百万美元 (M USD)** | `seg` 分 `P1`(1-10日)/`P2`(1-20日)/`M`(全月)，`basis` 分 `prelim`/`final`，对比同月务必过滤 `seg='M'` 并注明 `basis`；**注意该表无 `semis_yoy` 列** |
| `korea_kcs_monthly` / `korea_kcs_partner` | 月度，滞后 ~6 周 | `exp_usd`, `imp_usd` | **美元 (USD)** | 与 `korea_flash` 对比须除以 `1e6` |
| `korea_kcs_item` | 月度，滞后 ~6 周 | `usd`（**非 `exp_usd`**） | **美元 (USD)** | 与 `korea_flash` 对比须除以 `1e6`；`flow='X' AND code='44300'` 为半导体口径 |
| `partner_monthly` | 月度（`TW` 次月 7-8 日、`VN` 月末） | `exp_total`, `imp_total`, `exp_to_chn`, `imp_from_chn` | **百万美元 (M USD)** | 共用表，**必须**带 `WHERE country='TW'` 或 `WHERE country='VN'` |
| `tw_item` / `tw_item_partner` | 月度，次月 7-8 日 | `value_usd` | **美元 (USD)** | 与 `partner_monthly` 对比须除以 `1e6`；`flow='X'` 为出口、`'M'` 为进口；**`item` 列存英文 MOF 原名**（非中文），核心 AI/半导体品目为 `'Total'`、`'Electronic Integrated Circuits'`（集成电路）、`'Automatic Data Processing Machines and Units Thereof'`（计算机整机/AI 服务器 HS 8471）、`'Dynamic Random Access Memory Integrated Circuits'`（DRAM）、`'Parts and Accessories of the Machines of Heading no.8471'`（8471 零组件）、`'Discs, Solid-State Non-Volatile Storage Devices...'`（SSD 存储），切勿用 `LIKE '%電腦%'` 等中文词过滤 |
| `vn_fast_monthly` | 月度快报，次月 5-7 日（M+6） | `exp_b`, `imp_b`, `cum_exp_us_b`, `cum_imp_cn_b` | **十亿美元 (B USD)** | `cum_*` 是**年内累计**而非单月；与 `partner_monthly('VN')` 对比须将后者除以 `1000.0` |
| `vn_item_monthly` | 月度终值，较总量滞后 ~1 个月 | `value_usd_m` | **百万美元 (M USD)** | 按 `flow`, `goods`, `dest` 拆分 |

## 3. 标准分析步骤
1. 先调用 `get_data_catalog`（必要时传 `lookup_term="半导体"` 或 `"8542"` 查中文品名映射），确认韩/台/越各表最新期号，明确告知用户哪些源存在 1 个月或 6 周天然滞后。
2. 调用 `get_console_snapshot` 检查 `korea_flash`、`taiwan`、`vietnam` 是否存在 `cross_verify` 告警（如 `mismatch`/`needs_review`），若命中必须在结论里显著提示。
3. 使用 `query_db` 按同口径（统一折算成 **十亿美元 B USD** 或 **百万美元 M USD**）对比近 6–12 个月趋势及同比。
4. 若涉及异常读数或最新快报细节，调用 `search_texts(source="korea_flash" 或 "vnfast")` 引用官方公告原文佐证。

## 4. 常用只读 SQL 模板
- **韩国全月快报趋势（按 `final` 优先）**：
```sql
SELECT period, basis, exp_usd, exp_yoy, imp_usd, imp_yoy, balance_usd, semis_usd, dayavg_exp_yoy
FROM korea_flash
WHERE seg = 'M'
ORDER BY period DESC, CASE basis WHEN 'final' THEN 0 ELSE 1 END
LIMIT 18
```
- **韩国核心半导体/转口 HS6 分国别月度（单位转百万美元）**：
```sql
SELECT month, hs, cnty, cnty_nm, ROUND(exp_usd / 1e6, 2) AS exp_m, ROUND(imp_usd / 1e6, 2) AS imp_m
FROM korea_kcs_partner
WHERE hs IN ('854232', '854231', '854239')
ORDER BY month DESC, exp_usd DESC
LIMIT 60
```
- **台/越总量与对华贸易并列对比（百万美元）**：
```sql
SELECT country, date, exp_total, imp_total, exp_to_chn, imp_from_chn
FROM partner_monthly
WHERE country IN ('TW', 'VN') AND date >= '2025-01'
ORDER BY date DESC, country
```
- **越南 M+6 快报 vs 双边终值对照（十亿美元）**：
```sql
SELECT v.month, v.exp_b AS fast_exp_b, ROUND(p.exp_total / 1000.0, 2) AS final_exp_b,
       v.imp_b AS fast_imp_b, ROUND(p.imp_total / 1000.0, 2) AS final_imp_b,
       v.cum_exp_us_b, v.cum_imp_cn_b
FROM vn_fast_monthly v
LEFT JOIN partner_monthly p ON p.country = 'VN' AND p.date = v.month
ORDER BY v.month DESC
LIMIT 12
```
