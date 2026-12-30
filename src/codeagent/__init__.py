"""独立隔离的 CodeAgent 子图模块（私有 State、确定性校验、零状态泄漏）。"""
from .contract import (
    MAX_TRANSFORM_ROWS,
    SUPPORTED_MODES,
    CodeAgentDeps,
    CodeBudget,
    CodeMode,
    CodeResult,
    CodeStatus,
    CodeTask,
    DatasetRef,
    FieldSpec,
    FieldType,
    OutputSpec,
)
from .backend import (
    SANDBOX_FUNCTION_SIGNATURES,
    SANDBOX_NAMESPACES,
    BackendCapabilities,
    ExecOutcome,
    SandboxBackend,
    resolve_default_backend,
)
from .docker_backend import DockerSandboxBackend
from .graph import run_code_task
from .llm import make_default_llm_fn
from .tool import ToolCallOutcome, calc_tool_schema, handle_calc_tool_call

__all__ = [
    "BackendCapabilities",
    "CodeAgentDeps",
    "CodeBudget",
    "CodeMode",
    "CodeResult",
    "CodeStatus",
    "CodeTask",
    "DatasetRef",
    "DockerSandboxBackend",
    "ExecOutcome",
    "FieldSpec",
    "FieldType",
    "MAX_TRANSFORM_ROWS",
    "OutputSpec",
    "SANDBOX_FUNCTION_SIGNATURES",
    "SANDBOX_NAMESPACES",
    "SUPPORTED_MODES",
    "SandboxBackend",
    "ToolCallOutcome",
    "calc_tool_schema",
    "handle_calc_tool_call",
    "make_default_llm_fn",
    "resolve_default_backend",
    "run_code_task",
]
