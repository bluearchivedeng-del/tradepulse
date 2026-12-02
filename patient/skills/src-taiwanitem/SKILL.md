---
name: src-taiwanitem
description: 台湾财政部（www.mof.gov.tw / service.mof.gov.tw）月度品目级 Table 6-9 采集技能（tw_item / tw_item_partner）。排查台湾品目矩阵断源时使用。
---

# src-taiwanitem：台湾 MOF 品目级采集器

- **上游接口**：`https://www.mof.gov.tw`（复用 `src-taiwan` 的枢纽页与 `_http` 会话）+ `https://service.mof.gov.tw` 月表静态文件（Table 6-9 `.ods`）
- **目标表**：`tw_item`、`tw_item_partner`
- **更新节奏**：月度（随台湾月报同步发布）
- **配置键**：`taiwan`（代理约定同 `src-taiwan`：`proxy` 留空 = 跟随环境变量 `http(s)_proxy`）
- **消费节区**：§九 东亚外贸晴雨表（台湾品目增量矩阵与自同比榜）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py taiwanitem --proxy   # 受限网络必带 --proxy
python3 skills/tp-collect/scripts/run_one.py taiwanitem --backfill
```

## 业务约束与不变式

- 品目标签存在嵌套 `text:span`，必须用 `.itertext()` 深取；`tw_item_partner` 仅入库控制台 §九 消费的两方伙伴（`CHN` / `USA`，中国大陆不含香港）。
- `tw_item` 的 `Total` 行是对数锚（↔ `partner_monthly` TW `exp_total`/`imp_total`）。
- 与 `src-taiwan` 同主机：`main.py collect` 中二者同组串行，避免并发请求触发 MOF 限流。
