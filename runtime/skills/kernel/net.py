"""纯标准库 HTTP 采集公共原语（零第三方依赖）。

提供统一重试退避、403/429 防护、带抖动礼貌休眠与响应字节上限，替代各采集器重复编写的
urllib 重试循环；直调 urllib.request.urlopen，保留环境变量代理支持（代理经 skill_runner
注入 http_proxy/https_proxy 后由 urllib 默认 ProxyHandler 消费）及单测 monkeypatch 语义。
"""
import random
import time
import urllib.error
import urllib.request

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
TP_UA = "trade-pulse/0.1 (personal research)"
BROWSER_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
_HARD_STOP_4XX = frozenset({401, 403, 404, 410, 451})


def polite_sleep(base, jitter=0.35):
    """带随机抖动的礼貌休眠，避免固定节拍流量触发行为风控。"""
    if not base or base <= 0:
        return
    lo = max(0.05, base * (1.0 - jitter))
    hi = base * (1.0 + jitter)
    time.sleep(random.uniform(lo, hi))


def _parse_retry_after(err):
    """解析 429/503 响应中的 Retry-After 秒数（限制在 5~120s）。"""
    hdrs = getattr(err, "headers", None)
    if not hdrs:
        return None
    val = hdrs.get("Retry-After")
    if val is None:
        return None
    try:
        secs = float(str(val).strip())
    except ValueError:
        return None
    return max(5.0, min(120.0, secs))


def fetch(url, *, data=None, method=None, headers=None, binary=False,
          encoding="utf-8", errors="ignore", timeout=60, retries=3,
          waits=None, backoff=3,
          max_bytes=None, skip_4xx=False):
    """带重试退避与 403/429 防护的 HTTP 请求。"""
    if headers and any(k.lower() == "user-agent" for k in headers):
        hdrs = dict(headers)
    else:
        hdrs = dict(BROWSER_HEADERS)
        if headers:
            hdrs.update(headers)
    last_err = None
    max_attempts = max(1, retries)
    attempt = 0
    while attempt < max_attempts:
        attempt += 1
        gw_wait = None
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(max_bytes) if max_bytes is not None else resp.read()
            return raw if binary else raw.decode(encoding, errors=errors)
        except urllib.error.HTTPError as e:
            if e.code in _HARD_STOP_4XX or (skip_4xx and e.code < 500 and e.code != 429):
                raise
            if e.code == 429:
                # 限流收缩重试次数，优先尊重 Retry-After，绝不高频硬撞
                max_attempts = min(max_attempts, 2)
                gw_wait = _parse_retry_after(e) or max(15.0, attempt * max(backoff, 10))
            elif e.code == 503:
                gw_wait = _parse_retry_after(e)
            last_err = e
        except Exception as e:  # noqa: BLE001 网络抖动/超时/截断退避重试
            last_err = e
        if attempt < max_attempts:
            if gw_wait is not None:
                delay = gw_wait
            else:
                base_delay = (waits[min(attempt - 1, len(waits) - 1)]
                              if waits else attempt * backoff)
                delay = base_delay * random.uniform(0.8, 1.3)
            time.sleep(delay)
    raise last_err


def fetch_or_raise(url, label, *, binary=False, retries=3, backoff=2, timeout=60, **kwargs):
    """带统一异常文案包装的 fetch 薄封装（供台/越等站点采集器共用）。"""
    try:
        return fetch(url, binary=binary, retries=retries, backoff=backoff, timeout=timeout, **kwargs)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"{label} 请求失败 {url}: {e}") from None


def redact_key(msg, key, *, min_len=0, exempt=("DEMO_KEY",)):
    """错误文本中的 API Key 清洗（纯函数）：key 命中即替换为 [REDACTED]。

    exempt 豁免公共测试 Key（FAS DEMO_KEY 可安全示人）；min_len 设最小可信密钥长度
    （EIA 侧以 len(key)>=6 判定）。esr 与 eia 采集器共用，防两份私有实现规则漂移。
    """
    if not key or len(key) < min_len or key not in msg:
        return msg
    if key in exempt:
        return msg
    return msg.replace(key, "[REDACTED]")
