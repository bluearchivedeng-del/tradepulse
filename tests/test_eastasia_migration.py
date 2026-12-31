"""东亚外贸板块(§八,2026-12-01 迁自 ship-pulse)集成回归。

覆盖迁移时暴露的四类缺陷:外部字段 HTML 转义(原 console.py 零转义)、半份
数据不得拖垮整页、§八 与其余八节的故障隔离、Agent 侧对东亚采集器的约定
(出站白名单见 test_registry;此处覆盖哨兵阈值、密钥剥离与脱敏)。
"""
import datetime as _dt
import json
import sqlite3

import pytest

import src.config as config
from src import registry

EASTASIA = ("koreacustoms", "koreakcs",
            "taiwan", "taiwanitem", "vietnam", "vnfast")

XSS = "<script>alert(1)</script><img src=x onerror=fetch('/.env')>"
ATTR = "\"' onmouseover='alert(1)"          # 属性上下文逃逸探针


@pytest.fixture
def eastasia_console(runtime_root, load_reality_console):
    if not (runtime_root / "skills" / "tp-console" / "sections" / "eastasia" / "__init__.py").exists():
        pytest.skip("挂载不在场(独立运行/CI):跳过")
    return load_reality_console("rc_eastasia_mod")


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


def _build(rc, runtime_root, tmp_path, conn):
    rc.ROOT = tmp_path
    rc.CHARTS = tmp_path / "charts"
    rc.DATA = tmp_path / "data"
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    rc.build(conn, cfg)
    return rc, (tmp_path / "index.html").read_text(encoding="utf-8")


_RAWS = ("<script>alert(1)</script>", "<img src=x onerror=", "\"' onmouseover='alert(1)")


def test_eastasia_external_fields_are_html_escaped(tmp_path, runtime_root, eastasia_console):
    """11 张现役东亚表的全部外部文本字段(含 JSON 叶子)注入探针后:页面与 SVG
    不得出现原样载荷;探针必须确实流到了页面(以转义形态)——证明走的是
    边界转义而非数据没渲染。"""
    db, rc = eastasia_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    _seed_eastasia(conn)
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()

    sec = html_out[html_out.index("id='eastasia'"):html_out.index("id='china'")]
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
    # 外部验证列:未知 verdict 不得把原样文本或截断实体送上屏
    assert "javascript:" not in html_out
    assert "<td>&l</td>" not in html_out
    for svg in (tmp_path / "charts").glob("ea_*.svg"):
        assert "<script>alert(1)" not in svg.read_text(encoding="utf-8"), svg.name
    # 三国子块齐全、标题层级落在 §八 之内(h3 国别 / h4 小节)，且排在 §九 发布状态之前
    for aid in ("ea-kr", "ea-tw", "ea-vn"):
        assert f"<h3 id='{aid}'>" in sec
    assert "<h2 id='ea-" not in sec
    assert html_out.index("id='eastasia'") < html_out.index("id='china'")
    assert html_out.index("id='china'") < html_out.index("id='s10'")


@pytest.mark.parametrize("seed", [
    pytest.param("flash_only", id="旬报先到,KCS 月度未到"),
    pytest.param("tw_x_only", id="台湾仅出口品目,无进口/Total 行"),
])
def test_eastasia_partial_data_does_not_break_page(tmp_path, seed, runtime_root, eastasia_console):
    """半份数据(CI 快照丢失/单腿失败)下 §八 让位或降级,其余节区照常。"""
    db, rc = eastasia_console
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
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    assert "八、东亚外贸晴雨表" in html_out
    assert "九、中国海关月报" in html_out
    assert "十、生成时钟与数据源发布状态" in html_out
    assert html_out.index("八、东亚外贸晴雨表") < html_out.index("id='china'")
    assert html_out.index("id='china'") < html_out.index("十、生成时钟与数据源发布状态")
    assert "东亚板块本次渲染失败" not in html_out


def test_eastasia_failure_is_isolated_from_other_sections(tmp_path, monkeypatch, runtime_root, eastasia_console):
    """§八 渲染异常只降级为提示,其余八节与 CSP 头不受影响。"""
    db, rc = eastasia_console

    def boom(conn, cfg, charts_dir=None):
        raise ValueError("上游改版")

    monkeypatch.setattr(rc._eastasia, "render_section", boom)
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
    finally:
        conn.close()
    assert "Content-Security-Policy" in html_out
    assert "十、生成时钟与数据源发布状态" in html_out
    assert "东亚板块本次渲染失败(ValueError)" in html_out


# ---------- Agent 侧约定 ----------


