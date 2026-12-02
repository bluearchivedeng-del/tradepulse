"""tradepulse CLI(全部入口;速查 `python3 -m src.cli --help`)。

  check               环境自检(新人上手第一命令:检查挂载/数据库/代理/目录/模型配置)
  scan                扫描 daily.log 断源(第 0 步自动化;--run 逐个入图)
  incident            手工事件入图(-m 模块 -e 错误;--replay-fixture 借评测数据离线跑)
  replay              判例回放评测(-p auto|mock|journal|deepseek)
  tools               列工具白名单(护栏自证)
  batch               多事件并行诊断(--from-scan / --replay id,id)
  incidents           诊断历史(事件存储 scratch/incidents.db)
  casebook            历史病历与修复方案库(查表并导出 scratch/casebook.md)
  agent-day          日常档入口:扫描+哨兵→批诊断→病历自愈沉淀→强 bug 直修→汇总
  watchdog            新鲜度哨兵单独巡检(表节奏+采集链标记)
  apply               code agent:沙箱改码+验证+patch(仅容器内,手动调试/重演用)
  mark-applied        CI 闸三闸四收尾:回写病历修复状态并刷新 casebook.md
"""
import argparse
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import time
from urllib.parse import urlparse

from . import config
from .evals import runner
from .graph.nodes import transient_episode_reported
from .registry import RETIRED
from .tools import TOOLS, incident_store, query_db, read_log


def _filter_scan_incidents(hits: list[dict], *, dedup: bool = True) -> list[dict]:
    """扫描结果统一过滤(供 scan --run / batch --from-scan / agent-day 共用):
    1. 过滤停采模块的历史错误行(避免反复落无效误报记录);
    2. 24h 内已记录过的同模块同错误自动去重(防止手动跑批把单次故障刷成『7日惯犯』);
    3. 已报过的已知瞬时形态剧集整例跳过——同一错误在容忍窗内只报一次
       (2026-11-24 用户裁决;升级边界=表超容忍窗,由哨兵负责)。"""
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
            and not transient_episode_reported(i)
        ]
    return incidents


def cmd_check(_args):
    """新人上手环境自检:一键核查挂载、数据库、写权限、代理连通性与模型配置。"""
    print("=== tradepulse 环境自检 ===")
    ok_all = True

    # 1. 被诊目标(patient 子树,容器内 ro 挂载为 /srv/trade-pulse)与生产库
    tp_exists = config.TP_ROOT.exists()
    db_path = config.live_db()
    db_ok = False
    if tp_exists and db_path.exists():
        try:
            conn = query_db.ro_connect(db_path)
            try:
                conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            finally:
                conn.close()
            db_ok = True
        except sqlite3.Error:
            db_ok = False
    print(f"  [1/5] 被诊目标(patient) : {'✓ 正常' if tp_exists else '⚠ 缺失(仅影响 live 采集复现)'} ({config.TP_ROOT})")
    print(f"  [2/5] 生产库只读访问   : {'✓ 正常' if db_ok else '⚠ 未就绪(离线评测不受影响)'} ({db_path})")

    # 2. scratch 写权限
    scratch_ok = False
    try:
        config.ensure_dirs()
        probe_file = config.SCRATCH / ".check_write"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
        scratch_ok = True
    except OSError:
        ok_all = False
    print(f"  [3/5] scratch 写权限   : {'✓ 正常' if scratch_ok else '✗ 不可写'} ({config.SCRATCH})")

    # 3. 代理连通性(TCP 探测);TPA_PROXY 置空 = 免代理部署形态(如 Codespace)
    if not config.PROXY:
        print(f"  [4/5] 代理转发连通性   : — 未配置(直连形态,需代理源将直连)")
    else:
        parsed = urlparse(config.PROXY)
        p_host, p_port = parsed.hostname or "127.0.0.1", parsed.port or 8080
        proxy_ok = False
        try:
            with socket.create_connection((p_host, p_port), timeout=1.5):
                proxy_ok = True
        except OSError:
            pass
        print(f"  [4/5] 代理转发连通性   : {'✓ 可达' if proxy_ok else '⚠ 不可达(仅影响需代理源 live 复现)'} ({config.redact_url(config.PROXY)})")

    # 4. 模型与沙箱状态
    print(f"  [5/5] 运行模式与沙箱   : LLM={config.mode()} | CodeAgent={config.CODE_AGENT} | Docker沙箱={'是' if config.sandboxed() else '否'}")
    return 0 if ok_all else 1


