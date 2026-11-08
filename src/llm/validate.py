"""决策校验(逐决策点;Mock/DeepSeek/Journal 三实现共用)。

结构化输出防线的第 2 道:字段齐不齐、枚举对不对。第 1 道在模型侧
(JSON mode/规则),第 3 道是调用方的重试/抛错策略。
"""
from .graph_state_enums import HYPOTHESES, VERDICTS


def validate_decision(node: str, out) -> str:
    """返回空串 = 合法;否则返回错误说明。"""
    if not isinstance(out, dict):
        return "输出不是 JSON 对象"
    if node == "classify":
        if out.get("hypothesis") not in HYPOTHESES:
            return f"hypothesis 非法: {out.get('hypothesis')!r}"
        if not out.get("rationale"):
            return "缺 rationale"
    if node == "propose":
        if out.get("verdict") not in VERDICTS:
            return f"verdict 非法: {out.get('verdict')!r}"
        if not out.get("proposal"):
            return "缺 proposal"
    return ""
