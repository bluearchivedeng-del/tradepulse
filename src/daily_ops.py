"""日常自愈编排（扫描 + 哨兵 → 并行诊断 → 病历沉淀 → 强 bug 沙箱直修 → 日报/ATTENTION）。"""
import asyncio
import json
import os
from pathlib import Path
import time

from . import config
from .codeagent import runner as code_runner
from .graph import nodes as N
from .registry import RETIRED
from .tools import freshness as fw, incident_store, read_log, read_runbook


def default_trace_tag(tag: str) -> None:
    """未显式设 TPA_LLM_TRACE_TAG 时按子命令分档（daily/repair）。"""
    if not os.environ.get("TPA_LLM_TRACE_TAG", "").split("#", 1)[0].strip():
        os.environ["TPA_LLM_TRACE_TAG"] = tag


def filter_scan_incidents(hits: list[dict], *, dedup: bool = True) -> list[dict]:
    """扫描结果统一过滤：停采过滤 + 24h 同错去重 + 已知瞬时剧集去重。"""
    incidents = [
        {
            "module": h["module"],
            "error": h["error"],
            "source": "scan",
            **({"leg": h["leg"]} if h.get("leg") else {}),
        }
        for h in hits
        if h["module"] not in RETIRED
    ]
    if dedup:
        incidents = [
            i for i in incidents
            if not incident_store.seen_recent(i["module"], i["error"])
            and not N.transient_episode_reported(i)
        ]
    return incidents


def run_supervisor(incidents: list[dict]) -> tuple[str, list[dict]]:
    from .graph.supervisor import build_supervisor
    sup = build_supervisor()
    final = asyncio.run(sup.ainvoke({"incidents": incidents}, config={"recursion_limit": 60}))
    return final.get("aggregate", ""), final.get("results", [])


