"""解析 trade-pulse 采集日志,提取断源事件(修复阶梯第 0 步的自动化)。

日志行形态(main.py _safe 包装):
  [ERROR] <module> 采集失败,跳过: <异常>
同模块只保留最后一条(旧失败已被最新状态覆盖)。
"""
import re
from pathlib import Path

from .. import config

_ERR_RE = re.compile(r"\[ERROR\] (\w+) 采集失败[,:]\s*跳过: (.*)")


def scan(limit: int = 20, path: Path | None = None) -> list[dict]:
    p = path or (config.TP_ROOT / "data" / "logs" / "daily.log")
    if not p.exists():
        return []
    last: dict[str, dict] = {}
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _ERR_RE.search(line)
        if m:
            last[m.group(1)] = {"module": m.group(1),
                                "error": m.group(2).strip(),
                                "raw": line.strip()}
    return list(last.values())[:limit]
