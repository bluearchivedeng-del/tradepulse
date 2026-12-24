"""路线 B：独立断网科学计算容器（code-sandbox）的 SandboxBackend HTTP RPC 客户端。

安全边界：
  1. 严格 fail-closed：未配置 TPA_CODE_SANDBOX_URL 或 TPA_SANDBOX_TOKEN 时直接返回
     ExecOutcome(ok=False, error_type="backend")，绝不静默降级到本地 AST 沙盒。
  2. 禁用重定向、禁用环境代理（trust_env=False），仅通过 Bearer Token 调用内网容器。
  3. 父进程侧对返回的 result / stdout / error 执行纵深密钥脱敏与外部文本围栏消毒。
"""
from __future__ import annotations

import time
from typing import Any

import httpx

from .. import config
from ..mcp.tools import EXTERNAL_TEXT_FENCE
from .backend import (
    _AST_FUNCTION_SIGNATURES,
    _AST_NAMESPACES,
    BackendCapabilities,
    ExecOutcome,
)
from .sandbox_server import (
    BACKEND_NAME,
    DEFAULT_TIMEOUT_S,
    MAX_CODE_CHARS,
    MAX_RESULT_JSON_CHARS,
    MAX_TIMEOUT_S,
)

_DEFAULT_DOCKER_PACKAGES: tuple[str, ...] = (
    "numpy",
    "pandas",
    "scipy",
    "sklearn",
    "statsmodels",
)

_DOCKER_HELPER_FUNCTIONS: tuple[str, ...] = (
    "cagr",
    "corr",
    "correlation",
    "math",
    "mean",
    "median",
    "ols_slope",
    "pct_change",
    "percentile_rank",
    "pstdev",
    "quantile",
    "quantiles",
    "ratio",
    "statistics",
    "stdev",
    "to_num",
    "variance",
    "zscore",
)

_DOCKER_SYNTAX_NOTES: tuple[str, ...] = (
    "完整 CPython 隔离容器环境：支持标准 Python 语法（import / while / class / try-except / 位运算）与预装科学计算库（numpy / pandas / scipy / sklearn / statsmodels）。",
    "输入数据统一通过 `datasets['数据集名']` 读取（切勿写 `inputs['...']`）；若数据集名形如 E1/E2 也可直接用 `E1`，可直接 `import pandas as pd; df = pd.DataFrame(E1)`。",
    "容器完全断网且零外部文件挂载；numpy/pandas 标量、数组与 DataFrame 会自动转为 JSON，但严禁在 `result` 中留存 NaN 或 Infinity。",
)


def _sanitize_output(val: Any, token: str) -> Any:
    """父进程侧纵深防线：先脱敏密钥再围栏消毒，保持数值/布尔/None 原类型。"""
    if val is None or isinstance(val, (bool, int, float)):
        return val
    if isinstance(val, str):
        red = config.redact_secrets(val, extra=(token,))
        return EXTERNAL_TEXT_FENCE.sanitize_text(red, max_chars=20_000)
    if isinstance(val, list):
        return [_sanitize_output(x, token) for x in val]
    if isinstance(val, dict):
        return {
            EXTERNAL_TEXT_FENCE.sanitize_text(config.redact_secrets(str(k), extra=(token,)), max_chars=200): _sanitize_output(v, token)
            for k, v in val.items()
        }
    return EXTERNAL_TEXT_FENCE.sanitize_text(config.redact_secrets(str(val), extra=(token,)), max_chars=2000)


