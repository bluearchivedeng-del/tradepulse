---
name: src-china
description: 中国海关总署(GACC)英文网「统计月报」采集技能：中国视角的月度进出口总值、国别、SITC/HS 构成、海关监管方式、企业类型、所在地、关区、特殊监管区域、外资企业、重点商品量值、44 主要伙伴×HS 章、重点商品×监管方式与 1981 年起年度总值（美元值，不做汇率换算）。
tables: [partner_monthly, cn_partner_monthly, cn_hs2_monthly, cn_sitc_monthly, cn_regime_monthly, cn_enttype_monthly, cn_location_monthly, cn_district_monthly, cn_area_monthly, cn_fie_monthly, cn_commodity_monthly, cn_commodity_regime_monthly, cn_partner_hs_monthly, cn_annual, cn_bulletin_issue]
tags: [中国, 海关总署, GACC, 月报, 国别, HS, SITC, 监管方式, 加工贸易, 企业类型, 外资, 省份, 关区, 特殊区域, 大豆, 原油, 集成电路, china]
---

# src-china

- **`bulletin.py`（`tp.chinacustoms`）**：从海关总署英文网 `http://english.customs.gov.cn/statics/report/monthly.html`（往年归档 `monthly{year}.html`）按数据月抓取当期 19 页公报表，经跨表守门后整月原子写入 `partner_monthly`（`country='CN'`）与下列 `cn_*` 表。回填自 2019-01（`config.json` 的 `chinacustoms.start`）。
- **`viz/`（全量数据浏览器）**：只读浏览上述全部 19 张公报表的本机网页工具（仓库根目录执行 `python3 -I runtime/skills/src-china/viz/serve.py runtime/data/trade_pulse.db 8766`，仅监听 127.0.0.1；数据库以 `mode=ro` 打开，接口仅放行白名单表与列），板块与口径见 `viz/README.md`；不参与采集与编排。

## 表与公报页对应（金额列 `_usd` 为美元 = 源表 US$1,000 ×1000；`_m` 为百万美元原值）

| 表 | 公报表 | 粒度 | 期间口径 |
| --- | --- | --- | --- |
| `partner_monthly`(CN) | (1)B 月度总值 | 月 | 当月值 + 年初累计 + 同比/环比（`extra` JSON，单位 USD_M），近 23 个月序列随每期覆盖 → **修订后**的月度总量。官方同比/环比只跟在**当年**各月行之后，页面上年块（前 12–13 个月）每月仅一行、无同比/环比（`extra` 中为 null；其余月份同比可按当月值自算） |
| `cn_annual` | (1)A 年度总值 | 年（1981–） | 百万美元原值；只保留最新发布期（`release`）一版 |
| `cn_partner_monthly` | (2) 国别/地区 | 伙伴（`kind`=country/group/aggregate，`block` 大洲） | 当月 + 累计 + 同比 |
| `cn_sitc_monthly` | (3) SITC Rev.3 构成 | `lvl` 1=类 G1 初级产品/G2 工业制成品，2=SITC 章，3=两位分章 | 当月 + 累计 + 同比 |
| `cn_hs2_monthly` | (4) HS 构成 | `lvl` 1=类（罗马数字 I…XXII），2=两位章 | 当月 + 累计 + 同比 |
| `cn_regime_monthly` | (5) 海关监管方式 | 监管方式（一般贸易、加工贸易、保税物流等 17 项） | 当月 + 累计 + 同比（含累计同比） |
| `cn_enttype_monthly` | (6)/(7) 企业类型×监管方式 | `flow` exp/imp × 监管方式；列 SOE/FIE/POE/Other | **仅年初累计** `_ytd`；2019–2020 年另有 FIE 细分 CJV/EJV/FOE |
| `cn_location_monthly` | (8)/(9) 所在地 | `basis`=importer（经营单位所在地）/consumer（消费地）；`region` 省级行（`parent` NULL）与省内城市/园区子行 | 当月 + 累计 + 同比 |
| `cn_district_monthly` | (10) 关区 | 42 个直属关区 | 总值/出口/进口 × 当月/累计 + 同比 |
| `cn_area_monthly` | (11) 特殊监管区域 | `area`（`area==category` 为类型小计行：经开区、高新区、保税区、综合保税区、保税物流中心等） | 同上 |
| `cn_fie_monthly` | (12) 外资企业 | `region` + `ent`（all；2019–2020 年细分 cjv/ejv/foe） | 当月 + 累计 + 同比 |
| `cn_commodity_monthly` | (13)/(14) 重点商品量值 | `flow` × 商品；`unit` 计量单位代码原样（10000T/T/KG/10000N…），`rank` 源表行序，`parent` 直接上级（商品组 › 类别 › 子类 › 子子类，按源表首格缩进；顶层为 NULL） | 当月 + 累计量/值 + 同比 |
| `cn_commodity_regime_monthly` | (17)/(18) 重点商品×主要监管方式 | `flow` × 商品 × `regime`（ordinary/processing/bonded/other） | **仅年初累计** `_ytd` 量/值 + 同比 |
| `cn_partner_hs_monthly` | (15)/(16) 44 主要伙伴×HS 章 | `flow` × `partner` × 两位 `hs` | 当月 + 累计 |
| `cn_bulletin_issue` | 每期档案 | `month`=期次月，`p_start` 该期「当月」列覆盖的起始月，`published` 发布日，`units` 各表页面标注单位原样，`tables` 实采页数 | — |

