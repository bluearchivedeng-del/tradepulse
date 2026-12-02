"""东亚外贸板块(§九,2026-12-01 迁自 ship-pulse)集成回归。

覆盖迁移时暴露的四类缺陷:外部字段 HTML 转义(原 console.py 零转义)、半份
数据不得拖垮整页、§九 与其余八节的故障隔离、Agent 侧对东亚采集器的约定
(出站白名单见 test_registry;此处覆盖静默失败措辞、哨兵阈值、密钥剥离与脱敏)。
"""
import datetime as _dt
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

import pytest

import src.config as config
from src import registry

# 宿主机直跑=仓内 patient/;容器内挂载在 TPA_TP_ROOT(/srv/trade-pulse,只读)
_LOCAL = Path(__file__).resolve().parents[1] / "patient"
_PATIENT = _LOCAL if _LOCAL.exists() else config.TP_ROOT
_has_mount = (_PATIENT / "skills" / "tp-console" / "eastasia_section.py").exists()

EASTASIA = ("koreacustoms", "koreamotie", "koreakcs",
            "taiwan", "taiwanitem", "vietnam", "vnfast")

XSS = "<script>alert(1)</script><img src=x onerror=fetch('/.env')>"
ATTR = "\"' onmouseover='alert(1)"          # 属性上下文逃逸探针


def _load_console():
    """与 test_security_hardening 同款装载:patient 入 sys.path,按路径加载生成器。"""
    if str(_PATIENT) not in sys.path:
        sys.path.insert(0, str(_PATIENT))
    from tp import db
    spec = importlib.util.spec_from_file_location(
        "rc_eastasia_mod", _PATIENT / "skills" / "tp-console" / "reality_console.py")
    rc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rc)
    return db, rc


def _months(n, end=(2099, 12)):
    """升序 n 个月,末位=end。"""
    y, m = end
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def _ins(cur, table, **cols):
    """按列名插入(避免位置占位符数错列数)。"""
    cur.execute(f"INSERT INTO {table}({','.join(cols)})"
                f" VALUES ({','.join('?' * len(cols))})", tuple(cols.values()))


