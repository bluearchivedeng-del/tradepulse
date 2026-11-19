#!/usr/bin/env python3
"""单跑一个采集器(断源复现 / 修复验证;不动其他源)。

用法(项目根目录):
  python3 skills/tp-collect/scripts/run_one.py --list                    # 列可跑模块
  python3 skills/tp-collect/scripts/run_one.py ukrbonds --proxy          # 单跑 run_mi()(须代理)
  python3 skills/tp-collect/scripts/run_one.py newswatch --proxy         # 套本机代理
  python3 skills/tp-collect/scripts/run_one.py exportsales --daily       # run_daily() 入口
  python3 skills/tp-collect/scripts/run_one.py portwatch --backfill

采集器实体在 skills/src-*/collector.py(2026-11-07 代码随技能存放),
经 tp/ 装载器以 tp.<name> 访问——本脚本即装载路径的日常演练。
幂等(INSERT OR REPLACE),落生产库重跑安全;跑完自动回显全部表新鲜度。
"""
import argparse
import inspect
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import tp  # noqa: E402  装载器(懒加载,import 不触网)

COMMON = {"db", "indicators", "charts", "report"}  # kernel/tp-console 公共件,非采集器
PROXY = "http://127.0.0.1:7897"
# 模块名 → 实际入口名(默认 run)。ukrbonds 现役独腿=run_mi:2026-11-11 EAVEX
# 大扫除删除 run() 后若不补此映射,单跑入口即断链(当日体检发现并修复)。
ENTRY = {"ukrbonds": "run_mi"}


def candidates():
    out = []
    for name in tp._SOURCES:
        if name in COMMON:
            continue
        mod = getattr(tp, name)
        entry = ENTRY.get(name, "run")
        if hasattr(mod, entry) or hasattr(mod, "run_daily"):
            out.append(name)
    return sorted(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("module", nargs="?", help="采集器装载名(见 --list;实体在 skills/src-*/)")
    ap.add_argument("--list", action="store_true", help="列出可跑模块")
    ap.add_argument("--proxy", action="store_true",
                    help=f"套 https_proxy={PROXY}(newswatch/market/ukrbonds 需要)")
    ap.add_argument("--daily", action="store_true", help="调 run_daily() 而非 run()(exportsales)")
    ap.add_argument("--backfill", action="store_true", help="传 backfill=True(仅接受该参数的模块)")
    args = ap.parse_args()

    mods = candidates()
    if args.list or not args.module:
        print("可跑模块:", " ".join(mods))
        if not args.module:
            print("需代理:newswatch market ukrbonds;日度入口:--daily")
        return
    if args.module not in mods:
        sys.exit(f"未知采集器 {args.module}(可跑: {' '.join(mods)})")

    if args.proxy:
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            os.environ[k] = PROXY
        print(f"[run_one] 代理已套 {PROXY}")

    cfg = json.load(open(ROOT / "config.json", encoding="utf-8"))
    conn = tp.db.connect()
    mod = getattr(tp, args.module)
    entry = "run_daily" if args.daily else ENTRY.get(args.module, "run")
    fn = getattr(mod, entry)
    try:
        kwargs = {}
        if args.backfill and "backfill" in inspect.signature(fn).parameters:
            kwargs["backfill"] = True
        fn(conn, cfg, **kwargs)
    finally:
        print("\n[run_one] 各表新鲜度:")
        for t, info in tp.db.table_freshness(conn).items():
            print(f"  {t:<22} 最新 {info['latest']}  共 {info['rows']} 行")
        conn.close()


if __name__ == "__main__":
    main()
