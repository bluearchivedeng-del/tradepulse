"""日常诊断编排（日志扫描 + 新鲜度哨兵 → LangGraph 并行诊断 → 日报与 ATTENTION 报告）。"""
import asyncio
import os
import time

from . import config
from .graphs.diagnosis import nodes as N
from .registry import RETIRED
from .tools import freshness as fw, incident_store, read_log


def default_trace_tag(tag: str) -> None:
    """未显式设 TPA_LLM_TRACE_TAG 时按子命令分档。"""
    if not os.environ.get("TPA_LLM_TRACE_TAG", "").split("#", 1)[0].strip():
        os.environ["TPA_LLM_TRACE_TAG"] = tag


def filter_scan_incidents(hits: list[dict], *, dedup: bool = True) -> list[dict]:
    """扫描结果统一过滤：停采过滤 + 24h 同错去重 + 已知瞬时剧集去重。"""
    incidents = [
        {"module": h["module"], "error": h["error"], "source": "scan"}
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
    from .graphs.diagnosis.graph import build_supervisor
    sup = build_supervisor()
    final = asyncio.run(sup.ainvoke({"incidents": incidents}, config={"recursion_limit": 60}))
    return final.get("aggregate", ""), final.get("results", [])


def run_agent_day(_args) -> int:
    """日常诊断入口：扫描 + 哨兵 → 并行诊断 → 采集链与复发检查 → 日报/ATTENTION。"""
    default_trace_tag("daily")
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] tradepulse 日常诊断开始")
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

    attention = [
        r for r in results
        if r.get("verdict") in ("needs_human", "blind_spot", "error")
    ]

    alive, evidence = fw.chain_alive()
    if not alive:
        attention.insert(0, {
            "module": "(采集链)", "verdict": "error", "hypothesis": "-",
            "error": f"daily.log 断链迹象:{evidence}——查采集档运行记录与 daily.sh",
        })

    error_mods_today = {h["module"] for h in hits} | {w["module"] for w in wd}
    rec = [
        r for r in incident_store.recurrence()
        if r["module"] not in RETIRED
        and (r["module"] in error_mods_today or (r.get("last") or "").startswith(today_str))
    ]
    for r in rec:
        attention.append({
            "module": r["module"], "verdict": "recurrence",
            "hypothesis": r["hypothesis"],
            "error": f"7 日内第 {r['count']} 次事件(最近 {r['last']})——按复发阈值升级排查",
        })

    s = incident_store.stats()
    recent_lines = [
        f"- #{r['id']} {r['ts']} {r['module']} → {r['verdict']}({r['hypothesis']})"
        for r in incident_store.recent(10)
    ]
    chain_tag = "" if alive else " + 采集链断链"
    lines = [
        f"# tradepulse 日常汇总 · {today_str}",
        f"- 断源 {len(hits)} 个 | 哨兵 {len(wd)} 项{chain_tag} | 今日批 {len(results)} 例"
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