def _seed_eastasia(conn):
    """每张东亚表的全部文本列都注入 XSS 探针(JSON 列探针藏在叶子值里),
    键列(期号/月/码/流)保持合法形态——模拟上游页面/媒体标题被投毒。"""
    cur = conn.cursor()
    ms = _months(14)
    last, prev = ms[-1], ms[-2]
    ten = [("2099-12-10", "P1", 1, 10), ("2099-12-20", "P2", 1, 20),
           ("2099-11-30", "M", 1, 30), ("2099-10-31", "M", 1, 31)]
    for i, (d, seg, d1, d2) in enumerate(ten):
        for basis in ("prelim", "final"):
            _ins(cur, "korea_flash", period=d, seg=seg, basis=basis, start_day=d1,
                 end_day=d2, exp_usd=60000.0 + i, exp_yoy=1.5, imp_usd=50000.0,
                 imp_yoy=2.5, balance_usd=10000.0, dayavg_exp_yoy=1.1,
                 semis_usd=9000.0, title=f"K-title{XSS}", url=f"https://x/{XSS}",
                 content=f"body{XSS}")
            _ins(cur, "korea_verify", period=d, seg=seg, basis=basis, verdict=XSS,
                 evidence=f"media {XSS}", dom=f"dom{ATTR}", checked_at="2099-12-31",
                 ai=json.dumps({"verdict": "ai_agree", "note": XSS}))
    for m in ms + ["2100-01"]:          # 2100-01 晚于 KCS 最新月 → 触发 ③ MOTIE 块
        _ins(cur, "korea_motie", month=m, kind="item", name=f"반도체{XSS}",
             value_usd=5000.0 + len(m), yoy=3.0)
    for m in ms:                           # HS6 表双流同行,主键无 flow
        for hs in ("8542", "8541", f"9999{XSS}"):
            _ins(cur, "korea_kcs_monthly", month=m, hs=hs, exp_usd=2e9, imp_usd=1.5e9)
    for m in (last, prev):                # 品目×国别表同为双流同行
        for hs in ("8542", "8541"):
            for cy in ("CN", "US"):
                _ins(cur, "korea_kcs_partner", month=m, hs=hs, cnty=cy,
                     cnty_nm=f"국가{cy}{XSS}", exp_usd=5e8, imp_usd=4e8)
    for flow in ("X", "M"):
        for k, code in enumerate(("43300", "44300", "42100")):
            for j, m in enumerate(ms):
                _ins(cur, "korea_kcs_item", month=m, flow=flow, code=code, lvl=3,
                     name=f"품목{code}{XSS}", usd=1e9 * (k + 1) + j * 1e7)
    for code, extra_tail in (("TW", {"balance": 777.0, "src": XSS}),
                             ("VN", {"basis": "fast", "note": f"{ATTR}"})):
        for j, m in enumerate(ms):
            extra = dict(extra_tail)
            if code == "VN" and m != last:
                extra.pop("basis", None)       # 仅最新月保持快报补位
            _ins(cur, "partner_monthly", country=code, date=m, exp_total=4e5 + j,
                 imp_total=3.5e5 + j, exp_to_chn=1.2e5, imp_from_chn=9e4,
                 extra=json.dumps(extra, ensure_ascii=False))
    _ins(cur, "tw_verify", date=last, verdict=XSS, evidence=f"media {XSS}",
         dom=f"dom{ATTR}", checked_at="2099-12-31")
    items = ("Total", "Electronic Integrated Circuits", f"Widgets{XSS}", f"Quotes{ATTR}")
    for flow in ("X", "M"):
        for it in items:
            for j, m in enumerate(ms):
                _ins(cur, "tw_item", month=m, flow=flow, item=it,
                     value_usd=4e10 if it == "Total" else 3e9 + j * 1e8)
            for p in ("CHN", "USA"):
                _ins(cur, "tw_item_partner", month=last, flow=flow, item=it,
                     partner=p, value_usd=5e9)
    for flow in ("X", "M"):
        for g in ("Telephones", f"Coffee{XSS}"):
            for dest in ("WORLD", "China, PR", "United States"):
                for j, m in enumerate(ms):
                    _ins(cur, "vn_item_monthly", flow=flow, goods=g, dest=dest, month=m,
                         value_usd_m=2500.0 + j, qty_t=100.0)
    _ins(cur, "vn_fast_monthly", month=last, exp_b=40.0, imp_b=38.0, cum_exp_us_b=70.0,
         cum_imp_cn_b=90.0, url=f"https://x/{XSS}", fetched_at="2099-12-31")
    conn.commit()


def _build(tmp_path, conn):
    _, rc = _load_console()
    rc.ROOT = tmp_path
    rc.CHARTS = tmp_path / "charts"
    rc.DATA = tmp_path / "data"
    cfg = json.loads((_PATIENT / "config.json").read_text(encoding="utf-8"))
    rc.build(conn, cfg)
    return rc, (tmp_path / "index.html").read_text(encoding="utf-8")


_RAWS = ("<script>alert(1)</script>", "<img src=x onerror=", "\"' onmouseover='alert(1)")


@pytest.mark.skipif(not _has_mount, reason="挂载不在场(独立运行/CI):跳过")
def test_eastasia_external_fields_are_html_escaped(tmp_path):
    """12 张现役东亚表的全部外部文本字段(含 JSON 叶子)注入探针后:页面与 SVG
    不得出现原样载荷;探针必须确实流到了页面(以转义形态)——证明走的是
    边界转义而非数据没渲染。"""
    db, _ = _load_console()
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_eastasia(conn)
    try:
        _, html_out = _build(tmp_path, conn)
    finally:
        conn.close()

    sec = html_out[html_out.index("id='eastasia'"):]
    for raw in _RAWS:
        assert raw not in html_out, f"页面出现未转义载荷: {raw!r}"
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in sec
    assert "&lt;img src=x onerror=" in sec
    assert "Quotes&quot;&#x27;" in sec            # 属性逃逸探针:双引号/单引号均已转义(名称按 18 字截断)
    # JSON 列逐叶子转义后结构字段仍可读:台湾收支=extra.balance,越南最新月=extra.basis fast→初
    tw = sec[sec.index("id='ea-tw'"):sec.index("id='ea-vn'")]
    vn = sec[sec.index("id='ea-vn'"):]
    assert "<td>7.8</td>" in tw
    assert "全月·初" in vn and "全月·确" in vn
    # 外部验证列:未知 verdict 不得把原样文本送上屏
    assert "javascript:" not in html_out
    for svg in (tmp_path / "charts").glob("ea_*.svg"):
        assert "<script>alert(1)" not in svg.read_text(encoding="utf-8"), svg.name
    # 三国子块齐全、标题层级落在 §九 之内(h3 国别 / h4 小节)
    for aid in ("ea-kr", "ea-tw", "ea-vn"):
        assert f"<h3 id='{aid}'>" in sec
    assert "<h2 id='ea-" not in sec


