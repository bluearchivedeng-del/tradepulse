"""采集器注册表(单一事实源):新采集器/新腿上线或退役只改此文件。

集中声明每个现役采集器的六项元数据:
  1. entries       run_one 单跑复现入口(默认 ("run",))
  2. leg_aliases   daily.log 腿名 → 装载名映射(read_log 归一化用)
  3. endpoint      源主机 URL(http_probe 白名单与 supervisor 同源关联用)
  4. need_proxy    是否必须走代理(config.NEED_PROXY / run_one / http_probe 共用)
  5. tables        产出的现役表 → 最大容忍天数(freshness.CADENCE 哨兵巡检用)
  6. skill         采集器文件(skills/ 下相对路径;不规则目录显式声明)

另烘焙 RETIRED(停采档案快照,源:trade-pulse collectors.md 2026-11-06 清库):
本仓库独立可运行——判例回放不依赖挂载;挂载在场时单测校验两侧同步
(tests/test_registry.py 的 sync 用例)。
"""
from dataclasses import dataclass, field
from urllib.parse import urlparse


@dataclass(frozen=True)
class CollectorSpec:
    module: str
    endpoint: str
    entries: tuple[str, ...] = ("run",)
    leg_aliases: tuple[str, ...] = ()
    need_proxy: bool = False
    tables: dict[str, int] = field(default_factory=dict)
    skill: str = ""   # 空 = f"src-{module}/collector.py"
    # 单跑复现/沙箱验证的子进程超时(秒);重采集器按增量实测放宽,见 REPLAY_TIMEOUT
    replay_timeout: int = 300
    # 采集器合法访问的次级官方主机(如台湾月表静态域 service.mof.gov.tw、wayback)
    extra_hosts: tuple[str, ...] = ()


COLLECTORS: tuple[CollectorSpec, ...] = (
    CollectorSpec(
        module="portwatch",
        endpoint="https://services9.arcgis.com",
        tables={"chokepoints_daily": 14, "ports_daily": 14},
    ),
    CollectorSpec(
        module="tradenow",
        endpoint="https://services9.arcgis.com",
        skill="src-portwatch/tradenow.py",
        # 月度源重滞后(2026-11-08 裁决:wto_monthly 停在 2026-09 属常态,容忍 90 天)
        tables={"wto_monthly": 90},
    ),
    CollectorSpec(
        module="usda",
        endpoint="https://apps.fas.usda.gov",
        skill="src-usda/psd.py",
        tables={"psd_vintage": 40},
    ),
    CollectorSpec(
        module="context",
        endpoint="https://fgisonline.ams.usda.gov",
        skill="src-usda/fgis.py",
        # 周四截止、次周一发布(滞后 ~4 天)+ 完整一周周期 + 美国节假日顺延(2026-11-30 判例:10 天会在周一上午发布前踩线 11 天)
        tables={"fgis_weekly": 14},
    ),
    CollectorSpec(
        module="exportsales",
        endpoint="https://api.fas.usda.gov",
        skill="src-usda/esr.py",
        # esr_weekly 源侧停发容忍 3 期(21 天,2026-11-12 裁决)
        tables={"esr_weekly": 21},
    ),
    CollectorSpec(
        module="ukrbonds",
        endpoint="https://markets.businessinsider.com",   # MI 日频独腿(EAVEX 周频 2026-11-11 停采)
        entries=("run_mi",),
        leg_aliases=("ukrbonds-mi",),
        need_proxy=True,
        tables={"bond_daily": 10},
    ),
    CollectorSpec(
        module="freight",                          # 2026-11-22 新浪源复活(旧东财版 11-12 禁源清库)
        endpoint="http://quotes.sina.cn",
        tables={"freight_daily": 4},
    ),
    CollectorSpec(
        module="newswatch",
        endpoint="https://news.google.com",
        need_proxy=True,
        tables={"news_event": 4},
    ),
    # —— 东亚外贸快源（2026-12-01 迁自 ship-pulse）——
    # 月度键(YYYY-MM)的 max_age 以月首日起算(freshness._parse_date),须盖住
    # 「月首→发布日」的天然滞后:次月初发布取 90、T+6 周取 120(阈值宁宽勿严)
    CollectorSpec(
        module="koreacustoms",
        endpoint="https://www.customs.go.kr",
        skill="src-korea/customs.py",   # 外部交叉验证另用 news.google.com(newswatch 已登记)
        # 旬报:每月 1-10/1-20/全月,段后 1-2 天;容忍跨两个旬期
        tables={"korea_flash": 20},
    ),
    CollectorSpec(
        module="koreamotie",
        endpoint="https://www.motir.go.kr",
        skill="src-korea/motie.py",
        tables={"korea_motie": 90},           # 月度:次月 1-2 日发布
    ),
    CollectorSpec(
        module="koreakcs",
        endpoint="https://tradedata.go.kr",
        skill="src-korea/kcs.py",    # 显式直连(ProxyHandler({}))
        tables={"korea_kcs_monthly": 120, "korea_kcs_item": 120,
                "korea_kcs_partner": 120},     # 月度:T+6 周;2-3 月回刷上年年度修订
        replay_timeout=900,                    # 增量实测 ≈4 分钟(3 腿×4 个月×分批+限速)
    ),
    CollectorSpec(
        module="taiwan",
        endpoint="https://www.mof.gov.tw",
        skill="src-taiwan/monthly.py",    # 枢纽页;月表另走 service.mof.gov.tw(次级主机)
        need_proxy=True,
        tables={"partner_monthly": 90},        # 月度:7-8 日发布上月
        extra_hosts=("service.mof.gov.tw",),
    ),
    CollectorSpec(
        module="taiwanitem",
        endpoint="https://www.mof.gov.tw",
        skill="src-taiwan/items.py",
        need_proxy=True,
        tables={"tw_item": 90, "tw_item_partner": 90},
        extra_hosts=("service.mof.gov.tw",),
    ),
    CollectorSpec(
        module="vietnam",
        endpoint="https://www.nso.gov.vn",
        skill="src-vietnam/monthly.py",
        tables={"vn_item_monthly": 120},      # 月度:E04-E07 品目表较总量表滞后约 1 个月
        replay_timeout=600,                    # 增量实测 ≈3.5 分钟(2 年帖×7 张 .xls+限速)
    ),
    CollectorSpec(
        module="vnfast",
        endpoint="https://www.nso.gov.vn",
        skill="src-vietnam/fast.py",
        tables={"vn_fast_monthly": 90},        # 月度:M+6 天快报
    ),
)

