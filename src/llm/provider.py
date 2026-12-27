"""OpenAI 兼容 JSON / Tool Calling 调用统一引擎（SSE 流式保活、外部文本围栏渲染、自适应交错思考、自愈重试与脱敏留档）。

由编排层（orchestrator/planner.py、orchestrator/executor.py）、研究图（research/graph.py）、
隔离计算子图（codeagent/llm.py）及评测裁判（research/evals/runner.py）统一调用。
"""
import json
from pathlib import Path
import re
import threading
import time
from typing import Callable

import httpx

from .. import config
from ..observability import langfuse as _lf
from . import fencing, trace as _trace

_SESSION_USAGE_LOCK = threading.Lock()
_SESSION_USAGE: dict[str, int] = {
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "total_tokens": 0,
    "calls": 0,
}

# 进程级自适应记忆：记录拒收输入消息中 reasoning_content 的 (base_url, model)，避免重复触发 HTTP 400
_REASONING_INPUT_LOCK = threading.Lock()
_NO_REASONING_INPUT_TARGETS: set[tuple[str, str]] = set()


def reset_reasoning_input_cache() -> None:
    """清空进程内 reasoning_content 输入兼容性缓存（供单元测试隔离使用）。"""
    with _REASONING_INPUT_LOCK:
        _NO_REASONING_INPUT_TARGETS.clear()


def _messages_have_reasoning(messages: object) -> bool:
    if not isinstance(messages, list):
        return False
    return any(isinstance(m, dict) and "reasoning_content" in m for m in messages)


def _strip_reasoning_from_messages(messages: list[dict]) -> list[dict]:
    return [
        {k: v for k, v in m.items() if k != "reasoning_content"}
        if isinstance(m, dict) and "reasoning_content" in m
        else m
        for m in messages
    ]


def build_assistant_tool_message(
    assistant_msg: dict,
    tool_calls: list[dict],
    *,
    content: str | None = None,
) -> dict:
    """构造同周期内自适应保留交错思考（reasoning_content）的 assistant(tool_calls) 消息。

    - 思考模型（返回非空 reasoning / reasoning_content）：自动保留 `reasoning_content` 供同周期下轮连贯排错；
    - 非思考模型（返回空串）：不写入该字段，请求体与标准 OpenAI 协议完全一致。
    """
    text = str(assistant_msg.get("content") or "") if content is None else content
    msg: dict = {
        "role": "assistant",
        "content": text,
        "tool_calls": tool_calls,
    }
    raw_r = assistant_msg.get("reasoning")
    if not isinstance(raw_r, str) or not raw_r.strip():
        raw_r = assistant_msg.get("reasoning_content")
    if isinstance(raw_r, str) and raw_r.strip():
        msg["reasoning_content"] = raw_r
    return msg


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