@pytest.mark.skipif(not _has_mount, reason="挂载不在场(独立运行/CI):跳过")
@pytest.mark.parametrize("seed", [
    pytest.param("flash_only", id="旬报先到,KCS 月度未到"),
    pytest.param("tw_x_only", id="台湾仅出口品目,无进口/Total 行"),
])
def test_eastasia_partial_data_does_not_break_page(tmp_path, seed):
    """半份数据(CI 快照丢失/单腿失败)下 §九 让位或降级,其余节区照常。"""
    db, _ = _load_console()
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    if seed == "flash_only":
        cur.execute("INSERT INTO korea_flash VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("2099-11-30", "M", "final", 1, 30, 60000.0, 1.5, 50000.0,
                     2.5, 10000.0, 1.1, 9000.0, "t", None, None))
    else:
        for m in _months(3):
            cur.execute("INSERT INTO tw_item VALUES (?,?,?,?)",
                        (m, "X", "Electronic Integrated Circuits", 3e9))
        cur.execute("INSERT INTO partner_monthly VALUES (?,?,?,?,?,?,?)",
                    (_months(3)[-1], "TW", 4e5, 3.5e5, 1.2e5, 9e4, "{}"))
    conn.commit()
    try:
        _, html_out = _build(tmp_path, conn)
    finally:
        conn.close()
    assert "八、生成时钟与数据源发布状态" in html_out
    assert "九、东亚外贸晴雨表" in html_out
    assert "东亚板块本次渲染失败" not in html_out


@pytest.mark.skipif(not _has_mount, reason="挂载不在场(独立运行/CI):跳过")
def test_eastasia_failure_is_isolated_from_other_sections(tmp_path, monkeypatch):
    """§九 渲染异常只降级为提示,其余八节与 CSP 头不受影响。"""
    db, rc = _load_console()

    def boom(conn, cfg, charts_dir=None):
        raise ValueError("上游改版")

    monkeypatch.setattr(rc._eastasia, "render_section", boom)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    try:
        rc.ROOT = tmp_path
        rc.CHARTS = tmp_path / "charts"
        rc.DATA = tmp_path / "data"
        cfg = json.loads((_PATIENT / "config.json").read_text(encoding="utf-8"))
        rc.build(conn, cfg)
    finally:
        conn.close()
    html_out = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Content-Security-Policy" in html_out
    assert "八、生成时钟与数据源发布状态" in html_out
    assert "东亚板块本次渲染失败(ValueError)" in html_out


# ---------- Agent 侧约定 ----------

def test_silent_fail_markers_cover_eastasia_phrasings():
    """东亚采集器吞异常后以退出码 0 结束,腿级失败只体现在打印措辞上——
    这些措辞必须被复现静默退化守卫识别,否则会被 0 token 误结为已恢复。"""
    from src.graph import nodes as N
    healthy = ("[taiwan] 处理 3 个月页(目标 3 个)\n[koreakcs] HS6 写入 241 行\n"
               "[adapter] run() 完成")
    assert N._has_silent_degradation(healthy) is None
    for tail in (
        "[taiwan] 2026-10 失败: timed out",
        "[taiwanitem] 2026-10 失败: HTTP Error 404",
        "[vietnam] 2026 E04 失败: bad xls",
        "[koreakcs] HS6 第2块失败(HTTP 500),用已取部分续跑",
        "[koreacustoms] 列表第 2 页失败,冷却 45s 重试",
        "[vnfast] 2026-11 抓取/解析失败,跳过: KeyError",
    ):
        assert N._has_silent_degradation(tail) is not None, tail


