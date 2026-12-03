"""断源诊断模型适配器（DeepSeekLLM 真模型 + MockLLM 确定性规则基线）。

底层通用 HTTP/SSE 调用由 src/llm/provider.py 提供；本模块仅封装诊断专属的
Prompt、Schema 校验与规则回退实现。
"""
import re

from ... import config
from ...llm.provider import LLMProvider, call_openai_json, new_usage
from .prompts import PROMPTS
from .schema import validate_decision

_FAST_NODES = frozenset({"classify", "investigate"})


class DeepSeekLLM:
    name = "deepseek"
    supports_investigate = True

    def __init__(self):
        self.usage = new_usage()

    def decide(self, node: str, payload: dict) -> dict:
        if node not in PROMPTS:
            raise ValueError(f"未知决策点: {node}")
        is_fast = node in _FAST_NODES
        model = (config.FAST_MODEL or config.MODEL) if is_fast else config.MODEL
        extra_body = (
            {"reasoning_effort": config.FAST_REASONING_EFFORT}
            if is_fast and config.FAST_REASONING_EFFORT
            else None
        )
        return call_openai_json(
            base_url=config.BASE_URL,
            api_key=config.API_KEY,
            model=model,
            system_prompt=PROMPTS[node],
            payload=payload,
            validator=lambda out: validate_decision(node, out),
            usage=self.usage,
            label=f"决策点 {node}",
            timeout=120.0 if is_fast else 180.0,
            stream=True,
            max_stream_seconds=300.0 if is_fast else 600.0,
            extra_body=extra_body,
        )


# —— 提案模板表(与控制流解耦,新人查阅/调整文案时一目了然)——
# 注意:文案中包含 fixture 断言(proposal_must_contain)的关键锚点词,修改前请核对 src/evals/fixtures/
_PROPOSAL_TEMPLATES: dict[str, tuple[str, str]] = {
    "T_transient": (
        "diagnosed",
        "瞬时故障:单跑已恢复,无需改码。维持现状(daily.sh 次日 "
        "12 天重叠窗自愈可兜底);若 7 日内复发≥3 次再升级排查。",
    ),
    "A_endpoint_fas_403": (
        "needs_human",
        "按 FAS Akamai 判例处置:补全浏览器头三件套"
        "(UA+Accept+Accept-Language,无 cookie 无挑战)后重试"
        "——这是官方认可的合法 B 类请求形态;若头三件套仍 403 "
        "再按站点边界升级评估。改码需人审,改后单跑验证。",
    ),
    "A_endpoint": (
        "needs_human",
        "端点/请求参数级:按判例处置——{mod} 先以探针结果区分"
        "「端点迁移」(改 collector.py 顶部 API_BASE 常量,需人审 diff)"
        "与「请求形态越界」(对照 docstring 回退链改参数,如 portwatch "
        "深分页 400 → 单块 ≤3 千行/单港单查,附录 C)。",
    ),
    "B_config": (
        "needs_human",
        "配置/环境级:{mod} 按判例核对环境与 config——"
        "需代理的腿(newswatch/ukrbonds/taiwan/taiwanitem)依赖 "
        "https_proxy(daily.sh 代理补跑段负责);"
        "确认代理进程在位、run_one --proxy 等价环境变量已套;"
        "config.json 只用编辑器改(禁 checkout/reset 判例)。需人审。",
    ),
    "C_parser": (
        "needs_human",
        "解析级:dump 原始响应到 /tmp 对照真实结构,再按 {mod} "
        "docstring 内判例(kerning 散空格/表头星号/列位漂移)修正则;"
        "改码需人审,改后必须单跑验证+accept.sh 基线 diff。",
    ),
    "D_spa": (
        "needs_human",
        "SPA/JS 渲染端点:浏览器渲染只为定位 XHR(调研动作,不进采集链),"
        "定位后 curl 复放;会话绑定或站点挑战墙即放弃该端点,"
        "走镜像或声明盲区。需人审。",
    ),
    "E_dead": (
        "blind_spot",
        "站点边界(403/签名头):与法兰克福签名墙止步判例同款,"
        "按判例找官方镜像(AGMARKNET 403 → FAO GIEWS 先例)"
        "或按附录 D 声明盲区,不硬扛。",
    ),
    "unknown": (
        "needs_human",
        "证据不足,转人工。附全部证据链,建议从单跑复现的完整异常栈"
        "开始;若涉及数据缺口(新鲜度正常但区间有洞),参考手动 since "
        "回补先例(2026-11-03 实案:189 港缺一周,手动补齐 2702 行)。",
    ),
}


