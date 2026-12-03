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


class MockLLM:
    name = "mock"

    def __init__(self):
        self.usage = new_usage()   # 规则决策不耗 token,只计调用数

    def decide(self, node: str, payload: dict) -> dict:
        self.usage["calls"] += 1
        if node == "classify":
            return self._classify(payload)
        raise ValueError(f"未知决策点: {node}")

    # —— 分级:复现结果 + 错误形态 → 根因假设分级 ——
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


def make_diagnosis_llm() -> LLMProvider:
    """按 .env 配置返回断源诊断模型实例（deepseek 或 mock 规则基线）。"""
    if config.mode() == "deepseek":
        return DeepSeekLLM()
    return MockLLM()