# —— 派生视图(供 config / run_one / read_log / http_probe / freshness / read_runbook 直接引用)——
ENDPOINTS: dict[str, str] = {c.module: c.endpoint for c in COLLECTORS}
HOSTS: dict[str, str] = {m: urlparse(u).hostname or "" for m, u in ENDPOINTS.items()}
EXTRA_HOSTS: frozenset[str] = frozenset(h for c in COLLECTORS for h in c.extra_hosts)
# 现役采集器合法访问的全部次级官方主机（含 FAS 报告/API、翻译接口与各采集器 extra_hosts）
COLLECTOR_SECONDARY_HOSTS: frozenset[str] = frozenset({
    "www.fas.usda.gov",
    "apps.fas.usda.gov",
    "api.fas.usda.gov",
    "clients5.google.com",
    "api.mymemory.translated.net",
}) | EXTRA_HOSTS
NEED_PROXY: set[str] = {c.module for c in COLLECTORS if c.need_proxy}
PROXY_HOSTS: frozenset[str] = frozenset(
    {HOSTS[c.module] for c in COLLECTORS if c.need_proxy and c.module in HOSTS}
    | {h for c in COLLECTORS if c.need_proxy for h in c.extra_hosts}
)
ENTRIES: dict[str, tuple[str, ...]] = {
    c.module: c.entries for c in COLLECTORS if c.entries != ("run",)
}
LEG_ALIASES: dict[str, str] = {
    alias: c.module for c in COLLECTORS for alias in c.leg_aliases
}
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
}
SKILL_FILE: dict[str, str] = {
    c.module: (c.skill or f"src-{c.module}/collector.py") for c in COLLECTORS
}
# 单跑复现(nodes.reproduce)的子进程超时(秒)。
# 默认 300;东亚重腿按 2026-12-01 增量实测放宽——逼近默认值的腿在网络稍慢时会被
# 误判为「[adapter] 超时」进而错走「故障稳定复现」
REPLAY_TIMEOUT: dict[str, int] = {c.module: c.replay_timeout for c in COLLECTORS}

# 停采档案快照(collectors.md 2026-11-06 清库;ONI 腿例外不计,context 仍现役;
# freight 2026-11-22 新浪源复活出册、market/FRO 股价代理同日退役入册;
# koreahs/UN Comtrade 韩国 HS 腿 2026-12-02 退役入册(§九 零消费且上游 2026 无数);
# koreaten/韩国旬报多通道附件档案 2026-12-02 退役入册(§九 控制台零消费 korea_tenraw)。
# read_runbook.retired_modules() 由此派生;挂载在场时 sync 单测保证与档案同步。
RETIRED: tuple[str, ...] = (
    "comexstat", "comtrade", "cot", "dbnomics", "disruptions", "eucereals",
    "fao", "fx", "giews", "grainprices", "intlprices", "koreahs", "koreaten",
    "market", "sovrates", "weather",
)
