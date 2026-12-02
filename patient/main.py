#!/usr/bin/env python3
"""trade-pulse 数据采集命令行入口（backfill / collect / status）。"""
import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from tp import (context, db, exportsales, freight, koreacustoms, koreahs,
                koreakcs, koreamotie, koreaten, newswatch, portwatch, taiwan,
                taiwanitem, tradenow, ukrbonds, usda, vietnam,
                vnfast)  # noqa: E402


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


def _collect_groups():
    """按源主机分组：同主机同组串行，不同主机并行。"""
    return [
        ("portwatch+tradenow",       # services9.arcgis.com
         (("portwatch", portwatch.run), ("tradenow", tradenow.run))),
        ("usda", (("usda", usda.run),)),
        ("context", (("context", context.run),)),
        ("exportsales", (("exportsales", exportsales.run),)),
        ("ukrbonds-mi", (("ukrbonds-mi", ukrbonds.run_mi),)),
        ("freight", (("freight", freight.run),)),
        ("newswatch", (("newswatch", newswatch.run),)),
        ("koreacustoms+koreaten",     # customs.go.kr(附件通道同主机串行)
         (("koreacustoms", koreacustoms.run), ("koreaten", koreaten.run))),
        ("koreamotie", (("koreamotie", koreamotie.run),)),
        ("koreahs", (("koreahs", koreahs.run),)),
        ("koreakcs", (("koreakcs", koreakcs.run),)),
        ("taiwan",                   # moffinance.gov.tw
         (("taiwan", taiwan.run), ("taiwanitem", taiwanitem.run))),
        ("vietnam",                  # nso.gov.vn
         (("vietnam", vietnam.run), ("vnfast", vnfast.run))),
    ]


def _run_collect_group(lane, legs, cfg):
    """工作线程执行单组采集，持有独立 SQLite 连接与输出缓冲。"""
    lane.register()
    try:
        conn = db.connect()
        try:
            conn.execute("PRAGMA busy_timeout = 30000")
            for name, fn in legs:
                _safe(name, fn, conn, cfg)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        for name, _ in legs:
            print(f"[ERROR] {name} 采集失败,跳过: {e}")
    return lane.drain()


def load_config():
    with open(db.REPO_ROOT / "config.json", encoding="utf-8") as f:
        return json.load(f)


def cmd_backfill(args):
    cfg = load_config()
    conn = db.connect()
    print("== 回填海峡/港口历史(约 2019 至今)==")
    _safe("portwatch", portwatch.run, conn, cfg, backfill=True)
    print("== USDA PSD 供需平衡(全史+vintage)==")
    _safe("usda", usda.run, conn, cfg)
    print("== FGIS 周度出口检验(2019 起,缺年自动补)==")
    _safe("context", context.run, conn, cfg)
    print("== IMF TradeNow 国别月度物量 ==")
    _safe("tradenow", tradenow.run, conn, cfg)
    print("== 乌克兰主权债(MI 日频全史)==")
    _safe("ukrbonds-mi", ukrbonds.run_mi, conn, cfg)
    print("== 航贸运价指数(新浪财经宏观库)==")
    _safe("freight", freight.run, conn, cfg)
    print("== 事件哨兵(newswatch)==")
    _safe("newswatch", newswatch.run, conn, cfg)
    print("== 美国周度出口销售(FAS ESR)==")
    _safe("exportsales", exportsales.run, conn, cfg, backfill=True)
    print("== 韩国外贸(旬报/附件档案/MOTIE/Comtrade HS/KCS)==")
    _safe("koreacustoms", koreacustoms.run, conn, cfg, backfill=True)
    _safe("koreaten", koreaten.wayback_backfill, conn, cfg)
    _safe("koreaten", koreaten.attach_pass, conn, cfg)
    _safe("koreamotie", koreamotie.run, conn, cfg, backfill=True)
    _safe("koreahs", koreahs.run, conn, cfg, backfill=True)
    _safe("koreakcs", koreakcs.run, conn, cfg, backfill=True)
    print("== 台湾外贸(MOF 总量+品目)==")
    _safe("taiwan", taiwan.run, conn, cfg, backfill=True)
    _safe("taiwanitem", taiwanitem.run, conn, cfg, backfill=True)
    print("== 越南外贸(NSO E01-E07+快报)==")
    _safe("vietnam", vietnam.run, conn, cfg, backfill=True)
    _safe("vnfast", vnfast.run, conn, cfg)
    conn.close()


def cmd_collect(args):
    cfg = load_config()
    # 主线程预先初始化库与表结构，避免 7 个采集线程首次并发建表争锁
    db.connect().close()
    groups = _collect_groups()
    real = sys.stdout
    lane = _LaneStdout(real)
    sys.stdout = lane
    print(f"== 并行采集开始:{len(groups)} 组(同主机同组串行,日志按组完成序落盘)==")
    try:
        with ThreadPoolExecutor(max_workers=len(groups)) as ex:
            futs = {ex.submit(_run_collect_group, lane, legs, cfg): label
                    for label, legs in groups}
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


def cmd_status(args):
    conn = db.connect()
    for table, info in db.table_freshness(conn).items():
        print(f"{table:<22} 最新 {info['latest']}  共 {info['rows']} 行")
    conn.close()


def main():
    parser = argparse.ArgumentParser(description="trade-pulse")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backfill", help="首次全量回填")
    sub.add_parser("collect", help="每日增量采集")
    sub.add_parser("status", help="数据新鲜度")
    args = parser.parse_args()
    {"backfill": cmd_backfill, "collect": cmd_collect,
     "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    main()