class MockLLM:
    name = "mock"

    def __init__(self):
        self.usage = new_usage()   # 规则决策不耗 token,只计调用数

    def decide(self, node: str, payload: dict) -> dict:
        self.usage["calls"] += 1
        if node == "classify":
            return self._classify(payload)
        if node == "propose":
            return self._propose(payload)
        raise ValueError(f"未知决策点: {node}")

    # —— 分级:复现结果 + 错误形态 → 修复阶梯假设 ——
    # 规则序 = 判例特异度从高到低(模块专属判例先于通用 4xx 形态)
    def _classify(self, p: dict) -> dict:
        mod = p.get("module", "")
        blob = (p.get("error", "") + "\n" + p.get("reproduce_tail", "")).lower()

        if p.get("kind") == "data_quality":
            return {
                "hypothesis": "unknown",
                "rationale": "数据质量事件(缺口/覆盖异常)与错误形态阶梯正交——"
                             "采集器此刻能跑通不等于数据完整,不能以复现成功关闭;"
                             "按 docstring 内洞判例走人工回补评估",
            }
        if p.get("reproduce_ok"):
            return {
                "hypothesis": "T_transient",
                "rationale": "单跑即成功:夜间批量失败但现已恢复 → 瞬时故障"
                             "(判例:USDA/FGIS 端点对云机房时通时断,失败先重跑再判死,附录 C)",
            }
        if "403" in blob or "x-security" in blob or "access denied" in blob:
            if mod == "exportsales":
                return {
                    "hypothesis": "A_endpoint",
                    "rationale": "FAS Akamai 判例:官网裸 curl 403,但完整浏览器头"
                                 "三件套(UA+Accept+Accept-Language,无 cookie 无挑战)"
                                 "即 200=合法 B 类请求——403 属请求形态级,非站点边界",
                }
            return {
                "hypothesis": "E_dead",
                "rationale": "403/访问拒绝 = 站点边界信号(判例:乌债法兰克福 API "
                             "X-Security 签名头,止步不绕墙,附录 C/D)",
            }
        if "429" in blob:
            return {
                "hypothesis": "A_endpoint",
                "rationale": "持续限流(复现仍 429)——请求频率/配额形态:"
                             "核对退避参数与配额(判例:ESR 429 递增退避+断点续跑,"
                             "DEMO_KEY 标称 30 次/时;Yahoo FRO 429 重试即过属偶发形态)",
            }
        if "404" in blob or "301" in blob or "400" in blob:
            return {
                "hypothesis": "A_endpoint",
                "rationale": "4xx = 端点/请求参数级(判例:portwatch 深分页 offset>1万 "
                             "必 400,单块≤3千行;或端点迁移,附录 C)",
            }
        if "timeout" in blob or "timed out" in blob or "urlerror" in blob:
            if mod == "context":
                return {
                    "hypothesis": "T_transient",
                    "rationale": "FGIS(装载名 context)超时属云机房抖动形态,"
                                 "重跑优先(判例:失败先重跑再判死,附录 C)",
                }
            return {
                "hypothesis": "unknown",
                "rationale": "超时但复现仍失败,需探针取证后再分级",
            }
        if "0 行" in blob or "rows=0" in blob or "parse" in blob or "expected" in blob:
            return {
                "hypothesis": "C_parser",
                "rationale": "疑似 200 但解析落空/错乱(判例:乌债 kerning 散空格、"
                             "表头星号/列位漂移,详见该模块 docstring)",
            }
        return {
            "hypothesis": "unknown",
            "rationale": "错误形态不匹配已知判例,进入取证循环",
        }

    # —— 方案:分级 → 修复建议(v1 一律只出方案不执行,代码级修复需人审)——
    def _propose(self, p: dict) -> dict:
        hyp = p.get("hypothesis", "unknown")
        mod = p.get("module", "")
        if hyp == "A_endpoint" and mod == "exportsales" and "403" in p.get("error", "").lower():
            verdict, tpl = _PROPOSAL_TEMPLATES["A_endpoint_fas_403"]
        else:
            verdict, tpl = _PROPOSAL_TEMPLATES.get(hyp, _PROPOSAL_TEMPLATES["unknown"])
        return {"proposal": tpl.format(mod=mod), "verdict": verdict}


def make_diagnosis_llm() -> LLMProvider:
    """按 .env 配置返回断源诊断模型实例（deepseek 或 mock 规则基线）。"""
    if config.mode() == "deepseek":
        return DeepSeekLLM()
    return MockLLM()
