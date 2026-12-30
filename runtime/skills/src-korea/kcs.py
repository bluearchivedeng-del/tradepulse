"""KCS 关税统计门户——韩国品目/商品级归因的快月腿。

三条腿(全部 urllib 匿名直连,勿代理):
1. **HS6 月度**(tradeKind=ETS_MNK_1020000A,表 korea_kcs_monthly):
   先 GET /cts/index.do 取会话 cookie(WMONID+JSESSIONID),再 POST
   /cts/hmpg/retrieveTrade.do;hsSgn 收 6 位逗号列表,按 30 码/请求分批;
   响应千$字符串×1000 入 USD,len(items)<count 判截断报错。
2. **성질별(品目分类)月度**(tradeKind=ETS_MNK_1020000B,表 korea_kcs_item):
   进出口两棵独立树(EXP_TMPR_CD / IMP_TMPR_CD),按控制台消费仅拉 tmprLevel=3。
3. **품목별+국가별(E 项)**(tradeKind=ETS_MNK_1020000E,表 korea_kcs_partner):
   17 个核心 HS6 分国别月度(不传 cntyCd 返回全部有数国家)。

速度与礼貌:直连(ProxyHandler({})),间隔 ≥1.2s,失败冷却 45s×3。
控制台中文品名映射(HS_CN / X_SI2HS / M_SI2HS)归 tp-console/krzh.py。
"""
import http.cookiejar
import json
import time
import urllib.parse
import urllib.request
from datetime import date

from . import db, net, parse

BASE = "https://tradedata.go.kr"
_QUERY = "/cts/hmpg/retrieveTrade.do"
_ENTRY = "/cts/index.do"
_SLEEP = 1.2          # 政府站礼貌间隔(判例 ≥1s)
_RETRIES = 3
_COOLDOWN = 45.0      # 失败冷却(政府站判例)
_CHUNK = 12           # 每次请求月数(批量判例实测)
_LINE_HS = 1000       # 30 码×12 月+1=361,留足分页余量
_LINE_SJ = 3000       # 117 码×12+1≈1406
_LINE_E = 2000        # E 腿:47 国×12 月+총계≈565
_HS_BATCH = 30        # 30 码/批,消除分页截断风险

# 311 个现役 6 位 HS 采集码表(半导体/通信/显示/计算机/石化/有色/汽车/船舶/机械/电气/锂电/家电/药妆)
HS6 = sorted({
    # 半导体 / 无线通信 / 显示面板 / 计算机
    "854231", "854232", "854233", "854239", "854290", "854121", "854129", "854130", "854140", "854150", "854160", "854190",
    "851713", "851714", "851762", "851769", "851770", "851779", "852692", "852910", "852990",
    "852411", "852412", "852421", "852431", "852441", "852451", "852461", "852462", "852469", "852471", "852479", "852480", "852490", "901380",
    "847130", "847141", "847149", "847150", "847160", "847170", "847180", "847190", "847330", "852351",
    # 石油制品 / 石化
    "271019", "271020", "271091", "271099",
    "290121", "290122", "290220", "290230", "290243", "290244", "290531", "291736", "292610", "292910", "293190", "293499",
    "382499", "382600", "390110", "390120", "390130", "390140", "390210", "390220", "390230", "390330", "390390", "390410",
    "390690", "390729", "390730", "390740", "390761", "390769", "390799", "390931", "391190",
    # 有色金属 / 汽车及零件 / 船舶
    "740311", "740319", "740400", "740721", "740729", "740810", "740911", "740919", "740921", "740929", "740931", "740990",
    "741110", "741119", "741910", "741991", "741999", "760110", "760120", "760410", "760421", "760429", "760612", "760692",
    "760711", "760719", "760820", "790111", "790112", "810890",
    "870321", "870322", "870323", "870324", "870331", "870332", "870333", "870340", "870350", "870360", "870370", "870380",
    "870390", "870421", "870422", "870431",
    "870810", "870821", "870829", "870830", "870840", "870850", "870860", "870870", "870880", "870891", "870892", "870893",
    "870894", "870895", "870899",
    "890110", "890120", "890130", "890190", "890200", "890400", "890510", "890590", "890610", "890690",
    # 通用机械(含半导设备 8486 族) / 电气设备 / 二次电池与锂电材料
    "840733", "840734", "840790", "840810", "840820", "840890", "840991", "840999", "841191", "841221", "841330", "841360",
    "841370", "841391", "841410", "841430", "841459", "841480", "841490", "841582", "841869", "841950", "841981", "841989",
    "842131", "842139", "842191", "842720", "842890", "842951", "842952", "843120", "843139", "843143", "843149", "845020",
    "845710", "845811", "846222", "847990", "847989", "848071", "848180", "848190", "848210", "848310", "848340", "848350",
    "848390", "848610", "848620", "848630", "848640", "848690", "848790",
    "850110", "850131", "850153", "850421", "850422", "850423", "850431", "850432", "850433", "850434", "850440", "850450",
    "853224", "853590", "853641", "853649", "853669", "853690", "853710", "853720", "854411", "854419", "854430", "854442",
    "854449", "854451", "854459", "854460", "854470", "854590",
    "850710", "850720", "850730", "850740", "850750", "850760", "850770", "850780", "850790",
    "284190", "282590", "282520", "284290",
    # 家电 / 化妆品 / 生物健康
    "841510", "841581", "841583", "841589", "841590", "841810", "841821", "841829", "841899", "842121", "842211",
    "845011", "845012", "845019", "845090", "845121", "845129", "850811", "850819", "850860", "850890", "850940", "850980",
    "850990", "851610", "851631", "851632", "851640", "851650", "851660", "851672", "851679", "852872",
    "330300", "330410", "330420", "330430", "330491", "330499", "330510", "330590",
    "300212", "300213", "300214", "300215", "300220", "300241", "300249", "300290", "300420", "300431", "300432", "300439",
    "300490", "382219", "901812", "901839", "901890", "901920", "902129",
})

