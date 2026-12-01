"""IMF PortWatch Monthly_TradeNow：国别月度 AIS 贸易物量（吨口径）。

月度发布（滞后约 3-4 周），全量幂等写入 wto_monthly（TN_ 前缀），
复用 portwatch 的 ArcGIS 分页与重试基础设施。
"""
from . import db, portwatch

# config metric 键 → Monthly_TradeNow 字段
METRIC_FIELD = {"imp_dry": "ais_import_dry_bulk",
                "exp_dry": "ais_export_dry_bulk",
                "imp_box": "ais_import_container",
                "exp_box": "ais_export_container"}


def run(conn, cfg):
    entries = cfg.get("tradenow", [])
    if not entries:
        return 0
    isos = sorted({e["iso3"] for e in entries})
    where = f"ISO3 IN ({portwatch._quote(isos)})"
    by_iso = {iso: [] for iso in isos}
    for att in portwatch._iter_rows("Monthly_TradeNow", where):
        iso = att.get("ISO3")
        if iso in by_iso and att.get("date"):
            by_iso[iso].append(att)
    rows = []
    for e in entries:
        field = METRIC_FIELD[e["metric"]]
        for att in by_iso[e["iso3"]]:
            v = att.get(field)
            if v is not None:
                rows.append((e["id"], att["date"][:7], v))
    n = db.upsert_many(conn, "wto_monthly",
                       ["series_id", "date", "value"], rows)
    conn.commit()
    print(f"[tradenow] 写入 {n} 行({len(entries)} 序列 × 2019 起月度)")
    return n
