"""IMF PortWatch 采集器（ArcGIS REST，免 Key）。

- Daily_Chokepoints_Data：海峡日度通行（chokepoints_daily）
- Daily_Ports_Data：港口日度挂靠与进出口吞吐（ports_daily）
- PortWatch_ports_database：全球港口静态属性（ports_meta）

增量采用合并 IN 查询 + 12 天重叠窗 + 升序切片遇错即停（确保缺口始终在尾部、次日自愈）；
全史回填采用小块分页以规避深分页 offset > 10000 触发 HTTP 400。
海峡、港口与静态属性三层隔离；429/499 网关硬拒绝按 Retry-After 最多重试 1 次即停。
"""
import datetime
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import db, net

BASE = ("https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
        "{service}/FeatureServer/0/query")
PAGE_SIZE = 2000
HISTORY_START = "2019-01-01"
_HEADERS = {"User-Agent": net.TP_UA}
_layer_limit_cache = {}

# 增量长窗口切片上限（天），控制单查页数远离深分页上限
SLICE_DAYS = 45
# 增量查询指数退避序列（秒，配 8 次尝试）
INCREMENT_WAITS = (5, 10, 20, 40, 60, 60, 60)

# 网关硬错（429 配额 / 499 网关锁）收缩重试策略
GATEWAY_CODES = (429, 499)
GATEWAY_RETRIES = 2
GATEWAY_WAIT = 60


def _page_size(service):
    """各图层 maxRecordCount 不同(海峡 2000 / 港口 1000),动态读取。"""
    if service not in _layer_limit_cache:
        info_url = BASE.format(service=service).rsplit("/query", 1)[0] + "?f=json"
        try:
            req = urllib.request.Request(info_url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=60) as resp:
                info = json.loads(resp.read().decode("utf-8"))
        except Exception:  # noqa: BLE001 元数据抖动回退默认页大小，不绕过 _fetch_page 重试
            return 1000
        limit = info.get("maxRecordCount") if isinstance(info, dict) else None
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            return 1000
        _layer_limit_cache[service] = min(PAGE_SIZE, limit)
    return _layer_limit_cache[service]


def _fetch_page(service, where, offset, retries=5, waits=None):
    page_size = _page_size(service)
    params = {
        "where": where,
        "outFields": "*",
        # 不传 orderByFields，默认按 ObjectId 顺序分页遍历
        "resultRecordCount": page_size,
        "resultOffset": offset,
        "f": "json",
    }
    url = BASE.format(service=service) + "?" + urllib.parse.urlencode(params)
    last_err = None
    attempt = 0
    while attempt < retries:
        attempt += 1
        gw_wait = None
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=90) as resp:
                retry_after = resp.headers.get("Retry-After") if resp.headers else None
                payload = json.loads(resp.read().decode("utf-8"))
            if "error" in payload:
                err = payload["error"]
                if isinstance(err, dict) and err.get("code") in GATEWAY_CODES:
                    # 网关硬错:预算收缩(总尝试 ≤2,间隔优先取服务端 Retry-After)
                    retries = min(retries, GATEWAY_RETRIES)
                    try:
                        gw_wait = max(5, min(120, int(retry_after)))
                    except (TypeError, ValueError):
                        gw_wait = GATEWAY_WAIT
                last_err = RuntimeError(f"PortWatch API 错误: {err}")
            else:
                return payload.get("features", []), \
                    payload.get("exceededTransferLimit", False)
        except urllib.error.HTTPError as e:
            if e.code == 403:
                raise
            if e.code == 429:
                retries = min(retries, GATEWAY_RETRIES)
                ra = e.headers.get("Retry-After") if e.headers else None
                try:
                    gw_wait = max(5, min(120, int(ra)))
                except (TypeError, ValueError):
                    gw_wait = GATEWAY_WAIT
            last_err = e
        except Exception as e:  # noqa: BLE001 服务端偶发 400/超时,退避重试
            last_err = e
        if attempt < retries:
            # 默认线性 3*attempt(回填);增量传指数序列跨坏节点窗
            time.sleep(gw_wait if gw_wait is not None
                       else waits[attempt - 1] if waits else attempt * 3)
    raise last_err


def _iter_rows(service, where, sleep=0.3, retries=5, waits=None):
    _page_size(service)
    offset = 0
    while True:
        features, more = _fetch_page(service, where, offset, retries, waits)
        for f in features:
            yield f["attributes"]
        if not more or not features:
            return
        offset += len(features)
        time.sleep(sleep)