def cmd_scan(args):
    hits = read_log.scan()
    if not hits:
        print("daily.log 无 [ERROR] 断源记录")
        return 0
    print(f"daily.log 断源 {len(hits)} 个(同模块取最新):")
    for h in hits:
        print(f"  {h['module']:<12} {h['error'][:80]}")
    if args.run:
        incidents = _filter_scan_incidents(hits, dedup=not args.no_dedup)
        return _run_batch(incidents)
    return 0


def _run_supervisor(incidents: list[dict]) -> tuple[str, list[dict]]:
    import asyncio

    from .graph.supervisor import build_supervisor
    sup = build_supervisor()
    final = asyncio.run(sup.ainvoke({"incidents": incidents},
                                    config={"recursion_limit": 60}))
    return final.get("aggregate", ""), final.get("results", [])


def _run_batch(incidents: list[dict]) -> int:
    if not incidents:
        print("无待诊断事件(或今日同错误已诊断去重)")
        return 0
    print(f"—— supervisor 并行诊断 {len(incidents)} 事件(模式 {config.mode()})——")
    aggregate, _ = _run_supervisor(incidents)
    print(aggregate)
    return 0


def cmd_batch(args):
    incidents = []
    if args.from_scan:
        hits = read_log.scan(limit=args.limit)
        incidents = _filter_scan_incidents(hits, dedup=not args.no_dedup)
    elif args.replay:
        for fid in [x.strip() for x in args.replay.split(",") if x.strip()]:
            inc = runner.incident_from_fixture(fid, source_prefix="batch-replay")
            if inc is None:
                print(f"fixture 不存在: {fid}")
                return 1
            incidents.append(inc)
    else:
        print("需要 --from-scan 或 --replay <id,id>")
        return 1
    return _run_batch(incidents)


def _default_trace_tag(tag: str) -> None:
    """未显式设 TPA_LLM_TRACE_TAG 时按子命令分档(daily/repair),本地与 CI 命名一致。"""
    if not os.environ.get("TPA_LLM_TRACE_TAG", "").split("#", 1)[0].strip():
        os.environ["TPA_LLM_TRACE_TAG"] = tag


