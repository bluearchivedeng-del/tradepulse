"""patient 侧 OpenAI 兼容 JSON 客户端（纯标准库）。

tp-verify 复核腿专用：与 src/llm/provider.py 同协议（/chat/completions +
response_format=json_object + Bearer 头），但零第三方依赖、不 import src，
密钥只经 Authorization 头传递，绝不拼入 URL 或出现在任何日志/留档。
"""
import json
import time
import urllib.error
import urllib.request

_UA = "tradepulse-tp-verify/1.0"


def call_json(*, base_url, api_key, model, system, user,
              timeout=60.0, retries=2, max_bytes=1 << 20):
    """单轮对话 → 已解析的 JSON dict；失败 raise RuntimeError（不含密钥）。"""
    if not (base_url and api_key and model):
        raise RuntimeError("llmc: base_url/api_key/model 未配置")
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "response_format": {"type": "json_object"},
    }).encode("utf-8")
    last_err = None
    for attempt in range(max(1, retries)):
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {api_key}",
                     "User-Agent": _UA})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(max_bytes)
            out = json.loads(json.loads(raw.decode("utf-8"))
                             ["choices"][0]["message"]["content"])
            if not isinstance(out, dict):
                raise ValueError("顶层不是 JSON 对象")
            return out
        except urllib.error.HTTPError as e:  # 429/5xx 退避；4xx 立即失败
            last_err = f"HTTP {e.code}"
            if e.code not in (408, 425, 429) and e.code < 500:
                break
            time.sleep(min(45.0, 5.0 * (attempt + 1)))
        except Exception as e:  # noqa: BLE001 网络抖动/超时/坏 JSON 统一重试
            last_err = str(e)[:120]
            time.sleep(min(45.0, 3.0 * (attempt + 1)))
    raise RuntimeError(f"llmc: 调用失败({last_err})")
