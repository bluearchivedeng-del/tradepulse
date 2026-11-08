"""tp-doctor CLI。

  python3 -m src.cli scan                     扫描 daily.log 断源(第 0 步自动化)
  python3 -m src.cli incident -m context -e "URLError: timed out"   手工事件入图
  python3 -m src.cli incident -m portwatch -e "HTTP 400" --replay-fixture portwatch-deep-paging
  python3 -m src.cli replay [fixture_id ...]  判例回放(评测)
  python3 -m src.cli tools                    列工具白名单(护栏自证)
"""
import argparse
import sys
import time
import uuid

from . import config
from .evals import runner
from .graph.build import build_graph
from .graph.supervisor import build_supervisor
from .tools import TOOLS, incident_store, read_log


def cmd_scan(args):
    hits = read_log.scan()
    if not hits:
        print("daily.log 无 [ERROR] 断源记录")
        return 0
    print(f"daily.log 断源 {len(hits)} 个(同模块取最新):")
    for h in hits:
        print(f"  {h['module']:<12} {h['error'][:80]}")
    if args.run:
        incidents = [{"module": h["module"], "error": h["error"],
                      "source": "scan"} for h in hits]
        return _run_batch(incidents)
    return 0


def _run_supervisor(incidents: list[dict]) -> tuple[str, list[dict]]:
    import asyncio
    sup = build_supervisor()
    final = asyncio.run(sup.ainvoke({"incidents": incidents},
                                    config={"recursion_limit": 60}))
    return final.get("aggregate", ""), final.get("results", [])


def _run_batch(incidents: list[dict]) -> int:
    if not incidents:
        print("无待诊断事件")
        return 0
    print(f"—— supervisor 并行诊断 {len(incidents)} 事件(模式 {config.mode()})——")
    aggregate, _results = _run_supervisor(incidents)
    print(aggregate)
    return 0


def cmd_batch(args):
    incidents = []
    if args.from_scan:
        incidents = [{"module": h["module"], "error": h["error"],
                      "source": "scan"} for h in read_log.scan(limit=args.limit)]
    elif args.replay:
        for fid in [x.strip() for x in args.replay.split(",") if x.strip()]:
            fxs = runner.load_fixtures([fid])
            if not fxs:
                print(f"fixture 不存在: {fid}")
                return 1
            g = fxs[0]["given"]
            incidents.append({"module": g["module"], "error": g.get("error", ""),
                              "kind": g.get("kind", "error"),
                              "source": f"batch-replay:{fid}",
                              "replay_stdout": g.get("replay_stdout"),
                              "replay_probes": g.get("replay_probes", {})})
    else:
        print("需要 --from-scan 或 --replay <id,id>")
        return 1
    return _run_batch(incidents)


def cmd_doctor_day(args):
    """日常档(cron 入口):扫描→批诊断→汇总落盘→需要人关注时写 ATTENTION。

    部署≠跑了判例(trade-pulse 附录 C):首行打「开始」标记,cron 日志次日可验。"""
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] tp-doctor 日常档开始")
    hits = read_log.scan(limit=10)
    aggregate, results = "", []
    if hits:
        incidents = [{"module": h["module"], "error": h["error"],
                      "source": "doctor-day"} for h in hits]
        aggregate, results = _run_supervisor(incidents)
    attention = [r for r in results
                 if r.get("verdict") in ("needs_human", "blind_spot", "error")]
    # 复发升级(T 判例兑现):7 日内 ≥3 次的惯犯模块直接进 ATTENTION
    rec = incident_store.recurrence()
    if rec:
        for r in rec:
            attention.append({"module": r["module"], "verdict": "recurrence",
                              "hypothesis": r["hypothesis"],
                              "error": f"7 日内第 {r['count']} 次事件(最近 {r['last']})——"
                                       f"按 T 判例升级排查,勿再按瞬时自愈关闭"})

    s = incident_store.stats()
    recent_rows = incident_store.recent(10)
    recent_lines = [f"- #{r['id']} {r['ts']} {r['module']} → "
                    f"{r['verdict']}({r['hypothesis']})" for r in recent_rows]
    lines = [
        f"# tp-doctor 日常汇总 · {time.strftime('%Y-%m-%d')}",
        f"- 断源 {len(hits)} 个 | 今日批 {len(results)} 例"
        f"(需关注 {len(attention)}) | 累计 {s['total']} 例 | token {s['tokens']}",
        "",
        "## 今日断源(daily.log,同模块取最新)",
        *([f"- {h['module']}: {h['error'][:100]}" for h in hits] or ["- 无"]),
        "",
        *aggregate.splitlines(),
        "",
        "## 最近诊断(事件存储)",
        *(recent_lines or ["- (空)"]),
    ]
    config.ensure_dirs()
    daily = config.REPORTS / f"daily-{time.strftime('%Y%m%d')}.md"
    daily.write_text("\n".join(lines), encoding="utf-8")
    if attention:
        att = config.REPORTS / f"ATTENTION-{time.strftime('%Y%m%d')}.md"
        att.write_text(
            f"# 需要人关注 · {time.strftime('%Y-%m-%d')}\n\n"
            + "\n".join(f"- **{r['module']}** → {r['verdict']}({r.get('hypothesis')}): "
                        f"{r.get('error', '')[:120]}" for r in attention),
            encoding="utf-8")
        print(f"⚠ 需人关注 {len(attention)} 例 → {att}")
    print(f"汇总已写 {daily}")
    return 0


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


