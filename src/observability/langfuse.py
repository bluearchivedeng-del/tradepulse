"""轻量零新增依赖 Langfuse v4 原生 OTLP/HTTP JSON 客户端与 contextvars 嵌套追踪内核。

核心协议与工程约束（对齐 Langfuse v4 Observations-first 架构）：
  1. 原生 OTLP/HTTP JSON 实时上报：直连 `POST /api/public/otel/v1/traces`，携带 Basic Auth 与
     `x-langfuse-ingestion-version: 4`；采用标准 32 位十六进制 `traceId`、16 位十六进制 `spanId`、
     纳秒时间戳与 `langfuse.observation.*` / `langfuse.trace.*` / `langfuse.experiment.*` 语义属性，
     同时兼容最新自托管 Langfuse v4 与 Langfuse Cloud，且零新增第三方依赖（不引入重型 OTel/protobuf 栈）。
  2. 默认关闭、零开销：LANGFUSE_HOST / LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY 任一为空时
     全链路直接短路跳过（不建连接、不启后台线程、不做序列化）。
  3. 边运行边增量上报 + 退出兜底 flush：节点/工具/LLM 完成时即刻入队并唤醒轻量后台 daemon 线程推送，
     根 Trace 退出时写入完整根 Span 并短超时同步排空。
  4. 严格 Fail-Open 与纵深脱敏：所有字段先执行 `config.redact_secrets()` 再截断（防边界残留半截密钥）；
     强制 `trust_env=False` 防止本地地址误走代理；网络/HTTP 异常静默吞错并短时退避，绝不拖垮主流程。
"""
from __future__ import annotations

import atexit
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import datetime as _dt
import json
import secrets
import sys
import threading
import time
from typing import Any, Iterator
import uuid

import httpx

from .. import config

_SDK_NAME = "tradepulse-httpx-otel"
_SDK_VERSION = "2.0.0"
_OTEL_TRACES_PATH = "/api/public/otel/v1/traces"
_OTEL_INGESTION_HEADERS = {"x-langfuse-ingestion-version": "4"}
_HTTPX_CLIENT_CLS = httpx.Client

_DEFAULT_TIMEOUT_S = 3.0
_DEFAULT_FLUSH_INTERVAL_S = 1.0
_DEFAULT_MAX_BATCH_SPANS = 25
_DEFAULT_MAX_BATCH_BYTES = 400_000
_DEFAULT_MAX_QUEUE_SPANS = 2000
_TRANSPORT_COOLDOWN_S = 30.0
_TRANSPORT_FAIL_THRESHOLD = 2

_VALID_OBS_TYPES = frozenset({
    "span",
    "generation",
    "event",
    "embedding",
    "agent",
    "tool",
    "chain",
    "retriever",
    "guardrail",
    "evaluator",
})


@dataclass
class _TraceContext:
    """跨子 Span 传播的 Langfuse v4 Trace / Experiment 上下文（Observations-first 过滤必需）。"""

    trace_id: str
    root_span_id: str
    trace_name: str
    tags: list[str] = field(default_factory=list)
    session_id: str | None = None
    user_id: str | None = None
    environment: str | None = None
    experiment: dict[str, Any] | None = None


_CURRENT_TRACE_CTX: ContextVar[_TraceContext | None] = ContextVar("tp_lf_trace_ctx", default=None)
_OBSERVATION_STACK: ContextVar[tuple[str, ...]] = ContextVar("tp_lf_obs_stack", default=())
_ACTIVE_CLIENT: ContextVar["LangfuseClient | None"] = ContextVar("tp_lf_client", default=None)
_TRACE_SUPPRESSED: ContextVar[bool] = ContextVar("tp_lf_suppressed", default=False)

_CLIENT_LOCK = threading.Lock()
_DEFAULT_CLIENT: "LangfuseClient | None" = None
_DEFAULT_CLIENT_CREDS: tuple[str, str, str] | None = None
_CUSTOM_CLIENT: "LangfuseClient | None" = None


def utc_now_ns() -> int:
    """生成 OTLP 标准 UTC Unix 纳秒时间戳。"""
    return time.time_ns()


