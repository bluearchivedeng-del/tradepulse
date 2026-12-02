"""台湾财政部(MOF)月度出进口统计——实体层·中国进口侧(芯片腿)最快先行读数。

2026-11-08 三国快源任务接入。定位:每月 7-8 号发布上月初步值(快于
中国海关全表 3-7 天),Table 2 一张表即含总额+**大陆(不含香港)单独行**
+美/日/韩/德/越/沙特全套,当月+累计双块;台湾对大陆出口(先进芯片)
=中国进口侧的伙伴侧最快读数,与韩国板块拼成"韩→中→美 + 台→中"转口
观察的伙伴侧全景。

端点与格式判例(2026-11-08 本机实测):
- **本机须代理**(config taiwan.proxy,默认 http://127.0.0.1:7897;
  直连 000 超时——与 Google News 同判例;CI 海外机房可置空串直连);
- 枢纽页 /eng/singlehtml/259?cntId=57876:12 张年表(CY2016-2026),
  每月格链接到当月页 /eng/singlehtml/259?cntId={id}(剥标签后年表头
  有前导空格,正则前必须 strip);
- 当月页标题即档期('Sept. 2019-Ministry of Finance…',ODS 内无月份,
  日期必须从标题取);目录行 'Table 2　External Trade by Major
  Country' 挂两个下载链接,其一为 ODS(OpenDocument,zipfile+
  content.xml 可解;标签在 text 命名空间的 text:p——**迭代 table
  命名空间会得到空标签,踩坑已修**;另一链接为其他格式,PK 头判别后
  逐个尝试)。**通道两代**(2026-11-08 回填判例):2019-10 起=
  service.mof.gov.tw 直链 t020_{期号}.ods(.xls 共存;**期号=民国年+
  两位月,11001=2021-01,民国年+1911=公元年**);2019-01~09=
  /eng/download/pubNNNNN **站内相对路径,必须补 https://www.mof.gov.tw
  主机名**——相对路径直接喂 urllib 抛 unknown url type 被 except 吞,
  旧通道月份 100% 静默失败,表象酷似"代理抖动"(交接文档"2026 起才走
  service"为三锚点采样不足的误判,实测分界=2019-10;**service 域页面
  给 http:// 链接但其 http 口会整段 502(仅 443 在服务),统一升
  https**——2026-11-08 判例);
- ODS 行布局:[国名, 出口, 份额%, 进口, 份额%, 顺差, Δ出口, 出口YoY%,
  Δ进口, 进口YoY%];文件含**两块**(当月块在前、年累计块在后),只取
  首个命中行(=当月块);单位 US$ 百万(原生,无需换算);行→字段:
  'Total' 列 1/3→exp/imp_total、列 6/7→extra(balance/yoy_exp),
  'Mainland China' 列 1/3→exp/imp_to(from)_chn、列 6/7→extra
  (chn_balance/chn_yoy_exp),'U.S.A.' 列 1/3→extra(exp/imp_to
  (from)_us);
- 'Mainland China & Hong Kong' 合并行与 'Mainland China' 单独行并存,
  取单独行;'Hong Kong' 单独行亦在(不入库,备注即可)。

纪律:0.5s 间隔;幂等 INSERT OR REPLACE;增量=重刷库内最新月往前
2 个月起的 hub 月份(月页内容为初步值会被下月页修订覆盖,覆盖重写
天然自愈);backfill 按 config start 月份全采。
"""
import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from . import db

_HUB = "https://www.mof.gov.tw/eng/singlehtml/259?cntId=57876"
_HEADERS = {"User-Agent": "Mozilla/5.0"}
_SLEEP = 0.5
_NS_T = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_NS_X = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_NS_O = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_MONTH = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "June": 6,
          "July": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}

_opener = None


def _http(url, binary=False, retries=3, cfg=None):
    global _opener
    if _opener is None:
        proxy = (cfg or {}).get("taiwan", {}).get("proxy", "")
        handlers = ([urllib.request.ProxyHandler(
            {"http": proxy, "https": proxy})] if proxy else [])
        _opener = urllib.request.build_opener(*handlers)
    last = None
    for a in range(retries):
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with _opener.open(req, timeout=60) as r:
                data = r.read()
            return data if binary else data.decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (a + 1))
    raise RuntimeError(f"MOF 请求失败 {url}: {last}")


