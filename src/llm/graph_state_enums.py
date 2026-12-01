"""HYPOTHESES/VERDICTS 的无环依赖单一事实源。

说明:graph/state.py 是图状态定义(被 langgraph 消费),llm 层只想要两个
枚举;从 graph.state import 会把图包拖进模型层的导入链,故此处独立声明并
由 graph/state.py 引用(单一事实源反转为:本文件是源,state.py re-export)。
同时提供 Literal 类型别名,供 IDE 自动补全与静态类型检查使用。
"""
from typing import Literal, get_args

Hypothesis = Literal[
    "T_transient",   # 瞬时故障:单跑恢复
    "A_endpoint",    # 端点/请求参数级(404/301/400/超时迁移)
    "B_config",      # 配置级(源侧 id/行号/列名变更)
    "C_parser",      # 解析级(200 但 0 行/值错乱)
    "D_spa",         # SPA/JS 渲染端点
    "E_dead",        # 源死亡/站点边界(403/签名墙/付费墙)
    "unknown",
]

Verdict = Literal["diagnosed", "needs_human", "blind_spot"]
InvestigateAction = Literal["http_probe", "query_db", "read_config", "done"]

HYPOTHESES: tuple[str, ...] = get_args(Hypothesis)
VERDICTS: tuple[str, ...] = get_args(Verdict)
INVESTIGATE_ACTIONS: tuple[str, ...] = get_args(InvestigateAction)
