"""tradepulse CLI（全部入口；速查 `python3 -m src.cli --help`）。

  check         环境自检（挂载/数据库/代理/目录/模型配置）
  scan          扫描 daily.log 断源（--run 逐个入图）
  incident      手工事件入图（-m 模块 -e 错误；--replay-fixture 离线重演）
  replay        判例回放评测（-p auto|mock|journal|deepseek）
  tools         列工具白名单
  batch         多事件并行诊断（--from-scan / --replay id,id）
  incidents     诊断历史（scratch/incidents.db）
  casebook      历史病历与修复方案库（查表并导出 scratch/casebook.md）
  agent-day     日常档入口：扫描+哨兵→批诊断→病历沉淀→强 bug 直修→汇总
  watchdog      新鲜度哨兵单独巡检（表节奏+采集链标记）
  apply         code agent：沙箱改码+验证+patch（仅容器内）
  mark-applied  CI 闸三闸四收尾：回写病历修复状态并刷新 casebook.md
"""
import argparse
from pathlib import Path
import socket
import sqlite3
import sys
from urllib.parse import urlparse

from . import config, daily_ops
from .evals import runner
from .tools import TOOLS, freshness as fw, incident_store, query_db, read_log

# 兼容导出（日常编排逻辑已拆入 src/daily_ops.py）
_filter_scan_incidents = daily_ops.filter_scan_incidents
_attempt_inline_repairs = daily_ops.attempt_inline_repairs
cmd_agent_day = daily_ops.run_agent_day


def cmd_check(_args):
    """环境自检：核查挂载、数据库、写权限、代理连通性与模型配置。"""
    print("=== tradepulse 环境自检 ===")
    ok_all = True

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

    if not config.PROXY:
        print("  [4/5] 代理转发连通性   : — 未配置(直连形态,需代理源将直连)")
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

    print(f"  [5/5] 运行模式与沙箱   : LLM={config.mode()} | CodeAgent={config.CODE_AGENT} | Docker沙箱={'是' if config.sandboxed() else '否'}")
    return 0 if ok_all else 1


def _run_batch(incidents: list[dict]) -> int:
    if not incidents:
        print("无待诊断事件(或今日同错误已诊断去重)")
        return 0
    print(f"—— supervisor 并行诊断 {len(incidents)} 事件(模式 {config.mode()})——")
    aggregate, _ = daily_ops.run_supervisor(incidents)
    print(aggregate)
    return 0


def cmd_scan(args):
    hits = read_log.scan()
    if not hits:
        print("daily.log 无 [ERROR] 断源记录")
        return 0
    print(f"daily.log 断源 {len(hits)} 个(同模块取最新):")
    for h in hits:
        print(f"  {h['module']:<12} {h['error'][:80]}")
    if args.run:
        return _run_batch(daily_ops.filter_scan_incidents(hits, dedup=not args.no_dedup))
    return 0


def cmd_batch(args):
    incidents = []
    if args.from_scan:
        hits = read_log.scan(limit=args.limit)
        incidents = daily_ops.filter_scan_incidents(hits, dedup=not args.no_dedup)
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


