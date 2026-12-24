"""CodeAgent 风格双层沙盒临时 Python 计算引擎（纯标准库，无 exec/eval，零密钥子进程隔离）。

架构设计（两层纵深防御 + 可插拔后端接口）：
  1. 第 1 层（语言级无逃逸）：彻底禁用 Python 原生 `exec()` / `eval()` / `compile()`，
     通过显式白名单纯 AST 步进解释器执行临时数值统计脚本；
     - 拒绝一切 `import`、文件/网络 I/O、类定义、含装饰器函数与全部 `_`/`__*__` 私有/双下划线属性访问；
     - 硬性封顶代码长度、AST 节点数、执行步数、递归深度、容器大小与幂运算上界（防 DoS 与内存炸弹）。
  2. 第 2 层（OS 进程级硬隔离）：默认后端 `SubprocessAstCalcBackend` 将纯 AST 解释器放入短命
     `python3 -I` 隔离子进程执行，强制 `env={}`（物理剥离全部 API Key / Token）、`cwd=/tmp`、
     `resource.setrlimit`（CPU/内存/零文件写入上限）与墙钟超时强杀。
  3. 零手工抄数注入：支持将本会话已查出的 `query_db` 结构化行以只读字典 `datasets["E#"]`
     （及便捷别名 `E1`/`E2`...）直接注入沙盒，杜绝大模型手抄数字出错。
  4. 可插拔 `CalcBackend` 协议：未来如需切换至独立断网 Docker 容器 `code-sandbox`，只需替换后端实现，
     上层 `graph.py` 与调用方零改动。
"""
from __future__ import annotations

import ast
import copy
import inspect
import json
import math
import operator
from pathlib import Path
import re
import resource
import statistics
import subprocess
import sys
from typing import Any, Callable, Protocol

MAX_CODE_CHARS = 8_000
MAX_AST_NODES = 3_000
MAX_STEPS = 250_000
MAX_DEPTH = 32
MAX_COLLECTION_LEN = 10_000
MAX_STR_LEN = 10_000
MAX_STDOUT_LINES = 50
MAX_STDOUT_CHARS = 4_000
MAX_RESULT_JSON_CHARS = 12_000
MAX_PAYLOAD_BYTES = 2_000_000
MAX_POW_EXPONENT = 1_000
MAX_POW_LOG10 = 300.0
DEFAULT_TIMEOUT_S = 3.0
DEFAULT_CPU_LIMIT_S = 2
DEFAULT_MEM_LIMIT_MB = 256

_EID_KEY_RE = re.compile(r"^E[1-9]\d*$")
_SAFE_FORMAT_SPEC_RE = re.compile(r"^[<>^=]?[+\- ]?#?0?(?:\d{1,2})?[_,]?(?:\.\d{1,2})?[bcdeEfFgGnopsxX%]?$")


class SandboxError(Exception):
    """沙盒执行基础异常。"""

    error_type = "runtime"
    lineno: int | None = None


class SandboxSecurityError(SandboxError):
    """触发安全白名单拦截（如 import、双下划线访问、越权节点）。"""

    error_type = "security"


class SandboxLimitError(SandboxError):
    """触发资源与防 DoS 上限（步数、容器尺寸、幂爆炸、深度等）。"""

    error_type = "limit"


class SandboxSyntaxError(SandboxError):
    """脚本语法错误。"""

    error_type = "syntax"


class _BreakSignal(Exception):
    pass


class _ContinueSignal(Exception):
    pass


class _ReturnSignal(Exception):
    def __init__(self, value: Any) -> None:
        self.value = value


class CalcBackend(Protocol):
    """可插拔沙盒计算后端协议（默认路线 A 子进程 AST；未来可无缝切换路线 B 独立容器）。"""

    name: str

    def execute(
        self,
        code: str,
        datasets: dict[str, list[dict[str, Any]]],
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> dict[str, Any]: ...


# 显式 AST 节点白名单（默认拒绝一切未列出的语法结构，如 Import / ClassDef / With / Try 等）
_ALLOWED_AST_NODES: tuple[type[ast.AST], ...] = (
    ast.Module,
    ast.Assign,
    ast.AugAssign,
    ast.Expr,
    ast.If,
    ast.For,
    ast.FunctionDef,
    ast.Return,
    ast.Break,
    ast.Continue,
    ast.Pass,
    ast.Constant,
    ast.Name,
    ast.List,
    ast.Tuple,
    ast.Set,
    ast.Dict,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Subscript,
    ast.Slice,
    ast.ListComp,
    ast.DictComp,
    ast.SetComp,
    ast.GeneratorExp,
    ast.comprehension,
    ast.Call,
    ast.Attribute,
    ast.Lambda,
    ast.arguments,
    ast.arg,
    ast.keyword,
    ast.JoinedStr,
    ast.FormattedValue,
    ast.Load,
    ast.Store,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.Is,
    ast.IsNot,
)

_CMP_OPS: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}


class _SafeCallable:
    """受白名单托管的可调用包装器（替代基于对象 id() 的集合登记，杜绝循环内集合膨胀与 id 复用风险）。"""

    __slots__ = ("_fn",)

    def __init__(self, fn: Callable[..., Any]) -> None:
        self._fn = fn

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._fn(*args, **kwargs)


class _NamespaceProxy:
    """只读受控命名空间代理（替代真实模块对象，彻底阻断 __loader__/__builtins__ 等模块属性泄漏）。"""

    __slots__ = ("_name", "_members")

    def __init__(self, name: str, members: dict[str, Any]) -> None:
        self._name = name
        self._members = dict(members)

    def resolve(self, attr: str) -> Any:
        if attr.startswith("_") or attr not in self._members:
            raise SandboxSecurityError(f"禁止访问 {self._name}.{attr}")
        return self._members[attr]


class _SafeLambda:
    """受纯 AST 解释器托管的纯表达式 Lambda（无 Python FunctionType / __globals__ / __code__）。"""

    __slots__ = ("_interp", "_params", "_defaults", "_body", "_closure")

    def __init__(
        self,
        interp: _SafeAstInterpreter,
        params: tuple[str, ...],
        defaults: tuple[Any, ...],
        body: ast.expr,
        closure: dict[str, Any],
    ) -> None:
        self._interp = interp
        self._params = params
        self._defaults = defaults
        self._body = body
        self._closure = dict(closure)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self._interp._tick()
        n_params = len(self._params)
        n_defaults = len(self._defaults)
        n_req = n_params - n_defaults
        if len(args) > n_params:
            raise SandboxError(f"lambda 参数过多：最多 {n_params} 个，实得 {len(args)} 个")
        local_env = dict(self._closure)
        assigned: set[str] = set()
        for pname, val in zip(self._params, args):
            local_env[pname] = val
            assigned.add(pname)
        for k, v in kwargs.items():
            if k not in self._params:
                raise SandboxError(f"lambda 未知关键字参数: {k}")
            if k in assigned:
                raise SandboxError(f"lambda 重复传参: {k}")
            local_env[k] = v
            assigned.add(k)
        for idx, pname in enumerate(self._params):
            if pname not in assigned:
                if idx < n_req:
                    raise SandboxError(f"lambda 缺少必选参数: {pname}")
                local_env[pname] = self._defaults[idx - n_req]
        return self._interp._eval_expr(self._body, local_env)


