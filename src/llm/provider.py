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
import re
import threading
import time
from pathlib import Path
from typing import Callable, Protocol

import httpx

from .. import config

_TRACE_LOCK = threading.Lock()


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
    同时对同名的闭合标签 </key> 做防逃逸转义(阻断外部错误文本闭合标签注入);
    列表/字典字段在标签内以 JSON 保形。mock/journal 不渲染 prompt,
    此格式仅影响真模型调用。
    """
    parts = []
    for key, val in payload.items():
        if isinstance(val, str):
            body = val.replace(f"</{key}>", f"&lt;/{key}&gt;")
        else:
            body = json.dumps(val, ensure_ascii=False, indent=1)
        parts.append(f"<{key}>\n{body}\n</{key}>")
    return "\n".join(parts)


def _md_fence(text: str) -> str:
    """选用比正文最长连续反引号多 1 个的围栏,防 SKILL.md/源码里的 ``` 破坏 Markdown。"""
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text or "")), default=0)
    return "`" * max(3, longest + 1)


def _fenced_block(text: str, lang: str = "") -> str:
    fence = _md_fence(text)
    body = text if text.endswith("\n") else text + "\n"
    return f"{fence}{lang}\n{body}{fence}"


def _format_llm_trace(
    *,
    label: str,
    model: str,
    endpoint: str,
    system_prompt: str,
    user_content: str,
    turns: list[dict],
    ok: bool,
    last_err: str,
    usage: dict[str, int],
    total_elapsed_s: float,
    max_retries: int,
    started_at: str,
    stream: bool = False,
    redact_extra: tuple[str, ...] = (),
) -> str:
    """把单次 call_openai_json() 的完整输入输出与尝试记录渲染为易读 Markdown（全量脱敏密钥）。"""
    def _clean(s: str) -> str:
        return config.redact_secrets(s or "", extra=redact_extra)

    safe_endpoint = config.redact_url(endpoint)
    safe_user = _clean(user_content)
    safe_last_err = _clean(last_err)
    status_badge = "成功" if ok else "失败"
    time_short = started_at.split(" ", 1)[-1] if " " in started_at else started_at
    attempts_done = len(turns)
    if ok:
        status_detail = f"成功（第 {attempts_done}/{max_retries} 次尝试，总耗时 {total_elapsed_s:.2f}s）"
    else:
        status_detail = (
            f"失败（尝试 {attempts_done}/{max_retries} 次，总耗时 {total_elapsed_s:.2f}s"
            + (f"；末错：`{safe_last_err}`" if safe_last_err else "")
            + "）"
        )
    transport_note = "（SSE 流式）" if stream else ""
    lines = [
        "---",
        "",
        f"## [{time_short}] {label} · `{model}` · {status_badge}",
        "",
        f"- **时间**: {started_at}",
        f"- **Endpoint**: `{safe_endpoint}`{transport_note}",
        f"- **状态**: {status_detail}",
        f"- **Token（本次调用累计）**: prompt={usage.get('prompt_tokens', 0)} / "
        f"completion={usage.get('completion_tokens', 0)} / total={usage.get('total_tokens', 0)}"
        f"（成功响应 {usage.get('calls', 0)} 次）",
        f"- **输入规模**: system {len(system_prompt)} 字 + user {len(safe_user)} 字"
        f"（共 {len(system_prompt) + len(safe_user)} 字）",
        "",
        "### 发送给 AI 的内容（Prompt）",
        "",
        "#### System Prompt",
        "",
        _fenced_block(system_prompt, "text"),
        "",
        "#### User Message",
        "",
        _fenced_block(safe_user, "xml"),
        "",
        "### AI 返回与尝试记录",
    ]
    if not turns:
        lines += ["", "（未产生有效尝试记录）"]
    for t in turns:
        lines += [
            "",
            f"#### 第 {t['attempt']} 次尝试（{t['elapsed_s']:.2f}s · {t['status']}）",
        ]
        tu = t.get("usage")
        if tu:
            lines.append(
                f"- **Token**: prompt={tu.get('prompt_tokens', 0)} / "
                f"completion={tu.get('completion_tokens', 0)} / total={tu.get('total_tokens', 0)}"
            )
        if t.get("error"):
            lines.append(f"- **错误**: `{_clean(t['error'])}`")
        if t.get("response_body"):
            lines += ["", "##### 服务端错误响应", "", _fenced_block(_clean(t["response_body"]), "text")]
        if t.get("reasoning"):
            lines += ["", "##### 思考过程（reasoning_content）", "", _fenced_block(_clean(t["reasoning"]), "text")]
        if t.get("raw_content"):
            lines += ["", "##### 模型输出（content）", "", _fenced_block(_clean(t["raw_content"]), "json")]
        if t.get("retry_feedback"):
            lines += ["", f"- **自愈重试反馈**: {_clean(t['retry_feedback'])}"]
    return "\n".join(lines) + "\n"


