"""结构化观测摘要导出（reality_console/summary.json）。

为后续 LangGraph AI 分析报告 Agent 提供与 HTML 控制台同口径的机器可读指标快照，
避免 AI 侧重复编写 SQL/分位逻辑或解析 HTML。
"""
import datetime as _dtm
import json
from pathlib import Path


def _serialize_anomaly(item) -> dict:
    """将 _render_anomalies 收集的异常元组转为结构化字典。"""
    if isinstance(item, dict):
        return item
    if isinstance(item, (list, tuple)):
        keys = ("section", "name", "metric", "latest", "pct", "yoy", "chart", "priority")
        return {k: v for k, v in zip(keys, item)}
    return {"raw": str(item)}


def build_summary(
    *,
    as_of: dict,
    tn_anoms: list,
    cp_anoms: list,
    eastasia_ok: bool,
) -> dict:
    """构建结构化观测摘要对象。"""
    return {
        "schema_version": 1,
        "generated_utc": _dtm.datetime.now(_dtm.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of_dates": as_of,
        "anomaly_counts": {
            "tradenow_extreme": len(tn_anoms),
            "chokepoint_extreme": len(cp_anoms),
            "total": len(tn_anoms) + len(cp_anoms),
        },
        "anomalies": {
            "tradenow": [_serialize_anomaly(a) for a in tn_anoms],
            "chokepoints": [_serialize_anomaly(a) for a in cp_anoms],
        },
        "sections_status": {
            "eastasia_rendered": eastasia_ok,
        },
    }


def write_summary(root: Path, payload: dict) -> Path:
    """将结构化摘要写入 reality_console/summary.json。"""
    out = root / "summary.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out