def test_freshness_thresholds_fit_eastasia_cadence():
    """月度键按月首日起算:按期发布的东亚月度表不得被判超龄(误报狼来了),
    真实断流(月度表停在一年前)必须报出。"""
    from src.tools import freshness
    today = _dt.date(2026, 12, 1)
    healthy = {
        "korea_flash": "2026-11-30",
        "korea_motie": "2026-11",                       # 12-01 当天已发 11 月
        "korea_kcs_monthly": "2026-09", "korea_kcs_item": "2026-09",
        "korea_kcs_partner": "2026-09",                 # T+6 周:10 月表约 12-12 到
        "partner_monthly": "2026-11", "tw_item": "2026-11", "tw_item_partner": "2026-11",
        "vn_item_monthly": "2026-10", "vn_fast_monthly": "2026-11",
    }
    ea = set(EASTASIA)
    assert ea <= {c.module for c in registry.COLLECTORS}
    found = {f["module"] for f in freshness.evaluate(healthy, today)} & ea
    assert found == set(), found
    stale = freshness.evaluate({**healthy, "korea_motie": "2025-12"}, today)
    assert [f["table"] for f in stale if f["module"] == "koreamotie"] == ["korea_motie"]


def test_subprocess_env_strips_eastasia_keys_and_redacts(monkeypatch):
    """COMTRADE_KEY(遗留防泄漏) / KOREA_AI_API_KEY 同受子进程白名单与日志脱敏保护。"""
    from src.tools import run_one
    monkeypatch.setenv("COMTRADE_KEY", "comtrade-secret-abcdef123456")
    monkeypatch.setenv("KOREA_AI_API_KEY", "sk-" + "k" * 24)
    monkeypatch.setattr(config, "PROXY", "")
    env = run_one._build_subprocess_env("koreacustoms")
    assert "COMTRADE_KEY" not in env and "KOREA_AI_API_KEY" not in env
    out = config.redact_secrets(
        "Ocp-Apim-Subscription-Key: header-secret-998877 "
        "Authorization: Bearer " + "sk-" + "k" * 24 + " "
        "key=comtrade-secret-abcdef123456")
    assert "header-secret-998877" not in out
    assert "comtrade-secret-abcdef123456" not in out
    assert ("sk-" + "k" * 24) not in out


# ---------- 二轮深度优化回归（2026-12-02） ----------

def _load_patient_tp():
    if str(_PATIENT) not in sys.path:
        sys.path.insert(0, str(_PATIENT))
    import tp
    return tp


@pytest.mark.skipif(not _has_mount, reason="挂载不在场(独立运行/CI):跳过")
def test_eastasia_ampersand_goods_and_navigation(tmp_path):
    """含 & 的越南品名经边界转义后仍准确命中中文词典,且顶部导航与 §八 状态行齐全。"""
    db, _ = _load_console()
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_eastasia(conn)
    cur = conn.cursor()
    ms = _months(14)
    for g in ("Computers, Electronical products & parts", "Cassava & products"):
        for dest in ("WORLD", "China, PR"):
            for j, m in enumerate(ms):
                _ins(cur, "vn_item_monthly", flow="X", goods=g, dest=dest,
                     month=m, value_usd_m=5000.0 + j * 500, qty_t=200.0)
    conn.commit()
    try:
        _, html_out = _build(tmp_path, conn)
    finally:
        conn.close()

    assert "<nav class='topnav'" in html_out
    for href in ("href='#s1'", "href='#anomaly'", "href='#s8'",
                 "href='#eastasia'", "href='#ea-kr'", "href='#ea-tw'", "href='#ea-vn'"):
        assert href in html_out
    assert "台湾 MOF · 品目级(Table 6-9)" in html_out
    assert "越南 NSO · 越语站快报(M+6)" in html_out
    vn = html_out[html_out.index("id='ea-vn'"):]
    assert "电脑电子产品及零件" in vn
    assert "木薯及制品" in vn
    assert "<script>alert(1)</script>" not in html_out


