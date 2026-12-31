#!/usr/bin/env python3
"""中国海关月报全量数据浏览器（纯标准库，只读访问 SQLite，仅监听 127.0.0.1）。

usage: python3 -I serve.py <db_path> [port]
"""
import json
import os
import re
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit, unquote

DB_PATH = sys.argv[1] if len(sys.argv) > 1 else None
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8766
HERE = os.path.dirname(os.path.abspath(__file__))
if not DB_PATH or not os.path.exists(DB_PATH):
    sys.exit("usage: serve.py <db_path> [port]")

TABLES = {   # 表 → 允许查询的列（白名单，防注入）
    "partner_monthly": ["country", "date", "exp_total", "imp_total", "extra"],
    "cn_annual": ["year", "total_m", "exp_m", "imp_m", "bal_m", "yoy_total", "yoy_exp", "yoy_imp", "release"],
    "cn_bulletin_issue": ["month", "p_start", "p_end", "published", "units", "tables"],
    "cn_partner_monthly": ["month", "partner", "kind", "block", "exp_usd", "imp_usd", "exp_cum_usd", "imp_cum_usd", "yoy_exp", "yoy_imp"],
    "cn_sitc_monthly": ["month", "code", "lvl", "name", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd", "yoy_exp", "yoy_imp"],
    "cn_hs2_monthly": ["month", "hs", "lvl", "name", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd", "yoy_exp", "yoy_imp"],
    "cn_regime_monthly": ["month", "regime", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd", "yoy_exp", "yoy_exp_cum", "yoy_imp", "yoy_imp_cum"],
    "cn_enttype_monthly": ["month", "flow", "regime", "total_ytd_usd", "soe_ytd_usd", "fie_ytd_usd", "poe_ytd_usd", "other_ytd_usd",
                           "fie_cjv_ytd_usd", "fie_ejv_ytd_usd", "fie_foe_ytd_usd", "yoy_total", "yoy_soe", "yoy_fie", "yoy_poe", "yoy_other"],
    "cn_location_monthly": ["month", "basis", "region", "parent", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd", "yoy_exp", "yoy_imp"],
    "cn_district_monthly": ["month", "district", "total_usd", "total_cum_usd", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd", "yoy_total", "yoy_exp", "yoy_imp"],
    "cn_area_monthly": ["month", "area", "category", "total_usd", "total_cum_usd", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd", "yoy_total", "yoy_exp", "yoy_imp"],
    "cn_fie_monthly": ["month", "region", "ent", "exp_usd", "exp_cum_usd", "imp_usd", "imp_cum_usd", "yoy_exp", "yoy_imp"],
    "cn_commodity_monthly": ["month", "flow", "commodity", "rank", "unit", "qty_m", "value_usd", "qty_cum", "value_cum_usd", "yoy_qty", "yoy_value", "parent"],
    "cn_commodity_regime_monthly": ["month", "flow", "commodity", "regime", "unit", "qty_ytd", "value_ytd_usd", "yoy_qty", "yoy_value"],
    "cn_partner_hs_monthly": ["month", "flow", "partner", "hs", "value_usd", "value_cum_usd"],
}
COVER = [   # 公报表 → (表, 过滤列, 过滤值)
    ("(1)A 年度总值", "cn_annual", None, None), ("(1)B 月度总值", "partner_monthly", "country", "CN"),
    ("(2) 国别/地区", "cn_partner_monthly", None, None), ("(3) SITC 构成", "cn_sitc_monthly", None, None),
    ("(4) HS 构成", "cn_hs2_monthly", None, None), ("(5) 监管方式", "cn_regime_monthly", None, None),
    ("(6) 企业类型·出口", "cn_enttype_monthly", "flow", "exp"), ("(7) 企业类型·进口", "cn_enttype_monthly", "flow", "imp"),
    ("(8) 所在地·经营单位", "cn_location_monthly", "basis", "importer"), ("(9) 所在地·消费地", "cn_location_monthly", "basis", "consumer"),
    ("(10) 关区", "cn_district_monthly", None, None), ("(11) 特殊监管区域", "cn_area_monthly", None, None),
    ("(12) 外资企业", "cn_fie_monthly", None, None),
    ("(13) 重点商品·出口", "cn_commodity_monthly", "flow", "exp"), ("(14) 重点商品·进口", "cn_commodity_monthly", "flow", "imp"),
    ("(15) 伙伴×HS·出口", "cn_partner_hs_monthly", "flow", "exp"), ("(16) 伙伴×HS·进口", "cn_partner_hs_monthly", "flow", "imp"),
    ("(17) 商品×监管方式·出口", "cn_commodity_regime_monthly", "flow", "exp"),
    ("(18) 商品×监管方式·进口", "cn_commodity_regime_monthly", "flow", "imp"),
]


def connect():
    c = sqlite3.connect(f"file:{os.path.abspath(DB_PATH)}?mode=ro", uri=True, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def meta(c):
    months = [r[0] for r in c.execute("SELECT DISTINCT month FROM cn_bulletin_issue ORDER BY month")]
    issue_tables = {m: t for m, t in c.execute("SELECT month, tables FROM cn_bulletin_issue")}
    coverage = []
    for label, table, col, val in COVER:
        date_col = "date" if table == "partner_monthly" else "release" if table == "cn_annual" else "month"
        sql = f"SELECT {date_col}, COUNT(*) FROM {table}" + (f" WHERE {col}=?" if col else "") + f" GROUP BY {date_col}"
        counts = dict(c.execute(sql, (val,) if col else ()).fetchall())
        if table == "cn_annual":     # 年度表只存最新一版，按各期实采页数推断是否采到（19 页=有）
            counts = {m: 1 if issue_tables.get(m) == 19 else 0 for m in months}
        coverage.append({"label": label, "table": table, "counts": counts})
    issues = [dict(r) for r in c.execute("SELECT * FROM cn_bulletin_issue ORDER BY month")]
    for i in issues:
        i["units"] = json.loads(i.pop("units") or "{}")
    counts = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    counts["partner_monthly_cn"] = c.execute("SELECT COUNT(*) FROM partner_monthly WHERE country='CN'").fetchone()[0]
    span = {}
    for t, col in (("cn_partner_monthly", "partner"), ("cn_hs2_monthly", "hs"), ("cn_sitc_monthly", "code"),
                   ("cn_regime_monthly", "regime"), ("cn_location_monthly", "region"), ("cn_district_monthly", "district"),
                   ("cn_area_monthly", "area"), ("cn_fie_monthly", "region"), ("cn_commodity_monthly", "commodity"),
                   ("cn_commodity_regime_monthly", "commodity"), ("cn_partner_hs_monthly", "partner")):
        span[t] = {"distinct": c.execute(f"SELECT COUNT(DISTINCT {col}) FROM {t}").fetchone()[0]}
    return {"months": months, "coverage": coverage, "issues": issues, "counts": counts, "distinct": span,
            "all_months": [r[0] for r in c.execute(
                "SELECT DISTINCT date FROM partner_monthly WHERE country='CN' ORDER BY date")]}


def query(c, params):
    table = params.get("table", [""])[0]
    if table not in TABLES:
        raise ValueError("table not allowed")
    cols = params.get("cols", [None])[0]
    cols = cols.split(",") if cols else TABLES[table]
    for col in cols:
        if col not in TABLES[table]:
            raise ValueError("col not allowed")
    where, args = [], []
    for clause in params.get("where", [""])[0].split(";"):
        if not clause.strip():
            continue
        m = re.fullmatch(r"\s*([A-Za-z_]+)\s*(>=|<=|=)\s*(.*?)\s*", clause)
        if not m or m.group(1) not in TABLES[table]:
            raise ValueError("bad where")
        where.append(f"{m.group(1)}{m.group(2)}?")
        args.append(m.group(3))
    order = params.get("order", [""])[0]
    order = order if order and all(o.strip() in TABLES[table] for o in order.split(",")) else "1"
    sql = f"SELECT {','.join(cols)} FROM {table}" + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order}"
    return {"cols": cols, "rows": [list(r) for r in c.execute(sql, args)]}


# 页面脚本一律同源外链(无内联脚本/内联事件属性),由 CSP 钉死:库内标签来自官网抓取,即便被注入标记也无法执行脚本;
# style-src 需 'unsafe-inline'(图表与提示框使用行内 style 属性),与 tp-console 的取舍一致。index.html 另有同策略的 meta。
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D401
        pass

    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlsplit(self.path)
        if u.path == "/api/meta":
            return self._send(json.dumps(meta(connect()), ensure_ascii=False).encode(), "application/json; charset=utf-8")
        if u.path == "/api/query":
            try:
                return self._send(json.dumps(query(connect(), parse_qs(u.query)), ensure_ascii=False).encode(),
                                  "application/json; charset=utf-8")
            except ValueError as e:
                return self._send(json.dumps({"error": str(e)}).encode(), "application/json; charset=utf-8")
        name = unquote(u.path).lstrip("/") or "index.html"
        if name not in ("index.html", "app.js", "charts.js", "style.css", "zh.js", "zh_core.js", "zh_places.js", "zh_commodities.js"):
            self.send_response(404)
            self.end_headers()
            return
        path = os.path.join(HERE, name)
        ctype = "text/html; charset=utf-8" if name.endswith(".html") else "text/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8"
        with open(path, "rb") as f:
            self._send(f.read(), ctype)


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"serving {DB_PATH} on http://127.0.0.1:{PORT}/  (Ctrl-C to stop)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
