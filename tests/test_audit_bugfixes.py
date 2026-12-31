"""全仓深度代码审计缺陷回归测试（覆盖 src/、kernel、采集器、tp-verify、tp-extract 与 tp-console）。"""
from __future__ import annotations

import datetime as _dt
from email.message import Message
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import struct
import sys
import urllib.error
import urllib.request

import pytest

import src.config as config
from src.llm import provider
from src.mcp import AtomicToolkit
from src.orchestrator import menu as orch_menu
from src.skills import SkillIndex
from src.tools import query_db


def _biff_rec(rid: int, body: bytes) -> bytes:
    return struct.pack("<HH", rid, len(body)) + body


def _load_verifier(runtime_root: Path):
    spec = importlib.util.spec_from_file_location(
        "tp_verify_audit_mod", runtime_root / "skills" / "tp-verify" / "verifier.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_reduce(runtime_root: Path):
    spec = importlib.util.spec_from_file_location(
        "tp_reduce_audit_mod", runtime_root / "skills" / "tp-extract" / "reduce.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ==================== 1. src/ 模块回归 ====================


def test_menu_pending_extracts_populates_counts_without_llm_extract_log(tmp_path):
    """无 llm_extract_log 表时，collect_pending_extracts 须正确统计 text_archive 待提数。"""
    db_file = tmp_path / "fresh.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE text_archive (source TEXT, item_key TEXT)")
    conn.executemany(
        "INSERT INTO text_archive VALUES (?, ?)",
        [("korea_flash", "k1"), ("korea_flash", "k2"), ("vnfast", "2026-11")],
    )
    conn.commit()
    conn.close()

    res = orch_menu.collect_pending_extracts(db_path=db_file, tp_root=tmp_path)
    assert res == {"korea_flash": 2, "vnfast": 1}


def test_mcp_twse_code_map_uses_ky_registration(tmp_path, runtime_root):
    """MCP 台股码表 registration 枚举须与实库一致为 ky（非 foreign）。"""
    from tp import db

    db_file = tmp_path / "tp.db"
    conn = sqlite3.connect(db_file)
    db.ensure_schema(conn)
    conn.execute(
        "INSERT INTO tw_revenue_monthly VALUES('2026-11','TWSE','ky','3661','世芯-KY','半導體業',"
        "1000,900,800,10,20,NULL,NULL,NULL,'-',0,'2026-12-11')"
    )
    conn.commit()
    conn.close()

    tk = AtomicToolkit(db_path=db_file, tp_root=runtime_root)
    cat = tk.call("get_data_catalog", {"tables": ["tw_revenue_monthly"]})
    reg = cat["code_maps"]["tw_revenue_monthly"]["registration"]
    assert "ky" in reg and "foreign" not in reg


def test_query_db_allows_inline_comment_and_blocks_quoted_dash_bypass(tmp_path):
    """合法行尾注释含写关键字应放行；引号内含 -- 企图绕过写关键字检查须拦截。"""
    db_file = tmp_path / "q.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, val TEXT)")
    conn.execute("INSERT INTO demo VALUES (1, 'ok')")
    conn.commit()
    conn.close()

    ok = query_db.query("SELECT id, val FROM demo -- update window & delete cache", db_path=db_file)
    assert ok["ok"] is True and ok["rows"] == [[1, "ok"]]

    # 攻击载荷：双引号标识符中夹带 -- 试图让后续 DELETE 被当成注释剥离
    bypass = query_db.query(
        'WITH x AS (SELECT "a--b" FROM demo) DELETE FROM demo',
        db_path=db_file,
    )
    assert bypass["ok"] is False


def test_skill_loader_tiny_max_chars_does_not_negative_slice(tmp_path):
    """SkillIndex.load 在 0 < max_chars < 16 时不得因负切片返回几乎全文。"""
    sk = tmp_path / "skills" / "demo-skill" / "SKILL.md"
    sk.parent.mkdir(parents=True)
    sk.write_text("---\nname: demo-skill\ndescription: test\n---\n" + ("A" * 200), encoding="utf-8")
    idx = SkillIndex([(tmp_path / "skills", "research")])
    res = idx.load("demo-skill", max_chars=10)
    assert res["ok"] is True
    assert res["truncated"] is True
    assert len(res["content"]) <= 10


