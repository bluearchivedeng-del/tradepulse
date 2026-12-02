"""结构化病历库 Markdown 导出（scratch/casebook.md，随 Release 持久）。"""
from pathlib import Path
import time

from .. import config

DISPOSITION_LABELS = {
    "auto_fixed": "已自动修复",
    "transient_no_fix": "瞬时/波动(无需改码)",
    "observing": "观察中(疑似波动)",
    "patch_pending": "补丁待人审",
    "refused": "已拒绝改码(环境/数据类)",
    "blind_spot": "站点边界(盲区)",
    "needs_human": "待人工排查",
}


def render_casebook_md(cases: list[dict], st: dict) -> str:
    """将病历列表与统计字典渲染为人类可读 Markdown。"""
    bd = st["by_disposition"]
    lines = [
        "# tradepulse 历史病历与修复方案库（Casebook）",
        "",
        f"- 更新时间: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
        f"- 病历总数: **{st['total']}** 份（累计事件 {st['occurrences']} 次 | "
        f"瞬时/自愈免修 {st['auto_resolved']} 次 | 自动修复尝试 {st['repair_attempts']} 次）",
        f"- 定性分布: 已自动修复 **{bd.get('auto_fixed', 0)}** | "
        f"瞬时无需改码 **{bd.get('transient_no_fix', 0)}** | "
        f"观察中 **{bd.get('observing', 0)}** | "
        f"补丁待人审 **{bd.get('patch_pending', 0)}** | "
        f"拒绝改码 **{bd.get('refused', 0)}** | "
        f"盲区 **{bd.get('blind_spot', 0)}** | "
        f"待人工 **{bd.get('needs_human', 0)}**",
        "",
        "> 说明：本病历库由诊断与自动修复闭环持续自动维护。瞬时波动（如 429/超时/网络抖动）"
        "在次日自愈后会自动归档为「瞬时无需改码」，后续同错在容忍窗内零成本短路；"
        "强 bug 的修复方案与补丁 diff 随时间累积并反哺后续诊断与改码。",
        "",
    ]
    if not cases:
        lines.append("（尚无真实历史病历记录）")
        return "\n".join(lines) + "\n"

    lines += [
        "## 总览表",
        "",
        "| # | 模块 | 定性 | 分级 | 出现/活跃天/自愈 | 修复状态 | 错误指纹 | 最近出现 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        label = DISPOSITION_LABELS.get(c["disposition"], c["disposition"])
        sig_short = c["error_sig"].replace("|", "\\|")[:60]
        rep_s = c["last_repair_status"] or "-"
        if c["commit_sha"]:
            rep_s += f" (`{c['commit_sha'][:7]}`)"
        lines.append(
            f"| #{c['id']} | `{c['module']}` | {label} | `{c['hypothesis']}` | "
            f"{c['occurrences']} / {c['active_days']}d / {c['auto_resolved_count']} | "
            f"{rep_s} | `{sig_short}` | {c['last_seen']} |"
        )
    lines += ["", "## 病历详情", ""]
    for c in cases:
        label = DISPOSITION_LABELS.get(c["disposition"], c["disposition"])
        sig_clean = (c["error_sig"] or "").replace("`", "'").replace("\n", " ")
        sample_clean = (c["sample_error"] or "").replace("`", "'").replace("\n", " ")
        lines += [
            f"### 病历 #{c['id']} · `{c['module']}` · {label}",
            "",
            f"- **错误指纹**: `{sig_clean}`",
            f"- **原始报错样本**: `{sample_clean}`",
            f"- **类型 / 分级**: `{c['kind']}` / `{c['hypothesis']}`",
            f"- **频次**: 首见 {c['first_seen']} · 最近 {c['last_seen']} · "
            f"累计 {c['occurrences']} 次（跨 {c['active_days']} 天，自愈 {c['auto_resolved_count']} 次）",
        ]
        if c["repair_attempts"] or c["last_repair_status"]:
            commit_part = f" · 提交 `{c['commit_sha'][:7]}`" if c["commit_sha"] else ""
            lines.append(
                f"- **修复记录**: 尝试 {c['repair_attempts']} 次 · "
                f"状态 `{c['last_repair_status'] or '-'}`"
                f"（{c['last_repaired_at'] or '-'}）{commit_part}"
            )
        if c["fix_proposal"]:
            lines += ["", "#### 诊断与修复方案", "", c["fix_proposal"]]
        if c["code_note"]:
            lines += ["", f"**改码说明**: {c['code_note']}"]
        if c["patch_diff"]:
            body = c["patch_diff"].rstrip()
            fence = config.md_fence(body)
            lines += ["", "#### 补丁 Diff", "", f"{fence}diff", body, fence]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_casebook_md(cases: list[dict], st: dict, path: Path | None = None) -> Path:
    dest = path or config.casebook_md()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(render_casebook_md(cases, st), encoding="utf-8")
    return dest
