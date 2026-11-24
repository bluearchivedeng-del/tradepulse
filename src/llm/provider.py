"""模型工厂与统一协议:按 .env 有无 key 选择实现,三模式完全可互换。

接口刻意窄到只有一个核心方法 decide(node, payload) -> dict:
  - node     决策点名("classify" / "propose" / "code_edit"),决定用哪段系统提示
  - payload  该决策点的全部上下文(错误/复现尾/判例行/证据…)
  - 返回     该决策点的结构化结果(dict)

图(langgraph)负责编排,模型 I/O 在此收口——不引 langchain 的模型层,
换模型 = 换 base_url + model 两个环境变量,图代码零改动。
同时提供 call_openai_json() 公共重试引擎,供 DeepSeekLLM 与 CodeAPILLM 共用。
"""
import json
import time
from typing import Callable, Protocol

import httpx

from .. import config


class LLMProvider(Protocol):
    """所有 LLM 实现(Mock/Journal/DeepSeek/CodeAgent)的显式契约。"""
    name: str
    usage: dict[str, int]

    def decide(self, node: str, payload: dict) -> dict:
        ...


def new_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}


def render_sections(payload: dict) -> str:
    """payload → XML 分节文本(用户消息体,§5 2026-11-18 修订)。

    键名即标签名(payload 键须为合法标签名:字母开头的标识符);
    字符串字段原样进标签(长文本的换行/引号保留,不再被 JSON 转义压扁),
    列表/字典字段在标签内以 JSON 保形。mock/journal 不渲染 prompt,
    此格式仅影响真模型调用。
    """
    parts = []
    for key, val in payload.items():
        body = val if isinstance(val, str) else json.dumps(
            val, ensure_ascii=False, indent=1)
        parts.append(f"<{key}>\n{body}\n</{key}>")
    return "\n".join(parts)


def call_openai_json(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    payload: dict,
    validator: Callable[[dict], str],
    usage: dict[str, int],
    label: str,
    timeout: float = 90.0,
    max_retries: int = 3,
) -> dict:
    """OpenAI 兼容 JSON 决策公共引擎:
    1. 捕获瞬时网络/HTTP 异常并退避重试;
    2. 每次 API 响应均累加 token usage(含校验失败的重试轮);
    3. 校验失败时将错误原因追加到重试对话中(Self-Correction),避免盲目重复同一错误。
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": render_sections(payload)},
    ]
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
    last_err = ""
    with httpx.Client(timeout=timeout) as client:
        for attempt in range(max_retries):
            try:
                resp = client.post(
                    endpoint,
                    headers=headers,
                    json={
                        "model": model,
                        "response_format": {"type": "json_object"},
                        "messages": messages,
                    },
                )
                resp.raise_for_status()
            except httpx.HTTPStatusError as e:
                # 401/429 按分钟级平台侧窗口处理(bigmodel 间歇拦流判例
                # 2026-11-24:伪装 401「身份验证失败」,窗口分钟级开合,与
                # key/请求/路径无关)——45s 长退避跨窗重试;其余 HTTP 错误短退避。
                last_err = f"{type(e).__name__}: {e}"
                if attempt + 1 < max_retries:
                    time.sleep(45.0 if e.response.status_code in (401, 429)
                               else 1.5 * (attempt + 1))
                continue
            except httpx.HTTPError as e:
                last_err = f"{type(e).__name__}: {e}"
                if isinstance(e, httpx.ReadTimeout):
                    # 读超时即放弃,不再重发(2026-11-24 降本裁决):请求已送达,
                    # 服务端会完整生成并计费——重发=同一次生成付 N 遍且大概率
                    # 再超时(判例:code_edit 120s×3 三倍计费,~$1 大头即此)。
                    # 连接类错误(ConnectError/ConnectTimeout)未送达不计费,保留重试。
                    break
                if attempt + 1 < max_retries:
                    time.sleep(1.5 * (attempt + 1))
                continue

            body = resp.json()
            u = body.get("usage") or {}
            for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                usage[k] += u.get(k, 0)
            usage["calls"] += 1

            raw_content = ""
            try:
                raw_content = body["choices"][0]["message"]["content"]
                out = json.loads(raw_content)
                err = validator(out)
                if not err:
                    return out
                last_err = err
            except (KeyError, IndexError, TypeError, ValueError) as e:   # ValueError 含 JSONDecodeError
                last_err = f"{type(e).__name__}: {e}"

            # 自愈重试:把上一轮非法输出和具体校验错误反馈给模型,引导下一轮修正
            if raw_content:
                messages.append({"role": "assistant", "content": raw_content})
                messages.append({
                    "role": "user",
                    "content": f"上一轮输出未通过格式校验({last_err}),请严格按 JSON 契约修正后重新输出。",
                })

    raise RuntimeError(f"{label} 连续 {max_retries} 次输出不合法({last_err})")


def make_llm() -> LLMProvider:
    if config.mode() == "deepseek":
        from .deepseek import DeepSeekLLM
        return DeepSeekLLM()
    from .mock_llm import MockLLM
    return MockLLM()
