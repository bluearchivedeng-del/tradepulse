#!/usr/bin/env python3
"""独立科学计算隔离沙箱 RPC 服务端（运行于断网/零卷/零密钥 code-sandbox 容器）。

安全边界：
  1. 完全自包含（仅使用 Python 标准库实现 HTTP 服务与隔离 worker，容器内不拷贝 src/ 与 runtime/）。
  2. 仅监听容器内部隔离网络 sandbox-net（internal: true，零外网、与 skill-runner 物理隔离）。
  3. /execute 强制 Bearer Token 恒定时间比对鉴权；未设置 TPA_SANDBOX_TOKEN 拒绝启动（fail-closed）。
  4. 每次执行拉起短命 `python3 -I` 隔离子进程，物理剥离 TPA_SANDBOX_TOKEN 及一切宿主密钥环境变量，
     施加 RLIMIT_CPU / RLIMIT_FSIZE 与墙钟超时强杀，并强制 strict_result 唯一结果通道。
"""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Any

BACKEND_NAME = "docker_code_sandbox"
MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_CODE_CHARS = 32_000
MAX_RESULT_JSON_CHARS = 64_000
MAX_STDOUT_LINES = 20
MAX_STDOUT_LINE_CHARS = 300
DEFAULT_TIMEOUT_S = 25.0
MAX_TIMEOUT_S = 45.0
DEFAULT_MAX_CONCURRENCY = 4

_SCIENTIFIC_MODULES: tuple[str, ...] = ("numpy", "pandas", "scipy", "sklearn", "statsmodels")

_SECRET_RES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"([?&]api_key=)[^&\s\"'<>]+", re.I), r"\1[REDACTED]"),
    (re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"'<>]+", re.I), r"\1[REDACTED]"),
    (re.compile(r"(\bBearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(X-Api-Key\s*:\s*)[^\s\"'<>]+", re.I), r"\1[REDACTED]"),
    (re.compile(r"(https?://)([^/\s:@]+):([^/\s:@]+)@"), r"\1[REDACTED]@"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),
)

