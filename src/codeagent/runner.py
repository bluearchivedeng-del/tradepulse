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
import os
import time

from .. import config, registry
from ..graph import guardrails
from ..tools import incident_store, read_runbook, run_one
from . import canary as _canary
from . import security, workspace
from .provider import make_code_llm

_REPAIRABLE_HYPOTHESES = frozenset({"A_endpoint", "B_config", "C_parser"})


def classify_strong_bug(
    result: dict,
    case: dict | None,
    *,
    fresh_ok: bool | None,
    cooldown_hours: int = 72,
) -> tuple[bool, str]:
    """分层强 bug 判定(纯函数,DESIGN §21):决定诊断结论是否当场触发自动改码。

    返回 (should_repair, reason):
      - 仅服务 needs_human + error + 复现确认失败 + A/B/C 可改码分级;
      - 命中病历冷却期(近期已尝试修复/拒绝)则跳过,防每日重复烧 token;
      - 429/超时/5xx/连接波动等疑似瞬时错误:首次仅记入 observing 观察,
        仅当跨 ≥2 个自然日持续复现或表超容忍窗(fresh_ok=False)才升级为强 bug;
      - 其余确定性破损(400/404/301/解析异常/请求形态 403 且复现失败)当场直接修。"""
    if result.get("verdict") != "needs_human":
        return False, f"结论为 {result.get('verdict') or '?'},无需改码"
    if result.get("kind", "error") != "error":
        return False, "数据质量类事件(data_quality)不走自动改码"
    if result.get("reproduce_ok") is True:
        return False, "单跑复现已恢复,属瞬时波动无需改码"
    hyp = result.get("hypothesis") or "unknown"
    if hyp not in _REPAIRABLE_HYPOTHESES:
        return False, f"假设分级 {hyp} 不在自动改码范围(仅 A_endpoint/B_config/C_parser)"
    if case and case.get("disposition") == "transient_no_fix" and fresh_ok is True:
        return False, f"病历 #{case.get('id')} 已证实为瞬时波动且表新鲜,无需改码"
    if incident_store.in_repair_cooldown(case, hours=cooldown_hours):
        st = (case or {}).get("last_repair_status") or "-"
        return False, f"病历处于 {cooldown_hours}h 修复冷却期(上次状态={st}),转人工避免重复尝试"

    err = result.get("full_error") or result.get("error") or ""
    if incident_store.is_flaky_error(err):
        active_days = (case or {}).get("active_days", 1)
        if active_days >= 2 or fresh_ok is False:
            why = (f"表超新鲜度容忍窗" if fresh_ok is False
                   else f"已跨 {active_days} 天持续复现")
            return True, f"疑似限流/网络波动但{why},升级为强 bug 触发自动修复"
        return False, "首次遇到 429/超时/5xx/网络波动,先入病历观察(observing),次日自愈即归档无需改码"

    return True, f"确定性破损({hyp} 且单跑复现确认失败),判定为强 bug 当场触发自动修复"


