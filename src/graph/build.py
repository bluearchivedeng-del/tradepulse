"""构建单事件诊断状态机：线性主干 + 四个条件边（入口短路、单跑自愈快结、ReAct 取证预算闸、护栏重写循环）。

图形状：
  START → ingest →(合法?)step_reproduce →(仍需诊断?)classify → investigate
                       ↓短路                  ↓单跑自愈快结         ↕(ReAct 有预算 → 循环)
                  step_report ←——————————————┴————— propose ←———————┘
                                                      ↕(命中红线且预算未尽 → 打回重写)
"""
from langgraph.graph import END, START, StateGraph

from ..llm.provider import make_llm
from .nodes import (make_nodes, route_after_ingest, route_after_investigate,
                    route_after_propose, route_after_reproduce)
from .state import IncidentState


def build_graph(llm=None):
    """返回 (compiled_graph, llm_name)。"""
    llm = llm or make_llm()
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
