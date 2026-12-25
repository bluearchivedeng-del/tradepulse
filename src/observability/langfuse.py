"""轻量零新增依赖 Langfuse v3 HTTP/REST 客户端与 contextvars 嵌套追踪内核。

核心工程约束：
  1. 默认关闭、零开销：LANGFUSE_HOST / LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY 任一为空时
     全链路直接短路跳过（不建连接、不启后台线程、不做序列化）。
  2. 边运行边增量上报 + 退出兜底 flush：按需懒启动单条轻量后台 daemon 线程，节点/工具/LLM 完成时
     非阻塞唤醒批量推送至 POST /api/public/ingestion，根 trace 退出时短超时同步排空。
  3. 严格 Fail-Open：网络不可达、超时、HTTP 4xx/5xx 均静默吞错（限频输出脱敏 stderr 警告并短时退避），
     绝不拖垮或阻塞 research / eval / codeagent / orchestrate 主流程。
  4. 纵深前置脱敏与体量护栏：所有字段均先执行 config.redact_secrets() 再截断（防边界泄露半截密钥），
     并按事件数与字节上限自动拆分 batch；httpx 客户端强制 trust_env=False 防止本地地址误走代理。
"""
from __future__ import annotations

import atexit
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
import datetime as _dt
import json
import sys
import threading
import time
from typing import Any, Iterator
import uuid

import httpx

from .. import config

_SDK_NAME = "tradepulse-httpx"
_SDK_VERSION = "1.0.0"
_HTTPX_CLIENT_CLS = httpx.Client

_DEFAULT_TIMEOUT_S = 3.0
_DEFAULT_FLUSH_INTERVAL_S = 1.0
_DEFAULT_MAX_BATCH_EVENTS = 25
_DEFAULT_MAX_BATCH_BYTES = 400_000
_DEFAULT_MAX_QUEUE_EVENTS = 2000
_TRANSPORT_COOLDOWN_S = 30.0
_TRANSPORT_FAIL_THRESHOLD = 2

_CURRENT_TRACE_ID: ContextVar[str | None] = ContextVar("tp_lf_trace_id", default=None)
_OBSERVATION_STACK: ContextVar[tuple[str, ...]] = ContextVar("tp_lf_obs_stack", default=())
_ACTIVE_CLIENT: ContextVar["LangfuseClient | None"] = ContextVar("tp_lf_client", default=None)
_TRACE_SUPPRESSED: ContextVar[bool] = ContextVar("tp_lf_suppressed", default=False)

_CLIENT_LOCK = threading.Lock()
_DEFAULT_CLIENT: "LangfuseClient | None" = None
_DEFAULT_CLIENT_CREDS: tuple[str, str, str] | None = None
_CUSTOM_CLIENT: "LangfuseClient | None" = None


