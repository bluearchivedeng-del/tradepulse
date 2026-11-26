---
name: src-esr
description: USDA FAS 出口销售采集技能（ESR 周度签约 API 与 newsroom 日度大单公告），写入 esr_weekly 与 esr_daily，供控制台 §五 签约腿消费。当 §五 签约数据停滞、ESR 接口报错或 FAS 页面结构变更时使用。
---

# src-esr：USDA FAS 出口销售（周度签约 + 日度大单）

- **上游接口**：
  1. **ESR 周度 API**：`GET https://api.fas.usda.gov/api/esr/exports/commodityCode/{cc}/countryCode/{pc}/marketYear/{my}`（`api.data.gov` 体系，通过 `X-Api-Key` 请求头传参，不拼入 URL）。Key 解析优先级：环境变量 `FAS_API_KEY` → `patient/.env` → `config.json` → 公共 `DEMO_KEY`（限速约 20–30 次/小时，仅适用于小流量增量，全史回填需配置个人免费 Key）。
  2. **日度大单公告**：`https://www.fas.usda.gov/newsroom/search?news[0]=news_type:10106&page=N` 与逐条公告页 `www.fas.usda.gov/newsroom/{slug}`，通过标准库 `urllib` 配合完整浏览器请求头（`User-Agent`、`Accept`、`Accept-Language`）直连抓取。
- **目标表**：
  - `esr_weekly`：周度毛/净签约（负净签约代表洗船/解约）、装船、在手未装与新季预售；`country_code` 5700 为中国、9990 为未知目的地。
  - `esr_daily`：单日 ≥10 万吨大单公告（主键 `slug + commodity + dest`）。
- **更新节奏**：周报于每周四 08:30 ET 发布（当日可得），按营销年（以结束年标注）返回全周记录；日度大单于次日公告。
- **配置键**：`config.json` 中的 `exportsales`。
- **消费节区**：控制台 §五（L0 判定横幅、L1 双腿矩阵、L2 十二周对齐表）及 §八 数据源状态表。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py exportsales            # 周报增量
python3 skills/tp-collect/scripts/run_one.py exportsales --daily    # 日度大单增量
python3 skills/tp-collect/scripts/run_one.py exportsales --backfill # 全史回填
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring → 修改 `collector.py` → 复跑验证落库与 `main.py status` → 涉及页面展示时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与不变式

- **限速与续跑边界**：遇到 429 执行递增退避；按作物年跳过已入库记录的断点续跑守卫**仅限 `backfill` 模式**，日常 `collect` 必须无条件刷新近期作物年。
- **日度公告解析**：列表页与 meta description 可能截断，必须进入逐条详情页锚定正文 `<ul><li>` 列表；避免误抓页面侧边“相关公告”卡片；发布日期优先取条页 `datePublished` 字段；需兼容营销年文本变体、连字符拆分与期权接收描述。
- **翻页终止条件**：增量模式遇到整页均已入库即停止翻页；回填模式须按配置页数深翻，两模式终止条件不可混淆。
- **零活动语义**：某周 API 无记录表示真实零签约而非采集缺口；所有写入保持幂等 `upsert`，不删旧行。