def attempt_inline_repairs(
    results: list[dict],
    *,
    verify_live: bool = True,
    max_repairs: int = 1,
) -> list[dict]:
    """诊断后对筛选出的强 bug 当场触发沙箱改码，闸①②全过落盘 READY-AUTO-APPLY.json。"""
    manifest = config.ready_patch_manifest()
    if manifest.exists():
        try:
            manifest.unlink()
        except OSError:
            pass

    events: list[dict] = []
    repaired_count = 0
    for r in results:
        if r.get("verdict") != "needs_human":
            continue
        mod = r.get("module", "?")
        err = r.get("full_error") or r.get("error") or ""
        try:
            case = incident_store.lookup_case(mod, err)
        except Exception:  # noqa: BLE001
            case = None
        fresh_ok = N._module_fresh_enough(mod)
        should, reason = code_runner.classify_strong_bug(r, case, fresh_ok=fresh_ok)
        if not should:
            events.append({
                "module": mod, "action": "skipped", "reason": reason,
                "observing": bool(case and case.get("disposition") == "observing"),
            })
            print(f"[auto-repair] 跳过 {mod}: {reason}")
            continue
        if repaired_count >= max_repairs:
            events.append({
                "module": mod, "action": "deferred",
                "reason": f"本轮自动修复已达上限({max_repairs} 例),留待下轮或人工",
            })
            continue
        if not config.sandboxed() or config.CODE_AGENT == "off":
            events.append({
                "module": mod, "action": "unavailable",
                "reason": f"未在沙箱或 code agent 已关闭(CODE_AGENT={config.CODE_AGENT})",
            })
            continue

        print(f"—— [auto-repair] 判定 {mod} 为强 bug({reason}),启动沙箱修复 ——")
        repaired_count += 1
        try:
            res = code_runner.run_code_agent(
                mod, r.get("fix_proposal", ""),
                case_id=f"auto-{mod}",
                verify_live=verify_live,
                error=err,
                is_replay=False,
            )
        except Exception as e:  # noqa: BLE001——修复异常绝不拖垮日报与快照发布
            err_msg = f"{type(e).__name__}: {e}"
            incident_store.record_repair(
                module=mod, error=err, status="error",
                trigger_source="agent-day", note=err_msg,
            )
            events.append({"module": mod, "action": "error", "reason": err_msg})
            print(f"[auto-repair] {mod} 修复异常: {err_msg}")
            continue

        status, outcome_reason = code_runner.record_repair_outcome(
            res, module=mod, error=err, trigger_source="agent-day",
        )
        if status == "patch_pending":
            sig = res.get("error_sig") or incident_store.error_signature(err)
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps({
                "module": mod,
                "error_sig": sig,
                "hypothesis": r.get("hypothesis", "-"),
                "target": res.get("target", ""),
                "patch_file": Path(res["patch"]).name,
                "note": res.get("note", ""),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            events.append({
                "module": mod, "action": "ready_for_apply",
                "reason": f"闸①verify+闸②对拍通过({outcome_reason[:80]})",
                "patch": res.get("patch", ""),
            })
            print(f"[auto-repair] {mod} 补丁就绪(闸①②通过): {res['patch']}")
        else:
            ev = {"module": mod, "action": status, "reason": outcome_reason}
            if status != "refused":
                ev["patch"] = res.get("patch", "")
            events.append(ev)
            print(f"[auto-repair] {mod} {status}: {outcome_reason}")
    return events


def run_agent_day(args) -> int:
    """日常档入口：扫描 + 哨兵 → 批诊断 → 病历自愈沉淀 → 强 bug 直修 → 汇总与病历本导出。"""
    default_trace_tag("daily")
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] tradepulse 日常档开始")
    today_str = time.strftime("%Y-%m-%d")
    stamp = today_str.replace("-", "")

    hits = read_log.scan(limit=10, today_only=True)
    incidents = filter_scan_incidents(hits, dedup=True)

    seen_mods = {i["module"] for i in incidents}
    wd = [
        i for i in fw.watchdog_incidents()
        if i["module"] not in seen_mods
        and not incident_store.seen_recent(i["module"], i["error"])
    ]
    incidents += wd

    aggregate, results = run_supervisor(incidents) if incidents else ("", [])

    # 病历自愈沉淀：前日 observing 的疑似波动若今日无报错且表新鲜，升级 transient_no_fix
    recovered: list[dict] = []
    error_mods_today = {h["module"] for h in hits} | {w["module"] for w in wd}
    try:
        fresh_map = fw.collect()
        if fresh_map:
            stale_mods = {f["module"] for f in fw.evaluate(fresh_map)}
            healthy_mods = set(read_runbook.known_modules()) - stale_mods
            recovered = incident_store.mark_recovered_cases(
                error_modules_today=error_mods_today,
                healthy_modules=healthy_mods,
                today=today_str,
            )
            for c in recovered:
                print(f"[casebook] 病历 #{c['id']}({c['module']}) 今日无错且表新鲜 → 自动归档为瞬时无需改码")
    except Exception:  # noqa: BLE001——库不可用时跳过沉淀
        pass

    auto_repair = bool(getattr(args, "auto_repair", False) or config.auto_repair_enabled())
    repair_events = (
        attempt_inline_repairs(results, verify_live=not getattr(args, "no_verify", False))
        if auto_repair and results
        else []
    )
    checked_mods = {e["module"] for e in repair_events}
    observing_mods = {
        e["module"] for e in repair_events
        if e.get("action") == "skipped" and e.get("observing")
    }
    for r in results:
        mod = r.get("module", "")
        if r.get("verdict") == "needs_human" and mod not in checked_mods:
            try:
                c = incident_store.lookup_case(mod, r.get("full_error") or r.get("error") or "")
                if c and c.get("disposition") == "observing":
                    observing_mods.add(mod)
            except Exception:  # noqa: BLE001
                pass

    attention = [
        r for r in results
        if r.get("verdict") in ("needs_human", "blind_spot", "error")
        and r.get("module") not in observing_mods
    ]

    alive, evidence = fw.chain_alive()
    if not alive:
        attention.insert(0, {
            "module": "(采集链)", "verdict": "error", "hypothesis": "-",
            "error": f"daily.log 断链迹象:{evidence}——查采集档运行记录与 daily.sh(附录 C 判例)",
        })

    rec = [
        r for r in incident_store.recurrence()
        if r["module"] not in RETIRED
        and (r["module"] in error_mods_today or (r.get("last") or "").startswith(today_str))
    ]
    for r in rec:
        attention.append({
            "module": r["module"], "verdict": "recurrence",
            "hypothesis": r["hypothesis"],
            "error": f"7 日内第 {r['count']} 次事件(最近 {r['last']})——"
                     "按 T 判例升级排查,勿再按瞬时自愈关闭",
        })

    try:
        cb_path = incident_store.export_casebook_md()
    except Exception:  # noqa: BLE001
        cb_path = None

    s = incident_store.stats()
    cb_st = incident_store.casebook_stats()
    cb_bd = cb_st["by_disposition"]
    recent_lines = [
        f"- #{r['id']} {r['ts']} {r['module']} → {r['verdict']}({r['hypothesis']})"
        for r in incident_store.recent(10)
    ]
    chain_tag = "" if alive else " + 采集链断链"
    lines = [
        f"# tradepulse 日常汇总 · {today_str}",
        f"- 断源 {len(hits)} 个 | 哨兵 {len(wd)} 项{chain_tag} | 今日批 {len(results)} 例"
        f"(需关注 {len(attention)}) | 累计 {s['total']} 例 | token {s['tokens']}",
        f"- 病历库: 共 {cb_st['total']} 份(已自动修复 {cb_bd.get('auto_fixed', 0)} / "
        f"瞬时无需改码 {cb_bd.get('transient_no_fix', 0)} / 观察中 {cb_bd.get('observing', 0)} / "
        f"补丁待人审 {cb_bd.get('patch_pending', 0)} / 待人工 {cb_bd.get('needs_human', 0)} / "
        f"盲区 {cb_bd.get('blind_spot', 0)} / 拒绝改码 {cb_bd.get('refused', 0)})",
        "",
        "## 今日断源(daily.log,同模块取最新)",
        *([f"- {h['module']}: {h['error'][:100]}" for h in hits] or ["- 无"]),
        "",
        *aggregate.splitlines(),
    ]
    if recovered:
        lines += [
            "",
            "## 病历自愈沉淀(次日恢复 → 归档为瞬时无需改码)",
            *[f"- 病历 #{c['id']} **{c['module']}** (`{c['error_sig'][:70]}`) · 累计自愈 {c['auto_resolved_count']} 次"
              for c in recovered],
        ]
    if repair_events:
        lines += [
            "",
            "## 强 Bug 判定与自动修复",
            *[f"- **{e['module']}** → `{e['action']}`: {e['reason']}"
              + (f" (`{e['patch']}`)" if e.get("patch") else "")
              for e in repair_events],
        ]
    lines += ["", "## 最近诊断(事件存储)", *(recent_lines or ["- (空)"])]

    config.ensure_dirs()
    reports_dir = config.reports_dir()
    daily = reports_dir / f"daily-{stamp}.md"
    daily.write_text("\n".join(lines), encoding="utf-8")
    if attention:
        att = reports_dir / f"ATTENTION-{stamp}.md"
        att.write_text(
            f"# 需要人关注 · {today_str}\n\n"
            + "\n".join(
                f"- **{r['module']}** → {r['verdict']}({r.get('hypothesis')}): "
                f"{r.get('error', '')[:120]}" for r in attention
            ),
            encoding="utf-8",
        )
        print(f"⚠ 需人关注 {len(attention)} 例 → {att}")
    if cb_path:
        print(f"病历本已导出 {cb_path}")
    print(f"汇总已写 {daily}")
    return 0
