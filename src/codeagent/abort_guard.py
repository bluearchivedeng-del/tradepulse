"""abort_task 0-Token 反作弊校验（允许真正缺数据时优雅退出，阻断偷懒假报缺失）。"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from .profile import sanitize_untrusted_text

_NORM_COL_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")
_BRACKET_FIELD_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\[\s*['\"]([^'\"]+)['\"]\s*\]$")


@dataclass(frozen=True)
class AbortCheckResult:
    """abort_task 校验结论。"""

    accepted: bool
    reason: str
    normalized_missing: list[str] = field(default_factory=list)
    conflicting_columns: dict[str, list[str]] = field(default_factory=dict)


def _norm_col(name: str) -> str:
    return _NORM_COL_RE.sub("", name.strip().lower())


def _extract_candidate_col_names(raw_field: str, dataset_names: set[str]) -> list[str]:
    """提取模型声称缺失字段对应的候选列名（兼容 E1.revenue / E1['revenue'] / revenue）。"""
    s = raw_field.strip()
    cands = [s]
    m = _BRACKET_FIELD_RE.match(s)
    if m and m.group(1) in dataset_names:
        cands.append(m.group(2))
    elif "." in s:
        prefix, rest = s.split(".", 1)
        if prefix.strip() in dataset_names and rest.strip():
            cands.append(rest.strip())
    return cands


def check_abort_request(
    reason: Any,
    missing_fields: Any,
    input_columns: dict[str, list[str]],
) -> AbortCheckResult:
    """校验模型发出的 abort_task 请求是否可信。

    规则：
    1. reason 与 missing_fields 均须非空；
    2. 声称缺失的任意字段不得已存在于输入数据集列名中（忽略大小写与下划线/标点差异）；
    3. 若存在冲突，驳回并明确告知模型对应列在哪个数据集中可用。
    """
    clean_reason = sanitize_untrusted_text(reason, max_chars=300).strip()
    if isinstance(missing_fields, str):
        raw_list = [x.strip() for x in re.split(r"[,，;；\n]+", missing_fields) if x.strip()]
    elif isinstance(missing_fields, (list, tuple)):
        raw_list = [str(x).strip() for x in missing_fields if str(x or "").strip()]
    else:
        raw_list = []

    clean_missing: list[str] = []
    seen_m: set[str] = set()
    for item in raw_list:
        s = sanitize_untrusted_text(item, max_chars=120).strip()
        if s and s not in seen_m:
            seen_m.add(s)
            clean_missing.append(s)

    if not clean_missing:
        return AbortCheckResult(
            accepted=False,
            reason="调用 abort_task 必须提供非空的 missing_fields 列表，明确说明缺少哪些字段或时间段",
        )
    if not clean_reason:
        return AbortCheckResult(
            accepted=False,
            reason="调用 abort_task 必须提供非空的 reason 说明无法计算的具体原因",
        )

    # 构建 归一化列名 -> ["dataset.col", ...] 索引
    norm_to_existing: dict[str, list[str]] = {}
    dataset_names = set(input_columns.keys())
    for ds_name, cols in input_columns.items():
        for col in cols:
            nk = _norm_col(col)
            if not nk:
                continue
            norm_to_existing.setdefault(nk, []).append(f"{ds_name}.{col}")

    conflicts: dict[str, list[str]] = {}
    for mf in clean_missing:
        matched: list[str] = []
        for cand in _extract_candidate_col_names(mf, dataset_names):
            nk = _norm_col(cand)
            if nk and nk in norm_to_existing:
                for hit in norm_to_existing[nk]:
                    if hit not in matched:
                        matched.append(hit)
        if matched:
            conflicts[mf] = matched

    if conflicts:
        detail = "；".join(f"{k} 已存在于 {', '.join(v)}" for k, v in conflicts.items())
        return AbortCheckResult(
            accepted=False,
            reason=f"驳回 abort_task：声称缺失的字段实际已存在（{detail}）。请使用现有列调用 exec_python 完成计算。",
            normalized_missing=clean_missing,
            conflicting_columns=conflicts,
        )

    return AbortCheckResult(
        accepted=True,
        reason=clean_reason,
        normalized_missing=clean_missing,
    )
