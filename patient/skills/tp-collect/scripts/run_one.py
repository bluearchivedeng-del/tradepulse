#!/usr/bin/env python3
"""单源采集器执行脚本，运行结束后回显各表新鲜度。"""
import argparse
import inspect
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import tp  # noqa: E402

COMMON = {"db", "indicators", "charts", "report"}
PROXY = (os.environ.get("TPA_DAILY_PROXY") or os.environ.get("HTTPS_PROXY") or "").strip()
ENTRY = {"ukrbonds": "run_mi"}


def _redact_proxy(url):
    try:
        p = urlsplit(url)
        host = f"{p.hostname or ''}:{p.port}" if p.port else (p.hostname or "")
        netloc = f"[REDACTED]@{host}" if (p.username or p.password) else p.netloc
        return urlunsplit((p.scheme, netloc, p.path, p.query, p.fragment))
    except ValueError:
        return "[REDACTED]"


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
    ap.add_argument("module", nargs="?", help="采集器装载名（见 --list）")
    ap.add_argument("--list", action="store_true", help="列出可用采集器")
    ap.add_argument("--proxy", action="store_true",
                    help="启用代理环境变量（受限网络下 newswatch / ukrbonds 可选）")
    ap.add_argument("--daily", action="store_true", help="调用 run_daily() 入口（exportsales）")
    ap.add_argument("--backfill", action="store_true", help="传入 backfill=True（支持该参数的采集器）")
    args = ap.parse_args()

    mods = candidates()
    if args.list or not args.module:
        print("可跑模块:", " ".join(mods))
        if not args.module:
            print("可选代理: newswatch ukrbonds; 日度入口: --daily")
        return
    if args.module not in mods:
        sys.exit(f"未知采集器 {args.module}(可跑: {' '.join(mods)})")

    if args.proxy:
        if not PROXY:
            sys.exit("[run_one] 未配置代理地址：请设置环境变量 TPA_DAILY_PROXY 或 HTTPS_PROXY")
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            os.environ[k] = PROXY
        print(f"[run_one] 代理已设置 {_redact_proxy(PROXY)}")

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
