"""Embedding 与 Cross-Encoder Reranker 双模型客户端（DeepInfra 原生 + OpenAI/Standard 兼容）。

设计要点：
  1. EmbeddingClient：
     - 文档原文直出，Query 自动拼接 Qwen3 官方英文任务指令前缀；
     - 显式传递 MRL `dimensions` + `encoding_format="float"`，遇网关 400 自动剥离重试一次；
     - 防御性 MRL 客户端截断 + L2 归一化 + 非有限数/零向量强校验；
     - 支持分批、指数退避重试与可选并发批次摄取，累计 Token 记账；
  2. RerankerClient：
     - 双协议适配：`deepinfra`（`queries=[q], documents=[...], instruction=...` -> `scores`）
       与 `standard`（`/v1/rerank` -> `results[*].{index, relevance_score}`）；
     - 严格 Fail-Open：默认 4s 超时，任何网络/401/402/429/5xx/格式异常返回 `(None, reason)` 不中断主链路；
  3. 安全红线：
     - `httpx.Client(trust_env=False, proxy=config.PROXY or None)` 防环境劫持；
     - 全部错误信息经 `config.redact_secrets()` 脱敏。
"""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import math
import threading
import time
from typing import Any, Callable

import httpx

from .. import config

DEFAULT_QUERY_INSTRUCTION = (
    "Given a trade and supply-chain research query, retrieve relevant passages that answer the query"
)
DEFAULT_RERANK_INSTRUCTION = DEFAULT_QUERY_INSTRUCTION

_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})


def _make_httpx_client(timeout_s: float) -> httpx.Client:
    kwargs: dict[str, Any] = {
        "timeout": float(timeout_s),
        "trust_env": False,
        "limits": httpx.Limits(max_keepalive_connections=16, max_connections=32, keepalive_expiry=60.0),
    }
    if config.PROXY:
        kwargs["proxy"] = config.PROXY
    return httpx.Client(**kwargs)


def l2_normalize(vec: list[float], *, target_dim: int | None = None) -> list[float]:
    """防御性 MRL 截取 + 有限数校验 + L2 单位球面归一化。"""
    if not isinstance(vec, (list, tuple)) or not vec:
        raise ValueError("Embedding 返回了空向量")
    if target_dim is not None:
        if len(vec) < target_dim:
            raise ValueError(f"Embedding 维度不足: 收到 {len(vec)}，期望至少 {target_dim}")
        raw = [float(x) for x in vec[:target_dim]]
    else:
        raw = [float(x) for x in vec]

    sq_sum = 0.0
    for x in raw:
        if not math.isfinite(x):
            raise ValueError("Embedding 向量包含 NaN/Inf 非有限值")
        sq_sum += x * x
    norm = math.sqrt(sq_sum)
    if norm <= 1e-12:
        raise ValueError("Embedding 向量 L2 范数为 0")
    if abs(norm - 1.0) <= 1e-4:
        return raw
    inv = 1.0 / norm
    return [x * inv for x in raw]


