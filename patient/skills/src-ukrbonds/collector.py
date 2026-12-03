"""乌克兰主权欧元债日频收盘采集器（Markets Insider，免 Key）。

采集 2024 重组后债券日收盘价（2024-09 上市起），全量幂等写入 bond_daily
（序列名 UKRBOND_<年>D，价格单位为美分/美元面值）。受限网络环境需配置代理。
"""
import json
import time
from datetime import date as _date

from . import db, net

MI_URL = ("https://markets.businessinsider.com/Ajax/Chart_GetChartData"
          "?instrumentType=Bond&tkData=1,{valor},16,333&from=19700201&to={to}")


def run_mi(conn, cfg):
    """采集 Markets Insider 交易所日收盘价并全量幂等写入 bond_daily。"""
    ids = (cfg.get("ukrbonds") or {}).get("mi_ids") or {}
    if not ids:
        print("[ukrbonds-mi] config 缺 ukrbonds.mi_ids,跳过")
        return 0
    to = _date.today().strftime("%Y%m%d")
    rows = []
    for suffix, valor in sorted(ids.items()):
        url = MI_URL.format(valor=valor, to=to)
        try:
            # 短超时且首错即停，受限网络下交由代理补跑
            bars = json.loads(net.fetch(
                url,
                headers={
                    "Referer": "https://markets.businessinsider.com/bonds",
                    "Accept": "application/json, text/plain, */*",
                },
                binary=True, timeout=15, retries=1))
        except Exception as exc:  # noqa: BLE001
            print(f"[ukrbonds-mi] {suffix} 拉取失败(受限网络需代理): "
                  f"{type(exc).__name__}: {exc}")
            raise RuntimeError(f"ukrbonds-mi {suffix} 拉取失败: {type(exc).__name__}: {exc}") from None
        for bar in bars if isinstance(bars, list) else []:
            close = bar.get("Close")
            if close is not None:
                rows.append((f"UKRBOND_{suffix}D", bar["Date"][:10],
                             float(close), None))
        net.polite_sleep(1.0)
    n = db.upsert_many(conn, "bond_daily",
                       ["series_id", "date", "price", "ytm"], rows)
    conn.commit()
    top = max((d for _, d, _, _ in rows), default="—")
    print(f"[ukrbonds-mi] 日频 {len(ids)} 只写入 {n} 行 → 数据至 {top}")
    return n
