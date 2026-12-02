---
name: src-koreamotie
description: 韩国产业通商资源部（motir.go.kr）月度《수출입동향》结构采集技能（korea_motie）。排查韩国月度商品/国别结构断源时使用。
---

# src-koreamotie：韩国 MOTIE 月报结构采集器

- **上游接口**：`https://www.motir.go.kr`（月度进出口动向新闻列表与正文 HTML 表）
- **目标表**：`korea_motie`
- **更新节奏**：月度（次月 1 日发布上月）
- **配置键**：`koreamotie`
- **消费节区**：§九 东亚外贸晴雨表（韩国结构与对数锚）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py koreamotie
python3 skills/tp-collect/scripts/run_one.py koreamotie --backfill
```

## 业务约束与不变式

- 列表标题过滤 `"수출입동향"` 前必须先做空格归一；`kwd` 搜索 GET 参数无效。
- 详情页免令牌直连，仅解析控制台 §九 消费的 20 品目出口表（`kind='item'`，无需解析 PDF 或其他未消费子表）。
