---
name: src-korea
description: 韩国外贸快源三腿采集技能（customs.py 关税厅旬报原文留档、motie.py MOTIE 月报原文留档、kcs.py KCS 门户 HS6/品目/国别月报），供 tp-extract 提取与控制台 §九.1 消费。
---

# src-koreacustoms：韩国关税厅旬报采集器

- **上游接口**：`https://www.customs.go.kr`（新闻列表 `bbsId=1362`）；本采集器负责抓取去脚本原文落 `text_archive`，语义提取落 `korea_flash` 由 `tp-extract` 完成，跨表守门由 `tp-verify` 执行
- **目标表**：`text_archive`（采集阶段）→ `korea_flash`（`tp-extract` 提取写入）、`korea_verify`
- **更新节奏**：旬度（每月 10/20 日后 T+1~2 天）及月度初/终值
- **配置键**：`koreacustoms`（`start`、`pages_per_increment`）
- **消费节区**：§九 东亚外贸晴雨表（韩国）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py koreacustoms
python3 skills/tp-collect/scripts/run_one.py koreacustoms --backfill
```

## 业务约束与不变式

- 详情页 `nttSnUrl` 令牌每篇不同，只能取自当次列表页 `data-url`，站内搜索参数直连无效。
- 连续快请求易触发 reset/读超时，须保留 0.5s+ 间隔与失败冷却重试。
- 公告数值提取已由通用技能 `tp-extract`（HTML→MD 缩减 + 零锚定 LLM 盲提 + 三道硬守门）统一承接，本采集器仅保留列表抓取、标题/发布日定界与去脚本原文留档。

---

# src-koreamotie：韩国 MOTIE 月报结构采集器

- **上游接口**：`https://www.motir.go.kr`（月度进出口动向新闻列表与正文 HTML 表）
- **目标表**：`text_archive`（采集阶段）→ `korea_motie`（`tp-extract` 提取写入）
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
- 详情页免令牌直连，去脚本后的完整原文写入 `text_archive(source='motie')`，由 `tp-extract` 统一裁剪 `【 품목 】` 章节并提取（同时兼容 2025 散文与 2026 20 品目表）。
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
