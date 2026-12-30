"""沙盒后端强类型 Protocol、能力清单与默认断网容器后端解析。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class BackendCapabilities:
    """沙盒后端能力清单，用于动态渲染系统提示词、工具描述与报错近似名推荐。"""

    name: str
    allows_import: bool
    functions: tuple[str, ...]
    namespaces: dict[str, tuple[str, ...]] = field(default_factory=dict)
    signatures: dict[str, str] = field(default_factory=dict)
    syntax_notes: tuple[str, ...] = ()
    result_channel: str = (
        "必须将最终结果字典赋给变量 result（例如 `result = {...}`）；"
        "print 输出仅作为调试日志，绝不会被当作最终结果。"
    )
    limits: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExecOutcome:
    """沙盒单次执行的结构化返回（将结果通道与调试 stdout 严格分离）。"""

    ok: bool
    result: Any = None
    stdout: list[str] = field(default_factory=list)
    error_type: str = ""
    error_message: str = ""
    error_lineno: int | None = None
    elapsed_s: float = 0.0
    backend: str = ""


@runtime_checkable
class SandboxBackend(Protocol):
    """独立计算沙盒后端协议（默认唯一实现为断网科学计算容器 DockerSandboxBackend）。"""

    name: str

    def capabilities(self) -> BackendCapabilities: ...

    def execute(
        self,
        code: str,
        inputs: dict[str, list[dict[str, Any]]],
        *,
        timeout_s: float,
    ) -> ExecOutcome: ...


# code-sandbox 预置的标准库命名空间与贸易统计算子签名（与 sandbox_server._WORKER_SCRIPT 保持同步）
SANDBOX_NAMESPACES: dict[str, tuple[str, ...]] = {
    "math": (
        "pi",
        "e",
        "sqrt",
        "log",
        "log10",
        "exp",
        "floor",
        "ceil",
        "fabs",
        "isnan",
        "isfinite",
    ),
    "statistics": (
        "mean",
        "fmean",
        "median",
        "stdev",
        "pstdev",
        "variance",
        "pvariance",
        "quantiles",
        "correlation",
        "linear_regression",
    ),
}

SANDBOX_FUNCTION_SIGNATURES: dict[str, str] = {
    "pct_change": "pct_change(curr, prev) -> float | None  # 返回百分数 (curr-prev)/prev*100",
    "ratio": "ratio(num, den) -> float | None",
    "cagr": "cagr(start, end, periods) -> float | None  # 返回年化百分数",
    "to_num": "to_num(val, default=0.0) -> float",
    "percentile_rank": "percentile_rank(values, target) -> float | None  # 返回 0~100 百分位（<=target 占比）",
    "quantile": "quantile(values, q) -> float | None  # q 须在 [0.0, 1.0]",
    "zscore": "zscore(values, target=None) -> float | None  # 返回单个 float（默认取序列末值，切勿下标索引 [-1]）",
    "corr": "corr(xs, ys) -> float | None  # Pearson 相关系数（自动跳过任一为 None 的配对）",
    "ols_slope": "ols_slope(xs, ys) -> {'slope': float, 'intercept': float} | None  # 返回字典，取斜率须用 ['slope']",
    "mean": "mean(xs) -> float  # 自动忽略 None",
    "median": "median(xs) -> float",
    "stdev": "stdev(xs) -> float  # 样本标准差",
    "pstdev": "pstdev(xs) -> float  # 总体标准差",
    "quantiles": "quantiles(xs, n=4) -> list[float]  # 2<=n<=100",
}


def resolve_default_backend() -> SandboxBackend:
    """返回唯一的隔离代码沙箱后端 DockerSandboxBackend（未配置凭证或容器不可达时严格 fail-closed）。"""
    from .. import config
    from .docker_backend import DockerSandboxBackend

    return DockerSandboxBackend(
        base_url=config.code_sandbox_url(),
        token=config.code_sandbox_token(),
    )
