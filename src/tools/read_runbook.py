"""读取 trade-pulse 运维知识(上下文工程落点:按需取最小片段,不整库塞入)。

三类知识,粒度递减:
  collectors_row(module)  速查表一行(源/端点/落表/特殊注意)——classify 必备
  docstring(module)       采集器模块 docstring(端点结构/解析坑/判例)——分级与提案依据
  skill(name)             整份 SKILL.md 剧本(tp-collect 五步流程等)——needs_human 时给人看
"""
import re
import sys
from pathlib import Path

from .. import config

_COMMON = {"db", "indicators", "charts", "report"}


def _tp():
    sys.path.insert(0, str(config.TP_ROOT))
    if "tp" not in sys.modules or not hasattr(sys.modules.get("tp"), "_SOURCES"):
        import tp  # noqa: F401
    return sys.modules["tp"]


def known_modules() -> list[str]:
    return sorted(set(_tp()._SOURCES) - _COMMON)


def collector_path(module: str) -> Path:
    return config.TP_ROOT / "skills" / _tp()._SOURCES[module]


def docstring(module: str, max_chars: int = 2500) -> str:
    src = collector_path(module).read_text(encoding="utf-8")
    m = re.search(r'"""(.*?)"""', src, re.S)
    return (m.group(1) if m else "")[:max_chars].strip()


def skill(skill_name: str, max_chars: int = 4000) -> str:
    p = config.TP_ROOT / "skills" / skill_name / "SKILL.md"
    return p.read_text(encoding="utf-8")[:max_chars]


def collectors_row(module: str) -> str:
    """速查表(8 行存活采集器)中该模块的一行,格式 `src-xxx(装载名) | ...`。"""
    p = config.TP_ROOT / "skills" / "tp-collect" / "collectors.md"
    for line in p.read_text(encoding="utf-8").splitlines():
        if f"({module})" in line or f"({module}|" in line:
            return line.strip()
    return ""
