"""断源诊断图的数据契约：枚举空间、LangGraph 状态定义与逐节点 JSON 校验。"""
import operator
from typing import Annotated, Literal, TypedDict, get_args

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


# 修复阶梯假设空间(单一事实源在 llm/graph_state_enums.py)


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