def _extract_cached_prompt_tokens(src: dict) -> int:
    """从 OpenAI / DeepSeek / GLM / 兼容网关 usage 对象提取缓存命中输入 Token 数。"""
    if not isinstance(src, dict):
        return 0
    for details_key in ("prompt_tokens_details", "input_tokens_details"):
        details = src.get(details_key)
        if isinstance(details, dict):
            raw = details.get("cached_tokens")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
                return int(raw)
    for flat_key in ("prompt_cache_hit_tokens", "cached_tokens", "cache_read_input_tokens"):
        raw = src.get(flat_key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
            return int(raw)
    return 0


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
    cached = _extract_cached_prompt_tokens(src)
    if cached > 0:
        dst["cached_tokens"] = dst.get("cached_tokens", 0) + cached


def _add_usage(
    dst: dict[str, int],
    src: dict,
    *,
    add_call: bool = False,
    track_session: bool = False,
) -> None:
    cached = _extract_cached_prompt_tokens(src)
    delta: dict[str, int] = {
        "prompt_tokens": int(src.get("prompt_tokens") or 0),
        "completion_tokens": int(src.get("completion_tokens") or 0),
        "total_tokens": int(src.get("total_tokens") or 0),
        "calls": 1 if add_call else 0,
    }
    if cached > 0:
        delta["cached_tokens"] = cached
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


_LEADING_THINK_BLOCK_RE = re.compile(r"^\s*<think>(.*?)</think>\s*", re.IGNORECASE | re.DOTALL)
_LEADING_UNCLOSED_THINK_RE = re.compile(r"^\s*<think>(.*)$", re.IGNORECASE | re.DOTALL)


def _extract_reasoning_field(obj: dict) -> str:
    """从 OpenAI 兼容响应的 message / delta 提取结构化思考字段（兼容 reasoning_content 与 reasoning）。"""
    for key in ("reasoning_content", "reasoning"):
        val = obj.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def _split_inline_thinking(content: str, reasoning: str = "") -> tuple[str, str]:
    """自适应剥离并原样保留正文开头的 `<think>...</think>` 思考块。

    - 仅匹配正文开头的 `<think>` 块，避免误伤正文中提及 `<think>` 的普通文本或 JSON 字段；
    - 空白思考块（如关闭思考模式的 `<think>\\n\\n</think>`）仅剥离标签，不视为有效思考；
    - 未闭合的开头 `<think>`（典型于 max_tokens 截断）归入思考链并将正文置空，触发空正文提额重试；
    - 非思考模型无思考字段且无 `<think>` 时返回 `(content, "")`。
    """
    base_r = reasoning if (isinstance(reasoning, str) and reasoning.strip()) else ""
    if not isinstance(content, str) or not content:
        return (content or ""), base_r

    extracted: list[str] = []
    rest = content
    matched_any = False
    while True:
        m = _LEADING_THINK_BLOCK_RE.match(rest)
        if not m:
            break
        matched_any = True
        chunk = m.group(1).strip("\r\n")
        if chunk.strip():
            extracted.append(chunk)
        rest = rest[m.end():]

    m_open = _LEADING_UNCLOSED_THINK_RE.match(rest)
    if m_open:
        matched_any = True
        chunk = m_open.group(1).strip("\r\n")
        if chunk.strip():
            extracted.append(chunk)
        rest = ""

    if not matched_any:
        return content, base_r
    if not extracted:
        return rest, base_r
    inline_r = "\n\n".join(extracted)
    if not base_r:
        merged_r = inline_r
    elif inline_r == base_r.strip("\r\n") or inline_r in base_r:
        merged_r = base_r
    else:
        merged_r = f"{base_r}\n\n{inline_r}"
    return rest, merged_r


def _parse_json_response(body: object) -> tuple[str, str, dict]:
    """解析非流式 OpenAI 兼容 JSON 响应，返回 (content, reasoning, usage)。"""
    if not isinstance(body, dict):
        raise TypeError(f"响应顶层非 JSON 对象: {type(body).__name__}")
    u = body.get("usage")
    usage_dict = u if isinstance(u, dict) else {}
    try:
        msg = body["choices"][0]["message"]
        raw_content = msg["content"]
        if not isinstance(raw_content, str):
            raise TypeError(f"message.content 非字符串: {type(raw_content).__name__}")
        reasoning = _extract_reasoning_field(msg)
    except (KeyError, IndexError, TypeError, ValueError) as e:
        if usage_dict:
            setattr(e, "_partial_usage", usage_dict)
        raise
    clean_content, clean_reasoning = _split_inline_thinking(raw_content, reasoning)
    return clean_content, clean_reasoning, usage_dict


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
            if rc := _extract_reasoning_field(delta):
                reasoning_parts.append(rc)
            if isinstance(ct := delta.get("content"), str) and ct:
                content_parts.append(ct)
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
        p_content, p_reasoning = _split_inline_thinking("".join(content_parts), "".join(reasoning_parts))
        setattr(e, "_partial_content", p_content)
        setattr(e, "_partial_reasoning", p_reasoning)
        setattr(e, "_partial_usage", u)
        setattr(e, "_got_any_chunk", got_any_chunk)
        raise
    clean_content, clean_reasoning = _split_inline_thinking("".join(content_parts), "".join(reasoning_parts))
    return clean_content, clean_reasoning, u


def _parse_tool_message(body: object) -> tuple[dict, dict]:
    """解析支持 tool_calls 的 OpenAI 兼容响应，返回 (assistant_msg, usage)。"""
    if not isinstance(body, dict):
        raise TypeError(f"响应顶层非 JSON 对象: {type(body).__name__}")
    u = body.get("usage")
    usage_dict = u if isinstance(u, dict) else {}
    try:
        choice = body["choices"][0]
        msg = choice["message"]
        if not isinstance(msg, dict):
            raise TypeError(f"choices[0].message 非对象: {type(msg).__name__}")
    except (KeyError, IndexError, TypeError, ValueError) as e:
        if usage_dict:
            setattr(e, "_partial_usage", usage_dict)
        raise
    finish_raw = choice.get("finish_reason")
    finish_s = str(finish_raw).strip() if finish_raw is not None else ""
    content = msg.get("content")
    raw_content_s = content if isinstance(content, str) else ""
    raw_reasoning_s = _extract_reasoning_field(msg)
    content_s, reasoning_s = _split_inline_thinking(raw_content_s, raw_reasoning_s)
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
    assistant_msg: dict = {
        "role": "assistant",
        "content": content_s,
        "reasoning": reasoning_s,
        "finish_reason": finish_s,
    }
    if tool_calls:
        assistant_msg["tool_calls"] = tool_calls
    return assistant_msg, usage_dict


def _consume_sse_tool_response(
    resp: httpx.Response,
    *,
    max_stream_seconds: float,
    t_start: float,
) -> tuple[dict, dict]:
    """消费支持 tool_calls 的 OpenAI 兼容 SSE 流式响应，返回 (assistant_msg, usage)。"""
    if resp.status_code >= 400:
        resp.read()
        resp.raise_for_status()
    headers = getattr(resp, "headers", None) or {}
    content_type = str(headers.get("content-type", "")).lower()
    if "application/json" in content_type and "event-stream" not in content_type:
        resp.read()
        return _parse_tool_message(resp.json())

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    # 按 tool_call index 分桶拼装流式分片（兼容 OpenAI / DeepSeek / GLM 增量与整包模式）
    tc_buckets: dict[int, dict] = {}
    finish_reason = ""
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
            choice0 = choices[0]
            if isinstance(choice0, dict):
                fr = choice0.get("finish_reason")
                if fr is not None and str(fr).strip():
                    finish_reason = str(fr).strip()
            delta = choice0.get("delta") if isinstance(choice0, dict) else None
            if not isinstance(delta, dict):
                delta = choice0.get("message") if isinstance(choice0, dict) else None
            if not isinstance(delta, dict):
                continue
            if rc := _extract_reasoning_field(delta):
                reasoning_parts.append(rc)
            if isinstance(ct := delta.get("content"), str) and ct:
                content_parts.append(ct)
            raw_tcs = delta.get("tool_calls")
            if isinstance(raw_tcs, list):
                for pos, tc in enumerate(raw_tcs):
                    if not isinstance(tc, dict):
                        continue
                    raw_idx = tc.get("index")
                    idx = int(raw_idx) if isinstance(raw_idx, int) else pos
                    slot = tc_buckets.setdefault(idx, {"id": "", "name": "", "args": []})
                    tc_id = tc.get("id")
                    if isinstance(tc_id, str) and tc_id.strip():
                        slot["id"] = tc_id.strip()
                    fn = tc.get("function")
                    if isinstance(fn, dict):
                        fn_name = fn.get("name")
                        if isinstance(fn_name, str) and fn_name:
                            if not slot["name"]:
                                slot["name"] = fn_name
                            elif fn_name != slot["name"]:
                                slot["name"] += fn_name
                        fn_args = fn.get("arguments")
                        if isinstance(fn_args, str) and fn_args:
                            slot["args"].append(fn_args)
                        elif fn_args is not None and not isinstance(fn_args, str):
                            slot["args"].append(json.dumps(fn_args, ensure_ascii=False))
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
        p_content, p_reasoning = _split_inline_thinking("".join(content_parts), "".join(reasoning_parts))
        setattr(e, "_partial_content", p_content)
        setattr(e, "_partial_reasoning", p_reasoning)
        setattr(e, "_partial_usage", u)
        setattr(e, "_got_any_chunk", got_any_chunk)
        raise

    tool_calls: list[dict] = []
    for idx in sorted(tc_buckets):
        slot = tc_buckets[idx]
        name = str(slot["name"] or "").strip()
        if not name:
            continue
        args_s = "".join(slot["args"]) or "{}"
        tool_calls.append({
            "id": str(slot["id"] or f"call_{idx}"),
            "type": "function",
            "function": {"name": name, "arguments": args_s},
        })

    clean_content, clean_reasoning = _split_inline_thinking("".join(content_parts), "".join(reasoning_parts))
    assistant_msg: dict = {
        "role": "assistant",
        "content": clean_content,
        "reasoning": clean_reasoning,
        "finish_reason": finish_reason,
    }
    if tool_calls:
        assistant_msg["tool_calls"] = tool_calls
    return assistant_msg, u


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
    meta_out: dict | None = None,
) -> object:
    """OpenAI 兼容 /chat/completions 公共重试、400 剥离、Token 记账与脱敏留档内核。

    send_and_handle 返回 (done, result, turn_usage, raw_content, reasoning, err, retry_feedback)。
    """
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
    last_err = ""
    last_kind = "validation"
    last_partial_content = ""
    last_partial_reasoning = ""
    started_at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    t0_total = time.monotonic()
    call_usage = new_usage()
    turns: list[dict] = []
    final_ok = False
    final_result_obj: object = None
    final_raw_content = ""
    final_reasoning = ""
    last_req_messages: list[dict] | None = None
    last_req_tools: list[dict] | None = None
    last_req_params: dict = {}
    active_extra = dict(extra_body) if extra_body else {}
    target_key = (base_url.rstrip("/").lower(), model.strip().lower())
    with _REASONING_INPUT_LOCK:
        strip_reasoning = target_key in _NO_REASONING_INPUT_TARGETS
    did_strip_reasoning_on_400 = False

    def _log_turn(attempt: int, t_turn: float, status: str, **extra) -> None:
        entry = {"attempt": attempt + 1, "elapsed_s": time.monotonic() - t_turn, "status": status}
        entry.update({k: v for k, v in extra.items() if v})
        turns.append(entry)

    redact_extra = (api_key,) if api_key else ()
    with _lf.generation_scope(name=label, model=model, redact_extra=redact_extra) as lf_gen:
        try:
            with httpx.Client(timeout=client_timeout) as client:
                for attempt in range(max_retries):
                    t_turn = time.monotonic()
                    req_json = build_req()
                    if strip_reasoning and _messages_have_reasoning(req_json.get("messages")):
                        req_json = dict(req_json)
                        req_json["messages"] = _strip_reasoning_from_messages(req_json["messages"])
                    sent_reasoning_in_msgs = _messages_have_reasoning(req_json.get("messages"))
                    for ek, ev in active_extra.items():
                        if ek not in reserved_keys:
                            req_json[ek] = ev
                    if isinstance(req_json.get("messages"), list):
                        last_req_messages = list(req_json["messages"])
                    if isinstance(req_json.get("tools"), list) and req_json["tools"]:
                        last_req_tools = list(req_json["tools"])
                    else:
                        last_req_tools = None
                    last_req_params = {
                        "stream": bool(req_json.get("stream", False)),
                        **({"max_tokens": req_json["max_tokens"]} if "max_tokens" in req_json else {}),
                        **({"tools_count": len(req_json["tools"])} if isinstance(req_json.get("tools"), list) else {}),
                        **({"tool_choice": req_json["tool_choice"]} if "tool_choice" in req_json else {}),
                        **({"response_format": req_json["response_format"].get("type")} if isinstance(req_json.get("response_format"), dict) else {}),
                        **({ek: ev for ek, ev in active_extra.items() if ek not in reserved_keys}),
                    }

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
                        resp_low = resp_body.lower()
                        extra_explicitly_rejected = bool(
                            active_extra and any(str(ek).lower() in resp_low for ek in active_extra)
                        )
                        if e.response.status_code == 400 and extra_explicitly_rejected:
                            active_extra = {}
                            _log_turn(attempt, t_turn, "HTTP 400(自动剥离扩展参数重试)",
                                      error=last_err, response_body=resp_body)
                            continue
                        if e.response.status_code in (400, 422) and sent_reasoning_in_msgs and not strip_reasoning:
                            strip_reasoning = True
                            did_strip_reasoning_on_400 = True
                            _log_turn(attempt, t_turn, f"HTTP {e.response.status_code}(自动剥离 reasoning_content 重试)",
                                      error=last_err, response_body=resp_body)
                            continue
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
                        last_partial_content = str(getattr(e, "_partial_content", "") or "")
                        last_partial_reasoning = str(getattr(e, "_partial_reasoning", "") or "")
                        if partial_usage:
                            _add_usage(usage, partial_usage, track_session=True)
                            _add_usage(call_usage, partial_usage)
                        _log_turn(
                            attempt, t_turn, type(e).__name__,
                            error=last_err, usage=partial_usage,
                            reasoning=last_partial_reasoning,
                            raw_content=last_partial_content,
                        )
                        # 读超时或已收块断流立即止损防重复计费；连接类错误保留重试
                        if isinstance(e, httpx.ReadTimeout) or bool(getattr(e, "_got_any_chunk", False)):
                            break
                        if attempt + 1 < max_retries:
                            time.sleep(1.5 * (attempt + 1))
                        continue
                    except (KeyError, IndexError, TypeError, ValueError) as e:
                        last_err, last_kind = f"{type(e).__name__}: {e}", "validation"
                        partial_usage = getattr(e, "_partial_usage", None) or {}
                        last_partial_content = str(getattr(e, "_partial_content", "") or "")
                        last_partial_reasoning = str(getattr(e, "_partial_reasoning", "") or "")
                        if partial_usage:
                            _add_usage(usage, partial_usage, add_call=True, track_session=True)
                            _add_usage(call_usage, partial_usage, add_call=True)
                        _log_turn(
                            attempt, t_turn, "校验未通过",
                            error=last_err, usage=partial_usage,
                            reasoning=last_partial_reasoning,
                            raw_content=last_partial_content,
                        )
                        continue

                    _add_usage(usage, u, add_call=True, track_session=True)
                    _add_usage(call_usage, u, add_call=True)
                    if done:
                        if did_strip_reasoning_on_400:
                            with _REASONING_INPUT_LOCK:
                                _NO_REASONING_INPUT_TARGETS.add(target_key)
                        norm_reasoning = reasoning if (isinstance(reasoning, str) and reasoning.strip()) else ""
                        _log_turn(attempt, t_turn, "成功", usage=u,
                                  raw_content=raw_content, reasoning=norm_reasoning)
                        final_ok = True
                        final_result_obj = result
                        final_raw_content = raw_content
                        final_reasoning = norm_reasoning
                        if meta_out is not None:
                            meta_out["reasoning"] = norm_reasoning
                            meta_out["has_reasoning"] = bool(norm_reasoning)
                        return result

                    last_err, last_kind = v_err, "validation"
                    _log_turn(
                        attempt, t_turn, "校验未通过", error=last_err, usage=u,
                        raw_content=raw_content, reasoning=reasoning, retry_feedback=feedback,
                    )

            attempts_done = len(turns)
            safe_err = config.redact_secrets(last_err, extra=(api_key,))
            if last_kind == "validation" and attempts_done == max_retries:
                exc = RuntimeError(f"{label} 连续 {attempts_done} 次输出不合法({safe_err})")
            else:
                exc = RuntimeError(f"{label} 第 {attempts_done}/{max_retries} 次调用失败({safe_err})")
            setattr(exc, "_error_kind", last_kind)
            if last_partial_content:
                setattr(exc, "_partial_content", last_partial_content)
            if last_partial_reasoning:
                setattr(exc, "_partial_reasoning", last_partial_reasoning)
            raise exc
        finally:
            total_elapsed_s = time.monotonic() - t0_total
            try:
                _write_llm_trace(
                    label=label, model=model, endpoint=endpoint,
                    system_prompt=trace_system, user_content=trace_user,
                    turns=turns, ok=final_ok, last_err=last_err, usage=call_usage,
                    total_elapsed_s=total_elapsed_s, max_retries=max_retries,
                    started_at=started_at, stream=stream,
                    redact_extra=redact_extra,
                )
            except Exception:  # noqa: BLE001——观测落盘失败绝不拖垮主链路
                pass
            try:
                if lf_gen.active:
                    base_messages: list[dict] = (
                        last_req_messages
                        if last_req_messages is not None
                        else [
                            {"role": "system", "content": trace_system},
                            {"role": "user", "content": trace_user},
                        ]
                    )
                    # 对齐官方 langfuse.openai._extract_chat_prompt：带 tools 时上报 {"tools": [...], "messages": [...]}，
                    # 使 Langfuse UI 同时展示完整工具 Schema 定义与对话消息；无 tools 时保持纯 messages 数组。
                    gen_input: object = (
                        {"tools": last_req_tools, "messages": base_messages}
                        if last_req_tools
                        else base_messages
                    )
                    if final_ok:
                        if isinstance(final_result_obj, dict) and final_result_obj.get("role") == "assistant":
                            r_text = str(final_result_obj.get("reasoning") or "")
                            gen_output: object = {
                                "role": "assistant",
                                "content": final_result_obj.get("content", ""),
                                **(
                                    {"reasoning_content": r_text}
                                    if r_text.strip()
                                    else {}
                                ),
                                **(
                                    {"tool_calls": final_result_obj["tool_calls"]}
                                    if final_result_obj.get("tool_calls")
                                    else {}
                                ),
                                **(
                                    {"finish_reason": final_result_obj["finish_reason"]}
                                    if final_result_obj.get("finish_reason")
                                    else {}
                                ),
                            }
                        else:
                            gen_output = {
                                **({"reasoning_content": final_reasoning} if final_reasoning.strip() else {}),
                                "content": final_raw_content,
                            }
                    else:
                        gen_output = {
                            "error": last_err,
                            **({"partial_content": last_partial_content} if last_partial_content else {}),
                            **({"partial_reasoning": last_partial_reasoning} if last_partial_reasoning.strip() else {}),
                        }
                    cached_toks = min(
                        int(call_usage.get("prompt_tokens") or 0),
                        max(0, int(call_usage.get("cached_tokens") or 0)),
                    )
                    gen_meta: dict[str, object] = {
                        "endpoint": config.redact_url(endpoint),
                        "attempts": len(turns),
                        "max_retries": max_retries,
                        "stream": stream,
                        "stripped_reasoning_on_400": did_strip_reasoning_on_400,
                        "elapsed_s": round(total_elapsed_s, 3),
                        "turns": [
                            {
                                "attempt": t.get("attempt"),
                                "status": t.get("status"),
                                "elapsed_s": round(float(t.get("elapsed_s") or 0.0), 3),
                            }
                            for t in turns
                        ],
                    }
                    if cached_toks > 0:
                        gen_meta["cached_tokens"] = cached_toks
                        gen_meta["cache_hit_rate"] = round(
                            cached_toks / max(1, int(call_usage.get("prompt_tokens") or 0)),
                            4,
                        )
                    lf_gen.update(
                        input=gen_input,
                        output=gen_output,
                        model=model,
                        usage=call_usage,
                        model_parameters=last_req_params or None,
                        metadata=gen_meta,
                        level="DEFAULT" if final_ok else "ERROR",
                        status_message=last_err if not final_ok else None,
                    )
            except Exception:  # noqa: BLE001——Langfuse 上报失败绝不拖垮主链路
                pass


