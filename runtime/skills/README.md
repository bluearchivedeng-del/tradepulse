# tradepulse 技能包说明

`runtime/skills/` 按业务域划分为 **15 个自包含技能目录**（10 个数据源域技能 + 5 个公共支撑技能），每个目录包含面向 Agent/模型的标准 `SKILL.md` 及对应源码。`tp/` 作为按需懒加载装载器，暴露全部 16 个运行时采集装载名（`tp.<装载名>`）。

## 技能目录

| 技能 | 子模块 / 装载名 | 职责 |
|---|---|---|
| `src-portwatch` | `collector.py` (`portwatch`) / `tradenow.py` (`tradenow`) | IMF PortWatch 海峡通行、中国港口日度与国别月度物量（共享 ArcGIS 通道） |
| `src-usda` | `psd.py` (`usda`) / `fgis.py` (`context`) / `esr.py` (`exportsales`) | USDA PSD/WASDE 供需与版本快照、FGIS 周度检验、FAS ESR 周度签约 |
| `src-freight` | `collector.py` (`freight`) | 新浪财经宏观库航贸运价指数（BCI/BSI/BDI/BCTI/BDTI） |
| `src-ukrbonds` | `collector.py` (`ukrbonds`) | Onvista (斯图加特) 乌克兰主权债日频收盘价 |
| `src-newswatch` | `collector.py` (`newswatch`) | Google News RSS 出口政策事件哨兵与标题翻译 |
| `src-korea` | `customs.py` (`koreacustoms`) / `kcs.py` (`koreakcs`) | 韩国外贸双腿：关税厅旬报原文抓取、KCS 门户 HS6/品目/国别月报 |
| `src-taiwan` | `monthly.py` (`taiwan`) / `items.py` (`taiwanitem`) | 台湾财政部(MOF) Table 2 月度总量与 Table 6–9 品目/伙伴表（共享枢纽页与 ODS 通道） |
| `src-vietnam` | `monthly.py` (`vietnam`) / `fast.py` (`vnfast`) | 越南统计总局(NSO) E01/E02/E04–E07 终值表与越语站 M+6 快报原文抓取 |
| `src-twse` | `collector.py` (`twse`) | 台湾证交所(TWSE)公开资讯观测站上市/上柜全市场月营收面板（供 §八.2 台股侧写与营收说明文本挖掘） |
| `src-china` | `bulletin.py` (`chinacustoms`) | 中国海关总署(GACC)英文网「统计月报」：总值、国别、HS 章、重点商品量值与 44 主要伙伴×HS 章（美元值不做汇率换算；供中国视角的粮食/能源/芯片实体流向与两岸·中韩·中越镜像对账） |
| `kernel` | `db.py` / `biffread.py` / `net.py` / `parse.py` | SQLite 数据层、纯标准库 HTTP 与 ODS/BIFF8/HTML 解析 |
| `tp-extract` | `reduce.py` / `engine.py` / `specs.py` / `runner.py` / `twse_labels.py` | 通用公告文本语义提取（HTML→MD 缩减 + 零锚定 LLM 盲提 + 三道硬守门）与台股月营收备注增量批量标注（`twse_remarks`，`orchestrator` + `skill-runner` 双容器协作） |
| `tp-console` | `reality_console.py` / `console_ui.py` / `changelog.py` / `sections/*`（含 `eastasia`）/ `summary.py` / `charts.py` / `indicators.py` / `krzh.py` + `krzh_dict.json` / `scripts/accept.sh` | 贸易现实控制台（九节）静态页面、多日更新日志、SVG 图表、CSV、`summary.json` 结构化摘要导出与基线验收 |
| `tp-collect` | `collectors.md` / `scripts/run_one.py` | 16 个现役采集器速查表（与 `src/registry.py` 同步校验）与单源手工调试脚本 |
| `tp-verify` | `verifier.py` | 跨模块确定性数据守门与控制台徽章刷新（无密钥，→ `cross_verify` + `verify_report.json`） |
