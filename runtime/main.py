#!/usr/bin/env python3
"""tradepulse 数据采集命令行入口（backfill / collect / run / backup / status）。"""
import argparse
import gzip
import inspect
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import tp  # noqa: E402
from tp import db  # noqa: E402

# 声明式采集分组清单：同主机同组串行、不同主机并行；collect 与 backfill 同源派生
# 每组: (组名, ((日志名, 装载名, 入口函数名), ...))
_GROUPS = (
    ("portwatch+tradenow", (
        ("portwatch", "portwatch", "run"),
        ("tradenow", "tradenow", "run"),
    )),
    ("usda", (("usda", "usda", "run"),)),
    ("context", (("context", "context", "run"),)),
    ("exportsales", (("exportsales", "exportsales", "run"),)),
    ("ukrbonds-onvista", (("ukrbonds-onvista", "ukrbonds", "run_onvista"),)),
    ("freight", (("freight", "freight", "run"),)),
    ("newswatch", (("newswatch", "newswatch", "run"),)),
    ("koreacustoms", (("koreacustoms", "koreacustoms", "run"),)),
    ("koreakcs", (("koreakcs", "koreakcs", "run"),)),
    ("taiwan", (
        ("taiwan", "taiwan", "run"),
        ("taiwanitem", "taiwanitem", "run"),
    )),
    ("vietnam", (
        ("vietnam", "vietnam", "run"),
        ("vnfast", "vnfast", "run"),
    )),
    ("twse", (("twse", "twse", "run"),)),
    ("eia", (("eia", "eia", "run"),)),
    ("iea", (("iea_omr", "iea_omr", "run_iea_omr"),)),
    ("opec", (("opec_momr", "opec_momr", "run_opec_momr"),)),
    ("jodi", (("jodi", "jodi", "run"),)),
    ("paj", (("paj", "paj", "run"),)),
    ("oilcurve", (("oilcurve", "oilcurve", "run"),)),
)
_DEFAULT_ENTRY = {mod: entry for _, legs in _GROUPS for _, mod, entry in legs if entry != "run"}


def _safe(name, fn, *args, **kwargs):
    """单数据源故障隔离，避免单腿异常中断整次采集。"""
    try:
        fn(*args, **kwargs)
    except Exception as e:  # noqa: BLE001
        print(f"[ERROR] {name} 采集失败,跳过: {e}")


class _LaneStdout:
    """并行采集日志串行化：工作线程写入私有缓冲，整组完成后由主线程统一输出。"""

    def __init__(self, real):
        self._real = real
        self._bufs: dict[int, list[str]] = {}

    def register(self):
        self._bufs[threading.get_ident()] = []

    def drain(self) -> str:
        return "".join(self._bufs.pop(threading.get_ident(), []))

    def write(self, s):
        buf = self._bufs.get(threading.get_ident())
        if buf is None:
            self._real.write(s)
        else:
            buf.append(s)

    def flush(self):
        self._real.flush()


def _resolve_fn(module_name, entry_name=None):
    entry = entry_name or _DEFAULT_ENTRY.get(module_name, "run")
    return getattr(getattr(tp, module_name), entry)


def _supports_backfill(fn):
    return "backfill" in inspect.signature(fn).parameters


def _run_collect_group(lane, legs, cfg):
    """工作线程执行单组采集，持有独立 SQLite 连接与输出缓冲。"""
    lane.register()
    try:
        conn = db.connect(init_schema=False)
        try:
            for name, mod_name, entry in legs:
                _safe(name, _resolve_fn(mod_name, entry), conn, cfg)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        for name, *_ in legs:
            print(f"[ERROR] {name} 采集失败,跳过: {e}")
    return lane.drain()


def load_config():
    with open(db.REPO_ROOT / "config.json", encoding="utf-8") as f:
        return json.load(f)


def cmd_backfill(_args):
    cfg = load_config()
    conn = db.connect()
    try:
        for group_label, legs in _GROUPS:
            print(f"== {group_label} ==")
            for name, mod_name, entry in legs:
                fn = _resolve_fn(mod_name, entry)
                kw = {"backfill": True} if _supports_backfill(fn) else {}
                _safe(name, fn, conn, cfg, **kw)
    finally:
        conn.close()


def cmd_collect(_args):
    cfg = load_config()
    # 主线程预先初始化库与表结构，避免并行采集线程首次并发建表争锁
    db.connect().close()
    real = sys.stdout
    lane = _LaneStdout(real)
    sys.stdout = lane
    print(f"== 并行采集开始:{len(_GROUPS)} 组(同主机同组串行,日志按组完成序落盘)==")
    try:
        with ThreadPoolExecutor(max_workers=len(_GROUPS)) as ex:
            futs = {ex.submit(_run_collect_group, lane, legs, cfg): label
                    for label, legs in _GROUPS}
            for fut in as_completed(futs):
                text = fut.result()
                if not text:
                    continue
                if not text.endswith("\n"):
                    text += "\n"
                real.write(f"\n== {futs[fut]} ==\n{text}")
                real.flush()
    finally:
        sys.stdout = real


def cmd_run(args):
    """执行单个采集器入口（供手工运行与排障复用）。"""
    if args.module not in tp._COLLECTORS:
        sys.exit(f"未知采集器 {args.module}(可跑: {' '.join(sorted(tp._COLLECTORS))})")
    cfg = load_config()
    fn = _resolve_fn(args.module, args.entry)
    kw = {"backfill": True} if (args.backfill and _supports_backfill(fn)) else {}
    conn = db.connect()
    try:
        fn(conn, cfg, **kw)
    finally:
        conn.close()


def cmd_backup(_args):
    """在线 SQLite 快照备份（原子写入 .gz 并滚动保留最近 14 份）。"""
    bak = db.REPO_ROOT / "data" / "backup"
    bak.mkdir(parents=True, exist_ok=True)
    dst = bak / f"db-{time.strftime('%Y%m%d')}.gz"
    pid = os.getpid()
    tmp_db = bak / f"db-tmp-{pid}"
    tmp_gz = bak / f"{dst.name}.tmp-{pid}"
    try:
        src_conn = sqlite3.connect(db.DB_PATH)
        dst_conn = sqlite3.connect(tmp_db)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        with open(tmp_db, "rb") as fi, gzip.open(tmp_gz, "wb") as fo:
            shutil.copyfileobj(fi, fo)
        tmp_gz.replace(dst)
    finally:
        for p in (tmp_db, tmp_gz):
            if p.exists():
                p.unlink()
    for p in sorted(bak.glob("db-*.gz"))[:-14]:
        p.unlink()
    kept = len(list(bak.glob("db-*.gz")))
    print(f"[backup] {dst.name}({dst.stat().st_size // 1024} KB);目录共保留 {kept} 份")


def cmd_status(_args):
    conn = db.connect()
    try:
        for table, info in db.table_freshness(conn).items():
            print(f"{table:<22} 最新 {info['latest']}  共 {info['rows']} 行")
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="tradepulse")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backfill", help="首次全量回填")
    sub.add_parser("collect", help="每日增量采集")
    p_run = sub.add_parser("run", help="执行单个采集器入口")
    p_run.add_argument("module", help="采集器装载名")
    p_run.add_argument("--entry", default=None, help="入口函数名（默认按模块派生）")
    p_run.add_argument("--backfill", action="store_true", help="开启回填模式")
    sub.add_parser("backup", help="在线数据库快照备份")
    sub.add_parser("status", help="数据新鲜度")
    args = parser.parse_args()
    {"backfill": cmd_backfill, "collect": cmd_collect, "run": cmd_run,
     "backup": cmd_backup, "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    main()
