"""Supervisor 图:多事件 fan-out 并行诊断 + 汇聚关联(2026-11-08)。

LangGraph 的 Map-Reduce 模式:
  START --Send×N--> diagnose_one(并行 worker,各跑一张完整诊断子图)
         --barrier--> aggregate(关联分析 + 汇总报告)--> END

worker 是 async 节点、内部 ainvoke 子图——同步节点进线程池执行,
live 复现(网络阻塞型)获得真并行;replay 模式则天然快。
worker 不带 checkpointer(并发锁库取舍,见 build.py docstring),
运维史由 report 节点写 incident_store 承担。

aggregate 刻意用确定性代码而非 LLM:关联规则本身可引用判例
(同上游并发失败=ArcGIS 限流判例;多源瞬时=网络侧抖动),
且汇聚层出错不应消耗模型预算——DESIGN §11 记录取舍。
"""
import operator
import time
from typing import Annotated, TypedDict

from ..tools import http_probe


class SupervisorState(TypedDict, total=False):
    incidents: list[dict]                              # 待诊断事件
    results: Annotated[list[dict], operator.add]       # worker 结案摘要(reducer 归并)
    correlation: list[str]
    aggregate: str


async def _diagnose_one(state):
    from ..tracing import Tracer
    from .build import build_graph
    inc = dict(state["incident"])
    session_id = state.get("session_id") or f"batch:{time.strftime('%Y%m%d-%H%M%S')}"
    tr = Tracer(f"incident:{inc.get('module')}", session_id=session_id,
                batch=True, error=inc.get("error", "")[:120])
    try:
        graph, llm_name = build_graph(checkpointer=False, tracer=tr)
        final = await graph.ainvoke({"incident": inc, "evidence": []},
                                    config={"recursion_limit": 20})
        u = final.get("usage") or {}
        return {"results": [{
            "module": inc.get("module", "?"),
            "kind": inc.get("kind", "error"),
            "error": (inc.get("error") or "")[:120],
            "hypothesis": final.get("hypothesis") or "-",
            "verdict": final.get("verdict", "?"),
            "llm": llm_name,
            "tokens": u.get("total_tokens", 0),
            "calls": u.get("calls", 0),
            "report": (final.get("report") or "").splitlines()[1:3],  # 头两行做摘要
        }]}
    except Exception as e:  # noqa: BLE001——单 worker 崩溃不炸整批,降级为 error 结果
        return {"results": [{
            "module": inc.get("module", "?"),
            "kind": inc.get("kind", "error"),
            "error": f"worker 异常: {type(e).__name__}: {str(e)[:160]}",
            "hypothesis": "-", "verdict": "error", "llm": "-",
            "tokens": 0, "calls": 0, "report": [],
        }]}
    finally:
        tr.flush()


def _fan_out(state):
    """按批次生成唯一的 session_id 并随 Send 下发给各并行 worker(消除全局可变字典)。"""
    from langgraph.constants import Send
    batch_session = f"batch:{time.strftime('%Y%m%d-%H%M%S')}"
    return [
        Send("diagnose_one", {"incident": inc, "evidence": [], "session_id": batch_session})
        for inc in state.get("incidents", [])
    ]


def _correlate(results: list[dict]) -> list[str]:
    """跨事件关联(判例驱动的确定性规则)。"""
    corr: list[str] = []
    host_of = {m: (u.split("//", 1)[1] if "//" in u else u)
               for m, u in http_probe.ENDPOINTS.items()}

    # ① 同上游并发失败:多模块共享一个源主机(如 portwatch/tradenow 同为
    # ArcGIS),同批失败优先查上游而非逐例修(限流/坏节点判例)
    by_host: dict[str, list[dict]] = {}
    for r in results:
        h = host_of.get(r["module"])
        if h and r["verdict"] != "diagnosed":
            by_host.setdefault(h, []).append(r)
    for h, rs in sorted(by_host.items()):
        if len(rs) >= 2:
            mods = ",".join(r["module"] for r in rs)
            if any("429" in (r.get("error") or "") for r in rs):
                corr.append(f"同上游 {h} 并发失败({mods})且含 429——"
                            "疑似上游限流风暴:优先退避/换块等待恢复,"
                            "勿逐例改码(ArcGIS 判例:坏节点窗口 8 次指数退避跨过)")
            else:
                corr.append(f"同上游 {h} 并发失败({mods})——单源故障面,"
                            "先查上游状态页/镜像,再决定是否逐例修复")

    # ② 多源瞬时自愈:网络/上游抖动面,不建议逐例立案
    t = [r for r in results if r.get("hypothesis") == "T_transient"]
    if len(t) >= 2:
        corr.append(f"{len(t)} 例瞬时自愈({','.join(r['module'] for r in t)})——"
                    "网络/上游抖动面:观察复发频率,勿逐例修复")

    # ③ 同假设并发 needs_human:共同根因面优先于逐例修复
    # (如多模块同判 B_config → 环境共同根因,先核代理/网络再动代码)
    by_hyp: dict[str, list[dict]] = {}
    for r in results:
        if r.get("verdict") == "needs_human" and r.get("hypothesis") not in ("-", None):
            by_hyp.setdefault(r["hypothesis"], []).append(r)
    for hyp, rs in sorted(by_hyp.items()):
        if len(rs) >= 2:
            mods = ",".join(r["module"] for r in rs)
            hint = ("疑似环境共同根因(如代理腿/出口网络),先核对环境再逐例修复"
                    if hyp == "B_config" else
                    "同形态并发,先查共同面(上游/网络)再逐例修复")
            corr.append(f"{len(rs)} 例同为 {hyp}({mods})——{hint}")
    return corr


def _aggregate(state):
    results = state.get("results", [])
    corr = _correlate(results)
    n_human = sum(1 for r in results if r["verdict"] == "needs_human")
    n_diag = sum(1 for r in results if r["verdict"] == "diagnosed")
    n_blind = sum(1 for r in results if r["verdict"] == "blind_spot")
    n_err = sum(1 for r in results if r["verdict"] == "error")
    tokens = sum(r.get("tokens", 0) for r in results)
    calls = sum(r.get("calls", 0) for r in results)
    lines = [
        f"# 批量诊断汇总 · {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 事件 {len(results)} 例:diagnosed {n_diag} / needs_human {n_human} / "
        f"blind_spot {n_blind} / worker异常 {n_err} | token total {tokens}(api {calls} 次)",
        "",
        "## 各事件结论",
        *[f"- **{r['module']}** → {r['verdict']}({r['hypothesis']})"
          f" | {r['error'][:80]}" for r in results],
        "",
        "## 跨事件关联",
        *([f"- {c}" for c in corr] if corr else ["- 同批事件未发现共同根因信号"]),
    ]
    return {"correlation": corr, "aggregate": "\n".join(lines)}


def build_supervisor():
    from langgraph.graph import END, START, StateGraph
    g = StateGraph(SupervisorState)
    g.add_node("diagnose_one", _diagnose_one)
    g.add_node("step_aggregate", _aggregate)   # 节点名不得与 state 键同名(§8 判例)
    g.add_conditional_edges(START, _fan_out, ["diagnose_one"])
    g.add_edge("diagnose_one", "step_aggregate")
    g.add_edge("step_aggregate", END)
    return g.compile()
