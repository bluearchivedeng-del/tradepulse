"""读取 trade-pulse 运维知识(上下文工程落点:按需取最小片段,不整库塞入)。

现役模块/停采档案/采集器路径自 registry 派生(单一事实源)——本仓库独立
可运行,判例回放零依赖挂载;速查行/docstring 读挂载文件,缺失时优雅降级
为空串(live 诊断前先 `make check` 自检挂载):

  collectors_row(module)  速查表一行(源/端点/落表/特殊注意)——classify 必备
  docstring(module)       采集器模块 docstring(端点结构/解析坑/判例)——分级与提案依据
  skill_md(module)        该源技能 SKILL.md 全文(业务规则/判例)——code_edit 专用
                           (§5 2026-11-18 修订:修复阶段开放取用;诊断侧全剧本仍待 HITL 门)
"""
import ast
import json
from pathlib import Path
import re
import sys

from .. import config
from ..registry import COLLECTORS, ENTRIES, RETIRED, SKILL_FILE


def _tp():
    """trade-pulse 装载器(live 路径专用:freshness 读 kernel.table_freshness)。

    回放/离线路径不再触碰:模块清单与路径已收口进 registry。"""
    tp_root_str = str(config.TP_ROOT)
    if tp_root_str not in sys.path:
        sys.path.insert(0, tp_root_str)
    import tp
    return tp


def known_modules() -> list[str]:
    """现役采集器模块(registry 派生;原从挂载 import tp 读 _SOURCES,已收口)。"""
    return sorted(c.module for c in COLLECTORS)


def retired_modules() -> list[str]:
    """停采档案(registry.RETIRED 快照)——ingest 用于识别 daily.log 历史误报。

    档案解析器保留为 _retired_from_runbook(),仅供挂载在场时的 sync 单测使用。"""
    return sorted(RETIRED)


def collector_path(module: str) -> Path:
    return config.TP_ROOT / "skills" / SKILL_FILE.get(module, f"src-{module}/collector.py")