class _SafeFunction:
    """受纯 AST 解释器托管的纯计算辅助函数（无 Python FunctionType / __globals__ / 装饰器，限深度与步数）。"""

    __slots__ = ("_interp", "_name", "_params", "_defaults", "_body", "_closure")

    def __init__(
        self,
        interp: _SafeAstInterpreter,
        name: str,
        params: tuple[str, ...],
        defaults: tuple[Any, ...],
        body: list[ast.stmt],
        closure: dict[str, Any],
    ) -> None:
        self._interp = interp
        self._name = name
        self._params = params
        self._defaults = defaults
        self._body = body
        self._closure = dict(closure)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self._interp._tick()
        self._interp._depth += 1
        if self._interp._depth > MAX_DEPTH:
            self._interp._depth -= 1
            raise SandboxLimitError(f"函数递归/嵌套深度超出安全上限 ({MAX_DEPTH})")
        try:
            n_params = len(self._params)
            n_defaults = len(self._defaults)
            n_req = n_params - n_defaults
            if len(args) > n_params:
                raise SandboxError(f"{self._name}() 参数过多：最多 {n_params} 个，实得 {len(args)} 个")
            local_env = dict(self._closure)
            local_env[self._name] = self
            assigned: set[str] = set()
            for pname, val in zip(self._params, args):
                local_env[pname] = val
                assigned.add(pname)
            for k, v in kwargs.items():
                if k not in self._params:
                    raise SandboxError(f"{self._name}() 未知关键字参数: {k}")
                if k in assigned:
                    raise SandboxError(f"{self._name}() 重复传参: {k}")
                local_env[k] = v
                assigned.add(k)
            for idx, pname in enumerate(self._params):
                if pname not in assigned:
                    if idx < n_req:
                        raise SandboxError(f"{self._name}() 缺少必选参数: {pname}")
                    local_env[pname] = self._defaults[idx - n_req]
            saved_line = self._interp._cur_line
            try:
                self._interp._exec_stmts(self._body, local_env)
            except _ReturnSignal as ret:
                self._interp._cur_line = saved_line
                return ret.value
            self._interp._cur_line = saved_line
            return None
        finally:
            self._interp._depth -= 1


def _to_finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _clean_nums(values: Any) -> list[float]:
    out: list[float] = []
    for item in values:
        f = _to_finite_float(item)
        if f is not None:
            out.append(f)
            if len(out) > MAX_COLLECTION_LEN:
                raise SandboxLimitError(f"数值序列超过上限 ({MAX_COLLECTION_LEN})")
    return out


def _fn_pct_change(curr: Any, prev: Any) -> float | None:
    c = _to_finite_float(curr)
    p = _to_finite_float(prev)
    if c is None or p is None or p == 0.0:
        return None
    return (c - p) / p * 100.0


def _fn_ratio(num: Any, den: Any) -> float | None:
    n = _to_finite_float(num)
    d = _to_finite_float(den)
    if n is None or d is None or d == 0.0:
        return None
    return n / d


def _fn_cagr(start: Any, end: Any, periods: Any) -> float | None:
    s = _to_finite_float(start)
    e = _to_finite_float(end)
    n = _to_finite_float(periods)
    if s is None or e is None or n is None or s <= 0.0 or e <= 0.0 or n <= 0.0:
        return None
    return ((e / s) ** (1.0 / n) - 1.0) * 100.0


def _fn_to_num(val: Any, default: float = 0.0) -> float:
    f = _to_finite_float(val)
    return default if f is None else f


def _fn_percentile_rank(values: Any, target: Any) -> float | None:
    xs = _clean_nums(values)
    t = _to_finite_float(target)
    if not xs or t is None:
        return None
    return sum(1 for v in xs if v <= t) / len(xs) * 100.0


def _fn_quantile(values: Any, q: Any) -> float | None:
    xs = sorted(_clean_nums(values))
    qf = _to_finite_float(q)
    if not xs or qf is None or not (0.0 <= qf <= 1.0):
        return None
    if len(xs) == 1:
        return xs[0]
    pos = qf * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return xs[lo]
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def _fn_zscore(values: Any, target: Any = None) -> float | None:
    xs = _clean_nums(values)
    if len(xs) < 2:
        return None
    t = xs[-1] if target is None else _to_finite_float(target)
    if t is None:
        return None
    mu = statistics.fmean(xs)
    sd = statistics.stdev(xs)
    if sd == 0.0:
        return None
    return (t - mu) / sd


def _fn_corr(xs_raw: Any, ys_raw: Any) -> float | None:
    xs: list[float] = []
    ys: list[float] = []
    for a, b in zip(xs_raw, ys_raw):
        fa = _to_finite_float(a)
        fb = _to_finite_float(b)
        if fa is not None and fb is not None:
            xs.append(fa)
            ys.append(fb)
            if len(xs) > MAX_COLLECTION_LEN:
                raise SandboxLimitError(f"相关性序列超过上限 ({MAX_COLLECTION_LEN})")
    if len(xs) < 2:
        return None
    try:
        return statistics.correlation(xs, ys)
    except statistics.StatisticsError:
        return None


