"""GET-only 端点探针(修复阶梯 A/D/E 级取证)。

硬边界(出站白名单):
  - 只发 GET;带头仅 UA/Accept(完整浏览器三件套属合法 B 类请求,FAS 判例);
  - 目标主机必须在 ENDPOINTS 白名单 ∪ TPD_PROBE_EXTRA_HOSTS(env 扩展,
    E 级找镜像时放行候选源)——防 LLM 驱动探测时的任意出站(含内网);
  - 不跟随重定向(301/302 是"端点迁移"证据,原样上抛;也堵住重定向绕白名单)。
replay 参数供评测注入固定响应。
"""
from urllib.parse import urlparse

import httpx

from .. import config

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# 装载名 → 源主机(collectors.md 速查表的代码化;v1 探到主机级即可,
# 端点级探针待 v1.5 由 LLM 从 docstring 中取具体 URL)
ENDPOINTS = {
    "portwatch":   "https://services9.arcgis.com",
    "tradenow":    "https://services9.arcgis.com",
    "usda":        "https://apps.fas.usda.gov",
    "context":     "https://fgisonline.ams.usda.gov",
    "exportsales": "https://api.fas.usda.gov",
    "ukrbonds":    "https://markets.businessinsider.com",   # MI 日频独腿(EAVEX 周频 2026-11-11 停采)
    "market":      "https://query1.finance.yahoo.com",
    "newswatch":   "https://news.google.com",
}


def _allowed(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return host in {urlparse(u).hostname for u in ENDPOINTS.values()} | set(config.PROBE_EXTRA_HOSTS)


def _proxy_hosts() -> set[str]:
    """需代理模块的源主机(NEED_PROXY × ENDPOINTS)——探针与采集同环境,
    直连探它们拿到的只会是同意墙/超时,是误导性证据。"""
    return {urlparse(ENDPOINTS[m]).hostname for m in config.NEED_PROXY if m in ENDPOINTS}


def probe(url: str, timeout: float = 15.0, replay: dict | None = None) -> dict:
    if replay is not None:
        return {"url": url, "replayed": True, **replay}
    if not _allowed(url):
        return {"url": url, "replayed": False, "status": None,
                "error": "目标不在出站白名单(端点主机 ∪ TPD_PROBE_EXTRA_HOSTS)"}
    proxy = config.PROXY if (urlparse(url).hostname or "") in _proxy_hosts() else None
    try:
        with httpx.Client(follow_redirects=False, timeout=timeout, proxy=proxy) as c:
            r = c.get(url, headers={"User-Agent": UA, "Accept": "*/*"})
            out = {"url": url, "replayed": False, "status": r.status_code,
                   "final_url": str(r.url), "body_head": r.text[:600]}
            if 300 <= r.status_code < 400:
                out["location"] = r.headers.get("location", "")
            return out
    except Exception as e:  # noqa: BLE001——网络错误是探针的正常输出之一
        return {"url": url, "replayed": False, "status": None,
                "error": f"{type(e).__name__}: {e}"}
