#!/usr/bin/env python3
"""无人值守自动告警同步器（纯 Python 标准库 + gh CLI）。

职责：
  1. 扫描 scratch/recent_failures.json 与当日 ERRORS-YYYYMMDD.md；
  2. 仅当存在「连续失败 >= min_streak 次的采集器」「表龄期超期」或「关键步骤失败」时，
     创建或原地更新唯一一条置顶告警 Issue（避免每日重复刷屏）；
     例外：注册表标记 manual_feed（源站有人机验证、靠投喂箱留档）且从未出数的空表只在正文留痕、
     不触发告警——线上无可执行的补救动作，挂永久告警只会淹没真实故障；曾出数后断更照常告警；
  3. 一旦全部恢复健康且存在未关闭的告警 Issue，自动附恢复说明并关闭。

安全边界：
  - 全部外部命令以列表参数调用 gh，杜绝 shell 注入；
  - 输出正文经纵深脱敏，杜绝密钥与令牌泄露到公开 Issue。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable

ISSUE_TITLE = "[tradepulse-alert] 采集器连续故障或数据表超期告警"
_NO_DATA = "(空/缺表)"   # 与 src/tools/freshness.evaluate 的空表措辞一致

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"([?&]api_key=)[^&\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(\bBearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1[REDACTED]"),
    (re.compile(r"(X-Api-Key\s*:\s*)[^\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Ocp-Apim-Subscription-Key\s*:\s*)[^\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(https?://)([^/\s:@]+):([^/\s:@]+)@"), r"\1[REDACTED]@"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\b[0-9a-f]{32}\.[A-Za-z0-9]{10,}\b"), "[REDACTED]"),
)

_ENV_SECRET_KEYS = (
    "DEEPSEEK_API_KEY",
    "FAS_API_KEY",
    "COMTRADE_KEY",
    "KOREA_AI_API_KEY",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "TPA_RUNNER_TOKEN",
)


def redact_secrets(text: str) -> str:
    """对 Issue 正文做纵深脱敏（纯标准库实现，与 src/config.py 保持一致）。"""
    if not text:
        return text
    out = text
    for key in _ENV_SECRET_KEYS:
        val = (os.environ.get(key) or "").strip()
        if val and len(val) >= 6 and val != "DEMO_KEY" and val in out:
            out = out.replace(val, "[REDACTED]")
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def parse_stale_rows(errors_md: str) -> list[dict[str, str]]:
    """从 ERRORS-YYYYMMDD.md 的「## 表龄期超期提醒」Markdown 表格中提取超期记录。"""
    if not errors_md:
        return []
    in_section = False
    rows: list[dict[str, str]] = []
    for raw_line in errors_md.splitlines():
        line = raw_line.strip()
        if line.startswith("## "):
            in_section = "表龄期超期提醒" in line
            continue
        if not in_section or not line.startswith("|"):
            continue
        cells = [c.strip().strip("`") for c in line.strip("|").split("|")]
        if len(cells) < 5:
            continue
        if cells[0] in ("模块", "---") or all(set(c) <= {"-", ":"} for c in cells):
            continue
        rows.append({
            "module": cells[0],
            "table": cells[1],
            "latest": cells[2],
            "age": cells[3],
            "max_age": cells[4],
        })
    return rows