def utc_now_iso() -> str:
    """生成 Langfuse v3 标准 UTC ISO-8601 毫秒时间戳。"""
    now = _dt.datetime.now(_dt.timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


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


class LangfuseClient:
    """纯 httpx Langfuse v3 轻量客户端（支持增量后台推送、短超时排空与 fail-open 退避）。"""

    def __init__(
        self,
        *,
        host: str,
        public_key: str,
        secret_key: str,
        timeout_s: float = _DEFAULT_TIMEOUT_S,
        flush_interval_s: float = _DEFAULT_FLUSH_INTERVAL_S,
        max_batch_events: int = _DEFAULT_MAX_BATCH_EVENTS,
        max_batch_bytes: int = _DEFAULT_MAX_BATCH_BYTES,
        max_queue_events: int = _DEFAULT_MAX_QUEUE_EVENTS,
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

    def _post_json(self, path: str, payload: dict[str, Any]) -> bool:
        if self._in_cooldown():
            return False
        try:
            body_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except Exception as e:  # noqa: BLE001
            self.error_count += 1
            self._warn_once(f"序列化上报载荷失败({path}): {type(e).__name__}: {e}")
            return False

        with self._send_lock:
            if self._in_cooldown():
                return False
            try:
                client = self._get_http_client()
                resp = client.post(path, content=body_bytes)
                if 200 <= resp.status_code < 300:
                    self._note_success()
                    return True
                self.error_count += 1
                detail = config.redact_secrets((resp.text or "")[:180], extra=(self.secret_key,))
                self._warn_once(f"HTTP {resp.status_code} ({path}): {detail}")
                return False
            except Exception as e:  # noqa: BLE001
                self._note_transport_failure(f"上报不可达 ({path}): {type(e).__name__}: {e}")
                return False

    def enqueue_event(self, event_type: str, body: dict[str, Any], *, nudge: bool = True) -> None:
        """将单条 ingestion 事件推入有界队列，按需异步唤醒增量推送。"""
        event = {
            "id": str(uuid.uuid4()),
            "type": event_type,
            "timestamp": utc_now_iso(),
            "body": _clean_none_fields(body),
        }
        with self._queue_lock:
            if len(self._queue) >= self.max_queue_events:
                self._queue.popleft()
                self.dropped_count += 1
            self._queue.append(event)
        if self.async_flush:
            self._ensure_worker_started()
            if nudge:
                self._wake_event.set()

    def _pop_batch(self) -> list[dict[str, Any]]:
        batch: list[dict[str, Any]] = []
        est_bytes = 64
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
        sent_events = 0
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
                "batch": batch,
                "metadata": {"sdk_name": _SDK_NAME, "sdk_version": _SDK_VERSION},
            }
            if self._post_json("/api/public/ingestion", payload):
                sent_events += len(batch)
            else:
                self.dropped_count += len(batch)
        return sent_events

    def flush(self, *, timeout_s: float | None = None) -> int:
        """同步排空当前内存队列至 Langfuse（严格受短超时保护，绝不抛异常）。"""
        limit = self.timeout_s if timeout_s is None else max(0.2, float(timeout_s))
        deadline = time.monotonic() + limit
        try:
            return self._drain_queue_once(max_batches=100, deadline=deadline)
        except Exception as e:  # noqa: BLE001
            self.error_count += 1
            self._warn_once(f"flush 异常(已忽略): {type(e).__name__}: {e}")
            return 0

    def post_score(self, body: dict[str, Any]) -> bool:
        return self._post_json("/api/public/scores", _clean_none_fields(body))

    def upsert_dataset(self, body: dict[str, Any]) -> bool:
        return self._post_json("/api/public/v2/datasets", _clean_none_fields(body))

    def upsert_dataset_item(self, body: dict[str, Any]) -> bool:
        return self._post_json("/api/public/dataset-items", _clean_none_fields(body))

    def create_dataset_run_item(self, body: dict[str, Any]) -> bool:
        return self._post_json("/api/public/dataset-run-items", _clean_none_fields(body))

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
    return bool(not _TRACE_SUPPRESSED.get() and _CURRENT_TRACE_ID.get() and _get_client() is not None)


def current_trace_id() -> str | None:
    return None if _TRACE_SUPPRESSED.get() else _CURRENT_TRACE_ID.get()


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
    """活跃 Root Trace 的更新句柄（零开销 no-op 兼容关闭态）。"""

    def __init__(
        self,
        trace_id: str | None,
        *,
        name: str,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        redact_extra: tuple[str, ...] = (),
    ) -> None:
        self.trace_id = trace_id
        self.name = name
        self.output: Any = None
        self.metadata: dict[str, Any] = dict(metadata or {})
        self.tags: list[str] = list(tags or ())
        self.redact_extra = redact_extra

    @property
    def active(self) -> bool:
        return bool(self.trace_id)

    def update(
        self,
        *,
        output: Any = ...,
        metadata: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> None:
        if not self.trace_id:
            return
        if output is not ...:
            self.output = output
        if metadata:
            self.metadata.update(metadata)
        if tags:
            for t in tags:
                if t and t not in self.tags:
                    self.tags.append(t)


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
    trace_id: str | None = None,
    redact_extra: tuple[str, ...] = (),
) -> Iterator[TraceHandle]:
    """开启顶层 Langfuse Trace 上下文（进入时立即发 trace-create，退出时 upsert 终态并 flush）。"""
    client = _get_client()
    if client is None:
        yield TraceHandle(None, name=name)
        return

    tid = trace_id or str(uuid.uuid4())
    extra_secrets = tuple(s for s in (*redact_extra, client.secret_key) if s)
    handle = TraceHandle(tid, name=name, tags=tags, metadata=metadata, redact_extra=extra_secrets)

    safe_input = (
        sanitize_for_langfuse(input, redact_extra=extra_secrets, max_str_chars=10_000)
        if input is not None
        else None
    )
    safe_meta = (
        sanitize_for_langfuse(handle.metadata, redact_extra=extra_secrets, max_str_chars=2_000)
        if handle.metadata
        else None
    )
    safe_tags = [str(sanitize_for_langfuse(t, redact_extra=extra_secrets, max_str_chars=80)) for t in handle.tags]

    client.enqueue_event(
        "trace-create",
        {
            "id": tid,
            "timestamp": utc_now_iso(),
            "name": str(sanitize_for_langfuse(name, redact_extra=extra_secrets, max_str_chars=160)),
            "input": safe_input,
            "metadata": safe_meta,
            "tags": safe_tags or None,
            "sessionId": session_id,
            "userId": user_id,
        },
        nudge=True,
    )

    tok_trace = _CURRENT_TRACE_ID.set(tid)
    tok_stack = _OBSERVATION_STACK.set(())
    tok_client = _ACTIVE_CLIENT.set(client)
    try:
        yield handle
    except BaseException as exc:
        handle.update(
            metadata={
                "exception_type": type(exc).__name__,
                "exception": config.redact_secrets(str(exc), extra=extra_secrets)[:400],
            }
        )
        raise
    finally:
        try:
            final_meta = (
                sanitize_for_langfuse(handle.metadata, redact_extra=extra_secrets, max_str_chars=2_000)
                if handle.metadata
                else None
            )
            final_out = (
                sanitize_for_langfuse(handle.output, redact_extra=extra_secrets, max_str_chars=12_000)
                if handle.output is not None
                else None
            )
            final_tags = [
                str(sanitize_for_langfuse(t, redact_extra=extra_secrets, max_str_chars=80))
                for t in handle.tags
            ]
            client.enqueue_event(
                "trace-create",
                {
                    "id": tid,
                    "timestamp": utc_now_iso(),
                    "name": str(sanitize_for_langfuse(name, redact_extra=extra_secrets, max_str_chars=160)),
                    "output": final_out,
                    "metadata": final_meta,
                    "tags": final_tags or None,
                },
                nudge=False,
            )
            client.flush()
        except Exception:  # noqa: BLE001
            pass
        _ACTIVE_CLIENT.reset(tok_client)
        _OBSERVATION_STACK.reset(tok_stack)
        _CURRENT_TRACE_ID.reset(tok_trace)


@contextmanager
def span_scope(
    name: str,
    *,
    input: Any = None,  # noqa: A002
    metadata: dict[str, Any] | None = None,
    level: str = "DEFAULT",
    redact_extra: tuple[str, ...] = (),
) -> Iterator[SpanHandle]:
    """在当前活跃 Trace / 父 Span 下开启嵌套 Span（进入发 span-create，退出发 span-update）。"""
    client = _get_client()
    tid = _CURRENT_TRACE_ID.get() if client is not None else None
    if client is None or not tid:
        yield SpanHandle(None, None)
        return

    sid = str(uuid.uuid4())
    parent_stack = _OBSERVATION_STACK.get()
    parent_id = parent_stack[-1] if parent_stack else None
    extra_secrets = tuple(s for s in (*redact_extra, client.secret_key) if s)
    handle = SpanHandle(sid, tid, metadata=metadata, redact_extra=extra_secrets)
    handle.level = level

    start_iso = utc_now_iso()
    safe_name = str(sanitize_for_langfuse(name, redact_extra=extra_secrets, max_str_chars=160))
    safe_input = (
        sanitize_for_langfuse(input, redact_extra=extra_secrets, max_str_chars=8_000)
        if input is not None
        else None
    )
    safe_meta = (
        sanitize_for_langfuse(handle.metadata, redact_extra=extra_secrets, max_str_chars=2_000)
        if handle.metadata
        else None
    )
    client.enqueue_event(
        "span-create",
        {
            "id": sid,
            "traceId": tid,
            "parentObservationId": parent_id,
            "name": safe_name,
            "startTime": start_iso,
            "input": safe_input,
            "metadata": safe_meta,
            "level": handle.level,
        },
        nudge=True,
    )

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
            final_out = (
                sanitize_for_langfuse(handle.output, redact_extra=extra_secrets, max_str_chars=10_000)
                if handle.output is not None
                else None
            )
            final_meta = (
                sanitize_for_langfuse(handle.metadata, redact_extra=extra_secrets, max_str_chars=2_000)
                if handle.metadata
                else None
            )
            safe_status = (
                str(sanitize_for_langfuse(handle.status_message, redact_extra=extra_secrets, max_str_chars=400))
                if handle.status_message
                else None
            )
            client.enqueue_event(
                "span-update",
                {
                    "id": sid,
                    "traceId": tid,
                    "endTime": utc_now_iso(),
                    "output": final_out,
                    "metadata": final_meta,
                    "level": handle.level,
                    "statusMessage": safe_status,
                },
                nudge=True,
            )
        except Exception:  # noqa: BLE001
            pass


def record_generation(
    *,
    name: str,
    model: str,
    start_time: str,
    end_time: str | None = None,
    input: Any = None,  # noqa: A002
    output: Any = None,
    usage: dict[str, int] | None = None,
    model_parameters: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    level: str = "DEFAULT",
    status_message: str | None = None,
    redact_extra: tuple[str, ...] = (),
) -> str | None:
    """在当前活跃 Trace / Span 下记录一次 LLM Generation 调用（脱敏前置，非阻塞入队）。"""
    client = _get_client()
    tid = _CURRENT_TRACE_ID.get() if client is not None else None
    if client is None or not tid:
        return None

    gid = str(uuid.uuid4())
    stack = _OBSERVATION_STACK.get()
    parent_id = stack[-1] if stack else None
    extra_secrets = tuple(s for s in (*redact_extra, client.secret_key) if s)

    usage_body: dict[str, Any] | None = None
    if isinstance(usage, dict):
        p = int(usage.get("prompt_tokens") or 0)
        c = int(usage.get("completion_tokens") or 0)
        t = int(usage.get("total_tokens") or 0)
        if t == 0 and (p or c):
            t = p + c
        if p or c or t:
            usage_body = {"input": p, "output": c, "total": t, "unit": "TOKENS"}

    client.enqueue_event(
        "generation-create",
        {
            "id": gid,
            "traceId": tid,
            "parentObservationId": parent_id,
            "name": str(sanitize_for_langfuse(name, redact_extra=extra_secrets, max_str_chars=160)),
            "model": str(sanitize_for_langfuse(model, redact_extra=extra_secrets, max_str_chars=120)),
            "startTime": start_time,
            "endTime": end_time or utc_now_iso(),
            "input": sanitize_for_langfuse(input, redact_extra=extra_secrets, max_str_chars=10_000)
            if input is not None
            else None,
            "output": sanitize_for_langfuse(output, redact_extra=extra_secrets, max_str_chars=12_000)
            if output is not None
            else None,
            "usage": usage_body,
            "modelParameters": sanitize_for_langfuse(model_parameters, redact_extra=extra_secrets, max_str_chars=300)
            if model_parameters
            else None,
            "metadata": sanitize_for_langfuse(metadata, redact_extra=extra_secrets, max_str_chars=2_000)
            if metadata
            else None,
            "level": level,
            "statusMessage": str(sanitize_for_langfuse(status_message, redact_extra=extra_secrets, max_str_chars=400))
            if status_message
            else None,
        },
        nudge=True,
    )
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
    """向 POST /api/public/scores 上报单条评测/质量分数（严格 fail-open）。"""
    client = _get_client()
    tid = trace_id or _CURRENT_TRACE_ID.get()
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
) -> bool:
    """幂等创建/更新 Langfuse Dataset（POST /api/public/v2/datasets）。"""
    client = _get_client()
    if client is None or not name:
        return False
    extra = (client.secret_key,)
    body = {
        "name": str(sanitize_for_langfuse(name, redact_extra=extra, max_str_chars=160)),
        "description": str(sanitize_for_langfuse(description, redact_extra=extra, max_str_chars=600))
        if description
        else None,
        "metadata": sanitize_for_langfuse(metadata, redact_extra=extra, max_str_chars=1_000)
        if metadata
        else None,
    }
    return client.upsert_dataset(body)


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


