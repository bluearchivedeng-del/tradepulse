# 采集器速查表

全部 16 个现役采集器按业务域组织于 `skills/src-*/`（10 个数据源域目录），经 `tp/__init__.py` 以 `tp.<装载名>` 暴露给采集与控制台生成流程；其中 2 条公告文本腿（`koreacustoms`、`vnfast`）仅负责抓网页去脚本原文写入 `text_archive`，语义提取落业务表由独立技能 `tp-extract` 完成。

## 现役采集器（16 个）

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
| src-twse(twse) | 台湾证交所公开资讯观测站 (`mopsov.twse.com.tw`, 旧版静态入口 t21sc03 月营收表 4 页) | `tw_revenue_monthly`（→ `tp-extract` 增量标注 `tw_remark_labels`） | 直连可用；法定次月 10 日前申报、11 日起可得（每月 15 日与 2 月 18 日春节顺延自动回刷一次吸收迟报与修订）；上市/上柜 × 本国/外国企业 4 页整月原子落库(任一页失败或『查無資料』空页即整月跳过)；增量=最近 6 个月窗口内缺月+近 3 个月回刷(2026-12-18 全量历史已随库迁移就位)；cp950 解码；落库后自动触发 `twse_remarks` 增量标注未命中缓存的新备注 |
| src-china(chinacustoms) | 中国海关总署英文网统计月报 (`english.customs.gov.cn/statics/report/monthly.html`，仅 HTTP：HTTPS 证书与域名不匹配) | `partner_monthly`（CN）, `cn_partner_monthly`, `cn_hs2_monthly`, `cn_sitc_monthly`, `cn_regime_monthly`, `cn_enttype_monthly`, `cn_location_monthly`, `cn_district_monthly`, `cn_area_monthly`, `cn_fie_monthly`, `cn_commodity_monthly`, `cn_commodity_regime_monthly`, `cn_partner_hs_monthly`, `cn_annual`, `cn_bulletin_issue` | 直连可用；每期 19 页(年度/月度总值、国别、SITC、HS、监管方式、企业类型×监管方式、所在地×2、关区、特殊区域、外资企业、重点商品×2、44 伙伴×HS×2、重点商品×监管方式×2)；次月 6-22 日发布(近月多为 18-22 日)；数据月以各表标题月份多数为准(目录页年份只用于选页)；金额为公报美元值(源表千美元×1000)不做汇率换算；总量取最新一期总值表(含历史月修订)、分项为各月首发布值；2019–2025 年版式按列数自适应(1 月页多带累计列、前导空占位、脚注标记、多行表头)；国别旧译名/监管方式大小写笔误/省名笔误归一；跨表守门(各维度 TOTAL 互证、企业类型·外资·伙伴×HS·商品名重合)不过即整月不落库，官方空页/目录误链/表头残缺且数值错位的残页只跳过该表并记入 `cn_bulletin_issue`；官网缺口 2020-01(当年 1-2 月合并)、2024-09/10 |

公共支撑技能位于 `skills/kernel/`（`db.py`、`biffread.py`、`net.py`、`parse.py`）、`skills/tp-extract/`（通用公告语义提取）、`skills/tp-verify/`（确定性跨表守门）与 `skills/tp-console/`（`indicators.py`、`charts.py`、`krzh.py` 等），不属于数据源采集器。

## 停采档案

comexstat · comtrade · cot · dbnomics · disruptions · eucereals · fao · fx · giews · grainprices · intlprices · koreahs · koreamotie · koreaten · market · sovrates · weather
