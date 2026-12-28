"""tradepulse 运行时懒加载装载器（PEP 562）。

将 skills/ 下各技能模块按装载名暴露为 tp.<name>，对外模块名保持完全兼容。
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
    "indicators":  "tp-console/indicators.py",
    "charts":      "tp-console/charts.py",
    "krzh":        "tp-console/krzh.py",
}

_COLLECTORS = {
    # IMF PortWatch
    "portwatch":    "src-portwatch/collector.py",
    "tradenow":     "src-portwatch/tradenow.py",
    # USDA 粮食与对华装船
    "usda":         "src-usda/psd.py",
    "context":      "src-usda/fgis.py",
    "exportsales":  "src-usda/esr.py",
    # 独立宏观/风险哨兵
    "ukrbonds":     "src-ukrbonds/collector.py",
    "freight":      "src-freight/collector.py",
    "newswatch":    "src-newswatch/collector.py",
    # 东亚外贸快源（按国别收拢为 3 个技能目录）
    "koreacustoms": "src-korea/customs.py",
    "koreakcs":     "src-korea/kcs.py",
    "taiwan":       "src-taiwan/monthly.py",
    "taiwanitem":   "src-taiwan/items.py",
    "vietnam":      "src-vietnam/monthly.py",
    "vnfast":       "src-vietnam/fast.py",
    # 台湾证交所月营收（主机 mopsov.twse.com.tw，与财政部腿 taiwan/taiwanitem 不同组）
    "twse":         "src-twse/collector.py",
    # 美国能源信息署 EIA Open Data API v2（周度石油/天然气库存 + STEO；仅 eia 子进程注入 EIA_API_KEY）
    "eia":          "src-eia/collector.py",
    # IEA / OPEC 月报原文留档（同一文件两个入口 run_iea_omr / run_opec_momr；产出原文触发 tp-extract）
    "iea_omr":      "src-oil/reports.py",
    "opec_momr":    "src-oil/reports.py",
    # 全球库存拼图与原油期限结构（2026-12-27 接入）
    "jodi":         "src-jodi/collector.py",
    "paj":          "src-paj/collector.py",
    "oilcurve":     "src-oilcurve/curve.py",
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
