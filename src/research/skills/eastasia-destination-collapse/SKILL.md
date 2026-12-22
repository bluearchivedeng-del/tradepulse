---
name: eastasia-destination-collapse
category: research
description: 韩国 HS4 自身同比榜与品类×目的国去向崩塌排查方法论：识别总额掩盖下的分市场挤压、对冲腿与台湾/越南替代链。
tags: [去向崩塌, 目的国, 分市场, 挤压, 对冲腿, HS4, KCS, 韩国品目, 替代链, destination-collapse]
tables: [korea_kcs_monthly, korea_kcs_partner, tw_item_partner, vn_item_monthly]
tools: [get_data_catalog, query_db]
---

# 东亚品类×目的国去向崩塌与替代链研究 SOP

## 1. 适用问题
- 为什么某品类出口总额看似平稳，但对单一核心市场（如对华、对美、对欧）已发生剧烈萎缩（“总额被对冲腿掩盖的分市场挤压”）；
- 排查韩国 17 个核心转口 HS6（对应 HS4 如 `8542` 半导体、`8486` 半导设备、`8507` 锂电、`8471`/`8473` 计算机等）的分国别同比骤降；
- 对照台湾 `tw_item_partner` 与越南 `vn_item_monthly` 检验是否出现对美/对华贸易路径转移。

## 2. 口径与门槛
- **`korea_kcs_monthly` / `korea_kcs_partner`**：金额单位为 **美元 (USD)**，展示成亿美元须除以 `1e8`、百万美元除以 `1e6`；天然滞后约 6 周；
- **去向崩塌基数门槛**：按控制台同口径，去年同月对单一目的国基数需 `>= 0.5 亿美元`（`5e7` USD），避免小基数噪声干扰；
- **品名翻译**：调用 `get_data_catalog(lookup_term="8542")` 或 `"8486"` 查 `krzh_dict.json` 中文品名，不要直接把韩文原词原样甩给读者；台湾 `tw_item` / `tw_item_partner` 的 `item` 列存**英文 MOF 品名**（如 `'Electronic Integrated Circuits'`、`'Automatic Data Processing Machines and Units Thereof'`），禁止用中文词做 `LIKE` 过滤。

## 3. 常用只读 SQL 模板
- **韩国 HS4 × 目的国最新月同比跌幅排行（去年同月 >= 0.5 亿美元）**：
```sql
WITH anchor AS (
  SELECT MAX(month) AS cur_m,
         printf('%04d-%s', CAST(substr(MAX(month), 1, 4) AS INTEGER) - 1, substr(MAX(month), 6, 2)) AS prev_y
  FROM korea_kcs_partner
),
agg AS (
  SELECT substr(p.hs, 1, 4) AS hs4, p.cnty, p.cnty_nm,
         SUM(CASE WHEN p.month = a.cur_m THEN p.exp_usd ELSE 0 END) AS cur_usd,
         SUM(CASE WHEN p.month = a.prev_y THEN p.exp_usd ELSE 0 END) AS prev_usd
  FROM korea_kcs_partner p, anchor a
  WHERE p.month IN (a.cur_m, a.prev_y) AND p.exp_usd IS NOT NULL
  GROUP BY hs4, p.cnty, p.cnty_nm
)
SELECT hs4, cnty, cnty_nm,
       ROUND(cur_usd / 1e8, 2) AS cur_eok,
       ROUND(prev_usd / 1e8, 2) AS prev_eok,
       ROUND(100.0 * (cur_usd - prev_usd) / prev_usd, 1) AS yoy_pct
FROM agg
WHERE prev_usd >= 5e7 AND cur_usd < prev_usd
ORDER BY yoy_pct ASC
LIMIT 20
```
- **台湾重点品目对美/对华出口月度对照（单位亿美元）**：
```sql
SELECT month, item, partner, ROUND(value_usd / 1e8, 2) AS val_eok
FROM tw_item_partner
WHERE flow = 'X' AND partner IN ('USA', 'CHN') AND item != 'Total'
ORDER BY month DESC, value_usd DESC
LIMIT 40
```