def test_provider_reserves_max_tokens_and_avoids_consecutive_user_messages(monkeypatch):
    """extra_body 传入 max_tokens 不得绕过截断/空内容抬升；空内容重试不得拼出连续两条 user 消息。"""
    captured = []

    class _Resp:
        def __init__(self, body):
            self._body = body
            self.status_code = 200
            self.headers = {}

        def raise_for_status(self):
            pass

        def json(self):
            return self._body

    bodies = [
        {"choices": [{"message": {"content": "", "reasoning_content": "thought"}}],
         "usage": {"prompt_tokens": 10, "completion_tokens": 128, "total_tokens": 138}},
        {"choices": [{"message": {"content": '{"ok": true}'}}],
         "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25}},
    ]

    class _Client:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, headers=None, json=None):
            captured.append(json)
            return _Resp(bodies[len(captured) - 1])

    monkeypatch.setattr(provider.httpx, "Client", _Client)
    monkeypatch.setattr(config, "llm_trace_enabled", lambda: False)
    # 已配置 Langfuse 的本地环境：关掉 tracing 判定，避免真实 SDK 客户端懒初始化与后台导出线程渗入单测
    from src.observability import langfuse as lf_mod
    monkeypatch.setattr(lf_mod, "is_tracing_active", lambda: False)

    out = provider.call_openai_json(
        base_url="https://api.example.com",
        api_key="sk-test-key-00000000000000",
        model="demo-model",
        system_prompt="sys",
        user_content="hello",
        validator=lambda d: "" if d.get("ok") else "bad",
        usage=provider.new_usage(),
        label="test_max_tok",
        max_tokens=128,
        extra_body={"max_tokens": 999, "reasoning_effort": "low"},
    )
    assert out == {"ok": True}
    assert captured[0]["max_tokens"] == 128
    assert "max_tokens" not in captured[1]
    assert captured[1]["reasoning_effort"] == "low"
    roles = [m["role"] for m in captured[1]["messages"]]
    assert roles == ["system", "user"]


# ==================== 2. kernel / tp-verify / tp-extract 回归 ====================


def test_biffread_rk_sst_boundsheet_label_formula_fixes():
    """BIFF8 解析器：负 RK 整数、SST 偏移与 cext 字节长度、多表/嵌套图表 BOF、LABEL 与 FORMULA 标记。"""
    from tp import biffread

    # 1. 负整数 RK 与 ÷100 标志
    raw_neg100 = (((-100) << 2) & 0xFFFFFFFF) | 2
    assert biffread._rk_to_double(raw_neg100) == -100.0
    raw_neg1 = (((-100) << 2) & 0xFFFFFFFF) | 3
    assert biffread._rk_to_double(raw_neg1) == -1.0

    # 2. SST 偏移=0，cext 为字节数（非 *4），短缓冲安全返回 []
    assert biffread._parse_sst(b"\x00\x00\x00\x00") == []
    # 字符串 0 含 fExtSt(flags=4) cext=3 字节，字符串 1 为普通 "World"
    s0 = struct.pack("<HBI", 2, 4, 3) + b"Hi" + b"\xaa\xbb\xcc"
    s1 = struct.pack("<HB", 5, 0) + b"World"
    sst_body = struct.pack("<II", 2, 2) + s0 + s1
    assert biffread._parse_sst(sst_body) == ["Hi", "World"]

    # 3. Workbook：Globals BOF(0x0005) + 2 张 BOUNDSHEET + Sheet1(含嵌套图表 BOF 0x0020 + LABEL + FORMULA) + Sheet2
    bs1 = struct.pack("<IBBBB", 0, 0, 0, 2, 0) + b"S1"
    bs2 = struct.pack("<IBBBB", 0, 0, 0, 2, 0) + b"S2"
    # IEEE-754 double 0.189 的最低字节是 0xFE，旧逻辑会误删
    val_lsb_fe = 0.189
    assert struct.pack("<d", val_lsb_fe)[0] in (0xFE, 0xFF)
    formula_num = struct.pack("<HHH", 0, 0, 0) + struct.pack("<d", val_lsb_fe)
    formula_str = struct.pack("<HHH", 0, 1, 0) + b"\x00\x00\x00\x00\x00\x00\xff\xff"
    label_ascii = struct.pack("<HHHHB", 1, 0, 0, 5, 0) + b"Total"
    label_utf16 = struct.pack("<HHHHB", 1, 1, 0, 2, 1) + "总计".encode("utf-16-le")
    rk_neg = struct.pack("<HHHI", 2, 0, 0, raw_neg100)

    stream = b"".join([
        _biff_rec(0x0809, struct.pack("<HH", 0x0600, 0x0005)),  # Globals BOF
        _biff_rec(0x0085, bs1),
        _biff_rec(0x0085, bs2),
        _biff_rec(0x00FC, sst_body),
        _biff_rec(0x000A, b""),                                 # Globals EOF
        _biff_rec(0x0809, struct.pack("<HH", 0x0600, 0x0010)),  # Sheet 1 BOF
        _biff_rec(0x0006, formula_num),
        _biff_rec(0x0006, formula_str),
        _biff_rec(0x0809, struct.pack("<HH", 0x0600, 0x0020)),  # Embedded Chart BOF
        _biff_rec(0x000A, b""),                                 # Embedded Chart EOF
        _biff_rec(0x0204, label_ascii),
        _biff_rec(0x0204, label_utf16),
        _biff_rec(0x027E, rk_neg),
        _biff_rec(0x000A, b""),                                 # Sheet 1 EOF
        _biff_rec(0x0809, struct.pack("<HH", 0x0600, 0x0010)),  # Sheet 2 BOF
        _biff_rec(0x00FD, struct.pack("<HHHI", 0, 0, 0, 1)),    # LABELSST -> "World"
        _biff_rec(0x000A, b""),                                 # Sheet 2 EOF
    ])
    sheets = biffread.read_workbook(stream)
    assert [name for name, _ in sheets] == ["S1", "S2"]
    s1_cells, s2_cells = sheets[0][1], sheets[1][1]
    assert s1_cells[(0, 0)] == pytest.approx(val_lsb_fe)
    assert (0, 1) not in s1_cells
    assert s1_cells[(1, 0)] == "Total"
    assert s1_cells[(1, 1)] == "总计"
    assert s1_cells[(2, 0)] == -100.0
    assert s2_cells[(0, 0)] == "World"


