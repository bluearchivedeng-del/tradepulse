"""tp-doctor CLI(全部入口;速查 `python3 -m src.cli --help`)。

  scan                扫描 daily.log 断源(第 0 步自动化;--run 逐个入图)
  incident            手工事件入图(-m 模块 -e 错误;--replay-fixture 借评测数据离线跑)
  replay              判例回放评测(-p auto|mock|journal|deepseek)
  tools               列工具白名单(护栏自证)
  batch               多事件并行诊断(--from-scan / --replay id,id)
  incidents           诊断历史(事件存储 scratch/incidents.db)
  doctor-day          日常档 cron 入口:扫描+哨兵→批诊断→汇总→ATTENTION
  watchdog            新鲜度哨兵单独巡检(表节奏+采集链标记)
  compare             金标准对照:GLM journal vs DeepSeek(需 key)
  apply               code agent:沙箱改码+验证+patch(仅容器内)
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
    """日常档(cron 入口):扫描+哨兵→批诊断→汇总落盘→需要人关注时写 ATTENTION。

    部署≠跑了判例(trade-pulse 附录 C):首行打「开始」标记,cron 日志次日可验。"""
    from .tools import freshness as fw
    from .tools.read_runbook import retired_modules
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] tp-doctor 日常档开始")
    # 只诊断当日错误行:旧行不轮转,重扫只会把一次历史失败重复入库
    # 污染复发统计(11-06 的 429 旧行连记 5 天"惯犯"判例)
    hits = read_log.scan(limit=10, today_only=True)
    # 停采模块的历史错误行不进诊断批:ingest 短路只会反复落同一"误报留档"
    # 记录(11-08~11-12 判例:comexstat 7 日计 4 次成 ATTENTION 噪音);
    # 首次误报已留档,图内短路规则仍是直接 incident 调用的安全网
    retired = set(retired_modules())
    incidents = [{"module": h["module"], "error": h["error"],
                  "source": "scan"} for h in hits
                 if h["module"] not in retired]
    # 当日去重:同模块同错误 24h 内已记录则跳过(daily.log 旧行不轮转,
    # 重复诊断只会污染复发统计;跨日持续由 recurrence 第 3 天接住)
    incidents = [i for i in incidents
                 if not incident_store.seen_recent(i["module"], i["error"])]
    # 哨兵补盲:无声停滞(无 [ERROR] 行)生成 data_quality 事件;同模块已有
    # 日志错误则跳过(日志证据更具体),且同样吃当日去重
    seen = {i["module"] for i in incidents}
    wd = [i for i in fw.watchdog_incidents()
          if i["module"] not in seen
          and not incident_store.seen_recent(i["module"], i["error"])]
    incidents += wd
    aggregate, results = "", []
    if incidents:
        aggregate, results = _run_supervisor(incidents)
    attention = [r for r in results
                 if r.get("verdict") in ("needs_human", "blind_spot", "error")]
    # 采集链断链直判(附录 C 判例):不需要图,直接进 ATTENTION 最高优先级
    alive, evidence = fw.chain_alive()
    if not alive:
        attention.insert(0, {"module": "(采集链)", "verdict": "error",
                             "hypothesis": "-",
                             "error": f"daily.log 断链迹象:{evidence}——"
                                      "查 crontab 与 tools/catchup.sh(附录 C 判例)"})
    # 复发升级(T 判例兑现):7 日内 ≥3 次的惯犯模块直接进 ATTENTION;
    # 停采模块的历史行噪音不算惯犯(其每日记录已被上面过滤,此处只兜
    # 过滤前已入库的旧计数,7 日窗自然滚出)
    rec = [r for r in incident_store.recurrence() if r["module"] not in retired]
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
        f"- 断源 {len(hits)} 个 | 哨兵 {len(wd)} 项 | 今日批 {len(results)} 例"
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


def cmd_watchdog(args):
    """哨兵单独巡检:表级节奏 + 采集链标记(不动图,人看)。"""
    from .tools import freshness as fw
    findings = fw.evaluate(fw.collect())
    if findings:
        print(f"超龄发现 {len(findings)} 项:")
        for f in findings:
            age = f"{f['age']} 天" if f["age"] is not None else "无数据"
            print(f"  {f['table']:<20} {f['module']:<12} 最新 {f['latest']}"
                  f" 距今 {age}(容忍 ≤{f['max_age']} 天)")
    else:
        print("全部现役表新鲜度在容忍窗内")
    alive, evidence = fw.chain_alive()
    print(f"采集链:{'正常' if alive else '⚠ 断链迹象'}({evidence})")
    return 0 if alive else 1


def cmd_compare(args):
    """金标准对照:GLM journal vs DeepSeek 逐例并排(需 .env 已填 key)。"""
    from .evals import compare
    return compare.main(args.fixtures or None)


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
    from .tracing import Tracer
    tr = Tracer(f"apply:{given['module']}", session_id="ops:apply",
                fixture=args.replay_fixture)
    graph, llm_name = build_graph(tracer=tr)
    final = graph.invoke({"incident": incident, "evidence": []},
                         config={"recursion_limit": 20,
                                 "configurable": {"thread_id":
                                                  f"apply-{uuid.uuid4().hex[:8]}"}})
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
    s.set_defaults(fn=cmd_batch)

    s = sub.add_parser("incidents", help="诊断历史(事件存储)")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(fn=cmd_incidents)

    s = sub.add_parser("doctor-day",
                       help="日常档(cron 入口):扫描→批诊断→汇总→ATTENTION")
    s.set_defaults(fn=cmd_doctor_day)

    s = sub.add_parser("watchdog", help="新鲜度哨兵单独巡检(表节奏+链标记)")
    s.set_defaults(fn=cmd_watchdog)

    s = sub.add_parser("compare",
                       help="金标准对照:GLM journal vs DeepSeek(需 API key)")
    s.add_argument("fixtures", nargs="*", help="fixture id(默认全部)")
    s.set_defaults(fn=cmd_compare)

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
