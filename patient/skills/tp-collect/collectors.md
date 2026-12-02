# 采集器速查表

每个数据源由独立技能目录 `skills/src-*/` 承载（`SKILL.md` 规格 + `collector.py` 实现），经 `tp/__init__.py` 以 `tp.<装载名>` 暴露给采集与控制台生成流程。

## 现役采集器（15 个）

| 源技能(装载名) | 源·端点(主机) | 落表 | 关键约束与注意事项 |
|---|---|---|---|
| src-portwatch(portwatch) | IMF PortWatch (`services9.arcgis.com`, ArcGIS REST) | `chokepoints_daily`, `ports_daily`, `ports_meta` | 免 Key；增量合并单查 + 12 天重叠窗 + 升序遇错即停，回填小块分页防深分页 `offset > 10000` 报 400；`499 Token Required` 与 `429 request units` 属上游网关硬错，按 `Retry-After` 重试 1 次即停、由次日重叠窗自愈；探测港口层须使用 `config.json` 真实 `portid` |
| src-tradenow(tradenow) | IMF TradeNow (`services9.arcgis.com`, 复用 `tp.portwatch`) | `wto_monthly`（`TN_` 前缀） | 月度发布（滞后 3–4 周），全量覆盖幂等写入；跨技能 `import tp.portwatch` |
| src-usda(usda) | USDA PSD (`apps.fas.usda.gov`) | `psd_annual`, `psd_vintage`, `circular_issue` | 月更（WASDE 10–12 日）；`psd_vintage` 双触发归档不可中断；新增品种须校验响应中的 `commodity` 实名；`circular_issue` 采用 `HEAD` 校验 `Last-Modified` 的外链模式 |
| src-fgis(context) | USDA FGIS 出口检验 (`fgisonline.ams.usda.gov/ExportGrainReport/CY{年}.csv`) | `fgis_weekly` | 周度（周四截止、周一更新，滞后约 4 天）；内置表头列位（0/8/14）与完整周数双守卫；上游偶发抖动时重试优先 |
| src-esr(exportsales) | USDA FAS ESR (`api.fas.usda.gov`, Key 优先 `.env` → `config` → `DEMO_KEY`) | `esr_weekly` | 周报周四发布当日可得；429 递增退避（`DEMO_KEY` 429 快断），作物年断点续跑仅限 `backfill` 模式；负净签约代表洗船；`country_code` 5700=中国、9990=未知目的地 |
| src-ukrbonds(ukrbonds) | Markets Insider 图表端点 (`markets.businessinsider.com`, `Chart_GetChartData`) | `bond_daily` | 入口为 `run_mi`（`UKRBOND_*D` 日频收盘序列，全量覆盖幂等）；受限网络环境需代理 |
| src-freight(freight) | 新浪财经宏观库 (`quotes.sina.cn/mac/view/vMacExcle.php`, 免 Key) | `freight_daily` | 航贸运价五指数（BCI/BSI/BDI/BCTI/BDTI）日度全量幂等；端点拼写为 `vMacExcle.php`、GBK 编码；勿使用需 Referer 的 jsonp 接口，勿引入受限镜像源 |
| src-newswatch(newswatch) | Google News RSS (`news.google.com`) + 标题翻译 | `news_event` | 受限网络环境需代理；域名白名单 + 品种词 + 时间窗三道去噪；滚动窗口 `days=5` |
| src-koreacustoms(koreacustoms) | 韩国关税厅新闻列表 (`www.customs.go.kr`, `bbsId=1362`) + Google News 外部验证 | `korea_flash`, `korea_verify` | 旬度发布；详情页 `nttSnUrl` 令牌每篇不同只能取自当次列表页；0.5s+ 间隔防 reset；Google News 验证直连失败按 `koreacustoms.proxy`/环境代理重试 |
| src-koreamotie(koreamotie) | 韩国产业通商资源部 (`www.motir.go.kr`) | `korea_motie` | 月度发布；仅解析控制台消费的 20 品目出口（`kind='item'`）；增量翻页由 `pages_per_increment`（默认 3 页）控制 |
| src-koreakcs(koreakcs) | 韩国关税统计门户 (`tradedata.go.kr`, 匿名直连) | `korea_kcs_monthly`, `korea_kcs_item`, `korea_kcs_partner` | 先 GET `/cts/index.do` 取会话 cookie 再 POST；显式直连不走代理；성질별 仅采 `lvl=3`、分国别采 17 核心码；增量 4 个月滑窗，2–3 月逢周一及 1/15 日回刷上年修订 |
| src-taiwan(taiwan) | 台湾财政部 (`www.mof.gov.tw` 枢纽页 + `service.mof.gov.tw` 月表静态文件，Table 2 `.ods`) | `partner_monthly`（TW），`tw_verify` | 受限网络环境需代理（`taiwan.proxy` 留空=跟随环境变量）；月度 7-8 日发布；一律解析 `.ods`；增量=最新月起 3 个月 + service 域直链兜底；外部验证复用 `kernel/news_verify` 引擎 |
| src-taiwanitem(taiwanitem) | 台湾财政部 (`www.mof.gov.tw` / `service.mof.gov.tw`，Table 6-9 `.ods`) | `tw_item`, `tw_item_partner` | 受限网络环境需代理；品目标签须 `.itertext()` 深取；伙伴表仅落控制台消费的 `CHN`/`USA`；`Total` 行=对数锚 |
| src-vietnam(vietnam) | 越南统计总局 (`www.nso.gov.vn`, E01/E02/E04-E07 `.xls`) | `partner_monthly`, `vn_item_monthly` | 月末当天发布初步值；BIFF8 `.xls` 走 `tp.biffread` 纯标准库解析；跳过零消费 E03，品目表仅落 `WORLD`/`China, PR`/`United States`；动态发现年度帖，4–12 月跳过已定稿上年 |
| src-vnfast(vnfast) | 越南统计总局越语站 (`www.nso.gov.vn`, 社会经济快报) | `vn_fast_monthly`, `partner_monthly` | M+6 天快报补位（`extra.basis='fast'`）；增量基于 SQLite 历史档案仅拉缺月+近 2 月；1–2 月发布的 12 月/四季度报自动回退上年 |

公共组件位于 `skills/kernel/`（`db.py`、`biffread.py`、`net.py`、`parse.py`、`news_verify.py`）与 `skills/tp-console/`（`indicators.py`、`charts.py`、`krzh.py`），不属于数据源采集器。

## 停采档案

comexstat · comtrade · cot · dbnomics · disruptions · eucereals · fao · fx · giews · grainprices · intlprices · koreahs · koreaten · market · sovrates · weather
