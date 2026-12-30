---
name: tp-console
description: 贸易现实控制台（十节静态 HTML、SVG 图表、CSV 与 summary.json）生成与基线验收技能。
tables: [console_changelog]
tags: [控制台, HTML, SVG, summary, tp-console]
---

# tp-console

- **`reality_console.py`**：控制台生成入口，编排十大章节输出 `reality_console/index.html`、`charts/*.svg`、`data/*.csv` 与 `summary.json`（含移动端响应式样式、全字段 XSS 转义与禁脚本 CSP 头）。
- **`console_ui.py` & `changelog.py`**：公共样式、HTML/URL 安全转义、10 张 CSV 导出（含 `eia_steo_vintage`），以及 `〇、近期更新动态` 多日按日倒序分层时间轴（落库 `console_changelog` 含按日 Action Token 统计，附近 14 日纯内联 SVG Token 趋势图，支持历史快照回填）。
- **`sections/`**：分节渲染模块——`maritime.py`（§一~§四 海峡/港口/TradeNow/异常聚焦）、`grain/`（§五~§六 对华粮食与全球 PSD 库存时钟）、`eastasia/`（§八 东亚外贸晴雨表：韩/台/越，含 `twrevenue.py` §八.2 `#ea-tw-rev` 台股月营收折叠侧写）、`energy/`（§九 `#energy` 全球原油供需与库存：节首 1 行数据来源注记 + 跨月快照置顶 STEO 修订 + 7 张月度折线图及 `.en-stat` 高亮条 + 1 行语义着色供需增量天平；16 项分国别与 `regime_verdict` 留存后台与 `summary.json` 供研究 Agent 消费）、`signals.py`（§七 事件与乌债、§十 `#s10` 发布状态时钟、公告文本腿状态表与备注标注进度；旧锚点 `s9` 保留兼容）。
- **`charts.py` / `indicators.py` / `krzh.py` + `krzh_dict.json` + `company_segment_map.json`**：纯标准库 SVG 绘图、滚动均值/季节分位计算、韩/越中译词典与台股 57 家电子细分映射表。
- **`summary.py` & `scripts/accept.sh`**：结构化观测摘要 `summary.json` 导出（含 `energy` 块纯物理 STEO 口径）与生成结果基线验收脚本。