# E 腿(품목별+국가별):转口链核心 17 码分国别 HS 月度(不传国家=返回全部有数国家)
PARTNER_HS = [
    "854232", "854231", "854239", "847330", "852351",
    "850760", "847130", "851713", "870340",
    "848610", "848620", "848630", "848640", "848690",
    "284190", "282590", "282520",
]


def _opener():
    """新建会话:cookiejar + index.do 握手;JSESSIONID 失效时重建即可。"""
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar),
        urllib.request.ProxyHandler({}))  # 直连(韩国政府站,勿代理)
    op.addheaders = [
        ("User-Agent", net.BROWSER_UA),
        ("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
        ("Accept-Language", "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7"),
    ]
    with op.open(BASE + _ENTRY, timeout=30) as resp:
        resp.read()
    return op


def _num(s):
    """'           4,765,687' 千$ → USD float;空串=None。"""
    if s is None:
        return None
    s = str(s).replace(",", "").replace(" ", "").strip()
    return float(s) * 1000.0 if s else None


def _post_items(op, months, trade_kind, line_limit, extra_params, tag=""):
    """KCS 通用 POST 分页拉取:统一公共时间/基准参数与分页截断校验。"""
    params = {
        "tradeKind": trade_kind, "priodKind": "MON",
        "priodFr": months[0].replace("-", ""),
        "priodTo": months[-1].replace("-", ""),
        "statsBase": "acptDd", "ttwgTpcd": "1000",
        "selectPaging": "1", "showPagingLine": str(line_limit),
        **extra_params,
    }
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(
        BASE + _QUERY, data=data,
        headers={
            "User-Agent": net.BROWSER_UA,
            "Referer": BASE + _ENTRY,
            "Origin": BASE,
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
        })
    with op.open(req, timeout=90) as r:
        payload = json.loads(r.read().decode("utf-8", "replace"))
    items = payload.get("items") or []
    if len(items) < (payload.get("count") or 0):
        raise RuntimeError(f"{tag}分页截断:{len(items)}<{payload['count']}")
    return items


def _query_hs(op, months, hs_codes):
    """一次 POST=月块×码批 → {(month, hs): (exp_usd, imp_usd)}。"""
    items = _post_items(op, months, "ETS_MNK_1020000A", _LINE_HS, {
        "hsSgnGrpCol": "HS6_SGN", "hsSgnWhrCol": "HS6_SGN",
        "hsSgn": ",".join(hs_codes),
    })
    out = {}
    for it in items:
        if it.get("priodTitle") == "총계":
            continue
        month = it["priodTitle"].replace(".", "-")
        hs = str(it.get("hsSgn") or "").strip()
        if len(month) == 7 and hs:
            out[(month, hs)] = (_num(it.get("expUsdAmt")), _num(it.get("impUsdAmt")))
    return out


def _query_sungjil(op, months, flow, level):
    """성질별一次 POST → [(month, code, lvl, name, usd)]。flow='X'/'M'。"""
    items = _post_items(op, months, "ETS_MNK_1020000B", _LINE_SJ, {
        "comnCdNm": "EXP_TMPR_CD" if flow == "X" else "IMP_TMPR_CD",
        "imexTmprClsfCd": "", "tmprLevel": str(level), "tmprDetail": "N",
    })
    out = []
    for it in items:
        month = (it.get("priodTitle") or "").replace(".", "-")
        code = str(it.get("imexTmprClsfCd") or "").strip()
        if len(month) != 7 or not code:
            continue
        out.append((month, code, it.get("lvlNum"),
                    (it.get("cdValtValNm") or "").strip().lstrip("- ").strip(),
                    _num(it.get("imexUsdAmt"))))
    return out


def _query_partner(op, months, hs):
    """E 项(품목별+국가별)单码×月块×全部国家 → [(month, hs, cnty, cnty_nm, exp_usd, imp_usd)]。"""
    items = _post_items(op, months, "ETS_MNK_1020000E", _LINE_E, {
        "hsSgnGrpCol": "HS6_SGN", "hsSgnWhrCol": "HS6_SGN", "hsSgn": hs,
    }, tag="E项")
    out = []
    for it in items:
        month = (it.get("priodTitle") or "").replace(".", "-")
        code = str(it.get("hsSgn") or "").strip()
        cnty = str(it.get("cntyCd") or "").strip()
        if len(month) != 7 or not code or not cnty:
            continue
        out.append((month, code, cnty, (it.get("cntyNm") or "").strip(),
                    _num(it.get("expUsdAmt")), _num(it.get("impUsdAmt"))))
    return out


def _blocks(op, months, fetch, name):
    """月块循环+冷却重试;fetch(op, month_chunk) → 行列表(各腿自定
    结构)。重握手后的新 opener 透传给 fetch(闭包捕获旧会话的坑)。"""
    total = []
    for i in range(0, len(months), _CHUNK):
        chunk = months[i:i + _CHUNK]
        got = None
        for attempt in range(1, _RETRIES + 1):
            try:
                got = fetch(op, chunk)
                break
            except Exception as e:  # noqa: BLE001
                if attempt < _RETRIES:
                    print(f"[koreakcs] {name} 第{i // _CHUNK + 1}块异常({e}),"
                          f"冷却 {_COOLDOWN:.0f}s 重试 {attempt}/{_RETRIES - 1}")
                    time.sleep(_COOLDOWN)
                    try:
                        op = _opener()   # 会话可能过期,重握手；握手瞬断不得中止剩余重试
                    except Exception as re_err:  # noqa: BLE001
                        print(f"[koreakcs] {name} 重握手异常({re_err}),沿用原会话继续重试")
                else:
                    print(f"[koreakcs] {name} 第{i // _CHUNK + 1}块失败({e}),"
                          f"已达最大重试次数({_RETRIES})")
        if got is None:
            raise RuntimeError(
                f"koreakcs {name} 月块 {chunk[0]}~ 连续 {_RETRIES} 次失败")
        total.extend(got)
        net.polite_sleep(_SLEEP)
    return total, op


def run(conn, cfg, backfill=False):
    today = date.today()
    end = f"{today.year:04d}-{today.month:02d}"   # 未来月自然空写
    sub = (cfg or {}).get("koreakcs") or {}
    if backfill:
        months = parse.month_range(sub.get("start", "2019-01"), end)
    elif today.month in (2, 3) and (today.weekday() == 0 or today.day in (1, 15)):
        # 每年 2~3 月 KCS 发布上一整年 연간확정치 追溯修订，逢周一及 1/15 日回刷上年 1 月起
        months = parse.month_range(f"{today.year - 1}-01", end)
    else:
        # 增量: 最近 4 个月(T+6 周到货+修订缓冲,幂等覆盖)
        months = parse.month_range(parse.shift_ym(end, -4), end)

    op = _opener()
    # —— 腿 1:HS6 月度(码分批)——
    rows = []
    for i in range(0, len(HS6), _HS_BATCH):
        batch = HS6[i:i + _HS_BATCH]
        got, op = _blocks(
            op, months,
            lambda o, ch, b=batch: list(_query_hs(o, ch, b).items()),
            f"HS{i}")
        rows.extend((m_, h, v[0], v[1]) for (m_, h), v in got)
    n1 = db.upsert_many(conn, "korea_kcs_monthly",
                        ["month", "hs", "exp_usd", "imp_usd"], rows)
    conn.commit()
    print(f"[koreakcs] HS6 {months[0]}~{months[-1]} {len(HS6)} 码 "
          f"写入 {n1} 行")

    # —— 腿 2:성질별品目(双流 L3 明细;控制台仅消费 lvl=3)——
    rows2 = []
    for flow in ("X", "M"):
        got, op = _blocks(
            op, months,
            lambda o, ch, fl=flow: _query_sungjil(o, ch, fl, 3),
            f"성질{flow}L3")
        rows2.extend((m_, flow, c, lv, nm, v)
                     for m_, c, lv, nm, v in got)
    n2 = db.upsert_many(conn, "korea_kcs_item",
                        ["month", "flow", "code", "lvl", "name", "usd"],
                        rows2)
    conn.commit()
    print(f"[koreakcs] 성질별 L3 {months[0]}~{months[-1]} 写入 {n2} 行")

    # —— 腿 3:품목별+국가별(E 项,17 核心码分国别)——
    rows3 = []
    for hs in PARTNER_HS:
        got, op = _blocks(
            op, months, lambda o, ch, h=hs: _query_partner(o, ch, h),
            f"伙伴{hs}")
        rows3.extend(got)
    n3 = db.upsert_many(
        conn, "korea_kcs_partner",
        ["month", "hs", "cnty", "cnty_nm", "exp_usd", "imp_usd"], rows3)
    conn.commit()
    print(f"[koreakcs] 分国别 {months[0]}~{months[-1]} {len(PARTNER_HS)} 码"
          f" 写入 {n3} 行")
    _verify(conn)
    return n1 + n2 + n3


def _verify(conn):
    """动态对数锚:①2025 年 854232 出口=94.61B;②最新月 성질별 44300 ↔ 旬报 M·final 半导体亮点;
    ③恒等式 Σ(8542+8541+847330)÷44300≈0.92~0.99。"""
    try:
        s, n = conn.execute(
            "SELECT COALESCE(SUM(exp_usd),0), COUNT(*) FROM "
            "korea_kcs_monthly WHERE hs='854232' AND month LIKE '2025%' "
        ).fetchone()
        if n == 12:
            print(f"[koreakcs] 锚1:2025 854232 出口 {s / 1e9:.2f}B "
                  f"(12/12 月,锚=94.61B)")
        r2_ = conn.execute(
            "SELECT i.month, i.usd, f.semis_usd FROM korea_kcs_item i "
            "LEFT JOIN korea_flash f ON substr(f.period,1,7)=i.month "
            "  AND f.seg='M' AND f.basis='final' AND f.semis_usd>0 "
            "WHERE i.flow='X' AND i.code='44300' "
            "ORDER BY i.month DESC LIMIT 1").fetchone()
        if r2_:
            print(f"[koreakcs] 锚2:{r2_[0]} 성질별44300 반도체 "
                  f"{r2_[1] / 1e9:.2f}B"
                  + (f" ↔ 旬报亮点 {r2_[2] / 1000.0:.2f}B"
                     f"(比率 {r2_[1] / 1e6 / r2_[2]:.4f})"
                     if r2_[2] else "(该月旬报亮点未发)"))
        # 锚3(评审 Q4 恒等式):Σ(8542族+8541族+847330)÷44300≈0.92~0.99
        if r2_:
            t = conn.execute(
                "SELECT SUM(exp_usd) FROM korea_kcs_monthly WHERE "
                "month=? AND hs IN ('854231','854232','854239',"
                "'854121','854129','854130','854140','854150','854160',"
                "'854190','847330')", (r2_[0],)).fetchone()[0]
            if t:
                print(f"[koreakcs] 锚3:{r2_[0]} Σ(8542+8541+847330)÷44300="
                      f"{t / r2_[1]:.3f}(全史带宽 0.92~0.99)")
    except Exception:  # noqa: BLE001
        pass
