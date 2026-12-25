---
name: src-oil
description: IEA《Oil Market Report》与 OPEC《Monthly Oil Market Report》月报公开摘要留档采集技能（期号=发布月；源站有人机验证，首选投喂箱 runtime/data/inbox/oil/ 留档，巡检日以如实 UA 单次请求、被拦即中性跳过；产出原文触发 tp-extract 提取为 oil_balance_snapshot，供控制台 §九 ④ 三机构全球供需平衡对照与研究 Agent 消费）。
tables: [text_archive, oil_balance_snapshot]
tags: [能源, 原油, 石油, 供需, 供需平衡, 月报, IEA, OPEC, OMR, MOMR, 三机构, 投喂箱, oil, energy, monthly report, consensus]
---

# src-oil

- **`reports.py`（`tp.iea_omr` 入口 `run_iea_omr` / `tp.opec_momr` 入口 `run_opec_momr`）**：同一实现、两个入口。只做「纯抓取与原文留档」——把一期月报的去脚本正文写入 `text_archive(source='iea_omr'|'opec_momr', item_key=报告期号 YYYY-MM)`；供需数值的语义提取、引文/量级/串年守门与落表 `oil_balance_snapshot` 由独立技能 `tp-extract` 完成，三机构跨源守门由 `tp-verify` 的 `oil_consensus` 完成。
- **取数通道（同一留档出口，按原文 sha256 去重）**：
  1. **投喂箱（首选，确定性）**：`runtime/data/inbox/oil/<source>-<YYYY-MM>.<txt|html|htm|md>`。两个源站都在 Cloudflare 人机验证之后，脚本无法通过；人工在浏览器读到的页面正文存成文件投入投喂箱即可，下一次运行自动归档并触发提取（原文未变不重复归档、不刷新抓取时间）。文件名不合规一律忽略，不猜期号；HTML 仅剔除 `script/style/noscript` 并保留结构供缩减器还原表格。
  2. **HTTP（巡检日单次尝试）**：到了发布日（`config.json` 的 `oil_reports.release_from_day`，默认 10 日）且该期尚未留档时，逢周一/周四以如实 UA（`net.TP_UA`）请求一次；被拦截（Cloudflare 挑战页 / 403）属预期降级——打印中性提示与投喂路径跳过，不计故障。超时、5xx 等其它异常照常抛出，由 skill-runner 记入失败记忆。
- **节律**：两份月报通常在每月 10–15 日发布；报告期号 = 发布月（IEA「Oil Market Report - December 2026」→ `2026-12`）。规划器按发布月判节律：当月期已留档或未到发布日即跳过；空表/超期由护栏强制运行（是否请求源站由采集器自决）。
- **采集红线**：① 源站的人机验证不得绕过——不设 `need_proxy`（不经第三方代理）、不伪装浏览器、不点击验证控件；② 降级提示不得含 skill-runner 的静默失败标记（`拉取失败` / `采集失败` 等），预期降级与真实故障必须可区分；③ 期号与日期严格校验形态（`YYYY-MM` / `YYYY-MM-DD`），不截断、不补救；④ 子进程不注入任何 Key 与代理（`build_collector_env` 对这两个模块只给基础环境）。
