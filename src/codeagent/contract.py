"""CodeAgent 对外数据契约（输入任务、输出结果、预算与依赖注入）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal

from ..llm.provider import new_usage

if TYPE_CHECKING:
    from .backend import SandboxBackend

CodeMode = Literal["compute", "transform", "verify"]
SUPPORTED_MODES: frozenset[str] = frozenset({"compute", "transform"})

CodeStatus = Literal[
    "ok",
    "missing_data",
    "validation_failed",
    "execution_failed",
    "budget_exceeded",
    "llm_error",
    "invalid_input",
]

FieldType = Literal["number", "integer", "string", "boolean", "list", "object"]
_FIELD_TYPE_ALIASES: dict[str, FieldType] = {
    "number": "number",
    "float": "number",
    "double": "number",
    "numeric": "number",
    "integer": "integer",
    "int": "integer",
    "string": "string",
    "str": "string",
    "text": "string",
    "boolean": "boolean",
    "bool": "boolean",
    "list": "list",
    "array": "list",
    "object": "object",
    "dict": "object",
    "map": "object",
}
_FIELD_SPEC_META_KEYS: frozenset[str] = frozenset(
    {"name", "type", "unit", "description", "required", "min", "max"}
)

MAX_TRANSFORM_ROWS = 200


@dataclass(frozen=True)
class DatasetRef:
    """调用方注入沙盒的单份只读数据集。"""

    rows: list[dict[str, Any]]
    provenance: str = ""


@dataclass(frozen=True)
class FieldSpec:
    """输出字段的确定性校验规格。"""

    name: str
    type: FieldType = "number"
    unit: str = ""
    description: str = ""
    required: bool = True
    min: float | None = None
    max: float | None = None

    @classmethod
    def from_raw(cls, raw: Any) -> FieldSpec:
        if isinstance(raw, cls):
            return raw
        if not isinstance(raw, dict):
            raise ValueError(f"字段规格必须为字典，实得 {type(raw).__name__}")
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ValueError("字段规格缺少非空 name")
        raw_ftype = str(raw.get("type") or "number").strip().lower()
        ftype = _FIELD_TYPE_ALIASES.get(raw_ftype)
        if ftype is None:
            raise ValueError(f"不支持的字段类型: {raw_ftype!r}")
        min_v = raw.get("min")
        max_v = raw.get("max")
        return cls(
            name=name,
            type=ftype,
            unit=str(raw.get("unit") or "").strip(),
            description=str(raw.get("description") or "").strip(),
            required=bool(raw.get("required", True)),
            min=float(min_v) if min_v is not None else None,
            max=float(max_v) if max_v is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "type": self.type,
            "required": self.required,
        }
        if self.unit:
            out["unit"] = self.unit
        if self.description:
            out["description"] = self.description
        if self.min is not None:
            out["min"] = self.min
        if self.max is not None:
            out["max"] = self.max
        return out


@dataclass(frozen=True)
class OutputSpec:
    """期望输出的确定性契约（validate 节点据此 0-Token 校验）。"""

    fields: tuple[FieldSpec, ...] = ()
    allow_extra: bool = True
    max_rows: int = MAX_TRANSFORM_ROWS

    @classmethod
    def _field_from_mapping_entry(cls, fname: str, fval: Any) -> FieldSpec:
        """将简写映射条目转为 FieldSpec：区分字段规格字典与嵌套对象示例字典。"""
        if isinstance(fval, FieldSpec):
            return fval
        if isinstance(fval, str):
            return FieldSpec.from_raw({"name": fname, "type": fval})
        if isinstance(fval, (list, tuple)):
            return FieldSpec.from_raw({"name": fname, "type": "list"})
        if isinstance(fval, dict):
            # 若不含 "type" 且键集合不像规格元数据（如 {"bdi_lag1": "number", ...} 或 {}），判定为 object 类型
            has_type = "type" in fval
            looks_like_meta = bool(fval) and set(fval.keys()).issubset(_FIELD_SPEC_META_KEYS)
            if not has_type and not looks_like_meta:
                return FieldSpec.from_raw({"name": fname, "type": "object"})
            merged = dict(fval)
            merged.setdefault("name", fname)
            return FieldSpec.from_raw(merged)
        return FieldSpec.from_raw({"name": fname, "type": "number"})

    @classmethod
    def _field_from_list_item(cls, item: Any) -> FieldSpec:
        if isinstance(item, FieldSpec):
            return item
        if isinstance(item, str) and item.strip():
            return FieldSpec.from_raw({"name": item.strip(), "type": "number"})
        if isinstance(item, dict) and "name" not in item and len(item) == 1:
            k, v = next(iter(item.items()))
            return cls._field_from_mapping_entry(str(k), v)
        return FieldSpec.from_raw(item)

    @classmethod
    def from_raw(cls, raw: Any) -> OutputSpec:
        if raw is None:
            return cls()
        if isinstance(raw, cls):
            return raw
        if isinstance(raw, (list, tuple)):
            return cls(fields=tuple(cls._field_from_list_item(x) for x in raw))
        if isinstance(raw, dict):
            raw_fields = raw.get("fields")
            fields: list[FieldSpec] = []
            if isinstance(raw_fields, (list, tuple)):
                fields = [cls._field_from_list_item(x) for x in raw_fields]
            elif isinstance(raw_fields, dict):
                # 兼容简写 {"mom_pct": "number"} 或 {"weights": {"bdi_lag1": "number"}}
                for fname, fval in raw_fields.items():
                    fields.append(cls._field_from_mapping_entry(str(fname), fval))
            elif raw_fields is None:
                # 兼容直接传入字段映射 {"mom_pct": {"type": "number"}, "ridge": [{"lambda": "number"}]}
                reserved = {"allow_extra", "max_rows", "fields"}
                for k, v in raw.items():
                    if k in reserved:
                        continue
                    fields.append(cls._field_from_mapping_entry(str(k), v))
            max_rows = int(raw.get("max_rows", MAX_TRANSFORM_ROWS))
            max_rows = max(1, min(max_rows, MAX_TRANSFORM_ROWS))
            return cls(
                fields=tuple(fields),
                allow_extra=bool(raw.get("allow_extra", True)),
                max_rows=max_rows,
            )
        raise ValueError(f"OutputSpec 不支持类型: {type(raw).__name__}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "fields": [f.to_dict() for f in self.fields],
            "allow_extra": self.allow_extra,
            "max_rows": self.max_rows,
        }


@dataclass(frozen=True)
class CodeBudget:
    """CodeAgent 私有执行预算与墙钟联动阈值。"""

    max_attempts: int = 5
    max_same_error_streak: int = 3
    exec_timeout_s: float = 25.0
    llm_timeout_s: float = 60.0
    max_total_tokens: int = 20_000
    wall_timeout_s: float = 150.0
    min_llm_remaining_s: float = 10.0
    min_exec_remaining_s: float = 1.0
    recursion_limit: int = 40


@dataclass
class CodeTask:
    """CodeAgent 唯一输入契约（与任意调用方 State 完全解耦）。"""

    goal: str
    mode: CodeMode = "compute"
    inputs: dict[str, DatasetRef] = field(default_factory=dict)
    expected: OutputSpec = field(default_factory=OutputSpec)
    notes: str = ""
    seed_code: str | None = None
    output_name: str = ""
    budget: CodeBudget | None = None
    task_id: str = ""


@dataclass
class CodeResult:
    """CodeAgent 唯一输出契约（绝不携带失败脚本、报错堆栈或模型思考）。"""

    status: CodeStatus
    result: dict[str, Any] | None = None
    output_rows: list[dict[str, Any]] | None = None
    final_code: str = ""
    method_note: str = ""
    missing_fields: list[str] = field(default_factory=list)
    failure_reason: str = ""
    attempts: int = 0
    elapsed_s: float = 0.0
    usage: dict[str, int] = field(default_factory=new_usage)
    trace_path: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass
class CodeAgentDeps:
    """CodeAgent 运行时依赖注入（LLM、沙盒后端、事件回调、私有 trace 目录与时钟）。"""

    llm_fn: Callable[..., dict[str, Any]]
    backend: SandboxBackend | None = None
    on_event: Callable[[dict[str, Any]], None] | None = None
    trace_dir: Path | None = None
    clock: Callable[[], float] | None = None
    write_trace: bool = True
