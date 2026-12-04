"""patient 侧 OpenAI 兼容 JSON 客户端（纯标准库，支持 SSE 流式保活）。

tp-extract 专用：与 src/llm/provider.py 同协议（/chat/completions +
response_format=json_object + Bearer 头 + SSE 流式保活），但零第三方依赖、不 import src，
密钥只经 Authorization 头传递，绝不拼入 URL 或出现在任何日志/留档。
"""
import json
import re
import time
import urllib.error
import urllib.request

_UA = "tradepulse-tp-extract/1.0"
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.S | re.I)


def _decode_json_object(content):
    """解析模型文本为 JSON dict（兼容偶发 Markdown 代码块包裹）。"""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("模型返回空内容")
    s = content.strip()
    if m := _FENCE_RE.match(s):
        s = m.group(1).strip()
    out = json.loads(s)
    if not isinstance(out, dict):
        raise ValueError("顶层不是 JSON 对象")
    return out


def _read_sse_content(resp, max_bytes, max_wall_s, t0):
    """消费 OpenAI 兼容 SSE 流，拼接 delta.content（推理模型思考期间持续保活）。"""
    parts = []
    seen = 0
    for raw_line in resp:
        seen += len(raw_line)
        if seen > max_bytes:
            raise ValueError("SSE 响应超过体积上限")
        if time.monotonic() - t0 > max_wall_s:
            raise TimeoutError(f"SSE 总时长超 {max_wall_s:.0f}s")
        line = raw_line.decode("utf-8", "replace").strip()
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data:
            continue
        if data == "[DONE]":
            break
        chunk = json.loads(data)
        if isinstance(chunk, dict) and chunk.get("error"):
            raise ValueError(f"SSE 服务端错误: {chunk['error']}")
        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or choices[0].get("message") or {}
        ct = delta.get("content")
        if isinstance(ct, str) and ct:
            parts.append(ct)
    return "".join(parts)


def call_json(*, base_url, api_key, model, system, user,
              timeout=120.0, retries=2, max_bytes=4 << 20,
              stream=True, max_stream_s=360.0):
    """单轮对话 → 已解析的 JSON dict；失败 raise RuntimeError（不含密钥）。"""
    if not (base_url and api_key and model):
        raise RuntimeError("llmc: base_url/api_key/model 未配置")
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "response_format": {"type": "json_object"},
    }
    if stream:
        payload["stream"] = True
    body = json.dumps(payload).encode("utf-8")
    last_err = None
    for attempt in range(max(1, retries)):
        t0 = time.monotonic()
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {api_key}",
                     "User-Agent": _UA})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if stream and "event-stream" in ctype:
                    content = _read_sse_content(resp, max_bytes, max_stream_s, t0)
                else:
                    raw = resp.read(max_bytes)
                    msg = json.loads(raw.decode("utf-8"))["choices"][0]["message"]
                    content = msg.get("content")
            return _decode_json_object(content)
        except urllib.error.HTTPError as e:  # 429/5xx 退避；4xx 立即失败
            last_err = f"HTTP {e.code}"
            if e.code not in (408, 425, 429) and e.code < 500:
                break
            if attempt + 1 < max(1, retries):
                time.sleep(min(45.0, 5.0 * (attempt + 1)))
        except Exception as e:  # noqa: BLE001 网络抖动/超时/坏 JSON 统一重试
            last_err = str(e)[:120]
            if attempt + 1 < max(1, retries):
                time.sleep(min(45.0, 3.0 * (attempt + 1)))
    raise RuntimeError(f"llmc: 调用失败({last_err})")