def cmd_apply(args):
    from .codeagent import run_code_agent
    fxs = runner.load_fixtures([args.replay_fixture])
    if not fxs:
        print(f"fixture 不存在: {args.replay_fixture}")
        return 1
    given = fxs[0]["given"]
    incident = {"module": given["module"], "error": given.get("error", ""),
                "kind": given.get("kind", "error"),
                "source": f"apply-replay:{args.replay_fixture}",
                "replay_stdout": given.get("replay_stdout"),
                "replay_probes": given.get("replay_probes", {})}
    import uuid as _uuid
    from .tracing import Tracer
    tr = Tracer(f"apply:{given['module']}", session_id="ops:apply",
                fixture=args.replay_fixture)
    graph, llm_name = build_graph(tracer=tr)
    final = graph.invoke({"incident": incident, "evidence": []},
                         config={"recursion_limit": 20,
                                 "configurable": {"thread_id":
                                                  f"apply-{_uuid.uuid4().hex[:8]}"}})
    tr.flush()
    verdict = final.get("verdict")
    print(f"—— 诊断({llm_name}): {verdict} / {final.get('hypothesis')} ——")
    if verdict != "needs_human":
        print("该结论无需改码(code agent 仅服务 needs_human 修复项)")
        return 0
    proposal = final.get("fix_proposal", "")
    print(f"—— 进入 code agent(沙箱工作区;模式 {config.CODE_AGENT})——")
    result = run_code_agent(given["module"], proposal,
                            case_id=args.replay_fixture,
                            verify_live=not args.no_verify, tracer=tr)
    if result.get("stage") == "refused":
        print(f"[code agent 拒绝改码] {result['refusal']}")
        print("(拒绝是合法产出:环境/配置类问题改码无效且越界,见方案)")
        return 0
    if not result.get("ok"):
        print(f"[{result.get('stage')}] 失败: {result.get('error')}")
        if result.get("diff"):
            print(result["diff"])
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
    print(f"\npatch 已存: {result['patch']}(人审后应用于主线;主线至今零接触)")
    return 0


def _run_incident(incident: dict) -> None:
    from .tracing import Tracer
    tr = Tracer(f"incident:{incident.get('module')}", session_id="ops:single",
                source=incident.get("source"))
    graph, llm_name = build_graph(tracer=tr)
    print(f"\n—— 事件 {incident['module']}(模型 {llm_name},模式 {config.mode()})——")
    final = graph.invoke({"incident": incident, "evidence": []},
                         config={"recursion_limit": 20,
                                 "configurable": {"thread_id":
                                                  f"inc-{time.strftime('%Y%m%d%H%M%S')}"
                                                  f"-{uuid.uuid4().hex[:6]}"}})
    tr.flush()
    print(final.get("report", "(无报告)"))


def cmd_incident(args):
    incident = {"module": args.module, "error": args.error,
                "kind": args.kind, "source": "manual"}
    if args.replay_fixture:
        # 借评测 fixture 的 replay 数据跑单事件(离线演示用)
        fxs = runner.load_fixtures([args.replay_fixture])
        if not fxs:
            print(f"fixture 不存在: {args.replay_fixture}")
            return 1
        given = fxs[0]["given"]
        incident.update({"replay_stdout": given.get("replay_stdout"),
                         "replay_probes": given.get("replay_probes", {})})
    _run_incident(incident)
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
    ap = argparse.ArgumentParser(prog="tp-doctor",
                                 description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan", help="扫描 daily.log 断源")
    s.add_argument("--run", action="store_true", help="对每个断源跑诊断图")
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
    s.add_argument("-p", "--provider", choices=["auto", "mock", "journal"],
                   default="auto",
                   help="auto=有 GLM 决策日志走 journal,否则按 .env;mock=剧本基线;"
                        "journal=强制决策日志(缺决策落 pending,供模型填写)")
    s.set_defaults(fn=cmd_replay)

    s = sub.add_parser("tools", help="工具白名单")
    s.set_defaults(fn=cmd_tools)

    s = sub.add_parser("batch", help="多事件并行诊断(supervisor fan-out)")
    s.add_argument("--from-scan", action="store_true", help="取 daily.log 断源")
    s.add_argument("--replay", help="离线:fixture id 逗号分隔(不触网)")
    s.add_argument("--limit", type=int, default=5)
    s.set_defaults(fn=cmd_batch)

    s = sub.add_parser("incidents", help="诊断历史(事件存储)")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_incidents)

    s = sub.add_parser("doctor-day",
                       help="日常档(cron 入口):扫描→批诊断→汇总→ATTENTION")
    s.set_defaults(fn=cmd_doctor_day)

    s = sub.add_parser("apply", help="code agent:沙箱工作区改码+验证+patch(仅容器内)")
    s.add_argument("--replay-fixture", required=True,
                   help="以该 fixture 场景驱动(诊断→方案→改码)")
    s.add_argument("--no-verify", action="store_true", help="跳过沙箱 live 验证")
    s.set_defaults(fn=cmd_apply)

    args = ap.parse_args()
    config.ensure_dirs()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
