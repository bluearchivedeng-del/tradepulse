# 采集器速查表

全部 21 个现役采集器按业务域组织于 `skills/src-*/`（14 个数据源域目录），经 `tp/__init__.py` 以 `tp.<装载名>` 暴露给采集与控制台生成流程；其中 4 条公告文本腿（`koreacustoms`、`vnfast`、`iea_omr`、`opec_momr`）仅负责把网页去脚本原文写入 `text_archive`，语义提取落业务表由独立技能 `tp-extract` 完成。

## 现役采集器（21 个）

| 源技能(装载名) | 源·端点(主机) | 落表 | 关键约束与注意事项 |
|---|---|---|---|
| src-portwatch(portwatch) | IMF PortWatch (`services9.arcgis.com`, ArcGIS REST) | `chokepoints_daily`, `ports_daily`, `ports_meta` | 免 Key；增量合并单查 + 12 天重叠窗 + 升序遇错即停，回填小块分页防深分页 `offset > 10000` 报 400；`499 Token Required` 与 `429 request units` 属上游网关硬错，按 `Retry-After` 重试 1 次即停、由次日重叠窗自愈；探测港口层须使用 `config.json` 真实 `portid` |
| src-portwatch(tradenow) | IMF TradeNow (`services9.arcgis.com`, 复用 `tp.portwatch`) | `wto_monthly`（`TN_` 前缀） | 月度发布（滞后 3–4 周），全量覆盖幂等写入；同域复用 `tp.portwatch` |
| src-usda(usda) | USDA PSD (`apps.fas.usda.gov`) | `psd_annual`, `psd_vintage`, `circular_issue` | 月更（WASDE 10–12 日）；`psd_vintage` 双触发归档不可中断；新增品种须校验响应中的 `commodity` 实名；`circular_issue` 采用 `HEAD` 校验 `Last-Modified` 的外链模式 |
| src-usda(context) | USDA FGIS 出口检验 (`fgisonline.ams.usda.gov/ExportGrainReport/CY{年}.csv`) | `fgis_weekly` | 周度（周四截止、周一更新，滞后约 4 天）；内置表头列位（0/8/14）与完整周数双守卫；上游偶发抖动时重试优先 |
| src-usda(exportsales) | USDA FAS ESR (`api.fas.usda.gov`, Key 优先 环境变量 → `.env` → `DEMO_KEY`) | `esr_weekly` | 周报周四发布当日可得；429 递增退避（`DEMO_KEY` 429 快断），作物年断点续跑仅限 `backfill` 模式；负净签约代表洗船；`country_code` 5700=中国、9990=未知目的地 |
| src-ukrbonds(ukrbonds) | Onvista 公共快照接口 (`api.onvista.de`, `/api/v1/bonds/ISIN:{isin}/snapshot`) | `bond_daily` | 入口为 `run_onvista`（`UKRBOND_*D` 日频收盘序列，优先 BTP 斯图加特日终定价，单次覆盖近 2 交易日幂等写入）；勿触碰带 WAF 挑战的历史接口；受限网络可选代理 |
| src-freight(freight) | 新浪财经宏观库 (`quotes.sina.cn/mac/view/vMacExcle.php`, 免 Key) | `freight_daily` | 航贸运价五指数（BCI/BSI/BDI/BCTI/BDTI）日度全量幂等；端点拼写为 `vMacExcle.php`、GBK 编码；勿使用需 Referer 的 jsonp 接口，勿引入受限镜像源 |
| src-newswatch(newswatch) | Google News RSS (`news.google.com`) + 标题翻译 | `news_event` | 受限网络环境需代理；域名白名单 + 品种词 + 时间窗三道去噪；滚动窗口 `days=5` |
| src-korea(koreacustoms) | 韩国关税厅新闻列表 (`www.customs.go.kr`, `bbsId=1362`) | `text_archive`（→ `tp-extract` 写 `korea_flash`、`korea_verify`） | 旬度发布；详情页 `nttSnUrl` 令牌每篇不同只能取自当次列表页；0.5s+ 间隔防 reset；采集器仅留档去脚本原文，提数由 `tp-extract` 完成，跨表守门由 `tp-verify` 执行 |
| src-korea(koreakcs) | 韩国关税统计门户 (`tradedata.go.kr`, 匿名直连) | `korea_kcs_monthly`, `korea_kcs_item`, `korea_kcs_partner` | 先 GET `/cts/index.do` 取会话 cookie 再 POST；显式直连不走代理；성질별 仅采 `lvl=3`、分国别采 17 核心码；增量 4 个月滑窗，2–3 月逢周一及 1/15 日回刷上年修订 |
| src-taiwan(taiwan) | 台湾财政部 (`www.mof.gov.tw` 枢纽页 + `service.mof.gov.tw` 月表静态文件，Table 2 `.ods`) | `partner_monthly`（TW） | 受限网络环境需代理（跟随环境变量）；月度 7-8 日发布；一律解析 `.ods`；增量=最新月起 3 个月 + service 域直链兜底；`tw_verify` 徽章由 `tp-verify` 跨表对账写入 |
| src-taiwan(taiwanitem) | 台湾财政部 (`www.mof.gov.tw` / `service.mof.gov.tw`，Table 6-9 `.ods`) | `tw_item`, `tw_item_partner` | 受限网络环境需代理；品目标签须 `.itertext()` 深取；伙伴表仅落控制台消费的 `CHN`/`USA`；`Total` 行=对数锚 |
| src-vietnam(vietnam) | 越南统计总局 (`www.nso.gov.vn`, E01/E02/E04-E07 `.xls`) | `partner_monthly`, `vn_item_monthly` | 月末当天发布初步值；BIFF8 `.xls` 走 `tp.biffread` 纯标准库解析；跳过零消费 E03，品目表仅落 `WORLD`/`China, PR`/`United States`；动态发现年度帖，4–12 月跳过已定稿上年 |
| src-vietnam(vnfast) | 越南统计总局越语站 (`www.nso.gov.vn`, 社会经济快报) | `text_archive`（→ `tp-extract` 写 `vn_fast_monthly`, `partner_monthly`） | M+6 天快报原文留档（含老帖按库内 URL 自愈补档）；增量仅拉缺月+近 2 月且原文未变时保留已缩减 MD；1–2 月发布的 12 月/四季度报自动回退上年；提取与 `basis='fast'` 补位由 `tp-extract` 完成 |
| src-twse(twse) | 台湾证交所公开资讯观测站 (`mopsov.twse.com.tw`, 旧版静态入口 t21sc03 月营收表 4 页) | `tw_revenue_monthly`（→ `tp-extract` 增量标注 `tw_remark_labels`） | 直连可用；法定次月 10 日前申报、11 日起可得；上市/上柜 × 本国/外国企业 4 页整月原子落库(任一页失败或『查無資料』空页即整月跳过)；增量=最近 6 个月窗口内缺月+近 3 个月回刷吸收迟到申报/修订(2026-12-18 全量历史已随库迁移就位)；cp950 解码；落库后自动触发 `twse_remarks` 增量标注未命中缓存的新备注 |
| src-eia(eia) | 美国 EIA Open Data API v2 (`api.eia.gov/v2/`，Key 仅经 `X-Api-Key` 请求头传递、绝不拼入 URL) | `eia_weekly`, `eia_steo`, `eia_steo_vintage` | 周报周五截止、石油周三/天然气周四 10:30 ET 发布(UTC 次日晨跑可见)；STEO 月度 7–13 日 12:00 ET 发布；增量=最近 16 周/36 个月，`backfill` 自 2016-01-01/2021-01 起全史；**UA 须为 `Python-urllib/` 前缀**(Akamai 仅放行已知 HTTP 库前缀 UA 的带有效 Key 请求)；须显式 `sort[0][column]=period` 升序(默认排序非时间序)+`data[]=value`；周报 `units`/STEO `unit` 与 `config.json` 预期不符即拒写；`eia_steo_vintage` 双触发(月首基线+数值变更)不可中断；未配 Key 打印中性日志跳过 |
| src-oil(iea_omr) | IEA《Oil Market Report》月报 (`www.iea.org/reports/oil-market-report-<月份>-<年>`) | `text_archive`（→ `tp-extract` 写 `oil_balance_snapshot`） | 月度约 10–15 日发布，期号=发布月；**源站在 Cloudflare 人机验证后**：首选投喂箱 `runtime/data/inbox/oil/iea_omr-YYYY-MM.txt`（人工存页面正文，按原文 sha256 去重）；到了发布日且该期未留档时逢周一/周四以如实 UA 单次请求，被拦即中性跳过（不伪装浏览器/不点验证控件/不走代理绕过）；文件名不合规一律忽略不猜期号 |
| src-oil(opec_momr) | OPEC《Monthly Oil Market Report》月报 (`www.opec.org/monthly-oil-market-report.html`，与 `iea_omr` 共用 `src-oil/reports.py`，另一入口 `run_opec_momr`) | `text_archive`（→ `tp-extract` 写 `oil_balance_snapshot`） | 月度约 10–15 日发布，期号=发布月；取数通道、投喂箱命名与降级口径同 `iea_omr`；两源各占独立主机组，互不影响 |
| src-jodi(jodi) | JODI-Oil 世界数据库 (`www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/primary/`，免注册直连) | `jodi_stocks` | 月度，各国上报滞后 1–2 月；39 观察国原油期末库存（`CLOSTLV`，只认 `KBBL`）+ 中国隐含平衡流向（`INDPROD`/`TOTIMPSB`/`REFINOBS`，只认 `KBD`，供现算中国隐含补库）；**严禁采集 `CONVBBL`**（桶/吨密度因子）；`..`/`-`/`x` 缺失标记不落库；增量 1–4 月覆写 `[上年, 当年]`（年初当年文件未上线优雅跳过），`backfill` 自 2015 年起 |
| src-paj(paj) | 日本石油连盟石連週報 (`stats.paj.gr.jp`，免费公开同意通道：GET 同意页取 token → POST `accept_guidelines` → `/jp/pub`) | `paj_weekly` | 周度：対象周周日至周六截止、下周二发布、免费版次日正午；原油周末库存（kl，不含洋上在库）/处理量/常压蒸馏实稼働率/半制品+装置原料计；成品油库存 2026 年起源方暂停推估（n.a.）属预期；免费区仅回看最近 3 周；页面 Shift-JIS（跨年周省略年份自动 +1 年防倒退）；0 行写入即抛错 |
| src-oilcurve(oilcurve) | 新浪外盘期货分月合约 (`hq.sinajs.cn/list=hf_OIL{YYMM},hf_CL{YYMM}`，免 Key 须 `Referer: finance.sina.com.cn`) | `oil_curve_daily` | 交易日行情：布伦特（OIL）/WTI（CL）自下月起连续 13 个合约月（保底过滤刚到期合约后仍有 M1–M12）；**过期防护**——已到期合约仍返回过期收盘，报价日期距今 >`max_quote_lag_days`（默认 10 天）即跳过；GBK 解码；月差（M1−M2/M1−M6 按真实历差）与 Brent−WTI 由渲染端现算不落库；与 `freight` 同为新浪源但主机不同，独立主机组 |

公共支撑技能位于 `skills/kernel/`（`db.py`、`biffread.py`、`net.py`、`parse.py`）、`skills/tp-extract/`（通用公告语义提取）、`skills/tp-verify/`（确定性跨表守门）与 `skills/tp-console/`（`indicators.py`、`charts.py`、`krzh.py` 等），不属于数据源采集器。

## 停采档案

comexstat · comtrade · cot · dbnomics · disruptions · eucereals · fao · fx · giews · grainprices · intlprices · koreahs · koreamotie · koreaten · market · sovrates · weather
