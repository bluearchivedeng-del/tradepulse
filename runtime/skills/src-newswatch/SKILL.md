---
name: src-newswatch
description: Google News RSS 全球粮食/棕榈油出口政策事件哨兵采集技能（供控制台 §七）。
tables: [news_event]
tags: [新闻, 政策, 出口禁令, 粮食, 棕榈油, news]
---

# src-newswatch

- **`collector.py`（`tp.newswatch`）**：抓取 Google News RSS，经媒体域名白名单、品种关键词与 5 日滚动窗三道去噪并翻译标题，写入 `news_event`（受限网络需代理）。