@pytest.mark.skipif(not _has_mount, reason="挂载不在场(独立运行/CI):跳过")
def test_vnfast_cross_year_and_incremental_db_archival(monkeypatch):
    """vnfast 跨年 12 月/四季度(iv)正确回退上年,增量模式复用 SQLite 历史档案仅拉缺月与近 2 月。"""
    tp = _load_patient_tp()
    vf = tp.vnfast
    assert vf._SLUG_MONTH["iv"] == 12
    assert vf._infer_year(2027, 1, 12) == 2026
    assert vf._infer_year(2026, 5, 5) == 2026
    # 验证 _posts 正则匹配 2027/01 发布的 quy-iv-va-nam-2026 → 归入 2026-12
    dec_url = (
        "https://www.nso.gov.vn/tin-tuc-thong-ke/2027/01/"
        "bao-cao-tinh-hinh-kinh-te-xa-hoi-quy-iv-va-nam-2026/"
    )
    monkeypatch.setattr(
        vf, "_get",
        lambda url, binary=False, retries=3: (
            f'<a href="{dec_url}">Q4</a>'
            if url.endswith("/bao-cao-tinh-hinh-kinh-te-xa-hoi-hang-thang/")
            else ""
        ),
    )
    monkeypatch.setattr(vf.time, "sleep", lambda *_: None)
    assert vf._posts(known_months=set()) == [("2026-12", dec_url)]

    conn = sqlite3.connect(":memory:")
    conn.executescript(tp.db.SCHEMA)
    # 预先在 DB 中存好 2026-01 ~ 2026-03 历史
    for i, (exp, imp, us_c, cn_c) in enumerate(
        [(30.0, 28.0, 10.0, 12.0), (32.0, 29.0, 21.0, 25.0), (35.0, 31.0, 33.0, 39.0)], 1
    ):
        conn.execute(
            "INSERT INTO vn_fast_monthly VALUES (?,?,?,?,?,?,?)",
            (f"2026-{i:02d}", exp, imp, us_c, cn_c, f"https://u/{i}", "2026-04-06"),
        )
    conn.commit()

    fetched_months = []
    posts = [
        ("2026-01", "https://u/1"),
        ("2026-02", "https://u/2"),
        ("2026-03", "https://u/3"),
        ("2026-04", "https://u/4"),
    ]
    monkeypatch.setattr(vf, "_posts", lambda known_months=None: posts)

    def fake_get(url, binary=False, retries=3):
        fetched_months.append(url)
        if url.endswith("/4"):
            return (
                "Kim ngạch xuất khẩu hàng hóa tháng 4/2026 đạt 40,0 tỷ USD. "
                "Kim ngạch nhập khẩu hàng hóa tháng 4/2026 đạt 36,0 tỷ USD. "
                "Hoa Kỳ là thị trường xuất khẩu lớn nhất của Việt Nam với kim ngạch đạt 48,0 tỷ USD. "
                "Trung Quốc là thị trường nhập khẩu lớn nhất của Việt Nam với kim ngạch đạt 55,0 tỷ USD."
            )
        return (
            "Kim ngạch xuất khẩu hàng hóa tháng 3/2026 đạt 35,0 tỷ USD. "
            "Kim ngạch nhập khẩu hàng hóa tháng 3/2026 đạt 31,0 tỷ USD. "
            "Hoa Kỳ là thị trường xuất khẩu lớn nhất của Việt Nam với kim ngạch đạt 33,0 tỷ USD. "
            "Trung Quốc là thị trường nhập khẩu lớn nhất của Việt Nam với kim ngạch đạt 39,0 tỷ USD."
        )

    monkeypatch.setattr(vf, "_get", fake_get)
    monkeypatch.setattr(vf.time, "sleep", lambda *_: None)
    try:
        vf.run(conn, {}, backfill=False)
        # 2026-01 / 2026-02 已在 DB 档案中,不应被重新抓取
        assert "https://u/1" not in fetched_months
        assert "https://u/2" not in fetched_months
        assert "https://u/4" in fetched_months
        row = conn.execute(
            "SELECT exp_total, imp_total, imp_from_chn, extra FROM partner_monthly "
            "WHERE country='VN' AND date='2026-04'"
        ).fetchone()
        assert row is not None
        assert row[0] == pytest.approx(40000.0)
        assert row[2] == pytest.approx(16000.0)   # 55.0 - 39.0 = 16.0B = 16000M (依赖 DB 中 2026-03 累计基线)
        assert json.loads(row[3])["exp_to_us"] == pytest.approx(15000.0)
    finally:
        conn.close()


