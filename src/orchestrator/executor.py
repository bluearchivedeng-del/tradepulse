"""主控 Agent → 隔离沙箱容器（skill-runner）的窄内网 RPC 客户端。

安全边界：
  1. 采集代码执行与 SQLite 写入全部在无模型密钥的独立 skill-runner 容器内完成；
  2. /extract/prepare 仅拉取不可信纯数据（meta + reduced_md），由主控本地用可信 SourceSpec
     + src/llm/fencing.py 编译 Prompt 并走统一 src/llm/provider.py 调模型，再经 /extract/commit
     在沙箱内执行三道确定性硬守门落库。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sys
import time
from typing import Any, Callable

import httpx

from .. import config
from ..llm.provider import call_openai_json, merge_usage, new_usage
from ..registry import COLLECTOR_BY_MODULE, COLLECT_TIMEOUT, EXTRACT_SOURCES
from .schema import SkillRunResult

_TWSE_LABEL_WORKERS = 3


def remote_runner_config() -> tuple[str, str]:
    """读取远程 skill-runner 沙箱地址与一次性鉴权 Token。"""
    return (
        config._raw_env("TPA_SKILL_RUNNER_URL", "").rstrip("/"),
        config._raw_env("TPA_RUNNER_TOKEN", ""),
    )


def _load_extract_modules():
    """从只读挂载的 runtime/skills/tp-extract 加载声明式规约与 Prompt 编译器（不触库、不写盘）。"""
    tp_root = str(config.TP_ROOT)
    ext_dir = str(config.TP_ROOT / "skills" / "tp-extract")
    for p in (tp_root, ext_dir):
        if p not in sys.path:
            sys.path.insert(0, p)
    import engine as ext_engine
    import specs as ext_specs

    return ext_engine, ext_specs


def _validate_extract_json(out: object) -> str:
    if not isinstance(out, dict):
        return "顶层不是 JSON 对象"
    if not isinstance(out.get("fields"), dict):
        return "缺少 fields 对象"
    return ""


def _extract_summary_dict(
    *, ok: bool, summary: str, usage: dict[str, int],
    processed: int = 0, updates: int = 0, needs_review: int = 0,
    item_traces: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "ok": ok,
        "processed": processed,
        "updates": updates,
        "needs_review": needs_review,
        "usage": usage,
        "item_traces": item_traces or [],
        "summary": summary,
    }


class RemoteSkillRunner:
    """主控 Agent → 独立 skill-runner 容器的内网 HTTP RPC 客户端（禁重定向 + 禁环境代理 + Bearer 鉴权）。"""

    def __init__(self, base_url: str, token: str) -> None:
        if not base_url or not token:
            raise ValueError("RemoteSkillRunner 必须同时配置 base_url 与 token")
        self.base_url = base_url.rstrip("/")
        self.token = token.strip()

    def _redact(self, text: str) -> str:
        return config.redact_secrets(text, extra=(self.token,))

    def _post(self, path: str, body: dict[str, Any], *, timeout: float) -> tuple[int, dict[str, Any], str]:
        """统一内网 POST 调用，返回 (status_code, json_dict, err_msg)；异常时 status=0。"""
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        try:
            with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
                resp = client.post(f"{self.base_url}{path}", headers=headers, json=body)
            data = resp.json() if resp.content else {}
            if resp.status_code == 200 and isinstance(data, dict):
                return 200, data, ""
            detail = data.get("error") if isinstance(data, dict) else resp.text[:200]
            return resp.status_code, (data if isinstance(data, dict) else {}), self._redact(f"HTTP {resp.status_code}: {detail}")
        except Exception as e:  # noqa: BLE001
            return 0, {}, self._redact(f"{type(e).__name__}: {e}")

    def run_collector(self, module: str, *, timeout: int | None = None) -> SkillRunResult:
        spec = COLLECTOR_BY_MODULE[module]
        eff_timeout = timeout if timeout is not None else COLLECT_TIMEOUT.get(module, 300)
        t0 = time.monotonic()
        code, data, err = self._post("/run", {"module": module, "timeout": eff_timeout}, timeout=float(eff_timeout) + 30.0)
        elapsed = round(time.monotonic() - t0, 1)
        if code != 200:
            return SkillRunResult(
                module=module, host_group=spec.host_group or module, ok=False, exit_code=-1,
                duration_s=elapsed, tail=f"skill-runner RPC 失败({err})", silent_failure=None,
                used_proxy=False, extract_source=EXTRACT_SOURCES.get(module, ""), extract_ran=False,
            )
        return SkillRunResult(
            module=module,
            host_group=str(data.get("host_group") or spec.host_group or module),
            ok=bool(data.get("ok", False)),
            exit_code=int(data.get("exit_code", 0)),
            duration_s=float(data.get("duration_s", elapsed)),
            tail=self._redact(str(data.get("tail") or ""))[-4000:],
            silent_failure=data.get("silent_failure"),
            used_proxy=bool(data.get("used_proxy", False)),
            extract_source=EXTRACT_SOURCES.get(module, ""),
            extract_ran=False,
        )

    def _extract_twse_remarks(
        self,
        *,
        limit: int | None = None,
        llm_fn: Callable[[str, str], object] | None = None,
        model_name: str | None = None,
    ) -> dict[str, Any]:
        """台股月营收备注两阶段物理隔离增量标注：prepare(沙箱筛新备注) → 围栏批量标注(主控) → commit(沙箱硬守门写库)。"""
        usage = new_usage()
        if llm_fn is None and config.mode() != "deepseek":
            return _extract_summary_dict(
                ok=True, usage=usage,
                summary="未配置完整 LLM Key，跳过台股备注增量标注（原文保留于 tw_revenue_monthly）",
            )

        prep_body: dict[str, Any] = {"source": "twse_remarks"}
        if limit is not None:
            prep_body["limit"] = int(limit)
        code, prep, err = self._post("/extract/prepare", prep_body, timeout=60.0)
        if code != 200 or not prep.get("ok"):
            return _extract_summary_dict(ok=False, usage=usage, summary=f"extract/prepare 失败({err or prep.get('error', '')})")

        pending = prep.get("items") or []
        if not pending:
            return _extract_summary_dict(ok=True, usage=usage, summary="无新增台股月营收备注待标注")

        twse_labels = config.load_twse_labels_module()
        if twse_labels is None:
            return _extract_summary_dict(ok=False, usage=usage, summary="未找到只读挂载的 tp-extract/twse_labels.py")
        bsize = max(1, min(int(prep.get("batch_size") or twse_labels.DEFAULT_BATCH_SIZE), twse_labels.MAX_COMMIT_BATCH))
        win_months = int(prep.get("window_months") or twse_labels.DEFAULT_WINDOW_MONTHS)
        eff_model = model_name or config.MODEL or "custom"
        batches = [pending[i : i + bsize] for i in range(0, len(pending), bsize)]
        # 主线程预编译全部批次围栏 Prompt，避免并发首次加载 fencing 竞态，线程仅执行网络 I/O
        prepared = [
            (
                idx,
                len(batch),
                [str(it.get("id") or "") for it in batch],
                *twse_labels.build_prompt(batch),
            )
            for idx, batch in enumerate(batches, 1)
        ]

        def _run_batch(job: tuple[int, int, list[str], str, str]) -> dict[str, Any]:
            idx, n_items, batch_ids, sys_p, usr_p = job
            t_b = time.monotonic()
            local_usage = new_usage()
            batch_key = f"batch-{idx}/{len(batches)}({n_items}条)"
            base_trace = {
                "item_key": batch_key,
                "content_hash": batch_ids[0].split("_", 1)[-1][:16] if batch_ids else "",
                "reduced_md_chars": len(usr_p),
                "updates": 0,
                "rejected": 0,
            }
            try:
                if llm_fn is not None:
                    raw_out = llm_fn(sys_p, usr_p)
                    if v_err := twse_labels.validate_llm_batch(raw_out, batch_ids):
                        raise ValueError(v_err)
                else:
                    raw_out = call_openai_json(
                        base_url=config.BASE_URL,
                        api_key=config.API_KEY,
                        model=eff_model,
                        system_prompt=sys_p,
                        user_content=usr_p,
                        validator=lambda out, _ids=batch_ids: twse_labels.validate_llm_batch(out, _ids),
                        usage=local_usage,
                        label=f"twse-label {idx}/{len(batches)}",
                        timeout=150.0,
                        max_retries=3,
                        stream=True,
                        max_stream_seconds=360.0,
                        max_tokens=8192,
                    )
            except Exception as e:  # noqa: BLE001 单批失败不阻塞其余批
                err_s = f"{batch_key}: LLM 失败({type(e).__name__})"
                return {
                    "ok": False, "usage": local_usage, "updates": 0, "needs_review": 0, "error": err_s,
                    "trace": {**base_trace, "elapsed_s": round(time.monotonic() - t_b, 2), "verdict": "error", "error": err_s},
                }

            c_code, cdata, c_err = self._post(
                "/extract/commit",
                {
                    "source": "twse_remarks",
                    "batch_ids": batch_ids,
                    "raw_out": raw_out,
                    "model": eff_model,
                    "window_months": win_months,
                },
                timeout=60.0,
            )
            elapsed_b = round(time.monotonic() - t_b, 2)
            if c_code != 200 or not cdata.get("ok"):
                err_s = self._redact(f"{batch_key}: commit 失败({c_err or cdata.get('error', '')})")
                return {
                    "ok": False, "usage": local_usage, "updates": 0, "needs_review": 0, "error": err_s,
                    "trace": {**base_trace, "elapsed_s": elapsed_b, "verdict": "commit_error", "error": err_s},
                }

            upd_n = int(cdata.get("updates", 0))
            nr_n = int(cdata.get("needs_review", 0))
            return {
                "ok": True,
                "usage": local_usage,
                "updates": upd_n,
                "needs_review": nr_n,
                "error": "",
                "trace": {
                    **base_trace,
                    "elapsed_s": elapsed_b,
                    "verdict": str(cdata.get("verdict") or "labeled"),
                    "updates": upd_n,
                    "rejected": int(cdata.get("rejected", 0)),
                    "evidence": self._redact(str(cdata.get("evidence") or ""))[:240],
                },
            }

        if len(prepared) <= 1:
            batch_results = [_run_batch(job) for job in prepared]
        else:
            workers = min(_TWSE_LABEL_WORKERS, len(prepared))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_run_batch, job) for job in prepared]
                # 按原始批次序回收，保证 item_traces 与留档完全确定
                batch_results = [fut.result() for fut in futs]

        processed = updates = needs_review = 0
        errors: list[str] = []
        item_traces: list[dict[str, Any]] = []
        for res in batch_results:
            merge_usage(usage, res["usage"])
            item_traces.append(res["trace"])
            if res["ok"]:
                processed += 1
                updates += res["updates"]
                needs_review += res["needs_review"]
            elif res["error"]:
                errors.append(res["error"])

        summary = f"标注 {processed}/{len(batches)} 批（写入 {updates} 条，待核 {needs_review} 条）"
        if errors:
            summary += "；异常: " + "; ".join(errors)[:160]
        return _extract_summary_dict(
            ok=not errors, summary=self._redact(summary), usage=usage,
            processed=processed, updates=updates, needs_review=needs_review, item_traces=item_traces,
        )

    def extract_source(
        self,
        source: str,
        *,
        limit: int | None = None,
        llm_fn: Callable[[str, str], dict] | None = None,
        model_name: str | None = None,
    ) -> dict[str, Any]:
        """两阶段物理隔离语义提取/标注：prepare(沙箱) → LLM(主控统一 provider) → commit(沙箱硬守门)。"""
        if source == "twse_remarks":
            return self._extract_twse_remarks(limit=limit, llm_fn=llm_fn, model_name=model_name)

        eff_limit = 12 if limit is None else limit
        usage = new_usage()
        if llm_fn is None and config.mode() != "deepseek":
            return _extract_summary_dict(ok=True, usage=usage, summary="未配置完整 LLM Key，跳过提取（原文保留于 text_archive）")

        code, prep, err = self._post("/extract/prepare", {"source": source, "limit": eff_limit}, timeout=60.0)
        if code != 200 or not prep.get("ok"):
            return _extract_summary_dict(ok=False, usage=usage, summary=f"extract/prepare 失败({err or prep.get('error', '')})")

        pending = prep.get("items") or []
        if not pending:
            return _extract_summary_dict(ok=True, usage=usage, summary="无新增/变更公告待提取")

        ext_engine, ext_specs = _load_extract_modules()
        spec = ext_specs.SPECS[source]
        eff_model = model_name or config.MODEL or "custom"
        processed = updates = needs_review = 0
        errors: list[str] = []
        item_traces: list[dict[str, Any]] = []

        for item in pending:
            t_item = time.monotonic()
            key = str(item.get("item_key") or "")
            chash = str(item.get("content_hash") or "")
            meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
            reduced_md = str(item.get("reduced_md") or "")
            sys_p, usr_p = ext_engine.build_prompt(spec, meta, reduced_md)
            base_trace = {"item_key": key, "content_hash": chash, "reduced_md_chars": len(reduced_md), "updates": 0, "rejected": 0}

            try:
                if llm_fn is not None:
                    raw_out = llm_fn(sys_p, usr_p)
                    if v_err := _validate_extract_json(raw_out):
                        raise ValueError(v_err)
                else:
                    raw_out = call_openai_json(
                        base_url=config.BASE_URL, api_key=config.API_KEY, model=eff_model,
                        system_prompt=sys_p, user_content=usr_p, validator=_validate_extract_json,
                        usage=usage, label=f"tp-extract {source}/{key}",
                        timeout=150.0, max_retries=2, stream=True, max_stream_seconds=360.0,
                    )
            except Exception as e:  # noqa: BLE001 单篇失败不拖垮同源其余条目
                err_s = f"{key}: LLM 失败({type(e).__name__})"
                errors.append(err_s)
                item_traces.append({**base_trace, "elapsed_s": round(time.monotonic() - t_item, 2), "verdict": "error", "error": err_s})
                continue

            c_code, cdata, c_err = self._post(
                "/extract/commit",
                {
                    "source": source, "item_key": key, "content_hash": chash, "model": eff_model,
                    "system_prompt": sys_p, "user_prompt": usr_p, "raw_out": raw_out,
                },
                timeout=60.0,
            )
            elapsed_i = round(time.monotonic() - t_item, 2)
            if c_code != 200 or not cdata.get("ok"):
                err_s = self._redact(f"{key}: commit 失败({c_err or cdata.get('error', '')})")
                errors.append(err_s)
                item_traces.append({**base_trace, "elapsed_s": elapsed_i, "verdict": "commit_error", "error": err_s})
                continue

            processed += 1
            upd_n, rej_n = int(cdata.get("updates", 0)), int(cdata.get("rejected", 0))
            verdict = str(cdata.get("verdict") or "?")
            updates += upd_n
            if verdict == "needs_review":
                needs_review += 1
            item_traces.append({
                **base_trace, "elapsed_s": elapsed_i, "verdict": verdict,
                "updates": upd_n, "rejected": rej_n,
                "evidence": self._redact(str(cdata.get("evidence") or ""))[:240],
            })

        summary = f"处理 {processed} 篇（写入 {updates} 项，待审 {needs_review} 篇）"
        if errors:
            summary += "；异常: " + "; ".join(errors)[:160]
        return _extract_summary_dict(
            ok=not errors, summary=self._redact(summary), usage=usage,
            processed=processed, updates=updates, needs_review=needs_review, item_traces=item_traces,
        )
