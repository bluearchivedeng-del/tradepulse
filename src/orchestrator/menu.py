"""Skill 菜单构造器与实时上下文观测（只读 DB / SKILL.md / 近期故障史）。"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
import sqlite3
import sys

from .. import config
from ..registry import COLLECTORS, SKILL_FILE, TABLE_PARTITIONS
from ..skills import parse_skill_file
from ..tools import failure_store, freshness as fw, query_db
from .schema import SkillMenuItem


def read_skill_description(skill_dir: str, *, tp_root: Path | None = None) -> str:
    """读取 runtime/skills/<skill_dir>/SKILL.md frontmatter 中的 description；缺失优雅降级空串。"""
    root = tp_root or config.TP_ROOT
    entry = parse_skill_file(root / "skills" / skill_dir / "SKILL.md")
    return entry.description if entry else ""


def load_release_dates(key: str, *, tp_root: Path | None = None) -> list[str]:
    """只读读取 runtime/config.json 中的官方报告发布日历（供节律判断与护栏；键如 wasde_release_dates / steo_release_dates）。"""
    root = tp_root or config.TP_ROOT
    cfg_path = root / "config.json"
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    dates = data.get(key) if isinstance(data, dict) else None
    if not isinstance(dates, list):
        return []
    return [str(d).strip() for d in dates if isinstance(d, str) and len(d.strip()) >= 10]


def load_wasde_release_dates(*, tp_root: Path | None = None) -> list[str]:
    """只读读取 runtime/config.json 中的 WASDE 发布日历（供 USDA 节律判断与护栏）。"""
    return load_release_dates("wasde_release_dates", tp_root=tp_root)


def load_steo_release_dates(*, tp_root: Path | None = None) -> list[str]:
    """只读读取 runtime/config.json 中的 STEO 发布日历（供 EIA 节律判断与护栏；与 WASDE 同源加载）。"""
    return load_release_dates("steo_release_dates", tp_root=tp_root)


def collect_pending_extracts(*, db_path: Path | None = None, tp_root: Path | None = None) -> dict[str, int]:
    """只读统计待提取/待标注条数。

    公告源：text_archive 尚无审计记录，或 needs_review 且尚未在当前提示词/规约指纹下重提
    （与 /extract/prepare 同口径；指纹未变的待复核条目留给人工/强模型复核，不再触发每日空跑）；
    台股：tw_revenue_monthly 近窗未标新备注。
    """
    path = db_path or config.live_db()
    if not path.exists():
        return {}
    try:
        conn = query_db.ro_connect(path)
    except sqlite3.Error:
        return {}
    out: dict[str, int] = {}
    try:
        tables = query_db.existing_tables(conn)
        if "text_archive" in tables:
            if "llm_extract_log" not in tables:
                for src, cnt in conn.execute("SELECT source, COUNT(*) FROM text_archive GROUP BY source"):
                    if cnt:
                        out[str(src)] = out.get(str(src), 0) + int(cnt)
            else:
                ext_specs, cur_fp = _load_extract_specs(tp_root=tp_root)
                has_fp = "spec_fp" in {r[1] for r in conn.execute("PRAGMA table_info(llm_extract_log)")}
                log = {
                    (str(s), str(k)): (v, fp if has_fp else None)
                    for s, k, v, fp in conn.execute(
                        "SELECT source, item_key, verdict, " + ("spec_fp" if has_fp else "NULL") +
                        " FROM llm_extract_log")
                }

                def _is_pending(src: str, key: str) -> bool:
                    rec = log.get((src, key))
                    return rec is None or (
                        rec[0] == "needs_review"
                        and (cur_fp is None or (src in cur_fp and rec[1] != cur_fp[src])))

                known: set[str] = set()
                if ext_specs is not None:
                    # 已注册规约的源：以规约 list_keys（提取条目的单一事实源）为准，与 /extract/prepare 完全同口径——
                    # 留档键与审计键可以不同（如月报留档 2026-12，审计 2026-12|2026 与 2026-12|2027 两个年份条目）
                    for src, spec in ext_specs.SPECS.items():
                        known.add(src)
                        n = sum(1 for key in spec.list_keys(conn) if _is_pending(src, str(key)))
                        if n:
                            out[src] = out.get(src, 0) + n
                # 未注册规约的留档源（或规约装载失败）：沿用按留档行口径
                for src, key in conn.execute("SELECT source, item_key FROM text_archive"):
                    src, key = str(src), str(key)
                    if src not in known and _is_pending(src, key):
                        out[src] = out.get(src, 0) + 1

        if "tw_revenue_monthly" in tables:
            helper = config.load_twse_labels_module(tp_root)
            if helper is not None:
                win = config.load_twse_label_window(tp_root, helper)
                tw_cnt = helper.count_unlabeled(conn, window_months=win)
                if tw_cnt > 0:
                    out[helper.SOURCE_NAME] = int(tw_cnt)
        return out
    except sqlite3.Error:
        return out
    finally:
        conn.close()


def collect_recent_failures(*, today: _dt.date | None = None, days: int = 3) -> set[str]:
    """读取近 N 日尚未恢复的运行失败模块集合（单一事实源：recent_failures.json）。"""
    try:
        return failure_store.recent_failed_modules(today=today, days=days)
    except Exception:  # noqa: BLE001
        return set()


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
                freshness_map = fw.collect(db_path=live_path)
            except Exception:  # noqa: BLE001
                freshness_map = {}
        else:
            freshness_map = {}
    if pending_extracts is None:
        pending_extracts = collect_pending_extracts(db_path=db_path, tp_root=tp_root)
    if recent_failures is None:
        recent_failures = collect_recent_failures(today=ref_day)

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


# ==================== 公告源规约指纹 ====================

def _load_extract_specs(*, tp_root: Path | None = None):
    """只读加载 tp-extract 规约并计算各公告源当前提示词/规约指纹 → (specs 模块, {源: 指纹})。

    加载失败返回 (None, None)，此时待提统计退回按留档行口径，绝不阻塞菜单构造。
    """
    try:
        root = Path(tp_root) if tp_root is not None else config.TP_ROOT
        saved = sys.path[:]
        sys.path[:0] = [str(root), str(root / "skills" / "tp-extract")]
        try:
            import engine as ext_engine  # noqa: PLC0415
            import specs as ext_specs  # noqa: PLC0415
        finally:
            sys.path[:] = saved
        return ext_specs, {src: ext_engine.spec_fingerprint(spec) for src, spec in ext_specs.SPECS.items()}
    except Exception:  # noqa: BLE001
        return None, None


def _current_spec_fingerprints(*, tp_root: Path | None = None) -> dict[str, str] | None:
    """只读加载 tp-extract 规约并计算各公告源当前提示词/规约指纹（engine.spec_fingerprint），供 collect_pending_extracts 使用。"""
    return _load_extract_specs(tp_root=tp_root)[1]
