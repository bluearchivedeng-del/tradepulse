"""断源诊断 LangGraph 状态机（PEP 562 延迟导入，未装 langgraph 时仍可跑轻量工具与单测）。"""


def __getattr__(name: str):
    if name in ("build_graph", "build_supervisor"):
        from . import graph
        return getattr(graph, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
