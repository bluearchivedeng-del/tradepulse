"""USDA PSD 供需平衡表与 FAS 官方报告采集器（免 Key）。

- POST https://apps.fas.usda.gov/PSDOnlineApi/api/query/RunQuery
  采集 6 品种年度供需数据落 psd_annual，并通过双触发归档写入 psd_vintage。
  属性代码：production=28, exports=88, ending_stocks=176, imports=57,
  total_supply=86, domestic_consumption=125（食糖无 125，改采 20）。
- HEAD https://apps.fas.usda.gov/psdonline/circulars/{series}.pdf
  读取 Last-Modified 登记官方报告发布日落 circular_issue。
"""

import csv
import json
import re
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from . import db

URL = "https://apps.fas.usda.gov/PSDOnlineApi/api/query/RunQuery"
_HEADERS = {
    "User-Agent": "trade-pulse/0.1 (personal research)",
    "Content-Type": "application/json",
}
_YEAR_KEY = re.compile(r"^(\d{4})/(\d{4})$")


def _payload(commodity_code, attr_ids, country_codes, years):
    return {
        "queryId": 0,
        "commodityGroupCode": None,
        "commodities": [commodity_code],
        "attributes": attr_ids,
        "countries": country_codes,
        "marketYears": years,
        "chkCommoditySummary": False,
        "chkAttribSummary": False,
        "chkCountrySummary": False,
        "commoditySummaryText": "",
        "attribSummaryText": "",
        "countrySummaryText": "",
        "optionColumn": "year",
        "chkTopCountry": False,
        "topCountryCount": "",
        "chkfileFormat": False,
        "chkPrevMonth": False,
        "chkMonthChange": False,
        "chkCodes": False,
        "chkYearChange": False,
        "queryName": "",
        "sortOrder": "Commodity/Attribute/Country",
        "topCountryState": False,
    }


def fetch_psd(commodity_code, attr_ids, country_codes, years, retries=3):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                URL, data=json.dumps(_payload(
                    commodity_code, attr_ids, country_codes, years)
                ).encode("utf-8"), headers=_HEADERS, method="POST")
            with urllib.request.urlopen(req, timeout=120) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            return payload.get("queryResult") or []
        except Exception as e:  # noqa: BLE001
            last_err = e
        if attempt < retries:
            time.sleep(attempt * 3)
    raise last_err


def _parse_rows(commodity, rows):
    """将列式营销年响应转换为长表行，对同组省略的 attribute 前向填充。"""
    out = []
    last_attr = ""
    for r in rows:
        raw_attr = (r.get("attribute") or "").strip()
        if raw_attr:
            last_attr = raw_attr.lower().replace(" ", "_")
        attribute = last_attr
        country = (r.get("country") or "").strip() or "World"
        unit = (r.get("unit Description") or "").strip()
        for k, v in r.items():
            m = _YEAR_KEY.match(k)
            if m and v is not None:
                out.append((commodity, attribute, country,
                            f"{m.group(1)}/{m.group(2)[2:]}", float(v), unit))
    return out


ATTR_IDS = [28, 88, 176, 57, 86, 125]
SUGAR_ATTR_IDS = [28, 88, 176, 57, 86, 20]

# FAS 官方报告 circular 发布日检测（HEAD 读取 Last-Modified 登记外链，不下载 PDF）
CIRC_URL = "https://apps.fas.usda.gov/psdonline/circulars/{}.pdf"


def collect_circulars(conn, cfg):
    import email.utils
    series = cfg.get("circulars") or ["grain", "oilseeds", "sugar"]
    n_new = 0
    for s in series:
        url = CIRC_URL.format(s)
        try:
            last = conn.execute(
                "SELECT MAX(published) FROM circular_issue WHERE series=?",
                (s,)).fetchone()[0]
            req = urllib.request.Request(
                url, method="HEAD",
                headers={"User-Agent": _HEADERS["User-Agent"]})
            with urllib.request.urlopen(req, timeout=60) as resp:
                lm = resp.headers.get("Last-Modified")
            if not lm:
                print(f"[usda] circular {s}:响应无 Last-Modified 头,跳过")
                continue
            pub = email.utils.parsedate_to_datetime(lm).strftime("%Y-%m-%d")
            if pub == last:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO circular_issue VALUES (?,?,?)",
                (s, pub, datetime.now().strftime("%Y-%m-%d %H:%M")))
            conn.commit()
            n_new += 1
            print(f"[usda] circular {s} 新刊挂网 {pub}(登记发布日,不下载)")
        except Exception as e:  # noqa: BLE001 单系列隔离,不拖 PSD 腿
            print(f"[usda] circular {s} 采集失败:{e}")
    return n_new

