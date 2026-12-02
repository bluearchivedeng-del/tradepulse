"""纯标准库 HTTP 采集公共原语（零第三方依赖）。

提供统一重试退避、代理 opener 缓存与响应字节上限，替代各采集器重复编写的
urllib 重试循环；无自定义代理时直调 urllib.request.urlopen，保留环境变量代理
支持及单测对 urlopen 的 monkeypatch 语义。
"""
import time
import urllib.error
import urllib.request

DEFAULT_UA = "Mozilla/5.0"
TP_UA = "trade-pulse/0.1 (personal research)"
_OPENERS = {}


def get_opener(proxy=None, direct=False):
    """按 proxy/direct 返回缓存 opener；未指定时返回 None（直调 urlopen）。"""
    if direct:
        key, handlers = "", (urllib.request.ProxyHandler({}),)
    elif proxy:
        key = proxy
        handlers = (urllib.request.ProxyHandler({"http": proxy, "https": proxy}),)
    else:
        return None
    op = _OPENERS.get(key)
    if op is None:
        op = urllib.request.build_opener(*handlers)
        _OPENERS[key] = op
    return op


def fetch(url, *, data=None, method=None, headers=None, binary=False,
          encoding="utf-8", errors="ignore", timeout=60, retries=3,
          waits=None, backoff=3, proxy=None, direct=False,
          max_bytes=None, skip_4xx=False):
    """带重试退避的 HTTP 请求。"""
    hdrs = {"User-Agent": DEFAULT_UA}
    if headers:
        hdrs.update(headers)
    op = get_opener(proxy=proxy, direct=direct)
    last_err = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
            resp_cm = (op.open(req, timeout=timeout) if op is not None
                       else urllib.request.urlopen(req, timeout=timeout))
            with resp_cm as resp:
                raw = resp.read(max_bytes) if max_bytes is not None else resp.read()
            return raw if binary else raw.decode(encoding, errors=errors)
        except urllib.error.HTTPError as e:
            if skip_4xx and e.code < 500:
                raise
            last_err = e
        except Exception as e:  # noqa: BLE001 网络抖动/超时/截断退避重试
            last_err = e
        if attempt < retries:
            delay = (waits[min(attempt - 1, len(waits) - 1)]
                     if waits else attempt * backoff)
            time.sleep(delay)
    raise last_err
