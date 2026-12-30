---
name: tp-console
description: 贸易现实控制台（十节静态 HTML、SVG 图表、CSV 与 summary.json）生成与基线验收技能。
---

# tp-console

- **`reality_console.py`**：控制台生成入口，编排十大章节输出 `reality_console/index.html`、`charts/*.svg`、`data/*.csv` 与 `summary.json`（含移动端响应式样式、全字段 XSS 转义与禁脚本 CSP 头）。
- **`console_ui.py` & `changelog.py`**：公共样式、HTML/URL 安全转义、11 张 CSV 导出（含 `eia_weekly` 剔除 `fetched_at` 与 `eia_steo_vintage`），以及 `〇、近期更新动态` 多日按日倒序分层时间轴（落库 `console_changelog` 含按日 AI 跨源盘面速读与 Action Token 统计，附近 14 日纯内联 SVG Token 趋势图，支持历史快照回填）。
- **`sections/`**：分节渲染模块——`maritime.py`（§一~§四 海峡/港口/TradeNow/异常聚焦）、`grain/`（§五~§六 对华粮食与全球 PSD 库存时钟）、`eastasia/`（§八 东亚外贸晴雨表：韩/台/越，含 `twrevenue.py` §八.2 `#ea-tw-rev` 台股月营收折叠侧写）、`energy/`（§九 `#energy` 纯物理 STEO 主角版，零金融价格噪音：`__init__.py` 顶部纯规则 STEO 物理供需诊断条 + STEO 今明两年/OPEC 余能/OECD 库存(含可用天数)/美国原油 KPI 速览条，`eia.py` 主屏聚焦「预期差修订 + 全史月度趋势 + 全球结构博弈 + 国别归因」：① STEO 跨月修订考古置顶直出 + 参考 §八 韩国 `tenday_lines_chart` 的 6 张按月全史至预测折线图[全球总账 4 张：产量 vs 消费 / 隐含供需差 / OPEC 剩余产能 / OECD 商业库存(附历史区间与可用天数注记)；全球结构博弈 2 张：非 OPEC vs OPEC 供给阵营 / 非 OECD vs OECD 需求重心，历史实盘作起点、右侧阴影标预测区、有跨月快照时叠画上月虚线] + 3 组 16 项重点国家/阵营[OPEC+ 政治弹性(总盘/原油/沙特/伊朗/俄)、非 OPEC 美洲硬增量(总盘/美/加/巴/圭)、需求发达 vs 新兴与美欧中印四巨头]拆解与分国别逐季折叠，并将 ② 美国 EIA 周报全球锚核验[仅保留商业原油可用天数/产量/净进口/SPR 4 项，已去除库欣/汽柴油/炼厂开工等本土噪音]整体收入底部折叠区，海运油轮直连 §一/§二不重复铺表；全子块独立 try/except，渲染前与失败时均清理 `eia_*.svg`/`curve_*.svg` 杜绝孤儿图）、`signals.py`（§七 事件与乌债、§十 `#s10` 发布状态时钟、公告文本腿状态表与备注标注进度；旧锚点 `s9` 保留兼容）。
- **`charts.py` / `indicators.py` / `krzh.py` + `krzh_dict.json` + `company_segment_map.json`**：纯标准库 SVG 绘图（含 `seasonal_band_chart` 5 年同周 min–max 季节带）、滚动均值/季节分位计算、韩/越中译词典与台股 56 家电子细分映射表。
- **`summary.py` & `scripts/accept.sh`**：结构化观测摘要 `summary.json` 导出（`energy` 块含 `regime_verdict` / `steo_global_balance_mmbd` / `steo_history_annual` / `steo_rev_balance_mmbd` / `steo_opec_spare_mmbd` / `steo_oecd_stocks_mmb` / `steo_oecd_next_mmb` / `steo_countries` / `crude_ex_spr_days` / `crude_prod_mmbd` / `spr_mmb` 等纯物理数值口径）与生成结果基线验收脚本。