def run_code_agent(module: str, proposal: str, case_id: str,
                   verify_live: bool = True,
                   error: str = "",
                   is_replay: bool = False) -> dict:
    if not config.sandboxed():
        return {"ok": False, "stage": "gate",
                "error": "code agent 拒绝运行:非 Docker 沙箱环境"
                         "(TPA_SANDBOX≠1;改码能力仅容器内存在)"}
    llm = make_code_llm()
    if llm is None:
        return {"ok": False, "stage": "gate",
                "error": f"code agent 未启用或未配置(TPA_CODE_AGENT={config.CODE_AGENT})"}

    ws = workspace.materialize(module)
    history = []
    if not is_replay:
        try:
            history = incident_store.casebook_for_module(module)
        except Exception:  # noqa: BLE001
            pass
    payload = {
        "module": module,
        "proposal": proposal,
        "collectors_row": read_runbook.collectors_row(module),
        "business_rules": read_runbook.skill_md(module),   # §5 2026-11-18 修订
        "casebook_history": history,                       # §21 历史病历与过往修码记录
        "target_file": "",
    }
    rel = registry.SKILL_FILE.get(module, "")
    if rel:
        payload["target_file"] = workspace.read_target(ws, f"skills/{rel}")
    if "config.json" in (proposal or ""):
        payload["config_file"] = workspace.read_target(ws, "config.json")

    prev_tag = os.environ.get("TPA_LLM_TRACE_TAG")
    switched_tag = False
    if prev_tag in (None, "", "daily"):
        os.environ["TPA_LLM_TRACE_TAG"] = "repair"
        switched_tag = True
    try:
        spec = llm.decide("code_edit", payload)
    finally:
        if switched_tag:
            if prev_tag is None:
                os.environ.pop("TPA_LLM_TRACE_TAG", None)
            else:
                os.environ["TPA_LLM_TRACE_TAG"] = prev_tag

    sig = incident_store.error_signature(error) if error else ""
    if spec.get("refuse") is True:
        # 拒绝改码是正确行为的一种(环境/配置类问题):如实上报理由
        return {"ok": True, "stage": "refused", "workspace": str(ws),
                "refusal": spec.get("reason", ""), "error_sig": sig,
                "llm": llm.name, "usage": dict(llm.usage)}

    target = spec["target"]
    if not workspace.target_allowed(module, target):
        return {"ok": False, "stage": "validate", "workspace": str(ws),
                "error": f"目标不在白名单: {target}(仅本模块 collector.py / config.json)"}

    applied = workspace.apply_edits(ws, target, spec["edits"])
    if not applied["ok"]:
        return {"ok": False, "stage": "apply", "workspace": str(ws),
                "error": applied["error"]}

    orig_text = (config.TP_ROOT / target).read_text(encoding="utf-8")
    patched_text = (ws / target).read_text(encoding="utf-8")
    diff = "\n".join(difflib.unified_diff(
        orig_text.splitlines(), patched_text.splitlines(),
        fromfile=f"a/{target}", tofile=f"b/{target}", lineterm=""))

    hit, why = guardrails.veto(diff)
    if hit:
        return {"ok": False, "stage": "veto", "workspace": str(ws),
                "diff": diff, "error": "diff 命中红线: " + "; ".join(why)}

    sec_ok, sec_reasons = security.audit_patch(target, orig_text, patched_text)
    if not sec_ok:
        return {"ok": False, "stage": "security", "workspace": str(ws),
                "diff": diff, "error": "补丁未通过静态安全审计: " + "; ".join(sec_reasons)}

    verify = None
    if verify_live:
        verify = run_one.run_collector(
            module,
            tp_root=ws,
            prepare_snapshot=lambda snap: _canary.trim_overlap_window(module, snap),
        )

    # 重叠窗对拍(四闸之二):验证前已从快照挖掉少量近期重叠窗行作探针，
    # 打补丁采集器回写后既校验同键值一致性，又校验探针行确已回写（封堵空操作补丁）。
    canary = None
    if verify and verify.get("ok") and verify.get("snapshot"):
        canary = _canary.overlap_check(
            module, verify["snapshot"], config.live_db(),
            probe_keys=verify.get("prepared"),
        )

    ok = verify["ok"] if verify else True
    config.ensure_dirs()
    patch_dir = config.SCRATCH / "patches"
    patch_dir.mkdir(parents=True, exist_ok=True)
    prefix = "" if ok else "FAILED-VERIFY-"
    safe_mod = config.safe_slug(module, "mod")
    patch_path = patch_dir / f"{prefix}{time.strftime('%Y%m%d-%H%M%S')}-{safe_mod}.patch"
    patch_path.write_text(diff + "\n", encoding="utf-8")

    return {
        "ok": ok,
        "stage": "done", "workspace": str(ws),
        "target": target, "edits": applied["applied"],
        "note": spec.get("note", ""), "diff": diff,
        "patch": str(patch_path), "verify": verify, "canary": canary,
        "error_sig": sig,
        "llm": llm.name, "usage": dict(llm.usage),
    }


def record_repair_outcome(
    res: dict,
    *,
    module: str,
    error: str,
    trigger_source: str,
    record_db: bool = True,
) -> tuple[str, str]:
    """统一归类 run_code_agent() 产出并按需写入 repairs/casebook，返回 (status, reason)。"""
    tok = (res.get("usage") or {}).get("total_tokens", 0)
    canary = res.get("canary")
    if res.get("stage") == "refused":
        status = "refused"
        reason = res.get("refusal", "")
        db_note = reason
    elif not res.get("ok"):
        status = "verify_failed" if res.get("stage") == "done" else "error"
        reason = res.get("error") or "沙箱验证未过"
        db_note = res.get("error") or res.get("note", "") or reason
    elif canary is not None and not canary["ok"]:
        status = "canary_failed"
        reason = f"重叠窗对拍未过: {canary['reason']}"
        db_note = f"{reason} | {res.get('note', '')}"
    else:
        status = "patch_pending"
        reason = res.get("note", "")
        db_note = reason

    if record_db:
        incident_store.record_repair(
            module=module,
            error=error,
            error_sig=res.get("error_sig") or None,
            status=status,
            trigger_source=trigger_source,
            target="" if status == "refused" else res.get("target", ""),
            patch_path="" if status == "refused" else res.get("patch", ""),
            patch_diff="" if status == "refused" else res.get("diff", ""),
            note=db_note,
            llm=res.get("llm", ""),
            total_tokens=tok,
        )
    return status, reason
