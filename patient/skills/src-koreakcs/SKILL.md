---
name: src-koreakcs
description: 韩国关税厅统计门户（tradedata.go.kr）快月腿采集技能（korea_kcs_monthly / korea_kcs_item / korea_kcs_partner）。排查韩国品目/国别月度分解断源时使用。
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