def load_manual_feed_modules(script_file: str = "") -> frozenset[str]:
    """只读加载注册表 src/registry.py 的人工投喂源（CollectorSpec.manual_feed → MANUAL_FEED）。

    按脚本自身位置定位仓库，不经 sys.path、不导入 src 包；任何加载失败都返回空集，
    即退回「全部超期表都告警」的既有行为，绝不因加载失败而静默压制告警。
    """
    try:
        root = Path(script_file or __file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("tp_registry_for_alert", root / "src" / "registry.py")
        if spec is None or spec.loader is None:
            return frozenset()
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return frozenset(str(m) for m in getattr(mod, "MANUAL_FEED", ()))
    except Exception:  # noqa: BLE001
        return frozenset()


def split_stale_rows(
    stale: list[dict[str, str]],
    manual_feed: frozenset[str] | set[str] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """把超期表拆成 (计入告警, 待投喂留痕)：仅「人工投喂源 + 从未出数(空/缺表)」留痕不告警。"""
    feed = load_manual_feed_modules() if manual_feed is None else frozenset(manual_feed)
    alerting: list[dict[str, str]] = []
    pending: list[dict[str, str]] = []
    for row in stale:
        if row["module"] in feed and row["latest"] == _NO_DATA:
            pending.append(row)
        else:
            alerting.append(row)
    return alerting, pending


def collect_alert_state(
    failures_path: Path,
    errors_path: Path | None = None,
    *,
    min_streak: int = 3,
    step_errors: list[str] | None = None,
    manual_feed_modules: frozenset[str] | set[str] | None = None,
) -> dict[str, Any]:
    """汇总当前是否满足告警阈值（纯本地只读逻辑，便于单测）。"""
    threshold = max(1, int(min_streak))
    persistent: list[dict[str, Any]] = []
    if failures_path.is_file():
        try:
            raw = json.loads(failures_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        failures = raw.get("failures") if isinstance(raw, dict) else {}
        if isinstance(failures, dict):
            for mod, entry in failures.items():
                if not isinstance(entry, dict):
                    continue
                try:
                    streak = int(entry.get("consecutive_failures") or 0)
                except (TypeError, ValueError):
                    streak = 0
                if streak >= threshold:
                    persistent.append({
                        "module": str(entry.get("module") or mod),
                        "consecutive_failures": streak,
                        "stage": str(entry.get("stage") or "collect"),
                        "date": str(entry.get("date") or ""),
                        "exit_code": entry.get("exit_code"),
                        "error": redact_secrets(str(entry.get("error") or "执行失败")).replace("\n", " ")[:200],
                    })
    persistent.sort(key=lambda x: (-x["consecutive_failures"], x["module"]))

    stale: list[dict[str, str]] = []
    if errors_path is not None and errors_path.is_file():
        try:
            stale = parse_stale_rows(errors_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            stale = []
    stale, pending_feed = split_stale_rows(stale, manual_feed_modules)

    steps_clean = [
        redact_secrets(str(s)).replace("\n", " ").strip()[:240]
        for s in (step_errors or ())
        if str(s).strip()
    ]
    should_alert = bool(persistent or stale or steps_clean)
    return {
        "should_alert": should_alert,
        "min_streak": threshold,
        "persistent_failures": persistent,
        "stale_tables": stale,
        "step_errors": steps_clean,
        "pending_feed_tables": pending_feed,
    }


def _safe_https_url(url: str) -> str:
    s = (url or "").strip()
    if s.startswith(("https://", "http://")) and not any(ch.isspace() for ch in s):
        return s
    return ""


def render_issue_body(
    state: dict[str, Any],
    *,
    run_date: str = "",
    run_url: str = "",
) -> str:
    """渲染脱敏后的告警 Issue Markdown 正文。"""
    day = (run_date or "").strip() or _dt.datetime.now(_dt.timezone.utc).date().isoformat()
    safe_url = _safe_https_url(run_url)
    lines = [
        f"## tradepulse 每日流水线自动告警（最近更新：{day} UTC）",
        "",
        "本 Issue 由 `.github/workflows/daily.yml` 自动维护：存在持续故障或表龄期超期时原地更新，全部恢复后自动关闭。",
    ]
    if safe_url:
        lines.append(f"- 最近运行日志：{safe_url}")

    if step_errs := state.get("step_errors") or []:
        lines += ["", "### 流水线关键步骤异常", ""]
        for err in step_errs:
            lines.append(f"- {err}")

    if persistent := state.get("persistent_failures") or []:
        min_s = state.get("min_streak", 3)
        lines += [
            "",
            f"### 连续失败采集器（连续 ≥ {min_s} 次，共 {len(persistent)} 项）",
            "",
            "| 模块 | 连续失败 | 阶段 | 最近失败日 | 脱敏错误摘要 |",
            "|---|---:|---|---|---|",
        ]
        for item in persistent:
            err_cell = str(item.get("error") or "").replace("|", "\\|")
            lines.append(
                f"| `{item['module']}` | {item['consecutive_failures']} 次 | `{item['stage']}` "
                f"| `{item['date']}` | {err_cell} |"
            )

    if stale := state.get("stale_tables") or []:
        lines += [
            "",
            f"### 数据表龄期超期（共 {len(stale)} 项）",
            "",
            "| 模块 | 数据表 | 最新期号 | 当前龄期 | 容忍上限 |",
            "|---|---|---|---|---|",
        ]
        for row in stale:
            lines.append(
                f"| `{row['module']}` | `{row['table']}` | `{row['latest']}` "
                f"| {row['age']} | {row['max_age']} |"
            )

    if pending := state.get("pending_feed_tables") or []:
        lines += [
            "",
            f"### 待投喂源（从未出数，不计入告警，共 {len(pending)} 项）",
            "",
            *[
                f"- `{row['module']}` · `{row['table']}`：源站有人机验证、不绕过，月报正文经投喂箱留档后自动消失"
                for row in pending
            ],
        ]

    lines += [
        "",
        "### 排查入口",
        "- 查看本次 Actions Artifact `reports-YYYYMMDD/ERRORS-YYYYMMDD.md` 获取脱敏后的原始 traceback；",
        "- 本地复现前可执行 `make restore-db FORCE=1` 同步最新库快照，再用 `make test` 验证修复。",
    ]
    return redact_secrets("\n".join(lines)) + "\n"


def _default_gh_runner(args: list[str], input_text: str | None = None) -> str:
    proc = subprocess.run(
        ["gh", *args],
        input=input_text,
        text=True,
        capture_output=True,
        check=True,
    )
    return proc.stdout


def _find_open_alert_issue(runner: Callable[[list[str], str | None], str]) -> int | None:
    raw = runner(
        [
            "issue", "list",
            "--state", "open",
            "--search", "[tradepulse-alert] in:title",
            "--json", "number,title",
            "--limit", "20",
        ],
        None,
    )
    try:
        items = json.loads(raw or "[]")
    except ValueError:
        return None
    if not isinstance(items, list):
        return None
    for item in items:
        if isinstance(item, dict) and item.get("title") == ISSUE_TITLE:
            try:
                return int(item["number"])
            except (TypeError, ValueError):
                continue
    return None


def sync_alert_issue(
    state: dict[str, Any],
    *,
    run_date: str = "",
    run_url: str = "",
    dry_run: bool = False,
    runner: Callable[[list[str], str | None], str] | None = None,
) -> dict[str, Any]:
    """根据告警状态幂等同步 GitHub Issue（创建 / 原地更新 / 自动关闭 / 无操作）。"""
    day = (run_date or "").strip() or _dt.datetime.now(_dt.timezone.utc).date().isoformat()
    should_alert = bool(state.get("should_alert"))
    body = render_issue_body(state, run_date=day, run_url=run_url) if should_alert else ""

    if dry_run and runner is None:
        return {
            "action": "dry_run_alert" if should_alert else "dry_run_ok",
            "issue_number": None,
            "body": body,
        }

    gh = runner or _default_gh_runner
    existing = _find_open_alert_issue(gh)

    if should_alert:
        if existing is not None:
            if not dry_run:
                gh(["issue", "edit", str(existing), "--body-file", "-"], body)
            return {"action": "updated", "issue_number": existing, "body": body}
        out = "" if dry_run else gh(["issue", "create", "--title", ISSUE_TITLE, "--body-file", "-"], body)
        return {"action": "created", "issue_number": None, "output": out.strip(), "body": body}

    if existing is not None:
        comment = f"全部采集器连续故障与数据表新鲜度均已恢复正常（{day} UTC），自动关闭本告警。"
        if not dry_run:
            gh(["issue", "close", str(existing), "--comment", comment], None)
        return {"action": "closed", "issue_number": existing, "comment": comment}

    return {"action": "noop", "issue_number": None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="tradepulse 连续故障与超期自动告警 Issue 同步器")
    ap.add_argument("--failures", default="scratch/recent_failures.json", help="失败记忆 JSON 路径")
    ap.add_argument("--errors", default="", help="当日 ERRORS-YYYYMMDD.md 路径（可选）")
    ap.add_argument("--min-streak", type=int, default=3, help="触发告警的最小连续失败次数（默认 3）")
    ap.add_argument("--run-date", default="", help="运行日期 YYYY-MM-DD（默认 UTC 今日）")
    ap.add_argument("--run-url", default="", help="GitHub Actions 运行详情 URL（可选）")
    ap.add_argument("--step-error", action="append", default=[], help="关键流水线步骤失败说明（可重复）")
    ap.add_argument("--dry-run", action="store_true", help="仅预演评估与正文渲染，不写入 GitHub Issue")
    args = ap.parse_args(argv)

    errors_p = Path(args.errors) if args.errors else None
    state = collect_alert_state(
        Path(args.failures),
        errors_p,
        min_streak=args.min_streak,
        step_errors=args.step_error,
    )
    res = sync_alert_issue(
        state,
        run_date=args.run_date,
        run_url=args.run_url,
        dry_run=args.dry_run,
    )
    action = res["action"]
    if action == "noop" or action == "dry_run_ok":
        print("[alert-issue] 状态健康，无待处理告警")
    else:
        num = f" #{res['issue_number']}" if res.get("issue_number") else ""
        print(f"[alert-issue] 同步完成: action={action}{num}")
        if args.dry_run and res.get("body"):
            print(res["body"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
