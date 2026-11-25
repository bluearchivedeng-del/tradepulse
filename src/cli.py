"""tp-agent CLI(全部入口;速查 `python3 -m src.cli --help`)。

  check               环境自检(新人上手第一命令:检查挂载/数据库/代理/目录/模型配置)
  scan                扫描 daily.log 断源(第 0 步自动化;--run 逐个入图)
  incident            手工事件入图(-m 模块 -e 错误;--replay-fixture 借评测数据离线跑)
  replay              判例回放评测(-p auto|mock|journal|deepseek)
  tools               列工具白名单(护栏自证)
  batch               多事件并行诊断(--from-scan / --replay id,id)
  incidents           诊断历史(事件存储 scratch/incidents.db)
  agent-day          日常档 cron 入口:扫描+哨兵→批诊断→汇总→ATTENTION
  watchdog            新鲜度哨兵单独巡检(表节奏+采集链标记)
  compare             金标准对照:GLM journal vs DeepSeek(需 key)
  apply               code agent:沙箱改码+验证+patch(仅容器内)
"""
import argparse
import os
import socket
import sqlite3
import sys
import time
from urllib.parse import urlparse
import uuid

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
        {"module": h["module"], "error": h["error"], "source": "scan"}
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
    print("=== tp-agent 环境自检 ===")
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
        p_host, p_port = parsed.hostname or "127.0.0.1", parsed.port or 7898
        proxy_ok = False
        try:
            with socket.create_connection((p_host, p_port), timeout=1.5):
                proxy_ok = True
        except OSError:
            pass
        print(f"  [4/5] 代理转发连通性   : {'✓ 可达' if proxy_ok else '⚠ 不可达(仅影响需代理源 live 复现)'} ({config.PROXY})")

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


def cmd_agent_day(_args):
    """日常档(cron 入口):扫描+哨兵→批诊断→汇总落盘→需要人关注时写 ATTENTION。

    部署≠跑了判例(trade-pulse 附录 C):首行打「开始」标记,cron 日志次日可验。"""
    _default_trace_tag("daily")
    from .tools import freshness as fw
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] tp-agent 日常档开始")
    today_str = time.strftime("%Y-%m-%d")
    stamp = today_str.replace("-", "")   # 报告文件名日期戳(与 today_str 同源,跨零点不分裂)

    # 1. 扫描当日错误行 + 过滤停采模块 + 24h 去重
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
    attention = [
        r for r in results
        if r.get("verdict") in ("needs_human", "blind_spot", "error")
    ]

    # 4. 采集链断链直判(附录 C 判例):不需要图,直接进 ATTENTION 最高优先级
    alive, evidence = fw.chain_alive()
    if not alive:
        attention.insert(0, {
            "module": "(采集链)", "verdict": "error", "hypothesis": "-",
            "error": f"daily.log 断链迹象:{evidence}——查 crontab 与 tools/catchup.sh(附录 C 判例)",
        })

    # 5. 复发升级(T 判例兑现):7 日内 ≥3 次且最近一次发生在今日(或今日仍有断源)才进今日 ATTENTION,
    #    避免在 0 断源的健康日每天重复生成旧惯犯告警
    today_active_mods = {h["module"] for h in hits} | {w["module"] for w in wd}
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

    # 6. 生成日常汇总与 ATTENTION 报告
    s = incident_store.stats()
    recent_rows = incident_store.recent(10)
    recent_lines = [
        f"- #{r['id']} {r['ts']} {r['module']} → {r['verdict']}({r['hypothesis']})"
        for r in recent_rows
    ]
    lines = [
        f"# tp-agent 日常汇总 · {today_str}",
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


def _invoke_single_graph(incident: dict, *, session_id: str, thread_prefix: str, **meta) -> tuple[dict, str, object]:
    """单事件入图公共执行器(供 cmd_incident 与 cmd_apply 共用,消除重复样板)。"""
    from .graph.build import build_graph
    from .tracing import Tracer
    tr = Tracer(f"{thread_prefix}:{incident.get('module')}", session_id=session_id, **meta)
    graph, llm_name = build_graph(tracer=tr)
    tid = f"{thread_prefix}-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
    try:
        final = graph.invoke(
            {"incident": incident, "evidence": []},
            config={"recursion_limit": 20, "configurable": {"thread_id": tid}},
        )
    finally:
        tr.flush()
    return final, llm_name, tr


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
    final, llm_name, tr = _invoke_single_graph(
        incident, session_id="ops:apply", thread_prefix="apply", fixture=label
    )
    verdict = final.get("verdict")
    print(f"—— 诊断({llm_name}): {verdict} / {final.get('hypothesis')} ——")
    if verdict != "needs_human":
        print("该结论无需改码(code agent 仅服务 needs_human 修复项)")
        return 0
    proposal = final.get("fix_proposal", "")
    print(f"—— 进入 code agent(沙箱工作区;模式 {config.CODE_AGENT})——")
    result = run_code_agent(incident["module"], proposal,
                            case_id=label,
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
    c = result.get("canary")
    if c:
        print(f"\n===== 重叠窗对拍({'通过' if c['ok'] else '未过'}:{c['reason']})=====")
        for t, note in c["tables"].items():
            print(f"  · {t}: {note}")
    print(f"\npatch 已存: {result['patch']}")
    if c is not None and not c["ok"]:
        print("[对拍未过] 值与重叠窗历史不一致——改错或刻意改值均有可能,"
              "降级人审提案,不进入自动应用(退出码 3)")
        return 3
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
    final, llm_name, _ = _invoke_single_graph(
        incident, session_id="ops:single", thread_prefix="inc", source=incident.get("source")
    )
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
    ap = argparse.ArgumentParser(prog="tp-agent",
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

    s = sub.add_parser("agent-day",
                       help="日常档(cron 入口):扫描→批诊断→汇总→ATTENTION")
    s.set_defaults(fn=cmd_agent_day)

    s = sub.add_parser("watchdog", help="新鲜度哨兵单独巡检(表节奏+链标记)")
    s.set_defaults(fn=cmd_watchdog)

    s = sub.add_parser("compare",
                       help="金标准对照:GLM journal vs DeepSeek(需 API key)")
    s.add_argument("fixtures", nargs="*", help="fixture id(默认全部)")
    s.set_defaults(fn=cmd_compare)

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