def _fn_ols_slope(xs_raw: Any, ys_raw: Any) -> dict[str, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for a, b in zip(xs_raw, ys_raw):
        fa = _to_finite_float(a)
        fb = _to_finite_float(b)
        if fa is not None and fb is not None:
            xs.append(fa)
            ys.append(fb)
            if len(xs) > MAX_COLLECTION_LEN:
                raise SandboxLimitError(f"回归序列超过上限 ({MAX_COLLECTION_LEN})")
    if len(xs) < 2:
        return None
    try:
        lr = statistics.linear_regression(xs, ys)
        return {"slope": lr.slope, "intercept": lr.intercept}
    except statistics.StatisticsError:
        return None


def _safe_pow(base: Any, exp: Any) -> Any:
    if isinstance(base, bool) or isinstance(exp, bool):
        base = int(base)
        exp = int(exp)
    if not isinstance(base, (int, float)) or not isinstance(exp, (int, float)):
        raise SandboxError("幂运算仅支持数值类型")
    if abs(exp) > MAX_POW_EXPONENT:
        raise SandboxLimitError(f"幂指数超出安全上限 (±{MAX_POW_EXPONENT})")
    if base != 0 and abs(base) > 1 and exp > 0:
        est = float(exp) * math.log10(abs(float(base)))
        if est > MAX_POW_LOG10:
            raise SandboxLimitError("幂运算结果超出数值安全上界")
    return base ** exp


def _safe_binop(op: ast.operator, left: Any, right: Any) -> Any:
    if isinstance(op, ast.Pow):
        return _safe_pow(left, right)
    if isinstance(op, ast.Mult):
        if isinstance(left, (str, list, tuple)) and isinstance(right, int):
            if right > 0 and len(left) * right > MAX_COLLECTION_LEN:
                raise SandboxLimitError(f"序列重复长度超出上限 ({MAX_COLLECTION_LEN})")
        elif isinstance(right, (str, list, tuple)) and isinstance(left, int):
            if left > 0 and len(right) * left > MAX_COLLECTION_LEN:
                raise SandboxLimitError(f"序列重复长度超出上限 ({MAX_COLLECTION_LEN})")
        return left * right
    if isinstance(op, ast.Add):
        if isinstance(left, (str, list, tuple)) and isinstance(right, (str, list, tuple)):
            if len(left) + len(right) > MAX_COLLECTION_LEN:
                raise SandboxLimitError(f"拼接长度超出上限 ({MAX_COLLECTION_LEN})")
        return left + right
    if isinstance(op, ast.Sub):
        return left - right
    if isinstance(op, ast.Div):
        return left / right
    if isinstance(op, ast.FloorDiv):
        return left // right
    if isinstance(op, ast.Mod):
        if isinstance(left, str):
            raise SandboxSecurityError("禁止使用旧式字符串 % 格式化，请使用 f-string")
        return left % right
    raise SandboxSecurityError(f"不支持的二元运算符: {type(op).__name__}")


def _validate_ast_tree(tree: ast.AST) -> None:
    def _sec(msg: str, node: ast.AST) -> SandboxSecurityError:
        err = SandboxSecurityError(msg)
        err.lineno = getattr(node, "lineno", None)
        return err

    def _lim(msg: str, node: ast.AST) -> SandboxLimitError:
        err = SandboxLimitError(msg)
        err.lineno = getattr(node, "lineno", None)
        return err

    count = 0
    for node in ast.walk(tree):
        count += 1
        if count > MAX_AST_NODES:
            raise _lim(f"脚本 AST 节点数超过上限 ({MAX_AST_NODES})", node)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise _sec(
                "沙盒禁止 import（math/statistics 及 mean/median/stdev/quantile/percentile_rank/"
                "pct_change/corr/zscore/ols_slope 已预置全局，无需 import，请删除 import 语句直接调用）",
                node,
            )
        if not isinstance(node, _ALLOWED_AST_NODES):
            raise _sec(f"沙盒禁止使用语法节点: {type(node).__name__}", node)
        if isinstance(node, ast.FunctionDef):
            if node.name.startswith("_"):
                raise _sec(f"沙盒禁止定义下划线函数名: {node.name}", node)
            if node.decorator_list:
                raise _sec("沙盒函数定义禁止使用装饰器", node)
            if node.args.vararg or node.args.kwarg or node.args.kwonlyargs or node.args.posonlyargs:
                raise _sec("沙盒函数定义仅支持常规位置/默认参数", node)
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            # 允许常规单字符丢弃占位符 `_` 仅用于赋值目标（如 `for _ in range(n)`、`_, x = pair`），
            # 严禁读取 `_` 或访问任何 `_private`/`__dunder__` 标识符。
            if not (node.id == "_" and isinstance(node.ctx, ast.Store)):
                raise _sec(f"沙盒禁止访问下划线标识符: {node.id}", node)
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise _sec(f"沙盒禁止访问下划线/双下划线属性: .{node.attr}", node)
        if isinstance(node, ast.arg) and node.arg.startswith("_"):
            if node.arg != "_":
                raise _sec(f"沙盒禁止使用下划线参数名: {node.arg}", node)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (bytes, bytearray)) or node.value is Ellipsis:
                raise _sec(f"沙盒不支持常量类型: {type(node.value).__name__}", node)
            if isinstance(node.value, str) and len(node.value) > MAX_STR_LEN:
                raise _lim(f"字符串字面量超过上限 ({MAX_STR_LEN})", node)


def _normalize_json_value(val: Any, *, depth: int = 0) -> Any:
    if depth > 12:
        raise SandboxLimitError("结果对象嵌套深度超过上限 (12)")
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        return val if math.isfinite(val) else None
    if isinstance(val, str):
        return val[:MAX_STR_LEN]
    if isinstance(val, (list, tuple, set)):
        seq = list(val)
        if len(seq) > MAX_COLLECTION_LEN:
            raise SandboxLimitError(f"结果列表长度超过上限 ({MAX_COLLECTION_LEN})")
        return [_normalize_json_value(x, depth=depth + 1) for x in seq]
    if isinstance(val, dict):
        if len(val) > MAX_COLLECTION_LEN:
            raise SandboxLimitError(f"结果字典键数超过上限 ({MAX_COLLECTION_LEN})")
        return {
            str(k)[:200]: _normalize_json_value(v, depth=depth + 1)
            for k, v in val.items()
        }
    return str(val)[:500]