def _hub_months(html):
    """枢纽页 → [(YYYY-MM, 当月页相对 URL)]。"""
    out = []
    for tb in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S):
        head = re.sub(r"<[^>]+>", " ", tb)
        head = re.sub(r"(&nbsp;|\s)+", " ", head).strip()[:8]
        m = re.match(r"CY (\d{4})", head)
        if not m:
            continue
        year = m.group(1)
        for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tb, re.S):
            lm = re.search(
                r'href="(/eng/singlehtml/259\?cntId=[^"]+)"', cell)
            tm = re.match(
                r"(Jan|Feb|Mar|Apr|May|June|July|Aug|Sep|Oct|Nov|Dec)",
                re.sub(r"<[^>]+>", "", cell).replace("&nbsp;", "").strip())
            if lm and tm:
                out.append((f"{year}-{_MONTH[tm.group(1)]:02d}", lm.group(1)))
    return out


def _ods_rows(zbytes):
    """ODS 字节 → 行列表(值取 office:value,文本取 text:p 拼接)。"""
    with zipfile.ZipFile(__import__("io").BytesIO(zbytes)) as z:
        root = ET.fromstring(z.read("content.xml"))
    rows = []
    for row in root.iter(f"{{{_NS_T}}}table-row"):
        vals = []
        for c in row.iter(f"{{{_NS_T}}}table-cell"):
            v = c.get(f"{{{_NS_O}}}value")
            if v is None:
                v = "".join(t.text or "" for t in c.iter(f"{{{_NS_X}}}p"))
            rep = int(c.get(f"{{{_NS_T}}}number-columns-repeated", "1"))
            vals.extend([v.strip() if isinstance(v, str) else v] * rep)
        rows.append(vals)
    return rows


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.replace(",", "").replace("*", "").strip()
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _parse_table2(zbytes):
    """ODS Table 2 → (date, totals, mainland, usa);只取当月(首个)块。"""
    rows = _ods_rows(zbytes)
    date = None
    got = {}

    def grab(label_want, row):
        exp = _num(row[1]) if len(row) > 1 else None
        imp = _num(row[3]) if len(row) > 3 else None
        bal = _num(row[5]) if len(row) > 5 else None
        yoy_e = _num(row[7]) if len(row) > 7 else None
        return exp, imp, bal, yoy_e

    for row in rows:
        lab = str(row[0]).strip() if row else ""
        if date is None and (m := re.match(
                r"(Jan|Feb|Mar|Apr|May|June|July|Aug|Sep|Oct|Nov|Dec)"
                r"[a-z]*\.? (\d{4})", lab)):
            date = f"{m.group(2)}-{_MONTH[m.group(1)]:02d}"
        if lab == "Total" and "total" not in got:
            got["total"] = grab(None, row)
        elif lab == "Mainland China" and "chn" not in got:
            got["chn"] = grab(None, row)
        elif lab == "U.S.A." and "us" not in got:
            got["us"] = grab(None, row)
    return date, got.get("total"), got.get("chn"), got.get("us")


_MONTH_FIX = {"sept": 9, "sep": 9, "jan": 1, "feb": 2, "mar": 3, "apr": 4,
              "may": 5, "jun": 6, "june": 6, "july": 7, "aug": 8,
              "oct": 10, "nov": 11, "dec": 12}


def _date_from_title(html):
    """月页标题('Sept. 2026-Ministry of Finance…')→ YYYY-MM(月份只在标题)。"""
    t = re.search(r"<title>([^<]*)</title>", html)
    if not t:
        return None
    m = re.search(r"([A-Za-z]+)\.?\s+(\d{4})", t.group(1))
    if not m:
        return None
    mon = _MONTH_FIX.get(m.group(1).lower())
    return f"{m.group(2)}-{mon:02d}" if mon else None