def _make_client_timeout(timeout: float, stream: bool) -> float | httpx.Timeout:
    if not stream:
        return timeout
    return httpx.Timeout(
        connect=min(30.0, timeout),
        read=timeout,
        write=min(60.0, timeout),
        pool=min(30.0, timeout),
    )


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
    meta_out: dict | None = None,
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
    client_timeout = _make_client_timeout(timeout, stream)

    cur_max_tokens = [max_tokens]

    def _build_req() -> dict:
        req: dict = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": list(messages),
        }
        if stream:
            req["stream"] = True
        if cur_max_tokens[0] is not None:
            req["max_tokens"] = cur_max_tokens[0]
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
        if raw_content.strip():
            feedback = f"上一轮输出未通过格式校验({v_err}),请严格按 JSON 契约修正后重新输出。"
            messages.append({"role": "assistant", "content": raw_content})
            messages.append({"role": "user", "content": feedback})
        else:
            # 思考模型在 max_tokens 内耗尽思考链会导致 content 为空；重试时放开上限并要求大幅精简思考
            if cur_max_tokens[0] is not None:
                cur_max_tokens[0] = None
            feedback = (
                "上一轮输出为空（通常因思考过程耗尽 max_tokens 上限而未输出正文）。"
                "请大幅精简思考，立即直接输出合法的单个 JSON 对象。"
            )
            if messages and messages[-1].get("role") == "user":
                messages[-1] = {
                    "role": "user",
                    "content": f"{messages[-1].get('content') or ''}\n\n{feedback}",
                }
            else:
                messages.append({"role": "user", "content": feedback})
        return False, None, u, raw_content, reasoning, v_err, feedback

    return _run_chat_loop(  # type: ignore[return-value]
        base_url=base_url, api_key=api_key, model=model, label=label,
        trace_system=system_prompt, trace_user=resolved_user,
        client_timeout=client_timeout, max_retries=max_retries, stream=stream,
        extra_body=extra_body, reserved_keys=("model", "messages", "response_format", "stream", "max_tokens"),
        rate_limit_sleep=45.0, usage=usage,
        build_req=_build_req, send_and_handle=_send_and_handle,
        meta_out=meta_out,
    )


