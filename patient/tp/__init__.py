"""trade-pulse 运行时装载器(2026-11-07 用户裁决「代码随技能存放」)。

实体模块在各技能文件夹内(skills/src-*/collector.py、skills/kernel/db.py、
skills/tp-console/*),本包只做「装载名 → 技能内文件」的按需懒加载(PEP 562),
保持 `from tp import X` / `from . import X` 全兼容——main.py、daily.sh、
控制台生成器、跨采集器引用零改动。
**新增/退役采集器 = 增删 _SOURCES 一行**(见 tp-add-source / tp-retire 技能)。
注意:`importlib.import_module("tp.xxx")` 不走本装载器,请用 `getattr(tp, "xxx")`。
"""
import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

# 装载名 → skills/ 内文件(懒加载,顺序无关;依赖图:db←全部,portwatch←tradenow,
# indicators←report/charts 由生成链消费,加载器自动递归解析)
_SOURCES = {
    "db":          "kernel/db.py",
    "portwatch":   "src-portwatch/collector.py",
    "tradenow":    "src-tradenow/collector.py",
    "usda":        "src-usda/collector.py",
    "context":     "src-fgis/collector.py",
    "exportsales": "src-esr/collector.py",
    "ukrbonds":    "src-ukrbonds/collector.py",
    "freight":     "src-freight/collector.py",
    "newswatch":   "src-newswatch/collector.py",
    "indicators":  "tp-console/indicators.py",
    "charts":      "tp-console/charts.py",
    "report":      "tp-console/report.py",
}

__all__ = list(_SOURCES)


def _load(name):
    path = _ROOT / "skills" / _SOURCES[name]
    spec = importlib.util.spec_from_file_location(f"tp.{name}", path)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "tp"            # 相对导入 from . import X 依赖此值
    sys.modules[f"tp.{name}"] = mod   # 先注册后执行,防重入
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