def _month_page(conn, url, cfg):
    html = _http("https://www.mof.gov.tw" + url, cfg=cfg)
    date_m = _date_from_title(html)
    row = None
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        if "Table 2" in tr and "Major Country" in tr:
            row = tr
            break
    if row is None:
        return None
    # 两代文件通道判例:2026 起月页直挂 service.mof.gov.tw 静态文件
    # (t020_{期号}.ods);旧页走 /eng/download/pubNNNN 跳转(.ods 优先)
    hrefs = re.findall(r'href="([^"]+)"', row)
    hrefs = (sorted(hrefs, key=lambda u: 0 if u.endswith(".ods") else 1)
             if any(h.endswith(".ods") for h in hrefs) else hrefs)
    for dl in hrefs:
        if not re.search(r"(\.ods$|/eng/download/pub\d+$)", dl):
            continue
        if dl.startswith("/"):  # pub 通道是站内相对路径,必须补主机名
            dl = "https://www.mof.gov.tw" + dl
        # service 域页面给的是 http:// 链接,但其 http 口会整段 502
        # (2026-11-08 判例:疑似仅 443 在服务),统一升 https
        dl = dl.replace("http://service.mof.gov.tw/",
                        "https://service.mof.gov.tw/", 1)
        try:
            data = _http(dl, binary=True, cfg=cfg)
            if data[:2] != b"PK":
                continue
            res = _parse_table2(data)
            return (date_m, res[1], res[2], res[3]) if res[1] else None
        except Exception:  # noqa: BLE001
            continue
        finally:
            time.sleep(_SLEEP)
    return None


def _write_month(conn, date_m, tot, chn, us):
    """一个月的 Table 2 读数 → partner_monthly(直链兜底与月页通道共用)。"""
    if not tot and not chn:
        return 0
    extra = {"unit": "USD_M", "src": "MOF Table2"}
    if us:
        extra["exp_to_us"], extra["imp_from_us"] = us[0], us[1]
    if tot:
        extra["balance"], extra["yoy_exp"] = tot[2], tot[3]
    if chn:
        extra["chn_balance"], extra["chn_yoy_exp"] = chn[2], chn[3]
    db.upsert_many(
        conn, "partner_monthly",
        ["country", "date", "exp_total", "imp_total",
         "exp_to_chn", "imp_from_chn", "extra"],
        [("TW", date_m,
          tot[0] if tot else None, tot[1] if tot else None,
          chn[0] if chn else None, chn[1] if chn else None,
          json.dumps(extra, ensure_ascii=False))])
    conn.commit()
    return 1


def _roc_period(date_m):
    """YYYY-MM → MOF 期号(民国年×100+月:2026-10 → 11510)。"""
    return (int(date_m[:4]) - 1911) * 100 + int(date_m[5:7])


def _direct_month(conn, date_m, cfg):
    """枢纽页未挂链时按期号直探 service 域 t020(2026-11-17 判例:
    MOF 先传文件后挂枢纽页——2026-10 表 11-09 随新闻稿首发、枢纽页
    至 11-17 仍缺链而 t020_11510.ods 已可下载)。成功入库返回 1,
    404/非 ODS=未发布,返回 0 不报错(月未发属常态)。"""
    per = _roc_period(date_m)
    url = (f"https://service.mof.gov.tw/public/Data/statistic/trade/"
           f"monthly_e/{per}/t020_{per}.ods")
    try:
        data = _http(url, binary=True, retries=1, cfg=cfg)
    except Exception:  # noqa: BLE001  # 404=未发布,静默让位枢纽页节奏
        return 0
    if data[:2] != b"PK":
        return 0
    _, tot, chn, us = _parse_table2(data)
    return _write_month(conn, date_m, tot, chn, us)


