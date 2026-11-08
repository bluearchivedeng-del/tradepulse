"""DeepSeekLLM:OpenAI 兼容 chat/completions + JSON 输出 + 校验重试。

结构化输出三道防线:
  1. response_format=json_object(模型侧约束)
  2. 逐决策点校验(hypothesis 必须在枚举内 / verdict 必须合法),失败重试
  3. 连续 3 次不合法即抛错——宁可停也不带病进入下一节点
"""
import json

import httpx

from .. import config
from .graph_state_enums import VERDICTS
from .validate import validate_decision

_CLASSIFY = f"""你是 trade-pulse(粮食+海运贸易观测系统)的断源排障分级器。
对给定采集器故障事件,从修复阶梯(tp-collect 技能)中选一个假设:
- T_transient: 瞬时故障(单跑即恢复;USDA/FGIS 对云机房时通时断判例)
- A_endpoint: 端点/请求参数级(404/301/400;端点迁移或深分页越界)
- B_config: 配置级(源侧 id/行号/列名变更,改 config.json)
- C_parser: 解析级(HTTP 200 但 0 行/值错乱;kerning 散空格、表头漂移判例)
- D_spa: SPA/JS 渲染端点(curl 空壳;需 browser-to-curl 攻坚)
- E_dead: 源死亡/站点边界(403/签名头/付费墙;不绕墙,走镜像或盲区)
- unknown: 证据不足
只输出 JSON: {{"hypothesis": "<上述之一>", "rationale": "<一句话,引用判例依据>"}}"""

_PROPOSE = f"""你是 trade-pulse 的断源修复方案起草人。v1 阶段你只起草、不执行:
一切代码/config 修改都是提案,由人审执行。红线:东财全线禁用;不绕反爬
(签名头/验证码/登录墙);tp/ 纯标准库(禁 playwright/selenium/requests);
psd_vintage 与 data/backup 勿动;config 未提交时禁 git checkout/reset。
按分级给出最小修复路径,优先引用判例。
payload 带 past_incidents 时参考历史结论:同形态复发是重要信号
(如反复瞬时=网络面问题,反复同假设=上次修复未根治)。
若 payload 带 veto_feedback(上一稿被护栏否决),必须换正面表述重写——
避开所列关键词(如把"不要绕反爬"改写为"尊重站点边界"),不得改换实质方案。
只输出 JSON: {{"proposal": "<具体方案,含验证步骤>", "verdict": "<{VERDICTS} 之一>"}}
verdict 语义: diagnosed=已自愈或无需改动 / needs_human=修复需人审 / blind_spot=声明盲区"""

PROMPTS = {"classify": _CLASSIFY, "propose": _PROPOSE}


class DeepSeekLLM:
    name = "deepseek"

    def __init__(self):
        # token 计量:每次 API 响应的 usage 都累计(含校验失败的重试轮——
        # 重试同样花钱,账必须记全)
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0,
                      "total_tokens": 0, "calls": 0}

    def decide(self, node: str, payload: dict) -> dict:
        system = PROMPTS[node]
        last_err = ""
        for _ in range(3):
            resp = httpx.post(
                f"{config.BASE_URL}/chat/completions",
                headers={"Authorization": f"Bearer {config.API_KEY}"},
                json={
                    "model": config.MODEL,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                    ],
                },
                timeout=90,
            )
            resp.raise_for_status()
            body = resp.json()
            u = body.get("usage") or {}
            self.usage["prompt_tokens"] += u.get("prompt_tokens", 0)
            self.usage["completion_tokens"] += u.get("completion_tokens", 0)
            self.usage["total_tokens"] += u.get("total_tokens", 0)
            self.usage["calls"] += 1
            try:
                out = json.loads(body["choices"][0]["message"]["content"])
                err = validate_decision(node, out)
                if not err:
                    return out
                last_err = err
            except (KeyError, ValueError, json.JSONDecodeError) as e:
                last_err = f"{type(e).__name__}: {e}"
        raise RuntimeError(f"决策点 {node} 连续 3 次输出不合法({last_err})")
