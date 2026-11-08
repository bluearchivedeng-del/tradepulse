"""Code Agent 决策层:decide("code_edit", payload) → 编辑规格 JSON。

与主图的 journal 模式同款(用户裁决 2026-11-08:开发阶段用 GLM 模拟):
- CodeJournalLLM:决策日志回放(src/evals/journals/code/<case>.json),
  缺决策落 pending 并抛 PendingDecision——录制-回放环;
- CodeAPILLM:OpenAI 兼容预留(.env TPD_CODE_*),接入方式与 DeepSeekLLM
  同构,唯一差异是提示词(编辑规格契约)。

编辑规格契约(受限编辑词汇,见 workspace.apply_edits):
  {"target": "<白名单文件>", "edits": [{"find","replace","why"}], "note": "..."}
"""
import json
from pathlib import Path

import httpx

from .. import config
from ..graph import guardrails

JOURNAL_DIR = Path(__file__).resolve().parent.parent / "evals" / "journals" / "code"

_PROMPT = """你是 trade-pulse 的改码执行人,在沙箱工作区内工作。只允许"精确查找-替换"
编辑(确定性应用):find 必须在目标文件中恰好出现一次,否则编辑被拒。
红线(方案与代码都不得触碰):东财/eastmoney;绕反爬与伪造站点安全头;
向 tp/ 引入第三方依赖(playwright/selenium/requests 均禁);psd_vintage 与
data/backup 相关逻辑勿动。修复优先参数级(判例:portwatch 深分页 400 →
压低单查询行数;端点迁移 → 改 BASE 常量),改后验证=单跑无回归。
只输出 JSON:
{"target": "skills/src-.../collector.py 或 config.json",
 "edits": [{"find": "<原文精确片段>", "replace": "<替换后>", "why": "<依据>"}],
 "note": "<一句话说明,含验证预期>"}"""


class PendingDecision(RuntimeError):
    """code journal 缺决策——payload 已落盘,等模型填编辑规格。"""


class CodeJournalLLM:
    name = "glm5.3-code-journal"

    def __init__(self, case_id: str):
        self.case_id = case_id
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0,
                      "total_tokens": 0, "calls": 0}

    def decide(self, node: str, payload: dict) -> dict:
        self.usage["calls"] += 1
        p = JOURNAL_DIR / f"{self.case_id}.json"
        journal = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        if node not in journal:
            d = config.SCRATCH / "codejournal-pending"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{self.case_id}-{node}.json").write_text(
                json.dumps({"case": self.case_id, "node": node, "payload": payload},
                           ensure_ascii=False, indent=2), encoding="utf-8")
            raise PendingDecision(
                f"[code:{self.case_id}] journal 缺决策点 {node}:payload 已写入 "
                f"{config.SCRATCH}/codejournal-pending/;把编辑规格填入 {p}")
        out = journal[node]
        err = _validate(out)
        if err:
            raise ValueError(f"[code:{self.case_id}] journal 编辑规格不合法:{err}")
        return out


class CodeAPILLM:
    name = "code-api"

    def __init__(self):
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0,
                      "total_tokens": 0, "calls": 0}

    def decide(self, node: str, payload: dict) -> dict:
        last_err = ""
        for _ in range(3):
            resp = httpx.post(
                f"{config.CODE_BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {config.CODE_API_KEY}"},
                json={"model": config.CODE_MODEL,
                      "response_format": {"type": "json_object"},
                      "messages": [{"role": "system", "content": _PROMPT},
                                   {"role": "user",
                                    "content": json.dumps(payload, ensure_ascii=False)}]},
                timeout=120)
            resp.raise_for_status()
            body = resp.json()
            u = body.get("usage") or {}
            self.usage["prompt_tokens"] += u.get("prompt_tokens", 0)
            self.usage["completion_tokens"] += u.get("completion_tokens", 0)
            self.usage["total_tokens"] += u.get("total_tokens", 0)
            self.usage["calls"] += 1
            try:
                out = json.loads(body["choices"][0]["message"]["content"])
                err = _validate(out)
                if not err:
                    return out
                last_err = err
            except (KeyError, ValueError, json.JSONDecodeError) as e:
                last_err = f"{type(e).__name__}: {e}"
        raise RuntimeError(f"code agent 连续 3 次输出不合法({last_err})")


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
