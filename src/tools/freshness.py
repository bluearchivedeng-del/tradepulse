"""新鲜度哨兵:无声故障检测——cron 死亡/静默零行不产生 [ERROR] 行,
日志驱动的诊断对此失明(附录 C「自动化断链」判例:数据停滞一周无人知)。

两层检测:
  ① 表级节奏:现役表最新值 vs 预期节奏(collectors.md:海峡/港口日更滞后
     8-10 天、周源周一/周四发布、tradenow 月度全量、psd_vintage 月快照、
     BDRY 交易日)。超龄 → 生成 kind=data_quality 事件喂进现有诊断图
     (内洞判例已铺好 data_quality 通道)。
  ② 链级标记:当日 daily.log 是否有「本地日常采集开始」行(判例原文),
     以 mtime=今日 + 尾部含标记行判定——行内无日期戳,靠 mtime 锚定。

取值原则:哨兵要高置信,阈值宁宽勿严(漏报可忍,误报狼来了不可忍)。
evaluate() 为纯函数(单测友好),collect()/chain_alive() 触只读库/日志。
"""
import datetime as _dt
import re

from .. import config

# 表 → (装载模块, 最大容忍天数)。冻结表(freight_daily)与无日历键表
# (psd_annual 营销年,由同源 psd_vintage 覆盖)不列。
CADENCE = {
    "chokepoints_daily": ("portwatch", 14),
    "ports_daily": ("portwatch", 14),
    # tradenow 月度源重滞后(2026-11-08 用户裁决"比较延迟",wto_monthly 停在
    # 2026-09 属常态)——容忍放宽到 90 天:真死亡(整季无数据)仍会命中
    "wto_monthly": ("tradenow", 90),
    "grain_daily": ("market", 7),
    "news_event": ("newswatch", 4),
    "psd_vintage": ("usda", 40),
    "fgis_weekly": ("context", 10),
    "esr_weekly": ("exportsales", 10),
    "esr_daily": ("exportsales", 14),
    "bond_daily": ("ukrbonds", 10),
}

_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def collect() -> dict[str, str]:
    """现役表最新值(kernel.table_freshness,只读连接)。"""
    import sqlite3

    from .read_runbook import _tp
    db = config.TP_ROOT / "data" / "trade_pulse.db"
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        tp = _tp()
        return {t: info["latest"] for t, info in tp.db.table_freshness(conn).items()}
    finally:
        conn.close()


def _parse_date(latest: str) -> _dt.date | None:
    s = latest.strip()
    for fmt, ln in (("%Y-%m-%d", 10), ("%Y-%m-%dT%H:%M", 16),
                    ("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16)):
        try:
            return _dt.datetime.strptime(s[:ln], fmt).date()
        except ValueError:
            continue
    m = _MONTH_RE.match(s)
    if m:   # 月度键:按月首日起算(45 天容忍窗覆盖整月节奏)
        return _dt.date(int(m.group(1)), int(m.group(2)), 1)
    return None   # 营销年("2026/27")等非日历键 → 不评


def evaluate(freshness: dict[str, str],
             today: _dt.date | None = None) -> list[dict]:
    """纯函数:表最新值 → 超龄发现列表。"""
    today = today or _dt.date.today()
    out = []
    for table, (module, max_age) in CADENCE.items():
        latest = (freshness.get(table) or "").strip()
        if not latest:
            out.append({"module": module, "table": table, "latest": "(空/缺表)",
                        "age": None, "max_age": max_age})
            continue
        d = _parse_date(latest)
        if d is None:
            continue
        age = (today - d).days
        if age > max_age:
            out.append({"module": module, "table": table, "latest": latest,
                        "age": age, "max_age": max_age})
    return out


def chain_alive() -> tuple[bool, str]:
    """当日采集链是否跑过:log mtime=今日 且 尾部含「本地日常采集开始」。

    判例原文:当日 daily.log 无该行 = crontab/@reboot 都没跑(断链)。
    行内无统一时间戳,故以 mtime 锚定"今日"。"""
    p = config.TP_ROOT / "data" / "logs" / "daily.log"
    if not p.exists():
        return False, "daily.log 不存在"
    mtime_today = _dt.date.fromtimestamp(p.stat().st_mtime) == _dt.date.today()
    tail = p.read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
    marked = any("本地日常采集开始" in line for line in tail)
    if mtime_today and marked:
        return True, "今日有开始标记(mtime=今日)"
    return False, (f"mtime={'今日' if mtime_today else '非今日'},"
                   f"尾部{'含' if marked else '无'}开始标记")


def watchdog_incidents(today: _dt.date | None = None) -> list[dict]:
    """哨兵发现 → 诊断图事件(data_quality 型,与内洞判例同通道)。"""
    incidents = []
    for f in evaluate(collect(), today):
        age = f"{f['age']} 天" if f["age"] is not None else "无数据"
        incidents.append({
            "module": f["module"], "kind": "data_quality", "source": "watchdog",
            "error": f"新鲜度哨兵:{f['table']} 最新 {f['latest']}"
                     f"(距今 {age},容忍 ≤{f['max_age']} 天)"})
    return incidents
