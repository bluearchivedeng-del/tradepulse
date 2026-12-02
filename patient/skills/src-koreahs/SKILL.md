---
name: src-koreahs
description: 韩国 UN Comtrade HS 月度分解采集技能（korea_hs_monthly，需 COMTRADE_KEY）。排查韩国 HS 裁判腿断源或订阅 Key 问题时使用。
---

# src-koreahs：韩国 UN Comtrade HS 月度分解采集器

- **上游接口**：`https://comtradeapi.un.org`（UN Comtrade v1 订阅 API，需代理与 `COMTRADE_KEY`）
- **目标表**：`korea_hs_monthly`
- **更新节奏**：月度（T+2~3 周）
- **配置键**：`koreahs` + `COMTRADE_KEY`（写在根目录 `.env`，经 `make env-split` 进入 `patient/.env`，由 compose `env_file` 注入）
- **消费节区**：§九 东亚外贸晴雨表（韩国 HS 分解裁判腿）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py koreahs
python3 skills/tp-collect/scripts/run_one.py koreahs --backfill
```

## 业务约束与不变式

- `COMTRADE_KEY` 仅允许通过 `Ocp-Apim-Subscription-Key` 请求头传递，严禁拼入 URL 查询参数或写入 `config.json`。
- 韩国报告方代码为 `410`（切勿误用 `144`）；`period` 接收 `YYYYMM` 裸串。