def utc_now_iso() -> str:
    """生成 UTC ISO-8601 毫秒时间戳（兼容外部调用与日志留痕）。"""
    now = _dt.datetime.now(_dt.timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _to_unix_nano_str(ts: int | float | str | None) -> str:
    if ts is None:
        return str(utc_now_ns())
    if isinstance(ts, int):
        return str(ts)
    if isinstance(ts, float):
        return str(int(ts))
    s = str(ts).strip()
    if s.isdigit():
        return s
    try:
        dt = _dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        return str(int(dt.timestamp() * 1_000_000_000))
    except ValueError:
        return str(utc_now_ns())


def _new_trace_id() -> str:
    """生成 32 位小写十六进制 OTel Trace ID（16 字节，无连字符）。"""
    tid = uuid.uuid4().hex
    return tid if any(ch != "0" for ch in tid) else secrets.token_hex(16)


def _new_span_id() -> str:
    """生成 16 位小写十六进制 OTel Span ID（8 字节，无连字符）。"""
    sid = secrets.token_hex(8)
    return sid if any(ch != "0" for ch in sid) else "0000000000000001"


def _normalize_trace_id(raw: str | None) -> str:
    if not raw:
        return _new_trace_id()
    cleaned = raw.strip().lower().replace("-", "")
    if len(cleaned) == 32 and all(c in "0123456789abcdef" for c in cleaned) and any(c != "0" for c in cleaned):
        return cleaned
    return _new_trace_id()


def sanitize_for_langfuse(
    value: Any,
    *,
    redact_extra: tuple[str, ...] = (),
    max_str_chars: int = 8_000,
    max_list_items: int = 60,
    max_dict_items: int = 60,
    max_depth: int = 8,
    _depth: int = 0,
) -> Any:
    """递归执行纵深密钥脱敏与可控体积裁剪（始终先脱敏再截断，确保不残留半截密钥）。"""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        redacted = config.redact_secrets(value, extra=redact_extra)
        if max_str_chars > 0 and len(redacted) > max_str_chars:
            suffix = f"...[truncated, {len(redacted)} chars]"
            keep = max(0, max_str_chars - len(suffix))
            return redacted[:keep] + suffix
        return redacted
    if _depth >= max_depth:
        return sanitize_for_langfuse(
            str(value),
            redact_extra=redact_extra,
            max_str_chars=min(max_str_chars, 500),
            max_depth=max_depth,
            _depth=max_depth,
        )
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        items = list(value.items())
        for idx, (k, v) in enumerate(items):
            if idx >= max_dict_items:
                out["_truncated_keys"] = len(items) - max_dict_items
                break
            safe_k = sanitize_for_langfuse(
                str(k),
                redact_extra=redact_extra,
                max_str_chars=200,
                max_depth=max_depth,
                _depth=_depth + 1,
            )
            out[str(safe_k)] = sanitize_for_langfuse(
                v,
                redact_extra=redact_extra,
                max_str_chars=max_str_chars,
                max_list_items=max_list_items,
                max_dict_items=max_dict_items,
                max_depth=max_depth,
                _depth=_depth + 1,
            )
        return out
    if isinstance(value, (list, tuple, set)):
        seq = list(value)
        clipped = seq[:max_list_items]
        out_list = [
            sanitize_for_langfuse(
                item,
                redact_extra=redact_extra,
                max_str_chars=max_str_chars,
                max_list_items=max_list_items,
                max_dict_items=max_dict_items,
                max_depth=max_depth,
                _depth=_depth + 1,
            )
            for item in clipped
        ]
        if len(seq) > max_list_items:
            out_list.append(f"...[{len(seq) - max_list_items} more items truncated]")
        return out_list
    return sanitize_for_langfuse(
        str(value),
        redact_extra=redact_extra,
        max_str_chars=min(max_str_chars, 1_000),
        max_depth=max_depth,
        _depth=_depth + 1,
    )


def _clean_none_fields(body: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if v is not None}


def _to_json_str(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _otel_attr(key: str, value: Any) -> dict[str, Any] | None:
    """将 Python 值编码为 OTLP/HTTP JSON KeyValue 属性。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    if isinstance(value, str):
        return {"key": key, "value": {"stringValue": value}}
    if isinstance(value, (list, tuple)) and all(isinstance(x, str) for x in value):
        return {
            "key": key,
            "value": {"arrayValue": {"values": [{"stringValue": x} for x in value]}},
        }
    return {"key": key, "value": {"stringValue": json.dumps(value, ensure_ascii=False, separators=(",", ":"))}}


def _append_attr(attrs: list[dict[str, Any]], key: str, value: Any) -> None:
    item = _otel_attr(key, value)
    if item is not None:
        attrs.append(item)


def _append_metadata_attrs(attrs: list[dict[str, Any]], prefix: str, metadata: dict[str, Any] | None) -> None:
    if not isinstance(metadata, dict):
        return
    for mk, mv in metadata.items():
        if mv is None:
            continue
        sub_key = f"{prefix}.{mk}"
        if isinstance(mv, (bool, int, float, str)):
            _append_attr(attrs, sub_key, mv)
        else:
            _append_attr(attrs, sub_key, json.dumps(mv, ensure_ascii=False, separators=(",", ":")))


def _append_propagated_trace_attrs(
    attrs: list[dict[str, Any]],
    ctx: _TraceContext,
    *,
    is_root: bool,
    extra_secrets: tuple[str, ...],
) -> None:
    """按 Langfuse v4 Observations-first 规范向每个 Span 传播 Trace 与 Experiment 过滤属性。"""
    _append_attr(attrs, "langfuse.trace.name", str(sanitize_for_langfuse(ctx.trace_name, redact_extra=extra_secrets, max_str_chars=160)))
    if ctx.tags:
        safe_tags = [str(sanitize_for_langfuse(t, redact_extra=extra_secrets, max_str_chars=80)) for t in ctx.tags if t]
        if safe_tags:
            _append_attr(attrs, "langfuse.trace.tags", safe_tags)
    if ctx.session_id:
        _append_attr(attrs, "langfuse.session.id", str(sanitize_for_langfuse(ctx.session_id, redact_extra=extra_secrets, max_str_chars=160)))
    if ctx.user_id:
        _append_attr(attrs, "langfuse.user.id", str(sanitize_for_langfuse(ctx.user_id, redact_extra=extra_secrets, max_str_chars=160)))
    if ctx.environment:
        _append_attr(attrs, "langfuse.environment", str(sanitize_for_langfuse(ctx.environment, redact_extra=extra_secrets, max_str_chars=80)))

    exp = ctx.experiment
    if isinstance(exp, dict) and exp:
        if exp.get("id"):
            _append_attr(attrs, "langfuse.experiment.id", str(sanitize_for_langfuse(exp["id"], redact_extra=extra_secrets, max_str_chars=160)))
        if exp.get("name"):
            _append_attr(attrs, "langfuse.experiment.name", str(sanitize_for_langfuse(exp["name"], redact_extra=extra_secrets, max_str_chars=160)))
        if exp.get("dataset_id"):
            _append_attr(attrs, "langfuse.experiment.dataset.id", str(sanitize_for_langfuse(exp["dataset_id"], redact_extra=extra_secrets, max_str_chars=160)))
        if exp.get("item_id"):
            _append_attr(attrs, "langfuse.experiment.item.id", str(sanitize_for_langfuse(exp["item_id"], redact_extra=extra_secrets, max_str_chars=160)))
        # Langfuse v4 关键约定：必须精确等于该实验项根 Span 的 16 位十六进制 spanId
        _append_attr(attrs, "langfuse.experiment.item.root_observation_id", ctx.root_span_id)
        if is_root:
            if exp.get("description"):
                _append_attr(
                    attrs,
                    "langfuse.experiment.description",
                    str(sanitize_for_langfuse(exp["description"], redact_extra=extra_secrets, max_str_chars=400)),
                )
            if exp.get("expected_output") is not None:
                safe_exp = sanitize_for_langfuse(exp["expected_output"], redact_extra=extra_secrets, max_str_chars=4_000)
                _append_attr(attrs, "langfuse.experiment.item.expected_output", _to_json_str(safe_exp))
            if isinstance(exp.get("metadata"), dict):
                safe_em = sanitize_for_langfuse(exp["metadata"], redact_extra=extra_secrets, max_str_chars=1_000)
                _append_metadata_attrs(attrs, "langfuse.experiment.metadata", safe_em)


def _build_otel_span(
    *,
    trace_id: str,
    span_id: str,
    parent_span_id: str | None,
    name: str,
    start_time_ns: str,
    end_time_ns: str,
    attributes: list[dict[str, Any]],
    level: str = "DEFAULT",
    status_message: str | None = None,
) -> dict[str, Any]:
    span: dict[str, Any] = {
        "traceId": trace_id,
        "spanId": span_id,
        "name": name,
        "kind": 1,  # SPAN_KIND_INTERNAL
        "startTimeUnixNano": start_time_ns,
        "endTimeUnixNano": end_time_ns,
        "attributes": attributes,
        "status": (
            {"code": 2, "message": status_message or "ERROR"}
            if level == "ERROR"
            else {"code": 1}
        ),
    }
    if parent_span_id:
        span["parentSpanId"] = parent_span_id
    return span


class LangfuseClient:
    """纯 httpx Langfuse v4 轻量客户端（OTLP/HTTP JSON 增量后台推送 + Scores/Datasets REST + fail-open）。"""

    def __init__(
        self,
        *,
        host: str,
        public_key: str,
        secret_key: str,
        timeout_s: float = _DEFAULT_TIMEOUT_S,
        flush_interval_s: float = _DEFAULT_FLUSH_INTERVAL_S,
        max_batch_events: int = _DEFAULT_MAX_BATCH_SPANS,
        max_batch_bytes: int = _DEFAULT_MAX_BATCH_BYTES,
        max_queue_events: int = _DEFAULT_MAX_QUEUE_SPANS,
        async_flush: bool = True,
        transport: httpx.BaseTransport | None = None,
        cooldown_s: float = _TRANSPORT_COOLDOWN_S,
    ) -> None:
        self.host = host.rstrip("/")
        self.public_key = public_key
        self.secret_key = secret_key
        self.timeout_s = max(0.2, float(timeout_s))
        self.flush_interval_s = max(0.05, float(flush_interval_s))
        self.max_batch_events = max(1, int(max_batch_events))
        self.max_batch_bytes = max(16_384, int(max_batch_bytes))
        self.max_queue_events = max(10, int(max_queue_events))
        self.async_flush = bool(async_flush)
        self._transport = transport
        self._cooldown_s = max(0.0, float(cooldown_s))

        self._queue: deque[dict[str, Any]] = deque()
        self._queue_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._wake_event = threading.Event()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._http_client: httpx.Client | None = None

        self._warned_at = 0.0
        self._consecutive_transport_errors = 0
        self._cooldown_until = 0.0
        self.error_count = 0
        self.dropped_count = 0

    def _warn_once(self, msg: str) -> None:
        now = time.monotonic()
        if now - self._warned_at < 30.0:
            return
        self._warned_at = now
        safe = config.redact_secrets(msg, extra=(self.secret_key,))
        try:
            sys.stderr.write(f"[langfuse] ⚠ {safe[:260]}\n")
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass

    def _get_http_client(self) -> httpx.Client:
        if self._http_client is None or getattr(self._http_client, "is_closed", False):
            self._http_client = _HTTPX_CLIENT_CLS(
                base_url=self.host,
                auth=(self.public_key, self.secret_key),
                timeout=httpx.Timeout(
                    connect=min(2.0, self.timeout_s),
                    read=self.timeout_s,
                    write=self.timeout_s,
                    pool=min(2.0, self.timeout_s),
                ),
                trust_env=False,
                transport=self._transport,
                headers={"Content-Type": "application/json"},
            )
        return self._http_client

    def _ensure_worker_started(self) -> None:
        if not self.async_flush:
            return
        if self._worker is not None and self._worker.is_alive():
            return
        with self._queue_lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._stop_event.clear()
            t = threading.Thread(target=self._worker_loop, name="tradepulse-langfuse", daemon=True)
            self._worker = t
            t.start()

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            self._wake_event.wait(timeout=self.flush_interval_s)
            self._wake_event.clear()
            if self._stop_event.is_set():
                break
            try:
                self._drain_queue_once(max_batches=4)
            except Exception as e:  # noqa: BLE001
                self.error_count += 1
                self._warn_once(f"后台上报异常(已 fail-open 忽略): {type(e).__name__}: {e}")

    def _in_cooldown(self) -> bool:
        return self._cooldown_s > 0 and time.monotonic() < self._cooldown_until

    def _note_success(self) -> None:
        self._consecutive_transport_errors = 0
        self._cooldown_until = 0.0

    def _note_transport_failure(self, err_desc: str) -> None:
        self.error_count += 1
        self._consecutive_transport_errors += 1
        if self._cooldown_s > 0 and self._consecutive_transport_errors >= _TRANSPORT_FAIL_THRESHOLD:
            self._cooldown_until = time.monotonic() + self._cooldown_s
        self._warn_once(err_desc)

    def _post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[bool, Any]:
        if self._in_cooldown():
            return False, None
        try:
            body_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except Exception as e:  # noqa: BLE001
            self.error_count += 1
            self._warn_once(f"序列化上报载荷失败({path}): {type(e).__name__}: {e}")
            return False, None

        with self._send_lock:
            if self._in_cooldown():
                return False, None
            try:
                client = self._get_http_client()
                resp = client.post(path, content=body_bytes, headers=extra_headers)
                if 200 <= resp.status_code < 300:
                    self._note_success()
                    try:
                        return True, resp.json()
                    except ValueError:
                        return True, None
                self.error_count += 1
                detail = config.redact_secrets((resp.text or "")[:180], extra=(self.secret_key,))
                self._warn_once(f"HTTP {resp.status_code} ({path}): {detail}")
                return False, None
            except Exception as e:  # noqa: BLE001
                self._note_transport_failure(f"上报不可达 ({path}): {type(e).__name__}: {e}")
                return False, None

    def enqueue_span(self, span: dict[str, Any], *, nudge: bool = True) -> None:
        """将单条 OTLP Span 推入有界队列，按需异步唤醒实时推送至 Langfuse v4。"""
        with self._queue_lock:
            if len(self._queue) >= self.max_queue_events:
                self._queue.popleft()
                self.dropped_count += 1
            self._queue.append(span)
        if self.async_flush:
            self._ensure_worker_started()
            if nudge:
                self._wake_event.set()

    def _pop_batch(self) -> list[dict[str, Any]]:
        batch: list[dict[str, Any]] = []
        est_bytes = 256
        with self._queue_lock:
            while self._queue and len(batch) < self.max_batch_events:
                nxt = self._queue[0]
                try:
                    item_size = len(json.dumps(nxt, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                except Exception:  # noqa: BLE001
                    self._queue.popleft()
                    continue
                if batch and est_bytes + item_size > self.max_batch_bytes:
                    break
                batch.append(self._queue.popleft())
                est_bytes += item_size
        return batch

    def _drain_queue_once(self, *, max_batches: int = 20, deadline: float | None = None) -> int:
        sent_spans = 0
        for _ in range(max_batches):
            if deadline is not None and time.monotonic() > deadline:
                break
            if self._in_cooldown():
                with self._queue_lock:
                    self.dropped_count += len(self._queue)
                    self._queue.clear()
                break
            batch = self._pop_batch()
            if not batch:
                break
            payload = {
                "resourceSpans": [
                    {
                        "resource": {
                            "attributes": [
                                _otel_attr("service.name", "tradepulse"),
                                _otel_attr("telemetry.sdk.name", _SDK_NAME),
                                _otel_attr("telemetry.sdk.version", _SDK_VERSION),
                            ]
                        },
                        "scopeSpans": [
                            {
                                "scope": {
                                    "name": "tradepulse.observability",
                                    "version": _SDK_VERSION,
                                },
                                "spans": batch,
                            }
                        ],
                    }
                ]
            }
            ok, _ = self._post_json(
                _OTEL_TRACES_PATH,
                payload,
                extra_headers=_OTEL_INGESTION_HEADERS,
            )
            if ok:
                sent_spans += len(batch)
            else:
                self.dropped_count += len(batch)
        return sent_spans

    def flush(self, *, timeout_s: float | None = None) -> int:
        """同步排空当前内存队列至 Langfuse v4 OTLP 端点（严格受短超时保护，绝不抛异常）。"""
        limit = self.timeout_s if timeout_s is None else max(0.2, float(timeout_s))
        deadline = time.monotonic() + limit
        try:
            return self._drain_queue_once(max_batches=100, deadline=deadline)
        except Exception as e:  # noqa: BLE001
            self.error_count += 1
            self._warn_once(f"flush 异常(已忽略): {type(e).__name__}: {e}")
            return 0

    def post_score(self, body: dict[str, Any]) -> bool:
        ok, _ = self._post_json("/api/public/scores", _clean_none_fields(body))
        return ok

    def upsert_dataset(self, body: dict[str, Any]) -> tuple[bool, Any]:
        return self._post_json("/api/public/v2/datasets", _clean_none_fields(body))

    def upsert_dataset_item(self, body: dict[str, Any]) -> bool:
        ok, _ = self._post_json("/api/public/dataset-items", _clean_none_fields(body))
        return ok

    def close(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        try:
            self.flush(timeout_s=min(1.5, self.timeout_s))
        except Exception:  # noqa: BLE001
            pass
        with self._send_lock:
            if self._http_client is not None:
                try:
                    if not getattr(self._http_client, "is_closed", False):
                        self._http_client.close()
                except Exception:  # noqa: BLE001
                    pass
                self._http_client = None


def _get_client() -> LangfuseClient | None:
    if _TRACE_SUPPRESSED.get():
        return None
    ctx_client = _ACTIVE_CLIENT.get()
    if ctx_client is not None:
        return ctx_client
    with _CLIENT_LOCK:
        if _CUSTOM_CLIENT is not None:
            return _CUSTOM_CLIENT
        if not config.langfuse_enabled():
            return None
        creds = (config.langfuse_host(), config.langfuse_public_key(), config.langfuse_secret_key())
        global _DEFAULT_CLIENT, _DEFAULT_CLIENT_CREDS
        if _DEFAULT_CLIENT is None or _DEFAULT_CLIENT_CREDS != creds:
            if _DEFAULT_CLIENT is not None:
                _DEFAULT_CLIENT.close()
            _DEFAULT_CLIENT = LangfuseClient(
                host=creds[0],
                public_key=creds[1],
                secret_key=creds[2],
            )
            _DEFAULT_CLIENT_CREDS = creds
        return _DEFAULT_CLIENT


def configure_client(client: LangfuseClient | None) -> None:
    """注入自定义 LangfuseClient（供单测挂载 httpx.MockTransport，生产默认按环境变量自动解析）。"""
    global _CUSTOM_CLIENT
    with _CLIENT_LOCK:
        _CUSTOM_CLIENT = client


def reset_client() -> None:
    """关闭并清空缓存的默认/自定义客户端（供单元测试隔离使用）。"""
    global _DEFAULT_CLIENT, _DEFAULT_CLIENT_CREDS, _CUSTOM_CLIENT
    with _CLIENT_LOCK:
        old_default, old_custom = _DEFAULT_CLIENT, _CUSTOM_CLIENT
        _DEFAULT_CLIENT = None
        _DEFAULT_CLIENT_CREDS = None
        _CUSTOM_CLIENT = None
    for c in (old_default, old_custom):
        if c is not None:
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


def _atexit_flush() -> None:
    with _CLIENT_LOCK:
        clients = [c for c in (_DEFAULT_CLIENT, _CUSTOM_CLIENT) if c is not None]
    for c in clients:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


atexit.register(_atexit_flush)


def is_enabled() -> bool:
    """当前上下文是否允许 Langfuse 上报（未配置或显式 suppress 时返回 False）。"""
    if _TRACE_SUPPRESSED.get():
        return False
    if _ACTIVE_CLIENT.get() is not None:
        return True
    with _CLIENT_LOCK:
        if _CUSTOM_CLIENT is not None:
            return True
    return config.langfuse_enabled()


def is_tracing_active() -> bool:
    """当前上下文是否处于活跃 Trace 内部且上报启用。"""
    return bool(not _TRACE_SUPPRESSED.get() and _CURRENT_TRACE_CTX.get() is not None and _get_client() is not None)


def current_trace_id() -> str | None:
    if _TRACE_SUPPRESSED.get():
        return None
    ctx = _CURRENT_TRACE_CTX.get()
    return ctx.trace_id if ctx is not None else None


def current_observation_id() -> str | None:
    if _TRACE_SUPPRESSED.get():
        return None
    stack = _OBSERVATION_STACK.get()
    return stack[-1] if stack else None


@contextmanager
def suppress_tracing() -> Iterator[None]:
    """在当前上下文内临时禁用 Langfuse 上报（如 eval CLI 传入 --no-langfuse）。"""
    tok = _TRACE_SUPPRESSED.set(True)
    try:
        yield
    finally:
        _TRACE_SUPPRESSED.reset(tok)


class TraceHandle:
    """活跃 Root Trace（即 v4 根 Span）的更新句柄（零开销 no-op 兼容关闭态）。"""

    def __init__(
        self,
        trace_id: str | None,
        root_span_id: str | None,
        *,
        name: str,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        redact_extra: tuple[str, ...] = (),
        ctx: _TraceContext | None = None,
    ) -> None:
        self.trace_id = trace_id
        self.root_span_id = root_span_id
        self.name = name
        self.output: Any = None
        self.metadata: dict[str, Any] = dict(metadata or {})
        self.tags: list[str] = ctx.tags if ctx is not None else list(tags or ())
        self.level: str = "DEFAULT"
        self.status_message: str | None = None
        self.redact_extra = redact_extra

    @property
    def active(self) -> bool:
        return bool(self.trace_id and self.root_span_id)

    def update(
        self,
        *,
        output: Any = ...,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        level: str | None = None,
        status_message: str | None = None,
    ) -> None:
        if not self.active:
            return
        if output is not ...:
            self.output = output
        if metadata:
            self.metadata.update(metadata)
        if tags:
            for t in tags:
                if t and t not in self.tags:
                    self.tags.append(t)
        if level:
            self.level = level
        if status_message is not None:
            self.status_message = status_message


class SpanHandle:
    """活跃嵌套 Span 的更新句柄（零开销 no-op 兼容关闭态）。"""

    def __init__(
        self,
        span_id: str | None,
        trace_id: str | None,
        *,
        metadata: dict[str, Any] | None = None,
        redact_extra: tuple[str, ...] = (),
    ) -> None:
        self.span_id = span_id
        self.trace_id = trace_id
        self.output: Any = None
        self.metadata: dict[str, Any] = dict(metadata or {})
        self.level: str = "DEFAULT"
        self.status_message: str | None = None
        self.redact_extra = redact_extra

    @property
    def active(self) -> bool:
        return bool(self.span_id and self.trace_id)

    def update(
        self,
        *,
        output: Any = ...,
        metadata: dict[str, Any] | None = None,
        level: str | None = None,
        status_message: str | None = None,
    ) -> None:
        if not self.active:
            return
        if output is not ...:
            self.output = output
        if metadata:
            self.metadata.update(metadata)
        if level:
            self.level = level
        if status_message is not None:
            self.status_message = status_message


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
    """开启 Langfuse v4 Root Trace 上下文（生成根 Span 作为整棵 OTel 树的顶节点，退出时发出根 Span 并同步排空）。"""
    client = _get_client()
    if client is None:
        yield TraceHandle(None, None, name=name)
        return

    tid = _normalize_trace_id(trace_id)
    root_sid = _new_span_id()
    start_ns = str(utc_now_ns())
    extra_secrets = tuple(s for s in (*redact_extra, client.secret_key) if s)
    obs_type = observation_type if observation_type in _VALID_OBS_TYPES else "span"

    ctx = _TraceContext(
        trace_id=tid,
        root_span_id=root_sid,
        trace_name=name,
        tags=list(tags or ()),
        session_id=session_id,
        user_id=user_id,
        environment=environment,
        experiment=dict(experiment) if isinstance(experiment, dict) else None,
    )
    handle = TraceHandle(
        tid,
        root_sid,
        name=name,
        metadata=metadata,
        redact_extra=extra_secrets,
        ctx=ctx,
    )

    tok_ctx = _CURRENT_TRACE_CTX.set(ctx)
    tok_stack = _OBSERVATION_STACK.set((root_sid,))
    tok_client = _ACTIVE_CLIENT.set(client)
    try:
        yield handle
    except BaseException as exc:
        handle.level = "ERROR"
        handle.status_message = config.redact_secrets(f"{type(exc).__name__}: {exc}", extra=extra_secrets)[:400]
        handle.update(
            metadata={
                "exception_type": type(exc).__name__,
                "exception": config.redact_secrets(str(exc), extra=extra_secrets)[:400],
            }
        )
        raise
    finally:
        try:
            end_ns = str(utc_now_ns())
            safe_name = str(sanitize_for_langfuse(name, redact_extra=extra_secrets, max_str_chars=160))
            attrs: list[dict[str, Any]] = []
            _append_attr(attrs, "langfuse.observation.type", obs_type)
            _append_attr(attrs, "langfuse.observation.level", handle.level)
            safe_status = (
                str(sanitize_for_langfuse(handle.status_message, redact_extra=extra_secrets, max_str_chars=400))
                if handle.status_message
                else None
            )
            if safe_status:
                _append_attr(attrs, "langfuse.observation.status_message", safe_status)
            if input is not None:
                safe_in = sanitize_for_langfuse(input, redact_extra=extra_secrets, max_str_chars=10_000)
                in_str = _to_json_str(safe_in)
                _append_attr(attrs, "langfuse.observation.input", in_str)
                _append_attr(attrs, "langfuse.trace.input", in_str)
            if handle.output is not None:
                safe_out = sanitize_for_langfuse(handle.output, redact_extra=extra_secrets, max_str_chars=12_000)
                out_str = _to_json_str(safe_out)
                _append_attr(attrs, "langfuse.observation.output", out_str)
                _append_attr(attrs, "langfuse.trace.output", out_str)
            if handle.metadata:
                safe_meta = sanitize_for_langfuse(handle.metadata, redact_extra=extra_secrets, max_str_chars=2_000)
                _append_metadata_attrs(attrs, "langfuse.observation.metadata", safe_meta)
                _append_metadata_attrs(attrs, "langfuse.trace.metadata", safe_meta)
            _append_propagated_trace_attrs(attrs, ctx, is_root=True, extra_secrets=extra_secrets)

            root_span = _build_otel_span(
                trace_id=tid,
                span_id=root_sid,
                parent_span_id=None,
                name=safe_name,
                start_time_ns=start_ns,
                end_time_ns=end_ns,
                attributes=attrs,
                level=handle.level,
                status_message=safe_status,
            )
            client.enqueue_span(root_span, nudge=False)
            client.flush()
        except Exception:  # noqa: BLE001
            pass
        _ACTIVE_CLIENT.reset(tok_client)
        _OBSERVATION_STACK.reset(tok_stack)
        _CURRENT_TRACE_CTX.reset(tok_ctx)


@contextmanager
def span_scope(
    name: str,
    *,
    input: Any = None,  # noqa: A002
    metadata: dict[str, Any] | None = None,
    level: str = "DEFAULT",
    observation_type: str = "span",
    redact_extra: tuple[str, ...] = (),
) -> Iterator[SpanHandle]:
    """在当前活跃 Trace / 父 Span 下开启嵌套 OTel Span（完成即入队并异步实时推送至 Langfuse v4）。"""
    client = _get_client()
    ctx = _CURRENT_TRACE_CTX.get() if client is not None else None
    if client is None or ctx is None:
        yield SpanHandle(None, None)
        return

    sid = _new_span_id()
    parent_stack = _OBSERVATION_STACK.get()
    parent_id = parent_stack[-1] if parent_stack else ctx.root_span_id
    start_ns = str(utc_now_ns())
    extra_secrets = tuple(s for s in (*redact_extra, client.secret_key) if s)
    obs_type = observation_type if observation_type in _VALID_OBS_TYPES else "span"
    handle = SpanHandle(sid, ctx.trace_id, metadata=metadata, redact_extra=extra_secrets)
    handle.level = level

    tok_stack = _OBSERVATION_STACK.set((*parent_stack, sid))
    try:
        yield handle
    except BaseException as exc:
        handle.level = "ERROR"
        handle.status_message = config.redact_secrets(f"{type(exc).__name__}: {exc}", extra=extra_secrets)[:400]
        raise
    finally:
        _OBSERVATION_STACK.reset(tok_stack)
        try:
            end_ns = str(utc_now_ns())
            safe_name = str(sanitize_for_langfuse(name, redact_extra=extra_secrets, max_str_chars=160))
            attrs: list[dict[str, Any]] = []
            _append_attr(attrs, "langfuse.observation.type", obs_type)
            _append_attr(attrs, "langfuse.observation.level", handle.level)
            safe_status = (
                str(sanitize_for_langfuse(handle.status_message, redact_extra=extra_secrets, max_str_chars=400))
                if handle.status_message
                else None
            )
            if safe_status:
                _append_attr(attrs, "langfuse.observation.status_message", safe_status)
            if input is not None:
                safe_in = sanitize_for_langfuse(input, redact_extra=extra_secrets, max_str_chars=8_000)
                _append_attr(attrs, "langfuse.observation.input", _to_json_str(safe_in))
            if handle.output is not None:
                safe_out = sanitize_for_langfuse(handle.output, redact_extra=extra_secrets, max_str_chars=10_000)
                _append_attr(attrs, "langfuse.observation.output", _to_json_str(safe_out))
            if handle.metadata:
                safe_meta = sanitize_for_langfuse(handle.metadata, redact_extra=extra_secrets, max_str_chars=2_000)
                _append_metadata_attrs(attrs, "langfuse.observation.metadata", safe_meta)
            _append_propagated_trace_attrs(attrs, ctx, is_root=False, extra_secrets=extra_secrets)

            span = _build_otel_span(
                trace_id=ctx.trace_id,
                span_id=sid,
                parent_span_id=parent_id,
                name=safe_name,
                start_time_ns=start_ns,
                end_time_ns=end_ns,
                attributes=attrs,
                level=handle.level,
                status_message=safe_status,
            )
            client.enqueue_span(span, nudge=True)
        except Exception:  # noqa: BLE001
            pass


def record_generation(
    *,
    name: str,
    model: str,
    start_time: int | float | str,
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
    """在当前活跃 Trace / Span 下记录一条 Langfuse v4 Generation OTel Span（脱敏前置，非阻塞实时推送）。"""
    client = _get_client()
    ctx = _CURRENT_TRACE_CTX.get() if client is not None else None
    if client is None or ctx is None:
        return None

    gid = _new_span_id()
    stack = _OBSERVATION_STACK.get()
    parent_id = stack[-1] if stack else ctx.root_span_id
    extra_secrets = tuple(s for s in (*redact_extra, client.secret_key) if s)

    safe_name = str(sanitize_for_langfuse(name, redact_extra=extra_secrets, max_str_chars=160))
    safe_model = str(sanitize_for_langfuse(model, redact_extra=extra_secrets, max_str_chars=120))
    safe_status = (
        str(sanitize_for_langfuse(status_message, redact_extra=extra_secrets, max_str_chars=400))
        if status_message
        else None
    )

    attrs: list[dict[str, Any]] = []
    _append_attr(attrs, "langfuse.observation.type", "generation")
    _append_attr(attrs, "langfuse.observation.level", level)
    if safe_status:
        _append_attr(attrs, "langfuse.observation.status_message", safe_status)
    _append_attr(attrs, "langfuse.observation.model.name", safe_model)
    _append_attr(attrs, "gen_ai.request.model", safe_model)

    if input is not None:
        safe_in = sanitize_for_langfuse(input, redact_extra=extra_secrets, max_str_chars=10_000)
        _append_attr(attrs, "langfuse.observation.input", _to_json_str(safe_in))
    if output is not None:
        safe_out = sanitize_for_langfuse(output, redact_extra=extra_secrets, max_str_chars=12_000)
        _append_attr(attrs, "langfuse.observation.output", _to_json_str(safe_out))
    if model_parameters:
        safe_params = sanitize_for_langfuse(model_parameters, redact_extra=extra_secrets, max_str_chars=300)
        _append_attr(attrs, "langfuse.observation.model.parameters", _to_json_str(safe_params))
    if isinstance(usage, dict):
        p = int(usage.get("prompt_tokens") or 0)
        c = int(usage.get("completion_tokens") or 0)
        t = int(usage.get("total_tokens") or 0)
        if t == 0 and (p or c):
            t = p + c
        if p or c or t:
            _append_attr(
                attrs,
                "langfuse.observation.usage_details",
                json.dumps({"input": p, "output": c, "total": t}, separators=(",", ":")),
            )
            _append_attr(attrs, "gen_ai.usage.input_tokens", p)
            _append_attr(attrs, "gen_ai.usage.output_tokens", c)
    if metadata:
        safe_meta = sanitize_for_langfuse(metadata, redact_extra=extra_secrets, max_str_chars=2_000)
        _append_metadata_attrs(attrs, "langfuse.observation.metadata", safe_meta)
    _append_propagated_trace_attrs(attrs, ctx, is_root=False, extra_secrets=extra_secrets)

    span = _build_otel_span(
        trace_id=ctx.trace_id,
        span_id=gid,
        parent_span_id=parent_id,
        name=safe_name,
        start_time_ns=_to_unix_nano_str(start_time),
        end_time_ns=_to_unix_nano_str(end_time),
        attributes=attrs,
        level=level,
        status_message=safe_status,
    )
    client.enqueue_span(span, nudge=True)
    return gid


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
    """向 POST /api/public/scores 上报单条评测/质量分数（Langfuse v4 Scores v3 原生支持，严格 fail-open）。"""
    client = _get_client()
    tid = trace_id or current_trace_id()
    if client is None or not tid:
        return False
    extra_secrets = tuple(s for s in (*redact_extra, client.secret_key) if s)
    body = {
        "id": score_id or str(uuid.uuid4()),
        "traceId": tid,
        "observationId": observation_id,
        "name": str(sanitize_for_langfuse(name, redact_extra=extra_secrets, max_str_chars=120)),
        "value": value if isinstance(value, (int, float)) else str(
            sanitize_for_langfuse(value, redact_extra=extra_secrets, max_str_chars=200)
        ),
        "dataType": data_type,
        "comment": str(sanitize_for_langfuse(comment, redact_extra=extra_secrets, max_str_chars=500))
        if comment
        else None,
    }
    return client.post_score(body)


def upsert_dataset(
    name: str,
    *,
    description: str = "",
    metadata: dict[str, Any] | None = None,
) -> str | None:
    """幂等创建/更新 Langfuse Dataset（POST /api/public/v2/datasets），成功返回服务端 dataset id（或 name 兜底）。"""
    client = _get_client()
    if client is None or not name:
        return None
    extra = (client.secret_key,)
    safe_name = str(sanitize_for_langfuse(name, redact_extra=extra, max_str_chars=160))
    body = {
        "name": safe_name,
        "description": str(sanitize_for_langfuse(description, redact_extra=extra, max_str_chars=600))
        if description
        else None,
        "metadata": sanitize_for_langfuse(metadata, redact_extra=extra, max_str_chars=1_000)
        if metadata
        else None,
    }
    ok, resp_json = client.upsert_dataset(body)
    if not ok:
        return None
    if isinstance(resp_json, dict) and resp_json.get("id"):
        return str(resp_json["id"])
    return safe_name


def upsert_dataset_item(
    *,
    dataset_name: str,
    item_id: str,
    input: Any,  # noqa: A002
    expected_output: Any = None,
    metadata: dict[str, Any] | None = None,
) -> bool:
    """幂等写入单条 Langfuse Dataset Item（固定 item_id 避免重复建项）。"""
    client = _get_client()
    if client is None or not dataset_name or not item_id:
        return False
    extra = (client.secret_key,)
    body = {
        "id": str(sanitize_for_langfuse(item_id, redact_extra=extra, max_str_chars=160)),
        "datasetName": str(sanitize_for_langfuse(dataset_name, redact_extra=extra, max_str_chars=160)),
        "input": sanitize_for_langfuse(input, redact_extra=extra, max_str_chars=4_000),
        "expectedOutput": sanitize_for_langfuse(expected_output, redact_extra=extra, max_str_chars=4_000)
        if expected_output is not None
        else None,
        "metadata": sanitize_for_langfuse(metadata, redact_extra=extra, max_str_chars=1_000)
        if metadata
        else None,
    }
    return client.upsert_dataset_item(body)


def flush(*, timeout_s: float | None = None) -> int:
    """排空当前活跃客户端队列（未启用时 0 开销返回 0）。"""
    client = _get_client()
    if client is None:
        return 0
    return client.flush(timeout_s=timeout_s)
