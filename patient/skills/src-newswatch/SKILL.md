---
name: src-newswatch
description: 出口政策哨兵采集技能(Google News RSS + clients5 翻译,三道去噪)→ news_event,供§七 事件守望(库存告警的扳机列)。本机必须代理(Clash)。当哨兵表停滞、newswatch 采集失败或 RSS/翻译端点变更时使用。代码即技能,修码=自升级。
---

# src-newswatch:事件守望哨兵(Google News)

**源与端点**:Google News RSS `news.google.com/rss/search?q=...&hl=en`(免 key;**本机必须代理** `https_proxy=http://127.0.0.1:7897`,urllib 自动识别;海外机房直连)+ 标题翻译 Google clients5 开放端点(备胎 MyMemory,失败留空回退英文)。
**落表**:`news_event`(eventid=sha1(link);翻译后中文列 title_cn);库清理=days+60 天缓冲后删除(哨兵不是档案)。
**频率**:日度;config `newswatch`(queries 14 组:五品种出口禁令关税 + 棕榈油出口政策/印度大米出口/俄乌停火×粮食(2026-11-11 用户裁决三新组,对齐§六品种面+重点守望) + 黑海走廊 + 泛粮食出口限制 + 盲区雷达 3 组 + USDA 对华大单回声;whitelist 29 源;days=5)。
**消费节区**:§七 哨兵表(滚动窗全量);news_events.csv。

## 运行与自升级闭环

```bash
python3 skills/tp-collect/scripts/run_one.py newswatch --proxy
```

1. 单跑复现(观察各组"命中 N 条(白名单拦 X/Y)")→ 2. 读 `collector.py` docstring → 3. 改 `collector.py` → 4. 复跑 → 5. `bash skills/tp-console/scripts/accept.sh`。

## 判例速查

- **三道去噪**:域名白名单 + 标题必含品种词(require)+ 时间窗;
- **source url 判例(2026-11-11)**:Google News 对多数源给裸域(reuters.com),对部分源给完整 URL(https://theedgemalaysia.com)——整串入 domain 会使白名单匹配恒假、该源新闻全拦(palm-oil 组 0 命中根因);`_fetch_items` 统一剥协议与路径取裸 host,勿回退;
- Google News 无 end 参数时 start 被忽略(判例);
- 静默窗零命中非断源(白名单全拦=正常);直连超时由 daily.sh ② 代理补跑;
- 哨兵定位是"提醒去看",定论以官方公报为准;新增监控组=纯 config(零代码)。
