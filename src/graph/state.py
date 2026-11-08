"""IncidentState:断源事件在图内流转的全部状态。

evidence 用 Annotated[list, operator.add] 归并 reducer——任何节点追加的
证据都保留(审计链完整),这是"每一步结论可回溯"的状态基础。
TypedDict total=False:增量更新是 LangGraph 节点返回值的常规形态。
"""
import operator
from typing import Annotated, TypedDict

# 修复阶梯假设空间(单一事实源在 llm/graph_state_enums.py,tp-collect 技能
# + 附录 C 判例的代码化;T_transient 是从判例提炼的第六类:FGIS/USDA 云机房
# 抖动,重跑即愈)
from ..llm.graph_state_enums import HYPOTHESES, VERDICTS  # noqa: F401  re-export


class IncidentState(TypedDict, total=False):
    incident: dict        # {module, error, source, replay_stdout?, replay_probes?}
    reproduce: dict       # run_one 工具结果 {ok, exit_code, tail, snapshot, replayed}
    hypothesis: str       # HYPOTHESES 之一
    evidence: Annotated[list[str], operator.add]
    fix_proposal: str
    verdict: str          # VERDICTS 之一
    report: str
    steps: int            # investigate 已用步数(预算控制)
    max_steps: int
    investigate_done: bool  # 本轮无新证可取(收敛标记,防预算循环空转)
    usage: dict           # token 计量快照 {prompt/completion/total_tokens, calls}(累计)
    llm: str              # 实际使用的模型名(mock/deepseek)——落报告供审计
