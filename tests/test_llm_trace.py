"""AI 调用完整输入输出 Markdown 留档(provider.call_openai_json)。

覆盖:反引号围栏自适应、完整输入输出留档且零密钥泄漏、校验重试与自愈记录、
ReadTimeout 失败留档且不重发、daily/repair 分文件、环境变量开关、落盘异常隔离。
"""
import time

import httpx
import pytest

import src.config as config
from src.llm import provider


@pytest.fixture(autouse=True)
def isolated_traces(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SCRATCH", tmp_path)
    monkeypatch.delenv("TPA_LLM_TRACE", raising=False)
    monkeypatch.delenv("TPA_LLM_TRACE_TAG", raising=False)
    yield


def _fake_client_cls(outcomes):
    """按序返回响应对象或抛出异常的假 httpx.Client(支持上下文管理器)。"""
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
            nxt = next(it)
            if isinstance(nxt, BaseException):
                raise nxt
            return _Resp(*nxt)

    return _Client


def _ok_body(content: str, *, reasoning: str = "", pt: int = 100, ct: int = 20):
    msg = {"content": content}
    if reasoning:
        msg["reasoning_content"] = reasoning
    return (
        {
            "choices": [{"message": msg}],
            "usage": {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct},
        },
        200,
    )


def _today_stamp() -> str:
    return time.strftime("%Y%m%d", time.gmtime())


def test_md_fence_adapts_to_embedded_backticks():
    assert provider._md_fence("plain text") == "```"
    assert provider._md_fence("has ```bash\necho hi\n``` inside") == "````"
    assert provider._md_fence("nested ```` fence") == "`````"


def test_writes_full_markdown_trace_without_api_key(monkeypatch):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "daily")
    secret = "sk-super-secret-do-not-log-999"
    fake = _fake_client_cls([
        _ok_body(
            '{"hypothesis": "A_endpoint", "rationale": "深分页 400"}',
            reasoning="先核对速查表再看错误码 400。",
            pt=320,
            ct=45,
        )
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)
    usage = provider.new_usage()

    out = provider.call_openai_json(
        base_url="https://api.z.ai/api/paas/v4",
        api_key=secret,
        model="glm-5.3",
        system_prompt="你是分级器。\n请只输出 JSON。",
        payload={
            "module": "portwatch",
            "business_rules": "# 剧本\n```bash\ncurl https://example.com\n```",
        },
        validator=lambda d: "" if d.get("hypothesis") else "缺 hypothesis",
        usage=usage,
        label="决策点 classify",
    )

    assert out["hypothesis"] == "A_endpoint"
    path = config.llm_traces_dir() / f"llm-daily-{_today_stamp()}.md"
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert "# LLM 调用输入输出记录" in text and "(daily)" in text
    assert "决策点 classify" in text and "`glm-5.3`" in text and "成功" in text
    assert "你是分级器。" in text
    assert "<business_rules>" in text and "curl https://example.com" in text
    assert "````xml" in text                    # 含 ```bash 时围栏自动升 4 个反引号
    assert "先核对速查表再看错误码 400。" in text  # 推理过程留档
    assert '"hypothesis": "A_endpoint"' in text
    assert "prompt=320 / completion=45 / total=365" in text
    assert secret not in text                   # 红线:绝不落盘 API key


def test_records_validation_retry_and_self_correction(monkeypatch):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    fake = _fake_client_cls([
        _ok_body('{"target": "a.py"}', pt=200, ct=10),
        _ok_body('{"target": "a.py", "edits": [{"find": "x", "replace": "y", "why": "z"}]}', pt=250, ct=30),
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)
    usage = provider.new_usage()

    out = provider.call_openai_json(
        base_url="https://api.z.ai/api/paas/v4",
        api_key="sk-test",
        model="glm-5.3-flash",
        system_prompt="改码执行人",
        payload={"target_file": "x = 1"},
        validator=lambda d: "" if d.get("edits") else "缺 edits",
        usage=usage,
        label="code agent",
    )

    assert out["edits"][0]["replace"] == "y"
    path = config.llm_traces_dir() / f"llm-repair-{_today_stamp()}.md"
    text = path.read_text(encoding="utf-8")
    assert "第 1 次尝试" in text and "校验未通过" in text and "缺 edits" in text
    assert "自愈重试反馈" in text
    assert "第 2 次尝试" in text and "成功" in text
    assert "prompt=450 / completion=40 / total=490" in text


def test_records_read_timeout_without_retrying(monkeypatch):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    calls = {"n": 0}

    class _TimeoutClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            calls["n"] += 1
            raise httpx.ReadTimeout("timed out after 300s")

    monkeypatch.setattr(provider.httpx, "Client", _TimeoutClient)
    with pytest.raises(RuntimeError, match=r"第 1/3 次调用失败.*ReadTimeout"):
        provider.call_openai_json(
            base_url="https://api.z.ai/api/paas/v4",
            api_key="sk-secret-timeout",
            model="glm-5.3-flash",
            system_prompt="改码系统提示",
            payload={"target_file": "BIG_SOURCE = 1"},
            validator=lambda _d: "",
            usage=provider.new_usage(),
            label="code agent",
            max_retries=3,
        )

    assert calls["n"] == 1                      # ReadTimeout 仍坚持不重发(降本裁决)
    path = config.llm_traces_dir() / f"llm-repair-{_today_stamp()}.md"
    text = path.read_text(encoding="utf-8")
    assert "失败" in text and "ReadTimeout" in text
    assert "BIG_SOURCE = 1" in text             # 超时失败也能看到发出去的完整 prompt
    assert "sk-secret-timeout" not in text


def test_separates_daily_and_repair_and_appends_within_tag(monkeypatch):
    fake = _fake_client_cls([
        _ok_body('{"k": 1}'),
        _ok_body('{"k": 2}'),
        _ok_body('{"k": 3}'),
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)

    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "daily")
    for idx in (1, 2):
        provider.call_openai_json(
            base_url="https://api.z.ai/api/paas/v4",
            api_key="sk-x",
            model="glm-5.3",
            system_prompt="sys",
            payload={"step": idx},
            validator=lambda _d: "",
            usage=provider.new_usage(),
            label=f"call-{idx}",
        )

    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    provider.call_openai_json(
        base_url="https://api.z.ai/api/paas/v4",
        api_key="sk-x",
        model="glm-5.3-flash",
        system_prompt="sys",
        payload={"step": 3},
        validator=lambda _d: "",
        usage=provider.new_usage(),
        label="call-3",
    )

    daily_path = config.llm_traces_dir() / f"llm-daily-{_today_stamp()}.md"
    repair_path = config.llm_traces_dir() / f"llm-repair-{_today_stamp()}.md"
    daily_text = daily_path.read_text(encoding="utf-8")
    repair_text = repair_path.read_text(encoding="utf-8")
    assert daily_text.count("# LLM 调用输入输出记录") == 1
    assert "call-1" in daily_text and "call-2" in daily_text and "call-3" not in daily_text
    assert "call-3" in repair_text and "call-1" not in repair_text


def test_disabled_via_env_creates_no_file(monkeypatch):
    monkeypatch.setenv("TPA_LLM_TRACE", "0")
    monkeypatch.setattr(provider.httpx, "Client", _fake_client_cls([_ok_body('{"ok": true}')]))

    out = provider.call_openai_json(
        base_url="https://api.z.ai/api/paas/v4",
        api_key="sk-x",
        model="glm-5.3",
        system_prompt="sys",
        payload={"a": 1},
        validator=lambda _d: "",
        usage=provider.new_usage(),
        label="disabled",
    )
    assert out == {"ok": True}
    assert not config.llm_traces_dir().exists()


def test_trace_write_failure_never_breaks_llm_call(monkeypatch):
    monkeypatch.setattr(provider.httpx, "Client", _fake_client_cls([_ok_body('{"ok": 1}')]))
    monkeypatch.setattr(provider, "_write_llm_trace", lambda **_k: (_ for _ in ()).throw(PermissionError("ro")))

    out = provider.call_openai_json(
        base_url="https://api.z.ai/api/paas/v4",
        api_key="sk-x",
        model="glm-5.3",
        system_prompt="sys",
        payload={"a": 1},
        validator=lambda _d: "",
        usage=provider.new_usage(),
        label="resilient",
    )
    assert out == {"ok": 1}


def _fake_stream_client_cls(outcomes, captured_reqs=None):
    """按序模拟 httpx.Client.stream() 的假客户端（支持 SSE 行流、HTTP 错误与 JSON 回退）。"""
    it = iter(outcomes)

    class _StreamResp:
        def __init__(self, *, lines=(), status=200, headers=None, text="", json_body=None, mid_exc=None):
            self._lines = list(lines)
            self.status_code = status
            self.headers = headers if headers is not None else {"content-type": "text/event-stream"}
            self._text = text
            self._json_body = json_body
            self._mid_exc = mid_exc
            self._read_called = False

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            self._read_called = True
            return self._text.encode("utf-8")

        @property
        def text(self):
            if not self._read_called:
                raise httpx.ResponseNotRead()
            return self._text

        def json(self):
            if not self._read_called:
                raise httpx.ResponseNotRead()
            return self._json_body

        def raise_for_status(self):
            if self.status_code >= 400:
                req = httpx.Request("POST", "https://example.invalid/chat/completions")
                raise httpx.HTTPStatusError(f"HTTP {self.status_code}", request=req, response=self)

        def iter_lines(self):
            for ln in self._lines:
                yield ln
            if self._mid_exc is not None:
                raise self._mid_exc

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, **k):
            if captured_reqs is not None:
                captured_reqs.append({"method": method, "url": url, "json": k.get("json")})
            nxt = next(it)
            if isinstance(nxt, BaseException):
                raise nxt
            return _StreamResp(**nxt)

    return _Client


def test_sse_stream_reassembles_reasoning_content_and_final_usage(monkeypatch):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    secret = "sk-stream-secret-888"
    captured = []
    sse_lines = [
        ": keep-alive",
        "",
        'data: {"choices": [{"delta": {"role": "assistant", "reasoning_content": "先检查分页上限"}}]}',
        'data: {"choices": [{"delta": {"reasoning_content": "，将 PAGE_SIZE 从 2000 降至 500。"}}], "usage": {"prompt_tokens": 900, "completion_tokens": 12, "total_tokens": 912}}',
        'data: {"choices": [{"delta": {"content": "{\\"target\\": \\"skills/src-portwatch/collector.py\\","}}]}',
        'data: {"choices": [{"delta": {"content": " \\"edits\\": [{\\"find\\": \\"2000\\", \\"replace\\": \\"500\\", \\"why\\": \\"防深分页 400\\"}]}"}}]}',
        # OpenAI / GLM 常见末尾空 choices 纯 usage 汇总块（累计值，应覆盖前块而非重复相加）
        'data: {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 80, "total_tokens": 980}}',
        "data: [DONE]",
    ]
    monkeypatch.setattr(provider.httpx, "Client", _fake_stream_client_cls([{"lines": sse_lines}], captured))
    usage = provider.new_usage()

    out = provider.call_openai_json(
        base_url="https://api.z.ai/api/paas/v4",
        api_key=secret,
        model="glm-5.3-flash",
        system_prompt="改码执行人",
        payload={"target_file": "PAGE_SIZE = 2000"},
        validator=lambda d: "" if d.get("edits") else "缺 edits",
        usage=usage,
        label="code agent",
        timeout=180.0,
        stream=True,
    )

    assert captured[0]["json"]["stream"] is True
    assert out["edits"][0]["replace"] == "500"
    assert usage == {"prompt_tokens": 900, "completion_tokens": 80, "total_tokens": 980, "calls": 1}
    text = (config.llm_traces_dir() / f"llm-repair-{_today_stamp()}.md").read_text(encoding="utf-8")
    assert "SSE 流式" in text
    assert "先检查分页上限，将 PAGE_SIZE 从 2000 降至 500。" in text
    assert "prompt=900 / completion=80 / total=980" in text
    assert secret not in text


def test_sse_stream_midstream_disconnect_records_partial_and_does_not_retry(monkeypatch):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    captured = []
    sse_lines = [
        'data: {"choices": [{"delta": {"reasoning_content": "已经思考了一半的内容..."}}]}',
        'data: {"choices": [{"delta": {"content": "{\\"target\\": \\"a.py\\""}}]}',
    ]
    fake = _fake_stream_client_cls(
        [{"lines": sse_lines, "mid_exc": httpx.RemoteProtocolError("peer closed connection")}],
        captured,
    )
    monkeypatch.setattr(provider.httpx, "Client", fake)

    with pytest.raises(RuntimeError, match=r"第 1/3 次调用失败.*RemoteProtocolError"):
        provider.call_openai_json(
            base_url="https://api.z.ai/api/paas/v4",
            api_key="sk-secret",
            model="glm-5.3-flash",
            system_prompt="sys",
            payload={"a": 1},
            validator=lambda _d: "",
            usage=provider.new_usage(),
            label="code agent",
            max_retries=3,
            stream=True,
        )

    assert len(captured) == 1  # 已收到数据块后断流不再重发，避免重复计费
    text = (config.llm_traces_dir() / f"llm-repair-{_today_stamp()}.md").read_text(encoding="utf-8")
    assert "已经思考了一半的内容..." in text
    assert "RemoteProtocolError" in text


def test_sse_stream_wall_time_limit_raises_read_timeout_without_retry(monkeypatch):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    captured = []
    # 利用自定义单调时钟触发总墙钟超限，不真 sleep
    ticks = iter([100.0, 100.0, 100.0, 750.0, 750.0, 750.0])
    monkeypatch.setattr(provider.time, "monotonic", lambda: next(ticks, 750.0))
    sse_lines = [
        'data: {"choices": [{"delta": {"reasoning_content": "step1"}}]}',
        'data: {"choices": [{"delta": {"reasoning_content": "step2"}}]}',
    ]
    monkeypatch.setattr(provider.httpx, "Client", _fake_stream_client_cls([{"lines": sse_lines}], captured))

    with pytest.raises(RuntimeError, match=r"第 1/3 次调用失败.*ReadTimeout"):
        provider.call_openai_json(
            base_url="https://api.z.ai/api/paas/v4",
            api_key="sk-secret",
            model="glm-5.3-flash",
            system_prompt="sys",
            payload={"a": 1},
            validator=lambda _d: "",
            usage=provider.new_usage(),
            label="code agent",
            max_retries=3,
            stream=True,
            max_stream_seconds=600.0,
        )

    assert len(captured) == 1


def test_sse_stream_http_error_reads_body_before_raising(monkeypatch):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    monkeypatch.setattr(provider.time, "sleep", lambda _s: None)
    fake = _fake_stream_client_cls([
        {"status": 502, "text": '{"error": "bad gateway"}', "headers": {"content-type": "application/json"}},
        {"lines": ['data: {"choices": [{"delta": {"content": "{\\"ok\\": true}"}}]}', "data: [DONE]"]},
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)

    out = provider.call_openai_json(
        base_url="https://api.z.ai/api/paas/v4",
        api_key="sk-secret",
        model="glm-5.3-flash",
        system_prompt="sys",
        payload={"a": 1},
        validator=lambda _d: "",
        usage=provider.new_usage(),
        label="code agent",
        max_retries=2,
        stream=True,
    )

    assert out == {"ok": True}
    text = (config.llm_traces_dir() / f"llm-repair-{_today_stamp()}.md").read_text(encoding="utf-8")
    assert "HTTP 502" in text and "bad gateway" in text and "第 2 次尝试" in text


def test_sse_stream_falls_back_to_json_response_when_gateway_ignores_stream(monkeypatch):
    body, _ = _ok_body('{"ok": 2}', reasoning="non-stream fallback", pt=50, ct=10)
    fake = _fake_stream_client_cls([
        {"status": 200, "headers": {"content-type": "application/json"}, "json_body": body},
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)
    usage = provider.new_usage()

    out = provider.call_openai_json(
        base_url="https://api.z.ai/api/paas/v4",
        api_key="sk-secret",
        model="glm-5.3-flash",
        system_prompt="sys",
        payload={"a": 1},
        validator=lambda _d: "",
        usage=usage,
        label="fallback",
        stream=True,
    )

    assert out == {"ok": 2}
    assert usage["total_tokens"] == 60


def test_sse_stream_inline_error_chunk_fails_cleanly(monkeypatch):
    fake = _fake_stream_client_cls([
        {"lines": ['data: {"error": {"code": "1113", "message": "insufficient balance"}}']},
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)

    with pytest.raises(RuntimeError, match=r"连续 1 次输出不合法.*insufficient balance"):
        provider.call_openai_json(
            base_url="https://api.z.ai/api/paas/v4",
            api_key="sk-secret",
            model="glm-5.3-flash",
            system_prompt="sys",
            payload={"a": 1},
            validator=lambda _d: "",
            usage=provider.new_usage(),
            label="code agent",
            max_retries=1,
            stream=True,
        )
