"""新浪财经外盘期货分月合约——原油期限结构与月差(第 21 个采集器 tp.oilcurve)。

端点: https://hq.sinajs.cn/list=hf_OIL2702,hf_CL2702,...(GBK;须 Referer: finance.sina.com.cn)
品种: OIL=ICE 布伦特原油  CL=NYMEX WTI;合约代码 hf_{品种}{YYMM}。
字段(与运价腿同构): 第 0=现价 … 第 12=行情日期(YYYY-MM-DD) 第 13=合约中文名。

滚动窗口: 自下月起连续 N 个月(config.oilcurve.window_months,默认 12)——当月合约临近
到期常已停止交易。**过期防护**:已到期/停牌合约仍返回过期收盘(实测 2701 在 2026-12-27
仍报 2026-12-01 旧价),报价日期距今 >max_quote_lag_days(默认 10 天)即跳过,绝不落死数据。
落表 oil_curve_daily(product, month=YYYY-MM, date, price) 日频快照;
M1−M6 月差与升贴水(Backwardation/Contango)由渲染端现算,不在采集端落库。
"""
import re
import time
from datetime import date, timedelta

from . import db, net

URL = "https://hq.sinajs.cn/list="
_HEADERS = {"User-Agent": net.BROWSER_UA, "Referer": "https://finance.sina.com.cn"}
_MAX_BYTES = 1 * 1024 * 1024
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PRODUCTS = (("brent", "OIL"), ("wti", "CL"))
_COLS = ("product", "month", "date", "price")


def _months(today, n):
    """自下月起连续 n 个合约月(YYYY-MM 升序);下月=M1。"""
    y, m = (today.year, today.month + 1) if today.month < 12 else (today.year + 1, 1)
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def _shift_ym(ym, delta):
    y, m = int(ym[:4]), int(ym[5:7]) + delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def _today():
    """当前日期（单测可 monkeypatch）。"""
    return date.today()


def fetch_curve(today, months, *, max_lag_days=10):
    """单次批量拉全部合约 → {(product, month): (date, price)};过期合约自动跳过。"""
    codes, key = [], {}
    for prod, sym in _PRODUCTS:
        for m in months:
            code = f"hf_{sym}{m[2:4]}{m[5:7]}"           # hf_OIL2702
            codes.append(code)
            key[code] = (prod, m)
    text = net.fetch(URL + ",".join(codes), headers=_HEADERS, encoding="gbk",
                     errors="replace", timeout=30, retries=3, backoff=3,
                     max_bytes=_MAX_BYTES)
    out = {}
    for line in text.splitlines():
        m = re.match(r'var hq_str_(hf_\w+)="([^"]*)";?\s*$', line.strip())
        if not m or not m.group(2):
            continue
        f = m.group(2).split(",")
        if len(f) < 14:
            continue
        qday, raw = f[12].strip(), f[0].strip()
        if not _DAY_RE.match(qday):
            continue
        try:
            lag = (today - date.fromisoformat(qday)).days
            price = float(raw)
        except ValueError:
            continue
        if lag < 0 or lag > max_lag_days or price <= 0:  # 过期/停牌/占位一律不落
            continue
        out[key[m.group(1)]] = (qday, price)
    return out


def run(conn, cfg):
    conf = cfg.get("oilcurve") or {}
    today = _today()
    months = _months(today, max(2, int(conf.get("window_months", 13))))
    max_lag = max(1, int(conf.get("max_quote_lag_days", 10)))
    curve = fetch_curve(today, months, max_lag_days=max_lag)
    rows = [(prod, m, d, p) for (prod, m), (d, p) in sorted(curve.items())]
    if not rows:
        raise RuntimeError("oilcurve 全部合约报价缺失/过期(疑接口变更或非交易日,拒写空批)")
    n = db.upsert_many(conn, "oil_curve_daily", _COLS, rows)
    conn.commit()
    latest = max(r[2] for r in rows)
    n_prod = {p: sum(1 for r in rows if r[0] == p) for p, _s in _PRODUCTS}
    print(f"[oilcurve] 行情日 {latest} 写入 {n} 行"
          f"(布伦特 {n_prod.get('brent', 0)} 月 / WTI {n_prod.get('wti', 0)} 月,"
          f"窗口 {months[0]}~{months[-1]};过期合约自动跳过)")
    return n