_WORKER_SCRIPT = r"""
import contextlib
import copy
import datetime
import decimal
import io
import json
import math
import re
import resource
import statistics
import sys
import traceback

MAX_RESULT_JSON_CHARS = 64000
MAX_STDOUT_LINES = 20
MAX_STDOUT_LINE_CHARS = 300
MAX_ITEMS = 50000
MAX_DEPTH = 12
_EID_RE = re.compile(r"^E[1-9]\d*$")


def _to_num(val, default=0.0):
    if val is None or isinstance(val, bool):
        return float(default)
    if isinstance(val, (int, float)):
        f = float(val)
        return float(default) if (math.isnan(f) or math.isinf(f)) else f
    s = str(val).strip().replace(",", "").replace("%", "")
    if not s:
        return float(default)
    try:
        f = float(s)
        return float(default) if (math.isnan(f) or math.isinf(f)) else f
    except ValueError:
        return float(default)


def _clean_nums(values):
    out = []
    for v in values:
        if v is None or isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            f = float(v)
            if not (math.isnan(f) or math.isinf(f)):
                out.append(f)
        else:
            try:
                f = float(v)
                if not (math.isnan(f) or math.isinf(f)):
                    out.append(f)
            except (TypeError, ValueError):
                continue
    return out


def _pct_change(curr, prev):
    if curr is None or prev is None:
        return None
    c, p = float(curr), float(prev)
    if p == 0.0:
        return None
    return (c - p) / p * 100.0


def _ratio(num, den):
    if num is None or den is None:
        return None
    d = float(den)
    if d == 0.0:
        return None
    return float(num) / d


def _cagr(start, end, periods):
    if start is None or end is None or periods is None:
        return None
    s, e, n = float(start), float(end), float(periods)
    if s <= 0.0 or e <= 0.0 or n <= 0.0:
        return None
    return ((e / s) ** (1.0 / n) - 1.0) * 100.0


def _percentile_rank(values, target):
    xs = _clean_nums(values)
    if not xs or target is None:
        return None
    t = float(target)
    return 100.0 * sum(1 for x in xs if x <= t) / len(xs)


def _quantile(values, q):
    xs = sorted(_clean_nums(values))
    qf = float(q)
    if not xs or not (0.0 <= qf <= 1.0):
        return None
    if len(xs) == 1:
        return xs[0]
    pos = qf * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return xs[lo]
    return xs[lo] + (pos - lo) * (xs[hi] - xs[lo])


def _zscore(values, target=None):
    xs = _clean_nums(values)
    if len(xs) < 2:
        return None
    t = xs[-1] if target is None else float(target)
    sd = statistics.stdev(xs)
    if sd == 0.0:
        return 0.0
    return (t - statistics.mean(xs)) / sd


def _corr(xs, ys):
    pairs = []
    for a, b in zip(xs, ys):
        if a is None or b is None or isinstance(a, bool) or isinstance(b, bool):
            continue
        fa, fb = float(a), float(b)
        if math.isfinite(fa) and math.isfinite(fb):
            pairs.append((fa, fb))
    if len(pairs) < 2:
        return None
    ax = [p[0] for p in pairs]
    ay = [p[1] for p in pairs]
    if statistics.pstdev(ax) == 0.0 or statistics.pstdev(ay) == 0.0:
        return None
    return statistics.correlation(ax, ay)


def _ols_slope(xs, ys):
    pairs = []
    for a, b in zip(xs, ys):
        if a is None or b is None or isinstance(a, bool) or isinstance(b, bool):
            continue
        fa, fb = float(a), float(b)
        if math.isfinite(fa) and math.isfinite(fb):
            pairs.append((fa, fb))
    if len(pairs) < 2:
        return None
    ax = [p[0] for p in pairs]
    ay = [p[1] for p in pairs]
    if statistics.pstdev(ax) == 0.0:
        return None
    lr = statistics.linear_regression(ax, ay)
    return {"slope": lr.slope, "intercept": lr.intercept}


def _normalize(val, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("返回结构嵌套层级过深")
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            raise ValueError("计算结果包含非有限浮点数 (NaN/Inf)")
        return val
    if isinstance(val, str):
        return val if len(val) <= 20000 else (val[:19985] + "...[truncated]")
    if isinstance(val, decimal.Decimal):
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            raise ValueError("计算结果包含非有限 Decimal (NaN/Inf)")
        return f
    if isinstance(val, (datetime.datetime, datetime.date)):
        return val.isoformat()

    # 兼容 numpy / pandas 对象（无需在无科学库环境中强依赖 import）
    mod_name = getattr(type(val), "__module__", "") or ""
    if mod_name.startswith("numpy"):
        if hasattr(val, "ndim") and getattr(val, "ndim", 0) == 0 and hasattr(val, "item"):
            return _normalize(val.item(), depth + 1)
        if hasattr(val, "tolist"):
            return _normalize(val.tolist(), depth + 1)
        if hasattr(val, "item"):
            return _normalize(val.item(), depth + 1)
    if mod_name.startswith("pandas"):
        if hasattr(val, "columns") and hasattr(val, "to_dict"):
            if len(val) > 5000:
                raise ValueError(f"DataFrame 返回行数超限 ({len(val)} > 5000)")
            return _normalize(val.to_dict(orient="records"), depth + 1)
        if hasattr(val, "tolist"):
            return _normalize(val.tolist(), depth + 1)
        if hasattr(val, "isoformat"):
            return val.isoformat()

    if isinstance(val, dict):
        if len(val) > MAX_ITEMS:
            raise ValueError(f"返回字典键数量超限 ({len(val)} > {MAX_ITEMS})")
        out = {}
        for k, v in val.items():
            out[str(k)] = _normalize(v, depth + 1)
        return out
    if isinstance(val, (list, tuple, set)):
        if len(val) > MAX_ITEMS:
            raise ValueError(f"返回序列长度超限 ({len(val)} > {MAX_ITEMS})")
        return [_normalize(x, depth + 1) for x in val]
    if hasattr(val, "item") and callable(val.item):
        try:
            return _normalize(val.item(), depth + 1)
        except Exception:
            pass
    raise TypeError(f"result 包含不可 JSON 序列化的类型: {type(val).__name__}")


def _extract_calc_lineno(exc):
    tb = exc.__traceback__
    lineno = None
    for frame in traceback.extract_tb(tb):
        if frame.filename == "<calc>":
            lineno = frame.lineno
    return lineno


def _run():
    real_out = sys.__stdout__
    raw = sys.stdin.read()
    payload = json.loads(raw)
    code = str(payload.get("code") or "")
    datasets = payload.get("datasets") or {}
    strict_result = bool(payload.get("strict_result", True))
    cpu_limit = max(1, min(int(payload.get("cpu_limit_s", 26)), 50))

    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit + 1))
    except (OSError, ValueError):
        pass
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
    except (OSError, ValueError):
        pass

    ds_copy = copy.deepcopy(datasets) if isinstance(datasets, dict) else {}
    env = {
        "__name__": "__main__",
        "datasets": ds_copy,
        "math": math,
        "statistics": statistics,
        "pct_change": _pct_change,
        "ratio": _ratio,
        "cagr": _cagr,
        "to_num": _to_num,
        "percentile_rank": _percentile_rank,
        "quantile": _quantile,
        "zscore": _zscore,
        "corr": _corr,
        "ols_slope": _ols_slope,
        "mean": lambda xs: statistics.mean(_clean_nums(xs)),
        "median": lambda xs: statistics.median(_clean_nums(xs)),
        "stdev": lambda xs: statistics.stdev(_clean_nums(xs)),
        "pstdev": lambda xs: statistics.pstdev(_clean_nums(xs)),
        "variance": lambda xs: statistics.variance(_clean_nums(xs)),
        "quantiles": lambda xs, n=4: statistics.quantiles(_clean_nums(xs), n=n),
        "correlation": _corr,
    }
    for k, v in ds_copy.items():
        ks = str(k)
        if _EID_RE.match(ks) or (ks.isidentifier() and not ks.startswith("_") and ks not in env):
            env[ks] = v

    buf_out = io.StringIO()
    resp = {"ok": False, "backend": "docker_code_sandbox"}

    try:
        compiled = compile(code, "<calc>", "exec")
    except SyntaxError as e:
        resp.update({
            "error_type": "syntax",
            "error": f"SyntaxError: {e.msg}",
            "error_lineno": e.lineno if isinstance(e.lineno, int) and e.lineno > 0 else None,
            "stdout": [],
        })
        real_out.write(json.dumps(resp, ensure_ascii=False))
        return

    try:
        with contextlib.redirect_stdout(buf_out):
            exec(compiled, env, env)
    except MemoryError:
        resp.update({
            "error_type": "limit",
            "error": "MemoryError: 脚本超出容器内存上限",
            "error_lineno": None,
        })
    except RecursionError:
        resp.update({
            "error_type": "limit",
            "error": "RecursionError: 递归深度超限",
            "error_lineno": None,
        })
    except BaseException as e:
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            resp.update({
                "error_type": "runtime",
                "error": f"{type(e).__name__}: 脚本主动终止 ({e})",
                "error_lineno": _extract_calc_lineno(e),
            })
        else:
            resp.update({
                "error_type": "runtime",
                "error": f"{type(e).__name__}: {e}",
                "error_lineno": _extract_calc_lineno(e),
            })
    else:
        raw_res = env.get("result")
        if strict_result and ("result" not in env or raw_res is None):
            resp.update({
                "error_type": "runtime",
                "error": "脚本未将最终结果赋给变量 result（strict_result 模式禁用 print/表达式兜底）",
                "error_lineno": None,
            })
        else:
            try:
                norm_res = _normalize(raw_res)
                encoded = json.dumps(norm_res, ensure_ascii=False, allow_nan=False)
                if len(encoded) > MAX_RESULT_JSON_CHARS:
                    resp.update({
                        "error_type": "limit",
                        "error": f"result 序列化结果超限 ({len(encoded)} > {MAX_RESULT_JSON_CHARS} 字符)",
                        "error_lineno": None,
                    })
                else:
                    resp.update({"ok": True, "result": norm_res})
            except Exception as ne:
                resp.update({
                    "error_type": "runtime",
                    "error": f"{type(ne).__name__}: {ne}",
                    "error_lineno": None,
                })

    raw_lines = buf_out.getvalue().splitlines()
    resp["stdout"] = [ln[:MAX_STDOUT_LINE_CHARS] for ln in raw_lines[:MAX_STDOUT_LINES]]
    real_out.write(json.dumps(resp, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    _run()
"""


