"""建图:线性主干 + 三个条件边(入口合法性、取证预算闸、护栏打回重写)+ SQLite checkpointer。

图形状:
  START → ingest →(合法?)step_reproduce → classify → investigate
                       ↓不合法                         ↓(unknown 且有预算 → 循环)
                  step_report ←——————— propose ←———————┘
                                          ↕(命中红线且预算未尽 → 打回重写)

checkpointer:LangGraph 状态持久化到 scratch/checkpoints.sqlite,thread_id
= 事件 id——同一线程可断点续跑(v1.5 人审门 interrupt 的前提)。
"""
from pathlib import Path
import sqlite3
import warnings

# 过滤 langgraph.checkpoint 内部触发的 LangChainPendingDeprecationWarning,避免污染 cron 日志
warnings.filterwarnings("ignore", message=".*allowed_objects.*")

from langgraph.graph import END, START, StateGraph

from .. import config
from ..llm.provider import make_llm
from ..tracing import TracedLLM, digest_state
from .nodes import (make_nodes, route_after_ingest, route_after_investigate,
                    route_after_propose)
from .state import IncidentState

_SAVER_CACHE: dict[Path, object] = {}


def _observed(fn, name, tracer):
    """节点观察器:span 输入/输出摘要,异常记 level=ERROR 后原样上抛。"""
    if tracer is None:
        return fn

    def wrapped(state):
        sp = tracer.span(name, input=digest_state(state))
        try:
            out = fn(state)
            try:
                sp.update(output=digest_state(out))
            except Exception:  # noqa: BLE001
                pass
            return out
        except Exception as e:
            try:
                sp.update(level="ERROR", status_message=str(e)[:500])
            except Exception:  # noqa: BLE001
                pass
            raise

    return wrapped


def _checkpointer():
    """按路径缓存 SqliteSaver 单例,避免多次调用 build_graph 产生 SQLite 连接泄漏。"""
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
        config.ensure_dirs()
        db_path = config.SCRATCH / "checkpoints.sqlite"
        if db_path not in _SAVER_CACHE:
            conn = sqlite3.connect(db_path, check_same_thread=False)
            _SAVER_CACHE[db_path] = SqliteSaver(conn)
        return _SAVER_CACHE[db_path]
    except Exception:   # noqa: BLE001——缺可选依赖时降级为无持久化,不阻塞诊断
        return None


def build_graph(llm=None, checkpointer=True, tracer=None):
    """返回 (compiled_graph, llm_name)。

    checkpointer:单事件路径用 SQLite 持久化(断点续跑/未来人审门);
    supervisor 的并行 worker 显式关掉——多 worker 并发写同一 sqlite 会锁库,
    且批量路径的记录由事件存储(incident_store)承担,不需要图内检查点。
    tracer:Langfuse 追踪(None=no-op);LLM 包 TracedLLM 代理,
    节点包 _observed 观察器——埋点不侵入节点本体。"""
    llm = llm or make_llm()
    if tracer:
        llm = TracedLLM(llm, tracer)
    nodes = make_nodes(llm)
    g = StateGraph(IncidentState)
    for name, fn in nodes.items():
        g.add_node(name, _observed(fn, name, tracer))
    g.add_edge(START, "ingest")
    g.add_conditional_edges("ingest", route_after_ingest,
                            {"step_reproduce": "step_reproduce",
                             "step_report": "step_report"})
    g.add_edge("step_reproduce", "classify")
    g.add_edge("classify", "investigate")
    g.add_conditional_edges("investigate", route_after_investigate,
                            {"investigate": "investigate", "propose": "propose"})
    g.add_conditional_edges("propose", route_after_propose,
                            {"propose": "propose", "step_report": "step_report"})
    g.add_edge("step_report", END)
    return g.compile(checkpointer=_checkpointer() if checkpointer else None), llm.name