def test_parse_num_rejects_nonfinite_and_strip_scripts_handles_ws():
    """parse_num 拒绝 NaN/Inf；strip_scripts 兼容带尾随空白的结束标签。"""
    from tp import parse

    assert parse.parse_num(float("nan")) is None
    assert parse.parse_num(float("inf")) is None
    assert parse.parse_num("NaN") is None
    assert parse.parse_num("Infinity") is None
    assert parse.parse_num("1,234.5*") == 1234.5
    assert parse.strip_scripts("<p>ok</p><script>evil()</script ><p>end</p>") == "<p>ok</p><p>end</p>"


def test_verifier_korea_cross_skips_zero_semis_without_crashing(tmp_path, runtime_root):
    """korea_flash.semis_usd == 0 时 _det_korea_cross 不应除零拖垮整组守门。"""
    from tp import db

    ver = _load_verifier(runtime_root)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, exp_usd, imp_usd, balance_usd, semis_usd)"
        " VALUES('2026-09-30','M','final',50000,40000,10000,0.0)"
    )
    conn.execute(
        "INSERT INTO korea_flash(period, seg, basis, exp_usd, imp_usd, balance_usd, semis_usd)"
        " VALUES('2026-10-31','M','final',50000,40000,10000,10000.0)"
    )
    conn.execute(
        "INSERT INTO korea_kcs_item(month, flow, code, lvl, name, usd)"
        " VALUES('2026-09','X','44300',3,'반도체',10000000000.0)"
    )
    conn.execute(
        "INSERT INTO korea_kcs_item(month, flow, code, lvl, name, usd)"
        " VALUES('2026-10','X','44300',3,'반도체',10100000000.0)"
    )
    conn.commit()
    res = ver.run(conn, modules=["korea_cross"], report_dir=tmp_path)
    assert any(r["item_key"] == "semis|2026-10-31" and r["verdict"] == "verified" for r in res)
    conn.close()


def test_reduce_flushes_unclosed_table_on_truncated_html(runtime_root):
    """截断 HTML 含未闭合 <table> 时，html_to_md 不得丢弃表内内容。"""
    red = _load_reduce(runtime_root)
    md = red.html_to_md("<table><tr><th>指标</th><th>数值</th></tr><tr><td>出口</td><td>600</td></tr>")
    assert "出口" in md and "600" in md


# ==================== 3. 采集器回归 ====================


