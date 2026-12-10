"""乌克兰主权欧元债日频收盘采集器（Onvista 公共快照 API，免 Key）。

采集 2024 重组后 4 只欧元债（2029/2034/2035/2036）斯图加特交易所日收盘价，
幂等写入 bond_daily（序列名 UKRBOND_<年>D，价格单位为美分/美元面值）。
单次快照返回最近 2 个交易日收盘（last + previousLast，构成 2 日重叠窗；
2024-09 起历史序列已留存于库内）；优先取 BTP（Stuttgart FXplus 日终定价），
缺失时回退 STU/BPS/FRA/顶层 quote。仅使用公开 /snapshot 端点，不触碰带
WAF 挑战的历史接口；受限网络环境可选走代理。
"""
from datetime import date as _date
import json
import math

from . import db, net

ONVISTA_URL = "https://api.onvista.de/api/v1/bonds/ISIN:{isin}/snapshot"
_EXCHANGE_PREF = ("BTP", "STU", "BPS", "FRA")


def _extract_points(quote):
    """从单个行情对象提取 (date, price) 收盘点位；同日优先取 last。"""
    if not isinstance(quote, dict):
        return []
    by_date = {}
    for dt_key, px_key in (
        ("datetimePreviousLast", "previousLast"),
        ("datetimeLast", "last"),
    ):
        dt = quote.get(dt_key)
        px = quote.get(px_key)
        if not isinstance(dt, str) or len(dt) < 10 or px is None:
            continue
        day = dt[:10]
        try:
            _date.fromisoformat(day)
            val = float(px)
        except (TypeError, ValueError):
            continue
        if math.isfinite(val) and val > 0:
            by_date[day] = val
    return sorted(by_date.items())


def _pick_quote_points(payload):
    """按交易所优先级选取有效日收盘点位（优先 BTP 日终定价，避开盘中噪声）。"""
    if not isinstance(payload, dict):
        return None, []
    quotes = (payload.get("quoteList") or {}).get("list") or []
    by_ex = {}
    for q in quotes:
        if not isinstance(q, dict):
            continue
        code = ((q.get("market") or {}).get("codeExchange") or "").upper()
        if code and code not in by_ex:
            by_ex[code] = q
    for code in _EXCHANGE_PREF:
        pts = _extract_points(by_ex.get(code))
        if pts:
            return code, pts
    top = payload.get("quote")
    pts = _extract_points(top)
    if pts:
        code = ((top.get("market") or {}).get("codeExchange") or "TOP").upper()
        return code, pts
    for code, q in by_ex.items():
        pts = _extract_points(q)
        if pts:
            return code, pts
    return None, []


def run_onvista(conn, cfg):
    """采集 Onvista 乌克兰主权债交易所日收盘价并幂等写入 bond_daily。"""
    isins = (cfg.get("ukrbonds") or {}).get("isins") or {}
    if not isins:
        print("[ukrbonds-onvista] config 缺 ukrbonds.isins,跳过")
        return 0
    rows = []
    exchanges = []
    for suffix, isin in sorted(isins.items()):
        url = ONVISTA_URL.format(isin=isin)
        try:
            payload = json.loads(net.fetch(
                url,
                headers={"Accept": "application/json"},
                binary=True, timeout=15, retries=2))
        except Exception as exc:  # noqa: BLE001
            print(f"[ukrbonds-onvista] {suffix}({isin}) 拉取失败: "
                  f"{type(exc).__name__}: {exc}")
            raise RuntimeError(
                f"ukrbonds-onvista {suffix} 拉取失败: {type(exc).__name__}: {exc}"
            ) from None
        ex_code, pts = _pick_quote_points(payload)
        if not pts:
            raise RuntimeError(
                f"ukrbonds-onvista {suffix}({isin}) 快照无有效收盘行情"
            )
        exchanges.append(ex_code)
        for day, price in pts:
            rows.append((f"UKRBOND_{suffix}D", day, price, None))
        net.polite_sleep(1.0)
    n = db.upsert_many(conn, "bond_daily",
                       ["series_id", "date", "price", "ytm"], rows)
    conn.commit()
    top = max((d for _, d, _, _ in rows), default="—")
    ex_tag = "/".join(sorted(set(exchanges)))
    print(f"[ukrbonds-onvista] 日频 {len(isins)} 只({ex_tag})写入 {n} 行 → 数据至 {top}")
    return n
