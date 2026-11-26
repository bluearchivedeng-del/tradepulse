# 采集器速查表

每个数据源由独立技能目录 `skills/src-*/` 承载（`SKILL.md` 规格 + `collector.py` 实现），经 `tp/__init__.py` 以 `tp.<装载名>` 暴露给采集与控制台生成流程。

## 现役采集器（8 个）

| 源技能(装载名) | 源·端点(主机) | 落表 | 关键约束与注意事项 |
|---|---|---|---|
| src-portwatch(portwatch) | IMF PortWatch (`services9.arcgis.com`, ArcGIS REST) | `chokepoints_daily`, `ports_daily`, `ports_meta` | 免 Key；增量合并单查 + 12 天重叠窗 + 升序遇错即停，回填小块分页防深分页 `offset > 10000` 报 400；`499 Token Required` 与 `429 request units` 属上游网关硬错，按 `Retry-After` 重试 1 次即停、由次日重叠窗自愈；探测港口层须使用 `config.json` 真实 `portid` |
| src-tradenow(tradenow) | IMF TradeNow (`services9.arcgis.com`, 复用 `tp.portwatch`) | `wto_monthly`（`TN_` 前缀） | 月度发布（滞后 3–4 周），全量覆盖幂等写入；跨技能 `import tp.portwatch` |
| src-usda(usda) | USDA PSD (`apps.fas.usda.gov`) | `psd_annual`, `psd_vintage`, `circular_issue` | 月更（WASDE 10–12 日）；`psd_vintage` 双触发归档不可中断；新增品种须校验响应中的 `commodity` 实名；`circular_issue` 采用 `HEAD` 校验 `Last-Modified` 的外链模式 |
| src-fgis(context) | USDA FGIS 出口检验 (`fgisonline.ams.usda.gov/ExportGrainReport/CY{年}.csv`) | `fgis_weekly` | 周度（周四截止、周一更新，滞后约 4 天）；内置表头列位（0/8/14）与完整周数双守卫；上游偶发抖动时重试优先 |
| src-esr(exportsales) | USDA FAS ESR (`api.fas.usda.gov`, Key 优先 `.env` → `config` → `DEMO_KEY`) + newsroom 日度大单 | `esr_weekly`, `esr_daily` | 周报周四发布当日可得；429 递增退避，作物年断点续跑仅限 `backfill` 模式；负净签约代表洗船；`country_code` 5700=中国、9990=未知目的地；newsroom 需完整浏览器三件套请求头 |
| src-ukrbonds(ukrbonds) | Markets Insider 图表端点 (`markets.businessinsider.com`, `Chart_GetChartData`) | `bond_daily` | 入口为 `run_mi`（`UKRBOND_*D` 日频收盘序列，全量覆盖幂等）；受限网络环境需代理 |
| src-freight(freight) | 新浪财经宏观库 (`quotes.sina.cn/mac/view/vMacExcle.php`, 免 Key) | `freight_daily` | 航贸运价五指数（BCI/BSI/BDI/BCTI/BDTI）日度全量幂等；端点拼写为 `vMacExcle.php`、GBK 编码；勿使用需 Referer 的 jsonp 接口，勿引入受限镜像源 |
| src-newswatch(newswatch) | Google News RSS (`news.google.com`) + 标题翻译 | `news_event` | 受限网络环境需代理；域名白名单 + 品种词 + 时间窗三道去噪；滚动窗口 `days=5` |

公共组件位于 `skills/kernel/db.py` 与 `skills/tp-console/`（`indicators.py`、`charts.py`、`report.py`），不属于数据源采集器。

## 停采档案

comexstat · comtrade · cot · dbnomics · disruptions · eucereals · fao · fx · giews · grainprices · intlprices · market · sovrates · weather
