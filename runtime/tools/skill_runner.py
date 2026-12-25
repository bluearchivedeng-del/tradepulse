#!/usr/bin/env python3
"""隔离技能执行沙箱（纯标准库，运行于独立 skill-runner 容器，零模型密钥）。

安全边界：
  1. 仅监听容器私网、不暴露宿主机端口；写/执行端点强制 Bearer Token 鉴权（恒定时间比对），
     未设 TPA_RUNNER_TOKEN 拒绝启动（fail-closed），响应显式 Connection: close。
  2. 仅允许执行 tp._COLLECTORS 与 specs.SPECS 白名单，入口函数名服务端硬编码映射。
  3. 采集器在最小白名单子进程中执行，仅 exportsales 注入 FAS_API_KEY、仅 eia 注入 EIA_API_KEY，
     同主机组加锁串行。
  4. /extract/prepare 仅返回纯数据（不下发 system_prompt）；/extract/commit 重算 content_hash
     防 TOCTOU 竞态，并执行 engine.py 三道硬守门后落库。
"""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Callable

_RUNTIME_ROOT = Path(__file__).resolve().parents[1]
_EXTRACT_DIR = _RUNTIME_ROOT / "skills" / "tp-extract"
for _p in (str(_RUNTIME_ROOT), str(_EXTRACT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import tp  # noqa: E402
from tp import db  # noqa: E402
import reduce as _extract_reduce  # noqa: E402
import runner as _extract_runner  # noqa: E402
import specs as _extract_specs  # noqa: E402
import twse_labels as _twse_labels  # noqa: E402

_MAX_BODY_BYTES = 256 * 1024
_EXTRACT_SOURCES = frozenset(_extract_specs.SPECS) | {_twse_labels.SOURCE_NAME}
_ENV_ALLOWLIST = ("PATH", "LANG", "LC_ALL", "LANGUAGE", "TZ", "PYTHONIOENCODING", "PYTHONUTF8", "TMPDIR")
_ENTRIES = {"ukrbonds": ("run_onvista",), "iea_omr": ("run_iea_omr",), "opec_momr": ("run_opec_momr",)}
_NEED_PROXY = frozenset({"newswatch", "ukrbonds", "taiwan", "taiwanitem"})
_NEED_FAS_KEY = frozenset({"exportsales"})
_NEED_EIA_KEY = frozenset({"eia"})
_DEFAULT_TIMEOUTS = {"koreakcs": 900, "vietnam": 600, "twse": 600}
_HOST_GROUP = {
    "portwatch": "portwatch+tradenow", "tradenow": "portwatch+tradenow",
    "taiwan": "taiwan", "taiwanitem": "taiwan",
    "vietnam": "vietnam", "vnfast": "vietnam",
}
_SILENT_FAIL_MARKERS = (
    "拉取失败", "采集失败", "层失败", "刷新失败", "[error]",
    "traceback (most recent call last)", "失败:", "失败(", "页失败", "解析失败",
)
_SECRET_RES = (
    (re.compile(r"([?&]api_key=)[^&\s\"'<>]+", re.I), r"\1[REDACTED]"),
    (re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"'<>]+", re.I), r"\1[REDACTED]"),
    (re.compile(r"(\bBearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(X-Api-Key\s*:\s*)[^\s\"'<>]+", re.I), r"\1[REDACTED]"),
    (re.compile(r"(https?://)([^/\s:@]+):([^/\s:@]+)@"), r"\1[REDACTED]@"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),
)

_COLLECT_ADAPTER = """\
import json, pathlib, sys
tp_root, module, db_path, entries = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
sys.path.insert(0, tp_root)
import tp
tp.db.DB_PATH = pathlib.Path(db_path)
cfg = json.load(open(tp_root + "/config.json", encoding="utf-8"))
conn = tp.db.connect(init_schema=False)
mod = getattr(tp, module)
failed = False
try:
    for entry in entries or ["run"]:
        fn = getattr(mod, entry, None)
        if fn is None:
            print(f"[skill-runner] {module} 无入口 {entry},跳过")
            continue
        try:
            fn(conn, cfg)
            print(f"[skill-runner] {module}.{entry}() 完成")
        except Exception as e:
            print(f"[ERROR] {module} 采集失败,跳过: {type(e).__name__}: {e}")
            failed = True
finally:
    conn.close()
if failed:
    raise SystemExit(2)
"""


def _redact(text: str, extra: tuple[str, ...] = ()) -> str:
    if not text:
        return ""
    out = text
    for name in ("FAS_API_KEY", "EIA_API_KEY", "TPA_RUNNER_TOKEN", "DEEPSEEK_API_KEY", "GH_TOKEN", "GITHUB_TOKEN"):
        val = os.environ.get(name, "").strip()
        if val and len(val) >= 6 and val != "DEMO_KEY" and val in out:
            out = out.replace(val, "[REDACTED]")
    for sec in extra:
        if sec and len(sec) >= 6 and sec in out:
            out = out.replace(sec, "[REDACTED]")
    for pat, repl in _SECRET_RES:
        out = pat.sub(repl, out)
    return out


def _detect_silent_failure(text: str) -> str | None:
    low = (text or "").lower()
    for m in _SILENT_FAIL_MARKERS:
        if m in low:
            return f"采集输出含异常标记『{m}』"
    return None


def build_collector_env(module: str, *, use_proxy: bool = False, proxy_url: str = "") -> dict[str, str]:
    """最小白名单子进程环境：严禁注入模型 Key / runner Token；仅 exportsales 注入 FAS_API_KEY、仅 eia 注入 EIA_API_KEY。"""
    env: dict[str, str] = {"HOME": "/tmp"}
    for k in _ENV_ALLOWLIST:
        if (v := os.environ.get(k)) is not None:
            env[k] = v
    if module in _NEED_FAS_KEY and (fas := os.environ.get("FAS_API_KEY", "").strip()):
        env["FAS_API_KEY"] = fas
    if module in _NEED_EIA_KEY and (eia := os.environ.get("EIA_API_KEY", "").strip()):
        env["EIA_API_KEY"] = eia
    if use_proxy and module in _NEED_PROXY and proxy_url:
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            env[k] = proxy_url
    return env


def _exec_collector_once(
    module: str, db_path: Path, timeout: int, *, use_proxy: bool, proxy_url: str, token: str,
) -> tuple[bool, int, str, str | None, float]:
    env = build_collector_env(module, use_proxy=use_proxy, proxy_url=proxy_url)
    cmd = [sys.executable, "-c", _COLLECT_ADAPTER, str(_RUNTIME_ROOT), module, str(db_path), *_ENTRIES.get(module, ("run",))]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        raw = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        code = proc.returncode
    except subprocess.TimeoutExpired as e:
        out_s = e.stdout.decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err_s = e.stderr.decode("utf-8", "replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        raw, code = f"{out_s}\n{err_s}\n[ERROR] {module} 采集超时 {timeout}s", -9
    safe = _redact(raw, extra=(token,)).strip()
    silent = _detect_silent_failure(safe)
    return (code == 0 and silent is None), code, safe[-4000:], silent, round(time.monotonic() - t0, 1)


class SkillRunnerBackend:
    """隔离沙箱核心业务后端（线程安全：同主机锁 + DB 提交锁）。"""

    def __init__(
        self, *, token: str, db_path: Path | None = None,
        proxy_url: str | None = None, run_fn: Callable[[str, int], dict[str, Any]] | None = None,
    ) -> None:
        if not token or not token.strip():
            raise ValueError("TPA_RUNNER_TOKEN 不可为空（fail-closed）")
        self.token = token.strip()
        self.db_path = Path(db_path) if db_path is not None else db.DB_PATH
        self.proxy_url = proxy_url.strip() if proxy_url is not None else os.environ.get("TPA_DAILY_PROXY", "").strip()
        self._run_fn = run_fn
        self._db_lock = threading.Lock()
        self._group_locks: dict[str, threading.Lock] = {}
        self._group_guard = threading.Lock()
        db.connect(init_schema=True, db_path=self.db_path).close()

    def _lock_for_group(self, group: str) -> threading.Lock:
        with self._group_guard:
            return self._group_locks.setdefault(group, threading.Lock())

    def verify_auth(self, auth_header: str) -> bool:
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        return hmac.compare_digest(auth_header[7:].strip(), self.token)

    def handle_run(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        module = body.get("module")
        if not isinstance(module, str) or module not in tp._COLLECTORS:
            return 400, {"ok": False, "error": f"未知或未授权采集器: {module!r}"}
        raw_to = body.get("timeout")
        try:
            timeout = max(10, min(int(raw_to), 1200)) if raw_to is not None else _DEFAULT_TIMEOUTS.get(module, 300)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": f"非法 timeout: {raw_to!r}"}

        group = _HOST_GROUP.get(module, module)
        with self._lock_for_group(group):
            if self._run_fn is not None:
                res = dict(self._run_fn(module, timeout))
                res.setdefault("module", module)
                res.setdefault("host_group", group)
                return 200, res

            ok, code, tail, silent, dur = _exec_collector_once(
                module, self.db_path, timeout, use_proxy=False, proxy_url="", token=self.token,
            )
            used_proxy = False
            if not ok and module in _NEED_PROXY and self.proxy_url:
                ok, code, tail2, silent, dur2 = _exec_collector_once(
                    module, self.db_path, timeout, use_proxy=True, proxy_url=self.proxy_url, token=self.token,
                )
                used_proxy = True
                dur = round(dur + dur2, 1)
                tail = (tail + "\n[skill-runner] 直连失败，已走代理补跑:\n" + tail2)[-4000:]
            return 200, {
                "module": module, "host_group": group, "ok": ok, "exit_code": code,
                "duration_s": dur, "tail": tail, "silent_failure": silent, "used_proxy": used_proxy,
            }

    def _twse_label_cfg(self) -> dict[str, int]:
        try:
            cfg = json.loads((_RUNTIME_ROOT / "config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cfg = {}
        return _twse_labels.load_label_config(cfg)

    def _prepare_twse_remarks(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        lcfg = self._twse_label_cfg()
        try:
            raw_lim = body.get("limit")
            limit = max(1, min(int(raw_lim), 2000)) if raw_lim is not None else lcfg["max_items_per_run"]
            raw_win = body.get("window_months")
            win = max(1, min(int(raw_win), 36)) if raw_win is not None else lcfg["window_months"]
            raw_bs = body.get("batch_size")
            bsize = max(10, min(int(raw_bs), 60)) if raw_bs is not None else lcfg["batch_size"]
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "非法 limit/window_months/batch_size"}
        target_ym = str(body.get("target_ym") or "").strip()[:7] or None
        with self._db_lock:
            conn = db.connect(init_schema=False, db_path=self.db_path)
            try:
                items = _twse_labels.list_unlabeled(
                    conn, window_months=win, limit=limit, target_ym=target_ym,
                )
            finally:
                conn.close()
        return 200, {
            "ok": True,
            "source": _twse_labels.SOURCE_NAME,
            "mode": "batch_labels",
            "batch_size": bsize,
            "window_months": win,
            "items": items,
        }

    def _commit_twse_remarks(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        batch_ids = body.get("batch_ids")
        raw_out = body.get("raw_out")
        if not isinstance(batch_ids, list) or not batch_ids:
            return 400, {"ok": False, "error": "缺少非空 batch_ids 列表"}
        if not isinstance(raw_out, (dict, list)):
            return 400, {"ok": False, "error": "raw_out 必须为 JSON 对象或数组"}
        lcfg = self._twse_label_cfg()
        try:
            raw_win = body.get("window_months")
            win = max(1, min(int(raw_win), 36)) if raw_win is not None else lcfg["window_months"]
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "非法 window_months"}
        target_ym = str(body.get("target_ym") or "").strip()[:7] or None
        model_id = str(body.get("model") or "orchestrator")[:120]
        with self._db_lock:
            conn = db.connect(init_schema=False, db_path=self.db_path)
            try:
                res = _twse_labels.commit_batch(
                    conn, batch_ids=batch_ids, raw_out=raw_out, model_id=model_id,
                    window_months=win, target_ym=target_ym,
                )
            except ValueError as e:
                return 400, {"ok": False, "error": _redact(str(e), extra=(self.token,))[:300]}
            except LookupError as e:
                return 409, {"ok": False, "error": _redact(str(e), extra=(self.token,))[:300]}
            finally:
                conn.close()
        return 200, {
            "ok": True,
            "source": _twse_labels.SOURCE_NAME,
            "verdict": "labeled",
            "updates": res["written"],
            "rejected": 0,
            "needs_review": res["needs_review"],
            "evidence": res["evidence"],
        }

    def handle_extract_prepare(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        source = body.get("source")
        if source == _twse_labels.SOURCE_NAME:
            return self._prepare_twse_remarks(body)
        if not isinstance(source, str) or source not in _extract_specs.SPECS:
            return 400, {"ok": False, "error": f"未知提取源: {source!r}"}
        try:
            limit = max(1, min(int(body.get("limit", 12)), 50))
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "非法 limit"}
        retry_review, force = bool(body.get("retry_review", False)), bool(body.get("force", False))
        include_legacy = bool(body.get("include_legacy", False))

        spec = _extract_specs.SPECS[source]
        items: list[dict[str, Any]] = []
        with self._db_lock:
            conn = db.connect(init_schema=False, db_path=self.db_path)
            try:
                # item_key → (content_hash, 是否需重提)；needs_review 仅在 retry_review 或提示词/规约指纹变更
                # （含历史无指纹）时自动重提一次，与 runner.run 及菜单待提统计同口径
                cur_fp = _extract_runner.engine.spec_fingerprint(spec)
                done = {} if force else {
                    k: (h, _extract_runner.review_retryable(v, fp, cur_fp, retry_review=retry_review))
                    for k, h, v, fp in conn.execute(
                        "SELECT item_key, content_hash, verdict, spec_fp FROM llm_extract_log WHERE source=?", (source,),
                    )
                }
                synced = 0
                for key in spec.list_keys(conn, include_legacy=include_legacy):
                    if len(items) >= limit:
                        break
                    try:
                        item = spec.load_item(conn, key)
                    except Exception:  # noqa: BLE001
                        continue
                    if not item or not item.get("raw_text"):
                        continue
                    md = _extract_reduce.reduce_announcement(item["raw_text"], spec.reduce_spec)
                    if not md:
                        continue
                    chash = _extract_reduce.content_hash(md)
                    synced += _extract_runner._sync_reduced_archive(conn, source, key, md)
                    prev = done.get(key)
                    if prev is None or prev[0] != chash or prev[1]:
                        items.append({"item_key": key, "content_hash": chash, "meta": item.get("meta") or {}, "reduced_md": md})
                if synced:
                    conn.commit()
            finally:
                conn.close()
        return 200, {"ok": True, "source": source, "items": items}

    def handle_extract_commit(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        source, item_key, raw_out = body.get("source"), body.get("item_key"), body.get("raw_out")
        if source == _twse_labels.SOURCE_NAME:
            return self._commit_twse_remarks(body)
        if not isinstance(source, str) or source not in _extract_specs.SPECS:
            return 400, {"ok": False, "error": f"未知提取源: {source!r}"}
        if not isinstance(item_key, str) or not item_key.strip():
            return 400, {"ok": False, "error": "缺少 item_key"}
        if not isinstance(raw_out, dict):
            return 400, {"ok": False, "error": "raw_out 必须为 JSON 对象"}

        expected_hash = str(body.get("content_hash") or "").strip()
        spec = _extract_specs.SPECS[source]
        checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._db_lock:
            conn = db.connect(init_schema=False, db_path=self.db_path)
            try:
                item = spec.load_item(conn, item_key)
                if not item or not item.get("raw_text"):
                    return 404, {"ok": False, "error": f"未找到公告条目: {source}/{item_key}"}
                md = _extract_reduce.reduce_announcement(item["raw_text"], spec.reduce_spec)
                chash = _extract_reduce.content_hash(md)
                if expected_hash and chash != expected_hash:
                    return 409, {"ok": False, "error": f"content_hash 冲突({expected_hash} != {chash})，原文已变更"}
                rec, rejected = _extract_runner._commit_extracted_item(
                    conn, spec, source=source, item_key=item_key,
                    db_values=item["db_values"], md=md, chash=chash,
                    model_name=str(body.get("model") or "orchestrator")[:120],
                    system_prompt=str(body.get("system_prompt") or "")[:8000],
                    user_prompt=str(body.get("user_prompt") or "")[:32000],
                    raw_out=raw_out, checked_at=checked_at,
                )
            finally:
                conn.close()
        return 200, {
            "ok": True, "source": source, "item_key": item_key, "verdict": rec["verdict"],
            "updates": len(rec["updates"]), "rejected": len(rejected), "evidence": rec["evidence"],
        }


def create_server(
    host: str, port: int, *, token: str, db_path: Path | None = None,
    proxy_url: str | None = None, run_fn: Callable[[str, int], dict[str, Any]] | None = None,
) -> ThreadingHTTPServer:
    """构造内网纯标准库 ThreadingHTTPServer（支持单测绑定 127.0.0.1:0）。"""
    backend = SkillRunnerBackend(token=token, db_path=db_path, proxy_url=proxy_url, run_fn=run_fn)
    routes = {
        "/run": backend.handle_run,
        "/extract/prepare": backend.handle_extract_prepare,
        "/extract/commit": backend.handle_extract_commit,
    }

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[skill-runner] {self.address_string()} - {fmt % args}\n")

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> tuple[int, dict[str, Any] | None]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return 400, None
            if length < 0:
                return 400, None
            if length > _MAX_BODY_BYTES:
                return 413, None
            raw = self.rfile.read(length) if length else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return 400, None
            return (200, parsed) if isinstance(parsed, dict) else (400, None)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send_json(200, {"ok": True, "collectors": sorted(tp._COLLECTORS), "extract_sources": sorted(_EXTRACT_SOURCES)})
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not backend.verify_auth(self.headers.get("Authorization", "")):
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            handler = routes.get(self.path)
            if handler is None:
                self._send_json(404, {"ok": False, "error": "not found"})
                return
            status, body = self._read_json()
            if status != 200 or body is None:
                self._send_json(status, {"ok": False, "error": "payload too large" if status == 413 else "invalid json body"})
                return
            try:
                code, resp = handler(body)
            except Exception as e:  # noqa: BLE001
                code, resp = 500, {"ok": False, "error": _redact(f"{type(e).__name__}: {e}", extra=(backend.token,))[:200]}
            self._send_json(code, resp)

    server = ThreadingHTTPServer((host, port), _Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    ap = argparse.ArgumentParser(description="tradepulse 隔离技能执行沙箱（纯标准库内网 RPC）")
    ap.add_argument("--host", default="0.0.0.0", help="绑定地址（默认 0.0.0.0，仅容器私网可达）")
    ap.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    ap.add_argument("--db", default="", help="可选 SQLite 路径（默认 runtime/data/trade_pulse.db）")
    args = ap.parse_args()

    token = os.environ.get("TPA_RUNNER_TOKEN", "").strip()
    if not token:
        sys.stderr.write("[skill-runner] 错误: 必须设置非空 TPA_RUNNER_TOKEN 环境变量\n")
        sys.exit(2)

    srv = create_server(args.host, args.port, token=token, db_path=Path(args.db) if args.db else None)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown, daemon=True).start())
    print(f"[skill-runner] 已启动 http://{args.host}:{args.port}（白名单 {len(tp._COLLECTORS)} 采集器 / {len(_EXTRACT_SOURCES)} 提取源）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
