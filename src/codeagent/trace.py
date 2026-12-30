"""CodeAgent 私有试错轨迹留档（仅写 scratch 诊断文件，全量密钥脱敏，不泄露至调用方 State）。"""
from __future__ import annotations

from pathlib import Path
import re
import threading
import time
from typing import Any

from .. import config

_TRACE_LOCK = threading.Lock()
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _clean(text: Any) -> str:
    return config.redact_secrets("" if text is None else str(text))


def _sanitize_task_id(task_id: str) -> str:
    s = _SAFE_ID_RE.sub("-", (task_id or "task").strip()).strip("-")
    return (s or "task")[:40]


def format_codeagent_trace(
    *,
    task_id: str,
    goal: str,
    mode: str,
    status: str,
    attempts: int,
    elapsed_s: float,
    usage: dict[str, int],
    failure_reason: str,
    attempt_log: list[dict[str, Any]],
    started_at: str,
) -> str:
    lines = [
        f"# CodeAgent 私有执行轨迹 · {_clean(task_id)}",
        "",
        f"- **时间**: {started_at}",
        f"- **模式**: `{mode}`",
        f"- **最终状态**: `{status}`",
        f"- **执行尝试**: {attempts} 次 · **耗时**: {elapsed_s:.2f}s",
        f"- **Token**: prompt={usage.get('prompt_tokens', 0)} / "
        f"completion={usage.get('completion_tokens', 0)} / "
        f"total={usage.get('total_tokens', 0)}（调用 {usage.get('calls', 0)} 次）",
    ]
    if failure_reason:
        lines.append(f"- **失败原因**: {_clean(failure_reason)}")
    lines += [
        "",
        "## 任务目标",
        "",
        config.md_code_block(_clean(goal), "text"),
        "",
        "## 尝试明细（私有诊断，未回传至调用方 State）",
    ]
    if not attempt_log:
        lines += ["", "（无代码执行尝试）"]
    for idx, item in enumerate(attempt_log, 1):
        stage = item.get("stage", "execute")
        ok_flag = "OK" if item.get("ok") else "FAIL"
        fp = _clean(item.get("fingerprint", ""))
        fp_tag = f" · 指纹 `{fp}`" if fp else ""
        lines += [
            "",
            f"### 尝试 #{idx} · `{stage}` · {ok_flag}{fp_tag}",
        ]
        if item.get("method_note"):
            lines.append(f"- **口径说明**: {_clean(item['method_note'])}")
        if item.get("code"):
            lines += ["", config.md_code_block(_clean(item["code"]), "python")]
        if item.get("error"):
            ln = item.get("error_lineno")
            ln_tag = f"（第 {ln} 行）" if ln else ""
            lines.append(f"- **执行错误{ln_tag}**: `{_clean(item['error'])}`")
        if item.get("validation_issues"):
            lines.append("- **校验失败项**:")
            for vi in item["validation_issues"]:
                lines.append(f"  - `{_clean(vi.get('rule'))}:{_clean(vi.get('field'))}`: {_clean(vi.get('message'))}")
        if item.get("stdout"):
            lines += ["", "**debug stdout**:", "", config.md_code_block(_clean("\n".join(item["stdout"])), "text")]
    return "\n".join(lines) + "\n"


def write_codeagent_trace(
    *,
    trace_dir: Path | None,
    write_enabled: bool,
    task_id: str,
    goal: str,
    mode: str,
    status: str,
    attempts: int,
    elapsed_s: float,
    usage: dict[str, int],
    failure_reason: str,
    attempt_log: list[dict[str, Any]],
) -> Path | None:
    """将完整试错过程写入私有脱敏 Markdown trace 文件。"""
    if not write_enabled:
        return None
    if trace_dir is None and not config.llm_trace_enabled():
        return None
    base_dir = trace_dir if trace_dir is not None else config.llm_traces_dir()
    now = time.gmtime()
    stamp = time.strftime("%Y%m%d-%H%M%S", now)
    started_at = time.strftime("%Y-%m-%d %H:%M:%S UTC", now)
    safe_id = _sanitize_task_id(task_id)
    content = format_codeagent_trace(
        task_id=task_id or safe_id,
        goal=goal,
        mode=mode,
        status=status,
        attempts=attempts,
        elapsed_s=elapsed_s,
        usage=usage,
        failure_reason=failure_reason,
        attempt_log=attempt_log,
        started_at=started_at,
    )
    with _TRACE_LOCK:
        base_dir.mkdir(parents=True, exist_ok=True)
        path = base_dir / f"codeagent-{stamp}-{safe_id}.md"
        if path.exists():
            # 避免同秒多次调用覆盖
            suffix = int(time.monotonic_ns() % 1_000_000)
            path = base_dir / f"codeagent-{stamp}-{safe_id}-{suffix}.md"
        path.write_text(content, encoding="utf-8")
    return path
