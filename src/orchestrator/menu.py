"""Skill 菜单构造器与实时上下文观测（只读 DB / SKILL.md / 近期故障史）。"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
import re
import sqlite3

from .. import config
from ..registry import COLLECTORS, SKILL_FILE, TABLE_PARTITIONS
from ..tools import freshness as fw, incident_store, query_db, read_log
from .schema import SkillMenuItem

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
_DESC_LINE_RE = re.compile(r"(?m)^description\s*:\s*(.+)$")


def read_skill_description(skill_dir: str, *, tp_root: Path | None = None) -> str:
    """读取 patient/skills/<skill_dir>/SKILL.md frontmatter 中的 description；缺失优雅降级空串。"""
    root = tp_root or config.TP_ROOT
    path = root / "skills" / skill_dir / "SKILL.md"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    fm = _FRONTMATTER_RE.match(raw)
    if not fm:
        return ""
    m = _DESC_LINE_RE.search(fm.group(1))
    return m.group(1).strip().strip("\"'") if m else ""


def load_wasde_release_dates(*, tp_root: Path | None = None) -> list[str]:
    """只读读取 patient/config.json 中的 WASDE 发布日历（供 USDA 节律判断与护栏）。"""
    root = tp_root or config.TP_ROOT
    cfg_path = root / "config.json"
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    dates = data.get("wasde_release_dates") if isinstance(data, dict) else None
    if not isinstance(dates, list):
        return []
    return [str(d).strip() for d in dates if isinstance(d, str) and len(d.strip()) >= 10]


def collect_pending_extracts(*, db_path: Path | None = None) -> dict[str, int]:
    """只读统计 text_archive 中尚未提取或上次为 needs_review 的公告条数（按 source 分组）。"""
    path = db_path or config.live_db()
    if not path.exists():
        return {}
    try:
        conn = query_db.ro_connect(path)
    except sqlite3.Error:
        return {}
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "text_archive" not in tables:
            return {}
        if "llm_extract_log" not in tables:
            rows = conn.execute(
                "SELECT source, COUNT(*) FROM text_archive GROUP BY source"
            ).fetchall()
            return {str(src): int(cnt) for src, cnt in rows if cnt}
        rows = conn.execute(
            "SELECT a.source, COUNT(*) "
            "FROM text_archive a "
            "LEFT JOIN llm_extract_log l "
            "  ON l.source = a.source AND l.item_key = a.item_key "
            "WHERE l.item_key IS NULL OR l.verdict = 'needs_review' "
            "GROUP BY a.source"
        ).fetchall()
        return {str(src): int(cnt) for src, cnt in rows if cnt}
    except sqlite3.Error:
        return {}
    finally:
        conn.close()


def collect_recent_failures(*, days: int = 2) -> set[str]:
    """聚合近 N 日存在未恢复故障（incidents.db needs_human/error 与今日日志报错）的模块集合。"""
    mods: set[str] = set()
    try:
        for hit in read_log.scan(limit=20, today_only=True):
            if m := hit.get("module"):
                mods.add(str(m))
    except Exception:  # noqa: BLE001
        pass
    try:
        for row in incident_store.recent(limit=40, days=days):
            if row.get("verdict") in ("needs_human", "error") and row.get("module"):
                mods.add(str(row["module"]))
    except Exception:  # noqa: BLE001
        pass
    return mods


def _tables_for_module(module: str, base_tables: dict[str, int],
                       freshness_map: dict[str, str]) -> list[tuple[str, int]]:
    """解析模块关联的观测表及分片表（如 taiwan -> partner_monthly:TW，vietnam -> vn_item_monthly + partner_monthly:VN）。"""
    out: list[tuple[str, int]] = []
    seen: set[str] = set()
    for tbl, max_age in base_tables.items():
        parts = TABLE_PARTITIONS.get(tbl)
        matched_parts = [
            (pk, ma) for pk, pm, ma in (parts or ())
            if pm == module and pk in freshness_map
        ]
        if matched_parts:
            for pk, ma in matched_parts:
                if pk not in seen:
                    out.append((pk, ma))
                    seen.add(pk)
        elif tbl not in seen:
            out.append((tbl, max_age))
            seen.add(tbl)
    for parts in TABLE_PARTITIONS.values():
        for pk, pm, ma in parts:
            if pm == module and pk in freshness_map and pk not in seen:
                out.append((pk, ma))
                seen.add(pk)
    return out


def build_skill_menu(
    *,
    today: _dt.date | None = None,
    freshness_map: dict[str, str] | None = None,
    pending_extracts: dict[str, int] | None = None,
    recent_failures: set[str] | None = None,
    tp_root: Path | None = None,
    db_path: Path | None = None,
) -> list[SkillMenuItem]:
    """构造结构化 Skill 菜单（每个现役采集器一条，含节律说明、实时新鲜度、待提数与近期故障标记）。"""
    ref_day = today or _dt.date.today()
    if freshness_map is None:
        live_path = db_path or config.live_db()
        if live_path.exists():
            try:
                freshness_map = fw.collect()
            except Exception:  # noqa: BLE001
                freshness_map = {}
        else:
            freshness_map = {}
    if pending_extracts is None:
        pending_extracts = collect_pending_extracts(db_path=db_path)
    if recent_failures is None:
        recent_failures = collect_recent_failures()

    menu: list[SkillMenuItem] = []
    for col in COLLECTORS:
        rel = SKILL_FILE[col.module]
        skill_dir = rel.split("/", 1)[0]
        desc = read_skill_description(skill_dir, tp_root=tp_root) or col.release_hint

        tbl_specs = _tables_for_module(col.module, col.tables, freshness_map)
        latest_by_table: dict[str, str] = {}
        table_ages: dict[str, str] = {}
        scored: list[tuple[int, float, int, int]] = []  # (is_overdue, age/max_age, age, max_age)
        overdue = False

        for tbl, max_age in tbl_specs:
            latest = (freshness_map.get(tbl) or "").strip()
            latest_by_table[tbl] = latest or "(空)"
            if not latest:
                overdue = True
                table_ages[tbl] = f"(空) (-/{max_age}d)"
                continue
            parsed = fw._parse_date(latest)
            if parsed is not None:
                age = (ref_day - parsed).days
                is_over = 1 if age > max_age else 0
                if is_over:
                    overdue = True
                table_ages[tbl] = f"{latest} ({age}d/{max_age}d)"
                scored.append((is_over, age / max(max_age, 1), age, max_age))
            else:
                table_ages[tbl] = f"{latest} (-/{max_age}d)"

        if scored:
            # 取最紧迫那张表的配对 (age_days, max_age_days)，避免多表模块跨表混取导致如 100d/90d 却未超期的悖论
            _, _, age_days, max_age_days = max(scored)
        else:
            age_days = None
            max_age_days = min((ma for _, ma in tbl_specs), default=14)

        menu.append(
            SkillMenuItem(
                module=col.module,
                skill_dir=skill_dir,
                description=desc,
                host_group=col.host_group or col.module,
                cadence=col.cadence,
                release_hint=col.release_hint,
                tables=[t for t, _ in tbl_specs],
                latest_by_table=latest_by_table,
                table_ages=table_ages,
                age_days=age_days,
                max_age_days=max_age_days,
                overdue=overdue,
                failed_recently=col.module in recent_failures,
                pending_extract=int(pending_extracts.get(col.extract_source, 0)) if col.extract_source else 0,
                extract_source=col.extract_source,
            )
        )
    return menu


def format_menu_for_llm(menu: list[SkillMenuItem]) -> list[dict]:
    """将菜单裁剪为喂给规划 LLM 的紧凑结构（去冗余路径，突出时间/新鲜度/节律要素）。"""
    return [
        {
            "module": item["module"],
            "skill": item["skill_dir"],
            "cadence": item["cadence"],
            "host_group": item["host_group"],
            "release_hint": item["release_hint"],
            "latest": item.get("table_ages") or item["latest_by_table"],
            "age_days": item["age_days"],
            "max_age_days": item["max_age_days"],
            "overdue": item["overdue"],
            "failed_recently": item["failed_recently"],
            "pending_extract": item["pending_extract"],
            "extract_source": item["extract_source"],
            "description": item["description"],
        }
        for item in menu
    ]
