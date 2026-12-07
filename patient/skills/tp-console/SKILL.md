---
name: tp-console
description: trade-pulse 贸易现实控制台（reality_console/index.html，九节）生成与基线验证技能。当需要重新生成控制台、排查页面缺数或显示异常、或修改 reality_console.py / sections/（含 eastasia）/ charts.py / config.json 后回归核对时使用。
---

# tp-console：控制台生成与验收

本技能负责生成静态产物 `reality_console/index.html`（含 `charts/*.svg` 图表与 `data/*.csv` 原始数据导出，目录默认不入库）。编排入口 `reality_console.py`、公共 UI/导出件 `console_ui.py`、章节模块 `sections/{maritime,grain,signals,eastasia/}.py`、结构化摘要导出 `summary.py`（产出 `summary.json` 供后续 AI 分析报告消费）以及 `charts.py`、`indicators.py`、`krzh.py` + `krzh_dict.json`（韩/越中译词典）均位于本目录，底层数据库访问由 `skills/kernel/db.py` 提供。§九 东亚外贸晴雨表由章节包 `sections/eastasia/`（common/korea/twvn）生成，对外仅暴露 `EASTASIA_CSS` 与 `render_section(conn, cfg, charts_dir)`。

## 第 1 步：生成与预览

```bash
python3 skills/tp-console/reality_console.py
# 输出 reality_console/index.html + charts/*.svg + data/*.csv（10 张现役表导出）
```

本地预览：

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory reality_console
# 浏览器访问 http://127.0.0.1:8642/
```

## 第 2 步：基线验收（修改生成器、图表或配置后）

```bash
bash skills/tp-console/scripts/accept.sh
```

验收协议检查三项指标：

1. **时间戳归零后 HTML 逐字节对比**：数据未变更时无预期外差异；存在差异时每段变更均须对应明确意图。
2. **图表完整性**：无孤儿图表、无缺失引用。
3. **CSV 稳定性**：连续两次导出的哈希完全一致（全部导出查询须带主键 `ORDER BY`）。

## 第 3 步：章节 ↔ 数据表 ↔ 采集器映射

页面数据停滞或为空时按本表定位责任采集器（转 `tp-collect` 排查）；页面布局或指标计算异常则修改 `reality_console.py` 并运行 `accept.sh`。

| 节 | 内容 | 消费表 | 对应采集器 |
|---|---|---|---|
| 一 | 海峡日度通行（三船型灯）与航贸运价参考子区 | `chokepoints_daily`, `freight_daily` | `portwatch`, `freight` |
| 二 | 中国港口地域观察（中国 72 港，五沿海区域聚合、覆盖率与船型画像） | `ports_daily`, `ports_meta` | `portwatch` |
| 三 | 国别月度物量（13 国 34 序列） | `wto_monthly`（`TN_` 前缀） | `tradenow` |
| 四 | 异常聚焦（§一 / §三 注册的 🔴 极端序列汇总） | 生成期现算 | `portwatch`, `tradenow` |
| 五 | 对华粮食装船（ESR 周度签约 + FGIS 出口检验） | `esr_weekly`, `fgis_weekly` | `exportsales`, `context` |
| 六 | 全球粮食供需与库存时钟（PSD 6 品种 + WASDE 修订考古 + 滚动修订 + 官方报告） | `psd_annual`, `psd_vintage`, `circular_issue` | `usda` |
| 七 | 事件守望哨兵与乌克兰主权债 | `news_event`, `bond_daily` | `newswatch`, `ukrbonds` |
| 八 | 生成时钟与数据源发布状态表 | 各现役表 `MAX(date)` | 全体采集器 |
| 九 | 东亚外贸晴雨表（韩国·台湾·越南） | `korea_flash`, `korea_verify`, `korea_motie`, `korea_kcs_*`, `partner_monthly`, `tw_verify`, `tw_item*`, `vn_item_monthly`, `vn_fast_monthly` | `koreacustoms` / `koreamotie` / `vnfast`（原文→`tp-extract` 提数）, `koreakcs`, `taiwan`, `taiwanitem`, `vietnam`; 徽章由 `tp-extract` & `tp-verify` 维护 |

## 维护约定

- **数据时钟分工**：§一、§二、§四、§五、§七、§八 展示自然最新；§三 按月度物量时钟对齐；§六 按营销年时钟展示。
- **品种列序**：`config.json` 中 `psd` 数组顺序即 §六 矩阵与总表的列序。
- **图表命名**：全部 SVG 统一输出至 `reality_console/charts/`，命名规范为 `{节区码}_{主体}[_变体].svg`（如 `cp`/`cn`/`tn`/`esr`/`fgis`/`ukr`/`ea`，变体 `zoom`/`full`/`6m`）。
- **§九 安全与健壮性约定**：`sections/eastasia/` 内所有查询结果的文本列经 `_EscapedConn` 在 DB 边界统一 HTML 转义（JSON 列逐叶子转义后再序列化），新增查询须走该连接、不得另开原生 `conn`；`reality_console.py` 对 `render_section` 做了故障隔离（§九 异常只降级为提示，不拖垮其余八节）。回归用例见 `tests/test_eastasia_migration.py`（全字段 XSS 探针、半份数据、故障隔离）。
- **自动化调用**：日常生成由顶层 `make daily`（`extractor` 收口）、`make verify`（`verifier` 收口）或 GitHub Actions `daily.yml` 在采集、提取与守门完成后自动触发；独立执行 `tools/daily.sh` 时亦会自动生成。
