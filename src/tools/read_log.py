"""解析 trade-pulse 采集日志,提取断源事件(修复阶梯第 0 步的自动化)。

日志行形态(main.py _safe / tools/daily.sh 补跑段):
  ===== 2026-11-12 10:30:00 本地日常采集开始 =====   # 日期段标记(daily.sh/catchup.sh)
  [ERROR] <腿名> 采集失败,跳过: <异常>      # main.py _safe,腿名可带后缀
  [daily] <模块> ...补跑失败(...),跳过     # daily.sh ②②b②c 代理补跑段
腿名 → 装载名归一化(main.py collect 现役:ukrbonds-mi→ukrbonds、
esrdaily→exportsales;连字符后缀取首段兜底未来新腿)。
同模块只保留最后一条(旧失败已被最新状态覆盖)。

行日期:错误行挂其前最近的 ===== 段标记日期。daily.log 不轮转,
旧行永存——today_only=True 只返回当日行(日常档用;旧行重扫会把一次
历史失败重复入库,污染复发统计——2026-11-12 判例:11-06 的 429 旧行
让 portwatch/tradenow 连续 5 天被记"惯犯",而每日单跑诊断其实已恢复)。
"""
import re
import time
from pathlib import Path

from .. import config

_ERR_RE = re.compile(r"\[ERROR\] ([\w-]+) 采集失败[,:]\s*跳过: (.*)")
_DAILY_RE = re.compile(r"\[daily\] (\w+)[^,(]*补跑失败[^(]*\(([^)]*)\)")
_MARK_RE = re.compile(r"=====\s*(\d{4}-\d{2}-\d{2})")

# 腿名别名(main.py _safe 的第一参数 → tp 装载名)
_LEG_ALIAS = {"ukrbonds-mi": "ukrbonds", "esrdaily": "exportsales"}


def _normalize(name: str) -> str:
    return _LEG_ALIAS.get(name, name.split("-", 1)[0])


def scan(limit: int = 20, path: Path | None = None,
         today_only: bool = False) -> list[dict]:
    p = path or (config.TP_ROOT / "data" / "logs" / "daily.log")
    if not p.exists():
        return []
    today = time.strftime("%Y-%m-%d")
    last: dict[str, dict] = {}
    cur_date: str | None = None
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _MARK_RE.search(line)
        if m:
            cur_date = m.group(1)
            continue
        m = _ERR_RE.search(line)
        if m:
            last[_normalize(m.group(1))] = {
                "module": _normalize(m.group(1)),
                "error": m.group(2).strip(),
                "raw": line.strip(),
                "line_date": cur_date}
            continue
        # daily.sh 代理补跑段失败(②newswatch/②b market/②c ukrbonds):
        # 形如 "[daily] ukrbonds MI 日频补跑失败(Clash 未开?),跳过"
        m = _DAILY_RE.search(line)
        if m:
            last[m.group(1)] = {"module": m.group(1),
                                "error": f"代理补跑失败:{m.group(2).strip()}"
                                         f"(daily.sh 代理段,常因 Clash 未开)",
                                "raw": line.strip(),
                                "line_date": cur_date}
    hits = list(last.values())
    if today_only:
        hits = [h for h in hits if h.get("line_date") == today]
    return hits[:limit]