class _SafeAstInterpreter:
    """纯白名单 AST 步进求值器（无 exec/eval，无任意属性反射）。"""

    def __init__(
        self,
        datasets: dict[str, list[dict[str, Any]]],
        *,
        strict_result: bool = False,
    ) -> None:
        self.strict_result = bool(strict_result)
        self._cur_line: int | None = None
        self.steps = 0
        self._depth = 0
        self.stdout_lines: list[str] = []
        self._stdout_chars = 0
        self._last_expr: Any = None
        self.env: dict[str, Any] = {}
        self._initial_keys: set[str] = set()
        self._init_env(datasets)

    def _register_fn(self, fn: Callable[..., Any]) -> _SafeCallable:
        return _SafeCallable(fn)

    def _tick(self, n: int = 1) -> None:
        self.steps += n
        if self.steps > MAX_STEPS:
            raise SandboxLimitError(f"脚本执行步数超出安全上限 ({MAX_STEPS})")

    def _bounded_iter(self, iterable: Any) -> list[Any]:
        items: list[Any] = []
        for x in iterable:
            self._tick()
            items.append(x)
            if len(items) > MAX_COLLECTION_LEN:
                raise SandboxLimitError(f"迭代元素数量超过上限 ({MAX_COLLECTION_LEN})")
        return items

    def _init_env(self, datasets: dict[str, list[dict[str, Any]]]) -> None:
        def safe_range(*args: Any) -> range:
            r = range(*args)
            if len(r) > MAX_COLLECTION_LEN:
                raise SandboxLimitError(f"range 长度超出上限 ({MAX_COLLECTION_LEN})")
            return r

        def safe_list(it: Any = ()) -> list[Any]:
            return self._bounded_iter(it)

        def safe_tuple(it: Any = ()) -> tuple[Any, ...]:
            return tuple(self._bounded_iter(it))

        def safe_set(it: Any = ()) -> set[Any]:
            return set(self._bounded_iter(it))

        def safe_dict(*args: Any, **kwargs: Any) -> dict[Any, Any]:
            if len(args) > 1:
                raise SandboxError("dict() 最多接受 1 个位置参数")
            d: dict[Any, Any] = {}
            if args:
                src = args[0]
                if isinstance(src, dict):
                    if len(src) > MAX_COLLECTION_LEN:
                        raise SandboxLimitError("dict 长度超限")
                    d.update(src)
                else:
                    for k, v in self._bounded_iter(src):
                        d[k] = v
            d.update(kwargs)
            if len(d) > MAX_COLLECTION_LEN:
                raise SandboxLimitError("dict 长度超限")
            return d

        def safe_sorted(it: Any, *, key: Any = None, reverse: bool = False) -> list[Any]:
            data = self._bounded_iter(it)
            if key is not None and not self._is_callable_allowed(key):
                raise SandboxSecurityError("sorted(key=...) 仅允许沙盒内合法函数或 lambda")
            return sorted(data, key=key, reverse=bool(reverse))

        def safe_min(*args: Any, **kwargs: Any) -> Any:
            key = kwargs.get("key")
            if key is not None and not self._is_callable_allowed(key):
                raise SandboxSecurityError("min(key=...) 仅允许沙盒内合法函数或 lambda")
            if len(args) == 1:
                args = (self._bounded_iter(args[0]),)
            return min(*args, **kwargs)

        def safe_max(*args: Any, **kwargs: Any) -> Any:
            key = kwargs.get("key")
            if key is not None and not self._is_callable_allowed(key):
                raise SandboxSecurityError("max(key=...) 仅允许沙盒内合法函数或 lambda")
            if len(args) == 1:
                args = (self._bounded_iter(args[0]),)
            return max(*args, **kwargs)

        def safe_sum(it: Any, start: Any = 0) -> Any:
            return sum(self._bounded_iter(it), start)

        def safe_zip(*iters: Any) -> list[tuple[Any, ...]]:
            mats = [self._bounded_iter(it) for it in iters]
            return list(zip(*mats))

        def safe_enumerate(it: Any, start: int = 0) -> list[tuple[int, Any]]:
            return list(enumerate(self._bounded_iter(it), start=int(start)))

        def safe_reversed(it: Any) -> list[Any]:
            return list(reversed(self._bounded_iter(it)))

        def safe_str(x: Any = "") -> str:
            s = str(x)
            if len(s) > MAX_STR_LEN:
                raise SandboxLimitError(f"字符串转换结果超出上限 ({MAX_STR_LEN})")
            return s

        def safe_print(*args: Any, sep: str = " ") -> None:
            if len(self.stdout_lines) >= MAX_STDOUT_LINES:
                return
            line = str(sep).join(str(a) for a in args)[:500]
            if self._stdout_chars + len(line) > MAX_STDOUT_CHARS:
                return
            self.stdout_lines.append(line)
            self._stdout_chars += len(line)

        def safe_quantiles(data: Any, *, n: int = 4, method: str = "exclusive") -> list[float]:
            ni = int(n)
            if ni < 2 or ni > 100:
                raise SandboxLimitError("quantiles 的 n 须在 2~100 之间")
            return statistics.quantiles(_clean_nums(data), n=ni, method=method)

        math_members: dict[str, Any] = {
            "pi": math.pi,
            "e": math.e,
            "sqrt": self._register_fn(math.sqrt),
            "log": self._register_fn(math.log),
            "log10": self._register_fn(math.log10),
            "exp": self._register_fn(math.exp),
            "floor": self._register_fn(math.floor),
            "ceil": self._register_fn(math.ceil),
            "fabs": self._register_fn(math.fabs),
            "isnan": self._register_fn(math.isnan),
            "isfinite": self._register_fn(math.isfinite),
        }
        stats_members: dict[str, Any] = {
            "mean": self._register_fn(lambda xs: statistics.fmean(_clean_nums(xs))),
            "fmean": self._register_fn(lambda xs: statistics.fmean(_clean_nums(xs))),
            "median": self._register_fn(lambda xs: statistics.median(_clean_nums(xs))),
            "stdev": self._register_fn(lambda xs: statistics.stdev(_clean_nums(xs))),
            "pstdev": self._register_fn(lambda xs: statistics.pstdev(_clean_nums(xs))),
            "variance": self._register_fn(lambda xs: statistics.variance(_clean_nums(xs))),
            "pvariance": self._register_fn(lambda xs: statistics.pvariance(_clean_nums(xs))),
            "quantiles": self._register_fn(safe_quantiles),
            "correlation": self._register_fn(_fn_corr),
            "linear_regression": self._register_fn(_fn_ols_slope),
        }

        builtins_map: dict[str, Any] = {
            "abs": self._register_fn(abs),
            "all": self._register_fn(lambda it: all(self._bounded_iter(it))),
            "any": self._register_fn(lambda it: any(self._bounded_iter(it))),
            "bool": self._register_fn(bool),
            "dict": self._register_fn(safe_dict),
            "enumerate": self._register_fn(safe_enumerate),
            "float": self._register_fn(float),
            "int": self._register_fn(int),
            "len": self._register_fn(len),
            "list": self._register_fn(safe_list),
            "max": self._register_fn(safe_max),
            "min": self._register_fn(safe_min),
            "print": self._register_fn(safe_print),
            "range": self._register_fn(safe_range),
            "reversed": self._register_fn(safe_reversed),
            "round": self._register_fn(round),
            "set": self._register_fn(safe_set),
            "sorted": self._register_fn(safe_sorted),
            "str": self._register_fn(safe_str),
            "sum": self._register_fn(safe_sum),
            "tuple": self._register_fn(safe_tuple),
            "zip": self._register_fn(safe_zip),
            # 数学与统计直通函数 + 受控命名空间代理
            "math": _NamespaceProxy("math", math_members),
            "statistics": _NamespaceProxy("statistics", stats_members),
            "sqrt": math_members["sqrt"],
            "log": math_members["log"],
            "log10": math_members["log10"],
            "exp": math_members["exp"],
            "floor": math_members["floor"],
            "ceil": math_members["ceil"],
            "mean": stats_members["mean"],
            "median": stats_members["median"],
            "stdev": stats_members["stdev"],
            "pstdev": stats_members["pstdev"],
            "variance": stats_members["variance"],
            "quantiles": stats_members["quantiles"],
            "correlation": stats_members["correlation"],
            # 贸易研究常用确定性统计辅助
            "pct_change": self._register_fn(_fn_pct_change),
            "ratio": self._register_fn(_fn_ratio),
            "cagr": self._register_fn(_fn_cagr),
            "to_num": self._register_fn(_fn_to_num),
            "percentile_rank": self._register_fn(_fn_percentile_rank),
            "quantile": self._register_fn(_fn_quantile),
            "zscore": self._register_fn(_fn_zscore),
            "corr": self._register_fn(_fn_corr),
            "ols_slope": self._register_fn(_fn_ols_slope),
        }

        safe_datasets = copy.deepcopy(datasets) if isinstance(datasets, dict) else {}
        self.env.update(builtins_map)
        self.env["datasets"] = safe_datasets
        for k, rows in safe_datasets.items():
            if isinstance(k, str) and _EID_KEY_RE.match(k) and k not in self.env:
                self.env[k] = rows
        self._initial_keys = set(self.env.keys())

    def _is_callable_allowed(self, fn: Any) -> bool:
        return isinstance(fn, (_SafeCallable, _SafeLambda, _SafeFunction))

    def _resolve_attr(self, obj: Any, attr: str) -> Any:
        if attr.startswith("_"):
            raise SandboxSecurityError(f"沙盒禁止访问下划线属性: .{attr}")
        if isinstance(obj, _NamespaceProxy):
            return obj.resolve(attr)
        if isinstance(obj, dict):
            if attr == "get":
                return self._register_fn(obj.get)
            if attr == "keys":
                return self._register_fn(lambda: list(obj.keys()))
            if attr == "values":
                return self._register_fn(lambda: list(obj.values()))
            if attr == "items":
                return self._register_fn(lambda: list(obj.items()))
            if attr == "copy":
                return self._register_fn(obj.copy)
            raise SandboxSecurityError(f"dict 仅开放只读查询方法，禁止访问 .{attr}")
        if isinstance(obj, list):
            if attr == "append":
                def _append(v: Any) -> None:
                    if len(obj) >= MAX_COLLECTION_LEN:
                        raise SandboxLimitError(f"list 长度超出上限 ({MAX_COLLECTION_LEN})")
                    obj.append(v)
                return self._register_fn(_append)
            if attr == "extend":
                def _extend(it: Any) -> None:
                    items = self._bounded_iter(it)
                    if len(obj) + len(items) > MAX_COLLECTION_LEN:
                        raise SandboxLimitError(f"list 长度超出上限 ({MAX_COLLECTION_LEN})")
                    obj.extend(items)
                return self._register_fn(_extend)
            if attr == "copy":
                return self._register_fn(obj.copy)
            if attr == "count":
                return self._register_fn(obj.count)
            if attr == "index":
                return self._register_fn(obj.index)
            raise SandboxSecurityError(f"list 禁止访问 .{attr}")
        if isinstance(obj, str):
            if attr in ("strip", "lstrip", "rstrip", "lower", "upper", "startswith", "endswith", "split", "rsplit"):
                return self._register_fn(getattr(obj, attr))
            if attr == "replace":
                def _replace(old: str, new: str, count: int = -1) -> str:
                    res = obj.replace(str(old), str(new), int(count))
                    if len(res) > MAX_STR_LEN:
                        raise SandboxLimitError(f"字符串长度超出上限 ({MAX_STR_LEN})")
                    return res
                return self._register_fn(_replace)
            if attr == "join":
                def _join(it: Any) -> str:
                    parts = [str(x) for x in self._bounded_iter(it)]
                    res = obj.join(parts)
                    if len(res) > MAX_STR_LEN:
                        raise SandboxLimitError(f"字符串拼接长度超出上限 ({MAX_STR_LEN})")
                    return res
                return self._register_fn(_join)
            raise SandboxSecurityError(f"str 禁止访问 .{attr}")
        if isinstance(obj, set):
            if attr == "add":
                def _add(v: Any) -> None:
                    if len(obj) >= MAX_COLLECTION_LEN:
                        raise SandboxLimitError(f"set 长度超出上限 ({MAX_COLLECTION_LEN})")
                    obj.add(v)
                return self._register_fn(_add)
            if attr in ("union", "intersection", "difference"):
                def _set_op(*others: Any, _op: str = attr) -> set[Any]:
                    res = getattr(obj, _op)(*(self._bounded_iter(o) for o in others))
                    if len(res) > MAX_COLLECTION_LEN:
                        raise SandboxLimitError(f"set 长度超出上限 ({MAX_COLLECTION_LEN})")
                    return res
                return self._register_fn(_set_op)
            raise SandboxSecurityError(f"set 禁止访问 .{attr}")
        raise SandboxSecurityError(f"类型 {type(obj).__name__} 禁止属性访问 .{attr}")

    def _assign_target(self, target: ast.expr, value: Any, env: dict[str, Any]) -> None:
        if isinstance(target, ast.Name):
            if target.id == "_":
                return
            if target.id.startswith("_"):
                raise SandboxSecurityError(f"禁止赋值给下划线变量: {target.id}")
            env[target.id] = value
            return
        if isinstance(target, (ast.Tuple, ast.List)):
            seq = self._bounded_iter(value)
            if len(seq) != len(target.elts):
                raise SandboxError(f"解包数量不匹配：预期 {len(target.elts)}，实得 {len(seq)}")
            for sub_t, sub_v in zip(target.elts, seq):
                self._assign_target(sub_t, sub_v, env)
            return
        if isinstance(target, ast.Subscript):
            container = self._eval_expr(target.value, env)
            key = self._eval_expr(target.slice, env)
            if isinstance(container, dict):
                if key not in container and len(container) >= MAX_COLLECTION_LEN:
                    raise SandboxLimitError(f"dict 键数超出上限 ({MAX_COLLECTION_LEN})")
                container[key] = value
                return
            if isinstance(container, list):
                container[key] = value
                return
            raise SandboxSecurityError(f"仅允许对 list/dict 下标赋值，不支持 {type(container).__name__}")
        raise SandboxSecurityError(f"不支持的赋值目标: {type(target).__name__}")

    def _eval_slice(self, node: ast.Slice, env: dict[str, Any]) -> slice:
        lo = self._eval_expr(node.lower, env) if node.lower is not None else None
        hi = self._eval_expr(node.upper, env) if node.upper is not None else None
        st = self._eval_expr(node.step, env) if node.step is not None else None
        return slice(lo, hi, st)

    def _eval_comp_gens(
        self,
        generators: list[ast.comprehension],
        idx: int,
        env: dict[str, Any],
        emit: Callable[[dict[str, Any]], None],
    ) -> None:
        if idx >= len(generators):
            emit(env)
            return
        gen = generators[idx]
        iterable = self._eval_expr(gen.iter, env)
        for item in iterable:
            self._tick()
            child = dict(env)
            self._assign_target(gen.target, item, child)
            if all(bool(self._eval_expr(cond, child)) for cond in gen.ifs):
                self._eval_comp_gens(generators, idx + 1, child, emit)

    def _eval_expr(self, node: ast.expr, env: dict[str, Any]) -> Any:
        self._tick()
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise SandboxLimitError(f"表达式嵌套深度超出安全上限 ({MAX_DEPTH})")
        try:
            if isinstance(node, ast.Constant):
                return node.value
            if isinstance(node, ast.Name):
                if node.id not in env:
                    raise SandboxError(f"未定义变量: {node.id}")
                return env[node.id]
            if isinstance(node, ast.List):
                if len(node.elts) > MAX_COLLECTION_LEN:
                    raise SandboxLimitError("list 字面量超限")
                return [self._eval_expr(e, env) for e in node.elts]
            if isinstance(node, ast.Tuple):
                if len(node.elts) > MAX_COLLECTION_LEN:
                    raise SandboxLimitError("tuple 字面量超限")
                return tuple(self._eval_expr(e, env) for e in node.elts)
            if isinstance(node, ast.Set):
                if len(node.elts) > MAX_COLLECTION_LEN:
                    raise SandboxLimitError("set 字面量超限")
                return {self._eval_expr(e, env) for e in node.elts}
            if isinstance(node, ast.Dict):
                if len(node.keys) > MAX_COLLECTION_LEN:
                    raise SandboxLimitError("dict 字面量超限")
                out_d: dict[Any, Any] = {}
                for k_node, v_node in zip(node.keys, node.values):
                    if k_node is None:
                        sub = self._eval_expr(v_node, env)
                        if not isinstance(sub, dict):
                            raise SandboxError("字典解包对象必须为 dict")
                        out_d.update(sub)
                        if len(out_d) > MAX_COLLECTION_LEN:
                            raise SandboxLimitError("dict 长度超限")
                    else:
                        out_d[self._eval_expr(k_node, env)] = self._eval_expr(v_node, env)
                return out_d
            if isinstance(node, ast.BinOp):
                return _safe_binop(node.op, self._eval_expr(node.left, env), self._eval_expr(node.right, env))
            if isinstance(node, ast.UnaryOp):
                val = self._eval_expr(node.operand, env)
                if isinstance(node.op, ast.UAdd):
                    return +val
                if isinstance(node.op, ast.USub):
                    return -val
                if isinstance(node.op, ast.Not):
                    return not val
                raise SandboxSecurityError(f"不支持的一元运算符: {type(node.op).__name__}")
            if isinstance(node, ast.BoolOp):
                if isinstance(node.op, ast.And):
                    val = True
                    for v_node in node.values:
                        val = self._eval_expr(v_node, env)
                        if not val:
                            return val
                    return val
                if isinstance(node.op, ast.Or):
                    val = False
                    for v_node in node.values:
                        val = self._eval_expr(v_node, env)
                        if val:
                            return val
                    return val
                raise SandboxSecurityError(f"不支持的布尔运算符: {type(node.op).__name__}")
            if isinstance(node, ast.Compare):
                left = self._eval_expr(node.left, env)
                for op, comp in zip(node.ops, node.comparators):
                    right = self._eval_expr(comp, env)
                    cmp_fn = _CMP_OPS.get(type(op))
                    if cmp_fn is None:
                        raise SandboxSecurityError(f"不支持的比较运算符: {type(op).__name__}")
                    if not cmp_fn(left, right):
                        return False
                    left = right
                return True
            if isinstance(node, ast.IfExp):
                return (
                    self._eval_expr(node.body, env)
                    if self._eval_expr(node.test, env)
                    else self._eval_expr(node.orelse, env)
                )
            if isinstance(node, ast.Subscript):
                container = self._eval_expr(node.value, env)
                if not isinstance(container, (list, tuple, dict, str)):
                    raise SandboxSecurityError(f"不支持对类型 {type(container).__name__} 做下标访问")
                idx = self._eval_slice(node.slice, env) if isinstance(node.slice, ast.Slice) else self._eval_expr(node.slice, env)
                return container[idx]
            if isinstance(node, ast.Attribute):
                return self._resolve_attr(self._eval_expr(node.value, env), node.attr)
            if isinstance(node, ast.Call):
                fn = self._eval_expr(node.func, env)
                if not self._is_callable_allowed(fn):
                    raise SandboxSecurityError("禁止调用非白名单可调用对象")
                pos_args = [self._eval_expr(a, env) for a in node.args]
                kw_args: dict[str, Any] = {}
                for kw in node.keywords:
                    if kw.arg is None:
                        raise SandboxSecurityError("禁止在函数调用中使用 **kwargs 解包")
                    if kw.arg.startswith("_"):
                        raise SandboxSecurityError(f"禁止下划线关键字参数: {kw.arg}")
                    kw_args[kw.arg] = self._eval_expr(kw.value, env)
                return fn(*pos_args, **kw_args)
            if isinstance(node, ast.Lambda):
                if node.args.vararg or node.args.kwarg or node.args.kwonlyargs or node.args.posonlyargs:
                    raise SandboxSecurityError("lambda 仅支持常规位置参数")
                params = tuple(a.arg for a in node.args.args)
                defaults = tuple(self._eval_expr(d, env) for d in node.args.defaults)
                return _SafeLambda(self, params, defaults, node.body, env)
            if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
                res_list: list[Any] = []

                def _emit_l(local_env: dict[str, Any]) -> None:
                    if len(res_list) >= MAX_COLLECTION_LEN:
                        raise SandboxLimitError(f"推导式元素数量超过上限 ({MAX_COLLECTION_LEN})")
                    res_list.append(self._eval_expr(node.elt, local_env))

                self._eval_comp_gens(node.generators, 0, env, _emit_l)
                return res_list
            if isinstance(node, ast.SetComp):
                res_set: set[Any] = set()

                def _emit_s(local_env: dict[str, Any]) -> None:
                    if len(res_set) >= MAX_COLLECTION_LEN:
                        raise SandboxLimitError(f"集合推导式长度超过上限 ({MAX_COLLECTION_LEN})")
                    res_set.add(self._eval_expr(node.elt, local_env))

                self._eval_comp_gens(node.generators, 0, env, _emit_s)
                return res_set
            if isinstance(node, ast.DictComp):
                res_dict: dict[Any, Any] = {}

                def _emit_d(local_env: dict[str, Any]) -> None:
                    if len(res_dict) >= MAX_COLLECTION_LEN:
                        raise SandboxLimitError(f"字典推导式长度超过上限 ({MAX_COLLECTION_LEN})")
                    k = self._eval_expr(node.key, local_env)
                    v = self._eval_expr(node.value, local_env)
                    res_dict[k] = v

                self._eval_comp_gens(node.generators, 0, env, _emit_d)
                return res_dict
            if isinstance(node, ast.JoinedStr):
                parts: list[str] = []
                total_len = 0
                for part in node.values:
                    if isinstance(part, ast.Constant):
                        s = str(part.value)
                    elif isinstance(part, ast.FormattedValue):
                        val = self._eval_expr(part.value, env)
                        spec = str(self._eval_expr(part.format_spec, env)) if part.format_spec is not None else ""
                        if spec:
                            if not _SAFE_FORMAT_SPEC_RE.fullmatch(spec):
                                raise SandboxLimitError(f"格式说明符超出安全白名单: {spec!r}")
                            if not isinstance(val, (int, float, str, bool)):
                                raise SandboxSecurityError("仅允许对基础标量使用格式说明符")
                            s = format(val, spec)
                        else:
                            s = str(val)
                    else:
                        raise SandboxSecurityError(f"不支持的 f-string 节点: {type(part).__name__}")
                    total_len += len(s)
                    if total_len > MAX_STR_LEN:
                        raise SandboxLimitError(f"f-string 长度超出上限 ({MAX_STR_LEN})")
                    parts.append(s)
                return "".join(parts)
            raise SandboxSecurityError(f"沙盒不支持的表达式节点: {type(node).__name__}")
        finally:
            self._depth -= 1

    def _exec_stmts(self, stmts: list[ast.stmt], env: dict[str, Any]) -> None:
        for stmt in stmts:
            self._tick()
            stmt_line = getattr(stmt, "lineno", None)
            if stmt_line:
                self._cur_line = stmt_line
            if isinstance(stmt, ast.Pass):
                continue
            if isinstance(stmt, ast.Break):
                raise _BreakSignal()
            if isinstance(stmt, ast.Continue):
                raise _ContinueSignal()
            if isinstance(stmt, ast.Return):
                val = self._eval_expr(stmt.value, env) if stmt.value is not None else None
                raise _ReturnSignal(val)
            if isinstance(stmt, ast.FunctionDef):
                params = tuple(a.arg for a in stmt.args.args)
                defaults = tuple(self._eval_expr(d, env) for d in stmt.args.defaults)
                env[stmt.name] = _SafeFunction(self, stmt.name, params, defaults, stmt.body, env)
                continue
            if isinstance(stmt, ast.Expr):
                self._last_expr = self._eval_expr(stmt.value, env)
                continue
            if isinstance(stmt, ast.Assign):
                val = self._eval_expr(stmt.value, env)
                for tgt in stmt.targets:
                    self._assign_target(tgt, val, env)
                continue
            if isinstance(stmt, ast.AugAssign):
                cur = self._eval_expr(stmt.target, env)
                rhs = self._eval_expr(stmt.value, env)
                new_val = _safe_binop(stmt.op, cur, rhs)
                self._assign_target(stmt.target, new_val, env)
                continue
            if isinstance(stmt, ast.If):
                branch = stmt.body if self._eval_expr(stmt.test, env) else stmt.orelse
                self._exec_stmts(branch, env)
                continue
            if isinstance(stmt, ast.For):
                iterable = self._eval_expr(stmt.iter, env)
                broke = False
                for item in iterable:
                    self._tick()
                    self._assign_target(stmt.target, item, env)
                    try:
                        self._exec_stmts(stmt.body, env)
                    except _ContinueSignal:
                        continue
                    except _BreakSignal:
                        broke = True
                        break
                if not broke and stmt.orelse:
                    self._exec_stmts(stmt.orelse, env)
                continue
            raise SandboxSecurityError(f"沙盒不支持的语句节点: {type(stmt).__name__}")

    def run(self, code: str) -> dict[str, Any]:
        src = (code or "").strip()
        if not src:
            raise SandboxSyntaxError("Python 计算脚本不能为空")
        if len(src) > MAX_CODE_CHARS:
            raise SandboxLimitError(f"脚本长度超过上限 ({MAX_CODE_CHARS} 字符)")
        try:
            tree = ast.parse(src, mode="exec")
        except SyntaxError as e:
            syn_err = SandboxSyntaxError(f"Python 语法错误 (第 {e.lineno or 1} 行): {e.msg}")
            syn_err.lineno = e.lineno or 1
            raise syn_err from e

        _validate_ast_tree(tree)
        try:
            self._exec_stmts(tree.body, self.env)
        except _ReturnSignal as e:
            raise SandboxSyntaxError("return 语句只能出现在 def 函数内部") from e
        except (_BreakSignal, _ContinueSignal) as e:
            raise SandboxSyntaxError("break/continue 语句只能出现在 for 循环内部") from e
        except SandboxError as e:
            if e.lineno is None:
                e.lineno = self._cur_line
            raise

        if self.strict_result and "result" not in self.env:
            raise SandboxError(
                "脚本未给 result 赋值：请把最终结构化结果赋给变量 result"
                "（print 输出仅用于调试，不会被当作结果）"
            )

        if "result" in self.env:
            raw_result = self.env["result"]
        elif self._last_expr is not None:
            raw_result = self._last_expr
        elif self.stdout_lines:
            raw_result = list(self.stdout_lines)
        else:
            user_vars = {
                k: v
                for k, v in self.env.items()
                if k not in self._initial_keys
                and not isinstance(v, (_SafeCallable, _SafeLambda, _SafeFunction, _NamespaceProxy))
            }
            raw_result = user_vars

        norm_result = _normalize_json_value(raw_result)
        encoded = json.dumps(norm_result, ensure_ascii=False, allow_nan=False)
        if len(encoded) > MAX_RESULT_JSON_CHARS:
            raise SandboxLimitError(f"计算结果序列化体积超出上限 ({MAX_RESULT_JSON_CHARS} 字符)，请汇总后再输出")

        out: dict[str, Any] = {
            "ok": True,
            "result": norm_result,
            "steps": self.steps,
        }
        if self.stdout_lines:
            out["stdout"] = list(self.stdout_lines)
        return out


