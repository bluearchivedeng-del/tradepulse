"""tradepulse 运行时懒加载装载器（PEP 562）。

将 skills/ 下各技能模块按装载名暴露为 tp.<name>。
"""
import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

_INTERNAL = {
    "db":          "kernel/db.py",
    "biffread":    "kernel/biffread.py",
    "net":         "kernel/net.py",
    "parse":       "kernel/parse.py",
    "news_verify": "kernel/news_verify.py",
    "indicators":  "tp-console/indicators.py",
    "charts":      "tp-console/charts.py",
    "krzh":        "tp-console/krzh.py",
}

_COLLECTORS = {
    "portwatch":    "src-portwatch/collector.py",
    "tradenow":     "src-tradenow/collector.py",
    "usda":         "src-usda/collector.py",
    "context":      "src-fgis/collector.py",
    "exportsales":  "src-esr/collector.py",
    "ukrbonds":     "src-ukrbonds/collector.py",
    "freight":      "src-freight/collector.py",
    "newswatch":    "src-newswatch/collector.py",
    "koreacustoms": "src-koreacustoms/collector.py",
    "koreamotie":   "src-koreamotie/collector.py",
    "koreakcs":     "src-koreakcs/collector.py",
    "taiwan":       "src-taiwan/collector.py",
    "taiwanitem":   "src-taiwanitem/collector.py",
    "vietnam":      "src-vietnam/collector.py",
    "vnfast":       "src-vnfast/collector.py",
}

_SOURCES = {**_INTERNAL, **_COLLECTORS}

__all__ = list(_SOURCES)


def _load(name):
    path = _ROOT / "skills" / _SOURCES[name]
    spec = importlib.util.spec_from_file_location(f"tp.{name}", path)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "tp"
    sys.modules[f"tp.{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


def __getattr__(name):
    if name in _SOURCES:
        mod = _load(name)
        globals()[name] = mod
        return mod
    raise AttributeError(f"module 'tp' has no attribute '{name}'")


def __dir__():
    return sorted(set(globals()) | set(_SOURCES))