def _write_llm_trace(**kwargs) -> Path | None:
    """将单次真实 API 调用的完整输入输出追加写入当日 Markdown 记录(线程安全)。"""
    if not config.llm_trace_enabled():
        return None
    now = time.gmtime()
    stamp = time.strftime("%Y%m%d", now)
    day_iso = time.strftime("%Y-%m-%d", now)
    tag = config.llm_trace_tag()
    path = config.llm_traces_dir() / f"llm-{tag}-{stamp}.md"
    entry = _format_llm_trace(**kwargs)
    with _TRACE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        need_header = (not path.exists()) or path.stat().st_size == 0
        with path.open("a", encoding="utf-8") as f:
            if need_header:
                f.write(
                    f"# LLM 调用输入输出记录 · {day_iso} ({tag})\n\n"
                    "> 记录每次真实 API 调用（含诊断 AI 与修复 AI，含校验重试与超时失败）"
                    "的完整输入与原始输出；不含 API Key 与请求头。同日重跑覆盖 Release 资产。\n"
                )
            f.write("\n" + entry)
    return path


def _parse_json_response(body: object) -> tuple[str, str, dict]:
    """解析非流式 OpenAI 兼容 JSON 响应，返回 (content, reasoning, usage)。"""
    if not isinstance(body, dict):
        raise TypeError(f"响应顶层非 JSON 对象: {type(body).__name__}")
    u = body.get("usage")
    usage_dict = u if isinstance(u, dict) else {}
    msg = body["choices"][0]["message"]
    raw_content = msg["content"]
    if not isinstance(raw_content, str):
        raise TypeError(f"message.content 非字符串: {type(raw_content).__name__}")
    reasoning = msg.get("reasoning_content")
    return raw_content, (reasoning if isinstance(reasoning, str) else ""), usage_dict