def test_fgis_january_weeks_allowed_and_header_only_rejected(monkeypatch):
    """FGIS 年初 1–2 月少量合法周数应放行；历史年仅含表头空 CSV 须拒绝。"""
    from tp import context as fgis, db

    class _FakeDate(_dt.date):
        @classmethod
        def today(cls):
            return cls(2027, 1, 25)

    monkeypatch.setattr(fgis, "date", _FakeDate)
    monkeypatch.setattr(fgis.time, "sleep", lambda _s: None)

    def _csv_for_weeks(weeks):
        header = [""] * 15
        header[0] = "Thursday"
        header[8] = "Grain"
        header[14] = "Destination"
        lines = [",".join(header)]
        for w in weeks:
            row = [""] * 15
            row[0] = w
            row[8] = "SOYBEANS"
            row[13] = "1000000"
            row[14] = "CHINA"
            lines.append(",".join(row))
        return "\n".join(lines)

    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    monkeypatch.setattr(fgis, "_get", lambda _u: _csv_for_weeks(["20270107", "20270114"]))
    n = fgis.collect_fgiss(conn, [2027])
    assert n == 2

    # 历史年仅返回表头（0 周）必须报错而不是静默放行
    monkeypatch.setattr(fgis, "_get", lambda _u: _csv_for_weeks([]))
    with pytest.raises(RuntimeError, match="仅 0 周"):
        fgis.collect_fgiss(conn, [2025])
    conn.close()


def test_esr_ascending_years_preserves_new_my_week1_and_strips_env_quotes(monkeypatch, tmp_path):
    """ESR 必须按营销年升序写入，使 9 月跨年周保留新营销年 Week 1；.env 读取须去引号。"""
    from tp import db, exportsales as esr

    # 1. _resolve_key 去引号
    monkeypatch.delenv("FAS_API_KEY", raising=False)
    fake_runtime = tmp_path / "runtime"
    fake_runtime.mkdir()
    (tmp_path / ".env").write_text('FAS_API_KEY="my-quoted-fas-key"\n', encoding="utf-8")
    monkeypatch.setattr(db, "REPO_ROOT", fake_runtime)
    key, _ = esr._resolve_key()
    assert key == "my-quoted-fas-key"

    # 2. 跨年周 2026-09-03：MY 2026 结转行 vs MY 2027 Week 1，最终应保留 MY 2027
    class _FakeDate(_dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 23)

    monkeypatch.setattr(esr, "date", _FakeDate)
    monkeypatch.setattr(esr.time, "sleep", lambda _s: None)
    monkeypatch.setattr(esr, "_resolve_key", lambda: ("TESTKEY", "test"))

    def fake_fetch(cc, pc, my, _key):
        if my == 2026:
            return [{"weekEndingDate": "2026-09-03T00:00:00", "currentMYNetSales": 0, "outstandingSales": 5000}]
        if my == 2027:
            return [{"weekEndingDate": "2026-09-03T00:00:00", "currentMYNetSales": 420000, "outstandingSales": 1200000}]
        return []

    monkeypatch.setattr(esr, "_fetch", fake_fetch)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    cfg = {"exportsales": {"start_year": 2025, "recent_years": 2,
                           "commodities": [{"code": 801}], "countries": [{"code": 5700}]}}
    esr.run(conn, cfg, backfill=False)
    row = conn.execute(
        "SELECT market_year, net_sales, outstanding FROM esr_weekly WHERE week_end='2026-09-03'"
    ).fetchone()
    assert row == (2027, 420000.0, 1200000.0)
    conn.close()


def test_psd_empty_response_preserves_history_and_raises(monkeypatch):
    """USDA PSD 接口返回空列表时不得清空 psd_annual 历史，且全空时抛错。"""
    from tp import db, usda

    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    conn.execute("INSERT INTO psd_annual VALUES('soybean','ending_stocks','World','2025/26',100.0,'1000 MT')")
    conn.commit()

    monkeypatch.setattr(usda, "fetch_psd", lambda *a, **kw: [])
    monkeypatch.setattr(usda.time, "sleep", lambda _s: None)
    monkeypatch.setattr(usda, "collect_circulars", lambda *a, **kw: None)

    with pytest.raises(RuntimeError, match="阻止清库"):
        usda.run(conn, {"psd": [{"id": "soybean", "name": "大豆", "code": "2222000"}]})
    assert conn.execute("SELECT COUNT(*) FROM psd_annual WHERE commodity='soybean'").fetchone()[0] == 1
    conn.close()


