# tradepulse 技能包说明

`runtime/skills/` 按业务域划分为 **19 个自包含技能目录**（14 个数据源域技能 + 5 个公共支撑技能），每个目录包含面向 Agent/模型的标准 `SKILL.md` 及对应源码。`tp/` 作为按需懒加载装载器，暴露全部 21 个运行时采集装载名（`tp.<装载名>`）。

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
| `src-eia` | `collector.py` (`eia`) | 美国能源信息署 EIA Open Data API v2：周度石油周报 WPSR/天然气储存周报（13 序列，含 SPR 与原油进口 → `eia_weekly`）+ STEO 全球液态燃料产需、OECD 库存与 OPEC 产量/剩余产能/非 OPEC 产量（6 序列 → `eia_steo` / `eia_steo_vintage`）；需 `EIA_API_KEY`（仅经 `X-Api-Key` 请求头、仅注入 `eia` 子进程），供 §九 能源库存时钟 |
| `src-oil` | `reports.py` (`iea_omr` / `opec_momr`，入口 `run_iea_omr` / `run_opec_momr`) | IEA《Oil Market Report》与 OPEC《Monthly Oil Market Report》月报公开摘要留档（`text_archive`，期号=发布月）。两源站均在 Cloudflare 人机验证后：首选投喂箱 `runtime/data/inbox/oil/<source>-YYYY-MM.txt`（按原文 sha256 去重），到了发布日且未留档时逢周一/周四以如实 UA 单次请求、被拦即中性跳过——不设代理、不伪装浏览器、不点击验证；留档后触发 `tp-extract` 提取为 `oil_balance_snapshot`，供 §九 ④ 三机构供需平衡对照 |
| `src-jodi` | `collector.py` (`jodi`) | JODI-Oil 世界数据库：39 观察国原油期末库存（`CLOSTLV`，只认 `KBBL`）+ 中国隐含平衡流向（`INDPROD`/`TOTIMPSB`/`REFINOBS`，只认 `KBD`，用于现算中国隐含原油补库/去库），免注册直下 annual CSV，供 §九 ⑤ 非 OECD 库存拼图 |
| `src-paj` | `collector.py` (`paj`) | 日本石油连盟（PAJ）石連週報：经免费公开同意通道采集周度原油周末库存/处理量/炼厂稼働率（kl，Shift-JIS），供 §九 ⑥ 亚洲周度锚 |
| `src-oilcurve` | `curve.py` (`oilcurve`) | 新浪外盘期货分月合约（布伦特/WTI 下月起 13 连月，过期合约跳过），渲染端按真实月差现算 M1−M2/M1−M6 月差、升贴水与 Brent−WTI 价差，供 §九 ⑦ 期货隐含库存 |
| `kernel` | `db.py` / `biffread.py` / `net.py` / `parse.py` | SQLite 数据层、纯标准库 HTTP 与 ODS/BIFF8/HTML 解析 |
| `tp-extract` | `reduce.py` / `engine.py` / `specs.py` / `runner.py` / `twse_labels.py` | 通用公告文本语义提取（HTML→MD 缩减 + 零锚定 LLM 盲提 + 三道硬守门 + 可选引文复核钩子与原文摘录型字段；现役源 `korea_flash` / `vnfast` / `iea_omr` / `opec_momr`）与台股月营收备注增量批量标注（`twse_remarks`，`orchestrator` + `skill-runner` 双容器协作） |
| `tp-console` | `reality_console.py` / `console_ui.py` / `changelog.py` / `sections/*`（含 `eastasia` / `energy`）/ `summary.py` / `charts.py` / `indicators.py` / `krzh.py` + `krzh_dict.json` / `scripts/accept.sh` | 贸易现实控制台（十节）静态页面、多日更新日志、SVG 图表、CSV、`summary.json` 结构化摘要导出与基线验收 |
| `tp-collect` | `collectors.md` / `scripts/run_one.py` | 21 个现役采集器速查表（与 `src/registry.py` 同步校验）与单源手工调试脚本 |
| `tp-verify` | `verifier.py` | 跨模块确定性数据守门（含 `eia`、`oil_consensus`、`jodi`、`paj`、`oilcurve` 等 11 项守门）与控制台徽章刷新（无密钥，→ `cross_verify` + `verify_report.json`） |
