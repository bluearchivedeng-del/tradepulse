---
name: src-koreacustoms
description: 韩国关税厅（customs.go.kr）旬度/月度进出口快报采集技能（korea_flash / korea_tenraw / korea_verify）。排查韩国旬报断源、解析异常或外部交叉验证时使用。
---

# src-koreacustoms：韩国关税厅旬报采集器

- **上游接口**：`https://www.customs.go.kr`（新闻列表 `bbsId=1362`）+ Google News 外部交叉验证
- **目标表**：`korea_flash`、`korea_tenraw`（`kcs_news` 通道）、`korea_verify`
- **更新节奏**：旬度（每月 10/20 日后 T+1~2 天）及月度初/终值
- **配置键**：`koreacustoms`（可选 AI 双轨互验走环境变量 `KOREA_AI_BASE_URL` / `KOREA_AI_API_KEY` / `KOREA_AI_MODEL`）
- **消费节区**：§九 东亚外贸晴雨表（韩国）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py koreacustoms
python3 skills/tp-collect/scripts/run_one.py koreacustoms --backfill
```

## 业务约束与不变式

- 详情页 `nttSnUrl` 令牌每篇不同，只能取自当次列表页 `data-url`，站内搜索参数直连无效。
- 连续快请求易触发 reset/读超时，须保留 0.5s+ 间隔与失败冷却重试。
- `korea_ai` 凭据严禁硬编码到 `config.json`，仅通过环境变量注入。