def run(conn, cfg, backfill=False):
    tcfg = cfg.get("taiwan", {})
    start = tcfg.get("start", "2019-01")
    months = _hub_months(_http(_HUB, cfg=cfg))
    if backfill:
        want = [x for x in months if x[0] >= start]
    else:
        # 增量:库内最新月起 3 个月(初步值修订靠覆盖重写自愈)
        cur = conn.execute(
            "SELECT MAX(date) FROM partner_monthly WHERE country='TW'"
        ).fetchone()[0] or start
        want = [x for x in months if x[0] >= _shift(cur, -2)]
    n = 0
    missing = []
    for date_m, url in want:
        try:
            res = _month_page(conn, url, cfg)
        except Exception as e:  # noqa: BLE001
            print(f"[taiwan] {date_m} 失败: {e}")
            res = None
        if not res or not res[0]:
            missing.append(date_m)
            continue
        _, tot, chn, us = res
        n += _write_month(conn, res[0], tot, chn, us)
        time.sleep(_SLEEP)
    if not backfill:
        # 直链兜底:枢纽页最新月到当月之间的空档按期号探 service 域
        # (文件先上架、页面后挂链的窗口期;探不到=未发布,零成本跳过)
        probe = max(m[0] for m in months) if months else start
        now_ym = time.strftime("%Y-%m")
        while probe < now_ym:
            probe = _shift(probe, 1)
            if _direct_month(conn, probe, cfg):
                n += 1
                print(f"[taiwan] {probe} service 直链兜底入库"
                      f"(枢纽页未挂链)")
    print(f"[taiwan] 处理 {n} 个月页(目标 {len(want)} 个)")
    if missing:
        print(f"[taiwan] 缺失 {len(missing)} 月(重跑幂等续采): "
              f"{', '.join(missing)}")
    if not backfill:
        try:
            verify_pending(conn, cfg)
        except Exception as e:  # noqa: BLE001 验证失败不碍采集主流程
            print(f"[taiwan] 外部验证跳过: {e}")


# ============ 外部交叉验证(2026-11-22 用户需求"验列要真值") ============
# 复刻韩国 korea_customs 判例骨架(Google News RSS,直连→代理双开,
# verified 锁存不重验,mismatch=同量级不同数字报警不自动改数);
# 对象=partner_monthly TW 月度出口额(亿$),媒体=繁体中文财经。
_V_BASE_T = "https://news.google.com/rss/search"
_V_TOL_EOK_T = 2.0     # 億美元 级容差(标题四舍五入)
_V_TOL_YOY_T = 0.3     # 百分点容差


def _verify_titles_tw(queries, proxy=None, timeout=12):
    """逐查询试 Google News RSS(繁体中文),首个有结果的查询返回
    [(title, domain)];网络全败返回 None。判例同韩国 _verify_titles。"""
    import html as _html
    import urllib.parse
    for q in queries:
        params = {"q": q, "hl": "zh-Hant", "gl": "TW", "ceid": "TW:zh-Hant"}
        url = _V_BASE_T + "?" + urllib.parse.urlencode(params)
        openers = [urllib.request.build_opener()]
        if proxy:
            openers.append(urllib.request.build_opener(
                urllib.request.ProxyHandler({"https": proxy, "http": proxy})))
        body = None
        for opener in openers:
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0"})
                with opener.open(req, timeout=timeout) as resp:
                    body = resp.read().decode("utf-8", "ignore")
                break
            except Exception:  # noqa: BLE001 直连失败换代理
                body = None
        if body is None:
            return None
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            continue
        out = []
        for item in root.iter("item"):
            title = _html.unescape(item.findtext("title") or "").strip()
            src_el = item.find("source")
            dom = (src_el.get("url") or "") if src_el is not None else ""
            if dom.startswith(("http://", "https://")):
                dom = dom.split("://", 1)[1]
            dom = dom.split("/", 1)[0]
            if title:
                out.append((title, dom))
        if out:
            return out
    return []


def _verify_one_tw(date_m, exp_eok, yoy, proxy=None):
    """(月, 出口亿$, YoY) → (verdict, evidence, dom)。
    数值形态:"967.6億美元"/"968億美元";增速:"年增56.6%"/"衰退3.2%"。"""
    m = int(date_m[5:7])
    vq = f"{m}月出口 {exp_eok:.1f}億美元" if exp_eok else None
    neutral = [f"台灣 {m}月 出口 財政部", f"{m}月出口 年增"]
    queries = ([neutral[0], vq] + neutral[1:]) if vq else neutral
    hit_val = hit_yoy = False
    near_miss = None
    evidence = dom = None
    for q in queries:
        items = _verify_titles_tw([q], proxy)
        if items is None:
            return "unreachable", None, None
        for title, d in items:
            ok = False
            for num in re.findall(r"(\d[\d,\.]*)\s*億\s*美元", title):
                nv = float(num.replace(",", ""))
                if exp_eok is not None and abs(nv - exp_eok) <= _V_TOL_EOK_T:
                    hit_val = ok = True
                elif (vq and q == vq and exp_eok
                      and abs(nv - exp_eok) > _V_TOL_EOK_T
                      and 0.75 <= nv / exp_eok <= 1.25
                      and near_miss is None):
                    near_miss = (title[:180], nv, d or "?")
            for num, w in re.findall(
                    r"(\d[\d\.]*)\s*%\s*(年增|成長|增加|增|衰退|減)", title):
                s = -1.0 if w in ("衰退", "減") else 1.0
                if (yoy is not None
                        and abs(s * float(num) - yoy) <= _V_TOL_YOY_T):
                    hit_yoy = ok = True
            if ok and not evidence:
                evidence, dom = title[:180], (d or "?")
        if hit_val or hit_yoy:
            break
        time.sleep(0.8)
    if hit_val or hit_yoy:
        return "verified", evidence, dom
    if near_miss:
        return ("mismatch",
                f"媒体 {near_miss[1]:.1f}億 vs 库内 {exp_eok:.1f}億:"
                f"{near_miss[0]}", near_miss[2])
    return "none", None, None