def test_vietnam_partial_e01_preserves_imp_and_fast_raises_on_page1_fail(monkeypatch):
    """越南 E02 失败时不得用 NULL 覆盖已有 imp_total 与 fast extra；vnfast 首页失败须抛错。"""
    from tp import db, net, vietnam, vnfast

    monkeypatch.setattr(net, "polite_sleep", lambda *a, **kw: None)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    conn.execute(
        "INSERT INTO partner_monthly VALUES('VN','2026-10',30000.0,28000.0,NULL,NULL,?)",
        (json.dumps({"basis": "fast"}),),
    )
    conn.commit()

    monkeypatch.setattr(vietnam, "_post_file_urls", lambda *a, **kw: {1: "https://e01", 2: "https://e02"})
    monkeypatch.setattr(
        vietnam, "_fetch_xls_grid",
        lambda u: [["Total", 0, 31000000]] if "e01" in u else (_ for _ in ()).throw(RuntimeError("e02 timeout")),
    )
    monkeypatch.setattr(vietnam, "_totals", lambda _g: {10: 31000.0})
    vietnam._year_rows(conn, 2026)

    row = conn.execute("SELECT exp_total, imp_total, extra FROM partner_monthly WHERE country='VN'").fetchone()
    assert row[0] == 31000.0
    assert row[1] == 28000.0
    assert json.loads(row[2])["basis"] == "fast"

    # vnfast 第 1 页失败必须抛错而非静默 0
    monkeypatch.setattr(vnfast, "_get", lambda _u: (_ for _ in ()).throw(RuntimeError("502")))
    with pytest.raises(RuntimeError, match="502"):
        vnfast._posts()
    conn.close()


def test_taiwan_all_months_failed_raises_and_regex_fixes(monkeypatch):
    """台湾双腿目标月全部失败须抛错触发代理重试；_hub_months 支持 Jun/Jul；_SKIP_T67 不误杀 Marine。"""
    from tp import db, net, taiwan, taiwanitem

    monkeypatch.setattr(net, "polite_sleep", lambda *a, **kw: None)
    html = (
        "<table><tr><th>CY 2026</th></tr>"
        '<tr><td><a href="/eng/singlehtml/259?cntId=a">Jun.</a></td>'
        '<td><a href="/eng/singlehtml/259?cntId=b">Jul.</a></td></tr></table>'
    )
    assert taiwan._hub_months(html) == [
        ("2026-06", "/eng/singlehtml/259?cntId=a"),
        ("2026-07", "/eng/singlehtml/259?cntId=b"),
    ]
    assert not taiwanitem._SKIP_T67.match("Marine Products")
    assert not taiwanitem._SKIP_T67.match("Tableware")
    assert taiwanitem._SKIP_T67.match("Table 6")

    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    monkeypatch.setattr(taiwan, "_http", lambda _u: html)
    with pytest.raises(RuntimeError, match="全部 2 个目标月采集失败"):
        taiwan._run_months(
            conn, {"taiwan": {"start": "2026-01"}}, True,
            tag="taiwan",
            max_sql="SELECT MAX(date) FROM partner_monthly WHERE country='TW'",
            page_fn=lambda *a: 0,
            direct_fn=lambda *a: 0,
        )
    conn.close()


def test_korea_customs_and_kcs_retry_markers_and_quotes(monkeypatch, capsys, load_skill_runner):
    """韩国关务厅标题引号/实体反转义；KCS 重试恢复与重握手异常不再误触发静默失败标记或中断重试。"""
    from tp import koreacustoms, koreakcs, net

    sr = load_skill_runner()
    assert koreacustoms._parse_title("'26년 3월 수출입 현황") is not None
    assert koreacustoms._parse_title("‘26년 3월 1일~10일 수출입 현황") is not None

    monkeypatch.setattr(
        koreacustoms, "_fetch",
        lambda _u: '<a class="nttInfoBtn" data-id="1" data-url="abcd" title="&#39;26년 3월 수출입 현황">x</a>',
    )
    items, _ = koreacustoms._list_page(1)
    assert items == [("1", "abcd", "'26년 3월 수출입 현황")]

    # KCS 第 1 次失败且 _opener 重握手也抛错，第 2 次恢复成功 → 不得中断，且日志不得命中静默失败标记
    monkeypatch.setattr(koreakcs.time, "sleep", lambda _s: None)
    monkeypatch.setattr(net, "polite_sleep", lambda *a, **kw: None)
    monkeypatch.setattr(koreakcs, "_opener", lambda: (_ for _ in ()).throw(RuntimeError("handshake timeout")))
    calls = {"n": 0}

    def flaky(_op, _chunk):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient")
        return [("2026-10", "ok")]

    res, _ = koreakcs._blocks(object(), ["2026-10"], flaky, "HS0")
    out = capsys.readouterr().out
    assert res == [("2026-10", "ok")]
    assert sr._detect_silent_failure(out) is None


