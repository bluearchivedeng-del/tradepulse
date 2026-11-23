#!/usr/bin/env python3
"""trade-pulse CLI。

用法:
  python3 main.py backfill   # 首次全量回填(约几分钟)
  python3 main.py collect    # 每日增量采集
  python3 main.py status     # 查看数据新鲜度

产物生成入口是 skills/tp-console/reality_console.py(代码随技能存放,内部自带图表刷新)。
2026-11-02 二轮大扫除(用户裁决"HTML 用不到的不再需要"):采集器 20→6,
停采 grainprices/intlprices/eucereals/fx/cot/weather/comtrade/dbnomics/
fao/giews/sovrates/disruptions/freight 及 ONI 腿——代码在 git 历史可考,
停采表与停采序列已于 2026-11-06 清库(清前快照 data/backup/db-20261106b.gz);
comexstat 于 2026-11-04 复活(SECEX 官方巴西对华出口,吨口径)、2026-11-05
随§六巴西腿撤销再停采(月度滞后 1-3 周,仅事后验证,对华解约信号可先行
推出替代)。
2026-11-03 用户裁决新增「市场坐标」章节,market 采集器复活(新写,旧代码
未入 git);2026-11-06 用户裁决整节撤销(价格类信息不适于预测,判断基准=
§七 PSD)——采集链现役仅余 FRO 油轮运价代理;2026-11-22 用户裁决:AIS 失真
自动判定撤销、运价直接成图并读——FRO(Yahoo 腿)退役(src-bdry 文件夹删除,
归档 data/backup/retire-fro-*.tar.gz),freight 新浪航贸指数腿接任
(BCI/BSI/BDI/BCTI/BDTI,src-freight)。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from tp import (context, db, exportsales, freight, newswatch,
                portwatch, tradenow, ukrbonds, usda)  # noqa: E402


def _safe(name, fn, *args):
    """单数据源故障不拖垮整次采集(cron 场景)。"""
    try:
        fn(*args)
    except Exception as e:  # noqa: BLE001
        print(f"[ERROR] {name} 采集失败,跳过: {e}")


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
    print("== 乌克兰主权债(MI 日频全史;EAVEX 周频 2026-11-11 停采)==")
    _safe("ukrbonds-mi", ukrbonds.run_mi, conn, cfg)
    print("== 航贸运价指数(新浪宏观库,直连免 key;全量幂等,首跑即回填全史)==")
    _safe("freight", freight.run, conn, cfg)
    print("== 事件哨兵(本机需代理:newswatch)==")
    _safe("newswatch", newswatch.run, conn, cfg)
    print("== 美国周度出口销售(FAS ESR,api.fas.usda.gov 直连)==")
    _safe("exportsales", exportsales.run, conn, cfg, backfill=True)
    _safe("esrdaily", exportsales.run_daily, conn, cfg, backfill=True)
    conn.close()


def cmd_collect(args):
    cfg = load_config()
    conn = db.connect()
    _safe("portwatch", portwatch.run, conn, cfg)
    _safe("usda", usda.run, conn, cfg)
    _safe("context", context.run, conn, cfg)
    _safe("tradenow", tradenow.run, conn, cfg)
    _safe("ukrbonds-mi", ukrbonds.run_mi, conn, cfg)
    _safe("freight", freight.run, conn, cfg)
    _safe("newswatch", newswatch.run, conn, cfg)
    _safe("exportsales", exportsales.run, conn, cfg)
    _safe("esrdaily", exportsales.run_daily, conn, cfg)
    conn.close()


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