def _fold_large_static_literals(raw: str, min_span: int = 22) -> list[str]:
    """将顶层超长静态词表(dict/list/tuple/set 跨越 >min_span 行,如 HS_CN/GOODS_CN)
    的中间行折叠,保留精确原始行号与首尾样例,避免大采集器的 run() 与抓取函数被截断。"""
    lines = raw.splitlines()
    try:
        tree = ast.parse(raw)
    except SyntaxError:
        return [f"{i}: {line}" for i, line in enumerate(lines, 1)]

    fold_ranges: list[tuple[int, int]] = []
    for node in tree.body:
        val = None
        if isinstance(node, ast.Assign):
            val = node.value
        elif isinstance(node, ast.AnnAssign):
            val = node.value
        if isinstance(val, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
            s = getattr(node, "lineno", 0)
            e = getattr(node, "end_lineno", 0) or 0
            if s and e and (e - s + 1) > min_span:
                fold_ranges.append((s, e))

    if not fold_ranges:
        return [f"{i}: {line}" for i, line in enumerate(lines, 1)]

    fold_ranges.sort()
    out: list[str] = []
    idx = 0
    total = len(lines)
    for s, e in fold_ranges:
        while idx < s - 1 and idx < total:
            out.append(f"{idx + 1}: {lines[idx]}")
            idx += 1
        head_end = min(s + 2, e)
        tail_start = max(head_end + 1, e - 1)
        for ln in range(s, head_end + 1):
            out.append(f"{ln}: {lines[ln - 1]}")
        if tail_start > head_end + 1:
            skipped = tail_start - head_end - 1
            out.append(
                f"    # ... (已折叠静态常量词表 {skipped} 行,原始行 {head_end + 1}-{tail_start - 1})"
            )
        for ln in range(tail_start, e + 1):
            out.append(f"{ln}: {lines[ln - 1]}")
        idx = e
    while idx < total:
        out.append(f"{idx + 1}: {lines[idx]}")
        idx += 1
    return out


def _entry_line_span(raw: str, entry_names: tuple[str, ...]) -> tuple[int, int] | None:
    """用 AST 定位采集器入口函数(如 def run / def run_mi)的起止行号(1-based)。"""
    try:
        tree = ast.parse(raw)
    except SyntaxError:
        return None
    for name in entry_names:
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == name:
                s = getattr(node, "lineno", 0)
                e = getattr(node, "end_lineno", 0) or s
                if s and e >= s:
                    return (s, e)
    return None


def _render_folded_excerpt(raw: str, folded_lines: list[str], entry_names: tuple[str, ...],
                           max_chars: int) -> str:
    """折叠后仍超限时按「头部常量 + 入口函数(def run) + 尾部函数」三段摘录，确保入口函数不被裁掉。"""
    joined = "\n".join(folded_lines)
    if len(joined) <= max_chars:
        return joined

    span = _entry_line_span(raw, entry_names)
    if span:
        s_line, e_line = span
        # 在 folded_lines 中找到对应起止行位置
        entry_start_idx = next(
            (idx for idx, ln in enumerate(folded_lines) if ln.startswith(f"{s_line}: ")),
            None,
        )
        entry_end_idx = next(
            (idx for idx, ln in enumerate(folded_lines) if ln.startswith(f"{e_line}: ")),
            None,
        )
        if entry_start_idx is not None and entry_end_idx is not None and entry_end_idx >= entry_start_idx:
            entry_text = "\n".join(folded_lines[entry_start_idx:entry_end_idx + 1])
            entry_cap = int(max_chars * 0.45)
            if len(entry_text) > entry_cap:
                entry_text = entry_text[:entry_cap].rstrip() + "\n... (入口函数尾部已截断)"
            rem = max(2000, max_chars - len(entry_text) - 180)
            head_cap = int(rem * 0.55)
            tail_cap = rem - head_cap
            before = "\n".join(folded_lines[:entry_start_idx])
            after = "\n".join(folded_lines[entry_end_idx + 1:])
            parts: list[str] = []
            if len(before) <= head_cap:
                if before:
                    parts.append(before)
            else:
                parts.append(
                    before[:head_cap].rstrip()
                    + f"\n... (省略 {len(before) - head_cap} 字符,直达入口函数行 {s_line}) ..."
                )
            parts.append(entry_text)
            if after:
                if len(after) <= tail_cap:
                    parts.append(after)
                else:
                    parts.append(
                        f"... (省略 {len(after) - tail_cap} 字符,保留尾部辅助函数) ...\n"
                        + after[-tail_cap:].lstrip()
                    )
            return "\n".join(parts)

    head_len = int(max_chars * 0.45)
    tail_len = max(1000, max_chars - head_len - 80)
    omitted = len(joined) - head_len - tail_len
    return (
        joined[:head_len].rstrip()
        + f"\n... (中间省略 {omitted} 字符,已保留头部常量与尾部函数) ...\n"
        + joined[-tail_len:].lstrip()
    )


def collector_source(module: str, max_chars: int = 24000) -> str:
    """按需读取目标采集器带行号源码(供 propose/investigate 在 A/B/C 级故障中精准定位常量与函数)。

    仅允许读取在册模块对应的 SKILL_FILE，挂载缺失或文件不存在时优雅降级为空串。
    文件超长时先折叠顶层大词表(保留原始行号)，仍超限则按头部+入口函数+尾部摘录。"""
    if module not in SKILL_FILE:
        return ""
    try:
        raw = collector_path(module).read_text(encoding="utf-8")
    except OSError:
        return ""
    numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(raw.splitlines(), 1))
    if len(numbered) <= max_chars:
        return numbered
    folded_lines = _fold_large_static_literals(raw)
    entry_names = ENTRIES.get(module, ("run",))
    return _render_folded_excerpt(raw, folded_lines, entry_names, max_chars)