def test_portwatch_http_403_429_and_pagination_transfer_limit(monkeypatch):
    """PortWatch HTTP 403 快断、429 按 Retry-After 限 2 次；exceededTransferLimit=True 小页不截断。"""
    from tp import portwatch

    def _herr(code, ra=None):
        h = Message()
        if ra is not None:
            h["Retry-After"] = str(ra)
        return urllib.error.HTTPError("https://example.com", code, f"HTTP {code}", h, io.BytesIO(b""))

    monkeypatch.setattr(portwatch, "_page_size", lambda _s: 1000)
    sleeps = []
    monkeypatch.setattr(portwatch.time, "sleep", lambda s: sleeps.append(s))

    # HTTP 403 立即熔断（1 次）
    n403 = {"n": 0}

    def open_403(_req, timeout=90):
        n403["n"] += 1
        raise _herr(403)

    monkeypatch.setattr(urllib.request, "urlopen", open_403)
    with pytest.raises(urllib.error.HTTPError):
        portwatch._fetch_page("S", "1=1", 0, retries=8)
    assert n403["n"] == 1 and sleeps == []

    # HTTP 429 收缩为 2 次且遵循 Retry-After=15
    n429 = {"n": 0}

    def open_429(_req, timeout=90):
        n429["n"] += 1
        raise _herr(429, ra=15)

    monkeypatch.setattr(urllib.request, "urlopen", open_429)
    with pytest.raises(urllib.error.HTTPError):
        portwatch._fetch_page("S", "1=1", 0, retries=8)
    assert n429["n"] == 2 and sleeps == [15]

    # _iter_rows：第 1 页仅 200 (< page_size=1000) 但 more=True，须继续翻第 2 页
    pages = [
        ([{"attributes": {"id": 1}}, {"attributes": {"id": 2}}], True),
        ([{"attributes": {"id": 3}}], False),
    ]
    monkeypatch.setattr(portwatch, "_fetch_page", lambda *a, **kw: pages.pop(0))
    got = list(portwatch._iter_rows("S", "1=1", sleep=0))
    assert [r["id"] for r in got] == [1, 2, 3]


# ==================== 4. tp-console 安全转义、崩溃与指标计算回归 ====================


def test_console_escaping_json_keys_psd_maritime_and_none_date(tmp_path, runtime_root, load_reality_console):
    """_esc_json 转义字典键；PSD/Maritime/China/_fig 转义外部日期与国家字段；空 wto_monthly 不显 None。"""
    db, rc = load_reality_console("rc_audit_escape_mod")
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    # 1. JSON 键 XSS 载荷（绕过旧 _esc_json）
    conn.execute(
        "INSERT INTO vn_item_monthly VALUES('X', ?, 'WORLD', '2099-11', 5000.0, 1.0)",
        ('{"<img src=x onerror=alert(1)>": 1}',),
    )
    conn.execute(
        "INSERT INTO vn_item_monthly VALUES('X', ?, 'WORLD', '2099-12', 6000.0, 1.0)",
        ('{"<img src=x onerror=alert(1)>": 1}',),
    )
    conn.execute("INSERT INTO partner_monthly VALUES('VN','2099-11',30000,25000,NULL,NULL,'{}')")
    conn.execute("INSERT INTO partner_monthly VALUES('VN','2099-12',31000,26000,NULL,NULL,'{}')")
    # 2. PSD 未白名单国别与快照日 XSS 载荷
    for snap, val in (("2026-11-01", 100.0), ("2026-11-12", 120.0), ("2026-11-20", 160.0)):
        conn.execute("INSERT INTO psd_vintage VALUES(?,'soybean','ending_stocks','World','2025/26',?,'1000 MT')", (snap, val))
        conn.execute("INSERT INTO psd_vintage VALUES(?,'soybean','domestic_consumption','World','2025/26',400.0,'1000 MT')", (snap,))
        conn.execute("INSERT INTO psd_vintage VALUES(?,'soybean','production','<svg onload=1>','2025/26',?,'1000 MT')", (snap, val))
    # 3. ports_daily 非中国港被投毒日期
    conn.execute("INSERT INTO ports_meta(portid) VALUES ('port1188')")
    conn.execute(
        "INSERT INTO ports_daily(date, portid, portname, country, portcalls) VALUES('<img src=x>', 'p999', 'X', 'US', 1)"
    )
    conn.commit()

    rc.ROOT = tmp_path
    rc.CHARTS = tmp_path / "charts"
    rc.DATA = tmp_path / "data"
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    rc.build(conn, cfg)
    conn.close()

    html_out = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "<img src=x onerror=alert(1)>" not in html_out
    assert "<svg onload=1>" not in html_out
    assert "<img src=x>" not in html_out
    assert "至 None。" not in html_out


