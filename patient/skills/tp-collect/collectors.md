# 采集器速查表(细节判例见各源技能 collector.py docstring,本表只做定位)

代码随技能存放(2026-11-07):每个采集器一个源技能 `skills/src-*/`(SKILL.md 剧本 + collector.py 代码),经 `tp/__init__.py` 装载器以 `tp.<装载名>` 供 main.py/生成器 import。**修码=进对应技能文件夹。**

## 存活采集器(8 个,全部为控制台消费)

| 源技能(装载名) | 源·端点(主机) | 落表 | 特殊注意 |
|---|---|---|---|
| src-portwatch(portwatch) | IMF PortWatch(services9.arcgis.com,ArcGIS REST) | chokepoints_daily, ports_daily, ports_meta | 免 key;增量/回填分道(合并单查+升序遇错即停+8 次指数重试,429/499 网关硬错按 Retry-After 再试 1 次即停 / 小块防深分页 offset>1 万 400);**499 Token Required/429 配额(request units)=上游网关硬错,配额可被他人占满,本侧无修复动作,次日重叠窗自愈**(11-07/11-17/11-24 判例);层隔离;**探测上游必须用 config 真实 portid** |
| src-tradenow(tradenow) | IMF TradeNow(复用 portwatch 的 ArcGIS 工具) | wto_monthly(TN_ 前缀) | 月度,全量覆盖式;跨技能 import tp.portwatch |
| src-usda(usda) | USDA PSD(apps.fas.usda.gov) | psd_annual, psd_vintage, circular_issue | 月更;**vintage 双触发快照勿断**;接新品种必回读 commodity 名实值(橄榄油判例);circular=HEAD 判新外链制(2026-11-19) |
| src-fgis(context) | FGIS 出口检验(fgisonline.ams.usda.gov CY{年}.csv) | fgis_weekly | 周一覆盖更新、滞后约 4 天;双守卫(表头列位 0/8/14 + 完整周数);云机房时通时断先重跑 |
| src-esr(exportsales) | USDA FAS ESR(api.fas.usda.gov,key .env→config→DEMO_KEY)+ newsroom 日度大单 | esr_weekly, esr_daily | 周四发布当日可得;429 递增退避+断点续跑仅限 backfill;负净签约=洗船;未知目的地 9990 |
| src-ukrbonds(ukrbonds) | MI 图表端点(businessinsider.com Chart_GetChartData,**需代理**) | bond_daily | 现役独腿=run_mi 交易日收盘(D 后缀序列,全量覆盖幂等,2030B 待查);端点判例=docs 附录 C MI 条目;EAVEX 周频腿 2026-11-11 停采删除(git 可考,复活=恢复 run 一族+接线+start 键) |
| src-freight(freight) | 新浪财经宏观库(quotes.sina.cn vMacExcle.php,**直连免 key**) | freight_daily | 航贸运价五指数 BCI/BSI/BDI/BCTI/BDTI,2006 起日度全量幂等;油轮双指数与海峡 AIS 并读(§一),干散三兄弟补粮食船型维度;判例=SKILL.md(jsonp 接口有防盗链勿用;东财 BDTI 镜像禁源勿参考) |
| src-newswatch(newswatch) | Google News RSS + clients5 翻译(备胎 MyMemory) | news_event | **本机必须代理** https_proxy=http://127.0.0.1:7897;三道去噪;窗口 config days=5 |

公共件(kernel/tp-console 技能,勿当断源排查):`skills/kernel/db.py`(连接/upsert/新鲜度)、`skills/tp-console/indicators.py`(分位/状态灯)、`skills/tp-console/charts.py`(图表件)、`skills/tp-console/report.py`(仅存控制台所需函数)。

## 停采档案(代码在 git 历史;数据已于 2026-11-06 清库,快照 data/backup/db-20261106b.gz)

grainprices(CBOT/大商所期货)· intlprices(米价四源)· eucereals(欧盟谷价)· fx · cot(CFTC 持仓)· weather(NASA POWER)· comtrade · comexstat(BR2CN_ 吨序列,11-04 复活→11-05 随§六巴西腿撤销停采,模块文件 11-06 删除)· dbnomics(WTO 美元)· fao · giews · sovrates · disruptions(GDACS)· market(Yahoo v8/FRO 油轮运价股价代理,2026-11-22 随失真判定撤销退役,归档 backup/retire-fro-*.tar.gz)· context 的 ONI 腿。
**例外**:`freight_daily`(旧东财 BDI 族 6 指数+HARPEX)2026-11-12 东财禁源整表清库——**2026-11-22 新浪源复活出册**(src-freight,见存活表);`wto_monthly` 内冻结遗留序列(SOV_/FAO_ 等)已清。

**复活判例**:git 恢复 src-* 技能文件夹 → `tp/__init__.py` _SOURCES 行 → main.py 接线(backfill+collect)→ config 补键 → kernel/db.py SCHEMA+freshness → (若复活页面)生成器块+§八源状态表登记+docs/接口复现手册.md 登记;已清库的源还须重回填历史。
