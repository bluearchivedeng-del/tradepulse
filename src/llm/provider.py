"""模型统一协议与 OpenAI 兼容调用引擎:实现选择在 diagnosis/models.py,mock/deepseek 双模式可互换。

接口刻意窄到只有一个核心方法 decide(node, payload) -> dict:
  - node     决策点名("classify" / "investigate")
  - payload  该决策点的全部上下文
  - 返回     结构化结果 dict

图(langgraph)负责编排,模型 I/O 在此收口——不引 langchain 模型层,
同时提供 call_openai_json() 公共重试引擎(支持 SSE 流式保活与自愈校验)。
"""
import json
from pathlib import Path
import re
import time
from typing import Callable, Protocol

import httpx

from .. import config
from . import fencing, trace as _trace


class LLMProvider(Protocol):
    """所有 LLM 实现(Mock/DeepSeek)的显式契约。"""
    name: str
    usage: dict[str, int]

    def decide(self, node: str, payload: dict) -> dict:
        ...


def new_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}


def _add_usage(dst: dict[str, int], src: dict, *, add_call: bool = False) -> None:
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        dst[k] += src.get(k, 0)
    if add_call:
        dst["calls"] += 1


def _escape_marker_for(key: str) -> Callable[[re.Match[str]], str]:
    def _repl(m: re.Match[str]) -> str:
        raw = m.group(0).lstrip("<").lstrip()
        return f"&lt;/{key}&gt;" if raw.startswith("/") else f"&lt;{key}&gt;"
    return _repl


def render_sections(payload: dict) -> str:
    """payload → XML 分节文本（字符消毒、特权标签与伪造轮次中和、同名标签防逃逸）。"""
    parts = []
    for raw_key, val in payload.items():
        key = str(raw_key)
        if fencing.is_valid_label(key):
            fence = fencing.Fence(label=key)
            parts.append(
                fence.fence_payload(
                    val,
                    max_chars=None,
                    json_indent=1,
                    marker_repl=_escape_marker_for(key),
                )
            )
        else:
            body = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, indent=1)
            body = re.sub(rf"</{re.escape(key)}\s*>", f"&lt;/{key}&gt;", body, flags=re.I)
            parts.append(f"<{key}>\n{body}\n</{key}>")
    return "\n".join(parts)


def _write_llm_trace(**kwargs) -> Path | None:
    return _trace.write_llm_trace(**kwargs)


def _parse_json_response(body: object) -> tuple[str, str, dict]:
    """解析非流式 OpenAI 兼容 JSON 响应，返回 (content, reasoning, usage)。"""
    if not isinstance(body, dict):
        raise TypeError(f"响应顶层非 JSON 对象: {type(body).__name__}")
    u = body.get("usage")
    msg = body["choices"][0]["message"]
    raw_content = msg["content"]
    if not isinstance(raw_content, str):
        raise TypeError(f"message.content 非字符串: {type(raw_content).__name__}")
    reasoning = msg.get("reasoning_content")
    return raw_content, (reasoning if isinstance(reasoning, str) else ""), (u if isinstance(u, dict) else {})


def _consume_sse_response(
    resp: httpx.Response,
    *,
    max_stream_seconds: float,
    t_start: float,
) -> tuple[str, str, dict]:
    """消费 OpenAI 兼容 SSE 流式响应，返回 (content, reasoning, usage)。"""
    if resp.status_code >= 400:
        resp.read()
        resp.raise_for_status()
    headers = getattr(resp, "headers", None) or {}
    content_type = str(headers.get("content-type", "")).lower()
    if "application/json" in content_type and "event-stream" not in content_type:
        resp.read()
        return _parse_json_response(resp.json())

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    u: dict = {}
    got_any_chunk = False
    try:
        for raw_line in resp.iter_lines():
            if time.monotonic() - t_start > max_stream_seconds:
                raise httpx.ReadTimeout(
                    f"SSE stream exceeded {max_stream_seconds:.0f}s total wall time"
                )
            line = raw_line.strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if not data_str:
                continue
            if data_str == "[DONE]":
                break
            got_any_chunk = True
            chunk = json.loads(data_str)
            if not isinstance(chunk, dict):
                raise TypeError(f"SSE chunk 非 JSON 对象: {type(chunk).__name__}")
            if chunk.get("error"):
                raise ValueError(f"SSE 服务端返回错误: {chunk['error']}")
            cu = chunk.get("usage")
            if isinstance(cu, dict) and cu:
                u = cu
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta")
            if not isinstance(delta, dict):
                delta = choices[0].get("message")
            if not isinstance(delta, dict):
                continue
            if isinstance(rc := delta.get("reasoning_content"), str) and rc:
                reasoning_parts.append(rc)
            if isinstance(ct := delta.get("content"), str) and ct:
                content_parts.append(ct)
    except httpx.HTTPError as e:
        setattr(e, "_partial_content", "".join(content_parts))
        setattr(e, "_partial_reasoning", "".join(reasoning_parts))
        setattr(e, "_partial_usage", u)
        setattr(e, "_got_any_chunk", got_any_chunk)
        raise
    return "".join(content_parts), "".join(reasoning_parts), u