class EmbeddingClient:
    """OpenAI 兼容 Embedding 客户端（默认 DeepInfra Qwen/Qwen3-Embedding-8B, MRL 1024d）。"""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        dim: int | None = None,
        batch_size: int = 32,
        timeout_s: float = 30.0,
        max_retries: int = 4,
        cache_max_size: int = 256,
        cache_ttl_s: float = 600.0,
        http_client_factory: Callable[[float], httpx.Client] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = config.embedding_api_key() if api_key is None else api_key.strip()
        self.base_url = (config.embedding_base_url() if base_url is None else base_url).rstrip("/")
        self.model = config.embedding_model() if model is None else model.strip()
        self.dim = config.embedding_dim() if dim is None else max(64, min(4096, int(dim)))
        self.batch_size = max(1, min(128, int(batch_size)))
        self.timeout_s = float(timeout_s)
        self.max_retries = max(1, int(max_retries))
        self._custom_factory = http_client_factory
        self._http_client_factory = http_client_factory or _make_httpx_client
        self._shared_client: httpx.Client | None = None
        self._sleep = sleep_fn
        self._supports_dimensions = True
        self._lock = threading.Lock()
        self._cache_max_size = max(0, int(cache_max_size))
        self._cache_ttl_s = max(0.0, float(cache_ttl_s))
        self._query_cache: OrderedDict[tuple[str, int, str], tuple[float, list[float]]] = OrderedDict()
        self.usage: dict[str, int] = {"prompt_tokens": 0, "total_tokens": 0, "calls": 0, "cache_hits": 0}

    def _get_shared_client(self) -> httpx.Client:
        with self._lock:
            if self._shared_client is None or self._shared_client.is_closed:
                self._shared_client = self._http_client_factory(self.timeout_s)
            return self._shared_client

    def close(self) -> None:
        with self._lock:
            client = self._shared_client
            self._shared_client = None
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    def clear_cache(self) -> None:
        with self._lock:
            self._query_cache.clear()

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.base_url and self.model)

    @staticmethod
    def format_query(query: str, instruction: str = "") -> str:
        """为查询拼接 Qwen3 官方英文指令前缀（仅用于 Query，绝不用于 Document）。"""
        inst = (instruction or DEFAULT_QUERY_INSTRUCTION).strip()
        return f"Instruct: {inst}\nQuery: {(query or '').strip()}"

    def _endpoint(self) -> str:
        if self.base_url.endswith("/embeddings"):
            return self.base_url
        return f"{self.base_url}/embeddings"

    def _post_batch(self, client: httpx.Client, batch: list[str]) -> list[list[float]]:
        endpoint = self._endpoint()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        cleaned = [t if (t and t.strip()) else " " for t in batch]
        redact_extra = (self.api_key,) if self.api_key else ()
        last_err = ""

        for attempt in range(self.max_retries):
            send_dims = self._supports_dimensions
            body: dict[str, Any] = {
                "model": self.model,
                "input": cleaned,
                "encoding_format": "float",
            }
            if send_dims:
                body["dimensions"] = self.dim
            try:
                resp = client.post(endpoint, headers=headers, json=body)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_err = config.redact_secrets(f"{type(exc).__name__}: {exc}", extra=redact_extra)
                if attempt + 1 < self.max_retries:
                    self._sleep(min(8.0, 0.5 * (2**attempt)))
                    continue
                raise RuntimeError(f"Embedding 请求网络异常: {last_err}") from exc

            if resp.status_code == 400 and send_dims:
                # 兼容网关不接受 dimensions 字段：缓存剥离标志并立即无 dimensions 重试，客户端截断+L2 归一
                with self._lock:
                    self._supports_dimensions = False
                continue

            if resp.status_code in _RETRYABLE_STATUS:
                snippet = config.redact_secrets((resp.text or "")[:200], extra=redact_extra)
                last_err = f"HTTP {resp.status_code}: {snippet}"
                if attempt + 1 < self.max_retries:
                    retry_after = resp.headers.get("retry-after", "") if hasattr(resp, "headers") else ""
                    try:
                        delay = min(15.0, max(0.5, float(retry_after)))
                    except (TypeError, ValueError):
                        delay = min(12.0, 0.75 * (2**attempt))
                    self._sleep(delay)
                    continue
                raise RuntimeError(f"Embedding 接口重试耗尽: {last_err}")

            if resp.status_code >= 400:
                snippet = config.redact_secrets((resp.text or "")[:240], extra=redact_extra)
                raise RuntimeError(f"Embedding 接口拒绝请求 HTTP {resp.status_code}: {snippet}")

            data = resp.json()
            items = data.get("data") if isinstance(data, dict) else None
            if not isinstance(items, list) or len(items) != len(cleaned):
                raise ValueError(
                    f"Embedding 返回条数异常: 期望 {len(cleaned)}，收到 {len(items) if isinstance(items, list) else type(items).__name__}"
                )

            ordered = sorted(items, key=lambda x: int(x.get("index", 0)))
            vectors = [l2_normalize(item.get("embedding"), target_dim=self.dim) for item in ordered]

            usage = data.get("usage") if isinstance(data, dict) else None
            with self._lock:
                self.usage["calls"] += 1
                if isinstance(usage, dict):
                    pt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
                    tt = int(usage.get("total_tokens") or pt)
                    self.usage["prompt_tokens"] += pt
                    self.usage["total_tokens"] += tt
            return vectors

        raise RuntimeError(f"Embedding 调用失败: {last_err}")

    def embed_documents(
        self,
        texts: list[str],
        *,
        batch_size: int | None = None,
        concurrency: int = 1,
    ) -> list[list[float]]:
        """批量编码文档原文（严禁拼接 Query Instruction）。"""
        if not texts:
            return []
        if not self.is_configured:
            raise RuntimeError("Embedding API Key 未配置（请设置 TPA_EMBEDDING_API_KEY 或 DEEPINFRA_API_KEY）")

        bs = max(1, min(128, int(batch_size or self.batch_size)))
        batches = [texts[i : i + bs] for i in range(0, len(texts), bs)]
        workers = max(1, min(int(concurrency), len(batches), 8))

        if workers == 1 or len(batches) == 1:
            out: list[list[float]] = []
            if self._custom_factory is None:
                client = self._get_shared_client()
                for batch in batches:
                    out.extend(self._post_batch(client, batch))
            else:
                with self._custom_factory(self.timeout_s) as client:
                    for batch in batches:
                        out.extend(self._post_batch(client, batch))
            return out

        def _run_batch(batch: list[str]) -> list[list[float]]:
            if self._custom_factory is None:
                return self._post_batch(self._get_shared_client(), batch)
            with self._custom_factory(self.timeout_s) as client:
                return self._post_batch(client, batch)

        results: list[list[list[float]]] = [None] * len(batches)  # type: ignore[list-item]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [(idx, pool.submit(_run_batch, b)) for idx, b in enumerate(batches)]
            for idx, fut in futs:
                results[idx] = fut.result()
        merged: list[list[float]] = []
        for chunk_vecs in results:
            merged.extend(chunk_vecs)
        return merged

    def embed_query(self, query: str, *, instruction: str = "", use_cache: bool = True) -> list[float]:
        """编码单条检索查询（自动附带英文任务指令前缀，支持线程安全有界 LRU+TTL 缓存）。"""
        formatted = self.format_query(query, instruction=instruction)
        cache_key = (self.model, self.dim, formatted)
        now = time.monotonic()

        if use_cache and self._cache_max_size > 0:
            with self._lock:
                hit = self._query_cache.get(cache_key)
                if hit is not None:
                    ts, vec = hit
                    if self._cache_ttl_s <= 0.0 or (now - ts) <= self._cache_ttl_s:
                        self._query_cache.move_to_end(cache_key)
                        self.usage["cache_hits"] = self.usage.get("cache_hits", 0) + 1
                        return list(vec)
                    self._query_cache.pop(cache_key, None)

        vec = self.embed_documents([formatted], batch_size=1, concurrency=1)[0]
        if use_cache and self._cache_max_size > 0:
            with self._lock:
                self._query_cache[cache_key] = (time.monotonic(), list(vec))
                self._query_cache.move_to_end(cache_key)
                while len(self._query_cache) > self._cache_max_size:
                    self._query_cache.popitem(last=False)
        return vec


