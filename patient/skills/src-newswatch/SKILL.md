---
name: src-newswatch
description: 出口政策事件哨兵采集技能（Google News RSS 与标题翻译），写入 news_event，供控制台 §七 事件守望消费。受限网络环境下需经代理访问。当哨兵数据停滞或 RSS/翻译接口变化时使用。
---

# src-newswatch：出口政策事件哨兵（Google News RSS）

- **上游接口**：
  - 新闻源：`https://news.google.com/rss/search?q=...&hl=en`（免 Key；海外/云端直连，受限网络环境需配置代理）。
  - 标题翻译：Google `clients5` 开放翻译端点（失败时回退 MyMemory，均失败则保留英文原文）。
- **目标表**：`news_event`（主键 `eventid = sha1(link)`，含中文标题列 `title_cn`）。每次采集自动清理超出 `days + 60` 天的历史记录（哨兵为滚动提醒，非长期档案）。
- **更新节奏**：日度采集，页面展示滚动窗口（默认 `days = 5`）。
- **配置键**：`config.json` 中的 `newswatch`（`queries` 14 组监控词、`whitelist` 29 个权威媒体域名、`days` 滚动天数）。
- **消费节区**：控制台 §七 事件守望表及 `news_events.csv`。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py newswatch          # 直连环境
python3 skills/tp-collect/scripts/run_one.py newswatch --proxy  # 代理环境
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring → 修改 `collector.py` → 复跑验证 → 必要时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与不变式

- **三道去噪机制**：权威域名白名单 + 标题必含品种关键词（`require`）+ 时间窗过滤。
- **来源主机归一化**：Google News 对不同媒体的 `source` 字段可能返回裸域名或完整 URL，`_fetch_items` 必须统一剥离协议与路径后提取裸 host 再做白名单匹配，不可回退为整串比对。
- **静默窗语义**：滚动窗口内白名单过滤后命中 0 条属正常现象，不等同于断源。
- **纯配置扩展**：调整监控词组或白名单域名仅修改 `config.json`，无需改动代码。
