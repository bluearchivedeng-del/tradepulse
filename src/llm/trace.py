"""LLM 调用输入输出 Markdown 留档（全量密钥脱敏、线程安全追加）。"""
from pathlib import Path
import threading
import time

from .. import config

_TRACE_LOCK = threading.Lock()


def _fenced_block(text: str, lang: str = "") -> str:
    fence = config.md_fence(text)
    body = text if text.endswith("\n") else text + "\n"
    return f"{fence}{lang}\n{body}{fence}"


def format_llm_trace(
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
    """将单次 call_openai_json() 的完整输入输出与尝试记录渲染为 Markdown（全量脱敏）。"""
    def _clean(s: str) -> str:
        return config.redact_secrets(s or "", extra=redact_extra)

    safe_user = _clean(user_content)
    safe_last_err = _clean(last_err)
    time_short = started_at.split(" ", 1)[-1] if " " in started_at else started_at
    attempts_done = len(turns)
    if ok:
        status_detail = f"成功（第 {attempts_done}/{max_retries} 次尝试，总耗时 {total_elapsed_s:.2f}s）"
    else:
        err_suffix = f"；末错：`{safe_last_err}`" if safe_last_err else ""
        status_detail = (
            f"失败（尝试 {attempts_done}/{max_retries} 次，总耗时 {total_elapsed_s:.2f}s{err_suffix}）"
        )
    lines = [
        "---",
        "",
        f"## [{time_short}] {label} · `{model}` · {'成功' if ok else '失败'}",
        "",
        f"- **时间**: {started_at}",
        f"- **Endpoint**: `{config.redact_url(endpoint)}`{'（SSE 流式）' if stream else ''}",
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
        if tu := t.get("usage"):
            lines.append(
                f"- **Token**: prompt={tu.get('prompt_tokens', 0)} / "
                f"completion={tu.get('completion_tokens', 0)} / total={tu.get('total_tokens', 0)}"
            )
        if t.get("error"):
            lines.append(f"- **错误**: `{_clean(t['error'])}`")
        for field, title, lang in (
            ("response_body", "服务端错误响应", "text"),
            ("reasoning", "思考过程（reasoning_content）", "text"),
            ("raw_content", "模型输出（content）", "json"),
        ):
            if t.get(field):
                lines += ["", f"##### {title}", "", _fenced_block(_clean(t[field]), lang)]
        if t.get("retry_feedback"):
            lines += ["", f"- **自愈重试反馈**: {_clean(t['retry_feedback'])}"]
    return "\n".join(lines) + "\n"


def write_llm_trace(**kwargs) -> Path | None:
    """将单次真实 API 调用的完整输入输出追加写入当日 Markdown 记录（线程安全）。"""
    if not config.llm_trace_enabled():
        return None
    now = time.gmtime()
    stamp = time.strftime("%Y%m%d", now)
    day_iso = time.strftime("%Y-%m-%d", now)
    tag = config.llm_trace_tag()
    path = config.llm_traces_dir() / f"llm-{tag}-{stamp}.md"
    entry = format_llm_trace(**kwargs)
    with _TRACE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        need_header = (not path.exists()) or path.stat().st_size == 0
        with path.open("a", encoding="utf-8") as f:
            if need_header:
                f.write(
                    f"# LLM 调用输入输出记录 · {day_iso} ({tag})\n\n"
                    "> 记录每次真实 API 调用（含校验重试与超时失败）"
                    "的完整输入与原始输出；不含 API Key 与请求头。"
                    "在 Actions 中作为短期 Artifact 留档，不发布至公开 Release。\n"
                )
            f.write("\n" + entry)
    return path
