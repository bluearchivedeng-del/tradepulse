"""重叠窗对拍闸(四闸之二)：校验补丁采集器确实回写了重叠窗且历史读数与生产库一致。

原理:
  1. 执行验证前，先调用 trim_overlap_window() 从快照库副本中挖掉少量近期重叠窗行
     （保留最新一天以维持增量 MAX(date) 锚点不变），记录被挖掉的主键集合 probe_keys；
  2. 打补丁后的采集器在快照库上运行并写回重叠窗；
  3. overlap_check() 比对生产库与验证快照库：
     - 既有历史同键行全量比对（可比行 <3 或不一致率 >20% 均不过，数值容差 1e-9）；
     - 若传入 probe_keys（真实验证路径），要求被挖掉的重叠窗探针行至少回写 >=3 行
       且回写率 >=50%，彻底封堵“直接 return / 静默吞错”的空操作补丁绕过。
"""
import math
import sqlite3
from pathlib import Path

from ..registry import CADENCE, TABLE_PARTITIONS
from ..tools.query_db import ro_connect

# 仅追加的历史快照表不可挖除历史行；usda 改以每日全量覆写的 psd_annual 承担回写探针
_SKIP_TRIM_TABLES: frozenset[str] = frozenset({"psd_vintage"})
_DATE_COLS: tuple[str, ...] = ("date", "period", "month", "week_end", "published", "snapshot_date")

# 多模块共用表或仅采集控制台消费子集时的行级隔离条件（防止对拍/探针误伤历史遗留行）
_TABLE_FILTERS: dict[tuple[str, str], str] = {
    ("taiwan", "partner_monthly"): "country = 'TW'",
    ("vietnam", "partner_monthly"): "country = 'VN'",
    ("vnfast", "partner_monthly"): "country = 'VN'",
    ("koreamotie", "korea_motie"): "kind = 'item'",
    ("koreakcs", "korea_kcs_item"): "lvl = 3",
    ("taiwanitem", "tw_item_partner"): "partner IN ('CHN', 'USA')",
    ("vietnam", "vn_item_monthly"): "dest IN ('WORLD', 'China, PR', 'United States')",
}

# 单月单行低频表探针上限（避免验证期一次性回拉十个月慢源）
_TABLE_MAX_TRIM: dict[str, int] = {
    "partner_monthly": 3,
    "vn_fast_monthly": 3,
}


def _module_tables(module: str) -> list[str]:
    tables = {t for t, (m, _) in CADENCE.items() if m == module}
    for tbl, parts in TABLE_PARTITIONS.items():
        if any(m == module for _, m, _ in parts):
            tables.add(tbl)
    return sorted(tables)


def _pk_cols(conn: sqlite3.Connection, table: str) -> list[str]:
    """PRAGMA table_info 第 6 列 pk>0 标记主键列(其值为序号,按序取列名)。"""
    pks = [(r[5], r[1]) for r in conn.execute(f'PRAGMA table_info("{table}")') if r[5] > 0]
    return [name for _, name in sorted(pks)]