@pytest.mark.skipif(not _has_mount, reason="挂载不在场(独立运行/CI):跳过")
def test_vietnam_optional_404_and_finalized_prev_year_skip(monkeypatch):
    """vietnam 在 1-3 月当年新帖 404 时静默跳过,4-12 月若上年 12 月已双表定稿则跳过上年重下。"""
    import urllib.error
    tp = _load_patient_tp()
    vn = tp.vietnam

    def raise_404(url, retries=3):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(vn, "_get", raise_404)
    assert vn._post_file_urls(2027, optional=True) == {}

    # 验证 4-12 月上年已定稿时跳过上年
    conn = sqlite3.connect(":memory:")
    conn.executescript(tp.db.SCHEMA)
    conn.execute(
        "INSERT INTO partner_monthly(country, date, exp_total, imp_total, exp_to_chn, imp_from_chn, extra) "
        "VALUES ('VN','2025-12',30000,28000,5000,9000,'{}')"
    )
    conn.execute("INSERT INTO vn_item_monthly VALUES ('X','Telephones','WORLD','2025-12',1000,10)")
    conn.commit()
    called_years = []

    class _FakeDate(_dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 8, 15)

    monkeypatch.setattr(vn, "date", _FakeDate)
    monkeypatch.setattr(vn, "_discover_year_urls", lambda: {})
    monkeypatch.setattr(vn, "_post_file_urls", lambda y, **kw: called_years.append(y) or {})
    try:
        vn.run(conn, {}, backfill=False)
        assert called_years == [2026]
    finally:
        conn.close()


@pytest.mark.skipif(not _has_mount, reason="挂载不在场(独立运行/CI):跳过")
def test_eastasia_console_slimming_invariants():
    """以控制台消费为基准的精简不变式:无 .topnav CSS 冲突,且各源只写控制台消费子集。"""
    _, rc = _load_console()
    tp = _load_patient_tp()
    # §九 内部子导航使用 .ea-nav,不得覆写顶层 reality_console 的 .topnav 样式
    assert ".topnav" not in rc._eastasia.EASTASIA_CSS
    assert ".ea-nav" in rc._eastasia.EASTASIA_CSS
    # 台湾品目伙伴只保留 CHN / USA
    assert tp.taiwanitem._PARTNERS == [("Mainland China", "CHN"), ("U.S.A.", "USA")]
    # 越南跳过未消费的 E03,且 vn_item_monthly 仅入库 3 个控制台消费目标
    assert 3 not in tp.vietnam._EFILE
    assert tp.vietnam._CONSOLE_DESTS == frozenset({"WORLD", "China, PR", "United States"})
    # MOTIE 仅解析 kind='item' 的 20 品目表
    items_block = " ".join(
        f"{nm} {10 + i}.5 ({'△' if i % 2 else '+'}{i + 1}.2)"
        for i, nm in enumerate(tp.koreamotie._ITEMS)
    )
    sample_html = (
        "<html><body>‘26.10월 수출입동향 26.10월 수출은 전년 동월 대비 10.5% 증가한 600억 달러. "
        f"증감률 (%) 】 {items_block}</body></html>"
    )
    month, rows = tp.koreamotie._parse_article(sample_html)
    assert month == "2026-10"
    assert len(rows) == 20 and all(r[0] == "item" for r in rows)
    assert rows[0] == ("item", "반도체", pytest.approx(1050.0), pytest.approx(1.2))
    assert rows[1] == ("item", "디스플레이", pytest.approx(1150.0), pytest.approx(-2.2))


