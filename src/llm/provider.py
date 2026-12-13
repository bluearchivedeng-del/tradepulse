"""OpenAI 兼容 JSON 调用统一引擎（SSE 流式保活、外部文本围栏渲染、自愈校验重试与脱敏留档）。

由 LangGraph 技能菜单规划（orchestrator/planner.py）与公告两阶段语义提取（orchestrator/executor.py）共用。
"""
import json
from pathlib import Path
import re
import threading
import time
from typing import Callable

import httpx

from .. import config
from . import fencing, trace as _trace

_SESSION_USAGE_LOCK = threading.Lock()
_SESSION_USAGE: dict[str, int] = {
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "total_tokens": 0,
    "calls": 0,
}


def new_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}


def get_session_usage() -> dict[str, int]:
    """返回当前进程内经统一 LLM 层累计的全部 Agent/模块 Token 用量快照。"""
    with _SESSION_USAGE_LOCK:
        return dict(_SESSION_USAGE)


def reset_session_usage() -> None:
    """重置进程级 Token 累加器（供测试隔离使用）。"""
    with _SESSION_USAGE_LOCK:
        for k in _SESSION_USAGE:
            _SESSION_USAGE[k] = 0


def merge_usage(dst: dict[str, int], src: dict[str, int] | None) -> None:
    """将 src 的 Token 与调用次数累加到 dst，并在 total_tokens 缺失时按 prompt+completion 兜底。"""
    if not src:
        return
    p = int(src.get("prompt_tokens") or 0)
    c = int(src.get("completion_tokens") or 0)
    t = int(src.get("total_tokens") or 0)
    if t == 0 and (p or c):
        t = p + c
    dst["prompt_tokens"] = dst.get("prompt_tokens", 0) + p
    dst["completion_tokens"] = dst.get("completion_tokens", 0) + c
    dst["total_tokens"] = dst.get("total_tokens", 0) + t
    dst["calls"] = dst.get("calls", 0) + int(src.get("calls") or 0)


def _add_usage(
    dst: dict[str, int],
    src: dict,
    *,
    add_call: bool = False,
    track_session: bool = False,
) -> None:
    delta = {
        "prompt_tokens": int(src.get("prompt_tokens") or 0),
        "completion_tokens": int(src.get("completion_tokens") or 0),
        "total_tokens": int(src.get("total_tokens") or 0),
        "calls": 1 if add_call else 0,
    }
    merge_usage(dst, delta)
    if track_session:
        with _SESSION_USAGE_LOCK:
            merge_usage(_SESSION_USAGE, delta)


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


def _parse_tool_message(body: object) -> tuple[dict, dict]:
    """解析支持 tool_calls 的 OpenAI 兼容响应，返回 (assistant_msg, usage)。"""
    if not isinstance(body, dict):
        raise TypeError(f"响应顶层非 JSON 对象: {type(body).__name__}")
    u = body.get("usage")
    msg = body["choices"][0]["message"]
    content = msg.get("content")
    content_s = content if isinstance(content, str) else ""
    reasoning = msg.get("reasoning_content")
    reasoning_s = reasoning if isinstance(reasoning, str) else ""
    raw_calls = msg.get("tool_calls")
    tool_calls: list[dict] = []
    if isinstance(raw_calls, list):
        for idx, tc in enumerate(raw_calls):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            raw_args = fn.get("arguments", "{}")
            args_s = raw_args if isinstance(raw_args, str) else json.dumps(raw_args, ensure_ascii=False)
            tool_calls.append({
                "id": str(tc.get("id") or f"call_{idx}"),
                "type": "function",
                "function": {"name": name, "arguments": args_s},
            })
    assistant_msg: dict = {"role": "assistant", "content": content_s, "reasoning": reasoning_s}
    if tool_calls:
        assistant_msg["tool_calls"] = tool_calls
    return assistant_msg, (u if isinstance(u, dict) else {})


