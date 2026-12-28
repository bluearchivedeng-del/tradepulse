"""采集器统一注册表(单一事实源):新增/调整采集器须同步更新 collectors.md、runtime/config.json 与对应 SKILL.md。

集中声明每个现役采集器的元数据:
  1. endpoint        源主机 URL(出站域名登记与单测同步校验)
  2. need_proxy      是否支持直连失败后走代理补跑
  3. tables          产出的现役表 → 最大容忍天数(新鲜度观测与超期提醒)
  4. skill           采集器文件(skills/ 下相对路径;不规则目录显式声明)
  5. timeout         单模块执行超时(秒)
  6. extra_hosts     采集器合法访问的次级官方主机
  7. cadence         更新节律(daily/weekly/dekad/monthly,供 LangGraph 菜单编排)
  8. release_hint    官方发布窗与修订窗说明(喂给技能菜单规划器)
  9. host_group      并发主机组(同主机串行防限流,空=单模块独组)
 10. extract_source  产出公告原文后立即触发 tp-extract 的源名(空=无)
 11. need_fas_key    是否需要注入 FAS_API_KEY(仅 exportsales=True)
 12. need_eia_key    是否需要注入 EIA_API_KEY(仅 eia=True;经 X-Api-Key 请求头,绝不拼入 URL)
 13. manual_feed     源站有人机验证、线上无法自动取数,靠投喂箱留档(仅 iea_omr/opec_momr=True;
                   从未出数前其空表只留痕不触发告警 Issue,曾出数后断更照常告警)

另内置 RETIRED(停采档案快照,源:runtime/skills/tp-collect/collectors.md),
挂载在场时由 tests/test_registry.py 校验两侧同步。
"""
from dataclasses import dataclass, field
from urllib.parse import urlparse


@dataclass(frozen=True)
class CollectorSpec:
    module: str
    endpoint: str
    need_proxy: bool = False
    tables: dict[str, int] = field(default_factory=dict)
    skill: str = ""   # 空 = f"src-{module}/collector.py"
    # 单模块执行超时(秒);重采集器按增量实测放宽,见 COLLECT_TIMEOUT
    timeout: int = 300
    # 采集器合法访问的次级官方主机(如台湾月表静态域 service.mof.gov.tw)
    extra_hosts: tuple[str, ...] = ()
    # LangGraph 技能菜单编排元数据(与 runtime/main.py _GROUPS 同源)
    cadence: str = "daily"          # daily | weekly | dekad | monthly
    release_hint: str = ""
    host_group: str = ""            # 空 = module 自身独组
    extract_source: str = ""        # 产出 text_archive 后立即触发 tp-extract 的源名
    need_fas_key: bool = False
    need_eia_key: bool = False
    # 源站有人机验证、不得绕过:线上只做如实 UA 单次探测,正文靠投喂箱留档(见 src-oil/SKILL.md)
    manual_feed: bool = False


