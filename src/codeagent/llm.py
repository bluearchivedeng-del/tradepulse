"""CodeAgent 默认 LLM 包装器（统一走 src/llm/provider.py，全进程 Token 自动记账）。"""
from __future__ import annotations

from typing import Any, Callable

from .. import config
from ..llm.provider import call_openai_tools


def make_default_llm_fn(
    *,
    base_url: str = "",
    api_key: str = "",
    model: str = "",
    reasoning_effort: str = "",
    max_tokens: int | None = 4096,
    stream: bool = True,
    extra_body: dict[str, Any] | None = None,
    label: str = "codeagent",
) -> Callable[..., dict[str, Any]]:
    """构造与 CodeAgentDeps.llm_fn 契约一致的默认 LLM 调用函数（支持墙钟 timeout_s 透传）。"""
    eff_base_url = base_url or config.BASE_URL
    eff_api_key = api_key or config.API_KEY
    eff_model = model or config.MODEL
    eff_extra = dict(extra_body) if extra_body else {}
    effort = (reasoning_effort or "").strip().lower()
    if effort:
        eff_extra["reasoning_effort"] = effort
    elif "reasoning_effort" not in eff_extra:
        eff_extra["reasoning_effort"] = config.FAST_REASONING_EFFORT or "low"

    def _call(
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        usage: dict[str, int],
        *,
        timeout_s: float = 60.0,
    ) -> dict[str, Any]:
        if not eff_api_key:
            raise RuntimeError("未配置 DEEPSEEK_API_KEY：CodeAgent 需要模型 API 密钥")
        eff_timeout = max(5.0, float(timeout_s))
        return call_openai_tools(
            base_url=eff_base_url,
            api_key=eff_api_key,
            model=eff_model,
            messages=messages,
            tools=tools,
            usage=usage,
            label=label,
            timeout=eff_timeout,
            max_stream_seconds=max(10.0, eff_timeout),
            stream=stream,
            max_tokens=max_tokens,
            extra_body=eff_extra or None,
        )

    return _call
