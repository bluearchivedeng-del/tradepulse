#!/usr/bin/env python3
"""单源采集器执行脚本，运行结束后回显各表新鲜度。"""
import argparse
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import main as _main  # noqa: E402
import tp  # noqa: E402

PROXY = (os.environ.get("TPA_DAILY_PROXY") or os.environ.get("HTTPS_PROXY") or "").strip()
_PROXY_MODS = ("newswatch", "ukrbonds", "taiwan", "taiwanitem")


def _redact_proxy(url):
    try:
        p = urlsplit(url)
        host = f"{p.hostname or ''}:{p.port}" if p.port else (p.hostname or "")
        netloc = f"[REDACTED]@{host}" if (p.username or p.password) else p.netloc
        return urlunsplit((p.scheme, netloc, p.path, p.query, p.fragment))
    except ValueError:
        return "[REDACTED]"


def candidates():
    return sorted(tp._COLLECTORS)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("module", nargs="?", help="采集器装载名（见 --list）")
    ap.add_argument("--list", action="store_true", help="列出可用采集器")
    ap.add_argument("--proxy", action="store_true",
                    help=f"启用代理环境变量（受限网络下 {' / '.join(_PROXY_MODS)} 可选）")
    ap.add_argument("--backfill", action="store_true", help="传入 backfill=True（支持该参数的采集器）")
    args = ap.parse_args()

    mods = candidates()
    if args.list or not args.module:
        print("可跑模块:", " ".join(mods))
        if not args.module:
            print("可选代理:", " ".join(_PROXY_MODS))
        return
    if args.module not in mods:
        sys.exit(f"未知采集器 {args.module}(可跑: {' '.join(mods)})")

    if args.proxy:
        if not PROXY:
            sys.exit("[run_one] 未配置代理地址：请设置环境变量 TPA_DAILY_PROXY 或 HTTPS_PROXY")
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            os.environ[k] = PROXY
        print(f"[run_one] 代理已设置 {_redact_proxy(PROXY)}")

    cfg = _main.load_config()
    conn = tp.db.connect()
    fn = _main._resolve_fn(args.module)
    try:
        kwargs = {"backfill": True} if (args.backfill and _main._supports_backfill(fn)) else {}
        fn(conn, cfg, **kwargs)
    finally:
        print("\n[run_one] 各表新鲜度:")
        for t, info in tp.db.table_freshness(conn).items():
            print(f"  {t:<22} 最新 {info['latest']}  共 {info['rows']} 行")
        conn.close()


if __name__ == "__main__":
    main()