def _pull(service, where, cols, retries=5, waits=None):
    """一次 where 查询 → 行元组列表(海峡/港口两采集函数共用)。"""
    return [tuple(att.get(c) for c in cols)
            for att in _iter_rows(service, where, retries=retries, waits=waits)]


def _slices(since, max_days=SLICE_DAYS):
    """[since, 今日] 升序切 ≤max_days 片;末片不设上界(吃上游最新发布
    与回溯修订)。窗口 ≤45 天时退化为单开区间片(= 单查询语义)。"""
    s = datetime.date.fromisoformat(since)
    today = datetime.date.today()
    if s >= today:
        return [(since, None)]
    out = []
    while True:
        end = min(s + datetime.timedelta(days=max_days - 1), today)
        out.append((s.isoformat(), None if end >= today else end.isoformat()))
        if end >= today:
            return out
        s = end + datetime.timedelta(days=1)


def _quote(values):
    return ",".join("'{}'".format(v.replace("'", "''")) for v in values)


def _chunks(xs, size):
    for i in range(0, len(xs), size):
        yield xs[i:i + size]


def _collect_merged(conn, service, table, id_col, ids, read_keys, db_cols,
                    since, label):
    """增量合并公共路径:全目标一个 IN + 长窗口升序切片,遇错即停保尾形缺口。"""
    pieces = _slices(since)
    if len(pieces) > 1:
        print(f"[portwatch] {label}窗口 {since} 超 {SLICE_DAYS} 天,升序切 {len(pieces)} 片")
    n = 0
    quoted = _quote(ids)
    for lo, hi in pieces:
        where = (f"{id_col} IN ({quoted}) AND date >= '{lo}'"
                 + ("" if hi is None else f" AND date <= '{hi}'"))
        n += db.upsert_many(conn, table, db_cols,
                            _pull(service, where, read_keys,
                                  retries=8, waits=INCREMENT_WAITS))
        conn.commit()
    return n


def _collect_chunked(conn, service, table, id_col, ids, read_keys, db_cols,
                     since, chunk_size):
    """分块查询控制单查分页深度，避免深分页触发 400/504（海峡/港口回填共用）。"""
    n = 0
    for chunk in _chunks(ids, chunk_size):
        where = f"{id_col} IN ({_quote(chunk)}) AND date >= '{since}'"
        n += db.upsert_many(conn, table, db_cols, _pull(service, where, read_keys))
        conn.commit()
    return n


def collect_chokepoints(conn, names, since, merged=False):
    """海峡层。merged=True 增量合并路径(全海峡一个 IN,长窗口升序切片,
    遇错即停保尾形缺口);默认 False 为回填路径(3 海峡/块,深分页保险)。"""
    cols = ["date", "portid", "portname", "n_total", "n_container", "n_tanker",
            "n_dry_bulk", "n_roro", "n_general_cargo", "n_cargo", "capacity",
            "capacity_container", "capacity_tanker", "capacity_dry_bulk",
            "capacity_roro"]
    if not merged:
        return _collect_chunked(conn, "Daily_Chokepoints_Data", "chokepoints_daily",
                                "portname", names, cols, cols, since, 3)
    return _collect_merged(conn, "Daily_Chokepoints_Data", "chokepoints_daily",
                           "portname", names, cols, cols, since, "海峡")


def collect_ports(conn, port_ids, since, merged=False):
    """港口层采集：merged=True 走合并增量，False 走 2 港/块回填。"""
    # API 返回字段名 → 落库列名(import/export 是 SQL 关键字,落库改列名)
    field_map = [
        ("date", "date"), ("portid", "portid"), ("portname", "portname"),
        ("country", "country"),
        ("portcalls", "portcalls"),
        ("portcalls_container", "portcalls_container"),
        ("portcalls_dry_bulk", "portcalls_dry_bulk"),
        ("portcalls_tanker", "portcalls_tanker"),
        ("portcalls_roro", "portcalls_roro"),
        ("import", "import_total"), ("export", "export_total"),
        ("import_dry_bulk", "imports_dry_bulk"),
        ("export_dry_bulk", "exports_dry_bulk"),
        ("import_roro", "imports_roro"), ("export_roro", "exports_roro"),
    ]
    read_keys = [k for k, _ in field_map]
    db_cols = [c for _, c in field_map]
    if not merged:
        return _collect_chunked(conn, "Daily_Ports_Data", "ports_daily",
                                "portid", port_ids, read_keys, db_cols, since, 2)
    return _collect_merged(conn, "Daily_Ports_Data", "ports_daily",
                           "portid", port_ids, read_keys, db_cols, since, "港口")


