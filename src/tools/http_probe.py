"""GET-only 端点探针(修复阶梯 A/D/E 级取证)。

硬边界(出站白名单):
  - 只发 GET;带头仅 UA/Accept——刻意最小形态:补全浏览器三件套属
    合法 B 类"修复动作"(FAS 判例),应由诊断方案提出、人审后进采集器,
    探针不替修复方案提前做实验;
  - 目标主机必须在 ENDPOINTS 白名单 ∪ TPA_PROBE_EXTRA_HOSTS(env 扩展,
    E 级找镜像时放行候选源)——防 LLM 驱动探测时的任意出站(含内网);
  - 不跟随重定向(301/302 是"端点迁移"证据,原样上抛;也堵住重定向绕白名单)。
replay 参数供评测注入固定响应。
ENDPOINTS 单一事实源在 registry.py(采集器注册表)。
"""
from urllib.parse import urlparse

import httpx

from .. import config
from ..registry import COLLECTORS, ENDPOINTS, EXTRA_HOSTS, HOSTS, LEG_HOSTS  # noqa: F401  单一事实源在 registry.py,保持导出兼容

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# 探针请求头:仅 UA + Accept(最小形态;三件套的 Accept-Language 是
# FAS Akamai 判例的 B 类修复项,属采集器改动,不进取证探针)
PROBE_HEADERS = {
    "User-Agent": UA,
    "Accept": "*/*",
}


def _allowed(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.port not in (None, 80, 443):
        return False
    host = parsed.hostname or ""
    allowed_hosts = (
        set(HOSTS.values())
        | set(LEG_HOSTS.values())
        | set(EXTRA_HOSTS)
        | set(config.PROBE_EXTRA_HOSTS)
    )
    return bool(host) and host in allowed_hosts


def _proxy_hosts() -> set[str]:
    """需代理模块的源主机(含其次级官方主机)——探针与采集同环境,
    直连探它们拿到的只会是同意墙/超时,是误导性证据。"""
    hosts = {HOSTS[m] for m in config.NEED_PROXY if m in HOSTS}
    for c in COLLECTORS:
        if c.module in config.NEED_PROXY:
            hosts.update(c.extra_hosts)
    return hosts


def probe(
    url: str,
    timeout: float = 15.0,
    replay: dict | None = None,
    *,
    max_body: int = 600,
) -> dict:
    if replay is not None:
        return {"url": url, "replayed": True, **replay}
    if not _allowed(url):
        return {"url": url, "replayed": False, "status": None,
                "error": "目标不在出站白名单(端点主机 ∪ TPA_PROBE_EXTRA_HOSTS)"}
    # 空串视为直连(TPA_PROXY 置空 = 免代理部署形态,见 DEVELOPMENT §3.6;
    # 空代理地址交给 httpx 只会报错,反而制造"连接层故障"误导性证据)
    proxy = (config.PROXY or None) if (urlparse(url).hostname or "") in _proxy_hosts() else None
    try:
        with httpx.Client(follow_redirects=False, timeout=timeout, proxy=proxy) as c:
            r = c.get(url, headers=PROBE_HEADERS)
            out = {"url": url, "replayed": False, "status": r.status_code,
                   "final_url": str(r.url), "body_head": r.text[:max_body]}
            if 300 <= r.status_code < 400:
                out["location"] = r.headers.get("location", "")
            return out
    except Exception as e:  # noqa: BLE001——网络错误是探针的正常输出之一
        return {"url": config.redact_url(url), "replayed": False, "status": None,
                "error": config.redact_secrets(f"{type(e).__name__}: {e}")}