def test_indicators_midrank_zero_series_and_daily_yoy_keeps_zeros():
    """全零序列分位应为 50%(正常)而非 100%(极端)；日度同比保留零值不系统负偏且防 base==0。"""
    from tp import indicators

    assert indicators.percentile_of(0.0, [0.0] * 100) == pytest.approx(50.0)
    assert indicators.status_light(50.0) == "🟢 正常"

    # 去年与今年同为 50% 零值天 + 50% 值为 10（平稳序列）→ 同比应 ≈ 0%（旧逻辑丢零算 -50%）
    d0 = _dt.date(2025, 6, 1)
    rows = []
    for k in range(420):
        day = (d0 + _dt.timedelta(days=k)).isoformat()
        rows.append((day, 10.0 if (k % 2 == 0) else 0.0))
    st = indicators.stats(rows, window=6)
    assert st["yoy"] is not None and abs(st["yoy"]) < 10.0


def test_psd_excn_denominator_and_prior_only_percentile(runtime_root):
    """PSD 全球(除中国)使用消费分母（满足加权平均恒等式）且分位排除当年。"""
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)
    from sections.grain import psd

    # World: stocks=210, cons=1200 (2.1m), exports=600 -> total_supply=2010
    # China: stocks=13,  cons=120  (1.3m), exports=0   -> total_supply=133
    # Ex-China: stocks=197, cons=1080 -> 12*197/1080 = 2.189m (> 2.1m，绝非旧公式的 1.41m)
    cache = {
        "palmoil": {
            "World": {
                "ending_stocks": {"2025/26": 210.0},
                "domestic_consumption": {"2025/26": 1200.0},
                "total_supply": {"2025/26": 2010.0},
                "exports": {"2025/26": 600.0},
            },
            "China": {
                "ending_stocks": {"2025/26": 13.0},
                "domestic_consumption": {"2025/26": 120.0},
                "total_supply": {"2025/26": 133.0},
                "exports": {"2025/26": 0.0},
            },
        }
    }
    w = psd._mo_series(cache, "palmoil", "World")
    ex = psd._excn_series(cache, "palmoil")
    assert w[0][1] == pytest.approx(2.1)
    assert ex[0][1] == pytest.approx(12.0 * 197.0 / 1080.0)
    assert ex[0][1] > w[0][1]


def test_china_grain_yoy_dedup_esr_gap_banner_and_no_orphan_svg(tmp_path, runtime_root, monkeypatch):
    """§五：FGIS 同比不重复撞行、ESR 缺行归零对齐、单腿异常横幅不报全部正常、单腿有图不留孤立 SVG。"""
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)
    import console_ui as ui
    from sections.grain import china
    from tp import db

    monkeypatch.setattr(ui, "CHARTS", tmp_path)
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    # 去年仅 2 周（2025-12-04 & 2025-12-11），今年近 4 周（2026-11-19..12-10）
    fgis_rows = [
        ("2025-12-04", "SOYBEANS", "CHINA", 120000.0),
        ("2025-12-11", "SOYBEANS", "CHINA", 200000.0),
        ("2026-11-19", "SOYBEANS", "CHINA", 500000.0),
        ("2026-11-26", "SOYBEANS", "CHINA", 500000.0),
        ("2026-12-03", "SOYBEANS", "CHINA", 500000.0),
        ("2026-12-10", "SOYBEANS", "CHINA", 500000.0),
    ]
    conn.executemany("INSERT INTO fgis_weekly VALUES(?,?,?,?)", fgis_rows)
    # ESR：中国 2026-10-01 后连续多周零活动（无 5700 行），但未知目的地 9990 持续推进到 2026-12-10
    conn.execute(
        "INSERT INTO esr_weekly VALUES(801, 5700, '2026-10-01', 2027, 100000, 100000, 0, 100000, 0, 0, 0)"
    )
    for wk in ("2026-10-01", "2026-11-12", "2026-11-19", "2026-11-26", "2026-12-03", "2026-12-10"):
        conn.execute(
            "INSERT INTO esr_weekly VALUES(801, 9990, ?, 2027, 50000, 50000, 0, 50000, 0, 0, 0)",
            (wk,),
        )
    conn.commit()

    html_parts, _, _ = china._render_china_grain(conn.cursor(), "2026-06-01")
    html_out = "".join(html_parts)
    # 同比 = (2,000,000 - 320,000) / 320,000 = +525.0%（旧逻辑把 120,000 撞 4 次算 +316.7%）
    assert "+525" in html_out
    # 中国零活动周：横幅必显单腿异常，绝不显「全部正常」；最新周净签约应为 0.0 而非旧周 +10.0
    assert "单腿异常" in html_out
    assert "全部正常" not in html_out
    # 所有落盘 SVG 都在 HTML 中被引用（无孤立图）
    for svg in tmp_path.glob("*.svg"):
        assert f"charts/{svg.name}" in html_out
    conn.close()


