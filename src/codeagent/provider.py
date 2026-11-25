"""Code Agent 决策层:decide("code_edit", payload) → 编辑规格 JSON。

与主图的 journal/deepseek 模式同构复用(消除重复代码):
- CodeJournalLLM:继承 JournalLLM,决策日志回放(src/evals/journals/code/<case>.json),
  缺决策落 pending 并抛 PendingDecision,天然支持多稿队列;
- CodeAPILLM:复用 call_openai_json 自愈重试引擎(.env TPA_CODE_*),唯一差异是提示词与校验函数。

编辑规格契约(受限编辑词汇,见 workspace.apply_edits):
  {"target": "<白名单文件>", "edits": [{"find","replace","why"}], "note": "..."}
  或 {"refuse": true, "reason": "..."}
"""
import json
from pathlib import Path

from .. import config
from ..graph import guardrails
from ..llm.journal_llm import JournalLLM, PendingDecision  # noqa: F401  re-export
from ..llm.provider import call_openai_json, new_usage

JOURNAL_DIR = Path(__file__).resolve().parent.parent / "evals" / "journals" / "code"

_PROMPT = """你是 trade-pulse 的改码执行人,在沙箱工作区内工作。只允许"精确查找-替换"
编辑(确定性应用):find 必须在目标文件中恰好出现一次,否则编辑被拒。
payload 的 <business_rules> 是该源技能剧本全文(操作约束与判例),编辑不得违背;
若带 <casebook_history>(历史病历),参考过往修复方案、拒绝理由与失败记录,避免重复无效修改;
其中红线是背景知识,why/note 须用正面表述转述(如"尊重站点边界"),
不得照抄否定句原句。红线(方案与代码都不得触碰):东财/eastmoney;绕反爬与
伪造站点安全头;向 tp/ 引入第三方依赖(playwright/selenium/requests 均禁);
psd_vintage 与 data/backup 相关逻辑勿动。修复优先参数级(判例:portwatch
深分页 400 → 压低单查询行数;端点迁移 → 改 BASE 常量),改后验证=单跑无回归。
只输出 JSON:
{"target": "skills/src-.../collector.py 或 config.json",
 "edits": [{"find": "<原文精确片段>", "replace": "<替换后>", "why": "<依据>"}],
 "note": "<一句话说明,含验证预期>"}"""


class CodeJournalLLM(JournalLLM):
    name = "glm5.3-code-journal"

    def __init__(self, case_id: str):
        super().__init__(
            case_id,
            journal_dir=JOURNAL_DIR,
            pending_subdir="codejournal-pending",
            validator=lambda _node, out: _validate(out),
            case_prefix="code:",
        )


class CodeAPILLM:
    name = "code-api"

    def __init__(self):
        self.usage = new_usage()

    def decide(self, node: str, payload: dict) -> dict:
        return call_openai_json(
            base_url=config.CODE_BASE_URL,
            api_key=config.CODE_API_KEY,
            model=config.CODE_MODEL,
            system_prompt=_PROMPT,
            payload=payload,
            validator=_validate,
            usage=self.usage,
            label="code agent",
            timeout=300.0,   # glm-5.3 系推理模型:大载荷(源码+剧本)思考期长,120s 实测超时(2026-11-24)
        )


def make_code_llm(case_id: str):
    """None = 禁用(off / api 未配 key 时如实降级拒绝,不静默换实现)。"""
    if config.CODE_AGENT == "off":
        return None
    if config.CODE_AGENT == "api":
        if not (config.CODE_API_KEY and config.CODE_BASE_URL and config.CODE_MODEL):
            return None
        return CodeAPILLM()
    return CodeJournalLLM(case_id)


def _validate(out) -> str:
    if not isinstance(out, dict):
        return "输出不是 JSON 对象"
    if out.get("refuse") is True:
        # 拒绝改码是合法产出(环境/配置类问题改码无效且越界)
        return "" if out.get("reason") else "拒绝改码缺 reason"
    if not out.get("target"):
        return "缺 target"
    if not isinstance(out.get("edits"), list) or not out["edits"]:
        return "缺 edits(至少一条;环境类问题应输出 refuse)"
    if guardrails.veto(json.dumps(out, ensure_ascii=False))[0]:
        return "编辑规格命中红线词"
    return ""
