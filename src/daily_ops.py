"""日常诊断编排（日志扫描 + 新鲜度哨兵 → LangGraph 并行诊断 → 日报与 ATTENTION 报告）。"""
import asyncio
import os
import time

from . import config
from .diagnosis import nodes as N
from .registry import RETIRED
from .tools import freshness as fw, incident_store, read_log


def default_trace_tag(tag: str) -> None:
    """未显式设 TPA_LLM_TRACE_TAG 时按子命令分档。"""
    if not config._clean_env("TPA_LLM_TRACE_TAG"):
        os.environ["TPA_LLM_TRACE_TAG"] = tag


def filter_scan_incidents(hits: list[dict]) -> list[dict]:
    """扫描结果统一过滤：停采过滤 + 24h 同错去重 + 已知瞬时剧集去重。"""
    out = []
    for h in hits:
        if h["module"] in RETIRED or incident_store.seen_recent(h["module"], h["error"]):
            continue
        inc = {"module": h["module"], "error": h["error"], "source": "scan"}
        if not N.transient_episode_reported(inc):
            out.append(inc)
    return out


def run_supervisor(incidents: list[dict]) -> tuple[str, list[dict]]:
    from .diagnosis.graph import build_supervisor
    sup = build_supervisor()
    final = asyncio.run(sup.ainvoke({"incidents": incidents}, config={"recursion_limit": 60}))
    return final.get("aggregate", ""), final.get("results", [])


def select_unresolved_recent(
    active_problem_mods: set[str],
    *,
    chain_alive: bool,
    days: int = 7,
    limit: int = 10,
) -> list[dict]:
    """筛选近 N 日未恢复的诊断记录（已恢复、超期或停采模块不再展示）。

    - 仅回看最近 ``days`` 天；
    - 始终排除已停采模块（RETIRED）；
    - 当日采集链正常运行时（chain_alive=True），仅保留今日仍有报错或哨兵滞后的模块；
    - 当日采集链未运行时（chain_alive=False），无法确认是否恢复，保留近 N 日非停采记录。
    """
    rows = incident_store.recent(limit=max(limit * 5, 50), days=days)
    out = []
    for r in rows:
        mod = r.get("module")
        if mod in RETIRED:
            continue
        if chain_alive and mod not in active_problem_mods:
            continue
        out.append(r)
        if len(out) >= limit:
            break
    return out


def run_agent_day(_args) -> int:
    """日常诊断入口：扫描 + 哨兵 → 并行诊断 → 采集链与复发检查 → 日报/ATTENTION。"""
    default_trace_tag("daily")
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] tradepulse 日常诊断开始")
    today_str = time.strftime("%Y-%m-%d")
    stamp = today_str.replace("-", "")

    hits = read_log.scan(limit=10, today_only=True)
    incidents = filter_scan_incidents(hits)

    seen_mods = {i["module"] for i in incidents}
    raw_wd = fw.watchdog_incidents()
    wd = [
        i for i in raw_wd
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
            "error": f"daily.log 断链迹象:{evidence}——查采集档运行记录与 make daily",
        })

    error_mods_today = {h["module"] for h in hits} | {w["module"] for w in raw_wd}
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
    unresolved = select_unresolved_recent(
        error_mods_today, chain_alive=alive, days=7, limit=10,
    )
    recent_lines = [
        f"- #{r['id']} {r['ts']} {r['module']} → {r['verdict']}({r['hypothesis']})"
        for r in unresolved
    ]
    chain_tag = "" if alive else " + 采集链断链"
    recent_heading = (
        "## 近 7 日未恢复诊断"
        if alive
        else "## 近 7 日未恢复诊断（今日采集链未运行，无法确认恢复）"
    )
    lines = [
        f"# tradepulse 日常汇总 · {today_str}",
        f"- 断源 {len(hits)} 个 | 哨兵 {len(wd)} 项{chain_tag} | 今日批 {len(results)} 例"
        f"(需关注 {len(attention)}) | 累计 {s['total']} 例 | token {s['tokens']}",
        "",
        "## 今日断源(daily.log,同模块取最新)",
        *([f"- {h['module']}: {config.redact_secrets(h['error'])[:100]}" for h in hits] or ["- 无"]),
        *(["", *aggregate.splitlines()] if aggregate else []),
        "",
        recent_heading,
        *(recent_lines or ["- 无"]),
    ]

    config.ensure_dirs()
    reports_dir = config.reports_dir()
    daily = reports_dir / f"daily-{stamp}.md"
    daily.write_text(config.redact_secrets("\n".join(lines)), encoding="utf-8")
    if attention:
        att = reports_dir / f"ATTENTION-{stamp}.md"
        att_text = (
            f"# 需要人关注 · {today_str}\n\n"
            + "\n".join(
                f"- **{r['module']}** → {r['verdict']}({r.get('hypothesis')}): "
                f"{config.redact_secrets(r.get('error', ''))[:120]}" for r in attention
            )
        )
        att.write_text(config.redact_secrets(att_text), encoding="utf-8")
        print(f"⚠ 需人关注 {len(attention)} 例 → {att}")
    print(f"汇总已写 {daily}")
    return 0
