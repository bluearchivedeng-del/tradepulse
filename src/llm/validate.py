"""决策校验(逐决策点;Mock/DeepSeek/Journal 三实现共用)。

结构化输出防线的第 2 道:字段齐不齐、枚举对不对。第 1 道在模型侧
(JSON mode/规则),第 3 道是调用方的重试/抛错策略。
"""
from .graph_state_enums import HYPOTHESES, INVESTIGATE_ACTIONS, VERDICTS


def validate_decision(node: str, out) -> str:
    """返回空串 = 合法;否则返回错误说明。"""
    if not isinstance(out, dict):
        return "输出不是 JSON 对象"
    if node == "classify":
        if out.get("hypothesis") not in HYPOTHESES:
            return f"hypothesis 非法: {out.get('hypothesis')!r}"
        rationale = out.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            return "缺 rationale"
        return ""
    if node == "investigate":
        action = out.get("action")
        if action not in INVESTIGATE_ACTIONS:
            return f"action 非法: {action!r}"
        reason = out.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            args_raw = out.get("args")
            if isinstance(args_raw, dict) and args_raw.get("reason"):
                return "缺 reason(reason 须为顶层字段,勿放入 args 内)"
            return "缺 reason(须为顶层非空字符串)"
        args = out.get("args")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return "args 须为 JSON 对象"
        if action == "http_probe":
            url = args.get("url")
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                return "http_probe 缺少合法 http(s) url"
        elif action == "query_db":
            sql = args.get("sql")
            if not isinstance(sql, str) or not sql.strip():
                return "query_db 缺 sql"
            db_name = args.get("db", "live")
            if db_name not in ("live", "snapshot"):
                return f"query_db db 非法: {db_name!r}"
        elif action == "read_config":
            sec = args.get("section")
            if not isinstance(sec, str):
                return "read_config 缺 section 字符串"
        return ""
    if node == "propose":
        if out.get("verdict") not in VERDICTS:
            return f"verdict 非法: {out.get('verdict')!r}"
        proposal = out.get("proposal")
        if not isinstance(proposal, str) or not proposal.strip():
            return "缺 proposal"
        return ""
    return f"未知决策点: {node!r}"
