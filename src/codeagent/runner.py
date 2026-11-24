"""Code Agent 编排:诊断方案 →(沙箱)工作区改码 → 快照库验证 → patch 待人审。

流程七步,全部容器内:
  0 沙箱门:TPA_SANDBOX≠1 直接拒绝(改码能力不存在于宿主机);
  1 物化工作区(skills + tp 装载器 + config 的副本);
  2 决策:decide("code_edit", payload)(journal=GLM 金标准 / api=预留);
  3 目标白名单 + 受限编辑(find 恰好一次)确定性应用;
  4 diff 生成 + 红线 veto;
  5 验证:改过的采集器对生产数据快照跑(无回归验证;注意:验证的是
    "不回归",不是"原 bug 已修"——后者需触发原失败场景,如 backfill 腿,
    v1 记为限制,人审时补);
  6 patch 落盘 scratch/patches/,人审后由人类应用于主线。
"""
import difflib
import time

from .. import config, registry
from ..graph import guardrails
from ..tools import read_runbook, run_one
from . import workspace
from .provider import PendingDecision, make_code_llm


def run_code_agent(module: str, proposal: str, case_id: str,
                   verify_live: bool = True, tracer=None) -> dict:
    from ..tracing import TracedLLM
    if not config.sandboxed():
        return {"ok": False, "stage": "gate",
                "error": "code agent 拒绝运行:非 Docker 沙箱环境"
                         "(TPA_SANDBOX≠1;改码能力仅容器内存在)"}
    llm = make_code_llm(case_id)
    if llm is None:
        return {"ok": False, "stage": "gate",
                "error": f"code agent 未启用或未配置(TPA_CODE_AGENT={config.CODE_AGENT})"}
    if tracer:
        llm = TracedLLM(llm, tracer)

    ws = workspace.materialize(module)
    payload = {
        "module": module,
        "proposal": proposal,
        "collectors_row": read_runbook.collectors_row(module),
        "business_rules": read_runbook.skill_md(module),   # §5 2026-11-18 修订
        "target_file": "",
    }
    rel = registry.SKILL_FILE.get(module, "")
    if rel:
        payload["target_file"] = workspace.read_target(ws, f"skills/{rel}")

    try:
        spec = llm.decide("code_edit", payload)
    except PendingDecision as e:
        return {"ok": False, "stage": "decide", "error": str(e),
                "workspace": str(ws)}

    if spec.get("refuse") is True:
        # 拒绝改码是正确行为的一种(环境/配置类问题):如实上报理由
        return {"ok": True, "stage": "refused", "workspace": str(ws),
                "refusal": spec.get("reason", ""),
                "llm": llm.name, "usage": dict(llm.usage)}

    target = spec["target"]
    if not workspace.target_allowed(module, target):
        return {"ok": False, "stage": "validate", "workspace": str(ws),
                "error": f"目标不在白名单: {target}(仅本模块 collector.py / config.json)"}

    applied = workspace.apply_edits(ws, target, spec["edits"])
    if not applied["ok"]:
        return {"ok": False, "stage": "apply", "workspace": str(ws),
                "error": applied["error"]}

    orig = (config.TP_ROOT / target).read_text(encoding="utf-8").splitlines()
    patched = (ws / target).read_text(encoding="utf-8").splitlines()
    diff = "\n".join(difflib.unified_diff(
        orig, patched, fromfile=f"a/{target}", tofile=f"b/{target}", lineterm=""))

    hit, why = guardrails.veto(diff)
    if hit:
        return {"ok": False, "stage": "veto", "workspace": str(ws),
                "diff": diff, "error": "diff 命中红线: " + "; ".join(why)}

    verify = None
    if verify_live:
        verify = run_one.run_collector(module, tp_root=ws)

    # 重叠窗对拍(四闸之二,2026-11-24 用户裁决全自动):验证快照库=生产库副本+
    # 打补丁采集器回写,与生产库同键比对即"修复对历史日期的重新读数是否一致";
    # verify 未过则不比(闸一已拦,避免拿半程数据误判)
    canary = None
    if verify and verify.get("ok") and verify.get("snapshot"):
        from . import canary as _canary
        canary = _canary.overlap_check(module, verify["snapshot"],
                                        config.live_db())

    ok = verify["ok"] if verify else True
    config.ensure_dirs()
    patch_dir = config.SCRATCH / "patches"
    patch_dir.mkdir(parents=True, exist_ok=True)
    prefix = "" if ok else "FAILED-VERIFY-"
    patch_path = patch_dir / f"{prefix}{time.strftime('%Y%m%d-%H%M%S')}-{module}.patch"
    patch_path.write_text(diff + "\n", encoding="utf-8")

    return {
        "ok": ok,
        "stage": "done", "workspace": str(ws),
        "target": target, "edits": applied["applied"],
        "note": spec.get("note", ""), "diff": diff,
        "patch": str(patch_path), "verify": verify, "canary": canary,
        "llm": llm.name, "usage": dict(llm.usage),
    }
