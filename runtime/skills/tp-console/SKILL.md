---
name: tp-console
description: 贸易现实控制台（十节静态 HTML、SVG 图表、CSV 与 summary.json）生成与基线验收技能。
---

# tp-console

- **`reality_console.py`**：控制台生成入口，编排十大章节输出 `reality_console/index.html`、`charts/*.svg`、`data/*.csv` 与 `summary.json`（含移动端响应式样式、全字段 XSS 转义与禁脚本 CSP 头）。
- **`console_ui.py` & `changelog.py`**：公共样式、HTML/URL 安全转义、11 张 CSV 导出（含 `eia_weekly` 剔除 `fetched_at` 与 `eia_steo_vintage`），以及 `〇、近期更新动态` 多日按日倒序分层时间轴（落库 `console_changelog` 含按日 AI 跨源盘面速读与 Action Token 统计，附近 14 日纯内联 SVG Token 趋势图，支持历史快照回填）。
- **`sections/`**：分节渲染模块——`maritime.py`（§一~§四 海峡/港口/TradeNow/异常聚焦）、`grain/`（§五~§六 对华粮食与全球 PSD 库存时钟）、`eastasia/`（§八 东亚外贸晴雨表：韩/台/越，含 `twrevenue.py` §八.2 `#ea-tw-rev` 台股月营收折叠侧写）、`energy/`（§九 `#energy` 纯物理 STEO 主角版，零金融价格噪音与零多余 SVG：`__init__.py` 顶部纯规则物理供需诊断条 + 5 卡纯物理 KPI 速览条、`eia.py` ① EIA STEO 全球 5 行主表[产/需/供需差/OPEC 剩余产能/OECD 库存] + 跨月修订考古直出 + 重点国家/阵营[美/俄/OPEC/非OPEC 产量、美/中/印 消费]年度增量与跨月修订表 + 分国别逐季明细折叠、`global_oil.py` ② 高频纯物理流向统一表[美国 EIA 周报 5 核心物理行 + §一/§二霍尔木兹/中国 8 大油气港纯船数 + §八台湾成品油/LNG/6505 台塑化/塑化备注(剔除 1303 南亞、石脑油与汽油/馏分油/库欣及红黑海油轮入折叠)]；全子块独立 try/except，渲染前自动清理旧 `eia_*.svg`/`curve_*.svg` 杜绝孤儿图）、`signals.py`（§七 事件与乌债、§十 `#s10` 发布状态时钟、公告文本腿状态表与备注标注进度；旧锚点 `s9` 保留兼容）。
- **`charts.py` / `indicators.py` / `krzh.py` + `krzh_dict.json` + `company_segment_map.json`**：纯标准库 SVG 绘图（含 `seasonal_band_chart` 5 年同周 min–max 季节带）、滚动均值/季节分位计算、韩/越中译词典与台股 56 家电子细分映射表。
- **`summary.py` & `scripts/accept.sh`**：结构化观测摘要 `summary.json` 导出（`energy` 块含 `regime_verdict` / `steo_global_balance_mmbd` / `steo_rev_balance_mmbd` / `steo_opec_spare_mmbd` / `steo_oecd_stocks_mmb` / `steo_countries` / `crude_ex_spr_days` / `crude_prod_mmbd` / `spr_mmb` / `maritime_hormuz_tankers_14d` / `tw_refined_exp_yoy_pct` / `twse_6505_yoy_pct` 等纯物理数值口径）与生成结果基线验收脚本。
