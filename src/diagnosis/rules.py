"""断源诊断确定性规则层：分级→确定性结案（conclude）+ 前置 0-token 瞬时短路（shortcuts）。

纯诊断形态：本层只产出「结论 + 结案说明」，不起草修复方案，也不存在任何
改码/改配置动作；结案说明仅作根因定性去向提示（已自愈/转人工/声明盲区）。
"""
from typing import Callable

from ..registry import CADENCE
from ..tools import freshness, incident_store, run_one

# ---- 确定性结案（分级假设 → verdict + 结案说明，零 token）----

# verdict 语义: diagnosed=已自愈或无需处理 / needs_human=需人工排查 / blind_spot=声明盲区
VERDICT_BY_HYPOTHESIS: dict[str, str] = {
    "T_transient": "diagnosed",
    "A_endpoint": "needs_human",
    "B_config": "needs_human",
    "C_parser": "needs_human",
    "D_spa": "needs_human",
    "E_dead": "blind_spot",
    "unknown": "needs_human",
}

DISPOSITION_NOTES: dict[str, str] = {
    "T_transient": (
        "瞬时故障:单跑已恢复,无需处理。维持现状由日常增量重叠窗兜底;"
        "7 日内复发≥3 次将自动升级排查。"
    ),
    "A_endpoint": (
        "端点/请求参数级:故障稳定复现,指向端点迁移、请求参数越界或持续限流"
        "形态,需人工对照该模块 docstring 判例核查端点与参数。"
    ),
    "B_config": (
        "配置/环境级:指向源侧 id/行号/列名变更或代理/网络环境问题,"
        "需人工核对 config.json 对应节与运行环境。"
    ),
    "C_parser": (
        "解析级:请求可达但落表异常(HTTP 200 而 0 行/值错乱,如 kerning "
        "散空格、表头漂移判例),需人工对照原始响应定位解析差异。"
    ),
    "D_spa": (
        "SPA/JS 渲染端点:curl 取证仅得空壳,需浏览器渲染定位真实 XHR 接口"
        "(仅调研定位,不进采集链);会话绑定或站点挑战墙即止步。"
    ),
    "E_dead": (
        "站点边界(403/签名头/付费墙):按判例不绕墙,走官方镜像或声明盲区。"
    ),
    "unknown": (
        "证据不足,转人工。附全部证据链,建议从单跑复现的完整异常栈与"
        "表内区间核查入手。"
    ),
}


def conclude(hyp: str) -> dict:
    """分级假设 → 确定性结案 {verdict, conclusion};未知假设按 unknown 处理。"""
    key = hyp if hyp in VERDICT_BY_HYPOTHESIS else "unknown"
    return {"verdict": VERDICT_BY_HYPOTHESIS[key], "conclusion": DISPOSITION_NOTES[key]}


# ---- 确定性快速结案与瞬时剧集去重（0 token 短路）----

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
    if not any(m == module for m, _ in CADENCE.values()):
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
        "conclusion": (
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
        "conclusion": (
            f"单跑自愈零成本结案：{mod} 实跑复现通过(exit=0{dur})，"
            "原报错未复现且输出无静默零写入或局部失败信号，确认为瞬时波动无需处理。"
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
    if incident_store.is_replay_incident(incident) or incident.get("kind", "error") != "error":
        return None
    if not transient_signature(incident.get("error", "")):
        return None
    return transient_close(incident, fresh_fn(incident["module"]))


def _episode_hours(module: str) -> int:
    days = max((d for m, d in CADENCE.values() if m == module), default=0)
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
