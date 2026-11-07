"""IncidentState:断源事件在图内流转的全部状态。

evidence 用 Annotated[list, operator.add] 归并 reducer——任何节点追加的
证据都保留(审计链完整),这是"每一步结论可回溯"的状态基础。
TypedDict total=False:增量更新是 LangGraph 节点返回值的常规形态。
"""
import operator
from typing import Annotated, TypedDict

# 修复阶梯假设空间(tp-collect 技能 + 附录 C 判例的代码化;
# T_transient 是从判例提炼的第六类:FGIS/USDA 云机房抖动,重跑即愈)
HYPOTHESES = (
    "T_transient",   # 瞬时故障:单跑恢复
    "A_endpoint",    # 端点/请求参数级(404/301/400/超时迁移)
    "B_config",      # 配置级(源侧 id/行号/列名变更)
    "C_parser",      # 解析级(200 但 0 行/值错乱)
    "D_spa",         # SPA/JS 渲染端点
    "E_dead",        # 源死亡/站点边界(403/签名墙/付费墙)
    "unknown",
)

VERDICTS = ("diagnosed", "needs_human", "blind_spot")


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
    llm: str              # 实际使用的模型名(mock/deepseek)——落报告供审计
