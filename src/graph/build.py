"""建图:线性主干 + 两个条件边(入口合法性、取证预算闸)+ SQLite checkpointer。

图形状:
  START → ingest →(合法?)reproduce → classify → investigate
                       ↓不合法                    ↓(unknown 且有预算 → 循环)
                     report ←——————— propose ←———┘
                                        ↑ 护栏否决只影响 verdict,不改变拓扑

checkpointer:LangGraph 状态持久化到 scratch/checkpoints.sqlite,thread_id
= 事件 id——同一线程可断点续跑(v1.5 人审门 interrupt 的前提)。
"""
import sqlite3

from langgraph.graph import END, START, StateGraph

from .. import config
from ..llm.provider import make_llm
from .nodes import make_nodes, route_after_ingest, route_after_investigate
from .state import IncidentState


def _checkpointer():
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
        config.ensure_dirs()
        conn = sqlite3.connect(config.SCRATCH / "checkpoints.sqlite",
                               check_same_thread=False)
        return SqliteSaver(conn)
    except Exception:   # noqa: BLE001——缺可选依赖时降级为无持久化,不阻塞诊断
        return None


def build_graph(llm=None, checkpointer=True):
    """返回 (compiled_graph, llm_name)。

    checkpointer:单事件路径用 SQLite 持久化(断点续跑/未来人审门);
    supervisor 的并行 worker 显式关掉——多 worker 并发写同一 sqlite 会锁库,
    且批量路径的记录由事件存储(incident_store)承担,不需要图内检查点。"""
    llm = llm or make_llm()
    nodes = make_nodes(llm)
    g = StateGraph(IncidentState)
    for name, fn in nodes.items():
        g.add_node(name, fn)
    g.add_edge(START, "ingest")
    g.add_conditional_edges("ingest", route_after_ingest,
                            {"step_reproduce": "step_reproduce",
                             "step_report": "step_report"})
    g.add_edge("step_reproduce", "classify")
    g.add_edge("classify", "investigate")
    g.add_conditional_edges("investigate", route_after_investigate,
                            {"investigate": "investigate", "propose": "propose"})
    g.add_edge("propose", "step_report")
    g.add_edge("step_report", END)
    return g.compile(checkpointer=_checkpointer() if checkpointer else None), llm.name
