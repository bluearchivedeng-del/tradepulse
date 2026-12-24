"""沙盒后端强类型 Protocol、能力清单与路线 A（AST 子进程）适配器。"""
from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from ..research import safe_calc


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
    """独立计算沙盒后端协议（5.4 切容器后端只需新增实现，StateGraph 零改动）。"""

    name: str

    def capabilities(self) -> BackendCapabilities: ...

    def execute(
        self,
        code: str,
        inputs: dict[str, list[dict[str, Any]]],
        *,
        timeout_s: float,
    ) -> ExecOutcome: ...


# 显式维护路线 A（AST 白名单沙盒）的能力声明，由单元测试与 safe_calc.sandbox_global_names() 强校验防漂移
_AST_NAMESPACES: dict[str, tuple[str, ...]] = {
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

_AST_GLOBAL_NAMES: tuple[str, ...] = (
    "abs",
    "all",
    "any",
    "bool",
    "cagr",
    "ceil",
    "corr",
    "correlation",
    "dict",
    "enumerate",
    "exp",
    "float",
    "floor",
    "int",
    "len",
    "list",
    "log",
    "log10",
    "math",
    "max",
    "mean",
    "median",
    "min",
    "ols_slope",
    "pct_change",
    "percentile_rank",
    "print",
    "pstdev",
    "quantile",
    "quantiles",
    "range",
    "ratio",
    "reversed",
    "round",
    "set",
    "sorted",
    "sqrt",
    "statistics",
    "stdev",
    "str",
    "sum",
    "to_num",
    "tuple",
    "variance",
    "zip",
    "zscore",
)

# 关键统计与贸易算子的精确签名与返回值说明（防止模型按 scipy/numpy 习惯误写下标或 round(dict)）
_AST_FUNCTION_SIGNATURES: dict[str, str] = {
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

_AST_SYNTAX_NOTES: tuple[str, ...] = (
    "集合交并差请用 `s1.intersection(s2)` / `s1.union(s2)` / `s1.difference(s2)` 或列表推导 `[k for k in a if k in b]`，禁止位运算符 `&` / `|` / `^`。",
    "禁止 `import` / `class` / `try-except` / `with` / `%` 旧式字符串格式化；请用 f-string 与条件判断防御空值或除零。",
    "输入数据统一通过 `datasets['数据集名']` 读取（切勿写 `inputs['...']`）；若数据集名形如 E1/E2 也可直接用 `E1`。",
)


class AstSubprocessBackend:
    """路线 A 适配器：复用 safe_calc 双层沙盒并强制开启 strict_result 唯一结果通道。"""

    name = "subprocess_ast"

    def __init__(self, *, inner_backend: Any = None) -> None:
        self._inner = inner_backend

    def capabilities(self) -> BackendCapabilities:
        from ..research import safe_calc

        return BackendCapabilities(
            name=self.name,
            allows_import=False,
            functions=_AST_GLOBAL_NAMES,
            namespaces=dict(_AST_NAMESPACES),
            signatures=dict(_AST_FUNCTION_SIGNATURES),
            syntax_notes=_AST_SYNTAX_NOTES,
            result_channel=(
                "必须将最终结果字典赋给变量 `result`（例如 `result = {'mom_pct': 1.23}`）；"
                "`print(...)` 仅用于调试日志，绝不会作为结果返回。禁止使用 `import`。"
            ),
            limits={
                "max_code_chars": safe_calc.MAX_CODE_CHARS,
                "max_ast_nodes": safe_calc.MAX_AST_NODES,
                "max_steps": safe_calc.MAX_STEPS,
                "max_collection_len": safe_calc.MAX_COLLECTION_LEN,
                "max_result_json_chars": safe_calc.MAX_RESULT_JSON_CHARS,
                "default_timeout_s": safe_calc.DEFAULT_TIMEOUT_S,
            },
        )

    def execute(
        self,
        code: str,
        inputs: dict[str, list[dict[str, Any]]],
        *,
        timeout_s: float,
    ) -> ExecOutcome:
        from ..research import safe_calc

        t0 = time.monotonic()
        try:
            raw = safe_calc.run_python_calc(
                code,
                datasets=inputs,
                timeout_s=timeout_s,
                backend=self._inner,
                strict_result=True,
            )
        except Exception as e:  # noqa: BLE001
            return ExecOutcome(
                ok=False,
                result=None,
                stdout=[],
                error_type="backend",
                error_message=f"沙盒后端调用异常: {type(e).__name__}: {e}"[:400],
                error_lineno=None,
                elapsed_s=round(time.monotonic() - t0, 3),
                backend=self.name,
            )
        elapsed = round(time.monotonic() - t0, 3)
        backend_name = str(raw.get("backend") or self.name)
        stdout = list(raw.get("stdout") or []) if isinstance(raw.get("stdout"), list) else []
        if raw.get("ok"):
            return ExecOutcome(
                ok=True,
                result=raw.get("result"),
                stdout=stdout,
                error_type="",
                error_message="",
                error_lineno=None,
                elapsed_s=elapsed,
                backend=backend_name,
            )
        raw_lineno = raw.get("error_lineno")
        lineno = int(raw_lineno) if isinstance(raw_lineno, int) and raw_lineno > 0 else None
        return ExecOutcome(
            ok=False,
            result=None,
            stdout=stdout,
            error_type=str(raw.get("error_type") or "runtime"),
            error_message=str(raw.get("error") or "沙盒执行失败"),
            error_lineno=lineno,
            elapsed_s=elapsed,
            backend=backend_name,
        )


DEFAULT_BACKEND = AstSubprocessBackend()


def resolve_default_backend() -> SandboxBackend:
    """按环境变量 TPA_CALC_BACKEND 解析默认计算沙盒后端（默认 ast；显式设为 docker 时绝不静默降级）。"""
    from .. import config

    if config.calc_backend_mode() == "docker":
        from .docker_backend import DockerSandboxBackend

        return DockerSandboxBackend(
            base_url=config.code_sandbox_url(),
            token=config.code_sandbox_token(),
        )
    return DEFAULT_BACKEND
