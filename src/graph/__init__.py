"""编排层:LangGraph 状态机(节点=纯函数,条件边=路由器,预算=steps 封顶)。

采用 PEP 562 延迟导入 build_graph:让不依赖图编译的轻量操作(如 test_correlate、
cli check/tools/scan/incidents)在未安装 langgraph 的宿主机环境中也能直接运行。
"""


def __getattr__(name: str):
    if name == "build_graph":
        from .build import build_graph
        return build_graph
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