def execute_ast_sandbox(
    code: str,
    datasets: dict[str, list[dict[str, Any]]] | None = None,
    *,
    strict_result: bool = False,
) -> dict[str, Any]:
    """第 1 层核心入口：直接执行纯 AST 白名单计算，所有异常收口为结构化错误。

    strict_result=True 时关闭「最后表达式 / stdout / 全部用户变量」的宽松结果回退，
    必须显式给变量 `result` 赋值，否则报错（供 CodeAgent 等需要唯一结果出口的调用方使用）。
    运行期错误额外携带 `error_lineno`（出错语句所在行号）。
    """
    interp = _SafeAstInterpreter(datasets or {}, strict_result=strict_result)
    try:
        return interp.run(code)
    except SandboxError as e:
        return {
            "ok": False,
            "error": str(e),
            "error_type": e.error_type,
            "error_lineno": e.lineno,
        }
    except (ZeroDivisionError, ValueError, TypeError, KeyError, IndexError, OverflowError, statistics.StatisticsError) as e:
        return {
            "ok": False,
            "error": f"{type(e).__name__}: {e}",
            "error_type": "runtime",
            "error_lineno": interp._cur_line,
        }
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"{type(e).__name__}: {e}",
            "error_type": "runtime",
            "error_lineno": interp._cur_line,
        }


