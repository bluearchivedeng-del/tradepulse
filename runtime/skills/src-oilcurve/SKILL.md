---
name: src-oilcurve
description: 新浪财经外盘期货分月合约采集技能（布伦特/WTI 下月起 12 个连续月收盘价，渲染端现算 M1−M6 月差与 Backwardation/Contango 升贴水，供控制台 §九 期货隐含库存与研究 Agent 消费）。
tables: [oil_curve_daily]
tags: [能源, 原油, 期货, 月差, 期限结构, 升贴水, Backwardation, Contango, 布伦特, WTI, 新浪, energy, oil, futures, curve]
---

# src-oilcurve

- **`curve.py`（`tp.oilcurve`）**：`hq.sinajs.cn` 批量拉 `hf_OIL{YYMM}`（ICE 布伦特）与 `hf_CL{YYMM}`（NYMEX WTI）分月合约（GBK、须 `Referer: finance.sina.com.cn`，直连免 Key），落 `oil_curve_daily(product, month, date, price)` 日频快照；M1−M6 月差、升贴水状态与曲线图由控制台渲染端现算，不落库。
- **节律**：交易日行情（周末/假日跳空属正常）；滚动窗口=自**下月**起连续 `window_months`（默认 13）个合约月——当月及刚到期合约（如布伦特提前一个月到期）被跳过后仍保有完整 M1–M12。
- **采集红线**：① **过期防护**——已到期合约接口仍返回过期收盘（实测 2701 在 2026-12-27 报 2026-12-01 旧价），报价日期距今 >`max_quote_lag_days`（默认 10 天）或非正价一律跳过，绝不把死数据当现价落库；② 全部合约缺失即抛错拒写空批；③ 与 `src-freight` 同为新浪源但不同主机（`hq.sinajs.cn` vs `quotes.sina.cn`），独立主机组互不影响。
