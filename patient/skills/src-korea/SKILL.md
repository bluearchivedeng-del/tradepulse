---
name: src-korea
description: 韩国外贸快源三腿采集技能（customs.py 关税厅旬报与验证、motie.py MOTIE 20品目月报、kcs.py KCS 门户 HS6/品目/国别月报），供控制台 §九.1 消费。
---

# src-koreacustoms：韩国关税厅旬报采集器

- **上游接口**：`https://www.customs.go.kr`（新闻列表 `bbsId=1362`）；数据复核由 `tp-verify` 统一执行
- **目标表**：`korea_flash`、`korea_verify`
- **更新节奏**：旬度（每月 10/20 日后 T+1~2 天）及月度初/终值
- **配置键**：`koreacustoms`（`proxy` 留空 = 跟随环境变量 `http(s)_proxy`）
- **消费节区**：§九 东亚外贸晴雨表（韩国）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py koreacustoms
python3 skills/tp-collect/scripts/run_one.py koreacustoms --backfill
```

## 业务约束与不变式

- 详情页 `nttSnUrl` 令牌每篇不同，只能取自当次列表页 `data-url`，站内搜索参数直连无效。
- 连续快请求易触发 reset/读超时，须保留 0.5s+ 间隔与失败冷却重试。
- 数据复核已收口至 `tp-verify`（确定性守门 + LLM 原文复核）；本采集器的 `balance`/`semis` 提取带 `_monthly_search` 年累计语境防护（判例：2018-2021 年 12 月曾把全年顺差存成当月顺差）。

---

# src-koreamotie：韩国 MOTIE 月报结构采集器

- **上游接口**：`https://www.motir.go.kr`（月度进出口动向新闻列表与正文 HTML 表）
- **目标表**：`korea_motie`（公告原文同步留档 `text_archive`，source='motie'）
- **更新节奏**：月度（次月 1 日发布上月）
- **配置键**：`koreamotie`
- **消费节区**：§九 东亚外贸晴雨表（韩国结构与对数锚）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py koreamotie
python3 skills/tp-collect/scripts/run_one.py koreamotie --backfill
```

## 业务约束与不变式

- 列表标题过滤 `"수출입동향"` 前必须先做空格归一；`kwd` 搜索 GET 参数无效。
- 详情页免令牌直连，仅解析控制台 §九 消费的 20 品目出口表（`kind='item'`，无需解析 PDF 或其他未消费子表）。
- 已入库月份增量模式跳过不重抓；`--backfill` 对原文未留档的已知月份重抓补档 `text_archive`（增量模式不补）。

---

# src-koreakcs：韩国 KCS 门户快月腿采集器

- **上游接口**：`https://tradedata.go.kr`（匿名会话 cookie + POST 查询，直连）
- **目标表**：`korea_kcs_monthly`、`korea_kcs_item`、`korea_kcs_partner`
- **更新节奏**：月度（T+6 周；每年 2-3 月自动回刷上年年度修订）
- **配置键**：`koreakcs`
- **消费节区**：§九 东亚外贸晴雨表（韩国 성질별 增量矩阵与 HS 分解）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py koreakcs
python3 skills/tp-collect/scripts/run_one.py koreakcs --backfill
```

## 业务约束与不变式

- 必须先 GET `/cts/index.do` 获取会话 cookie 再 POST；显式直连不走代理。
- `korea_kcs_item` 仅采集控制台 §九 消费的 `lvl=3` 细类行（不拉未消费的 `lvl=1/2`）。
