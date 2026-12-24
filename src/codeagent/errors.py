"""沙盒执行报错增强（附带出错源码行、可用列名与近似名建议，加速自愈）。"""
from __future__ import annotations

import difflib
import re
from typing import Any

from .backend import BackendCapabilities, ExecOutcome

_UNDEF_VAR_RE = re.compile(r"NameError:\s*name\s+['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]")
_KEY_ERR_RE = re.compile(r"KeyError:\s*['\"]([^'\"]+)['\"]")
_NS_ATTR_RE = re.compile(
    r"AttributeError:\s*module\s+['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s+has\s+no\s+attribute\s+['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"
)


def _source_line(code: str, lineno: int | None) -> str:
    if not lineno or lineno < 1:
        return ""
    lines = (code or "").splitlines()
    if lineno > len(lines):
        return ""
    return lines[lineno - 1].strip()[:200]


def enrich_exec_error(
    outcome: ExecOutcome,
    *,
    code: str,
    capabilities: BackendCapabilities,
    input_columns: dict[str, list[str]],
) -> dict[str, Any]:
    """将 ExecOutcome 错误包装为给 generate 节点回灌的结构化修复提示。"""
    payload: dict[str, Any] = {
        "ok": False,
        "stage": "execute",
        "error_type": outcome.error_type or "runtime",
        "error": outcome.error_message,
    }
    if outcome.error_lineno:
        payload["lineno"] = outcome.error_lineno
        src_ln = _source_line(code, outcome.error_lineno)
        if src_ln:
            payload["source_line"] = src_ln

    msg = outcome.error_message or ""
    suggestions: list[str] = []

    m_var = _UNDEF_VAR_RE.search(msg)
    if m_var:
        bad_name = m_var.group(1)
        pool = list(capabilities.functions) + list(input_columns.keys()) + ["datasets", "result"]
        suggestions = difflib.get_close_matches(bad_name, pool, n=4, cutoff=0.5)

    m_key = _KEY_ERR_RE.search(msg)
    if m_key:
        bad_key = m_key.group(1)
        all_cols: list[str] = []
        col_to_ds: dict[str, list[str]] = {}
        for ds, cols in input_columns.items():
            for c in cols:
                col_to_ds.setdefault(c, []).append(ds)
                if c not in all_cols:
                    all_cols.append(c)
        close_cols = difflib.get_close_matches(bad_key, all_cols, n=4, cutoff=0.45)
        suggestions = [f"{c} ({','.join(col_to_ds[c])})" for c in close_cols]

    m_ns = _NS_ATTR_RE.search(msg)
    if m_ns and not suggestions:
        ns_name, bad_attr = m_ns.group(1), m_ns.group(2)
        ns_members = list(capabilities.namespaces.get(ns_name, ()))
        if ns_members:
            suggestions = [
                f"{ns_name}.{c}"
                for c in difflib.get_close_matches(bad_attr, ns_members, n=4, cutoff=0.45)
            ]

    if suggestions:
        payload["suggestions"] = suggestions

    if outcome.error_type in ("runtime", "") and input_columns:
        payload["available_columns"] = {
            ds: cols[:30] for ds, cols in input_columns.items()
        }

    if outcome.stdout:
        payload["debug_stdout_tail"] = outcome.stdout[-5:]

    return payload