_STATE_FILE = db.REPO_ROOT / "data" / ".psd_fetch_state"


def _last_fetch(conn=None):
    try:
        return _STATE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if conn is not None:
        try:
            latest = conn.execute(
                "SELECT MAX(snapshot_date) FROM psd_vintage"
            ).fetchone()[0]
            if latest:
                return f"快照 {latest}"
        except Exception:  # noqa: BLE001
            pass
    return "从未"


def _backup_csvs(conn):
    """将 psd_annual 与 psd_vintage 导出至 data/backup/*.csv 旁路备份。"""
    bdir = db.REPO_ROOT / "data" / "backup"
    bdir.mkdir(parents=True, exist_ok=True)
    for table in ("psd_annual", "psd_vintage"):
        cur = conn.execute(f"SELECT * FROM {table}")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        path = bdir / f"{table}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            w.writerows(rows)
        print(f"[usda] CSV 备份 {table} → data/backup/{path.name}({len(rows)} 行)")


def _monthly_snapshot(conn):
    """psd_annual 双触发快照归档：每月首采基线 + 检测到数值变更追加当日快照。"""
    today = datetime.now().strftime("%Y-%m-%d")
    latest = conn.execute(
        "SELECT MAX(snapshot_date) FROM psd_vintage").fetchone()[0]
    if latest == today:
        return
    reason = "月度基线(每月首采)"
    if latest and latest[:7] == today[:7]:
        # 本月已有快照:与当前 psd_annual 逐行比对,无差异则不归档
        n_diff = conn.execute(
            "SELECT COUNT(*) FROM psd_annual a LEFT JOIN psd_vintage v "
            "ON v.snapshot_date=? AND v.commodity=a.commodity "
            "AND v.attribute=a.attribute AND v.country=a.country "
            "AND v.marketing_year=a.marketing_year "
            "WHERE v.commodity IS NULL OR v.value <> a.value",
            (latest,)).fetchone()[0]
        if not n_diff:
            return
        reason = f"检测到数值变更({n_diff} 行异于 {latest})"
    conn.execute(
        "INSERT OR REPLACE INTO psd_vintage SELECT ?, commodity, attribute, "
        "country, marketing_year, value, unit FROM psd_annual", (today,))
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM psd_vintage WHERE snapshot_date "
                     "= ?", (today,)).fetchone()[0]
    print(f"[usda] WASDE 修订快照归档 {today}({reason}):{n} 行 → psd_vintage")


def _is_live_db(conn):
    """判断连接是否指向生产库（快照复现/只读挂载下禁止写入生产 data/ 状态与 CSV）。"""
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
        main_file = next((r[2] for r in rows if r[1] == "main"), "")
        if not main_file:
            return False
        return Path(main_file).resolve() == db.DB_PATH.resolve()
    except Exception:  # noqa: BLE001
        return False


def run(conn, cfg):
    print(f"[usda] 上次拉取:{_last_fetch(conn)};本次拉取(每次运行都请求,"
          "幂等覆盖)")
    start_year = cfg.get("psd_start_year", 2015)
    years = list(range(start_year, datetime.now().year + 2))
    countries = cfg.get("psd_countries", ["R00"])
    results = {}
    for e in cfg.get("psd", []):
        parsed = []
        for attr_id in (SUGAR_ATTR_IDS if e["id"] == "sugar"
                        else ATTR_IDS):  # 逐属性请求,规避批量响应的空字段
            rows = fetch_psd(e["code"], [attr_id], countries, years)
            parsed.extend(_parse_rows(e["id"], rows))
            time.sleep(0.5)
        conn.execute("DELETE FROM psd_annual WHERE commodity=?", (e["id"],))
        db.upsert_many(conn, "psd_annual",
                       ["commodity", "attribute", "country",
                        "marketing_year", "value", "unit"], parsed)
        conn.commit()
        results[e["id"]] = len(parsed)
        n_countries = len({r[2] for r in parsed})
        print(f"[usda] {e['name']}({e['id']}) 写入 {len(parsed)} 条"
              f"({n_countries} 国别)")
    if results:
        _monthly_snapshot(conn)
        if _is_live_db(conn):
            try:
                _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
                _STATE_FILE.write_text(datetime.now().strftime("%Y-%m-%d %H:%M"),
                                       encoding="utf-8")
                _backup_csvs(conn)
            except OSError as exc:
                print(f"[usda] 状态/CSV 旁路备份跳过(目录不可写): {exc}")
    collect_circulars(conn, cfg)
    return results
