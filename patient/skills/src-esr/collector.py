"""USDA FAS 出口销售采集器（ESR 周度签约 API）。

端点：
  GET https://api.fas.usda.gov/api/esr/exports/commodityCode/{cc}/
      countryCode/{pc}/marketYear/{my}
  鉴权通过 X-Api-Key 请求头传递（避免密钥进入 URL 与日志）。
按营销年（结束年标签）返回周度毛/净签约（负值为洗船）、装船、在手未装与新季预售；
countryCode 5700 为中国，9990 为未知目的地。
"""
import json
import os
import time
import urllib.error
import urllib.request
from datetime import date

from . import db

API = ("https://api.fas.usda.gov/api/esr/exports/commodityCode/{cc}/"
       "countryCode/{pc}/marketYear/{my}")
_HEADERS = {"User-Agent": "trade-pulse/0.1 (personal research)"}
_COLS = ["commodity_code", "country_code", "week_end", "market_year",
         "gross_new", "net_sales", "weekly_exports", "outstanding",
         "accum_exports", "nextmy_net", "nextmy_outstanding"]


def _resolve_key(cfg_key):
    """按环境变量 FAS_API_KEY → .env FAS_API_KEY → config api_key → DEMO_KEY 顺序解析 API Key。"""
    env_k = (os.environ.get("FAS_API_KEY") or "").strip()
    if env_k:
        return env_k, "环境变量个人 key"
    env = db.REPO_ROOT / ".env"
    if env.exists():
        try:
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith("FAS_API_KEY="):
                    k = line.split("=", 1)[1].strip()
                    if k:
                        return k, ".env 个人 key"
        except OSError:
            pass
    if cfg_key and cfg_key != "DEMO_KEY":
        return cfg_key, "config api_key"
    return "DEMO_KEY", "DEMO_KEY(公共测试 key)"


def _redact_key(msg, key):
    if key and key != "DEMO_KEY" and key in msg:
        return msg.replace(key, "[REDACTED]")
    return msg


def _fetch(cc, pc, my, key, retries=4):
    url = API.format(cc=cc, pc=pc, my=my)
    headers = {**_HEADERS, "X-Api-Key": key}
    last = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:  # noqa: BLE001
            last = e
            if e.code == 429 and key != "DEMO_KEY" and attempt < retries:  # 限速:个人 key 等满窗口再试;公共 DEMO_KEY 快断防 300s 挂死
                time.sleep(60 * attempt)
                continue
            if e.code == 404:  # 未到来的营销年,静默跳过
                return []
            raise RuntimeError(_redact_key(f"HTTP Error {e.code}: {e.reason}", key)) from None
        except Exception as e:  # noqa: BLE001 瞬断退避
            last = RuntimeError(_redact_key(f"{type(e).__name__}: {e}", key))
            if attempt < retries:
                time.sleep(attempt * 3)
    if isinstance(last, urllib.error.HTTPError):
        raise RuntimeError(_redact_key(f"HTTP Error {last.code}: {last.reason}", key)) from None
    raise last


def _rows(cc, pc, my, payload):
    out = []
    for r in payload:
        w = (r.get("weekEndingDate") or "")[:10]
        if not w:
            continue
        out.append((cc, pc, w, my,
                    r.get("grossNewSales"), r.get("currentMYNetSales"),
                    r.get("weeklyExports"), r.get("outstandingSales"),
                    r.get("accumulatedExports"), r.get("nextMYNetSales"),
                    r.get("nextMYOutstandingSales")))
    return out


def run(conn, cfg, backfill=False):
    es = cfg.get("exportsales") or {}
    key, key_src = _resolve_key(es.get("api_key"))
    start = int(es.get("start_year", 2019))
    recent = int(es.get("recent_years", 2))
    # 营销年标签=结束年,跨年领先当前日历年最多 1(小麦 6 月起/谷物 9 月起)
    top = date.today().year + 1
    years = sorted(range(start, top + 1), reverse=True)
    if not backfill:  # 日常 collect 只刷最近 N 个作物年(限速友好)
        years = years[:recent]
    n_all = 0
    for my in years:
        for com in es.get("commodities", []):
            for ctry in es.get("countries", []):
                # 回填模式按作物年断点续跑；日常增量无条件刷新最近作物年
                if backfill:
                    done = conn.execute(
                        "SELECT COUNT(*) FROM esr_weekly WHERE commodity_code=? "
                        "AND country_code=? AND market_year=?",
                        (com["code"], ctry["code"], my)).fetchone()[0]
                    if done >= 8:
                        continue
                payload = _fetch(com["code"], ctry["code"], my, key)
                rows = _rows(com["code"], ctry["code"], my, payload)
                if rows:
                    n = db.upsert_many(conn, "esr_weekly", _COLS, rows)
                    conn.commit()
                    n_all += n
                time.sleep(2)
    print(f"[exportsales] 写入 {n_all} 行(作物年 {years[-1]}~{years[0]},"
          f"key={key_src})")
    return n_all
