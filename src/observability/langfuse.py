"""基于官方 Langfuse Python SDK (v5 / OpenTelemetry 原生) 的薄适配层。

全部 OTLP 编码、批处理队列、后台线程、重试与 OpenTelemetry 上下文栈均交由官方 `langfuse` SDK 接管；
本文件仅保留 3 项仓库专属职责：
  1. 默认关闭零开销：未配齐 LANGFUSE 3 项环境变量时不导入/不实例化官方 SDK；
  2. 纵深脱敏守门：`sanitize_for_langfuse`（先 `config.redact_secrets()` 再截断）并挂接官方
     `mask`（序列化前）与 `mask_otel_spans`（OTel 导出期）双钩子；
  3. 严格 Fail-Open 薄门面：`trace_scope` / `span_scope` / `generation_scope` / `record_score` /
     `upsert_dataset` / `upsert_dataset_item` / `flush`。
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import json
import sys
import threading
import time
from typing import Any, Iterator

import httpx

from .. import config

_DEFAULT_TIMEOUT_S = 3
_DEFAULT_FLUSH_INTERVAL_S = 1.0
_DEFAULT_FLUSH_AT = 25
_VALID_OBS_TYPES = frozenset({
    "span", "generation", "embedding", "agent", "tool", "chain", "retriever", "guardrail", "evaluator",
})
_VALID_LEVELS = frozenset({"DEBUG", "DEFAULT", "WARNING", "ERROR"})

_IN_TRACE: ContextVar[bool] = ContextVar("tp_lf_in_trace", default=False)
_TRACE_SUPPRESSED: ContextVar[bool] = ContextVar("tp_lf_suppressed", default=False)
_EXTRA_SECRETS: ContextVar[tuple[str, ...]] = ContextVar("tp_lf_extra_secrets", default=())

_CLIENT_LOCK = threading.Lock()
_DEFAULT_CLIENT: Any = None
_DEFAULT_CREDS: tuple[str, str, str] | None = None
_DEFAULT_HTTPX: httpx.Client | None = None
_CUSTOM_CLIENT: Any = None
_KNOWN_EXTRA_SECRETS: set[str] = set()
_WARNED_AT = 0.0


def _warn_once(msg: str, *, extra: tuple[str, ...] = ()) -> None:
    global _WARNED_AT
    now = time.monotonic()
    if now - _WARNED_AT < 30.0:
        return
    _WARNED_AT = now
    safe = config.redact_secrets(msg, extra=_merged_extra_secrets(extra))
    try:
        sys.stderr.write(f"[langfuse] ⚠ {safe[:260]}\n")
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


def _merged_extra_secrets(extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    with _CLIENT_LOCK:
        known = tuple(_KNOWN_EXTRA_SECRETS)
    return tuple(dict.fromkeys(s for s in (*extra, *_EXTRA_SECRETS.get(), *known) if s and len(s) >= 6))


def _register_extra_secrets(extra: tuple[str, ...]) -> None:
    clean = [s for s in extra if s and len(s) >= 6]
    if not clean:
        return
    with _CLIENT_LOCK:
        if len(_KNOWN_EXTRA_SECRETS) > 64:
            _KNOWN_EXTRA_SECRETS.clear()
        _KNOWN_EXTRA_SECRETS.update(clean)


@contextmanager
def _push_extra_secrets(redact_extra: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    clean = tuple(s for s in redact_extra if s and len(s) >= 6)
    if not clean:
        yield _EXTRA_SECRETS.get()
        return
    _register_extra_secrets(clean)
    tok = _EXTRA_SECRETS.set((*_EXTRA_SECRETS.get(), *clean))
    try:
        yield _EXTRA_SECRETS.get()
    finally:
        _EXTRA_SECRETS.reset(tok)


def _safe_str(val: Any, *, extra: tuple[str, ...], limit: int) -> str:
    return str(sanitize_for_langfuse(str(val), redact_extra=extra, max_str_chars=limit))


def _normalize_trace_id(raw: str | None) -> str | None:
    cleaned = (raw or "").strip().lower().replace("-", "")
    if len(cleaned) == 32 and all(c in "0123456789abcdef" for c in cleaned) and any(c != "0" for c in cleaned):
        return cleaned
    return None


def _normalize_usage(usage: dict[str, int] | None) -> dict[str, int] | None:
    if not isinstance(usage, dict):
        return None
    p, c, t = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0), int(usage.get("total_tokens") or 0)
    if t == 0 and (p or c):
        t = p + c
    if not (p or c or t):
        return None
    cached = min(p, max(0, int(usage.get("cached_tokens") or 0)))
    if cached > 0:
        return {
            "input": max(0, p - cached),
            "input_cached_tokens": cached,
            "output": c,
            "total": t,
        }
    return {"input": p, "output": c, "total": t}


def _normalize_model_params(params: dict[str, Any] | None, *, extra: tuple[str, ...]) -> dict[str, Any] | None:
    if not isinstance(params, dict) or not params:
        return None
    safe = sanitize_for_langfuse(params, redact_extra=extra, max_str_chars=300)
    if not isinstance(safe, dict):
        return None
    return {
        str(k): (
            v if (v is None or isinstance(v, (str, int, float, bool)) or (isinstance(v, list) and all(isinstance(x, str) for x in v)))
            else json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        )
        for k, v in safe.items()
    } or None


# ==================== 1. 纵深脱敏与官方 SDK 脱敏钩子 ====================


def sanitize_for_langfuse(
    value: Any,
    *,
    redact_extra: tuple[str, ...] = (),
    max_str_chars: int = 8_000,
    max_list_items: int = 60,
    max_dict_items: int = 60,
    max_depth: int = 12,
    _depth: int = 0,
) -> Any:
    """递归纵深脱敏与体积裁剪（始终先 `redact_secrets` 再截断，防截断边界残留半截密钥）。"""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    eff = _merged_extra_secrets(redact_extra) if _depth == 0 else redact_extra
    if isinstance(value, str):
        redacted = config.redact_secrets(value, extra=eff)
        if max_str_chars > 0 and len(redacted) > max_str_chars:
            suffix = f"...[truncated, {len(redacted)} chars]"
            return redacted[: max(0, max_str_chars - len(suffix))] + suffix
        return redacted
    if _depth >= max_depth:
        return sanitize_for_langfuse(str(value), redact_extra=eff, max_str_chars=min(max_str_chars, 500), max_depth=max_depth, _depth=max_depth)
    kw = dict(redact_extra=eff, max_str_chars=max_str_chars, max_list_items=max_list_items, max_dict_items=max_dict_items, max_depth=max_depth, _depth=_depth + 1)
    if isinstance(value, dict):
        items = list(value.items())
        out = {str(sanitize_for_langfuse(str(k), redact_extra=eff, max_str_chars=200, max_depth=max_depth, _depth=_depth + 1)): sanitize_for_langfuse(v, **kw) for k, v in items[:max_dict_items]}
        if len(items) > max_dict_items:
            out["_truncated_keys"] = len(items) - max_dict_items
        return out
    if isinstance(value, (list, tuple, set)):
        seq = list(value)
        out_list = [sanitize_for_langfuse(item, **kw) for item in seq[:max_list_items]]
        if len(seq) > max_list_items:
            out_list.append(f"...[{len(seq) - max_list_items} more items truncated]")
        return out_list
    return sanitize_for_langfuse(str(value), redact_extra=eff, max_str_chars=min(max_str_chars, 1_000), max_depth=max_depth, _depth=_depth + 1)


def build_sdk_mask(extra_secrets: tuple[str, ...] = ()):
    """官方 `Langfuse(mask=...)` 回调：输入/输出/元数据序列化前脱敏与长度封顶。"""
    return lambda *, data: sanitize_for_langfuse(data, redact_extra=extra_secrets, max_str_chars=12_000)


def build_mask_otel_spans(extra_secrets: tuple[str, ...] = ()):
    """官方 `Langfuse(mask_otel_spans=...)` 回调：OTel 导出期对全量 Span 属性执行兜底脱敏。"""
    from langfuse import MaskOtelSpansResult, OtelSpanPatch

    def _mask_otel_spans(*, params: Any) -> Any:
        eff = _merged_extra_secrets(extra_secrets)
        patches: dict[Any, Any] = {}
        for identifier, span_data in (params.spans or {}).items():
            updated: dict[str, Any] = {}
            for k, v in (span_data.attributes or {}).items():
                if isinstance(v, str):
                    redacted = config.redact_secrets(v, extra=eff)
                    if redacted != v:
                        updated[k] = redacted
                elif isinstance(v, (list, tuple)) and all(isinstance(x, str) for x in v):
                    redacted_seq = tuple(config.redact_secrets(x, extra=eff) for x in v)
                    if redacted_seq != tuple(v):
                        updated[k] = redacted_seq
            if updated:
                patches[identifier] = OtelSpanPatch(set_attributes=updated)
        return MaskOtelSpansResult(span_patches=patches)

    return _mask_otel_spans


# ==================== 2. 官方 SDK 按需懒初始化与生命周期 ====================


def _build_default_sdk_client(host: str, public_key: str, secret_key: str) -> tuple[Any, httpx.Client]:
    from langfuse import Langfuse

    _register_extra_secrets((secret_key,))
    http_client = httpx.Client(timeout=float(_DEFAULT_TIMEOUT_S), trust_env=False)
    client = Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url=host,
        timeout=_DEFAULT_TIMEOUT_S,
        flush_at=_DEFAULT_FLUSH_AT,
        flush_interval=_DEFAULT_FLUSH_INTERVAL_S,
        httpx_client=http_client,
        mask=build_sdk_mask((secret_key,)),
        mask_otel_spans=build_mask_otel_spans((secret_key,)),
    )
    return client, http_client


def _safe_close(client: Any, http_client: httpx.Client | None = None) -> None:
    for obj, fn in ((client, "shutdown"), (http_client, "close")):
        if obj is not None:
            try:
                getattr(obj, fn)()
            except Exception:  # noqa: BLE001
                pass


def _get_client() -> Any:
    if _TRACE_SUPPRESSED.get():
        return None
    with _CLIENT_LOCK:
        if _CUSTOM_CLIENT is not None:
            return _CUSTOM_CLIENT
        if not config.langfuse_enabled():
            return None
        creds = (config.langfuse_host(), config.langfuse_public_key(), config.langfuse_secret_key())
        global _DEFAULT_CLIENT, _DEFAULT_CREDS, _DEFAULT_HTTPX
        if _DEFAULT_CLIENT is None or _DEFAULT_CREDS != creds:
            _safe_close(_DEFAULT_CLIENT, _DEFAULT_HTTPX)
            _DEFAULT_CLIENT = _DEFAULT_HTTPX = _DEFAULT_CREDS = None
            try:
                _DEFAULT_CLIENT, _DEFAULT_HTTPX = _build_default_sdk_client(*creds)
                _DEFAULT_CREDS = creds
            except Exception as e:  # noqa: BLE001
                _warn_once(f"初始化官方 Langfuse SDK 失败(已 fail-open 忽略): {type(e).__name__}: {e}")
                return None
        return _DEFAULT_CLIENT


def configure_client(client: Any) -> None:
    """注入官方 `Langfuse` 实例（供单测挂载 InMemorySpanExporter 与 httpx.MockTransport）。"""
    global _CUSTOM_CLIENT
    with _CLIENT_LOCK:
        _CUSTOM_CLIENT = client


def reset_client() -> None:
    """关闭并清空默认/自定义客户端与 SDK 全局资源池（供单测隔离使用）。"""
    global _DEFAULT_CLIENT, _DEFAULT_CREDS, _DEFAULT_HTTPX, _CUSTOM_CLIENT
    with _CLIENT_LOCK:
        old_def, old_cust, old_http = _DEFAULT_CLIENT, _CUSTOM_CLIENT, _DEFAULT_HTTPX
        _DEFAULT_CLIENT = _CUSTOM_CLIENT = _DEFAULT_HTTPX = _DEFAULT_CREDS = None
        _KNOWN_EXTRA_SECRETS.clear()
    _safe_close(old_def, old_http)
    _safe_close(old_cust)
    if (rm_mod := sys.modules.get("langfuse._client.resource_manager")) is not None:
        try:
            rm_mod.LangfuseResourceManager.reset()
        except Exception:  # noqa: BLE001
            pass


def is_enabled() -> bool:
    """未配置或处于 suppress_tracing 时返回 False（零开销短路）。"""
    if _TRACE_SUPPRESSED.get():
        return False
    with _CLIENT_LOCK:
        if _CUSTOM_CLIENT is not None:
            return True
    return config.langfuse_enabled()


def is_tracing_active() -> bool:
    """当前上下文是否处于活跃 Trace 内（兼容外部直接调用官方 SDK 开启的 Trace）。"""
    if _TRACE_SUPPRESSED.get() or (client := _get_client()) is None:
        return False
    if _IN_TRACE.get():
        return True
    try:
        return bool(client.get_current_trace_id())
    except Exception:  # noqa: BLE001
        return False


def current_trace_id() -> str | None:
    if _TRACE_SUPPRESSED.get() or (client := _get_client()) is None:
        return None
    try:
        return client.get_current_trace_id()
    except Exception:  # noqa: BLE001
        return None


def current_observation_id() -> str | None:
    if _TRACE_SUPPRESSED.get() or (client := _get_client()) is None:
        return None
    try:
        return client.get_current_observation_id()
    except Exception:  # noqa: BLE001
        return None


@contextmanager
def suppress_tracing() -> Iterator[None]:
    """在当前上下文内临时禁用 Langfuse 上报（如 eval --no-langfuse）。"""
    tok = _TRACE_SUPPRESSED.set(True)
    try:
        yield
    finally:
        _TRACE_SUPPRESSED.reset(tok)


# ==================== 3. 薄观测句柄与上下文门面 ====================


class _ObsHandle:
    """透传官方 SDK Observation 对象的薄句柄（未启用时退化为零开销 no-op）。"""

    def __init__(self, obs: Any = None, *, extra: tuple[str, ...] = ()) -> None:
        self._obs = obs
        self._extra = extra
        self.span_id: str | None = obs.id if obs is not None else None
        self.trace_id: str | None = obs.trace_id if obs is not None else None

    @property
    def active(self) -> bool:
        return self._obs is not None

    def update(
        self,
        *,
        input: Any = ...,  # noqa: A002
        output: Any = ...,
        model: str | None = None,
        usage: dict[str, int] | None = None,
        model_parameters: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        level: str | None = None,
        status_message: str | None = None,
    ) -> None:
        if self._obs is None:
            return
        upd: dict[str, Any] = {}
        if input is not ...:
            upd["input"] = input
        if output is not ...:
            upd["output"] = output
        if model is not None:
            upd["model"] = _safe_str(model, extra=self._extra, limit=120)
        if usage_details := _normalize_usage(usage):
            upd["usage_details"] = usage_details
        if norm_params := _normalize_model_params(model_parameters, extra=self._extra):
            upd["model_parameters"] = norm_params
        if metadata:
            upd["metadata"] = metadata
        if level and level in _VALID_LEVELS:
            upd["level"] = level
        if status_message:
            upd["status_message"] = _safe_str(status_message, extra=self._extra, limit=400)
        if upd:
            try:
                self._obs.update(**upd)
            except Exception:  # noqa: BLE001
                pass


class SpanHandle(_ObsHandle):
    """嵌套 Span / Generation 句柄（供调用方区分嵌套 Span 与 Root Trace）。"""


class RetrieverSpanHandle(SpanHandle):
    """RAG Retriever Span 句柄（上报 mode / hits / top_scores / degraded / latency_ms，严格 Fail-Open）。"""

    def record_result(
        self,
        *,
        mode: str,
        dense_hits: int = 0,
        sparse_hits: int = 0,
        fused_hits: int = 0,
        returned_hits: int = 0,
        top_scores: list[float] | None = None,
        degraded: bool = False,
        degrade_reason: str = "",
        latency_ms: dict[str, float] | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> None:
        if not self.active:
            return
        safe_reason = _safe_str(degrade_reason, extra=self._extra, limit=240) if degrade_reason else ""
        scores = [round(float(s), 6) for s in (top_scores or ())[:10]]
        lat = {str(k): round(float(v), 2) for k, v in (latency_ms or {}).items()}
        meta: dict[str, Any] = {
            "mode": str(mode),
            "dense_hits": int(dense_hits),
            "sparse_hits": int(sparse_hits),
            "fused_hits": int(fused_hits),
            "returned_hits": int(returned_hits),
            "top_scores": scores,
            "degraded": bool(degraded),
            "latency_ms": lat,
        }
        if safe_reason:
            meta["degrade_reason"] = safe_reason
        if isinstance(extra_metadata, dict) and extra_metadata:
            meta.update(sanitize_for_langfuse(extra_metadata, redact_extra=self._extra, max_str_chars=300))
        self.update(
            output={
                "mode": str(mode),
                "returned_hits": int(returned_hits),
                "degraded": bool(degraded),
                "top_scores": scores,
            },
            metadata=meta,
            level="WARNING" if degraded else "DEFAULT",
            status_message=safe_reason or None,
        )


class TraceHandle(_ObsHandle):
    """Root Trace 句柄（支持在结束前动态追加 Trace Tags）。"""

    def __init__(self, obs: Any = None, *, name: str = "", tags: list[str] | None = None, extra: tuple[str, ...] = ()) -> None:
        super().__init__(obs, extra=extra)
        self.root_span_id = self.span_id
        self.name = name
        self.tags: list[str] = list(tags or ())

    def update(self, *, tags: list[str] | None = None, **kwargs: Any) -> None:  # type: ignore[override]
        if self._obs is None:
            return
        if tags:
            added = False
            for t in tags:
                if t and t not in self.tags:
                    self.tags.append(t)
                    added = True
            if added:
                from langfuse import propagate_attributes

                safe_tags = [_safe_str(t, extra=self._extra, limit=80) for t in self.tags if t]
                if safe_tags:
                    try:
                        with propagate_attributes(tags=safe_tags):
                            pass
                    except Exception:  # noqa: BLE001
                        pass
        super().update(**kwargs)


def _enter_experiment_context(stack: ExitStack, root_obs: Any, exp: dict[str, Any], extra: tuple[str, ...]) -> None:
    """绑定官方 SDK v4/v5 原生 `langfuse.experiment.*` 传播属性与预期输出。"""
    from langfuse import LangfuseOtelSpanAttributes
    from langfuse._client.propagation import _propagate_attributes

    exp_meta = exp.get("metadata")
    prop_exp = {
        "experiment_id": _safe_str(exp.get("id") or exp.get("name") or "experiment", extra=extra, limit=160),
        "experiment_name": _safe_str(exp.get("name") or exp.get("id") or "experiment", extra=extra, limit=160),
        "experiment_dataset_id": _safe_str(exp["dataset_id"], extra=extra, limit=160) if exp.get("dataset_id") else None,
        "experiment_item_id": _safe_str(exp["item_id"], extra=extra, limit=160) if exp.get("item_id") else root_obs.id,
        "experiment_item_root_observation_id": root_obs.id,
        "experiment_metadata": (
            json.dumps(sanitize_for_langfuse(exp_meta, redact_extra=extra, max_str_chars=1_000), ensure_ascii=False, separators=(",", ":"))
            if isinstance(exp_meta, dict) and exp_meta
            else None
        ),
    }
    if (otel_span := getattr(root_obs, "_otel_span", None)) is not None:
        if exp.get("description"):
            otel_span.set_attribute(LangfuseOtelSpanAttributes.EXPERIMENT_DESCRIPTION, _safe_str(exp["description"], extra=extra, limit=400))
        if exp.get("expected_output") is not None:
            safe_exp = sanitize_for_langfuse(exp["expected_output"], redact_extra=extra, max_str_chars=4_000)
            otel_span.set_attribute(
                LangfuseOtelSpanAttributes.EXPERIMENT_ITEM_EXPECTED_OUTPUT,
                safe_exp if isinstance(safe_exp, str) else json.dumps(safe_exp, ensure_ascii=False, separators=(",", ":")),
            )
    stack.enter_context(_propagate_attributes(experiment=prop_exp))  # type: ignore[arg-type]


@contextmanager
def trace_scope(
    name: str,
    *,
    input: Any = None,  # noqa: A002
    metadata: dict[str, Any] | None = None,
    tags: list[str] | None = None,
    session_id: str | None = None,
    user_id: str | None = None,
    environment: str | None = None,
    observation_type: str = "agent",
    experiment: dict[str, Any] | None = None,
    trace_id: str | None = None,
    redact_extra: tuple[str, ...] = (),
) -> Iterator[TraceHandle]:
    """开启官方 Langfuse SDK Root Trace（自动传播 Trace/Experiment 属性，退出时同步 flush）。"""
    if (client := _get_client()) is None:
        yield TraceHandle(None, name=name)
        return

    from langfuse import propagate_attributes

    obs_type = observation_type if observation_type in _VALID_OBS_TYPES else "span"
    norm_tid = _normalize_trace_id(trace_id)
    with _push_extra_secrets(redact_extra) as extra:
        safe_name = _safe_str(name, extra=extra, limit=160)
        safe_tags = [_safe_str(t, extra=extra, limit=80) for t in (tags or ()) if t]
        eff_env = "sdk-experiment" if (isinstance(experiment, dict) and experiment) else (
            _safe_str(environment, extra=extra, limit=40) if environment else None
        )
        tok_in = _IN_TRACE.set(True)
        try:
            with ExitStack() as stack:
                root_obs = stack.enter_context(
                    client.start_as_current_observation(
                        name=safe_name,
                        as_type=obs_type,
                        input=input,
                        metadata=metadata,
                        trace_context={"trace_id": norm_tid} if norm_tid else None,
                    )
                )
                stack.enter_context(
                    propagate_attributes(
                        trace_name=safe_name,
                        tags=safe_tags or None,
                        session_id=_safe_str(session_id, extra=extra, limit=160) if session_id else None,
                        user_id=_safe_str(user_id, extra=extra, limit=160) if user_id else None,
                        environment=eff_env,
                    )
                )
                if isinstance(experiment, dict) and experiment:
                    _enter_experiment_context(stack, root_obs, experiment, extra)
                handle = TraceHandle(root_obs, name=safe_name, tags=safe_tags, extra=extra)
                try:
                    yield handle
                except BaseException as exc:
                    handle.update(
                        level="ERROR",
                        status_message=f"{type(exc).__name__}: {exc}",
                        metadata={"exception_type": type(exc).__name__, "exception": _safe_str(exc, extra=extra, limit=400)},
                    )
                    raise
        finally:
            _IN_TRACE.reset(tok_in)
            flush()


@contextmanager
def span_scope(
    name: str,
    *,
    input: Any = None,  # noqa: A002
    metadata: dict[str, Any] | None = None,
    level: str = "DEFAULT",
    observation_type: str = "span",
    model: str | None = None,
    model_parameters: dict[str, Any] | None = None,
    redact_extra: tuple[str, ...] = (),
) -> Iterator[SpanHandle]:
    """在当前活跃 Trace 下开启嵌套 Observation（由官方 SDK 后台异步增量导出）。"""
    if not is_tracing_active() or (client := _get_client()) is None:
        yield SpanHandle(None)
        return
    obs_type = observation_type if observation_type in _VALID_OBS_TYPES else "span"
    with _push_extra_secrets(redact_extra) as extra:
        kw: dict[str, Any] = {
            "name": _safe_str(name, extra=extra, limit=160),
            "as_type": obs_type,
            "input": input,
            "metadata": metadata,
            "level": level if level in _VALID_LEVELS else "DEFAULT",
        }
        if model is not None:
            kw["model"] = _safe_str(model, extra=extra, limit=120)
        if norm_params := _normalize_model_params(model_parameters, extra=extra):
            kw["model_parameters"] = norm_params
        with client.start_as_current_observation(**kw) as obs:
            handle = SpanHandle(obs, extra=extra)
            try:
                yield handle
            except BaseException as exc:
                handle.update(level="ERROR", status_message=f"{type(exc).__name__}: {exc}")
                raise


def generation_scope(
    name: str,
    *,
    model: str,
    input: Any = None,  # noqa: A002
    model_parameters: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    redact_extra: tuple[str, ...] = (),
):
    """官方 SDK Generation 观测上下文快捷入口（自动记录真实起止耗时）。"""
    return span_scope(
        name,
        input=input,
        metadata=metadata,
        observation_type="generation",
        model=model,
        model_parameters=model_parameters,
        redact_extra=redact_extra,
    )


@contextmanager
def start_retriever_span(
    name: str = "rag_retrieve",
    *,
    query: str = "",
    filters: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    redact_extra: tuple[str, ...] = (),
) -> Iterator[RetrieverSpanHandle]:
    """开启官方 SDK `retriever` 类型嵌套 Span（未开启 Langfuse 时零开销空操作，严格 Fail-Open）。"""
    if not is_tracing_active() or (client := _get_client()) is None:
        yield RetrieverSpanHandle(None)
        return
    with _push_extra_secrets(redact_extra) as extra:
        safe_input = {
            "query": _safe_str(query, extra=extra, limit=600),
            "filters": sanitize_for_langfuse(filters or {}, redact_extra=extra, max_str_chars=240),
        }
        safe_meta = (
            sanitize_for_langfuse(metadata, redact_extra=extra, max_str_chars=400)
            if metadata
            else None
        )
        with client.start_as_current_observation(
            name=_safe_str(name, extra=extra, limit=160),
            as_type="retriever",
            input=safe_input,
            metadata=safe_meta,
        ) as obs:
            handle = RetrieverSpanHandle(obs, extra=extra)
            try:
                yield handle
            except BaseException as exc:
                handle.update(level="ERROR", status_message=f"{type(exc).__name__}: {exc}")
                raise


def record_generation(
    *,
    name: str,
    model: str,
    start_time: int | float | str | None = None,
    end_time: int | float | str | None = None,
    input: Any = None,  # noqa: A002
    output: Any = None,
    usage: dict[str, int] | None = None,
    model_parameters: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    level: str = "DEFAULT",
    status_message: str | None = None,
    redact_extra: tuple[str, ...] = (),
) -> str | None:
    """一次性记录单条 Generation（推荐优先使用 `generation_scope` 自动打点真实耗时）。"""
    del start_time, end_time
    with generation_scope(name, model=model, input=input, model_parameters=model_parameters, metadata=metadata, redact_extra=redact_extra) as gen:
        if not gen.active:
            return None
        gen.update(output=output, usage=usage, level=level, status_message=status_message)
        return gen.span_id


# ==================== 4. 评测 Scores / Datasets / Flush 薄封装 ====================


def record_score(
    *,
    name: str,
    value: float | int | str,
    trace_id: str | None = None,
    observation_id: str | None = None,
    comment: str = "",
    data_type: str = "NUMERIC",
    score_id: str | None = None,
    redact_extra: tuple[str, ...] = (),
) -> bool:
    """通过官方 SDK `create_score` 批量队列上报分数（前置脱敏，严格 fail-open）。"""
    client = _get_client()
    tid = trace_id or current_trace_id()
    if client is None or not tid:
        return False
    extra = _merged_extra_secrets(redact_extra)
    try:
        client.create_score(
            name=_safe_str(name, extra=extra, limit=120),
            value=value if isinstance(value, (int, float)) else _safe_str(value, extra=extra, limit=200),
            trace_id=tid,
            observation_id=observation_id,
            score_id=score_id,
            data_type=data_type,
            comment=_safe_str(comment, extra=extra, limit=500) if comment else None,
        )
        return True
    except Exception as e:  # noqa: BLE001
        _warn_once(f"create_score 失败(已忽略): {type(e).__name__}: {e}", extra=extra)
        return False


def upsert_dataset(name: str, *, description: str = "", metadata: dict[str, Any] | None = None) -> str | None:
    """通过官方 SDK `create_dataset` 幂等创建/更新 Dataset（严格 fail-open）。"""
    if (client := _get_client()) is None or not name:
        return None
    extra = _merged_extra_secrets()
    safe_name = _safe_str(name, extra=extra, limit=160)
    try:
        ds = client.create_dataset(
            name=safe_name,
            description=_safe_str(description, extra=extra, limit=600) if description else None,
            metadata=sanitize_for_langfuse(metadata, redact_extra=extra, max_str_chars=1_000) if metadata else None,
        )
        return str(getattr(ds, "id", "") or safe_name)
    except Exception as e:  # noqa: BLE001
        _warn_once(f"create_dataset 失败(已忽略): {type(e).__name__}: {e}", extra=extra)
        return None


def upsert_dataset_item(
    *,
    dataset_name: str,
    item_id: str,
    input: Any,  # noqa: A002
    expected_output: Any = None,
    metadata: dict[str, Any] | None = None,
) -> bool:
    """通过官方 SDK `create_dataset_item` 幂等写入单条 Dataset Item（严格 fail-open）。"""
    if (client := _get_client()) is None or not dataset_name or not item_id:
        return False
    extra = _merged_extra_secrets()
    try:
        client.create_dataset_item(
            dataset_name=_safe_str(dataset_name, extra=extra, limit=160),
            id=_safe_str(item_id, extra=extra, limit=160),
            input=sanitize_for_langfuse(input, redact_extra=extra, max_str_chars=4_000),
            expected_output=sanitize_for_langfuse(expected_output, redact_extra=extra, max_str_chars=4_000) if expected_output is not None else None,
            metadata=sanitize_for_langfuse(metadata, redact_extra=extra, max_str_chars=1_000) if metadata else None,
        )
        return True
    except Exception as e:  # noqa: BLE001
        _warn_once(f"create_dataset_item 失败(已忽略): {type(e).__name__}: {e}", extra=extra)
        return False


def flush(*, timeout_s: float | None = None) -> bool:
    """排空官方 SDK 的 OTel Span 与 Score 队列（严格 fail-open，未启用时零开销）。"""
    del timeout_s
    if (client := _get_client()) is None:
        return False
    try:
        client.flush()
        return True
    except Exception as e:  # noqa: BLE001
        _warn_once(f"flush 异常(已忽略): {type(e).__name__}: {e}")
        return False