class RerankerClient:
    """独立解耦 Cross-Encoder Reranker 客户端（支持 DeepInfra 原生与标准 /v1/rerank，严格 Fail-Open）。"""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        timeout_s: float = 6.0,
        http_client_factory: Callable[[float], httpx.Client] | None = None,
    ) -> None:
        self.api_key = config.rerank_api_key() if api_key is None else api_key.strip()
        self.base_url = (config.rerank_base_url() if base_url is None else base_url).rstrip("/")
        self.model = config.rerank_model() if model is None else model.strip()
        raw_prov = (config.rerank_provider() if provider is None else provider).strip().lower()
        self.provider = raw_prov if raw_prov in ("deepinfra", "standard") else "deepinfra"
        self.timeout_s = float(timeout_s)
        self._custom_factory = http_client_factory
        self._http_client_factory = http_client_factory or _make_httpx_client
        self._shared_client: httpx.Client | None = None
        self._lock = threading.Lock()
        self.usage: dict[str, int] = {"input_tokens": 0, "calls": 0}

    def _get_shared_client(self) -> httpx.Client:
        with self._lock:
            if self._shared_client is None or self._shared_client.is_closed:
                self._shared_client = self._http_client_factory(self.timeout_s)
            return self._shared_client

    def close(self) -> None:
        with self._lock:
            client = self._shared_client
            self._shared_client = None
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.base_url)

    def rerank_with_status(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int | None = None,
        instruction: str = "",
    ) -> tuple[list[tuple[int, float]] | None, str]:
        """精排候选文档并返回 ([(原文档索引, 相关性得分)...] | None, degrade_reason)。

        严格 Fail-Open：任何网络超时、鉴权失败、余额不足或协议异常均不向上抛异常。
        """
        if not documents:
            return [], ""
        if not self.is_configured:
            return None, "rerank_unconfigured"

        redact_extra = (self.api_key,) if self.api_key else ()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        cleaned_docs = [(d or " ").strip() or " " for d in documents]
        if self.provider == "deepinfra":
            body: dict[str, Any] = {
                "queries": [(query or "").strip()],
                "documents": cleaned_docs,
                "instruction": (instruction or DEFAULT_RERANK_INSTRUCTION).strip(),
            }
        else:
            body = {
                "model": self.model,
                "query": (query or "").strip(),
                "documents": cleaned_docs,
            }
            if top_n is not None and top_n > 0:
                body["top_n"] = int(top_n)

        try:
            if self._custom_factory is None:
                resp = self._get_shared_client().post(self.base_url, headers=headers, json=body)
            else:
                with self._custom_factory(self.timeout_s) as client:
                    resp = client.post(self.base_url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            reason = config.redact_secrets(f"timeout({self.timeout_s}s): {exc}", extra=redact_extra)
            return None, reason[:180]
        except Exception as exc:  # noqa: BLE001 Fail-Open
            reason = config.redact_secrets(f"{type(exc).__name__}: {exc}", extra=redact_extra)
            return None, reason[:180]

        if resp.status_code >= 400:
            snippet = config.redact_secrets((resp.text or "")[:160], extra=redact_extra)
            return None, f"HTTP {resp.status_code}: {snippet}"

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return None, f"invalid_json: {type(exc).__name__}"

        if not isinstance(data, dict):
            return None, f"unexpected_payload_type: {type(data).__name__}"

        ranked: list[tuple[int, float]] = []
        if self.provider == "deepinfra":
            scores = data.get("scores")
            if not isinstance(scores, list) or len(scores) != len(cleaned_docs):
                return None, "deepinfra_scores_mismatch"
            for idx, raw_s in enumerate(scores):
                try:
                    sc = float(raw_s)
                except (TypeError, ValueError):
                    return None, "deepinfra_non_numeric_score"
                if not math.isfinite(sc):
                    return None, "deepinfra_non_finite_score"
                ranked.append((idx, sc))
            in_tok = int(data.get("input_tokens") or 0)
            with self._lock:
                self.usage["calls"] += 1
                self.usage["input_tokens"] += in_tok
        else:
            results = data.get("results")
            if not isinstance(results, list):
                return None, "standard_results_missing"
            seen: set[int] = set()
            for item in results:
                if not isinstance(item, dict):
                    continue
                try:
                    idx = int(item["index"])
                    raw_s = item.get("relevance_score", item.get("score"))
                    sc = float(raw_s)
                except (KeyError, TypeError, ValueError):
                    continue
                if 0 <= idx < len(cleaned_docs) and idx not in seen and math.isfinite(sc):
                    seen.add(idx)
                    ranked.append((idx, sc))
            if not ranked:
                return None, "standard_results_empty"
            with self._lock:
                self.usage["calls"] += 1

        ranked.sort(key=lambda pair: (-pair[1], pair[0]))
        if top_n is not None and top_n > 0:
            ranked = ranked[: int(top_n)]
        return ranked, ""

    def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int | None = None,
        instruction: str = "",
    ) -> list[tuple[int, float]] | None:
        """精排候选文档，异常时 Fail-Open 返回 None。"""
        ranked, _ = self.rerank_with_status(query, documents, top_n=top_n, instruction=instruction)
        return ranked
