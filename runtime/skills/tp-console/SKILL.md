---
name: tp-console
description: 贸易现实控制台（十节静态 HTML、SVG 图表、CSV 与 summary.json）生成与基线验收技能。
---

# tp-console

- **`reality_console.py`**：控制台生成入口，编排十大章节输出 `reality_console/index.html`、`charts/*.svg`、`data/*.csv` 与 `summary.json`（含移动端响应式样式、全字段 XSS 转义与禁脚本 CSP 头）。
- **`console_ui.py` & `changelog.py`**：公共样式、HTML/URL 安全转义、12 张 CSV 导出（含 `eia_weekly` 剔除 `fetched_at`、`eia_steo_vintage` 与 `oil_balance_snapshot` 剔除来源链接/抓取时间），以及 `〇、近期更新动态` 多日按日倒序分层时间轴（落库 `console_changelog` 含按日 AI 跨源盘面速读与 Action Token 统计，附近 14 日纯内联 SVG Token 趋势图，支持历史快照回填）。
- **`sections/`**：分节渲染模块——`maritime.py`（§一~§四 海峡/港口/TradeNow/异常聚焦）、`grain/`（§五~§六 对华粮食与全球 PSD 库存时钟）、`eastasia/`（§八 东亚外贸晴雨表：韩/台/越，含 `twrevenue.py` §八.2 `#ea-tw-rev` 台股月营收折叠侧写）、`energy.py`（§九 `#energy` 全球能源供需与库存时钟：EIA 周报库存/可用天数/5 年同周分位矩阵、炼厂实体流动晴雨表（同比配色按价格含义：需求侧增长绿、供给侧增长红）、STEO 全球供需平衡与修订考古（季度/年度均值须月份齐全）、④ 三机构全球供需平衡对照（`oil_balance_snapshot`：EIA STEO 年均 / IEA OMR / OPEC MOMR 最新一期快照并排，平衡负=去库·利多·绿、正=累库·利空·红，均值与极差仅 ≥2 家有平衡值的年份出数并写入 `summary.energy.consensus_balance_mmbd`，无月报的机构显示「⏳ 月报待采集」，期号/年份不合规的行不进渲染；④ 另有独立 try/except，不得拖垮 ①–③）；分位历史池按 ISO 年 × 周号跨年环绕，分母滞后在格内明示；独立 try/except 隔离，失败即清 `eia_*.svg`，数据不足 52 周不产图，库内日期须为严格 10 位 ISO 否则丢弃）、`signals.py`（§七 事件与乌债、§十 `#s10` 发布状态时钟（含 EIA 周报/STEO 两行与 IEA OMR / OPEC MOMR 月报两行——期号=发布月，未到期不误报，到期未留档提示待投喂）、公告文本腿状态表（四个公告源）与备注标注进度；旧锚点 `s9` 保留兼容）。
- **`charts.py` / `indicators.py` / `krzh.py` + `krzh_dict.json` + `company_segment_map.json`**：纯标准库 SVG 绘图（含 `seasonal_band_chart` 5 年同周 min–max 季节带）、滚动均值/季节分位计算、韩/越中译词典与台股 56 家电子细分映射表。
- **`summary.py` & `scripts/accept.sh`**：结构化观测摘要 `summary.json` 导出（`energy` 块含 `crude_ex_spr_days` / `*_pct_5y` / `refinery_util_pct` / `steo_global_balance_mmbd` / `consensus_balance_mmbd` 等纯数值口径）与生成结果基线验收脚本。
