#!/usr/bin/env python3
"""安全清库工具(tp-retire 技能配套)。

固化 2026-11-06 psd_annual 误删判例的全部防护:
  清前快照 → 保留集取值域对眼 → 行数断言 → 单事务执行 → VACUUM → 完整性校验。

用法(项目根):
  python3 skills/tp-retire/scripts/purge.py spec.json [--dry-run] [--db PATH]

spec.json 格式:
  {
    "drop_tables": ["cot_weekly", "fx_daily"],          // 整表 DROP(须已摘出 db.py SCHEMA)
    "deletes": [                                        // 活表内按保留条件清停采序列
      {
        "table": "grain_daily",
        "keep_where": "series_id = 'FRO'",              // 必填:保留条件(删除 = NOT 该条件)
        "domain_column": "series_id",                    // 强烈建议:dry-run 打印该列 DISTINCT 取值域
        "min_keep": 1000                                 // 可选:保留行数下限断言
      }
    ]
  }

防护规则:
  - drop 的表若仍在 skills/kernel/db.py SCHEMA(现役)→ 拒绝执行(先走 B 级停采摘 SCHEMA);
  - 每个 delete 必须有 keep_where;执行前打印保留列 DISTINCT 取值域供人工对眼;
  - 保留后行数 = 0 → 拒绝执行(psd_annual 判例);min_keep 不足 → 拒绝;
  - 执行前自动快照 data/backup/db-purge-<时间戳>.gz(:memory: 与 dry-run 除外);
  - 全部 DROP/DELETE 在单事务内,任一断言失败即整体不落库。
"""
import argparse
import gzip
import json
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))


def live_tables():
    """kernel(db.SCHEMA)声明的现役表(新建库会建的)——经 tp 装载器取,免疫文件迁移。"""
    from tp import db
    return set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-zA-Z_]+)", db.SCHEMA))


def snapshot(db_path):
    bak = ROOT / "data" / "backup"
    bak.mkdir(parents=True, exist_ok=True)
    dst = bak / f"db-purge-{time.strftime('%Y%m%d-%H%M%S')}.gz"
    tmp = bak / "db-purge-tmp"
    s = sqlite3.connect(db_path)
    d = sqlite3.connect(tmp)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    with open(tmp, "rb") as fi, gzip.open(dst, "wb") as fo:
        shutil.copyfileobj(fi, fo)
    tmp.unlink()
    return dst


def main():
    ap = argparse.ArgumentParser(description="安全清库(判例防护内置)",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec", help="清库说明 JSON(格式见脚本头部)")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划/行数/取值域,不执行")
    ap.add_argument("--db", default=str(ROOT / "data" / "trade_pulse.db"),
                    help="库路径(测试用 :memory: 须配内存建库,一般不需要)")
    args = ap.parse_args()

    spec = json.load(open(args.spec, encoding="utf-8"))
    drops = spec.get("drop_tables", [])
    deletes = spec.get("deletes", [])
    if not drops and not deletes:
        sys.exit("spec 为空")

    live = live_tables()
    for t in drops:
        if t in live:
            sys.exit(f"拒绝:{t} 仍是 db.py SCHEMA 现役表——先走 B 级停采摘 SCHEMA(tp-retire 技能第 1 步)")

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()

    def count(sql, params=()):
        return cur.execute(sql, params).fetchone()[0]

    # ---- 计划与取值域对眼(判例:保留集必须镜像 DB 取值域,config 字段≠库列值) ----
    print("== 清库计划 ==")
    for t in drops:
        print(f"  DROP  {t:<22} {count(f'SELECT COUNT(*) FROM {t}'):>9,} 行")
    plans = []
    for d in deletes:
        t, keep = d["table"], d["keep_where"]
        total = count(f"SELECT COUNT(*) FROM {t}")
        keep_n = count(f"SELECT COUNT(*) FROM {t} WHERE {keep}")
        del_n = total - keep_n
        print(f"  DELETE {t:<22} 共 {total:,} 保留 {keep_n:,} 删 {del_n:,}  (keep_where: {keep})")
        col = d.get("domain_column")
        if col:
            vals = [r[0] for r in cur.execute(f"SELECT DISTINCT {col} FROM {t} ORDER BY 1")]
            show = vals if len(vals) <= 30 else vals[:30] + ["…"]
            print(f"    取值域对眼({col}): {show}")
        if keep_n == 0:
            sys.exit(f"拒绝:{t} 按该 keep_where 保留 0 行(2026-11-06 psd_annual 全表误删判例)——核对取值域")
        mk = d.get("min_keep")
        if mk is not None and keep_n < mk:
            sys.exit(f"拒绝:{t} 保留 {keep_n:,} < min_keep {mk:,}")
        plans.append((t, keep, keep_n))

    if args.dry_run:
        print("== dry-run 到此为止,未写库 ==")
        conn.close()
        return

    # ---- 清前快照(仅生产库;测试/临时库跳过,防污染 data/backup/) ----
    is_prod = Path(args.db).resolve() == (ROOT / "data" / "trade_pulse.db").resolve()
    if is_prod:
        dst = snapshot(args.db)
        print(f"== 清前快照 {dst.name}({dst.stat().st_size // 1024} KB)==")
    else:
        print("== 非生产库,跳过快照 ==")

    # ---- 单事务执行 ----
    for t in drops:
        cur.execute(f"DROP TABLE {t}")
    for t, keep, _ in plans:
        cur.execute(f"DELETE FROM {t} WHERE NOT ({keep})")
    conn.commit()
    for t, keep, expect in plans:
        n = count(f"SELECT COUNT(*) FROM {t}")
        assert n == expect, f"{t} 断言失败:期望保留 {expect:,} 实际 {n:,}"
        print(f"  [done] {t:<20} 保留 {n:,} 行 ✓")

    print("[integrity_check]", cur.execute("PRAGMA integrity_check").fetchone()[0])
    conn.close()
    if args.db != ":memory:":
        conn = sqlite3.connect(args.db)
        conn.execute("VACUUM")
        conn.close()
        print(f"[VACUUM] 库体积 {Path(args.db).stat().st_size // 2**20} MB")
    print("清库完成。(生产库被清后请尽快 commit 固化,并重生成控制台跑 accept.sh 验收)")


if __name__ == "__main__":
    main()
