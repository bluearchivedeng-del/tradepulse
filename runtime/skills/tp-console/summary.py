"""结构化观测摘要导出（reality_console/summary.json）。

为后续 LangGraph AI 分析报告 Agent 提供与 HTML 控制台同口径的机器可读指标快照，
避免 AI 侧重复编写 SQL/分位逻辑或解析 HTML。
"""
import datetime as _dtm
import json
from pathlib import Path


def _serialize_anomaly(item) -> dict:
    """将 _reg 登记的异常字典投影为纯结构化字段（剔除 HTML fig 与内部排序键 dev）。"""
    if isinstance(item, dict):
        st = item.get("st")
        return {
            "cat": item.get("cat"),
            "title": item.get("title"),
            "pri": item.get("pri"),
            "st": dict(st) if isinstance(st, dict) else st,
        }
    return {"raw": str(item)}


def build_summary(
    *,
    as_of: dict,
    tn_anoms: list,
    cp_anoms: list,
    eastasia_ok: bool,
    token_usage: dict | None = None,
    daily_brief: dict | None = None,
    twse_revenue: dict | None = None,
    energy: dict | None = None,
) -> dict:
    """构建结构化观测摘要对象。"""
    payload = {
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
            "energy_rendered": energy is not None,
        },
    }
    if token_usage is not None:
        payload["token_usage"] = dict(token_usage)
    if daily_brief is not None:
        payload["daily_brief"] = dict(daily_brief)
    if twse_revenue:
        payload["twse_revenue"] = dict(twse_revenue)
    if energy:
        # §九 能源时钟纯数值口径(STEO 隐含供需差/跨月修订/OPEC 余能/OECD 库存及可用天数/分国别产需),零 HTML,供研究 Agent 直接引用
        payload["energy"] = dict(energy)
    return payload


def write_summary(root: Path, payload: dict) -> Path:
    """将结构化摘要写入 reality_console/summary.json。"""
    out = root / "summary.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out
