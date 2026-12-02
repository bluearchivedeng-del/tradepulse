"""规则快速结案与瞬时剧集去重（零模型成本短路逻辑）。

覆盖三条确定性防噪音防烧 token 通道：
  1. 已知瞬时错误签名（499 网关锁 / ArcGIS 429 配额 / DNS 断网）且表新鲜；
  2. 历史病历已证实 transient_no_fix（且有自愈记录）且表新鲜；
  3. 单跑实测通过且无静默零写入/局部失败 → step_reproduce 0-token 快结。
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
            "回补(判例:11-07 四表 429、11-17 双层 499,次日皆自愈;11-24 实测"
            "该形态为上游配额被他人占满/网关锁,本侧无修复动作可取)。事件已"
            "入库计数:表超容忍窗由新鲜度哨兵另行报警(升级边界)。"
        ),
        "evidence": [f"[定位] 错误签名命中已知瞬时族:{label};{mod} 各表均在"
                     "容忍窗内 → 复现与模型决策均无需消耗(DESIGN §7b)"],
    }


def casebook_transient_close(
    incident: dict, case: dict | None, fresh_ok: bool | None
) -> dict | None:
    """历史病历证实的瞬时/波动规则结案（纯函数）。"""
    if fresh_ok is not True or incident.get("kind", "error") != "error":
        return None
    if not case or case.get("disposition") != "transient_no_fix":
        return None
    if (case.get("auto_resolved_count") or 0) < 1:
        return None
    mod = incident["module"]
    cid = case.get("id", "?")
    res_n = case.get("auto_resolved_count", 0)
    occ_n = case.get("occurrences", 0)
    return {
        "hypothesis": "T_transient",
        "verdict": "diagnosed",
        "fix_proposal": (
            f"命中历史病历 #{cid}(瞬时/波动无需改码,历史出现 {occ_n} 次、自愈 {res_n} 次),"
            f"且 {mod} 各表均在新鲜度容忍窗内,规则结案不改代码。"
            "若后续持续恶化导致表超容忍窗,新鲜度哨兵将自动打破短路并升级排查。"
        ),
        "evidence": [
            f"[病历命中] #{cid} 历史证实为瞬时波动(自愈 {res_n} 次)且 {mod} 表数据新鲜 "
            "→ 跳过复现与模型决策(DESIGN §21)"
        ],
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
            "维持现状并由日常增量重叠窗兜底；事件已记入诊断史与病历库，"
            "若 7 日内同类故障复发 ≥3 次或对应表超出新鲜度容忍窗，将自动升级排查。"
        ),
        "evidence": [
            "[复现·快结] 单跑采集通过且无静默异常 → 跳过模型直结为 T_transient/diagnosed(0 token)"
        ],
    }


def _match_known_transient_case(module: str, error: str) -> tuple[bool, dict | None]:
    """判断错误是否命中硬编码瞬时签名或病历 transient_no_fix。"""
    if transient_signature(error):
        return True, None
    try:
        case = incident_store.lookup_case(module, error)
    except Exception:  # noqa: BLE001
        return False, None
    if (
        case
        and case.get("disposition") == "transient_no_fix"
        and (case.get("auto_resolved_count") or 0) >= 1
    ):
        return True, case
    return False, case


def try_ingest_transient_close(
    incident: dict,
    *,
    fresh_fn: Callable[[str], bool | None] = module_fresh_enough,
) -> dict | None:
    """ingest 节点入口瞬时短路（签名命中或病历 transient_no_fix + 表新鲜）。"""
    if incident_store.is_replay_incident(incident):
        return None
    mod = incident["module"]
    err = incident.get("error", "")
    matched, case = _match_known_transient_case(mod, err)
    if not matched:
        return None
    fresh_ok = fresh_fn(mod)
    if case is None:
        return transient_close(incident, fresh_ok)
    return casebook_transient_close(incident, case, fresh_ok)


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
    matched, _ = _match_known_transient_case(mod, err)
    if not matched or fresh_fn(mod) is not True:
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