## 口径与约定

- **金额一律为公报美元值**，不做任何汇率换算；美元是公报本身的统计口径。页面单位标注仅供参考：2025 年表 (13) 页面误标 `RMB¥10,000`，经与表 (17)（美元）逐项核对实为千美元；2022-06、2022-10 两期目录把表 (1)A 链到了「CNY 100 Million」的另一张表，该期年度表按目录误链跳过。
- **数据月以各表标题月份的多数为准**（核心表 (2)/(4) 须在其中，个别标题笔误记入日志），目录页年份只用于选页。分项表均为各月发布期的**首发布值**；总量修订只体现在 `partner_monthly(CN)` 的 1B 序列。
- **累计口径**：`_cum` = 年初至当月；1 月页（2026 年起）无累计列时累计=当月。`_ytd` 两族表（企业类型、重点商品×监管方式）源表只给年初累计，**当月值须用相邻月差分**（1 月除外）。
- **官网缺口**：2020-01 未单独发布（当年 1–2 月合并为 2020-02 期，`cn_bulletin_issue.p_start=2020-01`；月度总值两月仍各有单月值）；2024-09、2024-10 英文归档缺页（分项表留空，月度总值由后续期 1B 补齐）；2020-02 期表 (7) 为官方空页；2020-12 期表 (15) 表头残缺且数值错位，整表不采——均见 `cn_bulletin_issue`。
- **页面列宽不足导出的 `#############` 格**（如 2025 年表 (15)/(17) 多处）为官方数值丢失，落为 NULL；守门比较遇 NULL 跳过。大额累计格同样会溢出：企业类型表出口「一般贸易」的合计累计 2025-06～09、私营累计 2025-07～09 为 NULL（同页官方同比仍在，可按上年同期累计×同比估算，但本采集不估算）。
- **标签归一**：全角标点与空白折叠；国别 2019–2022 年旧译名映射为 2023 年起新名（如 `Korea,Rep.`→`Republic of Korea`、`China Hong Kong`→`Hong Kong, China`）；监管方式大小写/笔误归一；省名笔误（`Tianjing`、`Guangxi Zhuan`、`Xizang`、陕西误印 `Shanxi`）归一；商品名括号/星号位置统一，个别拼写变体映射为现行名；同名不同单位的商品行（如 `Fur garments (10000N)`）冠以单位。`cn_partner_monthly.kind`：`country` 258 个 / `group` 六大洲小计 / `aggregate` ASEAN·EU·APEC·RCEP(2025 起)·BRI(2025 起)；本国自身行不入库。
- **数量单位**为源表计量单位代码原样保留（`10000T`=万吨、`T`=吨、`10000N`=万个、`KG`、`100MN`=亿个、`10000CUM`=万立方米等），不换算；`-` 表示无数量；源表偶发 `*REF!` 单元格落为 NULL。个别商品单位历年有变（如 `T`→`10000T`），做量价分析须按行取单位。
- **重点商品层级**由源表首格缩进体现（每 4 个不换行空格一级：0 = 商品组如 `Agriculture products*`/`Mechanical and electrical products*`，1 = 类别，2 = 子类，3 = 子子类；2019 年版式为顶层商品 + 「其中」子项），落库为 `parent` = 直接上级；历年写法不同（2019/2020–2022/2026 年在 `<span><b>` 里，2023–2025 年每级 3–4 个直接写在文本里，2022 年个别页首列为空占位）。个别期某行缩进退化成一个普通空格（2020-07 期 `Motor vehicles…`，按 1 级处理）或缺失（2019-12 期 `Cultural products`，按顶层处理）。HS6 位明细不在公开公报内（中文站在线查询平台处于反爬 JS 挑战后，不采集）。
- **只走英文网且仅 HTTP**（其 HTTPS 证书与域名不匹配）：中文站 `www.customs.gov.cn` 与在线查询平台 `stats.customs.gov.cn` 处于反爬 JS 挑战后，本采集器不绕过。
- **发布节律**：次月 6–22 日（近月多为 18–22 日）；当月数据次月才发布。增量 = 最新月起 3 个月窗口（1 目录页 + 3×19 页），目录页无新月份时只取 1 页即返回。

## 跨表守门（任一不过即整月不落库）

各维度表（国别/HS/SITC/监管方式/所在地×2/关区）的 TOTAL 当月与累计须一致（相对容差 0.1%）；国别表当月总值须等于 1B 总值×1000；企业类型表年初累计合计须等于 HS 表累计；外资企业表 TOTAL 须等于企业类型表 FIE 列；伙伴×HS 各伙伴 TOTAL 须与国别表同伙伴一致（≥40 个伙伴匹配）；重点商品×监管方式与重点商品表的商品名须有足够重合。
