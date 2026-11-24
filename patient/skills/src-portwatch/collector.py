"""IMF PortWatch 采集器(ArcGIS REST,免 key)。

- Daily_Chokepoints_Data:海峡日度通行(船数 n_* / 吨位 capacity_*)
- Daily_Ports_Data:港口日度挂靠(portcalls_*)与进出口吨(import_*/export_*)
历史自 2019-01-01,滞后约 8-10 天;贸易吨位为 AIS 模型估算,只看相对变化。

2026-11-05 增量/回填分道(用户裁决"增量每天或每 N 天跑,每次回补缺失"):
- 增量=合并查询:监控海峡/港口各并为一个 IN 查询。实测 72 港 × 13 天窗
  合并单查 936 行/16.8s,对比旧 2 港/块 × 36 次串行请求 ≈3 分钟——瓶颈
  是服务端每请求 3~5s 处理时延(与行数无关),合并请求是唯一提速路径。
- 自愈不变式:**缺口只能是尾形**。since 锚定库内 MAX(date)-12d(非日历),
  关机 N 天自动从缺口续拉;窗口 >45 天升序切片、逐片提交、遇错即停 ⇒
  失败永远落在尾部、MAX 不虚高,下一轮 since 必然覆盖。反面判例:"跳过
  失败片继续"会制造内洞(MAX 被后续片顶高,旧洞永不回补,2026-11-03
  增量盲区根因)——悬决待办"块级失败隔离"以此设计闭环,不实现隔离。
- 层隔离:海峡层失败不拖累港口层(各层各自保尾形缺口,各自自愈)。
- 回填/新港全史仍走小块(海峡 3/块、港口 2/块):深分页(offset>1 万必挂)
  是全史场景保险;增量合并片单页 ≤~3300 行,远离危险区。
- 增量重试 8 次指数退避(≈4.2 分钟窗,跨坏节点窗口——2026-11-05 滚动故障
  实测同 URL 4 连败后成功,旧 5×线性 ~55s 窗不够跨);回填维持 5×线性。
- 网关硬错(429 配额/499 网关锁)不适用长退避(2026-11-24 用户裁决"改"):
  这两类非坏节点轮询——429 配额可被他人占满(当日实测:静默 6.5 分钟仅发
  2 个请求仍 429,直连/代理双出口同拒,读数逐次波动=他人流量),499 为网关
  锁;长退避纯浪费等待且给限流中的上游加压。_fetch_page 收到此类错误即把
  预算收缩为"按服务端 Retry-After(60s)再试 1 次,仍败即停";尾形缺口+
  12 天重叠窗的次日自愈不变(11-07 四表全 429、11-17 双层 499,次日皆自愈)。
"""
import datetime
import json
import time
import urllib.parse
import urllib.request

from . import db

BASE = ("https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
        "{service}/FeatureServer/0/query")
PAGE_SIZE = 2000
HISTORY_START = "2019-01-01"
_HEADERS = {"User-Agent": "trade-pulse/0.1 (personal research)"}
_layer_limit_cache = {}

# 增量长窗口切片:45 天 × 72 港 ≈ 3240 行 ≤ 4 页(offset ≤3000,远离
# 深分页 400/504 危险区);日常 12-13 天重叠窗自然退化为单片(=单查询)
SLICE_DAYS = 45
# 增量合并查询的失败退避(秒,7 次等待配 8 次尝试):共 ~4.2 分钟,
# 跨坏节点窗口;增量每轮仅 1~3 个请求,付得起长退避
INCREMENT_WAITS = (5, 10, 20, 40, 60, 60, 60)

# 网关硬错(ArcGIS 错误码 429/499)的收缩策略:配额被他人占满/网关锁,
# 非坏节点轮询,长退避无意义且加压上游(2026-11-24 裁决,见模块 docstring)
GATEWAY_CODES = (429, 499)
GATEWAY_RETRIES = 2  # 网关硬错总尝试上限(即首个硬错后最多再试 1 次)
GATEWAY_WAIT = 60   # 服务端错误文案明示 "Retry after 60 sec"