def test_freshness_thresholds_fit_eastasia_cadence():
    """月度键按月首日起算:按期发布的东亚月度表不得被判超龄(误报狼来了),
    真实断流(月度表停在一年前)必须报出。"""
    from src.tools import freshness
    today = _dt.date(2026, 12, 1)
    healthy = {
        "korea_flash": "2026-11-30",
        "korea_kcs_monthly": "2026-09", "korea_kcs_item": "2026-09",
        "korea_kcs_partner": "2026-09",                 # T+6 周:10 月表约 12-12 到
        "partner_monthly": "2026-11", "tw_item": "2026-11", "tw_item_partner": "2026-11",
        "vn_item_monthly": "2026-10", "vn_fast_monthly": "2026-11",
    }
    ea = set(EASTASIA)
    assert ea <= {c.module for c in registry.COLLECTORS}
    found = {f["module"] for f in freshness.evaluate(healthy, today)} & ea
    assert found == set(), found
    stale = freshness.evaluate({**healthy, "vn_fast_monthly": "2025-12"}, today)
    assert [f["table"] for f in stale if f["module"] == "vnfast"] == ["vn_fast_monthly"]


def test_subprocess_env_strips_eastasia_keys_and_redacts(monkeypatch, load_skill_runner):
    """COMTRADE_KEY(遗留防泄漏) / KOREA_AI_API_KEY 同受子进程白名单与日志脱敏保护。"""
    sr = load_skill_runner()
    monkeypatch.setenv("COMTRADE_KEY", "comtrade-secret-abcdef123456")
    monkeypatch.setenv("KOREA_AI_API_KEY", "sk-" + "k" * 24)
    env = sr.build_collector_env("koreacustoms")
    assert "COMTRADE_KEY" not in env and "KOREA_AI_API_KEY" not in env
    out = config.redact_secrets(
        "Ocp-Apim-Subscription-Key: header-secret-998877 "
        "Authorization: Bearer " + "sk-" + "k" * 24 + " "
        "key=comtrade-secret-abcdef123456")
    assert "header-secret-998877" not in out
    assert "comtrade-secret-abcdef123456" not in out
    assert ("sk-" + "k" * 24) not in out


# ---------- 二轮深度优化回归（2026-12-02） ----------

def test_freshness_partner_monthly_partitioned_by_country():
    """partner_monthly 提供分片键时,TW / VN / CN 独立判超龄、互不遮蔽。"""
    from src.tools import freshness
    today = _dt.date(2026, 12, 1)
    base = {t: "2026-11-30" for t in registry.CADENCE}
    base.update({
        "partner_monthly": "2026-11",
        "partner_monthly:TW": "2025-12",
        "partner_monthly:VN": "2026-11",
        "partner_monthly:CN": "2026-11",
    })
    findings = freshness.evaluate(base, today)
    assert [(f["table"], f["module"]) for f in findings] == [("partner_monthly:TW", "taiwan")]

    base["partner_monthly:TW"] = "2026-11"
    base["partner_monthly:VN"] = "2025-12"
    findings_vn = freshness.evaluate(base, today)
    assert [(f["table"], f["module"]) for f in findings_vn] == [("partner_monthly:VN", "vietnam")]

    base["partner_monthly:VN"] = "2026-11"
    base["partner_monthly:CN"] = "2025-12"
    findings_cn = freshness.evaluate(base, today)
    assert [(f["table"], f["module"]) for f in findings_cn] == [("partner_monthly:CN", "chinacustoms")]