def _attempt_inline_repairs(
    results: list[dict],
    *,
    verify_live: bool = True,
    max_repairs: int = 1,
) -> list[dict]:
    """诊断后对筛选出的强 bug 当场触发沙箱改码(DESIGN §21)。

    返回每条待修候选的处置记录,同时:
      - 任何修复尝试(成功/拒绝/失败)均落 repairs 流水并同步更新 casebook;
      - 闸① verify + 闸② 对拍通过后写入 scratch/patches/READY-AUTO-APPLY.json,
        供 daily.yml 闸③闸④自动应用;未过则 patch 留 scratch/patches/ 供人审。"""
    from .codeagent.runner import classify_strong_bug, run_code_agent
    from .graph.nodes import _module_fresh_enough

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
        fresh_ok = _module_fresh_enough(mod)
        should, reason = classify_strong_bug(r, case, fresh_ok=fresh_ok)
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
            res = run_code_agent(
                mod, r.get("fix_proposal", ""),
                case_id=f"auto-{mod}",
                verify_live=verify_live,
                error=err,
                is_replay=False,
            )
        except Exception as e:  # noqa: BLE001——修复失败绝不拖垮日报与快照发布
            incident_store.record_repair(
                module=mod, error=err, status="error",
                trigger_source="agent-day", note=f"{type(e).__name__}: {e}",
            )
            events.append({
                "module": mod, "action": "error",
                "reason": f"{type(e).__name__}: {e}",
            })
            print(f"[auto-repair] {mod} 修复异常: {type(e).__name__}: {e}")
            continue

        tok = (res.get("usage") or {}).get("total_tokens", 0)
        if res.get("stage") == "refused":
            refusal = res.get("refusal", "")
            incident_store.record_repair(
                module=mod, error=err, status="refused",
                trigger_source="agent-day", note=refusal,
                llm=res.get("llm", ""), total_tokens=tok,
            )
            events.append({"module": mod, "action": "refused", "reason": refusal})
            print(f"[auto-repair] {mod} 合法拒绝改码: {refusal}")
            continue

        if not res.get("ok"):
            status = "verify_failed" if res.get("stage") == "done" else "error"
            msg = res.get("error") or "沙箱验证未过"
            incident_store.record_repair(
                module=mod, error=err, status=status,
                trigger_source="agent-day", target=res.get("target", ""),
                patch_path=res.get("patch", ""), patch_diff=res.get("diff", ""),
                note=msg, llm=res.get("llm", ""), total_tokens=tok,
            )
            events.append({
                "module": mod, "action": status, "reason": msg,
                "patch": res.get("patch", ""),
            })
            print(f"[auto-repair] {mod} 修复未通过({status}): {msg}")
            continue

        canary = res.get("canary")
        if canary is not None and not canary["ok"]:
            msg = f"重叠窗对拍未过: {canary['reason']}"
            incident_store.record_repair(
                module=mod, error=err, status="canary_failed",
                trigger_source="agent-day", target=res.get("target", ""),
                patch_path=res.get("patch", ""), patch_diff=res.get("diff", ""),
                note=f"{msg} | {res.get('note', '')}",
                llm=res.get("llm", ""), total_tokens=tok,
            )
            events.append({
                "module": mod, "action": "canary_failed", "reason": msg,
                "patch": res.get("patch", ""),
            })
            print(f"[auto-repair] {mod} {msg} → 降级人审")
            continue

        # 闸① verify + 闸② 对拍全过 → 落盘待应用清单,供 CI 闸③闸④自动合入
        sig = res.get("error_sig") or incident_store.error_signature(err)
        incident_store.record_repair(
            module=mod, error=err, error_sig=sig, status="patch_pending",
            trigger_source="agent-day", target=res.get("target", ""),
            patch_path=res.get("patch", ""), patch_diff=res.get("diff", ""),
            note=res.get("note", ""), llm=res.get("llm", ""), total_tokens=tok,
        )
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
            "reason": f"闸①verify+闸②对拍通过({res.get('note', '')[:80]})",
            "patch": res.get("patch", ""),
        })
        print(f"[auto-repair] {mod} 补丁就绪(闸①②通过): {res['patch']}")
    return events


