"""台湾证交所(TWSE)公开资讯观测站月营收——实体层·上市/上柜全市场月度营收面板。

从旧版静态入口 https://mopsov.twse.com.tw/nas/t21/{sii|otc}/t21sc03_{民国年}_{月}_{0|1}.html
抓取 上市公司(sii)/上柜公司(otc) × 本国(0)/外国企业 KY(1) 共 4 页月营收表(t21sc03，cp950)，
按『產業別：』分节清洗为统一 17 列面板，整月原子写入 tw_revenue_monthly：
任一页失败或为『查無資料』空页(即未发布)则整月不落库，避免缺页拉低赛道聚合营收。
法定次月 10 日前申报：增量=最近 6 个月窗口内缺月 + 近 refresh_months 个月回刷(吸收迟到申报/修订)，
backfill=起始月起全量幂等覆盖(INSERT OR REPLACE)。
"""
import datetime
import html as htmllib
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import db, net, parse

ENDPOINT = "https://mopsov.twse.com.tw"
# (路径段, 申报端点序号, 市场标签, 注册地标签)
_PAGES = (
    ("sii", 0, "TWSE", "domestic"),
    ("sii", 1, "TWSE", "ky"),
    ("otc", 0, "TPEX", "domestic"),
    ("otc", 1, "TPEX", "ky"),
)
_SLEEP = 0.6
_MAX_BYTES = 8 * 1024 * 1024
_MIN_ROWS = 1000              # 单月全市场约 1800-2000 行，显著偏低即视为解析异常
_NO_VALUE = ("", "-", "不適用", "N/A")       # 数值空值 → 0 / NULL
_NO_REMARK = ("", "-", "無", "无")           # 视为无备注(has_remark=0)；『不適用』仅是数值空值，仍算有备注
_STRIP_PAREN = re.compile(r"（.*?）|\(.*?\)")
_TR_RE = re.compile(r"<tr[^>]*>.*?</tr>", re.S | re.I)
_TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_CODE_RE = re.compile(r"\d{4,6}")

_DDL = """CREATE TABLE IF NOT EXISTS tw_revenue_monthly(
  year_month TEXT NOT NULL, market TEXT NOT NULL, registration TEXT NOT NULL,
  code TEXT NOT NULL, name TEXT, industry TEXT,
  rev_current INTEGER, rev_prev_month INTEGER, rev_prev_year_month INTEGER,
  mom_pct REAL, yoy_pct REAL, rev_cum INTEGER, rev_cum_prev_year INTEGER, cum_yoy_pct REAL,
  remark TEXT, has_remark INTEGER, fetched_at TEXT,
  PRIMARY KEY(year_month, market, registration, code));"""

_COLUMNS = ("year_month", "market", "registration", "code", "name", "industry",
            "rev_current", "rev_prev_month", "rev_prev_year_month", "mom_pct", "yoy_pct",
            "rev_cum", "rev_cum_prev_year", "cum_yoy_pct", "remark", "has_remark", "fetched_at")


def ensure_table(conn):
    """幂等建表（单测或独立调用时兜底，日常运行由 kernel/db.py ensure_schema 统一建表）。"""
    conn.execute(_DDL)


def latest_published_ym(today=None):
    """最新已发布期：法定次月 10 日前申报，今天 ≥11 日取上月，否则保守取前两个月。"""
    today = today or datetime.date.today()
    return parse.shift_ym(today.strftime("%Y-%m"), -1 if today.day >= 11 else -2)


def _page_url(date_m, mkt_path, reg_idx):
    """YYYY-MM → 民国年/月拼出的静态页直链（月份不补零，与源站一致）。"""
    roc_y, m = int(date_m[:4]) - 1911, int(date_m[5:7])
    return f"{ENDPOINT}/nas/t21/{mkt_path}/t21sc03_{roc_y}_{m}_{reg_idx}.html"


def _norm_text(s):
    s = htmllib.unescape(s).replace("\xa0", " ")
    return _WS_RE.sub(" ", unicodedata.normalize("NFKC", s)).strip()


def _clean_cell(raw):
    return _norm_text(_TAG_RE.sub("", raw))


def _num_text(raw):
    return _clean_cell(raw).replace(",", "")


def _to_int(raw):
    s = _num_text(raw)
    if s in _NO_VALUE:
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def _to_float(raw):
    s = _num_text(raw)
    if s in _NO_VALUE:
        return None                      # SQLite 无 NaN：源站空值统一落 NULL
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v == v else None


