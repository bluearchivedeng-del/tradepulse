---
name: src-paj
description: 日本石油连盟（PAJ）石連週報周度原油库存/处理量/炼厂开工采集技能（经免费公开同意通道直连；美国之外唯一高频官方原油库存锚，供控制台 §九 亚洲周度锚与研究 Agent 消费）。
tables: [paj_weekly]
tags: [能源, 原油, 库存, 日本, 亚洲, 炼厂, 开工率, 石連週報, PAJ, energy, crude, stocks, refinery, Japan]
---

# src-paj

- **`collector.py`（`tp.paj`）**：`stats.paj.gr.jp` 免费公开通道（GET 同意页取 Rails token+会话 → POST `accept_guidelines` 勾选免费统计利用注意事项 → `/jp/pub/index` 最近 3 周列表 → 全国口径周表 `htmls/{YYYYMMDD}_jp_n2.html`），落 `paj_weekly` 四序列：原油周末在库（kl，**不含洋上在库**）/周间原油处理量（kl）/常压蒸馏装置实稼働率（%）/半制品+装置原料在库计（kl）。
- **节律**：周度——対象周周日至周六截止、下周二发布、**免费版次日正午**开放；免费区仅回看最近 3 周，更早历史为付费产品。增量每轮全采可见周（幂等吸收「r=今週修正」回溯修订）。
- **采集红线**：① 同意流程是免费公开统计的既定入口（非人机验证绕过），token 缺失即报错拒盲提交；② 成品油库存自 2026 年起源方暂停推估（页内 n.a.），属预期不采集不报错；③ 页面 Shift-JIS 编码；対象週以页内「YYYY年M月D日〜…」区间末日报 `week_end`；④ 0 行写入即抛错（防改版静默吞数据）。
