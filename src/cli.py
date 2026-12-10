"""tradepulse CLI（5 个核心入口；速查 `python3 -m src.cli --help`）。

  check        环境自检（挂载/数据库/写权限/代理/模型）
  agent-day    日常诊断档：日志扫描 + 哨兵 → LangGraph 并行诊断 → 日报/ATTENTION
  orchestrate  LangGraph 技能菜单自选并行调度（--dry-run 预演 / 即时公告提取）
  replay       判例回放评测（-p mock|deepseek）
  incident     手工单事件入图诊断（-m 模块 -e 错误；--replay-fixture 离线重演）
"""
import argparse
import socket
import sqlite3
import sys
from urllib.parse import urlparse

from . import config, daily_ops
from .evals import runner
from .tools import query_db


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

    print(f"  [5/5] 运行模式与沙箱   : LLM={config.mode()} | Docker沙箱={'是' if config.sandboxed() else '否'}")
    return 0 if ok_all else 1


def cmd_incident(args):
    from .diagnosis.graph import build_graph
    incident = {"module": args.module, "error": args.error, "kind": args.kind, "source": "manual"}
    if args.replay_fixture:
        fx_inc = runner.incident_from_fixture(args.replay_fixture, source_prefix="manual")
        if fx_inc is None:
            print(f"fixture 不存在: {args.replay_fixture}")
            return 1
        incident.update({"replay_stdout": fx_inc.get("replay_stdout"),
                         "replay_probes": fx_inc.get("replay_probes", {})})
    graph, llm_name = build_graph()
    final = graph.invoke({"incident": incident, "evidence": []}, config={"recursion_limit": 20})
    print(f"\n—— 事件 {incident['module']}(模型 {llm_name},模式 {config.mode()})——")
    print(final.get("report", "(无报告)"))
    return 0


def cmd_replay(args):
    return runner.main(args.fixtures or None, provider=args.provider)


def cmd_orchestrate(args):
    """LangGraph 技能菜单自选并行编排入口（支持 --dry-run / --no-llm-plan / --date）。"""
    from .orchestrator import run_orchestrator

    daily_ops.default_trace_tag("orchestrate")
    final = run_orchestrator(
        today=args.date or "",
        dry_run=bool(args.dry_run),
        use_llm_plan=not bool(args.no_llm_plan),
        run_extract=not bool(args.no_extract),
        emit_progress=not bool(args.dry_run),
    )
    if not args.dry_run:
        # 按 daily.log 标准格式输出失败行，确保下游 make agent-day（read_log.scan）无缝感知断源
        for inc in final.get("incidents") or ():
            err_line = str(inc.get("error") or "采集失败").replace("\n", " ")[:240]
            print(f"[ERROR] {inc['module']} 采集失败,跳过: {err_line}")
    print(final.get("report", "(无摘要)"))
    if path := final.get("report_path"):
        print(f"\n[orchestrate] 摘要报告已写入 {path}")
    if tpath := final.get("trace_path"):
        print(f"[orchestrate] 完整运行留档已写入 {tpath}")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="tradepulse", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="环境自检(挂载/数据库/代理/模型)").set_defaults(fn=cmd_check)
    sub.add_parser("agent-day", help="日常诊断档:扫描+哨兵→并行诊断→日报与 ATTENTION").set_defaults(fn=daily_ops.run_agent_day)

    o = sub.add_parser("orchestrate", help="LangGraph 技能菜单自选并行调度(含即时公告提取)")
    o.add_argument("--dry-run", action="store_true", help="仅规划并展示选中/跳过清单，不执行采集与写库")
    o.add_argument("--no-llm-plan", action="store_true", help="禁用模型规划，强制走确定性节律规划(0 token)")
    o.add_argument("--no-extract", action="store_true", help="跳过公告源完成后的即时 tp-extract")
    o.add_argument("--date", default="", help="指定参考日期 YYYY-MM-DD（默认今日，便于 --dry-run 预演）")
    o.set_defaults(fn=cmd_orchestrate)

    s = sub.add_parser("replay", help="判例回放评测")
    s.add_argument("fixtures", nargs="*", help="fixture id(默认全部)")
    s.add_argument("-p", "--provider", choices=["mock", "deepseek"], default="mock")
    s.set_defaults(fn=cmd_replay)

    s = sub.add_parser("incident", help="手工单事件入图诊断")
    s.add_argument("-m", "--module", required=True, help="采集器装载名")
    s.add_argument("-e", "--error", default="", help="错误信息")
    s.add_argument("-k", "--kind", choices=["error", "data_quality"], default="error")
    s.add_argument("--replay-fixture", help="借用该 fixture 的 replay 数据(离线)")
    s.set_defaults(fn=cmd_incident)

    args = ap.parse_args()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
