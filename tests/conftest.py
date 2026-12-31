"""pytest 共享夹具与运行时路径初始化（单文件与全量运行通用）。"""
import importlib.util
from pathlib import Path
import sys

import httpx
import pytest

import src.config as config

REPO_ROOT = Path(__file__).resolve().parents[1]
_LOCAL_RUNTIME = REPO_ROOT / "runtime"
RUNTIME_ROOT = _LOCAL_RUNTIME if _LOCAL_RUNTIME.exists() else config.TP_ROOT

if str(RUNTIME_ROOT) not in sys.path:
    sys.path.insert(0, str(RUNTIME_ROOT))


@pytest.fixture(autouse=True)
def _isolate_langfuse_env(monkeypatch):
    """全局隔离本地 .env 中的 Langfuse 配置，避免单测误初始化真实 SDK、派生导出线程或污染看板。"""
    for var in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    lf_mod = sys.modules.get("src.observability.langfuse")
    if lf_mod is not None:
        lf_mod.reset_client()
    yield
    lf_mod = sys.modules.get("src.observability.langfuse")
    if lf_mod is not None:
        lf_mod.reset_client()


@pytest.fixture
def runtime_root() -> Path:
    return RUNTIME_ROOT


@pytest.fixture
def ensure_console_path(runtime_root) -> str:
    """将 tp-console 注入 sys.path（控制台 sections 测试按名显式请求，避免全局注入遮蔽他模块）。"""
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)
    return console_dir


@pytest.fixture
def isolated_store(tmp_path, monkeypatch):
    """隔离 scratch 目录（含 reports / llm-traces / recent_failures.json），避免污染工作区。"""
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    return tmp_path


@pytest.fixture(scope="session")
def code_sandbox_backend():
    """启动本地进程内隔离 code-sandbox RPC 服务端，返回真实 DockerSandboxBackend（免 Docker 守护进程）。"""
    import threading

    from src.codeagent import DockerSandboxBackend, sandbox_server

    token = "tok-pytest-code-sandbox-secret-123456"
    srv = sandbox_server.create_server("127.0.0.1", 0, token=token)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield DockerSandboxBackend(base_url=f"http://127.0.0.1:{port}", token=token)
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture
def load_skill_runner():
    """按路径装载 runtime/tools/skill_runner.py（纯标准库隔离执行沙箱）。"""
    def _load(mod_name: str = "tp_skill_runner_test_mod"):
        spec = importlib.util.spec_from_file_location(
            mod_name, RUNTIME_ROOT / "tools" / "skill_runner.py",
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    return _load


@pytest.fixture
def load_reality_console():
    """按路径装载 reality_console.py 并返回 (tp.db, reality_console 模块)。"""
    def _load(mod_name: str = "rc_test_mod"):
        from tp import db

        spec = importlib.util.spec_from_file_location(
            mod_name, RUNTIME_ROOT / "skills" / "tp-console" / "reality_console.py",
        )
        rc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rc)
        return db, rc

    return _load


@pytest.fixture
def fake_httpx_client():
    """构造按序返回响应或抛异常的假 httpx.Client 工厂（可选记录请求载荷与调用次数）。"""
    def _factory(outcomes, *, sent_payloads=None, calls=None):
        it = iter(outcomes)

        class _Resp:
            def __init__(self, body, status=200, text=""):
                self._body = body
                self.status_code = status
                self.text = text

            def raise_for_status(self):
                if self.status_code >= 400:
                    req = httpx.Request("POST", "https://example.invalid/chat/completions")
                    raise httpx.HTTPStatusError(f"HTTP {self.status_code}", request=req, response=self)

            def json(self):
                return self._body

        class _Client:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def post(self, *a, **k):
                if calls is not None:
                    calls["n"] = calls.get("n", 0) + 1
                if sent_payloads is not None and k.get("json") is not None:
                    sent_payloads.append(dict(k["json"]))
                nxt = next(it)
                if isinstance(nxt, BaseException):
                    raise nxt
                return _Resp(*nxt)

        return _Client

    return _factory
