"""tradepulse CLI（5 个核心入口；速查 `python3 -m src.cli --help`）。

  check        环境自检（挂载/数据库/写权限/代理/模型/计算沙箱）
  orchestrate  LangGraph 技能菜单自选并行调度（--dry-run 预演 / 即时公告提取 / 原始错误记录）
  mcp          启动只读 MCP (Model Context Protocol) stdio 服务端（动态 Skill + 6 个固定原子工具）
  research     交互式只读贸易研究（LangGraph 5 节点研究循环图 + 断网 CodeAgent 计算沙箱）
  eval         Research Agent V2 客观离线评测与 A/B 对比（支持 Swap-Testing 与盲审校准）
"""
import argparse
import json
import socket
import sqlite3
import sys
from urllib.parse import urlparse

from . import config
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
    print(f"  [1/6] 观测执行面(runtime) : {'✓ 正常' if tp_exists else '⚠ 缺失'} ({config.TP_ROOT})")
    print(f"  [2/6] 生产库只读访问      : {'✓ 正常' if db_ok else '⚠ 未就绪(空库将由 skill-runner 初始化)'} ({db_path})")

    scratch_ok = False
    try:
        config.ensure_dirs()
        probe_file = config.SCRATCH / ".check_write"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
        scratch_ok = True
    except OSError:
        ok_all = False
    print(f"  [3/6] scratch 写权限      : {'✓ 正常' if scratch_ok else '✗ 不可写'} ({config.SCRATCH})")

    if not config.PROXY:
        print("  [4/6] 代理转发连通性      : — 未配置(直连形态)")
    else:
        parsed = urlparse(config.PROXY)
        p_host, p_port = parsed.hostname or "127.0.0.1", parsed.port or 8080
        proxy_ok = False
        try:
            with socket.create_connection((p_host, p_port), timeout=1.5):
                proxy_ok = True
        except OSError:
            pass
        print(f"  [4/6] 代理转发连通性      : {'✓ 可达' if proxy_ok else '⚠ 不可达'} ({config.redact_url(config.PROXY)})")

    sb_url = config.redact_url(config.code_sandbox_url()) or "http://code-sandbox:8766"
    sb_tok = "已配Token" if config.code_sandbox_token() else "按需拉起(make research/eval 自动注入Token)"
    calc_desc = f"code-sandbox({sb_url}, {sb_tok})"
    print(f"  [5/6] 运行模式与沙箱      : LLM={config.mode()} | Docker沙箱={'是' if config.sandboxed() else '否'} | 计算后端={calc_desc}")

    if config.langfuse_enabled():
        lf_host = config.langfuse_host()
        lf_url = config.redact_url(lf_host)
        lf_ok = False
        try:
            import httpx

            r = httpx.get(f"{lf_host}/api/public/health", timeout=1.5, trust_env=False)
            lf_ok = 200 <= r.status_code < 300
        except Exception:  # noqa: BLE001
            lf_ok = False
        lf_state = "✓ 已启用且可达" if lf_ok else "⚠ 已启用但未连通"
        print(f"  [6/6] Langfuse 可观测     : {lf_state} ({lf_url}, v4 OTLP/HTTP 官方 SDK / fail-open)")
    else:
        print("  [6/6] Langfuse 可观测     : — 未配置(关闭，零开销跳过)")
    return 0 if ok_all else 1


def cmd_orchestrate(args):
    """LangGraph 技能菜单自选并行编排入口（支持 --dry-run / --no-llm-plan / --date）。"""
    from .orchestrator import run_orchestrator

    config.default_trace_tag("orchestrate")
    final = run_orchestrator(
        today=args.date or "",
        dry_run=bool(args.dry_run),
        use_llm_plan=not bool(args.no_llm_plan),
        run_extract=not bool(args.no_extract),
        emit_progress=not bool(args.dry_run),
    )
    if not args.dry_run:
        for item in final.get("failures") or ():
            stage = item.get("stage") or "collect"
            err_line = config.redact_secrets(str(item.get("error") or "执行失败")).replace("\n", " ")[:240]
            print(f"[ERROR] {item['module']} [{stage}] 失败: {err_line}")
    print(final.get("report", "(无摘要)"))
    if path := final.get("report_path"):
        print(f"\n[orchestrate] 摘要报告已写入 {path}")
    if tpath := final.get("trace_path"):
        print(f"[orchestrate] 完整运行留档已写入 {tpath}")
    if epath := final.get("errors_path"):
        print(f"[orchestrate] ⚠ 原始错误与超期详情已写入 {epath}")
    return 0