def collect_ports_meta(conn):
    """PortWatch_ports_database 全量静态属性(约 2065 港):行业结构、
    船型船舶数、占该国海运进/出口份额(百分比)。全量入库后,
    加新港查 portid 本地 SQL 即可,无需再打 API。"""
    cols = ["portid", "portname", "country", "ISO3", "lat", "lon",
            "vessel_count_total", "vessel_count_dry_bulk",
            "industry_top1", "industry_top2", "industry_top3",
            "share_country_maritime_import", "share_country_maritime_export",
            "LOCODE"]
    rows = _pull("PortWatch_ports_database", "1=1", cols)
    n = db.upsert_many(conn, "ports_meta", cols, rows)
    conn.commit()
    print(f"[portwatch] 港口静态属性写入 {n} 行(全量,含未监控港)")
    return n


def _run_layer(conn, label, table, key_col, all_keys, since, merged, collect_fn):
    """单层增量/新项回填公共路径（已有目标走增量，新配目标自 2019 回填）。"""
    existing = {r[0] for r in conn.execute(f"SELECT DISTINCT {key_col} FROM {table}")}
    old_keys = [k for k in all_keys if k in existing]
    new_keys = [k for k in all_keys if k not in existing]
    n = collect_fn(conn, old_keys, since, merged=merged) if old_keys else 0
    if new_keys:
        print(f"[portwatch] 新{label}回填({len(new_keys)} 个,自 {HISTORY_START})")
        n += collect_fn(conn, new_keys, HISTORY_START)
    print(f"[portwatch] {label}写入 {n} 行")
    return n


def run(conn, cfg, backfill=False):
    """增量或回填采集,返回各表新增行数。层内已提交片保留;任一层失败
    在收尾聚合抛出——失败必为尾形,次日 since=MAX-12 重叠窗自愈。"""
    results = {"chokepoints": 0, "ports": 0}
    errs = []
    cp_last = conn.execute(
        "SELECT MAX(date) FROM chokepoints_daily").fetchone()[0]
    ports_last = conn.execute(
        "SELECT MAX(date) FROM ports_daily").fetchone()[0]

    cp_since = HISTORY_START if backfill or not cp_last else _overlap_since(cp_last)
    port_since = HISTORY_START if backfill or not ports_last else _overlap_since(ports_last)

    names = [c["name"] for c in cfg["chokepoints"]]
    ids = [p["id"] for p in cfg["ports"]]
    print(f"[portwatch] 海峡 since={cp_since}, 港口 since={port_since}"
          + ("(合并增量)" if not backfill else "(回填小块)"))
    merged = not backfill

    for res_key, label, table, key_col, keys, since, fn in (
        ("chokepoints", "海峡", "chokepoints_daily", "portname", names, cp_since, collect_chokepoints),
        ("ports", "港口", "ports_daily", "portid", ids, port_since, collect_ports),
    ):
        try:
            results[res_key] = _run_layer(conn, label, table, key_col, keys, since, merged, fn)
        except Exception as e:  # noqa: BLE001 层隔离：单层失败不拖累另一层
            errs.append(f"{label}层: {e}")
            print(f"[portwatch] {label}层失败(已提交片保留,次日自愈): {e}")

    has_meta = bool(conn.execute("SELECT 1 FROM ports_meta LIMIT 1").fetchone())
    if backfill or not has_meta:
        try:
            collect_ports_meta(conn)  # 空表或回填时全量刷新（约 2 千行,3 页）
        except Exception as e:  # noqa: BLE001
            errs.append(f"静态表: {e}")
            print(f"[portwatch] 静态表刷新失败: {e}")

    if errs:
        raise RuntimeError("; ".join(errs))
    return results


# 增量起点回退 12 天重叠窗，保障幂等补漏并吸收上游近期修订
def _overlap_since(date_str, days=12):
    d = datetime.date.fromisoformat(date_str)
    return max(HISTORY_START,
               (d - datetime.timedelta(days=days)).isoformat())
