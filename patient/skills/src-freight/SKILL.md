---
name: src-freight
description: 新浪财经宏观库航贸运价指数采集技能（BCI/BSI/BDI/BCTI/BDTI 五指数日度），写入 freight_daily，供控制台 §一 运价参考子区消费。当运价指数停滞或源表头变化时使用。
---

# src-freight：航贸运价指数（新浪财经宏观库）

- **上游接口**：`GET http://quotes.sina.cn/mac/view/vMacExcle.php?cate=industry&event=22&from=0&num=5000&condition=`（免 Key 免登录直连，GBK 编码 CSV 文本）。
  - 端点真实拼写为 `vMacExcle.php`（缺少字母 `e`），参数 `cate=industry`。
  - 数据按日期倒序排列：第 1 行为标题、第 2 行为空行、第 3 行为列头，字段以 `, ` 分隔。
- **目标表**：`freight_daily(index_id, date, value)`，覆盖五项波罗的海运价指数：
  - 油轮：`BDTI`（原油轮）、`BCTI`（成品油轮），用于与控制台 §一 海峡油轮通行并读。
  - 干散货：`BCI`（好望角型）、`BSI`（超灵便型）、`BDI`（干散综合）。
- **更新节奏**：工作日发布，当日可得；每次全量拉取并幂等 `upsert`（约 5,000 行）。
- **配置键**：`config.json` 中的 `freight.indices`（`index_id`、`col`、`name`，其中 `col` 与源表第 3 行列名精确匹配）。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py freight
```

## 业务约束与排障要点

- **禁止替换的接口形态**：勿切换至需 Referer 防盗链的 jsonp 接口（`getMacDATA`），且严禁引入受限商业数据源镜像。
- **列名精确校验**：若报「列名未命中」，检查源响应第 3 行表头是否改名，并同步更新 `config.json` 中 `freight.indices` 的 `col`。
- **路径拼写检查**：若报 `File not found`，优先核对路径是否为 `vMacExcle.php` 以及 `cate=industry`。
- **已知源端特征**：`BHMI` 与 `HRCI` 属停更死列不予采集；`BCTI` 历史存在约 400 个交易日源端缺失，属上游数据固有特征。
