"""轻量级未恢复失败记录（scratch/recent_failures.json，纯确定性、全量脱敏）。

职责：
  1. 如实记录最近一次编排运行中采集或公告提取失败的模块与脱敏错误摘要；
  2. 为次日 Skill 菜单（failed_recently）提供重跑记忆，安全护栏自动拉回未恢复源；
  3. 某模块一旦跑通即自动清除记录，避免陈旧报错长期污染调度。
"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
import time
from typing import Any

from .. import config
from ..registry import RETIRED

_RETENTION_DAYS = 14


def _resolve_path(path: Path | None = None) -> Path:
    return path if path is not None else config.failures_file()


def _parse_iso_date(raw: Any) -> _dt.date | None:
    s = str(raw or "").strip()[:10]
    try:
        return _dt.date.fromisoformat(s)
    except ValueError:
        return None


def load_failures(*, path: Path | None = None) -> dict[str, dict[str, Any]]:
    """读取当前未恢复失败表；文件缺失或格式损坏时安全回退空字典。"""
    p = _resolve_path(path)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = data.get("failures") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for mod, entry in raw.items():
        if isinstance(mod, str) and mod and mod not in RETIRED and isinstance(entry, dict):
            out[mod] = dict(entry)
    return out


def save_failures(failures: dict[str, dict[str, Any]], *, path: Path | None = None) -> Path:
    """原子落盘未恢复失败表（全量脱敏）。"""
    p = _resolve_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "failures": failures}
    rendered = config.redact_secrets(json.dumps(payload, ensure_ascii=False, indent=2)) + "\n"
    tmp = p.with_name(f"{p.name}.tmp")
    tmp.write_text(rendered, encoding="utf-8")
    tmp.replace(p)
    return p


def recent_failed_modules(
    *,
    today: _dt.date | None = None,
    days: int = 3,
    path: Path | None = None,
) -> set[str]:
    """返回近 N 日内仍处于失败状态的现役模块集合（供菜单 failed_recently 使用）。"""
    ref = today or _dt.date.today()
    cutoff = ref - _dt.timedelta(days=max(0, days))
    mods: set[str] = set()
    for mod, entry in load_failures(path=path).items():
        d = _parse_iso_date(entry.get("date"))
        if d is None or d >= cutoff:
            mods.add(mod)
    return mods


def summarize_lane_failure(
    result: dict[str, Any],
    *,
    max_chars: int = 300,
) -> tuple[str, str, str] | None:
    """从单条通道执行结果中提取失败阶段、脱敏摘要与脱敏尾部（先脱敏后截断）；成功返回 None。"""
    collect_ok = bool(result.get("ok", False))
    extract_failed = bool(result.get("extract_ran") and not result.get("extract_ok", False))
    if collect_ok and not extract_failed:
        return None
    if not collect_ok:
        safe_tail = config.redact_secrets(str(result.get("tail") or "")).strip()
        last_line = safe_tail.splitlines()[-1] if safe_tail else "采集失败"
        err_msg = config.redact_secrets(str(result.get("silent_failure") or last_line))[:max_chars]
        return "collect", err_msg, safe_tail
    err_msg = config.redact_secrets(
        f"tp-extract({result.get('extract_source') or '?'}) 失败: {result.get('extract_summary') or ''}"
    )[:max_chars]
    return "extract", err_msg, err_msg


def update_from_run(
    lane_results: list[dict[str, Any]],
    *,
    today: str,
    path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """根据本次编排执行结果更新失败记忆：失败写入/递增，成功自动清除，超龄自动裁剪。"""
    ref_day = _parse_iso_date(today) or _dt.date.today()
    cutoff = ref_day - _dt.timedelta(days=_RETENTION_DAYS)
    now_utc = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())

    cur = {
        mod: entry
        for mod, entry in load_failures(path=path).items()
        if (d := _parse_iso_date(entry.get("date"))) is None or d >= cutoff
    }

    for r in lane_results:
        if r.get("extract_only"):
            continue
        mod = str(r.get("module") or "").strip()
        if not mod or mod in RETIRED:
            continue

        summary = summarize_lane_failure(r, max_chars=300)
        if summary is None:
            cur.pop(mod, None)
            continue
        stage, err_msg, _ = summary
        prev = cur.get(mod) or {}
        prev_cnt = int(prev.get("consecutive_failures") or 0)

        cur[mod] = {
            "module": mod,
            "date": ref_day.isoformat(),
            "updated_at": now_utc,
            "stage": stage,
            "exit_code": int(r.get("exit_code", -1)),
            "used_proxy": bool(r.get("used_proxy", False)),
            "silent_failure": config.redact_secrets(str(r["silent_failure"]))[:200] if r.get("silent_failure") else None,
            "error": err_msg,
            "consecutive_failures": prev_cnt + 1,
        }

    save_failures(cur, path=path)
    return cur