def verify_pending(conn, cfg=None, days=None, all_rows=False):
    """窗口内未 verified 的 TW 月→检索比对入 tw_verify;run() 增量尾
    自动跑,亦可单跑(main.py twverify)。默认 90 天(月度媒体报道存续
    约 1-2 个月,更老月份媒体过期检不到=验列诚实 —);all_rows=True
    全史深验(慢,老月命中率低,默认关)。"""
    from datetime import date as _date, timedelta as _td
    tcfg = (cfg or {}).get("taiwan") or {}
    proxy = tcfg.get("proxy") or None
    if days is None:
        days = int(tcfg.get("verify_days", 90))
    cutoff = ("1990-01-01" if all_rows
              else (_date.today() - _td(days=days)).isoformat()[:7])
    done = {r[0] for r in conn.execute(
        "SELECT date FROM tw_verify WHERE verdict='verified'")}
    rows = conn.execute(
        "SELECT date, exp_total, extra FROM partner_monthly "
        "WHERE country='TW' AND exp_total IS NOT NULL AND date >= ? "
        "ORDER BY date DESC", (cutoff,)).fetchall()
    todo = []
    for d, e, ex in rows:
        if d in done:
            continue
        try:
            yoy = json.loads(ex).get("yoy_exp") if ex else None
        except ValueError:
            yoy = None
        todo.append((d, e / 100.0, yoy))
    if not todo:
        return
    print(f"[taiwan] 外部交叉验证:{len(todo)} 月待验(Google News 繁体)",
          flush=True)
    for i, (d, v, yoy) in enumerate(todo):
        try:
            verdict, ev, dom = _verify_one_tw(d, v, yoy, proxy)
        except Exception as e:  # noqa: BLE001
            print(f"  {d}: ✗ 解析异常跳过({str(e)[:50]})", flush=True)
            verdict, ev, dom = "none", None, None
        conn.execute(
            "INSERT INTO tw_verify(date, verdict, evidence, dom, checked_at)"
            " VALUES(?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET "
            "verdict=excluded.verdict, evidence=excluded.evidence, "
            "dom=excluded.dom, checked_at=excluded.checked_at",
            (d, verdict, ev, dom, time.strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
        vtxt = {"verified": "✓ 数值命中", "none": "· 未命中(媒体覆盖/检索词)",
                "mismatch": "✗ 同量级不同数字,待人工复核",
                "unreachable": "? RSS 不可达,下轮补验"}.get(verdict, verdict)
        print(f"  ({i + 1}/{len(todo)}) {d}: {vtxt}"
              + (f" ← {dom}: {ev[:56]}…" if ev else ""), flush=True)
        if verdict == "unreachable":
            print("[taiwan] RSS 不可达,本轮中止(已验部分已落库,重跑续验)",
                  flush=True)
            return
        time.sleep(1.5)
    n_ok = conn.execute(
        "SELECT COUNT(*) FROM tw_verify WHERE verdict='verified'"
    ).fetchone()[0]
    print(f"[taiwan] 本轮完成;tw_verify 累计 {n_ok} 月 verified", flush=True)


def _shift(ym, delta):
    """YYYY-MM 平移 delta 个月。"""
    y, m = int(ym[:4]), int(ym[5:7]) + delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y}-{m:02d}"
