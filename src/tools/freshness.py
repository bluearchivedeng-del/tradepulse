"""新鲜度哨兵:无声故障检测——cron 死亡/静默零行不产生 [ERROR] 行,
日志驱动的诊断对此失明(附录 C「自动化断链」判例:数据停滞一周无人知)。

两层检测:
  ① 表级节奏:现役表最新值 vs 预期节奏(collectors.md:海峡/港口日更滞后
     8-10 天、周源周一/周四发布、tradenow 月度全量、psd_vintage 月快照、
     乌债 MI/航贸运价交易日、东亚快源旬报与月度表)。超龄 → 生成
     kind=data_quality 事件喂进现有诊断图(内洞判例已铺好 data_quality 通道)。
  ② 链级标记:当日 daily.log 是否有「本地日常采集开始」行(判例原文),
     以 mtime=今日 + 尾部含今日标记行判定。

取值原则:哨兵要高置信,阈值宁宽勿严(漏报可忍,误报狼来了不可忍)。
evaluate() 为纯函数(单测友好),collect()/chain_alive() 触只读库/日志。
"""
import datetime as _dt
import re

from .. import config
from ..registry import CADENCE, TABLE_PARTITIONS  # noqa: F401  单一事实源在 registry.py,保持导出兼容
from .read_log import _MARK_RE, read_tail_lines

_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def collect() -> dict[str, str]:
    """现役表最新值(kernel.table_freshness,只读连接),含共用表分片新鲜度。"""
    from .query_db import ro_connect
    from .read_runbook import _tp
    conn = ro_connect(config.live_db())
    try:
        tp = _tp()
        out = {t: info["latest"] for t, info in tp.db.table_freshness(conn).items()}
        if "partner_monthly" in out:
            by_cc = {
                cc: (mx or "")
                for cc, mx in conn.execute(
                    "SELECT country, MAX(date) FROM partner_monthly GROUP BY country"
                ).fetchall()
            }
            for part_key, _, _ in TABLE_PARTITIONS.get("partner_monthly", ()):
                cc = part_key.split(":", 1)[1]
                out[part_key] = by_cc.get(cc, "")
        return out
    finally:
        conn.close()


def _parse_date(latest: str) -> _dt.date | None:
    s = latest.strip()
    try:
        return _dt.datetime.strptime(s[:10], "%Y-%m-%d").date()
    except ValueError:
        pass
    m = _MONTH_RE.match(s)
    if m:   # 月度键:按月首日起算(容忍窗覆盖整月节奏)
        return _dt.date(int(m.group(1)), int(m.group(2)), 1)
    return None   # 营销年("2026/27")等非日历键 → 不评


def evaluate(freshness: dict[str, str],
             today: _dt.date | None = None) -> list[dict]:
    """纯函数:表最新值 → 超龄发现列表。"""
    today = today or _dt.date.today()
    out = []
    checks: list[tuple[str, str, int]] = []
    for table, (module, max_age) in CADENCE.items():
        parts = TABLE_PARTITIONS.get(table)
        if parts and any(pk in freshness for pk, _, _ in parts):
            checks.extend(parts)
        else:
            checks.append((table, module, max_age))
    for table, module, max_age in checks:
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
    """当日采集链是否跑过:log mtime=今日 且 尾部含今日「本地日常采集开始」。

    判例原文:当日 daily.log 无该行 = crontab/@reboot 都没跑(断链)。
    加固:若标记行自带 ===== YYYY-MM-DD 日期戳,则同时校验日期==今日,
    防止昨日标记残留+今日文件被 touch 产生假阳性;无日期戳的简写行仍以 mtime 锚定。"""
    p = config.daily_log()
    if not p.exists():
        return False, "daily.log 不存在"
    today = _dt.date.today()
    today_str = today.isoformat()
    mtime_today = _dt.date.fromtimestamp(p.stat().st_mtime) == today
    tail = read_tail_lines(p, max_bytes=131_072)
    marked = False
    for line in reversed(tail):
        if "本地日常采集开始" in line:
            m = _MARK_RE.search(line)
            if m is None or m.group(1) == today_str:
                marked = True
            break
    if mtime_today and marked:
        return True, "今日有开始标记(mtime=今日)"
    return False, (f"mtime={'今日' if mtime_today else '非今日'},"
                   f"尾部{'含' if marked else '无'}开始标记")


def age_text(finding: dict) -> str:
    """超龄发现的距今天数文案(哨兵事件与 cli watchdog 共用)。"""
    return f"{finding['age']} 天" if finding["age"] is not None else "无数据"


def watchdog_incidents(today: _dt.date | None = None) -> list[dict]:
    """哨兵发现 → 诊断图事件(data_quality 型,与内洞判例同通道)。"""
    incidents = []
    for f in evaluate(collect(), today):
        incidents.append({
            "module": f["module"], "kind": "data_quality", "source": "watchdog",
            "error": f"新鲜度哨兵:{f['table']} 最新 {f['latest']}"
                     f"(距今 {age_text(f)},容忍 ≤{f['max_age']} 天)"})
    return incidents