def cmd_watchdog(_args):
    """哨兵单独巡检：表级节奏 + 采集链标记。"""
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
    """查看结构化历史病历库，并可导出 scratch/casebook.md。"""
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
    """CI 闸三闸四收尾：回写自动修复的最终状态并刷新 casebook.md。"""
    patch_diff = ""
    if args.patch:
        patches_root = (config.SCRATCH / "patches").resolve()
        p = Path(args.patch).resolve()
        if p.is_file() and (patches_root in p.parents):
            patch_diff = p.read_text(encoding="utf-8")
    if args.status == "applied":
        incident_store.mark_repair_applied(
            args.module, args.error_sig,
            commit_sha=args.commit or "", patch_diff=patch_diff, note=args.note or "",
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
    from .graph.build import build_graph
    graph, llm_name = build_graph()
    final = graph.invoke({"incident": incident, "evidence": []}, config={"recursion_limit": 20})
    return final, llm_name


def cmd_apply(args):
    daily_ops.default_trace_tag("repair")
    from .codeagent import runner as code_runner
    if args.latest:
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

    print(f"—— 进入 code agent(沙箱工作区;模式 {config.CODE_AGENT})——")
    result = code_runner.run_code_agent(
        incident["module"], final.get("fix_proposal", ""),
        case_id=label, verify_live=not args.no_verify,
        error=incident.get("error", ""), is_replay=not args.latest,
    )
    status, _ = code_runner.record_repair_outcome(
        result, module=incident["module"], error=incident.get("error", ""),
        trigger_source="cli-apply", record_db=args.latest,
    )
    if args.latest:
        incident_store.export_casebook_md()

    if status == "refused":
        print(f"[code agent 拒绝改码] {result['refusal']}")
        print("(拒绝是合法产出:环境/配置类问题改码无效且越界,见方案)")
        return 0
    if not result.get("ok"):
        print(f"[{result.get('stage')}] 失败: {result.get('error')}")
        if result.get("diff"):
            print(result["diff"])
        return 2

    print(f"目标: {result['target']} | 决策: {result['llm']}(api {result['usage']['calls']} 次)")
    for e in result["edits"]:
        print(f"  · {e['find'][:70]}  ← {e['why'][:60]}")
    print(f"说明: {result['note']}\n\n===== diff(已过红线 veto)=====\n{result['diff']}")
    if v := result.get("verify"):
        dur = f", {v['duration_s']}s" if v.get("duration_s") else ""
        print(f"\n===== 沙箱验证({'通过' if v['ok'] else '失败'}{dur})=====\n{v['tail'][-600:]}")
    if c := result.get("canary"):
        print(f"\n===== 重叠窗对拍({'通过' if c['ok'] else '未过'}:{c['reason']})=====")
        for t, note in c["tables"].items():
            print(f"  · {t}: {note}")
    print(f"\npatch 已存: {result['patch']}")
    if status == "canary_failed":
        print("[对拍未过] 值与重叠窗历史不一致——降级人审提案,不进入自动应用(退出码 3)")
        return 3
    print("闸一(verify)闸二(对拍)已过;闸三(补丁后回放)闸四(每日限额)由 CI 步骤执行")
    return 0


def cmd_incident(args):
    incident = {"module": args.module, "error": args.error, "kind": args.kind, "source": "manual"}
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
    ap = argparse.ArgumentParser(prog="tradepulse", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="环境自检(挂载/数据库/代理/模型)").set_defaults(fn=cmd_check)

    s = sub.add_parser("scan", help="扫描 daily.log 断源")
    s.add_argument("--run", action="store_true", help="对每个断源跑诊断图")
    s.add_argument("--no-dedup", action="store_true", help="跳过 24h 去重强制重跑")
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("incident", help="手工事件入图")
    s.add_argument("-m", "--module", required=True, help="采集器装载名")
    s.add_argument("-e", "--error", default="", help="错误信息")
    s.add_argument("-k", "--kind", choices=["error", "data_quality"], default="error")
    s.add_argument("--replay-fixture", help="借用该 fixture 的 replay 数据(离线)")
    s.set_defaults(fn=cmd_incident)

    s = sub.add_parser("replay", help="判例回放评测")
    s.add_argument("fixtures", nargs="*", help="fixture id(默认全部)")
    s.add_argument("-p", "--provider", choices=["auto", "mock", "journal", "deepseek"], default="auto")
    s.set_defaults(fn=cmd_replay)

    sub.add_parser("tools", help="工具白名单").set_defaults(fn=cmd_tools)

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

    s = sub.add_parser("agent-day", help="日常档入口:扫描+哨兵→批诊断→病历自愈沉淀→强 bug 直修→汇总")
    s.add_argument("--auto-repair", action="store_true", help="对强 bug 触发沙箱自动修复")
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

    sub.add_parser("watchdog", help="新鲜度哨兵单独巡检(表节奏+链标记)").set_defaults(fn=cmd_watchdog)

    s = sub.add_parser("apply", help="code agent:沙箱工作区改码+验证+patch(仅容器内)")
    s.add_argument("--replay-fixture", help="以该 fixture 场景驱动;与 --latest 二选一")
    s.add_argument("--latest", action="store_true", help="从诊断史挑最新 needs_human 真事件修")
    s.add_argument("--module", help="--latest 时限定模块(可选)")
    s.add_argument("--no-verify", action="store_true", help="跳过沙箱 live 验证")
    s.set_defaults(fn=cmd_apply)

    args = ap.parse_args()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