def _redact(text: str, extra: tuple[str, ...] = ()) -> str:
    if not text:
        return ""
    out = text
    for name in ("TPA_SANDBOX_TOKEN", "TPA_RUNNER_TOKEN", "DEEPSEEK_API_KEY", "FAS_API_KEY", "GH_TOKEN", "GITHUB_TOKEN"):
        val = os.environ.get(name, "").strip()
        if val and len(val) >= 6 and val != "DEMO_KEY" and val in out:
            out = out.replace(val, "[REDACTED]")
    for sec in extra:
        if sec and len(sec) >= 6 and sec in out:
            out = out.replace(sec, "[REDACTED]")
    for pat, repl in _SECRET_RES:
        out = pat.sub(repl, out)
    return out


def detect_installed_packages() -> list[str]:
    """零导入开销探测沙盒中已安装的科学计算库。"""
    found: list[str] = []
    for mod in _SCIENTIFIC_MODULES:
        try:
            if importlib.util.find_spec(mod) is not None:
                found.append(mod)
        except (ImportError, ValueError):
            continue
    return found


def build_worker_env() -> dict[str, str]:
    """最小白名单 worker 环境变量：彻底剥离 TPA_SANDBOX_TOKEN 与一切宿主密钥，单线程 BLAS 防超限。"""
    return {
        "HOME": "/tmp",
        "TMPDIR": "/tmp",
        "MPLCONFIGDIR": "/tmp/matplotlib",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "LOKY_MAX_CPU_COUNT": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
    }