COLLECTORS: tuple[CollectorSpec, ...] = (
    CollectorSpec(
        module="portwatch",
        endpoint="https://services9.arcgis.com",
        tables={"chokepoints_daily": 14, "ports_daily": 14},
        cadence="daily",
        release_hint="日频增量(天然滞后约 8-10 天),每日必跑",
        host_group="portwatch+tradenow",
    ),
    CollectorSpec(
        module="tradenow",
        endpoint="https://services9.arcgis.com",
        skill="src-portwatch/tradenow.py",
        # 月度源重滞后(2026-11-08 裁决:wto_monthly 停在 2026-09 属常态,容忍 90 天)
        tables={"wto_monthly": 90},
        cadence="monthly",
        release_hint="月度发布(滞后 3-4 周),全量覆盖;若上月/前月已更新则无需连续空打",
        host_group="portwatch+tradenow",
    ),
    CollectorSpec(
        module="usda",
        endpoint="https://apps.fas.usda.gov",
        skill="src-usda/psd.py",
        tables={"psd_vintage": 40},
        cadence="monthly",
        release_hint="月度发布(WASDE 于每月 10-12 日美东 12:00 发布,UTC 次日即发布日+1 天起可见,见 config.json wasde_release_dates)",
    ),
    CollectorSpec(
        module="context",
        endpoint="https://fgisonline.ams.usda.gov",
        skill="src-usda/fgis.py",
        # 周四截止、次周一发布(滞后 ~4 天)+ 完整一周周期 + 美国节假日顺延
        tables={"fgis_weekly": 14},
        cadence="weekly",
        release_hint="周频(周四截止、次周一发布,节假日顺延 1 天);本周一期入库后其余工作日无需重复请求",
    ),
    CollectorSpec(
        module="exportsales",
        endpoint="https://api.fas.usda.gov",
        skill="src-usda/esr.py",
        # esr_weekly 源侧停发容忍 3 期(21 天)
        tables={"esr_weekly": 21},
        cadence="weekly",
        release_hint="周频(每周四发布上周四截止数据);本周一期入库后非周四/周五无需重复请求",
        need_fas_key=True,
    ),
    CollectorSpec(
        module="ukrbonds",
        endpoint="https://api.onvista.de",   # Onvista 公开快照日频独腿(MI 2026-12-07 退役/EAVEX 11-11 停采)
        need_proxy=True,
        tables={"bond_daily": 10},
        cadence="daily",
        release_hint="交易日日频收盘价,每日必跑",
    ),
    CollectorSpec(
        module="freight",                          # 2026-11-22 新浪源复活(旧东财版 11-12 禁源清库)
        endpoint="http://quotes.sina.cn",
        tables={"freight_daily": 4},
        cadence="daily",
        release_hint="航贸运价五指数日频更新,每日必跑",
    ),
    CollectorSpec(
        module="newswatch",
        endpoint="https://news.google.com",
        need_proxy=True,
        tables={"news_event": 4},
        cadence="daily",
        release_hint="出口政策事件实时 RSS 哨兵(滚动窗口),每日必跑",
    ),
    # —— 东亚外贸快源（2026-12-01 迁自 ship-pulse）——
    # 月度键(YYYY-MM)的 max_age 以月首日起算(freshness._parse_date),须盖住
    # 「月首→发布日」的天然滞后:次月初发布取 90、T+6 周取 120(阈值宁宽勿严)
    CollectorSpec(
        module="koreacustoms",
        endpoint="https://www.customs.go.kr",
        skill="src-korea/customs.py",
        # 旬报:每月 1-10/1-20/全月,段后 1-2 天;容忍跨两个旬期
        tables={"korea_flash": 20},
        cadence="dekad",
        release_hint="旬频(每月 1-10/1-20/全月,约次旬 1-2 日即每月 1-3/11-13/21-23 日发布);产出原文立即触发 tp-extract",
        extract_source="korea_flash",
    ),
    CollectorSpec(
        module="koreakcs",
        endpoint="https://tradedata.go.kr",
        skill="src-korea/kcs.py",    # 显式直连(ProxyHandler({}))
        tables={"korea_kcs_monthly": 120, "korea_kcs_item": 120,
                "korea_kcs_partner": 120},     # 月度:T+6 周;2-3 月回刷上年年度修订
        timeout=900,                           # 增量实测 ≈4 分钟(3 腿×4 个月×分批+限速)
        cadence="monthly",
        release_hint="月频重采集器(约 4 分钟,滞后约 6 周);2-3 月逢周一及 15 日须回刷上年修订",
    ),
    CollectorSpec(
        module="taiwan",
        endpoint="https://www.mof.gov.tw",
        skill="src-taiwan/monthly.py",    # 枢纽页;月表另走 service.mof.gov.tw(次级主机)
        need_proxy=True,
        tables={"partner_monthly": 90},        # 月度:7-8 日发布上月
        extra_hosts=("service.mof.gov.tw",),
        cadence="monthly",
        release_hint="月频(每月 7-8 日发布上月);上月入库后当月其余日期无需重复抓取",
        host_group="taiwan",
    ),
    CollectorSpec(
        module="taiwanitem",
        endpoint="https://www.mof.gov.tw",
        skill="src-taiwan/items.py",
        need_proxy=True,
        tables={"tw_item": 90, "tw_item_partner": 90},
        extra_hosts=("service.mof.gov.tw",),
        cadence="monthly",
        release_hint="月频(与 taiwan 同源,每月 7-8 日发布上月);上月入库后当月其余日期无需重复抓取",
        host_group="taiwan",
    ),
    CollectorSpec(
        module="vietnam",
        endpoint="https://www.nso.gov.vn",
        skill="src-vietnam/monthly.py",
        tables={"vn_item_monthly": 120},      # 月度:E04-E07 品目表较总量表滞后约 1 个月
        timeout=600,                           # 增量实测 ≈3.5 分钟(2 年帖×7 张 .xls+限速)
        cadence="monthly",
        release_hint="月频重采集器(约 3.5 分钟,月末发布当月总量、品目表滞后约 1 个月)",
        host_group="vietnam",
    ),
    CollectorSpec(
        module="vnfast",
        endpoint="https://www.nso.gov.vn",
        skill="src-vietnam/fast.py",
        tables={"vn_fast_monthly": 90},        # 月度:M+6 天快报
        cadence="monthly",
        release_hint="月频快报(次月 5-7 日即 M+6 天发布上月原文);上月入库后其余日期无需空打;产出原文立即触发 tp-extract",
        host_group="vietnam",
        extract_source="vnfast",
    ),
    CollectorSpec(
        module="twse",
        endpoint="https://mopsov.twse.com.tw",
        skill="src-twse/collector.py",
        # 月度键(YYYY-MM)的 max_age 以月首日起算,须盖住「月首 → 次月 10 日申报截止」
        tables={"tw_revenue_monthly": 90},
        timeout=600,                           # 增量约 15 秒;backfill 手工跑,不受此限
        cadence="monthly",
        release_hint="月频(法定次月 10 日前申报上月月营收,11 日起可得);上月入库后当月其余日期无需重复抓取;增量=最近 6 个月窗口内缺月+近 3 个月回刷吸收迟到申报与修订;落库后自动触发 twse_remarks 增量备注标注",
        extract_source="twse_remarks",
    ),
    CollectorSpec(
        module="eia",
        endpoint="https://api.eia.gov",
        skill="src-eia/collector.py",
        # 周五截止、石油周三/天然气周四 10:30 ET 发布(UTC 次日晨跑可见);节假日跳期容忍 2 周
        # eia_steo_vintage: 每月首采必落基线快照,容忍 40 天(镜像 psd_vintage)
        tables={"eia_weekly": 14, "eia_steo_vintage": 40},
        cadence="weekly",
        release_hint="周频(EIA 周报:石油周三/天然气周四 10:30 ET 发布上周五截止数据,UTC 次日晨跑起可见);"
                     "命中 steo_release_dates 次日 0-2 天窗且未落快照时必跑;需 EIA_API_KEY(仅注入 eia 子进程)",
        need_eia_key=True,
    ),
    # —— 三机构全球石油供需平衡对照：IEA / OPEC 月报（2026-12-22 接入）——
    # 两源共用 oil_balance_snapshot,新鲜度按 source 分片(同 partner_monthly 之 TW/VN);
    # 月度键(YYYY-MM)以月首日起算,须盖住「月首→中旬发布」,取 45 天
    CollectorSpec(
        module="iea_omr",
        endpoint="https://www.iea.org",
        skill="src-oil/reports.py",
        tables={"oil_balance_snapshot": 45},
        cadence="monthly",
        release_hint="月频(IEA《Oil Market Report》约每月 10-15 日发布;报告期号=发布月)。源站有 Cloudflare "
                     "人机验证:到了发布日且该期未留档时逢周一/周四单次请求,被拦即中性跳过——"
                     "请把页面正文存入 runtime/data/inbox/oil/iea_omr-YYYY-MM.txt 投喂箱,下次运行自动留档;"
                     "产出原文立即触发 tp-extract",
        extract_source="iea_omr",
        manual_feed=True,
    ),
    CollectorSpec(
        module="opec_momr",
        endpoint="https://www.opec.org",
        skill="src-oil/reports.py",
        tables={"oil_balance_snapshot": 45},
        cadence="monthly",
        release_hint="月频(OPEC《Monthly Oil Market Report》约每月 10-15 日发布;报告期号=发布月)。源站有 "
                     "Cloudflare 人机验证:到了发布日且该期未留档时逢周一/周四单次请求,被拦即中性跳过——"
                     "请把页面正文存入 runtime/data/inbox/oil/opec_momr-YYYY-MM.txt 投喂箱,下次运行自动留档;"
                     "产出原文立即触发 tp-extract",
        extract_source="opec_momr",
        manual_feed=True,
    ),
    # —— 全球库存拼图与原油期限结构:JODI / PAJ / 期货月差（2026-12-27 接入）——
    CollectorSpec(
        module="jodi",
        endpoint="https://www.jodidata.org",
        skill="src-jodi/collector.py",
        # JODI 各国上报滞后 1-2 月(约每月 16-22 日集中发版),period 按月初计龄:
        # 须盖住「3 个月整(92 天) + 月中发版窗(22 天)」取 115 天,防每月 10-15 日发版前误报超期
        tables={"jodi_stocks": 115},
        cadence="monthly",
        release_hint="月频(JODI-Oil 世界数据库:全球含非 OECD 的月度油品期末库存,各国滞后 1-2 月;"
                     "免注册直下 annual CSV,当年文件全量覆盖幂等吸收回溯修订)",
    ),
    CollectorSpec(
        module="paj",
        endpoint="https://stats.paj.gr.jp",
        skill="src-paj/collector.py",
        # 周二发布、免费版次日正午;节假日挪期容忍 2 周
        tables={"paj_weekly": 14},
        cadence="weekly",
        release_hint="周频(日本石油连盟石連週報:対象周至周日截止,下周二发布、免费版次日正午开放——"
                     "原油周末库存/处理量/炼厂开工,成品油库存源方暂停推估属预期;"
                     "经免费公开同意通道直连,免费区仅回看最近 3 周)",
    ),
    CollectorSpec(
        module="oilcurve",
        endpoint="https://hq.sinajs.cn",
        skill="src-oilcurve/curve.py",
        # finance.sina.com.cn 仅作为 Referer 身份出现(不实际出站),一并登记通过出站白名单校验
        extra_hosts=("finance.sina.com.cn",),
        tables={"oil_curve_daily": 7},
        cadence="daily",
        release_hint="日频(新浪外盘期货分月合约:布伦特/WTI 下月起 12 个连续月,报价日期过期即跳过;"
                     "直连免 Key,须 Referer;M1-M6 月差与升贴水由渲染端现算)",
    ),
)