def test_eastasia_matrix_crashes_mom_gap_partner_lag_and_tw_dest_keys(tmp_path, runtime_root):
    """§八：_mx_last 兼容 list-of-tuples、进口缺月无 KeyError、缺上月不虚构环比、
    korea_kcs_partner 落后不造 -100%、台湾品目键无 18 字冲突、越南空品目显待采集。"""
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)
    from sections.eastasia import common, korea, twvn
    from tp import db

    # 1. _mx_last 支持 list-of-tuples；缺上月 momw 为 None
    series_list = {"A": [("2026-01", 5e9), ("2026-02", 6e9)]}
    tot = {"2026-01": 5e9, "2026-02": 6e9}
    assert common._mx_last(series_list, tot) == "2026-02"
    _, meta = common._render_mom_matrix(series_list, lambda x: x, tot, "出口")
    assert meta["momw"]["A"][0] is None
    assert meta["momw"]["A"][1] == pytest.approx(1e9)

    # 2. 韩国：进口月落后 + korea_kcs_partner 缺少 _last（仅去年同月）→ 无 KeyError 且不虚构 -100% 崩塌榜
    conn = sqlite3.connect(":memory:")
    db.ensure_schema(conn)
    for j in range(15):
        y = 2025 + (j // 12)
        m = (j % 12) + 1
        ym = f"{y:04d}-{m:02d}"
        conn.execute("INSERT INTO korea_kcs_item VALUES(?,'X','44300',3,'반도체',?)", (ym, 1e10 + j * 1e8))
        if j != 14:  # 进口缺失末月
            conn.execute("INSERT INTO korea_kcs_item VALUES(?,'M','44300',3,'반도체',?)", (ym, 8e9 + j * 1e8))
        conn.execute("INSERT INTO korea_kcs_monthly VALUES(?,'854232',?,?)", (ym, 2e9, 1e9))
    # partner 仅有去年同月 2025-03，无 2026-03
    conn.execute("INSERT INTO korea_kcs_partner VALUES('2025-03','854232','CN','중국',5e8,1e8)")
    conn.commit()
    kr_html = "".join(korea.render_korea(conn, tmp_path))
    assert "去向崩塌榜" not in kr_html

    # 3. 台湾 _tw_dest 区分前缀相同的未映射长品目（无 18 字截断冲突）
    conn.execute(
        "INSERT INTO tw_item_partner VALUES('2026-11','X',"
        "'Parts and Accessories of Motor Vehicles for Heading no.8701 ～ 8705','USA',1.87e8)"
    )
    conn.execute(
        "INSERT INTO tw_item_partner VALUES('2026-11','X',"
        "'Parts and Accessories of Vehicles for Heading no.8711 ～ 8712','USA',0.29e8)"
    )
    conn.commit()
    _, usa = twvn._tw_dest(conn, "2026-11", "X")
    k1 = twvn._tw_key("Parts and Accessories of Motor Vehicles for Heading no.8701～8705")
    k2 = twvn._tw_key("Parts and Accessories of Vehicles for Heading no.8711～8712")
    assert k1 != k2
    assert usa[k1] == pytest.approx(1.87e8)
    assert usa[k2] == pytest.approx(0.29e8)

    # 4. 越南有 partner_monthly 总量但无 vn_item_monthly 品目 → 显待采集提示而非空表
    conn.execute("INSERT INTO partner_monthly VALUES('VN','2026-11',35000,32000,NULL,NULL,'{}')")
    conn.commit()
    vn_html = "".join(twvn._fast_country_section(conn, "VN", "八.3、越南", "vn", "ea-vn", tmp_path))
    assert "E04-E07" in vn_html and "其余 0 类合计" not in vn_html
    conn.close()
