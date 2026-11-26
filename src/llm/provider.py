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
    lines = [
        "---",
        "",
        f"## [{time_short}] {label} · `{model}` · {status_badge}",
        "",
        f"- **时间**: {started_at}",
        f"- **Endpoint**: `{safe_endpoint}`",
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
    3. 校验失败时将错误原因追加到重试对话中(Self-Correction),避免盲目重复同一错误;
    4. 完整输入输出(含重试与超时失败,不含 key)落盘 scratch/llm-traces/llm-<tag>-YYYYMMDD.md。
    """
    user_content = render_sections(payload)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]
    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
    last_err = ""
    started_at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    t0_total = time.monotonic()
    call_usage = new_usage()
    turns: list[dict] = []
    final_ok = False
    try:
        with httpx.Client(timeout=timeout) as client:
            for attempt in range(max_retries):
                t_turn = time.monotonic()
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
                    resp_body = ""
                    try:
                        resp_body = (e.response.text or "")[:2000]
                    except Exception:  # noqa: BLE001
                        pass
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
                    turns.append({
                        "attempt": attempt + 1,
                        "elapsed_s": time.monotonic() - t_turn,
                        "status": type(e).__name__,
                        "error": last_err,
                    })
                    if isinstance(e, httpx.ReadTimeout):
                        # 读超时即放弃,不再重发(2026-11-24 降本裁决):请求已送达,
                        # 服务端会完整生成并计费——重发=同一次生成付 N 遍且大概率
                        # 再超时(判例:code_edit 120s×3 三倍计费,~$1 大头即此)。
                        # 连接类错误(ConnectError/ConnectTimeout)未送达不计费,保留重试。
                        break
                    if attempt + 1 < max_retries:
                        time.sleep(1.5 * (attempt + 1))
                    continue

                raw_content = ""
                reasoning = ""
                u: dict = {}
                try:
                    body = resp.json()
                    if not isinstance(body, dict):
                        raise TypeError(f"响应顶层非 JSON 对象: {type(body).__name__}")
                    u = body.get("usage") or {}
                    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
                        usage[k] += u.get(k, 0)
                        call_usage[k] += u.get(k, 0)
                    usage["calls"] += 1
                    call_usage["calls"] += 1

                    msg = body["choices"][0]["message"]
                    raw_content = msg["content"]
                    if isinstance(msg.get("reasoning_content"), str):
                        reasoning = msg["reasoning_content"]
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
                except (KeyError, IndexError, TypeError, ValueError) as e:   # ValueError 含 JSONDecodeError
                    last_err = f"{type(e).__name__}: {e}"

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

        raise RuntimeError(f"{label} 连续 {max_retries} 次输出不合法({config.redact_secrets(last_err, extra=(api_key,))})")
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