def cmd_mcp(args):
    """启动只读 MCP stdio 服务端（或 --list-tools 打印工具 Schema）。"""
    from .mcp import AtomicToolkit, run_stdio_server

    toolkit = AtomicToolkit()
    if args.list_tools:
        print(json.dumps(toolkit.mcp_tool_schemas(), ensure_ascii=False, indent=2))
        return 0
    return run_stdio_server(toolkit)


def cmd_research(args):
    """基于动态加载 Skill + 固定 6 个原子工具的 LangGraph 只读贸易研究入口。"""
    from .mcp import AtomicToolkit
    from .research import run_research_graph

    toolkit = AtomicToolkit()
    if args.list_skills:
        rows = toolkit.skill_index.search("", category=args.category or "", limit=30)
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if args.search_skills is not None:
        rows = toolkit.skill_index.search(args.search_skills, category=args.category or "", limit=10)
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    config.default_trace_tag("research")

    def _on_tool(name: str, tool_args: dict, is_err: bool) -> None:
        arg_s = config.redact_secrets(json.dumps(tool_args, ensure_ascii=False))[:120]
        flag = "✗" if is_err else "→"
        sys.stderr.write(f"[research]   {flag} {name}({arg_s})\n")
        sys.stderr.flush()

    _node_short = {
        "plan_and_route": "plan",
        "gather_evidence": "gather",
        "synthesize": "synthesize",
        "critic_audit": "critic",
        "finalize": "finalize",
    }

    def _on_node(node: str, round_no: int, summary: str, elapsed_s: float) -> None:
        tag = _node_short.get(node, node)
        rnd_s = f" R{round_no}" if node != "finalize" else ""
        sys.stderr.write(f"[research] [{tag}{rnd_s}] {summary} ({elapsed_s:.1f}s)\n")
        sys.stderr.flush()

    eff_max_tokens = None if (args.max_tokens is not None and args.max_tokens <= 0) else args.max_tokens

    def _ask_and_print(question: str, *, leading_blank: bool = False) -> bool:
        res = run_research_graph(
            question,
            toolkit=toolkit,
            max_rounds=args.max_rounds,
            max_tool_calls=args.max_tool_calls,
            max_tokens=eff_max_tokens,
            stream=not bool(args.no_stream),
            reasoning_effort=args.reasoning_effort,
            save_report=bool(args.save),
            on_node_event=_on_node,
            on_tool_call=_on_tool,
        )
        if not res.ok:
            print(f"[ERROR] {res.error}", file=sys.stderr)
            if res.report_path:
                print(f"[research] 失败轨迹已写入 {res.report_path}", file=sys.stderr)
            return False
        print(f"\n{res.answer}" if leading_blank else res.answer)
        skills_s = ",".join(res.loaded_skills) if res.loaded_skills else "无"
        rec_parts = []
        if res.recovered_from_disconnect:
            rec_parts.append("断流自愈")
        if res.recovered_from_truncation:
            rec_parts.append("截断自愈")
        if res.circuit_breaker:
            rec_parts.append(f"熔断:{res.circuit_breaker}")
        rec_tag = f" | {'+'.join(rec_parts)}" if rec_parts else ""
        round_tag = f"轮次 {res.rounds} | 证据 {len(res.evidences)} 条 | "
        print(
            f"\n[research] 完成 [{res.engine}] ({round_tag}{res.elapsed_s:.1f}s | 工具 {len(res.steps)} 次 | Skill: {skills_s} | "
            f"Token total={res.usage.get('total_tokens', 0)} "
            f"[in={res.usage.get('prompt_tokens', 0)}, out={res.usage.get('completion_tokens', 0)}, "
            f"calls={res.usage.get('calls', 0)}]{rec_tag})",
            file=sys.stderr,
        )
        if res.report_path:
            print(f"[research] 简报已写入 {res.report_path}", file=sys.stderr)
        return True

    if args.ask:
        return 0 if _ask_and_print(args.ask) else 1

    print("tradepulse 只读贸易研究交互终端（动态 Skill + 6 个固定原子工具；输入 exit 退出）")
    while True:
        try:
            q = input("\n研究问题> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q:
            continue
        if q.lower() in ("exit", "quit", ":q"):
            break
        _ask_and_print(q, leading_blank=True)
    return 0


def cmd_eval(args):
    """Research Agent 离线量化评测与 A/B 对比入口。"""
    from .research.evals.runner import run_cli

    return run_cli(args)


def main():
    ap = argparse.ArgumentParser(prog="tradepulse", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check", help="环境自检(挂载/数据库/代理/模型)").set_defaults(fn=cmd_check)

    o = sub.add_parser("orchestrate", help="LangGraph 技能菜单自选并行调度(含即时公告提取)")
    o.add_argument("--dry-run", action="store_true", help="仅规划并展示选中/跳过清单，不执行采集与写库")
    o.add_argument("--no-llm-plan", action="store_true", help="禁用模型规划，强制走确定性节律规划(0 token)")
    o.add_argument("--no-extract", action="store_true", help="跳过公告源完成后的即时 tp-extract")
    o.add_argument("--date", default="", help="指定参考日期 YYYY-MM-DD（默认今日，便于 --dry-run 预演）")
    o.set_defaults(fn=cmd_orchestrate)

    m = sub.add_parser("mcp", help="启动只读 MCP stdio 服务端（动态 Skill + 6 个原子工具）")
    m.add_argument("--list-tools", action="store_true", help="仅打印固定原子工具的 MCP Schema 并退出")
    m.set_defaults(fn=cmd_mcp)

    r = sub.add_parser("research", help="只读贸易研究（LangGraph 5 节点循环审校图）")
    r.add_argument("--ask", default="", help="单次研究问题（省略则进入多轮交互终端）")
    r.add_argument("--max-rounds", type=int, default=2, help="LangGraph 研究图最大反思轮次（默认 2，上限 4）")
    r.add_argument("--save", action="store_true", help="将研究结论与工具轨迹落盘到 scratch/reports/")
    r.add_argument("--max-tool-calls", type=int, default=12, help="单轮全局工具调用硬上限（默认 12，防止单步发散撑爆上下文）")
    r.add_argument("--max-tokens", type=int, default=12288, help="单次模型调用最大输出 Token 上限（默认 12288 锁死成本上界；传 0 表示不限）")
    r.add_argument("--no-stream", action="store_true", help="关闭 SSE 流式保活，退回非流式请求")
    r.add_argument("--reasoning-effort", default="", help="可选思考深度参数（图节点默认 low；按所用网关支持传 low/high 等）")
    r.add_argument("--list-skills", action="store_true", help="免 Key 列出当前自动发现的全部 Skill 轻量索引")
    r.add_argument("--search-skills", default=None, help="免 Key 测试按关键词动态检索 Skill")
    r.add_argument("--category", default="", help="配合 --list-skills/--search-skills 过滤分类（research/collector/platform）")
    r.set_defaults(fn=cmd_research)

    from .research.evals.runner import build_arg_parser as _build_eval_parser

    ev = sub.add_parser("eval", help="Research Agent 离线量化评测与 A/B 对比（支持 LLM-as-a-Judge 与跨文件比对）")
    _build_eval_parser(ev)
    ev.set_defaults(fn=cmd_eval)

    args = ap.parse_args()
    sys.exit(args.fn(args))


if __name__ == "__main__":
    main()
