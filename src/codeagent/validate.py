"""确定性输出契约校验（0-Token，仅消费严格结果通道 ExecOutcome.result）。"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from .contract import CodeTask, FieldSpec


@dataclass(frozen=True)
class ValidationIssue:
    """单条确定性校验失败记录（rule + field 用于细粒度错误指纹）。"""

    rule: str
    field: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"rule": self.rule, "field": self.field, "message": self.message}


@dataclass
class ValidationOutcome:
    """validate 节点的确定性输出。"""

    ok: bool
    issues: list[ValidationIssue] = field(default_factory=list)
    output_rows: list[dict[str, Any]] | None = None


def _check_finite_recursive(val: Any, path: str, issues: list[ValidationIssue], *, depth: int = 0) -> None:
    if depth > 12 or len(issues) >= 20:
        return
    if isinstance(val, float) and not math.isfinite(val):
        issues.append(
            ValidationIssue(
                rule="finite",
                field=path,
                message=f"字段 `{path}` 包含非有限浮点值 ({val!r})，必须为有限数值或 None",
            )
        )
        return
    if isinstance(val, dict):
        for k, v in val.items():
            sub = f"{path}.{k}" if path else str(k)
            _check_finite_recursive(v, sub, issues, depth=depth + 1)
    elif isinstance(val, list):
        for idx, v in enumerate(val[:200]):
            _check_finite_recursive(v, f"{path}[{idx}]", issues, depth=depth + 1)


def _check_field_spec(val: Any, spec: FieldSpec, issues: list[ValidationIssue]) -> None:
    if spec.type == "number":
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            issues.append(
                ValidationIssue(
                    rule="type",
                    field=spec.name,
                    message=f"字段 `{spec.name}` 期望 number，实得 {type(val).__name__}",
                )
            )
            return
        fv = float(val)
        if not math.isfinite(fv):
            issues.append(
                ValidationIssue(
                    rule="finite",
                    field=spec.name,
                    message=f"字段 `{spec.name}` 必须为有限数值，实得 {val!r}",
                )
            )
            return
        if spec.min is not None and fv < spec.min:
            issues.append(
                ValidationIssue(
                    rule="range_min",
                    field=spec.name,
                    message=f"字段 `{spec.name}`={fv} 小于下限 {spec.min}",
                )
            )
        if spec.max is not None and fv > spec.max:
            issues.append(
                ValidationIssue(
                    rule="range_max",
                    field=spec.name,
                    message=f"字段 `{spec.name}`={fv} 大于上限 {spec.max}",
                )
            )
    elif spec.type == "integer":
        if isinstance(val, bool) or not isinstance(val, int):
            issues.append(
                ValidationIssue(
                    rule="type",
                    field=spec.name,
                    message=f"字段 `{spec.name}` 期望 integer，实得 {type(val).__name__}",
                )
            )
            return
        if spec.min is not None and val < spec.min:
            issues.append(
                ValidationIssue(
                    rule="range_min",
                    field=spec.name,
                    message=f"字段 `{spec.name}`={val} 小于下限 {spec.min}",
                )
            )
        if spec.max is not None and val > spec.max:
            issues.append(
                ValidationIssue(
                    rule="range_max",
                    field=spec.name,
                    message=f"字段 `{spec.name}`={val} 大于上限 {spec.max}",
                )
            )
    elif spec.type == "string":
        if not isinstance(val, str):
            issues.append(
                ValidationIssue(
                    rule="type",
                    field=spec.name,
                    message=f"字段 `{spec.name}` 期望 string，实得 {type(val).__name__}",
                )
            )
    elif spec.type == "boolean":
        if not isinstance(val, bool):
            issues.append(
                ValidationIssue(
                    rule="type",
                    field=spec.name,
                    message=f"字段 `{spec.name}` 期望 boolean，实得 {type(val).__name__}",
                )
            )
    elif spec.type == "list":
        if not isinstance(val, list):
            issues.append(
                ValidationIssue(
                    rule="type",
                    field=spec.name,
                    message=f"字段 `{spec.name}` 期望 list，实得 {type(val).__name__}",
                )
            )
    elif spec.type == "object":
        if not isinstance(val, dict):
            issues.append(
                ValidationIssue(
                    rule="type",
                    field=spec.name,
                    message=f"字段 `{spec.name}` 期望 object(dict)，实得 {type(val).__name__}",
                )
            )


def validate_output(raw_result: Any, task: CodeTask) -> ValidationOutcome:
    """按 CodeTask.mode 与 OutputSpec 对 ExecOutcome.result 做严格 0-Token 校验。"""
    issues: list[ValidationIssue] = []

    if not isinstance(raw_result, dict):
        issues.append(
            ValidationIssue(
                rule="result_type",
                field="$root",
                message=f"result 必须为 dict，实得 {type(raw_result).__name__}",
            )
        )
        return ValidationOutcome(ok=False, issues=issues)

    if not raw_result:
        issues.append(
            ValidationIssue(
                rule="result_empty",
                field="$root",
                message="result 不能为空字典，请返回至少一个计算字段",
            )
        )
        return ValidationOutcome(ok=False, issues=issues)

    output_rows: list[dict[str, Any]] | None = None
    if task.mode == "transform":
        rows = raw_result.get("rows")
        if not isinstance(rows, list):
            issues.append(
                ValidationIssue(
                    rule="transform_rows_type",
                    field="rows",
                    message="transform 模式要求 result['rows'] 为字典列表",
                )
            )
        elif len(rows) == 0:
            issues.append(
                ValidationIssue(
                    rule="transform_rows_empty",
                    field="rows",
                    message="transform 模式的 result['rows'] 不能为空列表",
                )
            )
        elif len(rows) > task.expected.max_rows:
            issues.append(
                ValidationIssue(
                    rule="transform_rows_limit",
                    field="rows",
                    message=(
                        f"transform 输出行数 ({len(rows)}) 超出上限 ({task.expected.max_rows})，"
                        "请聚合或筛选后再输出"
                    ),
                )
            )
        else:
            bad_row = False
            for idx, r in enumerate(rows):
                if not isinstance(r, dict) or not all(isinstance(k, str) for k in r.keys()):
                    issues.append(
                        ValidationIssue(
                            rule="transform_row_schema",
                            field="rows",
                            message=f"result['rows'][{idx}] 必须为键全为字符串的字典",
                        )
                    )
                    bad_row = True
                    break
            if not bad_row:
                output_rows = rows

    spec_names: set[str] = set()
    for fspec in task.expected.fields:
        spec_names.add(fspec.name)
        if fspec.name not in raw_result or raw_result[fspec.name] is None:
            if fspec.required:
                issues.append(
                    ValidationIssue(
                        rule="missing",
                        field=fspec.name,
                        message=f"缺少必填输出字段 `{fspec.name}`（或值为 None）",
                    )
                )
            continue
        _check_field_spec(raw_result[fspec.name], fspec, issues)

    if not task.expected.allow_extra and spec_names:
        allowed = set(spec_names)
        if task.mode == "transform":
            allowed.add("rows")
        for k in sorted(raw_result.keys()):
            if k not in allowed:
                issues.append(
                    ValidationIssue(
                        rule="extra_field",
                        field=str(k),
                        message=f"不允许的额外输出字段 `{k}`",
                    )
                )

    # 全树有限数值复检（避免列表或嵌套字段中混入 NaN/Inf）
    finite_issues: list[ValidationIssue] = []
    _check_finite_recursive(raw_result, "", finite_issues)
    existing_pairs = {(i.rule, i.field) for i in issues}
    for fi in finite_issues:
        if (fi.rule, fi.field) not in existing_pairs:
            issues.append(fi)

    if issues:
        return ValidationOutcome(ok=False, issues=issues, output_rows=None)
    return ValidationOutcome(ok=True, issues=[], output_rows=output_rows)
