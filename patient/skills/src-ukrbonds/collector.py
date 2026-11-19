"""乌克兰主权欧元债价格(Markets Insider 交易所日收盘,日度,免 key)。

停火观察的金融先行腿:2024 重组后 step-up 票据(2029/2034/2035/2036)的
交易所日收盘,2024-09 新券上市起;§七 乌债表与两张日频图的唯一数据源。

**EAVEX 周频腿已于 2026-11-11 停采删除**(同日三轮裁决:先"仅保留日频
展示、采集保留为 YTM 档案",后用户令大扫除"以当前控制台 HTML 为标准,
不参与生成的内容不再需要"——周频零消费,采集随之退役;历史数据已于 2026-11-12 清库(快照 db-purge-20261112-152841.gz)
bond_daily 无 D 后缀序列,快照 data/backup/ 可考)。周频沿革与端点攻坚
判例(WordPress 媒体 API 发现 PDF→纯标准库 zlib 解析,kerning _squash
判例)见 docs/README.md 附录 C/E 与 git 历史;复活=git 恢复 run() 一族
+main.py 接线+config start 键。

落表 bond_daily(D 后缀 UKRBOND_<年>D;price=美分/美元面值;仅价格
无 YTM——YTM 为 EAVEX 周报独有,源已停,新档案不再累积)。
本机直连慢超时(120s 实测),故短超时+首错即停,生产路径=daily.sh ②c
代理段(同 FRO/哨兵)。
"""
import json
import time
import urllib.request
from datetime import date as _date

from . import db

MI_URL = ("https://markets.businessinsider.com/Ajax/Chart_GetChartData"
          "?instrumentType=Bond&tkData=1,{valor},16,333&from=19700201&to={to}")
_HEADERS = {"User-Agent": "Mozilla/5.0"}


def run_mi(conn, cfg):
    """日频腿:Markets Insider 日收盘(全量覆盖式,幂等)。

    端点一次返回该债自上市的全部日 K(~550 根,~59KB),每日全量覆盖即可,
    无需增量逻辑;Series 命名 UKRBOND_<年>D。ChartValor 在 config
    ukrbonds.mi_ids(从债券页 HTML 的 model={"ChartValor":…} 抽取)。
    短超时+首错即停:直连本机慢超时 120s,生产路径走 daily.sh ②c 代理段。
    """
    ids = (cfg.get("ukrbonds") or {}).get("mi_ids") or {}
    if not ids:
        print("[ukrbonds-mi] config 缺 ukrbonds.mi_ids,跳过")
        return 0
    to = _date.today().strftime("%Y%m%d")
    rows = []
    for suffix, valor in sorted(ids.items()):
        url = MI_URL.format(valor=valor, to=to)
        try:
            # 短超时:直连(无代理)是网络层慢超时而非快速拒绝,首错即停
            # 让位 daily.sh ②c;代理下实测每次拉取 <2s
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=15) as r:
                bars = json.loads(r.read())
        except Exception as exc:  # noqa: BLE001
            print(f"[ukrbonds-mi] {suffix} 拉取失败(需代理?daily.sh ②c "
                  f"会补跑): {type(exc).__name__}")
            return 0
        for bar in bars if isinstance(bars, list) else []:
            close = bar.get("Close")
            if close is not None:
                rows.append((f"UKRBOND_{suffix}D", bar["Date"][:10],
                             float(close), None))
        time.sleep(0.5)
    n = db.upsert_many(conn, "bond_daily",
                       ["series_id", "date", "price", "ytm"], rows)
    conn.commit()
    top = max((d for _, d, _, _ in rows), default="—")
    print(f"[ukrbonds-mi] 日频 {len(ids)} 只写入 {n} 行 → 数据至 {top}")
    return n