def _run_chat_loop(
    *,
    base_url: str,
    api_key: str,
    model: str,
    label: str,
    trace_system: str,
    trace_user: str,
    client_timeout: float | httpx.Timeout,
    max_retries: int,
    stream: bool,
    extra_body: dict | None,
    reserved_keys: tuple[str, ...],
    rate_limit_sleep: float,
    usage: dict[str, int],
    build_req: Callable[[], dict],
    send_and_handle: Callable[[httpx.Client, str, dict, dict, float], tuple[bool, object, dict, str, str, str, str]],
) -> object:
    """OpenAI 兼容 /chat/completions 公共重试、400 剥离、Token 记账与脱敏留档内核。

    send_and_handle 返回 (done, result, turn_usage, raw_content, reasoning, err, retry_feedback)。
    """
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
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
                req_json = build_req()
                for ek, ev in active_extra.items():
                    if ek not in reserved_keys:
                        req_json[ek] = ev

                try:
                    done, result, u, raw_content, reasoning, v_err, feedback = send_and_handle(
                        client, endpoint, headers, req_json, t_turn,
                    )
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
                        time.sleep(rate_limit_sleep if e.response.status_code in (401, 429) else 1.5 * (attempt + 1))
                    continue
                except httpx.HTTPError as e:
                    last_err, last_kind = f"{type(e).__name__}: {e}", "network"
                    partial_usage = getattr(e, "_partial_usage", None) or {}
                    if partial_usage:
                        _add_usage(usage, partial_usage, track_session=True)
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

                _add_usage(usage, u, add_call=True, track_session=True)
                _add_usage(call_usage, u, add_call=True)
                if done:
                    _log_turn(attempt, t_turn, "成功", usage=u,
                              raw_content=raw_content, reasoning=reasoning)
                    final_ok = True
                    return result

                last_err, last_kind = v_err, "validation"
                _log_turn(
                    attempt, t_turn, "校验未通过", error=last_err, usage=u,
                    raw_content=raw_content, reasoning=reasoning, retry_feedback=feedback,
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
                system_prompt=trace_system, user_content=trace_user,
                turns=turns, ok=final_ok, last_err=last_err, usage=call_usage,
                total_elapsed_s=time.monotonic() - t0_total, max_retries=max_retries,
                started_at=started_at, stream=stream,
                redact_extra=(api_key,) if api_key else (),
            )
        except Exception:  # noqa: BLE001——观测落盘失败绝不拖垮主链路
            pass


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
    stream_wall_limit = (
        max_stream_seconds if max_stream_seconds is not None else max(timeout * 2.0, 600.0)
    )
    client_timeout: float | httpx.Timeout = (
        httpx.Timeout(
            connect=min(30.0, timeout),
            read=timeout,
            write=min(60.0, timeout),
            pool=min(30.0, timeout),
        )
        if stream
        else timeout
    )

    def _build_req() -> dict:
        req: dict = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": messages,
        }
        if stream:
            req["stream"] = True
        if max_tokens is not None:
            req["max_tokens"] = max_tokens
        return req

    def _send_and_handle(client, endpoint, headers, req_json, t_turn):
        if stream:
            with client.stream("POST", endpoint, headers=headers, json=req_json) as resp:
                raw_content, reasoning, u = _consume_sse_response(
                    resp, max_stream_seconds=stream_wall_limit, t_start=t_turn,
                )
        else:
            resp = client.post(endpoint, headers=headers, json=req_json)
            resp.raise_for_status()
            raw_content, reasoning, u = _parse_json_response(resp.json())

        try:
            out = json.loads(raw_content)
            err = validator(out)
            if not err:
                return True, out, u, raw_content, reasoning, "", ""
            v_err = err
        except (KeyError, IndexError, TypeError, ValueError) as e:
            v_err = f"{type(e).__name__}: {e}"

        feedback = ""
        if raw_content:
            feedback = f"上一轮输出未通过格式校验({v_err}),请严格按 JSON 契约修正后重新输出。"
            messages.append({"role": "assistant", "content": raw_content})
            messages.append({"role": "user", "content": feedback})
        return False, None, u, raw_content, reasoning, v_err, feedback

    return _run_chat_loop(  # type: ignore[return-value]
        base_url=base_url, api_key=api_key, model=model, label=label,
        trace_system=system_prompt, trace_user=resolved_user,
        client_timeout=client_timeout, max_retries=max_retries, stream=stream,
        extra_body=extra_body, reserved_keys=("model", "messages", "response_format", "stream"),
        rate_limit_sleep=45.0, usage=usage,
        build_req=_build_req, send_and_handle=_send_and_handle,
    )


def call_openai_tools(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict],
    tools: list[dict],
    usage: dict[str, int],
    label: str = "research_turn",
    timeout: float = 90.0,
    max_retries: int = 2,
    max_tokens: int | None = 2048,
    tool_choice: str | dict = "auto",
    extra_body: dict | None = None,
) -> dict:
    """OpenAI 兼容单步 Tool-Calling 调用引擎（供交互式研究 Agent 多轮循环使用）。"""
    sys_txt, user_txt = "", ""
    for m in messages:
        if m.get("role") == "system" and not sys_txt:
            sys_txt = str(m.get("content") or "")
        elif m.get("role") == "user":
            user_txt = str(m.get("content") or "")

    def _build_req() -> dict:
        req: dict = {"model": model, "messages": messages}
        if tools:
            req["tools"] = tools
            req["tool_choice"] = tool_choice
        if max_tokens is not None:
            req["max_tokens"] = max_tokens
        return req

    def _send_and_handle(client, endpoint, headers, req_json, _t_turn):
        resp = client.post(endpoint, headers=headers, json=req_json)
        resp.raise_for_status()
        assistant_msg, u = _parse_tool_message(resp.json())
        trace_summary = assistant_msg.get("content") or json.dumps(
            assistant_msg.get("tool_calls") or [], ensure_ascii=False,
        )
        return True, assistant_msg, u, trace_summary, assistant_msg.get("reasoning", ""), "", ""

    return _run_chat_loop(  # type: ignore[return-value]
        base_url=base_url, api_key=api_key, model=model, label=label,
        trace_system=sys_txt, trace_user=user_txt,
        client_timeout=timeout, max_retries=max_retries, stream=False,
        extra_body=extra_body, reserved_keys=("model", "messages", "tools", "tool_choice"),
        rate_limit_sleep=15.0, usage=usage,
        build_req=_build_req, send_and_handle=_send_and_handle,
    )