# —— 派生视图(供 freshness / orchestrator / tests 直接引用)——
COLLECTOR_BY_MODULE: dict[str, CollectorSpec] = {c.module: c for c in COLLECTORS}
ENDPOINTS: dict[str, str] = {c.module: c.endpoint for c in COLLECTORS}
EXTRACT_SOURCES: dict[str, str] = {
    c.module: c.extract_source for c in COLLECTORS if c.extract_source
}
NEED_FAS_KEY: frozenset[str] = frozenset(c.module for c in COLLECTORS if c.need_fas_key)
NEED_EIA_KEY: frozenset[str] = frozenset(c.module for c in COLLECTORS if c.need_eia_key)
MANUAL_FEED: frozenset[str] = frozenset(c.module for c in COLLECTORS if c.manual_feed)


def _build_host_groups() -> dict[str, tuple[str, ...]]:
    grouped: dict[str, list[str]] = {}
    for c in COLLECTORS:
        grp = c.host_group or c.module
        grouped.setdefault(grp, []).append(c.module)
    return {g: tuple(mods) for g, mods in grouped.items()}


HOST_GROUPS: dict[str, tuple[str, ...]] = _build_host_groups()
HOSTS: dict[str, str] = {m: urlparse(u).hostname or "" for m, u in ENDPOINTS.items()}
EXTRA_HOSTS: frozenset[str] = frozenset(h for c in COLLECTORS for h in c.extra_hosts)
# 现役采集器合法访问的全部次级官方主机（含 FAS 报告/API、翻译接口与各采集器 extra_hosts）
COLLECTOR_SECONDARY_HOSTS: frozenset[str] = frozenset({
    "www.fas.usda.gov",
    "apps.fas.usda.gov",
    "api.fas.usda.gov",
    "clients5.google.com",
}) | EXTRA_HOSTS
NEED_PROXY: set[str] = {c.module for c in COLLECTORS if c.need_proxy}
CADENCE: dict[str, tuple[str, int]] = {
    table: (c.module, max_age)
    for c in COLLECTORS
    for table, max_age in c.tables.items()
}
# 多源共用同一物理表时的分片新鲜度(表名 -> ((分片键, 归属模块, 最大容忍天数), ...))
# 解决 partner_monthly 聚合 MAX(date) 下台/越互遮的盲区;保留 CADENCE 主键兼容所有调用方
TABLE_PARTITIONS: dict[str, tuple[tuple[str, str, int], ...]] = {
    "partner_monthly": (
        ("partner_monthly:TW", "taiwan", 90),
        ("partner_monthly:VN", "vietnam", 90),
    ),
    "oil_balance_snapshot": (
        ("oil_balance_snapshot:iea_omr", "iea_omr", 45),
        ("oil_balance_snapshot:opec_momr", "opec_momr", 45),
    ),
}
# 共用表的分片键列与期号列(分片键 = 表名:列值;白名单标识符,仅供只读新鲜度查询拼 SQL)
TABLE_PARTITION_COLS: dict[str, tuple[str, str]] = {
    "partner_monthly": ("country", "date"),
    "oil_balance_snapshot": ("source", "report_month"),
}
SKILL_FILE: dict[str, str] = {
    c.module: (c.skill or f"src-{c.module}/collector.py") for c in COLLECTORS
}
COLLECT_TIMEOUT: dict[str, int] = {c.module: c.timeout for c in COLLECTORS}

# 停采档案快照(与 runtime/skills/tp-collect/collectors.md 停采档案保持同步;
# 挂载在场时由 tests/test_registry.py 校验同步)。
RETIRED: tuple[str, ...] = (
    "comexstat", "comtrade", "cot", "dbnomics", "disruptions", "eucereals",
    "fao", "fx", "giews", "grainprices", "intlprices", "koreahs", "koreamotie",
    "koreaten", "market", "sovrates", "weather",
)
