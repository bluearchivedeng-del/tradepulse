"""细粒度错误指纹与连续熔断计数器（避免按异常类名粗粒度误杀正常推进）。"""
from __future__ import annotations

import hashlib
import re

from .backend import ExecOutcome
from .validate import ValidationIssue

REPEAT_CODE_FINGERPRINT = "code:repeat_code"
NO_TOOL_CALL_FINGERPRINT = "protocol:no_tool_call"
ABORT_REJECTED_FINGERPRINT = "abort:rejected"

_LINE_CN_RE = re.compile(r"\(?\s*第\s*\d+\s*行\s*\)?")
_LINE_EN_RE = re.compile(r"\bline\s+\d+\b", re.IGNORECASE)
_HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")
# 仅擦除独立纯数字（保留标识符内的数字如 E1、col_2 与引号内的键名）
_STANDALONE_NUM_RE = re.compile(r"(?<![A-Za-z0-9_'\"])\d+(?:\.\d+)?(?![A-Za-z0-9_'\"])")
_WS_RE = re.compile(r"\s+")


def code_hash(code: str) -> str:
    """对代码做轻量空白规范化后的 SHA-256 短哈希（用于拦截原样重复提交）。"""
    lines = [ln.rstrip() for ln in (code or "").replace("\r\n", "\n").split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    norm = "\n".join(lines)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def normalize_error_message(msg: str) -> str:
    """去掉行号、内存地址与游离数字，保留异常类、标识符与键名（如 KeyError: 'revenue'）。"""
    s = (msg or "").strip()
    if not s:
        return "unknown"
    s = _LINE_CN_RE.sub("", s)
    s = _LINE_EN_RE.sub("line <n>", s)
    s = _HEX_ADDR_RE.sub("0x<addr>", s)
    s = _STANDALONE_NUM_RE.sub("<n>", s)
    s = _WS_RE.sub(" ", s).strip()
    return s[:160] or "unknown"


def make_exec_fingerprint(outcome: ExecOutcome) -> str:
    """执行阶段指纹：(execute, error_type, normalized_key)。"""
    etype = (outcome.error_type or "runtime").strip().lower()
    norm_key = normalize_error_message(outcome.error_message)
    return f"execute:{etype}:{norm_key}"


def make_validate_fingerprint(issues: list[ValidationIssue]) -> str:
    """校验阶段指纹：按 (rule, field) 排序去重拼接。"""
    if not issues:
        return "validate:unknown"
    keys = sorted({f"{i.rule}:{i.field}" for i in issues})
    return "validate:" + "|".join(keys[:8])


def update_streak(last_fp: str, streak: int, new_fp: str) -> tuple[str, int]:
    """仅当新指纹与上次完全一致时递增连续计数，否则重置为 1。"""
    if new_fp and new_fp == last_fp:
        return new_fp, streak + 1
    return new_fp, 1