def _consume_sse_response(
    resp: httpx.Response,
    *,
    max_stream_seconds: float,
    t_start: float,
) -> tuple[str, str, dict]:
    """消费 OpenAI 兼容 SSE 流式响应，返回 (content, reasoning, usage)。

    - 4xx/5xx 先读取响应体再抛 HTTPStatusError，确保留档可记录服务端错误正文；
    - 若中转网关忽略 stream=true 直接返回 application/json，自动兼容回退为非流式解析；
    - 推理模型逐 token 推送 delta.reasoning_content 与 delta.content，持续保活连接，
      消除非流式长思考期间零字节静默触发 300s ReadTimeout 的根因；
    - 流中途发生网络异常时将已收到的部分内容挂载到异常对象，供留档排查且阻止重复计费。
    """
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
                # 流式 usage 为累计值或末尾汇总，覆盖取最新一份而非累加
                u = cu
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta")
            if not isinstance(delta, dict):
                delta = choices[0].get("message")
            if not isinstance(delta, dict):
                continue
            rc = delta.get("reasoning_content")
            if isinstance(rc, str) and rc:
                reasoning_parts.append(rc)
            ct = delta.get("content")
            if isinstance(ct, str) and ct:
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
    payload: dict,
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
    """OpenAI 兼容 JSON 决策公共引擎:
    1. 支持 SSE 流式读取(stream=True)，消除推理模型大载荷长思考期零字节静默导致的 300s ReadTimeout;
    2. 捕获瞬时网络/HTTP 异常并退避重试；ReadTimeout 或流中途已收块断流立即停止不重发防多倍计费;
    3. 每次 API 响应均累加 token usage(含校验失败的重试轮);
    4. 校验失败时将错误原因追加到重试对话中(Self-Correction),避免盲目重复同一错误;
    5. 完整输入输出(含重试与超时失败,不含 key)落盘 scratch/llm-traces/llm-<tag>-YYYYMMDD.md。
    """
    user_content = render_sections(payload)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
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

                raw_content = ""
                reasoning = ""
                u: dict = {}
                try:
                    if stream:
                        with client.stream(
                            "POST", endpoint, headers=headers, json=req_json
                        ) as resp:
                            raw_content, reasoning, u = _consume_sse_response(
                                resp,
                                max_stream_seconds=stream_wall_limit,
                                t_start=t_turn,
                            )
                    else:
                        resp = client.post(endpoint, headers=headers, json=req_json)
                        resp.raise_for_status()
                        raw_content, reasoning, u = _parse_json_response(resp.json())
                except httpx.HTTPStatusError as e:
                    # 401/429 按分钟级平台侧窗口处理(bigmodel 间歇拦流判例
                    # 2026-11-24:伪装 401「身份验证失败」,窗口分钟级开合,与
                    # key/请求/路径无关)——45s 长退避跨窗重试;其余 HTTP 错误短退避。
                    last_err = f"{type(e).__name__}: {e}"
                    last_kind = "http"
                    resp_body = ""
                    try:
                        resp_body = (e.response.text or "")[:2000]
                    except Exception:  # noqa: BLE001
                        pass
                    if e.response.status_code == 400 and active_extra:
                        # 上游兼容网关不支持扩展推理字段(如 reasoning_effort)时自动剥离并立即重发
                        active_extra = {}
                        turns.append({
                            "attempt": attempt + 1,
                            "elapsed_s": time.monotonic() - t_turn,
                            "status": "HTTP 400(自动剥离扩展参数重试)",
                            "error": last_err,
                            "response_body": resp_body,
                        })
                        continue
                    turns.append({
                        "attempt": attempt + 1,
                        "elapsed_s": time.monotonic() - t_turn,
                        "status": f"HTTP {e.response.status_code}",
                        "error": last_err,
                        "response_body": resp_body,
                    })
                    if attempt + 1 < max_retries:
                        time.sleep(45.0 if e.response.status_code in (401, 429)
                                   else 1.5 * (attempt + 1))
                    continue
                except httpx.HTTPError as e:
                    last_err = f"{type(e).__name__}: {e}"
                    last_kind = "network"
                    partial_content = getattr(e, "_partial_content", "")
                    partial_reasoning = getattr(e, "_partial_reasoning", "")
                    partial_usage = getattr(e, "_partial_usage", None) or {}
                    got_any_chunk = bool(getattr(e, "_got_any_chunk", False))
                    if partial_usage:
                        for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                            usage[k] += partial_usage.get(k, 0)
                            call_usage[k] += partial_usage.get(k, 0)
                    turn_entry: dict = {
                        "attempt": attempt + 1,
                        "elapsed_s": time.monotonic() - t_turn,
                        "status": type(e).__name__,
                        "error": last_err,
                    }
                    if partial_usage:
                        turn_entry["usage"] = partial_usage
                    if partial_reasoning:
                        turn_entry["reasoning"] = partial_reasoning
                    if partial_content:
                        turn_entry["raw_content"] = partial_content
                    turns.append(turn_entry)
                    if isinstance(e, httpx.ReadTimeout) or got_any_chunk:
                        # 读超时或已收到服务端数据块后断流即放弃,不再重发(2026-11-24 降本裁决):
                        # 请求已送达服务端并开始生成计费,重发=同一次生成付 N 遍。
                        # 连接类错误(ConnectError/ConnectTimeout)未送达不计费,保留重试。
                        break
                    if attempt + 1 < max_retries:
                        time.sleep(1.5 * (attempt + 1))
                    continue
                except (KeyError, IndexError, TypeError, ValueError) as e:
                    last_err = f"{type(e).__name__}: {e}"
                    last_kind = "validation"
                    turns.append({
                        "attempt": attempt + 1,
                        "elapsed_s": time.monotonic() - t_turn,
                        "status": "校验未通过",
                        "error": last_err,
                    })
                    continue

                for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    usage[k] += u.get(k, 0)
                    call_usage[k] += u.get(k, 0)
                usage["calls"] += 1
                call_usage["calls"] += 1

                try:
                    out = json.loads(raw_content)
                    err = validator(out)
                    if not err:
                        turns.append({
                            "attempt": attempt + 1,
                            "elapsed_s": time.monotonic() - t_turn,
                            "status": "成功",
                            "usage": u,
                            "raw_content": raw_content,
                            "reasoning": reasoning,
                        })
                        final_ok = True
                        return out
                    last_err = err
                    last_kind = "validation"
                except (KeyError, IndexError, TypeError, ValueError) as e:   # ValueError 含 JSONDecodeError
                    last_err = f"{type(e).__name__}: {e}"
                    last_kind = "validation"

                retry_feedback = ""
                # 自愈重试:把上一轮非法输出和具体校验错误反馈给模型,引导下一轮修正
                if raw_content:
                    retry_feedback = (
                        f"上一轮输出未通过格式校验({last_err}),请严格按 JSON 契约修正后重新输出。"
                    )
                    messages.append({"role": "assistant", "content": raw_content})
                    messages.append({"role": "user", "content": retry_feedback})
                turns.append({
                    "attempt": attempt + 1,
                    "elapsed_s": time.monotonic() - t_turn,
                    "status": "校验未通过",
                    "error": last_err,
                    "usage": u,
                    "raw_content": raw_content,
                    "reasoning": reasoning,
                    "retry_feedback": retry_feedback,
                })

        attempts_done = len(turns)
        safe_err = config.redact_secrets(last_err, extra=(api_key,))
        if last_kind == "validation" and attempts_done == max_retries:
            raise RuntimeError(f"{label} 连续 {attempts_done} 次输出不合法({safe_err})")
        raise RuntimeError(
            f"{label} 第 {attempts_done}/{max_retries} 次调用失败({safe_err})"
        )
    finally:
        try:
            _write_llm_trace(
                label=label,
                model=model,
                endpoint=endpoint,
                system_prompt=system_prompt,
                user_content=user_content,
                turns=turns,
                ok=final_ok,
                last_err=last_err,
                usage=call_usage,
                total_elapsed_s=time.monotonic() - t0_total,
                max_retries=max_retries,
                started_at=started_at,
                stream=stream,
                redact_extra=(api_key,) if api_key else (),
            )
        except Exception:  # noqa: BLE001——观测落盘失败绝不拖垮主链路
            pass


def make_llm() -> LLMProvider:
    if config.mode() == "deepseek":
        from .deepseek import DeepSeekLLM
        return DeepSeekLLM()
    from .mock_llm import MockLLM
    return MockLLM()
