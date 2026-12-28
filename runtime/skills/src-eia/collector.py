"""美国能源信息署(EIA) Open Data API v2——实体层·全球原油供需与库存时钟（第 16 个采集器 tp.eia）。

落表：
  - eia_weekly        周度实盘序列（周五截止；周三 10:30 ET 石油周报 WPSR + 周频现货价）：
                      商业原油库存(剔 SPR)/战略石油储备(SPR)/库欣/车用汽油/馏分油库存(MBBL)、
                      炼厂开工率(%)、炼厂原油投入/原油产量/原油进口/原油出口/汽柴油表观消费(MBBL/D)、
                      WTI/Brent 原油($/BBL)与美湾汽柴油($/GAL)周均现货价（供现算 3-2-1 裂解价差与 5 年分位）
  - eia_steo          STEO 月度全球液体燃料产需、OECD 商业库存与 OPEC 产量/剩余产能/非 OPEC 产量（含未来 12-24 个月预测；百万桶/日、百万桶）
  - eia_steo_vintage  STEO 不可回补快照（双触发：月首基线 + 数值变更即追加当日 UTC 快照，镜像 src-usda/psd.py）

增量 vs 回填：backfill=False 周报仅拉最近 weekly_window_weeks 周（幂等吸收 EIA 回溯修订）、
STEO 拉最近 steo_window_months 个月；backfill=True 自 weekly_start / steo_start 起拉全史。

鉴权红线：EIA_API_KEY 仅经 HTTP `X-Api-Key` 请求头传递，绝不拼入 URL；错误文本只含 HTTP 状态码与
EIA 错误码（不含 URL/响应正文），并经 _redact_key 清洗。User-Agent 必须以 `Python-urllib/` 开头：
Akamai 边缘仅放行已知 HTTP 库前缀 UA 的带有效 Key 请求，自定义 UA（如 net.TP_UA）会被拦为
Access Denied（2026-12-21 实测；应用层确实读取 X-Api-Key，尽管官方文档称仅支持 URL 参数）。
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone

from . import db, net

ENDPOINT = "https://api.eia.gov"
API = f"{ENDPOINT}/v2"
STEO_ROUTE = "steo/data/"
PAGE = 5000                      # EIA v2 单次 JSON 响应行数上限（读 response.total 自动翻页）
_SLEEP = 0.25                    # 每请求间隔（秒）
_RETRIES = 3
_TIMEOUT = 120
_MAX_BYTES = 32 * 1024 * 1024
_UA = (f"Python-urllib/{sys.version_info.major}.{sys.version_info.minor} "
       "trade-pulse/0.1 (personal research)")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_COLS_WEEKLY = ("series_id", "week_end", "value", "unit", "fetched_at")
_COLS_STEO = ("series_id", "period", "value", "unit")


def _resolve_key():
    """仅从环境变量解析（compose 仅向 skill-runner 透传、skill_runner 仅对 eia 子进程注入）。"""
    return (os.environ.get("EIA_API_KEY") or "").strip()


def _redact_key(msg, key):
    return msg.replace(key, "[REDACTED]") if key and len(key) >= 6 and key in msg else msg


def _today():
    """快照日期取 UTC 日期（单测可 monkeypatch）。"""
    return datetime.now(timezone.utc).date()


def _shift_ym(ym, delta):
    y, m = int(ym[:4]), int(ym[5:7]) + delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def build_url(path, params):
    """构造请求 URL：永不含 Key（Key 仅走 X-Api-Key 请求头）。"""
    return f"{API}/{path}?{urllib.parse.urlencode(params, doseq=True)}"


def _headers(key):
    return {"User-Agent": _UA, "X-Api-Key": key, "Accept": "application/json"}


def _http_error(e, key):
    """HTTPError → 仅含状态码与 EIA 错误码的可读错误（不含 URL / 响应正文 / 密钥）。"""
    err, is_json = "", False
    try:
        body = e.read().decode("utf-8", "replace")
        is_json = body.lstrip().startswith("{")
        parsed = json.loads(body) if is_json else {}
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            err = str(parsed["error"].get("code") or "")
    except Exception:  # noqa: BLE001 读Body 失败不影响错误上报
        pass
    if not is_json and e.code == 403:
        return _redact_key("EIA HTTP 403(非 JSON 响应,疑边缘风控拦截:UA 须为 Python-urllib/ 前缀)", key)
    return _redact_key(f"EIA HTTP {e.code}{f' {err}' if err else ''}", key)


def _get(path, params, key):
    """GET 一次 API 调用并返回 response 字典；任何异常转为不含 URL 的 RuntimeError。"""
    url = build_url(path, params)
    try:
        raw = net.fetch(url, headers=_headers(key), timeout=_TIMEOUT, retries=_RETRIES,
                        backoff=3, max_bytes=_MAX_BYTES)
    except urllib.error.HTTPError as e:
        raise RuntimeError(_http_error(e, key)) from None
    except Exception as e:  # noqa: BLE001 网络抖动/超时/截断
        raise RuntimeError(_redact_key(f"{type(e).__name__}: {e}", key)) from None
    try:
        payload = json.loads(raw)
    except ValueError:
        raise RuntimeError("EIA 响应非 JSON(疑边缘风控拦截或网关异常)") from None
    if not isinstance(payload, dict):
        raise RuntimeError("EIA 响应顶层不是 JSON 对象")
    if payload.get("error"):
        err = payload["error"].get("code") if isinstance(payload["error"], dict) else str(payload["error"])
        raise RuntimeError(_redact_key(f"EIA API 错误 {err}", key))
    resp = payload.get("response")
    if not isinstance(resp, dict):
        raise RuntimeError("EIA 响应缺 response 字段")
    return resp


def fetch_series(path, facet_key, series_id, key, *, start=None, frequency=None):
    """按 period 升序分页拉全单序列。

    EIA 默认排序非时间序（实测首尾期次乱序），必须显式 sort[0]=period asc 才能安全 offset 翻页；
    读 response.total 判断是否还有下一页；多频路由（如 petroleum/pri/spt/data/）须显式传 frequency。
    """
    rows, offset, total = [], 0, 0
    while True:
        params = {f"facets[{facet_key}][]": series_id, "data[]": "value",
                  "sort[0][column]": "period", "sort[0][direction]": "asc",
                  "length": PAGE, "offset": offset}
        if frequency:
            params["frequency"] = frequency
        if start:
            params["start"] = start
        resp = _get(path, params, key)
        page = resp.get("data")
        if not isinstance(page, list):
            raise RuntimeError("EIA 响应 data 非列表")
        rows.extend(r for r in page if isinstance(r, dict))
        try:
            total = int(resp.get("total") or 0)
        except (TypeError, ValueError):
            total = 0
        offset += len(page)
        if not page or offset >= total or len(page) < PAGE:
            break
        time.sleep(_SLEEP)
    return rows


def _to_float(v):
    if v is None or (isinstance(v, str) and v.strip().upper() in ("", "NA", "N/A", "(NA)")):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def parse_rows(rows, series_id, *, monthly=False, expected_unit=None):
    """API 行 → [(period, value, unit)]；校验 period 形态，并守卫单位口径（单位漂移即抛错拒写）。"""
    pat = _MONTH_RE if monthly else _DAY_RE
    out, units = [], set()
    for r in rows:
        period = str(r.get("period") or "")
        if not pat.match(period):
            continue
        unit = str(r.get("units") if r.get("units") is not None else (r.get("unit") or "")).strip()
        value = _to_float(r.get("value"))
        if value is not None:
            units.add(unit)
        out.append((period, value, unit or expected_unit or ""))
    if expected_unit and units and units != {expected_unit}:
        raise ValueError(f"{series_id} 返回单位 {sorted(units)} 与预期 {expected_unit} 不符,拒写")
    return out


def steo_snapshot(conn, today):
    """eia_steo 双触发快照归档（复刻 psd._monthly_snapshot）：月首基线 + 检测到数值变更追加当日快照。"""
    if not conn.execute("SELECT COUNT(*) FROM eia_steo").fetchone()[0]:
        return False
    latest = conn.execute("SELECT MAX(snapshot_date) FROM eia_steo_vintage").fetchone()[0]
    if latest == today:
        return False
    reason = "月度基线(每月首采)"
    if latest and latest[:7] == today[:7]:
        # 本月已有快照:与当前 eia_steo 逐行比对(缺行 / 空值错位 / |Δ|>1e-4),无差异则不归档
        n_diff = conn.execute(
            "SELECT COUNT(*) FROM eia_steo a LEFT JOIN eia_steo_vintage v "
            "ON v.snapshot_date=? AND v.series_id=a.series_id AND v.period=a.period "
            "WHERE v.series_id IS NULL OR (a.value IS NULL) <> (v.value IS NULL) "
            "OR ABS(a.value - v.value) > 1e-4",
            (latest,)).fetchone()[0]
        if not n_diff:
            return False
        reason = f"检测到数值变更({n_diff} 行异于 {latest})"
    conn.execute(
        "INSERT OR REPLACE INTO eia_steo_vintage "
        "SELECT ?, series_id, period, value, unit FROM eia_steo", (today,))
    n = conn.execute("SELECT COUNT(*) FROM eia_steo_vintage WHERE snapshot_date=?",
                     (today,)).fetchone()[0]
    print(f"[eia] STEO 修订快照归档 {today}({reason}):{n} 行 → eia_steo_vintage")
    return True


def run(conn, cfg, backfill=False):
    conf = cfg.get("eia") or {}
    key = _resolve_key()
    if not key:
        # 中性跳过措辞：不得含 skill_runner 静默失败标记（未配 Key 属预期降级而非故障）
        print("[eia] 未配置 EIA_API_KEY，本次跳过采集")
        return 0
    today = _today()
    wk_weeks = max(1, int(conf.get("weekly_window_weeks", 16)))
    st_months = max(1, int(conf.get("steo_window_months", 36)))
    wk_start = str(conf.get("weekly_start", "2016-01-01"))
    steo_start = str(conf.get("steo_start", "2021-01"))
    if not backfill:
        wk_start = (today - timedelta(weeks=wk_weeks + 2)).isoformat()
        steo_start = _shift_ym(today.strftime("%Y-%m"), -(st_months - 1))
    # start 语义(2026-12 实测): 周报为含当日的日期下界; STEO 的 'YYYY-MM' 含该月
    steo_param = steo_start
    fetched_at = time.strftime("%Y-%m-%d %H:%M:%S")
    errors, n_week, n_steo, steo_ok = [], 0, 0, True

    for e in conf.get("weekly", []):
        sid = str(e.get("id") or "")
        try:
            rows = fetch_series(str(e.get("route") or ""), "series", sid, key,
                                start=wk_start, frequency=e.get("frequency"))
            parsed = parse_rows(rows, sid, expected_unit=e.get("unit"))
            n_week += db.upsert_many(conn, "eia_weekly", _COLS_WEEKLY,
                                     [(sid, p, v, u, fetched_at) for p, v, u in parsed])
            conn.commit()
            print(f"[eia] 周报 {sid}({e.get('name', '')}) 写入 {len(parsed)} 条"
                  f"(至 {parsed[-1][0] if parsed else '—'})")
        except Exception as exc:  # noqa: BLE001 单序列隔离:记错续跑,收口统一抛出
            errors.append(_redact_key(f"{sid}: {exc}", key))
        time.sleep(_SLEEP)

    for e in conf.get("steo", []):
        sid = str(e.get("id") or "")
        try:
            rows = fetch_series(STEO_ROUTE, "seriesId", sid, key, start=steo_param)
            parsed = parse_rows(rows, sid, monthly=True, expected_unit=e.get("unit"))
            n_steo += db.upsert_many(conn, "eia_steo", _COLS_STEO,
                                     [(sid, p, v, u) for p, v, u in parsed])
            conn.commit()
            print(f"[eia] STEO {sid}({e.get('name', '')}) 写入 {len(parsed)} 条"
                  f"(至 {parsed[-1][0] if parsed else '—'})")
        except Exception as exc:  # noqa: BLE001
            steo_ok = False
            errors.append(_redact_key(f"{sid}: {exc}", key))
        time.sleep(_SLEEP)

    if steo_ok:
        # 任一 STEO 序列拉取异常即不落快照,避免半份快照污染修订考古
        steo_snapshot(conn, today.isoformat())
        conn.commit()
    print(f"[eia] 写入 周报 {n_week} 行 + STEO {n_steo} 行"
          f"({'回填' if backfill else '增量'} 窗口 周报≥{wk_start} / STEO≥{steo_start})")
    if errors:
        raise RuntimeError("EIA 部分序列异常: " + "; ".join(errors)[:1200])
    return n_week + n_steo
