"""航贸运价指数采集器（新浪财经宏观库，装载名 freight）。

端点：http://quotes.sina.cn/mac/view/vMacExcle.php?cate=industry&event=22&from=0&num=5000&condition=
返回 GBK 编码 CSV 文本（日期倒序），采集 BCI/BSI/BDI/BCTI/BDTI 五项波罗的海运价指数，
全量幂等写入 freight_daily。
"""
import time
import urllib.request

from . import db

URL = ("http://quotes.sina.cn/mac/view/vMacExcle.php"
       "?cate=industry&event=22&from=0&num=5000&condition=")
UA = "Mozilla/5.0 (X11; Linux x86_64) trade-pulse/0.1"
_MAX_BYTES = 16 * 1024 * 1024


def _fetch_text(retries=3):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(URL, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read(_MAX_BYTES).decode("gbk", errors="replace")
        except Exception as e:  # noqa: BLE001
            last_err = e
            if attempt < retries:
                time.sleep(attempt * 3)
    raise last_err


def run(conn, cfg):
    entries = (cfg.get("freight") or {}).get("indices", [])
    if not entries:
        return True
    text = _fetch_text()
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 2:
        raise RuntimeError(f"freight 响应行数异常(仅 {len(lines)} 行)")
    cols = [p.strip() for p in lines[1].split(", ")]
    if "截止日期" not in cols:
        raise RuntimeError(f"freight 表头缺少『截止日期』列: {cols[:10]}")
    di = cols.index("截止日期")
    matched = 0
    for e in entries:
        want = e["col"].strip()
        try:
            ci = cols.index(want)
        except ValueError:               # 源方改列名即显式报出,不静默
            print(f"[freight] {e['index_id']} 列名未命中,跳过;表头={cols}")
            continue
        rows = []
        for l in lines[2:]:
            parts = [p.strip() for p in l.split(", ")]
            if len(parts) <= ci or len(parts) <= di or not parts[ci] or not parts[di]:
                continue
            try:
                v = float(parts[ci])
            except ValueError:
                continue
            if v > 0:                    # 剔零(源方偶发 0 占位)
                rows.append((e["index_id"], parts[di], v))
        n = db.upsert_many(conn, "freight_daily",
                           ["index_id", "date", "value"], rows)
        conn.commit()
        matched += 1
        latest = rows[0][1] if rows else "—"   # 倒序返回,首行即最新
        print(f"[freight] {e['index_id']} 写入 {n} 行 → 数据至 {latest}")
    if matched == 0:
        raise RuntimeError(f"freight 全部指数列名均未命中;表头={cols[:12]}")
    return True