def create_dataset_run_item(
    *,
    run_name: str,
    dataset_item_id: str,
    trace_id: str,
    run_description: str = "",
    metadata: dict[str, Any] | None = None,
) -> bool:
    """将单次评测 Trace 绑定至对应 Dataset Run Item，便于 Langfuse UI 跨版本对比。"""
    client = _get_client()
    if client is None or not run_name or not dataset_item_id or not trace_id:
        return False
    extra = (client.secret_key,)
    body = {
        "runName": str(sanitize_for_langfuse(run_name, redact_extra=extra, max_str_chars=160)),
        "runDescription": str(sanitize_for_langfuse(run_description, redact_extra=extra, max_str_chars=400))
        if run_description
        else None,
        "datasetItemId": str(sanitize_for_langfuse(dataset_item_id, redact_extra=extra, max_str_chars=160)),
        "traceId": trace_id,
        "metadata": sanitize_for_langfuse(metadata, redact_extra=extra, max_str_chars=1_000)
        if metadata
        else None,
    }
    return client.create_dataset_run_item(body)


def flush(*, timeout_s: float | None = None) -> int:
    """排空当前活跃客户端队列（未启用时 0 开销返回 0）。"""
    client = _get_client()
    if client is None:
        return 0
    return client.flush(timeout_s=timeout_s)