def read_config_section(section: str = "", max_chars: int = 3500) -> dict:
    """只读读取 patient/config.json 的指定顶层配置节(物理隔离 .env 与任意路径)。

    section 为空或 'keys' 时返回可用顶层键清单；传入合法键名时返回该节脱敏后的 JSON 摘要。"""
    cfg_path = config.TP_ROOT / "config.json"
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"ok": False, "error": f"config.json 不可读: {type(e).__name__}: {e}"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "config.json 顶层非对象"}

    keys = sorted(data.keys())
    sec = (section or "").strip()
    if not sec or sec == "keys":
        return {"ok": True, "keys": keys}
    if sec not in data:
        return {"ok": False, "error": f"未知配置节: {sec!r}", "available": keys}

    val = data[sec]
    rendered = config.redact_secrets(json.dumps(val, ensure_ascii=False, indent=1))
    truncated = len(rendered) > max_chars
    if truncated:
        rendered = rendered[:max_chars].rstrip() + "\n... (已截断)"
    out: dict = {"ok": True, "section": sec, "content": rendered, "truncated": truncated}
    if isinstance(val, list):
        out["count"] = len(val)
    elif isinstance(val, dict):
        out["subkeys"] = sorted(val.keys())
    return out


def docstring(module: str, max_chars: int = 2500) -> str:
    try:
        src = collector_path(module).read_text(encoding="utf-8")
    except OSError:   # 挂载缺失/文件不存在:优雅降级,不影响独立回放
        return ""
    try:
        doc = ast.get_docstring(ast.parse(src)) or ""
    except SyntaxError:
        m = re.search(r'"""(.*?)"""', src, re.S)
        doc = m.group(1) if m else ""
    return doc[:max_chars].strip()


def collectors_row(module: str) -> str:
    """速查表(15 行现役采集器)中该模块的一行,格式 `src-xxx(装载名) | ...`。"""
    try:
        text = config.collectors_md().read_text(encoding="utf-8")
    except OSError:   # 挂载缺失:优雅降级
        return ""
    for line in text.splitlines():
        if f"({module})" in line or f"({module}|" in line:
            return line.strip()
    return ""


def skill_md(module: str, max_chars: int = 6000) -> str:
    """该源技能的 SKILL.md 全文(code_edit 阶段作 business_rules 喂入)。

    文件夹取 SKILL_FILE 的父目录(src-fgis 这类不规则名同样成立);
    模块不在册/挂载缺失/文件不存在时优雅降级为空串,不影响独立回放。
    各源 SKILL.md 实测 1.7-3KB,6000 字上限留增长余量。
    """
    rel = SKILL_FILE.get(module)
    if not rel:
        return ""
    p = config.TP_ROOT / "skills" / Path(rel).parent / "SKILL.md"
    try:
        return p.read_text(encoding="utf-8")[:max_chars].strip()
    except OSError:
        return ""


def _retired_from_runbook() -> list[str]:
    """解析挂载 collectors.md 的停采档案(仅 sync 单测用;正文走 registry.RETIRED)。

    档案首段按『·』分隔,每节取起始拉丁词;context 特判(仅 ONI 腿停,
    模块现役=fgis)。"""
    txt = config.collectors_md().read_text(encoding="utf-8")
    if "## 停采档案" not in txt:
        return []
    seg = txt.split("## 停采档案", 1)[1]
    seg = seg.split("\n", 1)[1].lstrip()      # 跳过标题行残段(含括注)
    seg = seg.split("\n\n", 1)[0]             # 首段=模块清单(例外/复活段在后)
    mods = set()
    for tok in seg.split("·"):
        m = re.match(r"\s*([a-z_]+)", tok.strip())
        if m:
            mods.add(m.group(1))
    mods.discard("context")
    return sorted(mods)