def cmd_agent_day(args):
    """日常档入口:扫描+哨兵→批诊断→病历自愈沉淀→强 bug 直修→汇总+病历本导出。

    部署≠跑了判例(trade-pulse 附录 C):首行打「开始」标记,日志次日可验。"""
    _default_trace_tag("daily")
    from .tools import freshness as fw
    from .tools import read_runbook
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] tradepulse 日常档开始")
    today_str = time.strftime("%Y-%m-%d")
    stamp = today_str.replace("-", "")   # 报告文件名日期戳(与 today_str 同源,跨零点不分裂)

    # 1. 扫描当日错误行 + 过滤停采模块 + 24h/瞬时病历剧集去重
    hits = read_log.scan(limit=10, today_only=True)
    incidents = _filter_scan_incidents(hits, dedup=True)

    # 2. 哨兵补盲:无声停滞生成 data_quality 事件;同模块已有日志错误则跳过,同样吃 24h 去重
    seen_mods = {i["module"] for i in incidents}
    wd = [
        i for i in fw.watchdog_incidents()
        if i["module"] not in seen_mods
        and not incident_store.seen_recent(i["module"], i["error"])
    ]
    incidents += wd

    # 3. 执行 supervisor 并行诊断批
    aggregate, results = "", []
    if incidents:
        aggregate, results = _run_supervisor(incidents)

    # 3.5 病历自愈沉淀:前日处于 observing 的疑似波动若今日无报错且表新鲜,自动升级 transient_no_fix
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
    except Exception:  # noqa: BLE001——库不可用时跳过沉淀,不拖垮主链
        pass

    # 3.8 强 bug 判定 + 诊断后直接沙箱修复
    auto_repair = bool(getattr(args, "auto_repair", False) or config.auto_repair_enabled())
    repair_events: list[dict] = []
    if auto_repair and results:
        repair_events = _attempt_inline_repairs(
            results, verify_live=not getattr(args, "no_verify", False)
        )
    # 观察中(observing)病历无论是否开启 auto_repair 均不刷 ATTENTION，避免开关导致告警行为分裂
    observing_mods = {
        e["module"] for e in repair_events
        if e.get("action") == "skipped" and e.get("observing")
    }
    for r in results:
        if r.get("verdict") == "needs_human":
            try:
                c = incident_store.lookup_case(r.get("module", ""), r.get("full_error") or r.get("error") or "")
                if c and c.get("disposition") == "observing":
                    observing_mods.add(r["module"])
            except Exception:  # noqa: BLE001
                pass

    attention = [
        r for r in results
        if r.get("verdict") in ("needs_human", "blind_spot", "error")
        and r.get("module") not in observing_mods
    ]

    # 4. 采集链断链直判(附录 C 判例):不需要图,直接进 ATTENTION 最高优先级
    alive, evidence = fw.chain_alive()
    if not alive:
        attention.insert(0, {
            "module": "(采集链)", "verdict": "error", "hypothesis": "-",
            "error": f"daily.log 断链迹象:{evidence}——查采集档运行记录与 daily.sh(附录 C 判例)",
        })

    # 5. 复发升级(T 判例兑现):7 日内 ≥3 次且最近一次发生在今日(或今日仍有断源)才进今日 ATTENTION,
    #    避免在 0 断源的健康日每天重复生成旧惯犯告警
    today_active_mods = error_mods_today
    rec = [
        r for r in incident_store.recurrence()
        if r["module"] not in RETIRED
        and (r["module"] in today_active_mods or (r.get("last") or "").startswith(today_str))
    ]
    for r in rec:
        attention.append({
            "module": r["module"], "verdict": "recurrence",
            "hypothesis": r["hypothesis"],
            "error": f"7 日内第 {r['count']} 次事件(最近 {r['last']})——"
                     f"按 T 判例升级排查,勿再按瞬时自愈关闭",
        })

    # 6. 导出人类可读病历本 + 生成日常汇总与 ATTENTION 报告
    try:
        cb_path = incident_store.export_casebook_md()
    except Exception:  # noqa: BLE001
        cb_path = None
    s = incident_store.stats()
    cb_st = incident_store.casebook_stats()
    cb_bd = cb_st["by_disposition"]
    recent_rows = incident_store.recent(10)
    recent_lines = [
        f"- #{r['id']} {r['ts']} {r['module']} → {r['verdict']}({r['hypothesis']})"
        for r in recent_rows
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
    lines += [
        "",
        "## 最近诊断(事件存储)",
        *(recent_lines or ["- (空)"]),
    ]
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


def cmd_watchdog(_args):
    """哨兵单独巡检:表级节奏 + 采集链标记(不动图,人看)。"""
    from .tools import freshness as fw
    findings = fw.evaluate(fw.collect())
    if findings:
        print(f"超龄发现 {len(findings)} 项:")
        for f in findings:
            print(f"  {f['table']:<20} {f['module']:<12} 最新 {f['latest']}"
                  f" 距今 {fw.age_text(f)}(容忍 ≤{f['max_age']} 天)")
    else:
        print("全部现役表新鲜度在容忍窗内")
    alive, evidence = fw.chain_alive()
    print(f"采集链:{'正常' if alive else '⚠ 断链迹象'}({evidence})")
    return 0 if alive else 1


def cmd_incidents(args):
    rows = incident_store.recent(args.limit)
    if not rows:
        print("事件存储为空(scratch/incidents.db;评测回放不落库)")
    for r in rows:
        print(f"#{r['id']:<4} {r['ts']}  {r['module']:<12} {r['verdict']:<12}"
              f" {r['hypothesis']:<12} tok={r['total_tokens']:<6} {r['llm']}")
    s = incident_store.stats()
    print(f"—— 累计 {s['total']} 例 | token {s['tokens']} | api {s['api_calls']} 次"
          f" | 按结论 {s['by_verdict']} | 按模块 {s['by_module']}")
    return 0


def cmd_casebook(args):
    """查看结构化历史病历库,并可导出 scratch/casebook.md。"""
    cases = incident_store.list_cases(module=args.module, limit=args.limit)
    if not cases:
        print("历史病历库为空(scratch/incidents.db;仅记录真实运维事件)")
    for c in cases:
        print(
            f"#{c['id']:<3} {c['module']:<12} {c['disposition']:<16} "
            f"{c['hypothesis']:<11} n={c['occurrences']}/{c['active_days']}d "
            f"自愈={c['auto_resolved_count']} 修={c['repair_attempts']} "
            f"| {c['error_sig'][:55]}"
        )
    st = incident_store.casebook_stats()
    print(
        f"—— 病历共 {st['total']} 份 | 累计 {st['occurrences']} 次 | "
        f"免修自愈 {st['auto_resolved']} 次 | 修复尝试 {st['repair_attempts']} 次 | "
        f"分布 {st['by_disposition']}"
    )
    if args.export:
        out = incident_store.export_casebook_md()
        print(f"病历本已导出 → {out}")
    return 0


def cmd_mark_applied(args):
    """CI 闸三闸四收尾:回写自动修复的最终状态(applied/gate3_failed/limit_reached/patch_pending)并刷新 casebook.md。"""
    patch_diff = ""
    if args.patch:
        patches_root = (config.SCRATCH / "patches").resolve()
        p = Path(args.patch).resolve()
        if p.is_file() and (patches_root in p.parents):
            patch_diff = p.read_text(encoding="utf-8")
    if args.status == "applied":
        incident_store.mark_repair_applied(
            args.module, args.error_sig,
            commit_sha=args.commit or "",
            patch_diff=patch_diff,
            note=args.note or "",
        )
    else:
        incident_store.record_repair(
            module=args.module, error="", error_sig=args.error_sig,
            status=args.status, trigger_source="ci-gate",
            patch_path=args.patch or "", patch_diff=patch_diff,
            note=args.note or "", commit_sha=args.commit or "",
            increment_attempts=False,
        )
    out = incident_store.export_casebook_md()
    print(f"[casebook] 已回写 {args.module} 状态={args.status}, 病历本已刷新 → {out}")
    return 0


def _invoke_single_graph(incident: dict) -> tuple[dict, str]:
    """单事件入图公共执行器（供 cmd_incident 与 cmd_apply 共用）。"""
    from .graph.build import build_graph
    graph, llm_name = build_graph()
    final = graph.invoke(
        {"incident": incident, "evidence": []},
        config={"recursion_limit": 20},
    )
    return final, llm_name


def cmd_apply(args):
    _default_trace_tag("repair")
    from .codeagent import run_code_agent
    if args.latest:
        # 真事件模式(2026-11-24 用户裁决"要加上"):从诊断史挑最新 needs_human,
        # 重构 incident 入图——source=apply-latest 非回放形态,诊断按活事件走
        # (瞬时形态可被规则短路,复现为真实单跑)。修复档由此消化当日 ATTENTION。
        rec = incident_store.latest_needs_human(args.module)
        if rec is None:
            print("incidents.db 内没有 needs_human 事件——无事可修")
            return 0
        print(f"—— 选中事件 #{rec['id']}({rec['ts']})module={rec['module']} ——")
        incident = {"module": rec["module"], "error": rec["error"] or "",
                    "kind": rec["kind"] or "error", "source": "apply-latest"}
        label = f"latest#{rec['id']}"
    else:
        if not args.replay_fixture:
            print("需要 --replay-fixture <场景> 或 --latest 二选一")
            return 2
        incident = runner.incident_from_fixture(args.replay_fixture, source_prefix="apply-replay")
        if incident is None:
            print(f"fixture 不存在: {args.replay_fixture}")
            return 1
        label = args.replay_fixture
    final, llm_name = _invoke_single_graph(incident)
    verdict = final.get("verdict")
    print(f"—— 诊断({llm_name}): {verdict} / {final.get('hypothesis')} ——")
    if verdict != "needs_human":
        print("该结论无需改码(code agent 仅服务 needs_human 修复项)")
        return 0
    proposal = final.get("fix_proposal", "")
    print(f"—— 进入 code agent(沙箱工作区;模式 {config.CODE_AGENT})——")
    result = run_code_agent(incident["module"], proposal,
                            case_id=label,
                            verify_live=not args.no_verify,
                            error=incident.get("error", ""),
                            is_replay=not args.latest)
    if result.get("stage") == "refused":
        print(f"[code agent 拒绝改码] {result['refusal']}")
        print("(拒绝是合法产出:环境/配置类问题改码无效且越界,见方案)")
        if args.latest:
            incident_store.record_repair(
                module=incident["module"], error=incident.get("error", ""),
                status="refused", trigger_source="cli-apply",
                note=result.get("refusal", ""), llm=result.get("llm", ""),
                total_tokens=(result.get("usage") or {}).get("total_tokens", 0),
            )
            incident_store.export_casebook_md()
        return 0
    if not result.get("ok"):
        print(f"[{result.get('stage')}] 失败: {result.get('error')}")
        if result.get("diff"):
            print(result["diff"])
        if args.latest:
            st = "verify_failed" if result.get("stage") == "done" else "error"
            incident_store.record_repair(
                module=incident["module"], error=incident.get("error", ""),
                status=st, trigger_source="cli-apply",
                target=result.get("target", ""), patch_path=result.get("patch", ""),
                patch_diff=result.get("diff", ""),
                note=result.get("error") or result.get("note", ""),
                llm=result.get("llm", ""),
                total_tokens=(result.get("usage") or {}).get("total_tokens", 0),
            )
            incident_store.export_casebook_md()
        return 2
    print(f"目标: {result['target']} | 决策: {result['llm']}"
          f"(api {result['usage']['calls']} 次)")
    for e in result["edits"]:
        print(f"  · {e['find'][:70]}  ← {e['why'][:60]}")
    print(f"说明: {result['note']}")
    print("\n===== diff(已过红线 veto)=====")
    print(result["diff"])
    v = result.get("verify")
    if v:
        dur = f", {v['duration_s']}s" if v.get("duration_s") else ""
        print(f"\n===== 沙箱验证({'通过' if v['ok'] else '失败'}{dur})=====")
        print(v["tail"][-600:])
    c = result.get("canary")
    if c:
        print(f"\n===== 重叠窗对拍({'通过' if c['ok'] else '未过'}:{c['reason']})=====")
        for t, note in c["tables"].items():
            print(f"  · {t}: {note}")
    print(f"\npatch 已存: {result['patch']}")
    if c is not None and not c["ok"]:
        if args.latest:
            incident_store.record_repair(
                module=incident["module"], error=incident.get("error", ""),
                status="canary_failed", trigger_source="cli-apply",
                target=result.get("target", ""), patch_path=result.get("patch", ""),
                patch_diff=result.get("diff", ""),
                note=f"对拍未过:{c['reason']} | {result.get('note', '')}",
                llm=result.get("llm", ""),
                total_tokens=(result.get("usage") or {}).get("total_tokens", 0),
            )
            incident_store.export_casebook_md()
        print("[对拍未过] 值与重叠窗历史不一致——改错或刻意改值均有可能,"
              "降级人审提案,不进入自动应用(退出码 3)")
        return 3
    if args.latest:
        incident_store.record_repair(
            module=incident["module"], error=incident.get("error", ""),
            status="patch_pending", trigger_source="cli-apply",
            target=result.get("target", ""), patch_path=result.get("patch", ""),
            patch_diff=result.get("diff", ""), note=result.get("note", ""),
            llm=result.get("llm", ""),
            total_tokens=(result.get("usage") or {}).get("total_tokens", 0),
        )
        incident_store.export_casebook_md()
    print("闸一(verify)闸二(对拍)已过;闸三(补丁后回放)闸四(每日限额)由 CI 步骤执行")
    return 0


def cmd_incident(args):
    incident = {"module": args.module, "error": args.error,
                "kind": args.kind, "source": "manual"}
    if args.replay_fixture:
        fx_inc = runner.incident_from_fixture(args.replay_fixture, source_prefix="manual")
        if fx_inc is None:
            print(f"fixture 不存在: {args.replay_fixture}")
            return 1
        incident.update({"replay_stdout": fx_inc.get("replay_stdout"),
                         "replay_probes": fx_inc.get("replay_probes", {})})
    final, llm_name = _invoke_single_graph(incident)
    print(f"\n—— 事件 {incident['module']}(模型 {llm_name},模式 {config.mode()})——")
    print(final.get("report", "(无报告)"))
    return 0


def cmd_replay(args):
    return runner.main(args.fixtures or None, provider=args.provider)


def cmd_tools(_args):
    print("工具白名单(v1 诊断-only,全部只读或快照写):")
    for name, mod in TOOLS.items():
        doc = (mod.__doc__ or "").strip().splitlines()[0]
        print(f"  {name:<12} {doc}")
    print("\n刻意不存在:purge / git / 文件写 / SQL 写 / POST(见 src/tools/__init__.py)")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="tradepulse",
                                 description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("check", help="环境自检(新人上手第一命令:挂载/数据库/代理/模型)")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("scan", help="扫描 daily.log 断源")
    s.add_argument("--run", action="store_true", help="对每个断源跑诊断图")
    s.add_argument("--no-dedup", action="store_true", help="跳过 24h 去重强制重跑")
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("incident", help="手工事件入图")
    s.add_argument("-m", "--module", required=True, help="采集器装载名")
    s.add_argument("-e", "--error", default="", help="错误信息")
    s.add_argument("-k", "--kind", choices=["error", "data_quality"],
                   default="error", help="事件类型:error=运行失败 data_quality=数据缺口")
    s.add_argument("--replay-fixture", help="借用该 fixture 的 replay 数据(离线)")
    s.set_defaults(fn=cmd_incident)

    s = sub.add_parser("replay", help="判例回放评测")
    s.add_argument("fixtures", nargs="*", help="fixture id(默认全部)")
    s.add_argument("-p", "--provider", choices=["auto", "mock", "journal", "deepseek"],
                   default="auto",
                   help="auto=有 GLM 决策日志走 journal,否则按 .env;mock=剧本基线;"
                        "journal=强制决策日志(缺决策落 pending,供模型填写);"
                        "deepseek=强制真模型(需 key)")
    s.set_defaults(fn=cmd_replay)

    s = sub.add_parser("tools", help="工具白名单")
    s.set_defaults(fn=cmd_tools)

    s = sub.add_parser("batch", help="多事件并行诊断(supervisor fan-out)")
    s.add_argument("--from-scan", action="store_true", help="取 daily.log 断源")
    s.add_argument("--replay", help="离线:fixture id 逗号分隔(不触网)")
    s.add_argument("--limit", type=int, default=5)
    s.add_argument("--no-dedup", action="store_true", help="跳过 24h 去重强制重跑")
    s.set_defaults(fn=cmd_batch)

    s = sub.add_parser("incidents", help="诊断历史(事件存储)")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_incidents)

    s = sub.add_parser("casebook", help="历史病历与修复方案库(可导出 scratch/casebook.md)")
    s.add_argument("--module", help="按模块过滤")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--export", action="store_true", help="导出人类可读 scratch/casebook.md")
    s.set_defaults(fn=cmd_casebook)

    s = sub.add_parser("agent-day",
                       help="日常档入口:扫描+哨兵→批诊断→病历自愈沉淀→强 bug 直修→汇总")
    s.add_argument("--auto-repair", action="store_true",
                   help="对筛选出的强 bug 当场触发沙箱自动修复(亦可通过 TPA_AUTO_REPAIR=1 开启)")
    s.add_argument("--no-verify", action="store_true", help="强 bug 直修时跳过沙箱 live 验证")
    s.set_defaults(fn=cmd_agent_day)

    s = sub.add_parser("mark-applied", help="回写 CI 闸三闸四自动修复结果并刷新 casebook.md")
    s.add_argument("--module", required=True)
    s.add_argument("--error-sig", required=True)
    s.add_argument("--status", default="applied",
                   choices=["applied", "gate3_failed", "limit_reached", "patch_pending"])
    s.add_argument("--commit", default="")
    s.add_argument("--patch", default="")
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_mark_applied)

    s = sub.add_parser("watchdog", help="新鲜度哨兵单独巡检(表节奏+链标记)")
    s.set_defaults(fn=cmd_watchdog)

    s = sub.add_parser("apply", help="code agent:沙箱工作区改码+验证+patch(仅容器内)")
    s.add_argument("--replay-fixture",
                   help="以该 fixture 场景驱动(诊断→方案→改码);与 --latest 二选一")
    s.add_argument("--latest", action="store_true",
                   help="从诊断史挑最新 needs_human 真事件修(修复档主用法)")
    s.add_argument("--module", help="--latest 时限定模块(可选)")
    s.add_argument("--no-verify", action="store_true", help="跳过沙箱 live 验证")
    s.set_defaults(fn=cmd_apply)

    args = ap.parse_args()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