class DockerSandboxBackend:
    """独立断网科学计算容器（code-sandbox）客户端，实现 SandboxBackend Protocol。"""

    name = BACKEND_NAME

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        packages: tuple[str, ...] | None = None,
        probe_health: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = (base_url or "").strip().rstrip("/")
        self._token = (token or "").strip()
        self._packages: tuple[str, ...] | None = tuple(packages) if packages is not None else None
        self._probe_health = bool(probe_health)
        self._probed = packages is not None
        self._transport = transport

    def _redact(self, text: str) -> str:
        return config.redact_secrets(text, extra=(self._token,))

    def _detect_packages(self) -> tuple[str, ...]:
        if self._packages is not None:
            return self._packages
        if not self._probed and self._probe_health and self._base_url:
            self._probed = True
            try:
                with httpx.Client(
                    timeout=1.5,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self._transport,
                ) as client:
                    resp = client.get(f"{self._base_url}/health")
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and isinstance(data.get("packages"), list):
                        pkgs = tuple(str(p).strip() for p in data["packages"] if str(p).strip())
                        if pkgs:
                            self._packages = pkgs
                            return pkgs
            except Exception:  # noqa: BLE001 health 探测失败不影响能力声明，真正执行时仍严格 fail-closed
                pass
        return _DEFAULT_DOCKER_PACKAGES

    def capabilities(self) -> BackendCapabilities:
        pkgs = self._detect_packages()
        namespaces = dict(_AST_NAMESPACES)
        namespaces["installed_packages"] = pkgs
        return BackendCapabilities(
            name=self.name,
            allows_import=True,
            functions=tuple(sorted(set(_DOCKER_HELPER_FUNCTIONS) | set(pkgs))),
            namespaces=namespaces,
            signatures=dict(_AST_FUNCTION_SIGNATURES),
            syntax_notes=_DOCKER_SYNTAX_NOTES,
            result_channel=(
                "必须将最终结果字典赋给变量 `result`（例如 `result = {'r2': 0.85}`）；"
                "`print(...)` 仅用于调试日志，绝不会作为结果返回。允许 `import` 预装科学计算库。"
            ),
            limits={
                "max_code_chars": MAX_CODE_CHARS,
                "max_timeout_s": MAX_TIMEOUT_S,
                "default_timeout_s": DEFAULT_TIMEOUT_S,
                "max_result_json_chars": MAX_RESULT_JSON_CHARS,
            },
        )

    def execute(
        self,
        code: str,
        inputs: dict[str, list[dict[str, Any]]],
        *,
        timeout_s: float,
    ) -> ExecOutcome:
        t0 = time.monotonic()
        if not self._base_url or not self._token:
            return ExecOutcome(
                ok=False,
                result=None,
                stdout=[],
                error_type="backend",
                error_message="Docker 代码沙盒未配置 TPA_CODE_SANDBOX_URL 或 TPA_SANDBOX_TOKEN（fail-closed，拒绝执行且不降级）",
                error_lineno=None,
                elapsed_s=round(time.monotonic() - t0, 3),
                backend=self.name,
            )

        eff_timeout = max(0.5, min(float(timeout_s), MAX_TIMEOUT_S))
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        payload = {
            "code": code,
            "datasets": inputs,
            "timeout_s": eff_timeout,
            "strict_result": True,
        }

        try:
            with httpx.Client(
                timeout=eff_timeout + 3.0,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                resp = client.post(f"{self._base_url}/execute", headers=headers, json=payload)
        except Exception as e:  # noqa: BLE001 严禁静默降级至本地 AST
            return ExecOutcome(
                ok=False,
                result=None,
                stdout=[],
                error_type="backend",
                error_message=self._redact(f"Docker 代码沙盒不可达或请求失败 ({type(e).__name__}: {e})")[:360],
                error_lineno=None,
                elapsed_s=round(time.monotonic() - t0, 3),
                backend=self.name,
            )

        elapsed = round(time.monotonic() - t0, 3)
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {}

        if resp.status_code != 200 or not isinstance(data, dict):
            detail = ""
            if isinstance(data, dict) and data.get("error"):
                detail = str(data["error"])
            else:
                detail = (resp.text or "")[:200]
            return ExecOutcome(
                ok=False,
                result=None,
                stdout=[],
                error_type="backend",
                error_message=self._redact(f"Docker 代码沙盒返回 HTTP {resp.status_code}: {detail}")[:360],
                error_lineno=None,
                elapsed_s=elapsed,
                backend=self.name,
            )

        raw_stdout = data.get("stdout") if isinstance(data.get("stdout"), list) else []
        safe_stdout = [
            EXTERNAL_TEXT_FENCE.sanitize_text(self._redact(str(ln)), max_chars=300)
            for ln in raw_stdout[:20]
        ]
        backend_name = str(data.get("backend") or self.name)

        if data.get("ok"):
            safe_result = _sanitize_output(data.get("result"), self._token)
            return ExecOutcome(
                ok=True,
                result=safe_result,
                stdout=safe_stdout,
                error_type="",
                error_message="",
                error_lineno=None,
                elapsed_s=elapsed,
                backend=backend_name,
            )

        raw_lineno = data.get("error_lineno")
        lineno = int(raw_lineno) if isinstance(raw_lineno, int) and raw_lineno > 0 else None
        err_msg = EXTERNAL_TEXT_FENCE.sanitize_text(
            self._redact(str(data.get("error") or "Docker 代码沙盒执行失败")),
            max_chars=500,
        )
        return ExecOutcome(
            ok=False,
            result=None,
            stdout=safe_stdout,
            error_type=str(data.get("error_type") or "runtime"),
            error_message=err_msg,
            error_lineno=lineno,
            elapsed_s=elapsed,
            backend=backend_name,
        )
