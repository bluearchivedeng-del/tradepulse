"""pytest 共享夹具与患者侧路径初始化（单文件与全量运行通用）。"""
import importlib.util
from pathlib import Path
import sys

import httpx
import pytest

import src.config as config
from src.tools import incident_store

REPO_ROOT = Path(__file__).resolve().parents[1]
_LOCAL_PATIENT = REPO_ROOT / "patient"
PATIENT_ROOT = _LOCAL_PATIENT if _LOCAL_PATIENT.exists() else config.TP_ROOT

if str(PATIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(PATIENT_ROOT))


@pytest.fixture
def patient_root() -> Path:
    return PATIENT_ROOT


@pytest.fixture
def isolated_store(tmp_path, monkeypatch):
    """隔离事件存储与 scratch 目录，避免污染仓内 scratch/incidents.db。"""
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.setattr(incident_store, "_CONN", None)
    return tmp_path


@pytest.fixture
def load_reality_console():
    """按路径装载 reality_console.py 并返回 (tp.db, reality_console 模块)。"""
    def _load(mod_name: str = "rc_test_mod"):
        from tp import db

        spec = importlib.util.spec_from_file_location(
            mod_name, PATIENT_ROOT / "skills" / "tp-console" / "reality_console.py",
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
