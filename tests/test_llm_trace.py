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


def _call_json(**overrides):
    kw = {
        "base_url": "https://api.z.ai/api/paas/v4",
        "api_key": "sk-x",
        "model": "glm-5.3",
        "system_prompt": "sys",
        "payload": {"a": 1},
        "validator": lambda _d: "",
        "usage": provider.new_usage(),
        "label": "test",
    }
    kw.update(overrides)
    return provider.call_openai_json(**kw)


def test_writes_full_markdown_trace_without_api_key(monkeypatch, fake_httpx_client):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "daily")
    secret = "sk-super-secret-do-not-log-999"
    fake = fake_httpx_client([
        _ok_body(
            '{"hypothesis": "A_endpoint", "rationale": "深分页 400"}',
            reasoning="先核对速查表再看错误码 400。",
            pt=320,
            ct=45,
        )
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)
    usage = provider.new_usage()

    out = _call_json(
        api_key=secret,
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


def test_records_validation_retry_and_self_correction(monkeypatch, fake_httpx_client):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    fake = fake_httpx_client([
        _ok_body('{"target": "a.py"}', pt=200, ct=10),
        _ok_body('{"target": "a.py", "edits": [{"find": "x", "replace": "y", "why": "z"}]}', pt=250, ct=30),
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)
    usage = provider.new_usage()

    out = _call_json(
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


def test_records_read_timeout_without_retrying(monkeypatch, fake_httpx_client):
    monkeypatch.setenv("TPA_LLM_TRACE_TAG", "repair")
    calls = {"n": 0}
    monkeypatch.setattr(
        provider.httpx,
        "Client",
        fake_httpx_client([httpx.ReadTimeout("timed out after 300s")] * 3, calls=calls),
    )
    with pytest.raises(RuntimeError, match=r"第 1/3 次调用失败.*ReadTimeout"):
        _call_json(
            api_key="sk-secret-timeout",
            model="glm-5.3-flash",
            system_prompt="改码系统提示",
            payload={"target_file": "BIG_SOURCE = 1"},
            label="code agent",
            max_retries=3,
        )

    assert calls["n"] == 1                      # ReadTimeout 仍坚持不重发(降本裁决)
    path = config.llm_traces_dir() / f"llm-repair-{_today_stamp()}.md"
    text = path.read_text(encoding="utf-8")
    assert "失败" in text and "ReadTimeout" in text
    assert "BIG_SOURCE = 1" in text             # 超时失败也能看到发出去的完整 prompt
    assert "sk-secret-timeout" not in text


def test_disabled_via_env_creates_no_file(monkeypatch, fake_httpx_client):
    monkeypatch.setenv("TPA_LLM_TRACE", "0")
    monkeypatch.setattr(provider.httpx, "Client", fake_httpx_client([_ok_body('{"ok": true}')]))

    out = _call_json(label="disabled")
    assert out == {"ok": True}
    assert not config.llm_traces_dir().exists()


def test_trace_write_failure_never_breaks_llm_call(monkeypatch, fake_httpx_client):
    monkeypatch.setattr(provider.httpx, "Client", fake_httpx_client([_ok_body('{"ok": 1}')]))
    monkeypatch.setattr(provider, "_write_llm_trace", lambda **_k: (_ for _ in ()).throw(PermissionError("ro")))

    out = _call_json(label="resilient")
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

    out = _call_json(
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
        _call_json(
            api_key="sk-secret",
            model="glm-5.3-flash",
            label="code agent",
            max_retries=3,
            stream=True,
        )

    assert len(captured) == 1  # 已收到数据块后断流不再重发，避免重复计费
    text = (config.llm_traces_dir() / f"llm-repair-{_today_stamp()}.md").read_text(encoding="utf-8")
    assert "已经思考了一半的内容..." in text
    assert "RemoteProtocolError" in text


def test_sse_stream_falls_back_to_json_response_when_gateway_ignores_stream(monkeypatch):
    body, _ = _ok_body('{"ok": 2}', reasoning="non-stream fallback", pt=50, ct=10)
    fake = _fake_stream_client_cls([
        {"status": 200, "headers": {"content-type": "application/json"}, "json_body": body},
    ])
    monkeypatch.setattr(provider.httpx, "Client", fake)
    usage = provider.new_usage()

    out = _call_json(
        api_key="sk-secret",
        model="glm-5.3-flash",
        usage=usage,
        label="fallback",
        stream=True,
    )

    assert out == {"ok": 2}
    assert usage["total_tokens"] == 60


def test_parse_error_on_http_200_still_preserves_usage_accounting(monkeypatch, fake_httpx_client):
    """HTTP 200 返回了 usage 但正文结构异常(如 content=None)时，仍须如实计入 Token 账单。"""
    provider.reset_session_usage()
    bad_body = (
        {
            "choices": [{"message": {"content": None}}],
            "usage": {"prompt_tokens": 210, "completion_tokens": 40, "total_tokens": 250},
        },
        200,
    )
    ok_body = _ok_body('{"ok": true}', pt=220, ct=30)
    monkeypatch.setattr(provider.httpx, "Client", fake_httpx_client([bad_body, ok_body]))
    usage = provider.new_usage()

    out = _call_json(usage=usage, label="parse_usage_guard", max_retries=2)
    assert out == {"ok": True}
    # 第 1 次解析失败消耗的 250 + 第 2 次成功的 250 = 500，calls=2
    assert usage == {"prompt_tokens": 430, "completion_tokens": 70, "total_tokens": 500, "calls": 2}
    sess_usage = provider.get_session_usage()
    assert sess_usage["total_tokens"] == 500 and sess_usage["calls"] == 2


def test_call_openai_json_recovers_from_empty_content_and_lifts_max_tokens(monkeypatch):
    """思考模型在 max_tokens 上限内耗尽思考链返回空正文时，重试须自动解除上限并注入精简提示。"""
    captured = []
    outcomes = [
        {
            "lines": [
                'data: {"choices": [{"delta": {"reasoning_content": "长思考把 4096 用光了..."}}]}',
                'data: {"choices": [], "usage": {"prompt_tokens": 300, "completion_tokens": 4096, "total_tokens": 4396}}',
                "data: [DONE]",
            ]
        },
        {
            "lines": [
                'data: {"choices": [{"delta": {"reasoning_content": "精简思考"}}]}',
                'data: {"choices": [{"delta": {"content": "{\\"verdict\\": \\"pass\\", \\"feedback\\": [], \\"summary\\": \\"ok\\"}"}}]}',
                'data: {"choices": [], "usage": {"prompt_tokens": 340, "completion_tokens": 60, "total_tokens": 400}}',
                "data: [DONE]",
            ]
        },
    ]
    monkeypatch.setattr(provider.httpx, "Client", _fake_stream_client_cls(outcomes, captured))
    usage = provider.new_usage()

    out = _call_json(
        usage=usage,
        label="critic_empty_recovery",
        stream=True,
        max_tokens=4096,
        max_retries=3,
    )
    assert out["verdict"] == "pass"
    assert len(captured) == 2
    assert captured[0]["json"]["max_tokens"] == 4096
    assert "max_tokens" not in captured[1]["json"]
    assert "思考过程耗尽" in captured[1]["json"]["messages"][-1]["content"]
    assert usage["calls"] == 2 and usage["total_tokens"] == 4796


def test_call_openai_tools_adaptive_reasoning_content_passthrough_and_400_fallback(monkeypatch, fake_httpx_client):
    """验证交错思考自适应两层机制：
    1. 非思考模型不写入 reasoning_content；思考模型原样透传；
    2. 网关对输入 reasoning_content 报 HTTP 400 时自动剥离重试并按 (base_url, model) 进程内记忆；
    3. 后续对同目标直接跳过 reasoning_content（不再撞 400），而另一支持模型不受影响。
    """
    provider.reset_reasoning_input_cache()
    try:
        # 1. build_assistant_tool_message 按是否有思考内容自适应写入
        tc = [{"id": "c1", "type": "function", "function": {"name": "query_db", "arguments": "{}"}}]
        m_plain = provider.build_assistant_tool_message({"content": "", "reasoning": ""}, tc)
        assert "reasoning_content" not in m_plain

        m_think = provider.build_assistant_tool_message({"content": "", "reasoning": "先查 freight_daily 枚举"}, tc)
        assert m_think["reasoning_content"] == "先查 freight_daily 枚举"

        msgs_with_reasoning = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "q"},
            m_think,
            {"role": "tool", "tool_call_id": "c1", "name": "query_db", "content": '{"ok": true}'},
        ]

        # 2. 支持交错思考的网关 -> 原样透传 reasoning_content
        sent_ok: list[dict] = []
        fake_ok = fake_httpx_client(
            [_ok_body("done", reasoning="继续推理", pt=120, ct=30)],
            sent_payloads=sent_ok,
        )
        monkeypatch.setattr(provider.httpx, "Client", fake_ok)
        res1 = provider.call_openai_tools(
            base_url="https://api.deepseek.com",
            api_key="sk-test",
            model="deepseek-reasoner",
            messages=msgs_with_reasoning,
            tools=[],
            usage=provider.new_usage(),
            label="interleaved_ok",
        )
        assert res1["content"] == "done"
        assert sent_ok[0]["messages"][2]["reasoning_content"] == "先查 freight_daily 枚举"

        # 3. 拒收输入 reasoning_content 的旧网关 -> 首次 400 自动剥离重试成功并记住该 (base_url, model)
        sent_fb: list[dict] = []
        fake_fb = fake_httpx_client(
            [
                ({"error": "unknown field reasoning_content"}, 400, "unknown field reasoning_content"),
                _ok_body("fallback_ok", pt=100, ct=20),
                _ok_body("cached_ok", pt=100, ct=20),
            ],
            sent_payloads=sent_fb,
        )
        monkeypatch.setattr(provider.httpx, "Client", fake_fb)
        res2 = provider.call_openai_tools(
            base_url="https://legacy.proxy.invalid/v1",
            api_key="sk-test",
            model="legacy-thinker",
            messages=msgs_with_reasoning,
            tools=[],
            usage=provider.new_usage(),
            label="interleaved_400_fallback",
        )
        assert res2["content"] == "fallback_ok"
        assert "reasoning_content" in sent_fb[0]["messages"][2]
        assert "reasoning_content" not in sent_fb[1]["messages"][2]
        # 原始调用方 messages 未被原地破坏
        assert "reasoning_content" in msgs_with_reasoning[2]

        # 4. 对同一拒收目标的第二次调用：直接命中进程内记忆，1 次请求直接剥离发送（不再撞 400）
        res3 = provider.call_openai_tools(
            base_url="https://legacy.proxy.invalid/v1",
            api_key="sk-test",
            model="legacy-thinker",
            messages=msgs_with_reasoning,
            tools=[],
            usage=provider.new_usage(),
            label="interleaved_cached_skip",
        )
        assert res3["content"] == "cached_ok"
        assert len(sent_fb) == 3
        assert "reasoning_content" not in sent_fb[2]["messages"][2]

        # 5. 其他模型不受缓存影响，仍正常透传 reasoning_content
        sent_other: list[dict] = []
        monkeypatch.setattr(
            provider.httpx,
            "Client",
            fake_httpx_client([_ok_body("still_ok")], sent_payloads=sent_other),
        )
        provider.call_openai_tools(
            base_url="https://api.deepseek.com",
            api_key="sk-test",
            model="deepseek-reasoner",
            messages=msgs_with_reasoning,
            tools=[],
            usage=provider.new_usage(),
            label="interleaved_other_model",
        )
        assert sent_other[0]["messages"][2]["reasoning_content"] == "先查 freight_daily 枚举"
    finally:
        provider.reset_reasoning_input_cache()


def test_adaptive_thinking_extraction_across_protocols_and_non_thinking_models(
    monkeypatch, fake_httpx_client,
):
    """验证统一 LLM 层按响应自适应识别思考与非思考模型：
    1. inline `<think>...</think>`（非流式与 SSE 流式）：剥离标签后 JSON 正常解析，思考原文原封不动保留；
    2. `reasoning` 字段（OpenRouter/Ollama 等网关）：原样捕获；
    3. 非思考模型 & 空白 `<think>\\n\\n</think>`：不误存思考内容（`has_reasoning=False`）；
    4. 正文字符串内部提及 `<think>`（非开头）：绝不误剥；
    5. 开头未闭合 `<think>` 截断：自动归入思考并触发空正文提额重试；
    6. `call_openai_tools` 同样支持 `<think>` 与 `reasoning` 字段剥离保留。
    """
    # 1. 非流式 inline <think>...</think> + JSON
    think_raw = "先看曼德海峡通行量\n  再核查 BDI/BDTI 运价与乌债"
    meta_inline: dict = {}
    monkeypatch.setattr(
        provider.httpx,
        "Client",
        fake_httpx_client([
            _ok_body(f"<think>\n{think_raw}\n</think>\n{{\"sub_questions\": [\"q1\"], \"selected_skills\": []}}"),
        ]),
    )
    out1 = _call_json(label="inline_think", meta_out=meta_inline)
    assert out1 == {"sub_questions": ["q1"], "selected_skills": []}
    assert meta_inline == {"reasoning": think_raw, "has_reasoning": True}
    trace_txt = (config.llm_traces_dir() / f"llm-local-{_today_stamp()}.md").read_text(encoding="utf-8")
    assert "思考过程（reasoning_content）" in trace_txt and think_raw in trace_txt

    # 2. SSE 流式 inline <think>...</think> 跨 chunk 拼装
    sse_think = [
        'data: {"choices": [{"delta": {"content": "<think>\\n第一行"}}]}',
        'data: {"choices": [{"delta": {"content": "\\n第二行</think>\\n{\\"ok\\": true}"}}]}',
        'data: {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75}}',
        "data: [DONE]",
    ]
    meta_sse: dict = {}
    monkeypatch.setattr(provider.httpx, "Client", _fake_stream_client_cls([{"lines": sse_think}]))
    out2 = _call_json(label="sse_inline_think", stream=True, meta_out=meta_sse)
    assert out2 == {"ok": True}
    assert meta_sse == {"reasoning": "第一行\n第二行", "has_reasoning": True}

    # 3. `reasoning` 字段（非 `reasoning_content`）
    meta_r_field: dict = {}
    monkeypatch.setattr(
        provider.httpx,
        "Client",
        fake_httpx_client([
            ({"choices": [{"message": {"content": '{"ok": 1}', "reasoning": "OpenRouter 风格思考"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}}, 200),
        ]),
    )
    out3 = _call_json(label="reasoning_field", meta_out=meta_r_field)
    assert out3 == {"ok": 1}
    assert meta_r_field == {"reasoning": "OpenRouter 风格思考", "has_reasoning": True}

    # 4. 非思考模型 & 空白 <think>\n\n</think>（如 Qwen3 关闭思考模式）
    meta_plain: dict = {}
    meta_empty_think: dict = {}
    monkeypatch.setattr(
        provider.httpx,
        "Client",
        fake_httpx_client([
            _ok_body('{"sub_questions": ["只输出正文"], "selected_skills": []}'),
            _ok_body('<think>\n  \n</think>\n{"sub_questions": ["空思考标签"], "selected_skills": []}'),
        ]),
    )
    assert _call_json(label="non_thinking", meta_out=meta_plain)["sub_questions"] == ["只输出正文"]
    assert meta_plain == {"reasoning": "", "has_reasoning": False}
    assert _call_json(label="empty_think_tag", meta_out=meta_empty_think)["sub_questions"] == ["空思考标签"]
    assert meta_empty_think == {"reasoning": "", "has_reasoning": False}

    # 5. 正文 JSON 字符串内提及 <think> 标签（不在开头）不得误剥
    meta_literal: dict = {}
    monkeypatch.setattr(
        provider.httpx,
        "Client",
        fake_httpx_client([_ok_body('{"note": "说明 <think>字面量</think> 语义"}')]),
    )
    out5 = _call_json(label="literal_think_in_json", meta_out=meta_literal)
    assert out5 == {"note": "说明 <think>字面量</think> 语义"}
    assert meta_literal == {"reasoning": "", "has_reasoning": False}

    # 6. 开头未闭合 <think> 截断 -> 自动归入思考并触发空正文解除 max_tokens 重试
    captured_trunc: list[dict] = []
    monkeypatch.setattr(
        provider.httpx,
        "Client",
        fake_httpx_client(
            [
                _ok_body("<think>\n长思考耗尽预算未闭合..."),
                _ok_body('<think>简短思考</think>\n{"ok": "recovered"}'),
            ],
            sent_payloads=captured_trunc,
        ),
    )
    meta_trunc: dict = {}
    out6 = _call_json(label="unclosed_think_retry", max_tokens=1024, max_retries=2, meta_out=meta_trunc)
    assert out6 == {"ok": "recovered"}
    assert meta_trunc == {"reasoning": "简短思考", "has_reasoning": True}
    assert captured_trunc[0]["max_tokens"] == 1024
    assert "max_tokens" not in captured_trunc[1]

    # 7. call_openai_tools 同样剥离 inline <think> 并保留到 assistant_msg["reasoning"]
    monkeypatch.setattr(
        provider.httpx,
        "Client",
        fake_httpx_client([
            (
                {
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": "<think>\n先查 chokepoints_daily\n</think>\n准备调用查询",
                            "tool_calls": [{
                                "id": "tc1",
                                "type": "function",
                                "function": {"name": "query_db", "arguments": '{"sql":"SELECT 1"}'},
                            }],
                        },
                        "finish_reason": "tool_calls",
                    }],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
                },
                200,
            ),
        ]),
    )
    msg_tool = provider.call_openai_tools(
        base_url="https://api.example.invalid/v1",
        api_key="sk-test",
        model="local-think-model",
        messages=[{"role": "user", "content": "查海峡"}],
        tools=[],
        usage=provider.new_usage(),
        label="tools_inline_think",
    )
    assert msg_tool["content"] == "准备调用查询"
    assert msg_tool["reasoning"] == "先查 chokepoints_daily"






