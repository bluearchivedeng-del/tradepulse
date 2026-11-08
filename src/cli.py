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
from .tools import TOOLS, read_log


def cmd_scan(args):
    hits = read_log.scan()
    if not hits:
        print("daily.log 无 [ERROR] 断源记录")
        return 0
    print(f"daily.log 断源 {len(hits)} 个(同模块取最新):")
    for h in hits:
        print(f"  {h['module']:<12} {h['error'][:80]}")
    if args.run:
        for h in hits:
            _run_incident({"module": h["module"], "error": h["error"],
                           "source": "scan"})
    return 0


def _run_incident(incident: dict) -> None:
    graph, llm_name = build_graph()
    print(f"\n—— 事件 {incident['module']}(模型 {llm_name},模式 {config.mode()})——")
    final = graph.invoke({"incident": incident, "evidence": []},
                         config={"recursion_limit": 20,
                                 "configurable": {"thread_id":
                                                  f"inc-{time.strftime('%Y%m%d%H%M%S')}"
                                                  f"-{uuid.uuid4().hex[:6]}"}})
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

    args = ap.parse_args()
    config.ensure_dirs()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
