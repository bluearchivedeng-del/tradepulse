"""IEA《Oil Market Report》/ OPEC《Monthly Oil Market Report》月报原文留档
（第 17、18 个采集器 iea_omr / opec_momr：同一实现、两个入口 run_iea_omr / run_opec_momr）。

职责边界（与 src-vietnam/fast.py 相同的「纯抓取与原文留档」范式）：
  - 本采集器在无模型密钥的 skill-runner 容器内运行，只负责把一期月报的去脚本正文写入
    text_archive(source='iea_omr'|'opec_momr', item_key=报告期号 YYYY-MM)；
  - 供需数值的语义提取、引文/量级守门与落表 oil_balance_snapshot 由独立技能 tp-extract 完成，
    三机构跨源对照守门由 tp-verify 完成。

两条取数通道（同一留档出口，按原文 text_sha256 去重）：
  1. 投喂箱（首选，确定性）：runtime/data/inbox/oil/<source>-<YYYY-MM>.<txt|html|htm|md>。
     两个源站都在 Cloudflare 人机验证之后，脚本无法通过；人工在浏览器读到的页面正文存成文件
     投入投喂箱即可，下一次运行自动归档并触发 tp-extract 提取。
  2. HTTP（巡检日单次尝试）：到了发布日（每月 release_from_day 起）且该期尚未留档时，逢周一/周四
     以如实 UA 请求一次。被源站拦截（Cloudflare 挑战页 / 403）属预期降级——打印中性提示跳过，
     不伪装浏览器、不点击验证控件、不经第三方代理绕过；超时、5xx 等其它异常照常抛出记入失败记忆。

期号口径：report_month = 发布月（IEA「Oil Market Report - December 2026」→ 2026-12）；
期号与日期严格校验形态，不截断、不补救。文件名不合规的投喂文件一律忽略，不猜期号。
"""
import hashlib
import re
import time
import urllib.error
from datetime import datetime, timezone

from . import db, net, parse

SOURCES = {
    "iea_omr": {
        "label": "IEA OMR",
        "title": "Oil Market Report",
        # 实测页面：https://www.iea.org/reports/oil-market-report-december-2026
        "url": "https://www.iea.org/reports/oil-market-report-{month}-{year}",
    },
    "opec_momr": {
        "label": "OPEC MOMR",
        "title": "Monthly Oil Market Report",
        # 实测入口：opec.org 首页「Monthly Oil Market Report」链接
        "url": "https://www.opec.org/monthly-oil-market-report.html",
    },
}
_MONTHS_EN = ("january", "february", "march", "april", "may", "june", "july",
              "august", "september", "october", "november", "december")
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_FILE_RE = re.compile(
    r"^(iea_omr|opec_momr)-(\d{4}-(?:0[1-9]|1[0-2]))\.(?:txt|html|htm|md)$", re.I)
_CHALLENGE_RE = re.compile(
    r"Just a moment\.\.\.|Performing security verification|cf-chl|challenge-platform"
    r"|Attention Required! \| Cloudflare|Checking your browser", re.I)
_DEFAULT_RELEASE_FROM_DAY = 10            # 两份月报通常在每月 10-15 日发布
_PROBE_WEEKDAYS = (0, 3)                  # HTTP 巡检日（周一/周四），其余日子不请求源站
_MAX_BYTES = 2 * 1024 * 1024
_UA_HEADERS = {"User-Agent": net.TP_UA, "Accept": "text/html,*/*;q=0.8"}


def _today():
    """巡检日期取 UTC 日期（单测可 monkeypatch）。"""
    return datetime.now(timezone.utc).date()


def _iso_month(s):
    """报告期号须为严格的 YYYY-MM(01–12)。"""
    s = str(s)
    return s if _MONTH_RE.match(s) else None


def _iso_date(s):
    """日期须为严格 10 位 ISO(YYYY-MM-DD)。"""
    s = str(s)
    if len(s) != 10:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def _shift_ym(ym, delta):
    y, m = int(ym[:4]), int(ym[5:7]) + delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def report_url(source, month):
    """一期月报的规范页面地址（投喂留档的来源链接；OPEC 为月报入口页）。"""
    conf = SOURCES[source]
    if "{month}" in conf["url"]:
        return conf["url"].format(month=_MONTHS_EN[int(month[5:7]) - 1], year=int(month[:4]))
    return conf["url"]


def release_from_day(cfg, source):
    raw = (cfg.get("oil_reports") or {}).get("release_from_day")
    try:
        day = int((raw or {}).get(source, _DEFAULT_RELEASE_FROM_DAY))
    except (TypeError, ValueError):
        day = _DEFAULT_RELEASE_FROM_DAY
    return min(max(day, 1), 28)


def _inbox_dir(cfg):
    rel = str((cfg.get("oil_reports") or {}).get("inbox_dir") or "data/inbox/oil")
    return db.REPO_ROOT / rel


def _to_text(name, raw):
    """投喂文件 → 去脚本正文：HTML 仅剔除 script/style/noscript 并保留结构供缩减器还原表格；纯文本原样。"""
    return parse.strip_scripts(raw).strip() if name.lower().endswith((".html", ".htm")) else raw.strip()


