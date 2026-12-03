# tradepulse 技能包说明

`patient/skills/` 按业务域划分为 **12 个自包含技能目录**（8 个数据源域技能 + 4 个公共支撑技能），每个目录包含面向 Agent/模型的标准 `SKILL.md` 及对应源码。`tp/` 作为按需懒加载装载器，保持全部 15 个运行时采集装载名（`tp.<装载名>`）不变。

## 技能目录

| 技能 | 子模块 / 装载名 | 职责 |
|---|---|---|
| `src-portwatch` | `collector.py` (`portwatch`) / `tradenow.py` (`tradenow`) | IMF PortWatch 海峡通行、中国港口日度与国别月度物量（共享 ArcGIS 通道） |
| `src-usda` | `psd.py` (`usda`) / `fgis.py` (`context`) / `esr.py` (`exportsales`) | USDA PSD/WASDE 供需与版本快照、FGIS 周度检验、FAS ESR 周度签约 |
| `src-freight` | `collector.py` (`freight`) | 新浪财经宏观库航贸运价指数（BCI/BSI/BDI/BCTI/BDTI） |
| `src-ukrbonds` | `collector.py` (`ukrbonds`) | Markets Insider 乌克兰主权债日频收盘价 |
| `src-newswatch` | `collector.py` (`newswatch`) | Google News RSS 出口政策事件哨兵与标题翻译 |
| `src-korea` | `customs.py` (`koreacustoms`) / `motie.py` (`koreamotie`) / `kcs.py` (`koreakcs`) | 韩国外贸三腿：关税厅旬报与验证、MOTIE 20 品目月报、KCS 门户 HS6/品目/国别月报 |
| `src-taiwan` | `monthly.py` (`taiwan`) / `items.py` (`taiwanitem`) | 台湾财政部(MOF) Table 2 月度总量与 Table 6–9 品目/伙伴表（共享枢纽页与 ODS 通道） |
| `src-vietnam` | `monthly.py` (`vietnam`) / `fast.py` (`vnfast`) | 越南统计总局(NSO) E01/E02/E04–E07 终值表与越语站 M+6 快报补位 |
| `kernel` | `db` / `biffread` / `net` / `parse` / `news_verify` | SQLite 数据层（24 张现役表）、纯标准库 HTTP/ODS/BIFF8 解析与 RSS 核验内核 |
| `tp-console` | `reality_console` / `console_ui` / `sections/*` / `eastasia_section` / `summary` / `charts` / `indicators` / `krzh` + `krzh_dict.json` | 贸易现实控制台（九节）静态页面、SVG 图表、CSV 与 `summary.json` 结构化摘要导出 |
| `tp-collect` | `SKILL.md` / `collectors.md` / `scripts/run_one.py` | 断源排障流程、采集器速查表与单源复现脚本 |
| `tp-verify` | `SKILL.md` / `verifier.py` | 控制台后跨模块随机抽样外部交叉验证（Google News RSS → `cross_verify` + `verify_report.json`） |