def _page_size(service):
    """各图层 maxRecordCount 不同(海峡 2000 / 港口 1000),动态读取。"""
    if service not in _layer_limit_cache:
        info_url = BASE.format(service=service).rsplit("/query", 1)[0] + "?f=json"
        req = urllib.request.Request(info_url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=60) as resp:
            info = json.loads(resp.read().decode("utf-8"))
        limit = info.get("maxRecordCount") or 1000
        _layer_limit_cache[service] = min(PAGE_SIZE, limit)
    return _layer_limit_cache[service]


def _fetch_page(service, where, offset, retries=5, waits=None):
    page_size = _page_size(service)
    params = {
        "where": where,
        "outFields": "*",
        # 不传 orderByFields:该图层对排序参数行为不稳定(实测间歇 400),
        # 默认按 ObjectId 顺序分页即可保证遍历完整。
        "resultRecordCount": page_size,
        "resultOffset": offset,
        "f": "json",
    }
    url = BASE.format(service=service) + "?" + urllib.parse.urlencode(params)
    last_err = None
    attempt = 0
    while attempt < retries:
        attempt += 1
        gateway = False
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=90) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if "error" in payload:
                err = payload["error"]
                if isinstance(err, dict) and err.get("code") in GATEWAY_CODES:
                    # 网关硬错:预算收缩(总尝试 ≤2,间隔取服务端 Retry-After)
                    retries = min(retries, GATEWAY_RETRIES)
                    gateway = True
                last_err = RuntimeError(f"PortWatch API 错误: {err}")
            else:
                return payload.get("features", []), \
                    payload.get("exceededTransferLimit", False)
        except Exception as e:  # noqa: BLE001 服务端偶发 400/超时,退避重试
            last_err = e
        if attempt < retries:
            # 默认线性 3*attempt(回填);增量传指数序列跨坏节点窗
            time.sleep(GATEWAY_WAIT if gateway
                       else waits[attempt - 1] if waits else attempt * 3)
    raise last_err


def _iter_rows(service, where, sleep=0.3, retries=5, waits=None):
    page_size = _page_size(service)
    offset = 0
    while True:
        features, more = _fetch_page(service, where, offset, retries, waits)
        for f in features:
            yield f["attributes"]
        if not more or len(features) < page_size:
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
    return ",".join("'{}'".format(v.replace("'", "\\'")) for v in values)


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


def collect_chokepoints(conn, names, since, merged=False):
    """海峡层。merged=True 增量合并路径(全海峡一个 IN,长窗口升序切片,
    遇错即停保尾形缺口);默认 False 为回填路径(3 海峡/块,深分页保险)。"""
    cols = ["date", "portid", "portname", "n_total", "n_container", "n_tanker",
            "n_dry_bulk", "n_roro", "n_general_cargo", "n_cargo", "capacity",
            "capacity_container", "capacity_tanker", "capacity_dry_bulk",
            "capacity_roro"]
    if not merged:
        # 分块查询控制分页深度:深 offset(>1 万)时服务端开始 504/400
        # (2026-10-21 实测,11 港 3.1 万行单查询在 offset≈11k 必挂);
        # 分块后单查询 ≤3 千行,且单块失败不拖垮已提交块
        n = 0
        for chunk in _chunks(names, 3):
            where = f"portname IN ({_quote(chunk)}) AND date >= '{since}'"
            n += db.upsert_many(conn, "chokepoints_daily", cols,
                                _pull("Daily_Chokepoints_Data", where, cols))
            conn.commit()
        return n
    return _collect_merged(conn, "Daily_Chokepoints_Data", "chokepoints_daily",
                           "portname", names, cols, cols, since, "海峡")


def collect_ports(conn, port_ids, since, merged=False):
    """港口层。merged=True 增量合并路径(全部港口一个 IN + 升序切片遇错
    即停);默认 False 为回填路径(2 港/块:单查询 ≤~5.7 千行,offset
    ≤5000 实测安全区)。"""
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
        n = 0
        for chunk in _chunks(port_ids, 2):
            where = f"portid IN ({_quote(chunk)}) AND date >= '{since}'"
            n += db.upsert_many(conn, "ports_daily", db_cols,
                                _pull("Daily_Ports_Data", where, read_keys))
            conn.commit()
        return n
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
    rows = [tuple(att.get(c) for c in cols)
            for att in _iter_rows("PortWatch_ports_database", "1=1")]
    n = db.upsert_many(conn, "ports_meta", cols, rows)
    conn.commit()
    print(f"[portwatch] 港口静态属性写入 {n} 行(全量,含未监控港)")
    return n