def _apply_worker_resource_limits(
    *,
    cpu_limit_s: int = DEFAULT_CPU_LIMIT_S,
    mem_limit_mb: int = DEFAULT_MEM_LIMIT_MB,
) -> None:
    """在独立子进程内施加 OS 级资源硬限制（CPU、零文件写入、虚拟内存上限）。"""
    for lim, pair in (
        (resource.RLIMIT_CPU, (cpu_limit_s, cpu_limit_s)),
        (resource.RLIMIT_FSIZE, (0, 0)),
        (resource.RLIMIT_AS, (mem_limit_mb * 1024 * 1024, mem_limit_mb * 1024 * 1024)),
    ):
        try:
            _soft, hard = resource.getrlimit(lim)
            new_hard = pair[1] if hard == resource.RLIM_INFINITY else min(hard, pair[1])
            new_soft = min(pair[0], new_hard)
            resource.setrlimit(lim, (new_soft, new_hard))
        except (ValueError, OSError):
            pass


def _worker_main() -> int:
    _apply_worker_resource_limits()
    try:
        raw = sys.stdin.read(MAX_PAYLOAD_BYTES + 1)
        if len(raw.encode("utf-8")) > MAX_PAYLOAD_BYTES:
            res: dict[str, Any] = {
                "ok": False,
                "error": f"输入数据集体积超出上限 ({MAX_PAYLOAD_BYTES} bytes)",
                "error_type": "limit",
            }
        else:
            payload = json.loads(raw) if raw.strip() else {}
            code = str(payload.get("code") or "")
            datasets = payload.get("datasets") if isinstance(payload.get("datasets"), dict) else {}
            res = execute_ast_sandbox(
                code,
                datasets,
                strict_result=bool(payload.get("strict_result")),
            )
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": f"沙盒工作进程解析失败: {type(e).__name__}: {e}", "error_type": "runtime"}
    sys.stdout.write(json.dumps(res, ensure_ascii=False, allow_nan=False))
    sys.stdout.flush()
    return 0