def call_openai_json(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    payload: dict | None = None,
    user_content: str | None = None,
    validator: Callable[[dict], str],
    usage: dict[str, int],
    label: str,
    timeout: float = 90.0,
    max_retries: int = 3,
    stream: bool = False,
    max_stream_seconds: float | None = None,
    max_tokens: int | None = None,
    extra_body: dict | None = None,
) -> dict:
    """OpenAI 兼容 JSON 决策公共引擎（SSE 流式保活、断流防重复计费、自愈校验重试与脱敏留档）。"""
    resolved_user = user_content if user_content is not None else render_sections(payload or {})
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": resolved_user},
    ]
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
    stream_wall_limit = (
        max_stream_seconds if max_stream_seconds is not None else max(timeout * 2.0, 600.0)
    )
    client_timeout = (
        httpx.Timeout(
            connect=min(30.0, timeout),
            read=timeout,
            write=min(60.0, timeout),
            pool=min(30.0, timeout),
        )
        if stream
        else timeout
    )
    last_err = ""
    last_kind = "validation"
    started_at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    t0_total = time.monotonic()
    call_usage = new_usage()
    turns: list[dict] = []
    final_ok = False
    active_extra = dict(extra_body) if extra_body else {}

    def _log_turn(attempt: int, t_turn: float, status: str, **extra) -> None:
        entry = {"attempt": attempt + 1, "elapsed_s": time.monotonic() - t_turn, "status": status}
        entry.update({k: v for k, v in extra.items() if v})
        turns.append(entry)

    try:
        with httpx.Client(timeout=client_timeout) as client:
            for attempt in range(max_retries):
                t_turn = time.monotonic()
                req_json: dict = {
                    "model": model,
                    "response_format": {"type": "json_object"},
                    "messages": messages,
                }
                if stream:
                    req_json["stream"] = True
                if max_tokens is not None:
                    req_json["max_tokens"] = max_tokens
                for ek, ev in active_extra.items():
                    if ek not in ("model", "messages", "response_format", "stream"):
                        req_json[ek] = ev

                try:
                    if stream:
                        with client.stream("POST", endpoint, headers=headers, json=req_json) as resp:
                            raw_content, reasoning, u = _consume_sse_response(
                                resp, max_stream_seconds=stream_wall_limit, t_start=t_turn,
                            )
                    else:
                        resp = client.post(endpoint, headers=headers, json=req_json)
                        resp.raise_for_status()
                        raw_content, reasoning, u = _parse_json_response(resp.json())
                except httpx.HTTPStatusError as e:
                    last_err, last_kind = f"{type(e).__name__}: {e}", "http"
                    try:
                        resp_body = (e.response.text or "")[:2000]
                    except Exception:  # noqa: BLE001
                        resp_body = ""
                    if e.response.status_code == 400 and active_extra:
                        active_extra = {}
                        _log_turn(attempt, t_turn, "HTTP 400(自动剥离扩展参数重试)",
                                  error=last_err, response_body=resp_body)
                        continue
                    _log_turn(attempt, t_turn, f"HTTP {e.response.status_code}",
                              error=last_err, response_body=resp_body)
                    if attempt + 1 < max_retries:
                        time.sleep(45.0 if e.response.status_code in (401, 429) else 1.5 * (attempt + 1))
                    continue
                except httpx.HTTPError as e:
                    last_err, last_kind = f"{type(e).__name__}: {e}", "network"
                    partial_usage = getattr(e, "_partial_usage", None) or {}
                    if partial_usage:
                        _add_usage(usage, partial_usage)
                        _add_usage(call_usage, partial_usage)
                    _log_turn(
                        attempt, t_turn, type(e).__name__,
                        error=last_err, usage=partial_usage,
                        reasoning=getattr(e, "_partial_reasoning", ""),
                        raw_content=getattr(e, "_partial_content", ""),
                    )
                    # 读超时或已收块断流立即止损防重复计费；连接类错误保留重试
                    if isinstance(e, httpx.ReadTimeout) or bool(getattr(e, "_got_any_chunk", False)):
                        break
                    if attempt + 1 < max_retries:
                        time.sleep(1.5 * (attempt + 1))
                    continue
                except (KeyError, IndexError, TypeError, ValueError) as e:
                    last_err, last_kind = f"{type(e).__name__}: {e}", "validation"
                    _log_turn(attempt, t_turn, "校验未通过", error=last_err)
                    continue

                _add_usage(usage, u, add_call=True)
                _add_usage(call_usage, u, add_call=True)

                try:
                    out = json.loads(raw_content)
                    err = validator(out)
                    if not err:
                        _log_turn(attempt, t_turn, "成功", usage=u,
                                  raw_content=raw_content, reasoning=reasoning)
                        final_ok = True
                        return out
                    last_err, last_kind = err, "validation"
                except (KeyError, IndexError, TypeError, ValueError) as e:
                    last_err, last_kind = f"{type(e).__name__}: {e}", "validation"

                retry_feedback = ""
                if raw_content:
                    retry_feedback = (
                        f"上一轮输出未通过格式校验({last_err}),请严格按 JSON 契约修正后重新输出。"
                    )
                    messages.append({"role": "assistant", "content": raw_content})
                    messages.append({"role": "user", "content": retry_feedback})
                _log_turn(
                    attempt, t_turn, "校验未通过", error=last_err, usage=u,
                    raw_content=raw_content, reasoning=reasoning, retry_feedback=retry_feedback,
                )

        attempts_done = len(turns)
        safe_err = config.redact_secrets(last_err, extra=(api_key,))
        if last_kind == "validation" and attempts_done == max_retries:
            raise RuntimeError(f"{label} 连续 {attempts_done} 次输出不合法({safe_err})")
        raise RuntimeError(f"{label} 第 {attempts_done}/{max_retries} 次调用失败({safe_err})")
    finally:
        try:
            _write_llm_trace(
                label=label, model=model, endpoint=endpoint,
                system_prompt=system_prompt, user_content=resolved_user,
                turns=turns, ok=final_ok, last_err=last_err, usage=call_usage,
                total_elapsed_s=time.monotonic() - t0_total, max_retries=max_retries,
                started_at=started_at, stream=stream,
                redact_extra=(api_key,) if api_key else (),
            )
        except Exception:  # noqa: BLE001——观测落盘失败绝不拖垮主链路
            pass