def test_freshness_section_lists_llm_extract_legs_and_needs_review(tmp_path, runtime_root, eastasia_console):
    """§九 公告腿附表:原文留档/语义提取状态 + 同日期终值优先 + needs_review 行与未知 verdict 全转义。"""
    db, rc = eastasia_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    _ins(cur, "text_archive", source="korea_flash", item_key="2099-11-30|M|final", content="md",
         url="https://krflash/x", fetched_at="2099-12-02 09:00", title="T", raw_content="raw")
    # 同日期暂定值(早)与终值(晚)并存时，应按日期 + checked_at 展示最新终值而非按字母序 'prelim' > 'final'
    _ins(cur, "llm_extract_log", source="korea_flash", item_key="2099-11-30|M|prelim", content_hash="aa",
         verdict="corrected", raw_json="{}", checked_at="2099-12-01 09:00:00",
         model="glm-5.3", system_prompt="s", user_prompt="u", extracted_json="{}")
    _ins(cur, "llm_extract_log", source="korea_flash", item_key="2099-11-30|M|final", content_hash="ab",
         verdict="verified", raw_json="{}", checked_at="2099-12-02 10:00:00",
         model="glm-5.3", system_prompt="s", user_prompt="u", extracted_json="{}")
    _ins(cur, "llm_extract_log", source="vnfast", item_key="2099-10", content_hash="cd",
         verdict="needs_review", raw_json="{}", checked_at="2099-12-02 10:00:00",
         model="glm-5.3", system_prompt="s", user_prompt="u", extracted_json="{}",
         evidence=f"exp_b: 拦截({XSS})")
    # 已退役的 motie 历史遗留 needs_review 行不得混入现役告警
    _ins(cur, "llm_extract_log", source="motie", item_key="2025-06", content_hash="ef",
         verdict="needs_review", raw_json="{}", checked_at="2026-12-06 02:41:51",
         model="glm-5.3", system_prompt="s", user_prompt="u", extracted_json="{}",
         evidence="_min_items: 拦截(有效品目不足(1<3))")
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
        assert "公告文本腿 · 原文留档与语义提取状态" in html_out
        assert "原文留档至" in html_out and "🧠" in html_out
        assert "✅ 最新期提取通过" in html_out
        assert "⚠️ 最新期待复核(累计待复核 1)" in html_out
        assert "语义提取待复核 1 条" in html_out and "vnfast/2099-10" in html_out
        assert "motie/2025-06" not in html_out
        assert XSS not in html_out

        # 未知 verdict 同样须经 HTML 转义，防止注入
        cur.execute("UPDATE llm_extract_log SET verdict=? WHERE source='vnfast'", (XSS,))
        conn.commit()
        _, html_unk = _build(rc, runtime_root, tmp_path, conn)
        assert XSS not in html_unk
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_unk
        # 清掉现役待复核后，残留的退役 motie 不得阻止无待复核绿灯
        assert "语义提取无待复核条目(needs_review=0)" in html_unk
    finally:
        conn.close()


def test_needs_review_warnline_keeps_evidence_tail(tmp_path, runtime_root, eastasia_console):
    """warnline 的 evidence 不得截掉尾部的裁决关键信息（线上曾把「缺少必填字段(exp_usd,imp_usd)」显示成「缺少必填字段()」）。"""
    db, rc = eastasia_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    _ins(cur, "llm_extract_log", source="korea_flash", item_key="2099-11-30|M|final", content_hash="ab",
         verdict="needs_review", raw_json="{}", checked_at="2099-12-21 00:51:34",
         model="glm-5.3-flash", system_prompt="s", user_prompt="u", extracted_json="{}",
         evidence="exp_usd: 拦截(引文未在原文命中); imp_usd: 拦截(引文未在原文命中); "
                  "balance_usd: 拦截(引文未在原文命中); 缺少必填字段(exp_usd,imp_usd)")
    # 超长 evidence：首尾均保留（头部=首批拦截字段，尾部=不变式/缺字段裁决），中段才截断
    _ins(cur, "llm_extract_log", source="vnfast", item_key="2099-09", content_hash="ce",
         verdict="needs_review", raw_json="{}", checked_at="2099-12-21 00:51:34",
         model="glm-5.3-flash", system_prompt="s", user_prompt="u", extracted_json="{}",
         evidence="HEAD" + ("x" * 400) + "TAIL不变式拦截(x=1)")
    # 常规长度 evidence 含 XSS 探针：完整展示且仍全量 HTML 转义
    _ins(cur, "llm_extract_log", source="vnfast", item_key="2099-10", content_hash="cd",
         verdict="needs_review", raw_json="{}", checked_at="2099-12-21 00:51:34",
         model="glm-5.3-flash", system_prompt="s", user_prompt="u", extracted_json="{}",
         evidence=f"exp_b: 拦截({XSS})")
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
        assert "语义提取待复核 3 条" in html_out
        assert "korea_flash/2099-11-30|M|final(exp_usd: 拦截(引文未在原文命中)" in html_out
        assert "缺少必填字段(exp_usd,imp_usd)" in html_out and "缺少必填字段()" not in html_out
        assert "HEAD" in html_out and "…" in html_out and "不变式拦截(x=1)" in html_out
        assert "x" * 400 not in html_out
        assert XSS not in html_out and "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out
    finally:
        conn.close()


def test_freshness_section_korea_flash_legacy_fallback_status(tmp_path, runtime_root, eastasia_console):
    """korea_flash 尚未有新期进 text_archive/llm_extract_log 时，展示历史已入库状态而非误导待首跑。"""
    db, rc = eastasia_console
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    cur = conn.cursor()
    _ins(cur, "korea_flash", period="2099-11-30", seg="M", basis="prelim", start_day=1, end_day=30,
         exp_usd=60000.0, exp_yoy=1.0, imp_usd=50000.0, imp_yoy=1.0, balance_usd=10000.0,
         dayavg_exp_yoy=1.0, semis_usd=9000.0, title="T", url="https://x", content="body")
    conn.commit()
    try:
        _, html_out = _build(rc, runtime_root, tmp_path, conn)
        assert "历史已入库至 2099-11-30(待新期首跑 LLM 提取)" in html_out
    finally:
        conn.close()
