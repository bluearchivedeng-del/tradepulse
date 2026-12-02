"""GET-only 端点探针与响应摘要(修复阶梯 A/D/E 级取证)。

硬边界(出站白名单):
  - 只发 GET，请求头仅 UA/Accept（不替修复方案提前试验浏览器三件套）；
  - 目标主机必须在 ENDPOINTS 白名单 ∪ EXTRA_HOSTS ∪ TPA_PROBE_EXTRA_HOSTS；
  - 不跟随重定向（301/302 属端点迁移证据，同时防重定向绕白名单）。
ENDPOINTS 单一事实源在 registry.py。
"""
import datetime
import json
import re
from urllib.parse import urlparse

import httpx

from .. import config
from ..registry import ENDPOINTS, EXTRA_HOSTS, HOSTS, LEG_HOSTS, PROXY_HOSTS  # noqa: F401

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

PROBE_HEADERS = {"User-Agent": UA, "Accept": "*/*"}

PORTWATCH_ARCGIS_BASE = (
    "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services"
)


def allowed_hosts() -> set[str]:
    """返回 GET 探针允许的全部出站主机白名单。"""
    return (
        set(HOSTS.values())
        | set(LEG_HOSTS.values())
        | set(EXTRA_HOSTS)
        | set(config.PROBE_EXTRA_HOSTS)
    )


def _allowed(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.port not in (None, 80, 443):
        return False
    host = parsed.hostname or ""
    return bool(host) and host in allowed_hosts()


def _proxy_hosts() -> frozenset[str]:
    """需代理模块的源主机(含其次级官方主机)。"""
    return PROXY_HOSTS


def probe_status_note(url: str, status: int) -> str:
    if status < 400:
        return ""
    if status in (404, 405) and (urlparse(url).path or "/") == "/":
        return "(主机可达,根路径无默认页属API网关常见形态,须按具体端点核实)"
    return "(源主机层面异常)"


def detail_probe_urls(module: str, error: str) -> list[tuple[str, str]]:
    """按模块与报错返回白名单同主机下的轻量元数据探针 (label, url) 列表。"""
    err = (error or "").lower()
    if module == "portwatch":
        if "海峡" in err or "chokepoint" in err:
            return [
                ("Daily_Chokepoints_Data 服务目录",
                 f"{PORTWATCH_ARCGIS_BASE}/Daily_Chokepoints_Data/FeatureServer?f=json"),
                ("Daily_Chokepoints_Data 图层0",
                 f"{PORTWATCH_ARCGIS_BASE}/Daily_Chokepoints_Data/FeatureServer/0?f=json"),
            ]
        if "静态" in err or "meta" in err or "ports_database" in err:
            return [
                ("PortWatch_ports_database 图层0",
                 f"{PORTWATCH_ARCGIS_BASE}/PortWatch_ports_database/FeatureServer/0?f=json"),
            ]
        if "港口" in err or "port" in err:
            return [
                ("Daily_Ports_Data 图层0",
                 f"{PORTWATCH_ARCGIS_BASE}/Daily_Ports_Data/FeatureServer/0?f=json"),
            ]
        return [
            ("Daily_Chokepoints_Data 图层0",
             f"{PORTWATCH_ARCGIS_BASE}/Daily_Chokepoints_Data/FeatureServer/0?f=json"),
            ("Daily_Ports_Data 图层0",
             f"{PORTWATCH_ARCGIS_BASE}/Daily_Ports_Data/FeatureServer/0?f=json"),
        ]
    if module == "tradenow":
        # Monthly_TradeNow 为 ArcGIS Table，服务根 FeatureServer?f=json 恒返 400 Invalid URL
        return [
            ("Monthly_TradeNow 图层0",
             f"{PORTWATCH_ARCGIS_BASE}/Monthly_TradeNow/FeatureServer/0?f=json"),
            ("Monthly_TradeNow 最小查询",
             f"{PORTWATCH_ARCGIS_BASE}/Monthly_TradeNow/FeatureServer/0/query"
             "?where=1%3D1&outFields=ISO3&resultRecordCount=1&f=json"),
        ]
    return []


def summarize_probe_body(body: str) -> str:
    """将探针响应体提炼为紧凑的单行结构化证据（优先提取 ArcGIS 元数据/错误字段）。"""
    text = config.redact_secrets(body or "").strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        if isinstance(err := data.get("error"), dict):
            code = err.get("code", "?")
            msg = str(err.get("message") or "").strip()
            details = [str(d).strip() for d in (err.get("details") or []) if str(d).strip()]
            det = f" ({'; '.join(details[:3])})" if details and details != [msg] else ""
            return f"ArcGIS error {code}: {msg}{det}"[:260]
        parts: list[str] = []
        if isinstance(data.get("name"), str) and data["name"]:
            parts.append(f"name={data['name']}")
        if isinstance(feats := data.get("features"), list):
            parts.append(f"features={len(feats)}条")
            if feats and isinstance(feats[0], dict) and isinstance(feats[0].get("attributes"), dict):
                if sample_keys := list(feats[0]["attributes"].keys())[:4]:
                    parts.append(f"sample_fields={sample_keys}")
        for key in ("tables", "layers"):
            if isinstance(items := data.get(key), list) and items:
                brief = [f"{x.get('id', '?')}:{x.get('name', '?')}"
                         for x in items[:4] if isinstance(x, dict)]
                if brief:
                    parts.append(f"{key}=[{', '.join(brief)}]")
        for key, label in (("capabilities", "capabilities"),
                           ("updateLayerDefinitionStatus", "updateStatus")):
            if isinstance(data.get(key), str) and data[key]:
                parts.append(f"{label}={data[key]}")
        if isinstance(mrc := data.get("maxRecordCount"), int) and not isinstance(mrc, bool):
            parts.append(f"maxRecordCount={mrc}")
        ed = data.get("editingInfo")
        if isinstance(ed, dict) and isinstance(ed.get("lastEditDate"), (int, float)):
            try:
                ts = datetime.datetime.fromtimestamp(
                    ed["lastEditDate"] / 1000.0, tz=datetime.timezone.utc
                ).strftime("%Y-%m-%d %H:%M UTC")
                parts.append(f"lastEdit={ts}")
            except (OverflowError, OSError, ValueError):
                pass
        if parts:
            return " | ".join(parts)[:260]

    extracted = [
        f"{label}={m.group(1)}"
        for label, pat in (
            ("name", r'"name"\s*:\s*"([^"]+)"'),
            ("updateStatus", r'"updateLayerDefinitionStatus"\s*:\s*"([^"]+)"'),
            ("maxRecordCount", r'"maxRecordCount"\s*:\s*(\d+)'),
            ("error", r'"message"\s*:\s*"([^"]+)"'),
        )
        if (m := re.search(pat, text))
    ]
    if extracted:
        return " | ".join(extracted)[:260]
    return re.sub(r"\s+", " ", text)[:180]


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
