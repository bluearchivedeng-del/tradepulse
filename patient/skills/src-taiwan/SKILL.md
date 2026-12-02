---
name: src-taiwan
description: 台湾财政部（www.mof.gov.tw 枢纽页 + service.mof.gov.tw 月表）月度进出口总量与对华腿采集技能（partner_monthly TW / tw_verify）。排查台湾月度总量断源时使用。
---

# src-taiwan：台湾 MOF 月度总量采集器

- **上游接口**：`https://www.mof.gov.tw`（枢纽页 `/eng/singlehtml/259?cntId=57876`，Table 2 `.ods`）；月表静态文件另走 `https://service.mof.gov.tw`（枢纽页未挂链时按期号直探）；外部交叉验证走 Google News
- **目标表**：`partner_monthly`（`country='TW'`）、`tw_verify`
- **更新节奏**：月度（每月 7-8 日发布上月）
- **配置键**：`taiwan`（`start`；`proxy` 留空 = 跟随环境变量 `http(s)_proxy`，可显式填代理 URL 覆盖）
- **消费节区**：§九 东亚外贸晴雨表（台湾）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py taiwan --proxy     # 受限网络必带 --proxy(直连超时)
python3 skills/tp-collect/scripts/run_one.py taiwan             # 海外/云端直连
python3 skills/tp-collect/scripts/run_one.py taiwan --backfill
```

## 业务约束与不变式

- 下载一律走 `.ods`（`zipfile` + `content.xml`），档期取自页面标题（ODS 内无月份）；旧 `.xls` 的 SST 解析对品目表失效。
- Table 2 含总额与「大陆（不含香港）」单独行；品目级见 `src-taiwanitem`。
- 增量 = 库内最新月起 3 个月（初步值修订靠覆盖重写自愈）+ `service` 域直链兜底（文件先上架、页面后挂链的窗口期）。
- 外部交叉验证（`verify_pending`）：Google News 繁体检索，直连失败换代理重试；`verified` 锁存，失败不碍采集主流程。