class SubprocessAstCalcBackend:
    """路线 A 默认后端：纯 AST 解释器 + `python3 -I` 零环境变量独立子进程。"""

    name = "subprocess_ast"

    def __init__(self, *, worker_script: Path | None = None) -> None:
        self._worker_script = worker_script or Path(__file__).resolve()

    def execute(
        self,
        code: str,
        datasets: dict[str, list[dict[str, Any]]],
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        strict_result: bool = False,
    ) -> dict[str, Any]:
        payload_str = json.dumps(
            {"code": code, "datasets": datasets, "strict_result": bool(strict_result)},
            ensure_ascii=False,
            allow_nan=False,
            default=str,
        )
        if len(payload_str.encode("utf-8")) > MAX_PAYLOAD_BYTES:
            return {
                "ok": False,
                "error": f"传入沙盒的数据集体积超限 ({MAX_PAYLOAD_BYTES} bytes)",
                "error_type": "limit",
                "backend": self.name,
            }

        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(self._worker_script), "--worker"],
                input=payload_str,
                capture_output=True,
                text=True,
                env={},
                cwd="/tmp",
                timeout=max(0.5, min(float(timeout_s), 15.0)),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": f"沙盒计算超时 (>{timeout_s:.1f}s)，已强制终止子进程",
                "error_type": "timeout",
                "backend": self.name,
            }
        except OSError as e:
            return {
                "ok": False,
                "error": f"沙盒隔离子进程启动失败: {e}",
                "error_type": "runtime",
                "backend": self.name,
            }

        out_text = (proc.stdout or "").strip()
        if not out_text:
            err_hint = (proc.stderr or "").strip().splitlines()
            tail = err_hint[-1][:180] if err_hint else f"exit={proc.returncode}"
            return {
                "ok": False,
                "error": f"沙盒计算子进程异常中止 ({tail})",
                "error_type": "limit" if proc.returncode in (-9, -24, 137, 152) else "runtime",
                "backend": self.name,
            }
        try:
            parsed = json.loads(out_text)
        except ValueError:
            return {
                "ok": False,
                "error": "沙盒返回非 JSON 载荷",
                "error_type": "runtime",
                "backend": self.name,
            }
        if not isinstance(parsed, dict):
            return {
                "ok": False,
                "error": "沙盒返回格式异常",
                "error_type": "runtime",
                "backend": self.name,
            }
        parsed["backend"] = self.name
        return parsed


