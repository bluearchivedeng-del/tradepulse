"""GET-only 端点探针(修复阶梯 A/D/E 级取证)。

硬边界:只发 GET;带头仅 UA/Accept(完整浏览器三件套属合法 B 类请求,
FAS 判例);绝不构造 POST/签名头/cookie——那是绕墙,不是探针。
replay 参数供评测注入固定响应。
"""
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
    "ukrbonds":    "https://eavex.com.ua",
    "market":      "https://query1.finance.yahoo.com",
    "newswatch":   "https://news.google.com",
}


def probe(url: str, timeout: float = 15.0, replay: dict | None = None) -> dict:
    if replay is not None:
        return {"url": url, "replayed": True, **replay}
    proxies = config.PROXY if url.startswith("https://news.google.com") else None
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout, proxy=proxies) as c:
            r = c.get(url, headers={"User-Agent": UA, "Accept": "*/*"})
            return {"url": url, "replayed": False, "status": r.status_code,
                    "final_url": str(r.url), "body_head": r.text[:600]}
    except Exception as e:  # noqa: BLE001——网络错误是探针的正常输出之一
        return {"url": url, "replayed": False, "status": None,
                "error": f"{type(e).__name__}: {e}"}
