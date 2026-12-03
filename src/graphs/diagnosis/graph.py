"""断源诊断 LangGraph 状态图组装：单事件状态机（build_graph）+ 批量并行 Supervisor（build_supervisor）。"""
from collections import Counter
import operator
import time
from typing import Annotated, TypedDict

from ...registry import HOSTS
from .models import make_diagnosis_llm
from .nodes import (
    make_nodes,
    route_after_ingest,
    route_after_investigate,
    route_after_propose,
    route_after_reproduce,
)
from .schema import IncidentState




def build_graph(llm=None):
    """返回 (compiled_graph, llm_name)。"""
    from langgraph.graph import END, START, StateGraph
    llm = llm or make_diagnosis_llm()
    nodes = make_nodes(llm)
    g = StateGraph(IncidentState)
    for name, fn in nodes.items():
        g.add_node(name, fn)
    g.add_edge(START, "ingest")
    g.add_conditional_edges(
        "ingest",
        route_after_ingest,
        {"step_reproduce": "step_reproduce", "step_report": "step_report"},
    )
    g.add_conditional_edges(
        "step_reproduce",
        route_after_reproduce,
        {"classify": "classify", "step_report": "step_report"},
    )
    g.add_edge("classify", "investigate")
    g.add_conditional_edges(
        "investigate",
        route_after_investigate,
        {"investigate": "investigate", "propose": "propose"},
    )
    g.add_conditional_edges(
        "propose",
        route_after_propose,
        {"propose": "propose", "step_report": "step_report"},
    )
    g.add_edge("step_report", END)
    return g.compile(), llm.name


class SupervisorState(TypedDict, total=False):
    incidents: list[dict]                              # 待诊断事件
    results: Annotated[list[dict], operator.add]       # worker 结案摘要(reducer 归并)
    correlation: list[str]
    aggregate: str


async def _diagnose_one(state):
    inc = dict(state["incident"])
    base = {"module": inc.get("module", "?"), "kind": inc.get("kind", "error")}
    try:
        graph, llm_name = build_graph()
        final = await graph.ainvoke({"incident": inc, "evidence": []},
                                    config={"recursion_limit": 20})
        u = final.get("usage") or {}
        rep = final.get("reproduce")
        return {"results": [{
            **base,
            "error": (inc.get("error") or "")[:120],
            "full_error": inc.get("error") or "",
            "hypothesis": final.get("hypothesis") or "-",
            "verdict": final.get("verdict", "?"),
            "reproduce_ok": bool(rep.get("ok")) if isinstance(rep, dict) else False,
            "reproduce_ran": rep is not None,
            "fix_proposal": final.get("fix_proposal") or "",
            "llm": llm_name,
            "tokens": u.get("total_tokens", 0),
            "calls": u.get("calls", 0),
            "report": (final.get("report") or "").splitlines()[1:3],  # 头两行做摘要
        }]}
    except Exception as e:  # noqa: BLE001——单 worker 崩溃不炸整批,降级为 error 结果
        return {"results": [{
            **base,
            "error": f"worker 异常: {type(e).__name__}: {str(e)[:160]}",
            "hypothesis": "-", "verdict": "error", "llm": "-",
            "tokens": 0, "calls": 0, "report": [],
        }]}


def _fan_out(state):
    """按事件列表扇出并行诊断 worker。"""
    from langgraph.constants import Send
    return [
        Send("diagnose_one", {"incident": inc, "evidence": []})
        for inc in state.get("incidents", [])
    ]


def _correlate(results: list[dict]) -> list[str]:
    """跨事件关联(判例驱动的确定性规则)。"""
    corr: list[str] = []

    # ① 同上游并发失败:多模块共享一个源主机(如 portwatch/tradenow 同为
    # ArcGIS),同批失败优先查上游而非逐例修(限流/坏节点判例)
    by_host: dict[str, list[dict]] = {}
    for r in results:
        h = HOSTS.get(r["module"])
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
    n = Counter(r["verdict"] for r in results)
    n_human, n_diag = n["needs_human"], n["diagnosed"]
    n_blind, n_err = n["blind_spot"], n["error"]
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