@pytest.mark.skipif(not _has_mount, reason="挂载不在场(独立运行/CI):跳过")
def test_taiwan_yoy_word_order_and_empty_hub_guard(monkeypatch):
    """台湾验证支持繁体「年增56.6%/年減3.2%」正反语序;枢纽页空 HTML 不触发 95 个月直链扫描。"""
    tp = _load_patient_tp()
    tw = tp.taiwan

    monkeypatch.setattr(
        tw, "_verify_titles_tw",
        lambda q, proxy=None: [("台灣10月出口年增56.6% 創歷史新高", "cna.com.tw")],
    )
    v, ev, dom = tw._verify_one_tw("2026-10", 967.6, 56.6)
    assert v == "verified" and dom == "cna.com.tw"

    monkeypatch.setattr(
        tw, "_verify_titles_tw",
        lambda q, proxy=None: [("台灣10月出口年減3.2%", "udn.com")],
    )
    v2, _, _ = tw._verify_one_tw("2026-10", 300.0, -3.2)
    assert v2 == "verified"

    # 空枢纽页不得进入 _direct_month 循环
    conn = sqlite3.connect(":memory:")
    conn.executescript(tp.db.SCHEMA)
    direct_calls = []
    monkeypatch.setattr(tw, "_http", lambda *a, **kw: "<html></html>")
    monkeypatch.setattr(tw, "_direct_month", lambda *a, **kw: direct_calls.append(a) or 0)
    monkeypatch.setattr(tw, "verify_pending", lambda *a, **kw: None)
    try:
        tw.run(conn, {}, backfill=False)
        assert direct_calls == []
    finally:
        conn.close()


def test_agent_secondary_hosts_proxy_and_collector_source_folding(monkeypatch):
    """次级官方主机统一纳入 http_probe 白名单与代理路由;已退役 web.archive.org 移出白名单;大采集器折叠后保留 def run(。"""
    from src.tools import http_probe, read_runbook

    assert http_probe._allowed("https://service.mof.gov.tw/public/Data/x.ods")
    assert not http_probe._allowed("https://web.archive.org/cdx/search/cdx")
    assert not http_probe._allowed("https://evil.example/steal")
    assert "service.mof.gov.tw" in http_probe._proxy_hosts()
    assert "web.archive.org" not in http_probe._proxy_hosts()

    if _has_mount:
        monkeypatch.setattr(config, "TP_ROOT", _PATIENT)
        for mod in ("koreakcs", "koreacustoms", "taiwan", "vietnam"):
            src_txt = read_runbook.collector_source(mod)
            assert "def run(" in src_txt, f"{mod} collector_source 截断丢失 def run("


