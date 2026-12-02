"""tradepulse CLI（4 个核心入口；速查 `python3 -m src.cli --help`）。

  check       环境自检（挂载/数据库/写权限/代理/模型）
  agent-day   日常诊断档：日志扫描 + 哨兵 → LangGraph 并行诊断 → 日报/ATTENTION
  replay      判例回放评测（-p auto|mock|journal|deepseek）
  incident    手工单事件入图诊断（-m 模块 -e 错误；--replay-fixture 离线重演）
"""
import argparse
import socket
import sqlite3
import sys
from urllib.parse import urlparse

from . import config, daily_ops
from .evals import runner
from .tools import query_db

# 兼容导出（供单测引用）
_filter_scan_incidents = daily_ops.filter_scan_incidents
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

    print(f"  [5/5] 运行模式与沙箱   : LLM={config.mode()} | Docker沙箱={'是' if config.sandboxed() else '否'}")
    return 0 if ok_all else 1


def cmd_incident(args):
    from .graph.build import build_graph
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


def main():
    ap = argparse.ArgumentParser(prog="tradepulse", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="环境自检(挂载/数据库/代理/模型)").set_defaults(fn=cmd_check)
    sub.add_parser("agent-day", help="日常诊断档:扫描+哨兵→并行诊断→日报与 ATTENTION").set_defaults(fn=cmd_agent_day)

    s = sub.add_parser("replay", help="判例回放评测")
    s.add_argument("fixtures", nargs="*", help="fixture id(默认全部)")
    s.add_argument("-p", "--provider", choices=["auto", "mock", "journal", "deepseek"], default="auto")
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