_DEFAULT_BACKEND = SubprocessAstCalcBackend()


def run_python_calc(
    code: str,
    datasets: dict[str, list[dict[str, Any]]] | None = None,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    backend: CalcBackend | None = None,
    strict_result: bool = False,
) -> dict[str, Any]:
    """统一对外沙盒临时 Python 计算入口（自动脱敏与外部文本围栏消毒）。"""
    eff_backend = backend or _DEFAULT_BACKEND
    extra_kwargs: dict[str, Any] = {}
    if strict_result:
        try:
            sig = inspect.signature(eff_backend.execute)
            if "strict_result" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                extra_kwargs["strict_result"] = True
        except (TypeError, ValueError):
            pass
    res = eff_backend.execute(
        str(code or ""), datasets or {}, timeout_s=timeout_s, **extra_kwargs,
    )

    # 仅在父进程侧执行密钥脱敏与围栏消毒（子进程零外部依赖）
    from .. import config
    from ..mcp.tools import EXTERNAL_TEXT_FENCE

    def _redact_recursive(val: Any) -> Any:
        if isinstance(val, str):
            return config.redact_secrets(val)
        if isinstance(val, list):
            return [_redact_recursive(v) for v in val]
        if isinstance(val, dict):
            return {config.redact_secrets(str(k)): _redact_recursive(v) for k, v in val.items()}
        return val

    if isinstance(res.get("error"), str):
        res["error"] = config.redact_secrets(res["error"])[:400]
    if "result" in res:
        sanitized = EXTERNAL_TEXT_FENCE.sanitize_value(_redact_recursive(res["result"]), max_chars=800)
        res["result"] = _redact_recursive(sanitized)
    if isinstance(res.get("stdout"), list):
        res["stdout"] = [
            config.redact_secrets(EXTERNAL_TEXT_FENCE.sanitize_text(str(ln), max_chars=500))
            for ln in res["stdout"][:MAX_STDOUT_LINES]
        ]
    return res


def sandbox_global_names() -> list[str]:
    """返回 AST 沙盒预置的全部全局名（不含 datasets），供能力清单一致性校验使用。"""
    probe = _SafeAstInterpreter({})
    return sorted(k for k in probe._initial_keys if k != "datasets")


if __name__ == "__main__":
    if "--worker" in sys.argv[1:]:
        sys.exit(_worker_main())
    sys.exit(2)