def _sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _archived_sha(conn, source, month):
    row = conn.execute(
        "SELECT raw_content FROM text_archive WHERE source=? AND item_key=?",
        (source, month)).fetchone()
    return _sha(row[0]) if row and row[0] else None


def archive(conn, source, month, raw, url, title, now):
    """按原文 text_sha256 去重留档：原文未变返回 False（不刷新抓取时间，也不触发重复提取）。"""
    month = _iso_month(month)
    if month is None or not raw:
        return False
    if _sha(raw) == _archived_sha(conn, source, month):
        return False
    db.upsert_text_archive(conn, source, month, raw, url, now, title)
    conn.commit()
    return True


def inbox_files(inbox):
    """投喂箱内合规文件 → [(source, month, path)]，按文件名升序。"""
    if not inbox.is_dir():
        return []
    out = []
    for p in sorted(inbox.iterdir()):
        if not p.is_file():
            continue
        m = _FILE_RE.match(p.name)
        if m:
            out.append((m.group(1).lower(), m.group(2), p))
    return out


def _read_text(path):
    try:
        with open(path, "rb") as f:
            data = f.read(_MAX_BYTES + 1)
    except OSError as e:
        print(f"[src-oil] 投喂文件 {path.name} 无法读取,忽略: {type(e).__name__}")
        return None
    if len(data) > _MAX_BYTES:
        print(f"[src-oil] 投喂文件 {path.name} 超过 {_MAX_BYTES // 1024} KB,忽略")
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        print(f"[src-oil] 投喂文件 {path.name} 不是 UTF-8 文本,忽略")
        return None


def ingest_inbox(conn, cfg, source, now):
    """把投喂箱内属于 source 的文件归档；返回新归档期数。"""
    n_new = 0
    for src, month, path in inbox_files(_inbox_dir(cfg)):
        if src != source:
            continue
        raw = _read_text(path)
        if raw is None:
            continue
        text = _to_text(path.name, raw)
        if not text:
            print(f"[{source}] 投喂文件 {path.name} 正文为空,忽略")
            continue
        if archive(conn, source, month, text, report_url(source, month),
                   f"{SOURCES[source]['title']} - {month}", now):
            n_new += 1
            print(f"[{source}] 投喂箱归档 {month}({len(text)} 字符) → text_archive,待 tp-extract 提取")
    return n_new


def _extract_title(html, fallback=""):
    m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.I)
    return parse.strip_html(m.group(1), unescape=True)[:200] if m else fallback


def fetch_report(url):
    """HTTP 取一期月报 HTML → (html | None, 原因)。源站人机验证/反爬拦截 → (None, 原因)，其余异常上抛。"""
    try:
        html = net.fetch(url, headers=_UA_HEADERS, timeout=45, retries=1, max_bytes=_MAX_BYTES)
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:4000]
        except Exception:  # noqa: BLE001 读 Body 失败不影响判定
            pass
        if e.code == 403 or _CHALLENGE_RE.search(body):
            return None, "源站拦截脚本访问(人机验证/反爬)"
        raise
    if _CHALLENGE_RE.search(html[:20000]):
        return None, "源站返回人机验证页"
    return html, ""


def expected_report_month(today, from_day):
    """今日理应已发布的最近一期：过了发布日即当月刊，否则为上月刊。"""
    this_month = today.strftime("%Y-%m")
    return this_month if today.day >= from_day else _shift_ym(this_month, -1)


def run_source(conn, cfg, source, backfill=False):
    """单源采集：投喂箱归档 + 巡检日 HTTP 单次尝试；返回 {"archived": n, "http": 说明}。"""
    db.ensure_schema(conn)
    now = time.strftime("%Y-%m-%d %H:%M")
    inbox = _inbox_dir(cfg)
    n_new = ingest_inbox(conn, cfg, source, now)
    today = _today()
    from_day = release_from_day(cfg, source)
    month = expected_report_month(today, from_day)
    try:
        inbox_rel = str(inbox.relative_to(db.REPO_ROOT))
    except ValueError:
        inbox_rel = str(inbox)
    hint = f"如需本期数据,请把页面正文存入投喂箱 {inbox_rel}/{source}-{month}.txt"
    if backfill:
        http_note = "回填模式不请求源站"
    elif _archived_sha(conn, source, month):
        http_note = f"{month} 期已留档"
    elif today.weekday() not in _PROBE_WEEKDAYS:
        http_note = f"{month} 期待发布/待投喂(非周一/周四巡检日,不请求源站)"
    else:
        url = report_url(source, month)
        html, why = fetch_report(url)
        if html is None:
            http_note = f"{why};{hint}"
        elif archive(conn, source, month, parse.strip_scripts(html).strip(), url,
                     _extract_title(html, f"{SOURCES[source]['title']} - {month}"), now):
            n_new += 1
            http_note = f"{month} 期已抓取归档"
        else:
            http_note = f"{month} 期已留档"
    print(f"[{source}] 新归档 {n_new} 期;HTTP:{http_note}")
    return {"archived": n_new, "http": http_note}


def run_iea_omr(conn, cfg, backfill=False):
    return run_source(conn, cfg, "iea_omr", backfill=backfill)


def run_opec_momr(conn, cfg, backfill=False):
    return run_source(conn, cfg, "opec_momr", backfill=backfill)
