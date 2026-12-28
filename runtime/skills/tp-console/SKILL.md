---
name: tp-console
description: 贸易现实控制台（十节静态 HTML、SVG 图表、CSV 与 summary.json）生成与基线验收技能。
---

# tp-console

- **`reality_console.py`**：控制台生成入口，编排十大章节输出 `reality_console/index.html`、`charts/*.svg`、`data/*.csv` 与 `summary.json`（含移动端响应式样式、全字段 XSS 转义与禁脚本 CSP 头）。
- **`console_ui.py` & `changelog.py`**：公共样式、HTML/URL 安全转义、13 张 CSV 导出（含 `eia_weekly` / `paj_weekly` 剔除 `fetched_at`、`eia_steo_vintage`、`oil_curve_daily`），以及 `〇、近期更新动态` 多日按日倒序分层时间轴（落库 `console_changelog` 含按日 AI 跨源盘面速读与 Action Token 统计，附近 14 日纯内联 SVG Token 趋势图，支持历史快照回填）。
- **`sections/`**：分节渲染模块——`maritime.py`（§一~§四 海峡/港口/TradeNow/异常聚焦）、`grain/`（§五~§六 对华粮食与全球 PSD 库存时钟）、`eastasia/`（§八 东亚外贸晴雨表：韩/台/越，含 `twrevenue.py` §八.2 `#ea-tw-rev` 台股月营收折叠侧写）、`energy/`（§九 `#energy` 全球能源供需与库存时钟包：`__init__.py` 顶部 KPI 速览条与节内导航、`eia.py` 原油/成品油周度库存时钟+炼厂/SPR/原油净进口+STEO 全球平衡/OPEC 剩余产能/修订考古、`global_oil.py` ④期货曲线与按真实月差计算的 M1−M2/M1−M6/Brent−WTI、⑤亚洲实盘与东亚炼化快源[PAJ 周报 + §八 台湾成品油/石脑油/亚洲 LNG 进口 + TWSE 6505 台塑化/塑化月营收与备注定价权标签]、⑥海运油轮/中国 8 大油气港与 §七 乌债地缘预期联动；全子块独立 try/except，失败即清 `eia_*.svg`/`curve_*.svg`，库内日期须为严格 10 位 ISO 否则丢弃）、`signals.py`（§七 事件与乌债、§十 `#s10` 发布状态时钟（含 EIA WPSR/STEO/PAJ/期货状态）、公告文本腿状态表与备注标注进度；旧锚点 `s9` 保留兼容）。
- **`charts.py` / `indicators.py` / `krzh.py` + `krzh_dict.json` + `company_segment_map.json`**：纯标准库 SVG 绘图（含 `seasonal_band_chart` 5 年同周 min–max 季节带）、滚动均值/季节分位计算、韩/越中译词典与台股 56 家电子细分映射表。
- **`summary.py` & `scripts/accept.sh`**：结构化观测摘要 `summary.json` 导出（`energy` 块含 `crude_ex_spr_days` / `*_pct_5y` / `refinery_util_pct` / `steo_global_balance_mmbd` / `steo_opec_spare_mmbd` / `curve_brent_m1m6_usd` / `tw_refined_exp_yoy_pct` / `twse_6505_yoy_pct` / `geo_ukr_2029_price` 等纯数值口径）与生成结果基线验收脚本。