def test_canary_eastasia_date_cols_and_shared_table_filter(tmp_path):
    """canary 对共享表及按需收缩后的东亚表按行级条件隔离,兼容生产库既有非消费历史行。"""
    from src.codeagent import canary as C

    prod_db = tmp_path / "prod.db"
    snap_db = tmp_path / "snap.db"
    for p in (prod_db, snap_db):
        conn = sqlite3.connect(p)
        conn.execute(
            "CREATE TABLE partner_monthly("
            "date TEXT, country TEXT, exp_total REAL, PRIMARY KEY(date, country))"
        )
        conn.execute(
            "CREATE TABLE korea_motie("
            "month TEXT, kind TEXT, name TEXT, value_usd REAL, PRIMARY KEY(month, kind, name))"
        )
        conn.execute(
            "CREATE TABLE korea_kcs_item("
            "month TEXT, flow TEXT, code TEXT, lvl INTEGER, usd REAL, PRIMARY KEY(month, flow, code))"
        )
        conn.execute(
            "CREATE TABLE tw_item_partner("
            "month TEXT, flow TEXT, item TEXT, partner TEXT, value_usd REAL, "
            "PRIMARY KEY(month, flow, item, partner))"
        )
        conn.execute(
            "CREATE TABLE vn_item_monthly("
            "flow TEXT, goods TEXT, dest TEXT, month TEXT, value_usd_m REAL, "
            "PRIMARY KEY(flow, goods, dest, month))"
        )
        for i in range(1, 11):
            m = f"2026-{i:02d}"
            conn.execute("INSERT INTO partner_monthly VALUES (?, 'TW', ?)", (m, float(i)))
            conn.execute("INSERT INTO partner_monthly VALUES (?, 'VN', ?)", (m, float(i * 10)))
            conn.execute("INSERT INTO korea_motie VALUES (?, 'item', '반도체', ?)", (m, float(i)))
            conn.execute("INSERT INTO korea_motie VALUES (?, 'region', '중국', ?)", (m, float(i * 2)))
            conn.execute("INSERT INTO korea_kcs_item VALUES (?, 'X', '43300', 3, ?)", (m, float(i)))
            conn.execute("INSERT INTO korea_kcs_item VALUES (?, 'X', '43000', 2, ?)", (m, float(i * 3)))
            conn.execute("INSERT INTO tw_item_partner VALUES (?, 'X', 'IC', 'CHN', ?)", (m, float(i)))
            conn.execute("INSERT INTO tw_item_partner VALUES (?, 'X', 'IC', 'DEU', ?)", (m, float(i * 4)))
            conn.execute("INSERT INTO vn_item_monthly VALUES ('X', 'Phone', 'WORLD', ?, ?)", (m, float(i)))
            conn.execute("INSERT INTO vn_item_monthly VALUES ('X', 'Phone', 'Japan', ?, ?)", (m, float(i * 5)))
        conn.commit()
        conn.close()

    tw_probes = C.trim_overlap_window("taiwan", snap_db)
    assert len(tw_probes["partner_monthly"]) == 3
    assert all(cc == "TW" for _, cc in tw_probes["partner_monthly"])
    # 篡改 snap 中 VN 行不得影响 taiwan 的对拍(因为行级隔离 country='TW')
    conn = sqlite3.connect(snap_db)
    conn.execute("UPDATE partner_monthly SET exp_total = 999999 WHERE country = 'VN'")
    for d, cc in tw_probes["partner_monthly"]:
        conn.execute("INSERT OR REPLACE INTO partner_monthly VALUES (?, ?, ?)", (d, cc, float(int(d[5:7]))))
    conn.commit()
    conn.close()
    res_tw = C.overlap_check("taiwan", snap_db, prod_db, probe_keys=tw_probes)
    assert res_tw["ok"] and res_tw["mismatched"] == 0

    # 校验 4 个按控制台消费范围收缩的采集器行级过滤条件
    motie_probes = C.trim_overlap_window("koreamotie", snap_db)
    assert motie_probes["korea_motie"] and all(k == "item" for _, k, _ in motie_probes["korea_motie"])
    kcs_probes = C.trim_overlap_window("koreakcs", snap_db)
    assert kcs_probes["korea_kcs_item"] and all(c == "43300" for _, _, c in kcs_probes["korea_kcs_item"])
    twi_probes = C.trim_overlap_window("taiwanitem", snap_db)
    assert twi_probes["tw_item_partner"] and all(p == "CHN" for *_, p in twi_probes["tw_item_partner"])
    vn_probes = C.trim_overlap_window("vietnam", snap_db)
    assert vn_probes["vn_item_monthly"] and all(d == "WORLD" for _, _, d, _ in vn_probes["vn_item_monthly"])
    # 既有非消费历史行在 snap 中完整留存
    conn = sqlite3.connect(snap_db)
    assert conn.execute("SELECT COUNT(*) FROM korea_motie WHERE kind='region'").fetchone()[0] == 10
    assert conn.execute("SELECT COUNT(*) FROM korea_kcs_item WHERE lvl=2").fetchone()[0] == 10
    assert conn.execute("SELECT COUNT(*) FROM tw_item_partner WHERE partner='DEU'").fetchone()[0] == 10
    assert conn.execute("SELECT COUNT(*) FROM vn_item_monthly WHERE dest='Japan'").fetchone()[0] == 10
    conn.close()


def test_freshness_partner_monthly_partitioned_by_country():
    """partner_monthly 提供分片键时,TW 与 VN 独立判超龄、互不遮蔽。"""
    from src.tools import freshness
    today = _dt.date(2026, 12, 1)
    base = {t: "2026-11-30" for t in freshness.CADENCE}
    base.update({
        "partner_monthly": "2026-11",
        "partner_monthly:TW": "2025-12",
        "partner_monthly:VN": "2026-11",
    })
    findings = freshness.evaluate(base, today)
    assert [(f["table"], f["module"]) for f in findings] == [("partner_monthly:TW", "taiwan")]

    base["partner_monthly:TW"] = "2026-11"
    base["partner_monthly:VN"] = "2025-12"
    findings_vn = freshness.evaluate(base, today)
    assert [(f["table"], f["module"]) for f in findings_vn] == [("partner_monthly:VN", "vietnam")]
