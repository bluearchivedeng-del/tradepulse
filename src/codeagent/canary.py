"""重叠窗对拍闸(2026-11-24 用户裁决全自动修复的四闸之二)。

原理:code agent 的验证跑在"生产库快照副本"上(run_one.run_collector 先
copy 生产库再让打补丁的采集器写回)——副本里**已存在键的新值**就是修复后
采集器对重叠日期的重新读数。正确的修复(端点/参数/分页/请求头)对历史
日期应与库内值一致;量纲/解析/串号类错误当日即在此爆表。刻意改值的正确
修复同样会被拦下(降级人审)——失败方向永远倒向多一道人眼。

判定:该模块在册表(CADENCE 反查)按主键全量对齐,数值列容差 1e-9;
可比行 <3 = 证据不足不过(疑罪从有);不一致率 >20% 不过(容忍上游
个别修订);其余通过。纯读比对,两库均以只读模式打开。
"""
import math
import sqlite3
from pathlib import Path

from ..registry import CADENCE


def _module_tables(module: str) -> list[str]:
    return sorted(t for t, (m, _) in CADENCE.items() if m == module)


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


def _rows_by_pk(conn: sqlite3.Connection, table: str, pks: list[str]) -> dict:
    cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
    q = f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{table}"'
    out: dict = {}
    for row in conn.execute(q):
        rec = dict(zip(cols, row))
        out[tuple(rec[c] for c in pks)] = rec
    return out


def overlap_check(module: str, snapshot_db, prod_db) -> dict:
    """生产库 vs 验证快照库的同键值比对。返回 {ok, compared, mismatched,
    reason, tables:{表: 一行结论}}。任何读取异常按"该表 0 行可比"计,
    证据不足自然走向"不过"(降级人审)。"""
    tables = _module_tables(module)
    if not tables:
        return {"ok": False, "compared": 0, "mismatched": 0,
                "reason": f"模块 {module} 无在册表,无法对拍", "tables": {}}
    try:
        prod = sqlite3.connect(f"file:{Path(prod_db)}?mode=ro", uri=True)
        snap = sqlite3.connect(f"file:{Path(snapshot_db)}?mode=ro", uri=True)
    except sqlite3.Error as e:
        return {"ok": False, "compared": 0, "mismatched": 0,
                "reason": f"打开库失败: {e}", "tables": {}}
    detail: dict[str, str] = {}
    compared = mismatched = 0
    try:
        for t in tables:
            try:
                pks = _pk_cols(prod, t)
                if not pks:
                    detail[t] = "无主键,跳过"
                    continue
                a = _rows_by_pk(prod, t, pks)
                b = _rows_by_pk(snap, t, pks)
                common = set(a) & set(b)
                bad = 0
                for k in common:
                    if any(not _values_equal(a[k][c], b[k][c]) for c in a[k]):
                        bad += 1
                detail[t] = f"{len(common)} 行可比,{bad} 不一致"
                compared += len(common)
                mismatched += bad
            except sqlite3.Error as e:
                detail[t] = f"读取失败: {e}"
    finally:
        prod.close()
        snap.close()
    if compared < 3:
        return {"ok": False, "compared": compared, "mismatched": mismatched,
                "reason": f"可比行仅 {compared}(<3),证据不足", "tables": detail}
    ratio = mismatched / compared
    ok = ratio <= 0.2
    return {"ok": ok, "compared": compared, "mismatched": mismatched,
            "reason": f"不一致率 {ratio:.1%}({mismatched}/{compared}),阈 20%",
            "tables": detail}
