"""IncidentState:断源事件在图内流转的全部状态与子结构契约。

evidence 与 veto_feedback 用 Annotated[list, operator.add] 归并 reducer——
任何节点追加的证据都保留(审计链完整),这是"每一步结论可回溯"的状态基础。
TypedDict total=False:增量更新是 LangGraph 节点返回值的常规形态。
"""
import operator
from typing import Annotated, Literal, TypedDict

# 修复阶梯假设空间(单一事实源在 llm/graph_state_enums.py)
from ..llm.graph_state_enums import HYPOTHESES, VERDICTS, Hypothesis, Verdict  # noqa: F401  re-export


class IncidentInput(TypedDict, total=False):
    """进入诊断图的事件输入结构(消除各处隐式 dict 键名猜测)。"""
    module: str                        # 采集器装载名(如 portwatch / ukrbonds)
    error: str                         # 错误摘要或哨兵超龄描述
    kind: Literal["error", "data_quality"]
    source: str                        # 事件来源(scan / watchdog / manual / fixture:*)
    replay_stdout: str | None          # 离线回放注入的复现输出
    replay_probes: dict[str, dict]     # 离线回放注入的探针响应 {url: {status, body_head}}


class ReproduceResult(TypedDict, total=False):
    """run_one.run_collector 的返回结构。"""
    ok: bool
    replayed: bool
    exit_code: int
    tail: str
    snapshot: str | None
    duration_s: float


class IncidentState(TypedDict, total=False):
    incident: IncidentInput
    reproduce: ReproduceResult
    hypothesis: Hypothesis
    evidence: Annotated[list[str], operator.add]
    fix_proposal: str
    verdict: Verdict
    report: str
    steps: int                                      # investigate 已用步数(预算控制)
    max_steps: int
    investigate_done: bool                          # 本轮无新证可取(收敛标记,防预算循环空转)
    investigate_actions: Annotated[list[str], operator.add]  # ReAct 已执行动作签名(防重复空转)
    propose_attempts: int                           # 方案重写已用次数(护栏打回循环的预算)
    propose_regen: bool                             # True=本稿被否决,路由回 propose 重写
    veto_feedback: Annotated[list[str], operator.add]   # 历次否决理由(重写的上下文)
    usage: dict[str, int]                           # token 计量快照 {prompt/completion/total_tokens, calls}(累计)
    llm: str                                        # 实际使用的模型名(mock/glm5.3-journal/deepseek)
