# runtime/skills 技能包索引

`runtime/skills/` 包含 14 个纯标准库技能目录（9 个数据源域 + 5 个支撑技能），每目录配 `SKILL.md`；`runtime/tp/__init__.py` 统一懒加载 15 个采集器（`tp.<装载名>`）。

| 技能 | 子模块 / 装载名 | 核心职责 |
|---|---|---|
| `src-portwatch` | `collector.py` (`portwatch`) / `tradenow.py` (`tradenow`) | IMF PortWatch 海峡通行、中国港口日度与国别月度物量 |
| `src-usda` | `psd.py` (`usda`) / `fgis.py` (`context`) / `esr.py` (`exportsales`) | USDA PSD/WASDE 快照、FGIS 周度检验、FAS ESR 周度签约 |
| `src-freight` | `collector.py` (`freight`) | 新浪财经宏观库航贸运价五指数（BCI/BSI/BDI/BCTI/BDTI） |
| `src-ukrbonds` | `collector.py` (`ukrbonds`) | Onvista 乌克兰主权债日频收盘价 |
| `src-newswatch` | `collector.py` (`newswatch`) | Google News RSS 出口政策哨兵与标题翻译 |
| `src-korea` | `customs.py` (`koreacustoms`) / `kcs.py` (`koreakcs`) | 韩国关税厅旬报原文与 KCS 月度品目/国别表 |
| `src-taiwan` | `monthly.py` (`taiwan`) / `items.py` (`taiwanitem`) | 台湾 MOF Table 2 月度总量与 Table 6–9 品目/伙伴表 |
| `src-vietnam` | `monthly.py` (`vietnam`) / `fast.py` (`vnfast`) | 越南 NSO E01/E02/E04–E07 终值表与 M+6 快报原文 |
| `src-twse` | `collector.py` (`twse`) | 台湾证交所上市/上柜全市场月营收与备注面板 |
| `kernel` | `db.py` / `biffread.py` / `net.py` / `parse.py` | SQLite 数据层、纯标准库 HTTP 与 ODS/BIFF8/HTML 解析 |
| `tp-extract` | `reduce.py` / `engine.py` / `specs.py` / `runner.py` / `twse_labels.py` | 公告原文缩减、围栏盲提、硬守门落库与台股备注增量标注 |
| `tp-console` | `reality_console.py` / `console_ui.py` / `changelog.py` / `sections/*` / `summary.py` / `charts.py` / `indicators.py` / `krzh.py` | 9 节静态控制台 HTML、SVG 图表、CSV、`summary.json` 与验收脚本 |
| `tp-collect` | `collectors.md` / `scripts/run_one.py` | 15 个采集器注册清单（与 `src/registry.py` 同步校验）与单源调试脚本 |
| `tp-verify` | `verifier.py` | 跨模块确定性守门（→ `cross_verify` + `verify_report.json`） |