class CodeSandboxEngine:
    """隔离代码沙箱执行引擎（线程安全，带并发信号量与 fail-closed Token 鉴权）。"""

    def __init__(
        self,
        *,
        token: str,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        packages: list[str] | None = None,
    ) -> None:
        if not token or not token.strip():
            raise ValueError("TPA_SANDBOX_TOKEN 不可为空（fail-closed）")
        self.token = token.strip()
        self.packages = list(packages) if packages is not None else detect_installed_packages()
        self._sem = threading.Semaphore(max(1, int(max_concurrency)))

    def verify_auth(self, auth_header: str) -> bool:
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        return hmac.compare_digest(auth_header[7:].strip(), self.token)

    def health_payload(self) -> dict[str, Any]:
        return {
            "ok": True,
            "backend": BACKEND_NAME,
            "packages": list(self.packages),
            "limits": {
                "max_code_chars": MAX_CODE_CHARS,
                "max_timeout_s": MAX_TIMEOUT_S,
                "default_timeout_s": DEFAULT_TIMEOUT_S,
                "max_result_json_chars": MAX_RESULT_JSON_CHARS,
            },
        }

    def handle_execute(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        code = body.get("code")
        if not isinstance(code, str) or not code.strip():
            return 400, {"ok": False, "error_type": "syntax", "error": "缺少非空 code 参数", "backend": BACKEND_NAME}
        if len(code) > MAX_CODE_CHARS:
            return 400, {
                "ok": False,
                "error_type": "limit",
                "error": f"脚本长度超限 ({len(code)} > {MAX_CODE_CHARS} 字符)",
                "backend": BACKEND_NAME,
            }

        datasets = body.get("datasets")
        if datasets is None:
            datasets = {}
        if not isinstance(datasets, dict):
            return 400, {"ok": False, "error_type": "runtime", "error": "datasets 必须为 JSON 对象", "backend": BACKEND_NAME}

        raw_to = body.get("timeout_s", DEFAULT_TIMEOUT_S)
        try:
            timeout_s = max(0.5, min(float(raw_to), MAX_TIMEOUT_S))
        except (TypeError, ValueError):
            return 400, {"ok": False, "error_type": "runtime", "error": f"非法 timeout_s: {raw_to!r}", "backend": BACKEND_NAME}

        strict_result = bool(body.get("strict_result", True))
        worker_payload = json.dumps(
            {
                "code": code,
                "datasets": datasets,
                "strict_result": strict_result,
                "cpu_limit_s": max(1, int(timeout_s) + 1),
            },
            ensure_ascii=False,
        ).encode("utf-8")

        t0 = time.monotonic()
        with self._sem:
            try:
                proc = subprocess.run(
                    [sys.executable, "-I", "-c", _WORKER_SCRIPT],
                    input=worker_payload,
                    capture_output=True,
                    timeout=timeout_s,
                    env=build_worker_env(),
                    cwd="/tmp",
                )
            except subprocess.TimeoutExpired:
                return 200, {
                    "ok": False,
                    "error_type": "timeout",
                    "error": f"沙盒计算超时 ({timeout_s:.1f}s)，已强杀 worker 进程",
                    "error_lineno": None,
                    "stdout": [],
                    "elapsed_s": round(time.monotonic() - t0, 3),
                    "backend": BACKEND_NAME,
                }
            except OSError as e:
                return 500, {
                    "ok": False,
                    "error_type": "backend",
                    "error": _redact(f"worker 启动失败: {type(e).__name__}: {e}", extra=(self.token,))[:300],
                    "error_lineno": None,
                    "stdout": [],
                    "elapsed_s": round(time.monotonic() - t0, 3),
                    "backend": BACKEND_NAME,
                }

        elapsed = round(time.monotonic() - t0, 3)
        raw_out = (proc.stdout or b"").decode("utf-8", "replace").strip()
        raw_err = (proc.stderr or b"").decode("utf-8", "replace").strip()

        if raw_out:
            try:
                parsed = json.loads(raw_out)
                if isinstance(parsed, dict):
                    parsed.setdefault("backend", BACKEND_NAME)
                    parsed["elapsed_s"] = elapsed
                    if parsed.get("error"):
                        parsed["error"] = _redact(str(parsed["error"]), extra=(self.token,))[:600]
                    if isinstance(parsed.get("stdout"), list):
                        parsed["stdout"] = [
                            _redact(str(ln), extra=(self.token,))[:MAX_STDOUT_LINE_CHARS]
                            for ln in parsed["stdout"][:MAX_STDOUT_LINES]
                        ]
                    return 200, parsed
            except ValueError:
                pass

        # worker 异常崩溃（例如容器 OOMKilled 或 SIGXCPU 强杀）
        if proc.returncode in (-9, 137):
            err_msg = "沙盒计算进程被系统终止（可能触发容器内存上限 OOM）"
            err_type = "limit"
        elif proc.returncode in (-24, 152):
            err_msg = f"沙盒计算超出 CPU 时间上限 ({int(timeout_s) + 1}s)"
            err_type = "timeout"
        else:
            tail = _redact(raw_err or raw_out, extra=(self.token,))[:300]
            err_msg = f"worker 异常退出 (code={proc.returncode}): {tail}" if tail else f"worker 异常退出 (code={proc.returncode})"
            err_type = "runtime"
        return 200, {
            "ok": False,
            "error_type": err_type,
            "error": err_msg,
            "error_lineno": None,
            "stdout": [],
            "elapsed_s": elapsed,
            "backend": BACKEND_NAME,
        }


def create_server(
    host: str,
    port: int,
    *,
    token: str,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    packages: list[str] | None = None,
) -> ThreadingHTTPServer:
    """构造内网纯标准库 ThreadingHTTPServer（支持单测绑定 127.0.0.1:0）。"""
    engine = CodeSandboxEngine(token=token, max_concurrency=max_concurrency, packages=packages)

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[code-sandbox] {self.address_string()} - {fmt % args}\n")

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> tuple[int, dict[str, Any] | None]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return 400, None
            if length < 0:
                return 400, None
            if length > MAX_BODY_BYTES:
                return 413, None
            raw = self.rfile.read(length) if length else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return 400, None
            return (200, parsed) if isinstance(parsed, dict) else (400, None)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send_json(200, engine.health_payload())
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not engine.verify_auth(self.headers.get("Authorization", "")):
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            if self.path != "/execute":
                self._send_json(404, {"ok": False, "error": "not found"})
                return
            status, body = self._read_json()
            if status != 200 or body is None:
                self._send_json(status, {"ok": False, "error": "payload too large" if status == 413 else "invalid json body"})
                return
            try:
                code, resp = engine.handle_execute(body)
            except Exception as e:  # noqa: BLE001
                code, resp = 500, {
                    "ok": False,
                    "error_type": "backend",
                    "error": _redact(f"{type(e).__name__}: {e}", extra=(engine.token,))[:200],
                    "backend": BACKEND_NAME,
                }
            self._send_json(code, resp)

    server = ThreadingHTTPServer((host, port), _Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    ap = argparse.ArgumentParser(description="tradepulse 独立断网代码计算沙箱（内网 RPC）")
    ap.add_argument("--host", default="0.0.0.0", help="绑定地址（默认 0.0.0.0，仅 sandbox-net 可达）")
    ap.add_argument("--port", type=int, default=8766, help="监听端口（默认 8766）")
    args = ap.parse_args()

    token = os.environ.get("TPA_SANDBOX_TOKEN", "").strip()
    if not token:
        sys.stderr.write("[code-sandbox] 错误: 必须设置非空 TPA_SANDBOX_TOKEN 环境变量（fail-closed）\n")
        sys.exit(2)

    srv = create_server(args.host, args.port, token=token)
    pkgs = detect_installed_packages()
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    print(
        f"[code-sandbox] 已启动 http://{args.host}:{args.port}（科学库: {', '.join(pkgs) if pkgs else 'stdlib-only'}）",
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