def parse_t21_html(raw, date_m, market, registration):
    """单页 HTML(cp950 字节) → 行元组列表；数据行=恰 11 格且首列为 4-6 位公司代号，同页按代号去重。"""
    doc = raw.decode("cp950", errors="replace")
    fetched_at = time.strftime("%Y-%m-%d %H:%M:%S")
    rows, seen = [], set()
    for section in re.split(r"產業別：", doc)[1:]:
        industry = _STRIP_PAREN.sub("", _clean_cell(section.split("<", 1)[0]))
        for tr in _TR_RE.findall(section):
            tds = _TD_RE.findall(tr)
            if len(tds) != 11:
                continue
            code = _clean_cell(tds[0])
            if not _CODE_RE.fullmatch(code) or code in seen:
                continue
            seen.add(code)
            rem = _clean_cell(tds[10])
            rows.append((
                date_m, market, registration, code, _clean_cell(tds[1]), industry,
                _to_int(tds[2]), _to_int(tds[3]), _to_int(tds[4]),
                _to_float(tds[5]), _to_float(tds[6]),
                _to_int(tds[7]), _to_int(tds[8]), _to_float(tds[9]),
                rem or "-", int(rem not in _NO_REMARK), fetched_at,
            ))
    return rows


def fetch_month(date_m):
    """抓单月 4 页 → (rows, 空页标签, 错误列表)；任一页空/失败/行数异常即 rows 为空(整月原子)。"""
    rows, empty, errors = [], [], []
    for mkt_path, reg_idx, market, registration in _PAGES:
        label = f"{mkt_path}_{reg_idx}"
        try:
            raw = net.fetch(_page_url(date_m, mkt_path, reg_idx), binary=True,
                            timeout=60, retries=3, backoff=2, max_bytes=_MAX_BYTES)
            got = parse_t21_html(raw, date_m, market, registration)
            if got:
                rows.extend(got)
            else:
                empty.append(label)
        except Exception as e:  # noqa: BLE001 单页失败不中断其余页，整月由调用方原子裁决
            errors.append(f"{label} {type(e).__name__}: {e}")
        net.polite_sleep(_SLEEP)
    if empty or errors:
        return (), tuple(empty), tuple(errors)
    if len(rows) < _MIN_ROWS:
        return (), (), (f"4 页合计仅 {len(rows)} 行(<{_MIN_ROWS})，疑解析异常",)
    return rows, (), ()


_RECENT_WINDOW = 6   # 增量补全窗口(月)：历史已由迁移/回填写全，超窗缺月只经 backfill 手工补


def _plan_months(conn, start, latest, refresh, backfill):
    """待抓月份：backfill=起始月起全量；增量=最近 _RECENT_WINDOW 个月内的缺月 + 最近 refresh 个月回刷。

    增量窗口收窄的原因：全量历史(2016-01 起)已随生产库迁移就位，日常增量无需为远古缺月
    触发整段补抓；窗口外若真出现缺月(如库被截断)，用 backfill=True 显式全量修复。
    """
    span = parse.month_range(start, latest)
    if backfill:
        return span
    span = span[-_RECENT_WINDOW:]
    if not span:
        return []
    have = {r[0] for r in conn.execute(
        "SELECT DISTINCT year_month FROM tw_revenue_monthly WHERE year_month BETWEEN ? AND ?",
        (span[0], latest))}
    recent = set(span[-refresh:]) if refresh > 0 else set()
    return [ym for ym in span if ym not in have or ym in recent]


def run(conn, cfg, backfill=False):
    conf = cfg.get("twse") or {}
    start = conf.get("start", "2016-01")
    refresh = int(conf.get("refresh_months", 3))
    workers = max(1, min(int(conf.get("workers", 4)), 8))
    ensure_table(conn)
    latest = latest_published_ym()
    want = _plan_months(conn, start, latest, refresh, backfill)
    if not want:
        print(f"[twse] 本地已连续至 {latest}，无需抓取")
        return 0
    print(f"[twse] 目标 {len(want)} 期({want[0]} ~ {want[-1]}；最新可发布期 {latest}，并发 {workers})")
    done, empty, failed = 0, [], []
    # 抓取按月并发(每页间礼貌休眠)，SQLite 连接仅主线程写、逐月提交，中断后重跑幂等续采
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_month, ym): ym for ym in want}
        for fut in as_completed(futs):
            ym = futs[fut]
            rows, emp, errs = fut.result()
            if emp:
                empty.append(ym)
            if errs:
                failed.append(ym)
                print(f"[twse] {ym} 失败: {'; '.join(errs)}")
            if rows:
                # 整月 4 页校验全部通过后，单事务内原子替换当月全量，避免上柜转上市回刷遗留旧市场行
                with conn:
                    conn.execute("DELETE FROM tw_revenue_monthly WHERE year_month=?", (ym,))
                    db.upsert_many(conn, "tw_revenue_monthly", _COLUMNS, rows)
                done += 1
    print(f"[twse] 处理 {done} 期(目标 {len(want)} 个)")
    if empty:
        print(f"[twse] 未发布 {len(empty)} 期(源站『查無資料』空页，待后续重跑): {', '.join(sorted(empty))}")
    if failed:
        print(f"[twse] 失败 {len(failed)} 期(重跑幂等续采): {', '.join(sorted(failed))}")
    return done