def _values_equal(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
    return a == b


def _rows_by_pk(conn: sqlite3.Connection, table: str, pks: list[str],
                where_filter: str = "") -> dict:
    cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
    q = f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{table}"'
    if where_filter:
        q += f" WHERE {where_filter}"
    out: dict = {}
    for row in conn.execute(q):
        rec = dict(zip(cols, row))
        out[tuple(rec[c] for c in pks)] = rec
    return out


def trim_overlap_window(module: str, snapshot_db, max_rows: int = 10) -> dict[str, list[tuple]]:
    """在执行验证采集前，从快照库目标表中挖除少量近期重叠窗行作为回写探针。

    刻意跳过排序最前（最新）的 1 行以保留 MAX(date) 增量锚点不被改变。
    返回 {table: [pk_tuple, ...]} 供 overlap_check 核验补丁是否真实回写。
    """
    tables = _module_tables(module)
    if module == "usda":
        tables = ["psd_annual"]
    probe_keys: dict[str, list[tuple]] = {}
    if not tables:
        return probe_keys
    conn = sqlite3.connect(str(Path(snapshot_db)))
    try:
        for t in tables:
            if t in _SKIP_TRIM_TABLES:
                continue
            try:
                info = conn.execute(f'PRAGMA table_info("{t}")').fetchall()
                if not info:
                    continue
                pks = [name for _, name in sorted((r[5], r[1]) for r in info if r[5] > 0)]
                if not pks:
                    continue
                col_names = {r[1] for r in info}
                where_filter = _TABLE_FILTERS.get((module, t), "")
                filter_sql = f" WHERE {where_filter}" if where_filter else ""
                total = conn.execute(f'SELECT COUNT(*) FROM "{t}"{filter_sql}').fetchone()[0]
                if total < 6:
                    continue
                order_col = next((c for c in _DATE_COLS if c in col_names), None)
                pk_select = ", ".join(f'"{c}"' for c in pks)
                order_sql = f'"{order_col}" DESC' if order_col else "rowid DESC"
                cap = min(max_rows, _TABLE_MAX_TRIM.get(t, max_rows))
                k = min(cap, max(3, total // 5))
                rows = conn.execute(
                    f'SELECT {pk_select} FROM "{t}"{filter_sql} ORDER BY {order_sql} LIMIT ? OFFSET 1',
                    (k,),
                ).fetchall()
                if len(rows) < 3:
                    continue
                where_sql = " AND ".join(f'"{c}" = ?' for c in pks)
                conn.executemany(f'DELETE FROM "{t}" WHERE {where_sql}', rows)
                probe_keys[t] = [tuple(r) for r in rows]
            except sqlite3.Error:
                continue
        conn.commit()
    finally:
        conn.close()
    return probe_keys


def overlap_check(
    module: str,
    snapshot_db,
    prod_db,
    *,
    probe_keys: dict[str, list[tuple]] | None = None,
) -> dict:
    """生产库 vs 验证快照库的同键值比对。返回 {ok, compared, mismatched,
    reason, tables:{表: 一行结论}}。任何读取异常按"该表 0 行可比"计,
    证据不足自然走向"不过"(降级人审)。"""
    tables = _module_tables(module)
    if probe_keys:
        tables = sorted(set(tables) | set(probe_keys))
    if not tables:
        return {"ok": False, "compared": 0, "mismatched": 0,
                "reason": f"模块 {module} 无在册表,无法对拍", "tables": {}}
    try:
        prod = ro_connect(prod_db)
        snap = ro_connect(snapshot_db)
    except sqlite3.Error as e:
        return {"ok": False, "compared": 0, "mismatched": 0,
                "reason": f"打开库失败: {e}", "tables": {}}
    detail: dict[str, str] = {}
    compared = mismatched = 0
    probe_expected = probe_restored = 0
    try:
        for t in tables:
            try:
                pks = _pk_cols(prod, t)
                if not pks:
                    detail[t] = "无主键,跳过"
                    continue
                where_filter = _TABLE_FILTERS.get((module, t), "")
                a = _rows_by_pk(prod, t, pks, where_filter)
                b = _rows_by_pk(snap, t, pks, where_filter)
                common = set(a) & set(b)
                bad = 0
                for k in common:
                    if any(not _values_equal(a[k][c], b[k][c]) for c in a[k]):
                        bad += 1
                msg = f"{len(common)} 行可比,{bad} 不一致"
                if probe_keys and t in probe_keys:
                    exp_set = set(probe_keys[t])
                    got = len(exp_set & set(b))
                    probe_expected += len(exp_set)
                    probe_restored += got
                    msg += f"(探针回写 {got}/{len(exp_set)})"
                detail[t] = msg
                compared += len(common)
                mismatched += bad
            except sqlite3.Error as e:
                detail[t] = f"读取失败: {e}"
    finally:
        prod.close()
        snap.close()
    if probe_expected >= 3 and (probe_restored < 3 or (probe_restored / probe_expected) < 0.5):
        return {
            "ok": False,
            "compared": compared,
            "mismatched": mismatched,
            "reason": (
                f"未回写足够重叠窗探针样本({probe_restored}/{probe_expected}),"
                "疑似空操作或静默失败补丁"
            ),
            "tables": detail,
        }
    if compared < 3:
        return {"ok": False, "compared": compared, "mismatched": mismatched,
                "reason": f"可比行仅 {compared}(<3),证据不足", "tables": detail}
    ratio = mismatched / compared
    ok = ratio <= 0.2
    return {"ok": ok, "compared": compared, "mismatched": mismatched,
            "reason": f"不一致率 {ratio:.1%}({mismatched}/{compared}),阈 20%",
            "tables": detail}