def run(conn, cfg, backfill=False):
    """增量或回填采集,返回各表新增行数。层内已提交片保留;任一层失败
    在收尾聚合抛出(main._safe 记日志)——失败必为尾形,次日 since=MAX-12
    重叠窗自愈。"""
    results = {"chokepoints": 0, "ports": 0}
    errs = []
    cp_last = conn.execute(
        "SELECT MAX(date) FROM chokepoints_daily").fetchone()[0]
    ports_last = conn.execute(
        "SELECT MAX(date) FROM ports_daily").fetchone()[0]

    cp_since = HISTORY_START if backfill or not cp_last else \
        _overlap_since(cp_last)
    port_since = HISTORY_START if backfill or not ports_last else \
        _overlap_since(ports_last)

    names = [c["name"] for c in cfg["chokepoints"]]
    ids = [p["id"] for p in cfg["ports"]]
    print(f"[portwatch] 海峡 since={cp_since}, 港口 since={port_since}"
          + ("(合并增量)" if not backfill else "(回填小块)"))
    merged = not backfill

    # 海峡层(层隔离:失败只留本层尾形缺口,不拖累港口层)
    try:
        # 已有海峡走增量;新加入配置的海峡需从 2019 回填(与港口同逻辑,
        # 否则新海峡只有一天历史,分位要积累数月才可用)
        existing_cp = {r[0] for r in conn.execute(
            "SELECT DISTINCT portname FROM chokepoints_daily")}
        old_cp = [nm for nm in names if nm in existing_cp]
        new_cp = [nm for nm in names if nm not in existing_cp]
        if old_cp:
            results["chokepoints"] = collect_chokepoints(
                conn, old_cp, cp_since, merged=merged)
        if new_cp:
            print(f"[portwatch] 新海峡回填({len(new_cp)} 个,自 {HISTORY_START})")
            results["chokepoints"] += collect_chokepoints(
                conn, new_cp, HISTORY_START)
        print(f"[portwatch] 海峡写入 {results['chokepoints']} 行")
    except Exception as e:  # noqa: BLE001
        errs.append(f"海峡层: {e}")
        print(f"[portwatch] 海峡层失败(已提交片保留,次日自愈): {e}")

    # 港口层(同)
    try:
        # 已有港口走增量;新加入配置的港口需从 2019 回填
        existing = {r[0] for r in conn.execute(
            "SELECT DISTINCT portid FROM ports_daily")}
        old_ids = [i for i in ids if i in existing]
        new_ids = [i for i in ids if i not in existing]
        if old_ids:
            results["ports"] = collect_ports(
                conn, old_ids, port_since, merged=merged)
        if new_ids:
            print(f"[portwatch] 新港口回填({len(new_ids)} 个,自 {HISTORY_START})")
            results["ports"] += collect_ports(conn, new_ids, HISTORY_START)
        print(f"[portwatch] 港口写入 {results['ports']} 行")
    except Exception as e:  # noqa: BLE001
        errs.append(f"港口层: {e}")
        print(f"[portwatch] 港口层失败(已提交片保留,次日自愈): {e}")

    try:
        collect_ports_meta(conn)  # 静态属性全量刷新(约 2 千行,3 页)
    except Exception as e:  # noqa: BLE001
        errs.append(f"静态表: {e}")
        print(f"[portwatch] 静态表刷新失败: {e}")

    if errs:
        raise RuntimeError("; ".join(errs))
    return results


# 增量起点回退 12 天重叠窗(2026-11-03 合入,外部审计建议):since=全表
# MAX(date)+1 会在单块失败/上游分批发布后留下"个别港中间洞且重跑永不回补"
# (2026-11-03 实案:189/193 港缺一周,手动补采 2702 行);幂等 upsert 下重叠
# 窗无副作用,还能顺带吸收上游对近两周的回溯修订。代价:每日多拉 ~13 天。
def _overlap_since(date_str, days=12):
    d = datetime.date.fromisoformat(date_str)
    return max(HISTORY_START,
               (d - datetime.timedelta(days=days)).isoformat())
