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


COLLECTORS: tuple[CollectorSpec, ...] = (
    CollectorSpec(
        module="portwatch",
        endpoint="https://services9.arcgis.com",
        tables={"chokepoints_daily": 14, "ports_daily": 14},
    ),
    CollectorSpec(
        module="tradenow",
        endpoint="https://services9.arcgis.com",
        # 月度源重滞后(2026-11-08 裁决:wto_monthly 停在 2026-09 属常态,容忍 90 天)
        tables={"wto_monthly": 90},
    ),
    CollectorSpec(
        module="usda",
        endpoint="https://apps.fas.usda.gov",
        tables={"psd_vintage": 40},
    ),
    CollectorSpec(
        module="context",
        endpoint="https://fgisonline.ams.usda.gov",
        skill="src-fgis/collector.py",
        # 周四截止、次周一发布(滞后 ~4 天)+ 完整一周周期 + 美国节假日顺延(2026-11-30 判例:10 天会在周一上午发布前踩线 11 天)
        tables={"fgis_weekly": 14},
    ),
    CollectorSpec(
        module="exportsales",
        endpoint="https://api.fas.usda.gov",
        skill="src-esr/collector.py",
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
)

# —— 派生视图(供 config / run_one / read_log / http_probe / freshness / read_runbook 直接引用)——
ENDPOINTS: dict[str, str] = {c.module: c.endpoint for c in COLLECTORS}
# 子腿专属复现入口与源主机覆盖（多子腿采集器精准复现与探针路由）
LEG_ENTRIES: dict[str, tuple[str, ...]] = {
    "ukrbonds-mi": ("run_mi",),
}
LEG_ENDPOINTS: dict[str, str] = {}
HOSTS: dict[str, str] = {m: urlparse(u).hostname or "" for m, u in ENDPOINTS.items()}
LEG_HOSTS: dict[str, str] = {
    leg: urlparse(u).hostname or "" for leg, u in LEG_ENDPOINTS.items()
}
NEED_PROXY: set[str] = {c.module for c in COLLECTORS if c.need_proxy}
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
SKILL_FILE: dict[str, str] = {
    c.module: (c.skill or f"src-{c.module}/collector.py") for c in COLLECTORS
}

# 停采档案快照(collectors.md 2026-11-06 清库;ONI 腿例外不计,context 仍现役;
# freight 2026-11-22 新浪源复活出册、market/FRO 股价代理同日退役入册)。
# read_runbook.retired_modules() 由此派生;挂载在场时 sync 单测保证与档案同步。
RETIRED: tuple[str, ...] = (
    "comexstat", "comtrade", "cot", "dbnomics", "disruptions", "eucereals",
    "fao", "fx", "giews", "grainprices", "intlprices", "market", "sovrates",
    "weather",
)