def _format_tool_messages_for_trace(
    messages: list[dict],
    *,
    per_msg_limit: int = 4000,
) -> tuple[str, str]:
    """提炼多轮 Tool-Calling 完整交互历史供 Markdown Trace 留档（含 assistant/tool 中间轮次）。"""
    sys_txt = ""
    non_sys: list[dict] = []
    for m in messages:
        if m.get("role") == "system" and not sys_txt:
            sys_txt = str(m.get("content") or "")
        else:
            non_sys.append(m)
    if len(non_sys) == 1 and non_sys[0].get("role") == "user":
        return sys_txt, str(non_sys[0].get("content") or "")
    parts: list[str] = []
    for idx, m in enumerate(non_sys, 1):
        role = str(m.get("role") or "?")
        name = str(m.get("name") or "").strip()
        header = f"[{idx}] {role}" + (f" ({name})" if name else "")
        body_pieces: list[str] = []
        content = str(m.get("content") or "")
        if content:
            if len(content) > per_msg_limit:
                content = content[:per_msg_limit] + f"\n...[trace truncated, total {len(content)} chars]"
            body_pieces.append(content)
        if isinstance(rc := m.get("reasoning_content"), str) and rc:
            body_pieces.append(f"reasoning_content: (preserved, {len(rc)} chars)")
        if tcs := m.get("tool_calls"):
            body_pieces.append("tool_calls: " + json.dumps(tcs, ensure_ascii=False))
        parts.append(f"{header}\n" + ("\n".join(body_pieces) if body_pieces else "(empty)"))
    return sys_txt, "\n\n".join(parts)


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
    max_retries: int = 3,
    stream: bool = False,
    max_stream_seconds: float | None = None,
    max_tokens: int | None = None,
    tool_choice: str | dict = "auto",
    extra_body: dict | None = None,
) -> dict:
    """OpenAI 兼容单步 Tool-Calling 调用引擎（支持 SSE 流式保活与断流半成品抢救）。"""
    sys_txt, user_txt = _format_tool_messages_for_trace(messages)
    stream_wall_limit = (
        max_stream_seconds if max_stream_seconds is not None else max(timeout * 4.0, 600.0)
    )
    client_timeout = _make_client_timeout(timeout, stream)

    def _build_req() -> dict:
        req: dict = {"model": model, "messages": messages}
        if tools:
            req["tools"] = tools
            req["tool_choice"] = tool_choice
        if stream:
            req["stream"] = True
        if max_tokens is not None:
            req["max_tokens"] = max_tokens
        return req

    def _send_and_handle(client, endpoint, headers, req_json, t_turn):
        if stream:
            with client.stream("POST", endpoint, headers=headers, json=req_json) as resp:
                assistant_msg, u = _consume_sse_tool_response(
                    resp, max_stream_seconds=stream_wall_limit, t_start=t_turn,
                )
        else:
            resp = client.post(endpoint, headers=headers, json=req_json)
            resp.raise_for_status()
            assistant_msg, u = _parse_tool_message(resp.json())
        parts: list[str] = []
        if assistant_msg.get("content"):
            parts.append(assistant_msg["content"])
        if assistant_msg.get("tool_calls"):
            parts.append("tool_calls: " + json.dumps(assistant_msg["tool_calls"], ensure_ascii=False))
        if parts:
            trace_summary = "\n".join(parts)
        else:
            fr = assistant_msg.get("finish_reason") or "unknown"
            trace_summary = f"[empty response; finish_reason={fr}]"
        return True, assistant_msg, u, trace_summary, assistant_msg.get("reasoning", ""), "", ""

    return _run_chat_loop(  # type: ignore[return-value]
        base_url=base_url, api_key=api_key, model=model, label=label,
        trace_system=sys_txt, trace_user=user_txt,
        client_timeout=client_timeout, max_retries=max_retries, stream=stream,
        extra_body=extra_body, reserved_keys=("model", "messages", "tools", "tool_choice", "stream", "max_tokens"),
        rate_limit_sleep=15.0, usage=usage,
        build_req=_build_req, send_and_handle=_send_and_handle,
    )
