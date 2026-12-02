"""规则快速结案与瞬时剧集去重（零模型成本短路逻辑）。

覆盖两条确定性防噪音防烧 token 通道：
  1. 已知瞬时错误签名（499 网关锁 / ArcGIS 429 配额 / DNS 断网）且表新鲜；
  2. 单跑实测通过且无静默零写入/局部失败 → step_reproduce 0-token 快结。
所有通道在离线 replay 或表超容忍窗时自动关闭，宁可多诊断一次也不静默漏报。
"""
from typing import Callable

from ..registry import CADENCE
from ..tools import freshness, incident_store, run_one

_TRANSIENT_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("token required", "PortWatch 499 网关锁"),
    ("maximum allowed request units", "ArcGIS 429 配额(他人占满)"),
    ("name resolution", "DNS 解析失败(断网面)"),
)


def transient_signature(error: str) -> str | None:
    """错误文本 → 命中的瞬时签名说明；未命中返回 None。"""
    low = (error or "").lower()
    for needle, label in _TRANSIENT_SIGNATURES:
        if needle in low:
            return label
    return None


def module_fresh_enough(module: str) -> bool | None:
    """该模块全部在册表是否都在新鲜度容忍窗内（True/False/None 不可知）。"""
    if not any(m == module for _, (m, _) in CADENCE.items()):
        return None
    try:
        findings = freshness.evaluate(freshness.collect())
    except Exception:  # noqa: BLE001——新鲜度不可知 → 放行完整诊断
        return None
    return not any(f["module"] == module for f in findings)


def transient_close(incident: dict, fresh_ok: bool | None) -> dict | None:
    """已知瞬时形态规则结案（纯函数）。"""
    if fresh_ok is not True or incident.get("kind", "error") != "error":
        return None
    label = transient_signature(incident.get("error", ""))
    if label is None:
        return None
    mod = incident["module"]
    return {
        "hypothesis": "T_transient",
        "verdict": "diagnosed",
        "fix_proposal": (
            f"已知瞬时形态({label}),规则结案:错误签名匹配,且 {mod} 各表均在"
            "新鲜度容忍窗内。采集层按尾形缺口+12 天重叠窗设计,次日增量自动"
            "回补。事件已入库计数:表超容忍窗由新鲜度哨兵另行报警(升级边界)。"
        ),
        "evidence": [f"[定位] 错误签名命中已知瞬时族:{label};{mod} 各表均在"
                     "容忍窗内 → 复现与模型决策均无需消耗"],
    }


def post_reproduce_transient_close(incident: dict, rep: dict) -> dict | None:
    """单跑自愈零成本快速闭环：活事件 + error + 单跑通过 + 无静默退化 → 直结。"""
    if incident_store.is_replay_incident(incident):
        return None
    if incident.get("kind", "error") != "error":
        return None
    if not rep or not bool(rep.get("ok")):
        return None
    if run_one.detect_silent_failure(rep.get("tail", ""), include_zero_write=True) is not None:
        return None
    mod = incident["module"]
    dur = f", {rep['duration_s']}s" if rep.get("duration_s") else ""
    return {
        "hypothesis": "T_transient",
        "verdict": "diagnosed",
        "llm": "rule",
        "fix_proposal": (
            f"单跑自愈零成本结案：{mod} 实跑复现通过(exit=0{dur})，"
            "原报错未复现且输出无静默零写入或局部失败信号，确认为瞬时波动无需改码。"
            "维持现状并由日常增量重叠窗兜底；若 7 日内同类故障复发 ≥3 次或对应表超出新鲜度容忍窗，"
            "将自动升级排查。"
        ),
        "evidence": [
            "[复现·快结] 单跑采集通过且无静默异常 → 跳过模型直结为 T_transient/diagnosed(0 token)"
        ],
    }


def try_ingest_transient_close(
    incident: dict,
    *,
    fresh_fn: Callable[[str], bool | None] = module_fresh_enough,
) -> dict | None:
    """ingest 节点入口瞬时短路（已知签名命中 + 表新鲜）。"""
    if incident_store.is_replay_incident(incident):
        return None
    if not transient_signature(incident.get("error", "")):
        return None
    return transient_close(incident, fresh_fn(incident["module"]))


def _episode_hours(module: str) -> int:
    days = max((d for _, (m, d) in CADENCE.items() if m == module), default=0)
    return days * 24


def transient_episode_reported(
    incident: dict,
    *,
    fresh_fn: Callable[[str], bool | None] = module_fresh_enough,
) -> bool:
    """扫描层瞬时剧集去重：同类已知瞬时错误在表容忍窗内已规则结案过则整例跳过。"""
    mod = incident["module"]
    err = incident.get("error", "")
    if not transient_signature(err) or fresh_fn(mod) is not True:
        return False
    try:
        last = incident_store.latest_for(mod, err, hours=_episode_hours(mod))
    except Exception:  # noqa: BLE001——存储不可读 → 不敢跳过
        return False
    return bool(
        last
        and last["verdict"] == "diagnosed"
        and last["llm"] == "rule"
        and last["hypothesis"] == "T_transient"
    )
