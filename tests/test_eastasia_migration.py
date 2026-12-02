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

EASTASIA = ("koreacustoms", "koreaten", "koreamotie", "koreahs", "koreakcs",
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
    _ins(cur, "korea_hs_monthly", month=last, hs="8542", flow="X", partner=0, value_usd=1e9)
    _ins(cur, "korea_tenraw", channel="kcs_news", period=last, seg="M", basis="final",
         title=f"title{XSS}", pub_date="2099-12-31", url=f"url{XSS}", fmt="prose",
         raw=f"raw{XSS}", extra=json.dumps({"attachments": [{"name": XSS}]}),
         fetched_at="2099-12-31")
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
    """14 张东亚表的全部外部文本字段(含 JSON 叶子)注入探针后:页面与 SVG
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
        "  [koreaten] x.hwp 下载失败(timed out),放弃",
        "[koreakcs] HS6 第2块失败(HTTP 500),用已取部分续跑",
        "[koreacustoms] 列表第 2 页失败,冷却 45s 重试",
        "[vnfast] 2026-11 抓取/解析失败,跳过: KeyError",
    ):
        assert N._has_silent_degradation(tail) is not None, tail


def test_freshness_thresholds_fit_eastasia_cadence():
    """月度键按月首日起算:按期发布的东亚月度表不得被判超龄(误报狼来了),
    真实断流(Comtrade 停在一年前)必须报出。"""
    from src.tools import freshness
    today = _dt.date(2026, 12, 1)
    healthy = {
        "korea_flash": "2026-11-30", "korea_tenraw": "2026-11-30",
        "korea_motie": "2026-11",                       # 12-01 当天已发 11 月
        "korea_kcs_monthly": "2026-09", "korea_kcs_item": "2026-09",
        "korea_kcs_partner": "2026-09",                 # T+6 周:10 月表约 12-12 到
        "korea_hs_monthly": "2026-10",
        "partner_monthly": "2026-11", "tw_item": "2026-11", "tw_item_partner": "2026-11",
        "vn_item_monthly": "2026-10", "vn_fast_monthly": "2026-11",
    }
    ea = set(EASTASIA)
    assert ea <= {c.module for c in registry.COLLECTORS}
    found = {f["module"] for f in freshness.evaluate(healthy, today)} & ea
    assert found == set(), found
    stale = freshness.evaluate({**healthy, "korea_hs_monthly": "2025-12"}, today)
    assert [f["table"] for f in stale if f["module"] == "koreahs"] == ["korea_hs_monthly"]


def test_subprocess_env_strips_eastasia_keys_and_redacts(monkeypatch):
    """COMTRADE_KEY / KOREA_AI_API_KEY 同受子进程白名单与日志脱敏保护。"""
    from src.tools import run_one
    monkeypatch.setenv("COMTRADE_KEY", "comtrade-secret-abcdef123456")
    monkeypatch.setenv("KOREA_AI_API_KEY", "sk-" + "k" * 24)
    monkeypatch.setattr(config, "PROXY", "")
    env = run_one._build_subprocess_env("koreahs")
    assert "COMTRADE_KEY" not in env and "KOREA_AI_API_KEY" not in env
    out = config.redact_secrets(
        "Ocp-Apim-Subscription-Key: header-secret-998877 "
        "Authorization: Bearer " + "sk-" + "k" * 24 + " "
        "key=comtrade-secret-abcdef123456")
    assert "header-secret-998877" not in out
    assert "comtrade-secret-abcdef123456" not in out
    assert ("sk-" + "k" * 24) not in out
