"""优化 #1（Phase B）0-Token 回归测试：维度表/视图归一化、ports_daily 二级索引、执行计划与零三方依赖。"""
from __future__ import annotations

import ast
import datetime as _dt
import sqlite3
import sys

from src import config
from src.mcp import AtomicToolkit
from src.tools import query_db as qdb


def _import_db(runtime_root):
    if str(runtime_root) not in sys.path:
        sys.path.insert(0, str(runtime_root))
    from tp import db
    return db


def test_ensure_schema_idempotent_indexes_dims_and_ports_meta_isolation(tmp_path, runtime_root):
    """验证 ensure_schema 幂等建二级索引、同步 72 港与 ESR 维度表，且 ports_meta 全量覆盖不破坏维度。"""
    db = _import_db(runtime_root)
    db_file = tmp_path / "norm.db"
    conn = sqlite3.connect(db_file)

    # 连续执行两次 ensure_schema，验证完全幂等
    db.ensure_schema(conn, cfg_path=runtime_root / "config.json")
    db.ensure_schema(conn, cfg_path=runtime_root / "config.json")

    # 1. ports_daily 二级索引检查
    idx_names = {r[1] for r in conn.execute("PRAGMA index_list('ports_daily')").fetchall()}
    assert "idx_ports_daily_port_date" in idx_names
    assert "idx_ports_daily_country_date" in idx_names

    port_date_cols = [r[2] for r in conn.execute("PRAGMA index_info('idx_ports_daily_port_date')").fetchall()]
    country_date_cols = [r[2] for r in conn.execute("PRAGMA index_info('idx_ports_daily_country_date')").fetchall()]
    assert port_date_cols == ["portid", "date"]
    assert country_date_cols == ["country", "date"]

    # 2. dim_china_ports：完整同步 72 港官方区域与简称（纠正纬度误划青岛/日照/烟台）
    cnt_ports = conn.execute("SELECT COUNT(*) FROM dim_china_ports").fetchone()[0]
    assert cnt_ports == 72
    key_ports = {
        r[0]: (r[1], r[2], r[3], r[4])
        for r in conn.execute(
            "SELECT portid, portname, label, region, grain FROM dim_china_ports "
            "WHERE portid IN ('port1069', 'port1105', 'port1410', 'port1188', 'port2401')"
        ).fetchall()
    }
    assert key_ports["port1069"] == ("Qingdao Port", "青岛", "环渤海", 1)
    assert key_ports["port1105"] == ("Rizhao", "日照", "环渤海", 1)
    assert key_ports["port1410"] == ("Yantai", "烟台", "环渤海", 0)
    assert key_ports["port1188"] == ("Shanghai", "上海", "长三角", 0)
    assert key_ports["port2401"] == ("Guangzhou (Huangpu)", "广州黄埔", "珠三角", 0)

    # 3. dim_esr_codes：完整同步 801/401/701 与 5700/9990（701=SORGHUM 而非小麦）
    esr_map = {
        (r[0], r[1]): r[2]
        for r in conn.execute("SELECT kind, code, name FROM dim_esr_codes").fetchall()
    }
    assert esr_map[("commodity", 801)] == "SOYBEANS"
    assert esr_map[("commodity", 401)] == "CORN"
    assert esr_map[("commodity", 701)] == "SORGHUM"
    assert esr_map[("country", 5700)] == "CHINA"
    assert esr_map[("country", 9990)] == "UNKNOWN"

    # 4. 模拟 collect_ports_meta 执行 INSERT OR REPLACE 全量覆写 ports_meta，不破坏 dim_china_ports
    db.upsert_many(
        conn,
        "ports_meta",
        ["portid", "portname", "country", "ISO3", "lat", "lon", "share_country_maritime_import"],
        [("port1069", "Qingdao Port", "China", "CHN", 36.07, 120.32, 10.44)],
    )
    conn.commit()
    assert conn.execute("SELECT region FROM dim_china_ports WHERE portid='port1069'").fetchone()[0] == "环渤海"

    # 5. dim_twse_segments：幂等同步 56 家核验台股电子细分公司映射
    cnt_twse_segs = conn.execute("SELECT COUNT(*) FROM dim_twse_segments").fetchone()[0]
    assert cnt_twse_segs >= 50
    row_5289 = conn.execute(
        "SELECT name, segment FROM dim_twse_segments WHERE code='5289'"
    ).fetchone()
    assert row_5289 is not None and "宜鼎" in row_5289[0] and "DRAM" in row_5289[1]

    # 6. dim_eia_steo：幂等同步 config.json 全部 20 条 STEO 序列中文名与单位
    cnt_steo = conn.execute("SELECT COUNT(*) FROM dim_eia_steo").fetchone()[0]
    assert cnt_steo == 20
    steo_row = conn.execute(
        "SELECT name, unit FROM dim_eia_steo WHERE series_id='PASC_OECD_T3'"
    ).fetchone()
    assert steo_row == ("OECD商业石油库存", "million barrels, end-of-period")
    conn.close()


def test_ports_daily_explain_query_plan_uses_indexes_not_full_scan(tmp_path, runtime_root):
    """验证标量子查询日期过滤与按 portid / country 过滤均走索引 SEARCH 而非全表 SCAN ports_daily。"""
    db = _import_db(runtime_root)
    db_file = tmp_path / "plan.db"
    conn = sqlite3.connect(db_file)
    db.ensure_schema(conn, cfg_path=runtime_root / "config.json")

    # 写入多港口多日期样本并 ANALYZE，使 SQLite 优化器具备统计信息
    rows = []
    ports = [
        ("port1069", "Qingdao Port", "China"),
        ("port1188", "Shanghai", "China"),
        ("port1414", "Yantian", "China"),
        ("port9001", "Rotterdam", "Netherlands"),
        ("port9002", "Singapore", "Singapore"),
    ]
    for day_offset in range(90):
        d = (_dt.date(2026, 9, 1) + _dt.timedelta(days=day_offset)).isoformat()
        for pid, pname, ctry in ports:
            rows.append((d, pid, pname, ctry, 100, 40, 30, 20, 10, 1e5, 1e5, 3e4, 2e4, 5e3, 4e3))
    conn.executemany(
        "INSERT INTO ports_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    conn.execute("ANALYZE")
    conn.commit()

    def _plan_lines(sql: str) -> list[str]:
        return [str(r[3]) for r in conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()]

    # 1. 标量子查询日期区间：走主键区间索引 SEARCH
    p_date = _plan_lines(
        "SELECT SUM(portcalls) FROM ports_daily "
        "WHERE date > (SELECT date(MAX(date), '-30 days') FROM ports_daily)"
    )
    assert any("SEARCH ports_daily" in ln for ln in p_date), p_date
    assert not any("SCAN ports_daily" in ln for ln in p_date), p_date

    # 2. 按 portid + date 查单港：走 idx_ports_daily_port_date
    p_port = _plan_lines(
        "SELECT date, portcalls FROM ports_daily "
        "WHERE portid = 'port1069' AND date >= '2026-11-01'"
    )
    assert any("idx_ports_daily_port_date" in ln and "SEARCH" in ln for ln in p_port), p_port

    # 3. 按 country + date 查中国港：走 idx_ports_daily_country_date
    p_ctry = _plan_lines(
        "SELECT date, SUM(portcalls) FROM ports_daily "
        "WHERE country = 'China' AND date >= '2026-11-01' GROUP BY date"
    )
    assert any("idx_ports_daily_country_date" in ln and "SEARCH" in ln for ln in p_ctry), p_ctry

    # 4. v_china_ports_daily 按官方区域 + 标量子查询日期区间：ports_daily 必须走 SEARCH 而非全表 SCAN
    p_view = _plan_lines(
        "SELECT region, SUM(portcalls) FROM v_china_ports_daily "
        "WHERE date > (SELECT date(MAX(date), '-30 days') FROM ports_daily) "
        "GROUP BY region"
    )
    assert any("SEARCH p" in ln for ln in p_view), p_view
    assert not any("SCAN p" in ln for ln in p_view), p_view
    conn.close()


def test_readonly_query_db_and_catalog_expose_normalized_dims_and_views(tmp_path, runtime_root):
    """验证只读 query_db 与 MCP get_data_catalog 均可安全查询新维表与只读视图。"""
    db = _import_db(runtime_root)
    tp_dir = tmp_path / "tp"
    db_file = tp_dir / "data" / "trade_pulse.db"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_file)
    db.ensure_schema(conn, cfg_path=runtime_root / "config.json")

    conn.execute(
        "INSERT INTO ports_daily VALUES('2026-12-10','port1069','Qingdao Port','China',120,30,60,20,10,300000,150000,200000,20000,1000,2000)"
    )
    # 写入非中国全球港口（Rotterdam），验证 v_china_ports_daily 自动过滤掉非中国 72 港
    conn.execute(
        "INSERT INTO ports_daily VALUES('2026-12-10','port9001','Rotterdam','Netherlands',200,80,50,50,20,500000,400000,100000,80000,2000,3000)"
    )
    conn.execute(
        "INSERT INTO esr_weekly VALUES(701, 5700, '2026-12-03', 2027, 80000.0, 75000.0, 65000.0, 220000.0, 410000.0, 0.0, 0.0)"
    )
    import hashlib
    tw_rem = "工控記憶體需求強勁且售價上漲"
    tw_rh = hashlib.sha1(tw_rem.encode("utf-8")).hexdigest()[:16]
    conn.execute(
        "INSERT INTO tw_revenue_monthly VALUES('2026-11','TWSE','domestic','5289','宜鼎','電腦及週邊設備業',"
        "1050000,980000,750000,7.1,40.0,NULL,NULL,NULL,?,1,'2026-12-11')",
        (tw_rem,),
    )
    conn.execute(
        "INSERT INTO tw_remark_labels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"5289_{tw_rh}", "5289", "宜鼎", "電腦及週邊設備業", 1, tw_rh, 3, "2026-11", tw_rem,
         0, "supply_tight", "", 0, "none", "工控存储需求强劲且涨价", 0, "test", "2026-12-11T00:00:00+00:00"),
    )
    conn.execute(
        "INSERT INTO eia_steo VALUES('PAPR_WORLD', '2026-12', 104.8, 'million barrels per day')"
    )
    conn.execute(
        "INSERT INTO eia_steo_vintage VALUES('2026-12-09', 'PAPR_WORLD', '2026-12', 104.8, 'million barrels per day')"
    )
    conn.commit()
    conn.close()

    # 1. 只读 query_db 查 v_china_ports_daily：仅返回中国 72 港且带官方区域/简称
    q_ports = qdb.query(
        "SELECT portid, label, region, portcalls FROM v_china_ports_daily",
        db_path=db_file,
    )
    assert q_ports["ok"] is True
    assert q_ports["rows"] == [["port1069", "青岛", "环渤海", 120]]

    # 2. 只读 query_db 查 v_esr_weekly：自带 SORGHUM / CHINA 名称与预折算万吨列 (*_wan_t)
    q_esr = qdb.query(
        "SELECT commodity_code, commodity_name, country_code, country_name, net_sales, "
        "net_sales_wan_t, weekly_exports_wan_t, outstanding_wan_t, accum_exports_wan_t "
        "FROM v_esr_weekly",
        db_path=db_file,
    )
    assert q_esr["ok"] is True
    assert q_esr["rows"] == [[701, "SORGHUM", 5700, "CHINA", 75000.0, 7.5, 6.5, 22.0, 41.0]]

    # 2a. 验证 ensure_schema 可将存量旧版 v_esr_weekly（无 *_wan_t 列）幂等平滑升级而不触碰业务数据
    conn_up = sqlite3.connect(db_file)
    conn_up.execute("DROP VIEW v_esr_weekly")
    conn_up.execute("CREATE VIEW v_esr_weekly AS SELECT commodity_code, net_sales FROM esr_weekly")
    conn_up.commit()
    db.ensure_schema(conn_up, cfg_path=runtime_root / "config.json")
    up_cols = {r[1] for r in conn_up.execute("PRAGMA table_info(v_esr_weekly)")}
    conn_up.close()
    assert {"net_sales_wan_t", "outstanding_wan_t", "accum_exports_wan_t"}.issubset(up_cols)

    # 2b. 只读 query_db 查 v_tw_revenue_labeled：自带折算亿 TWD、确定性 is_elec（无备注电子公司亦为 1、剔除 3 电信商）与核验电子细分
    conn_tw = sqlite3.connect(db_file)
    conn_tw.execute(
        "INSERT OR REPLACE INTO tw_revenue_monthly VALUES('2026-11','TWSE','domestic','2330','台積電','半導體業',"
        "56190000,58690000,34360000,-4.25,63.52,NULL,NULL,NULL,'',0,'2026-12-11')"
    )
    conn_tw.execute(
        "INSERT OR REPLACE INTO tw_revenue_monthly VALUES('2026-11','TWSE','domestic','2412','中華電','通信網路業',"
        "2000000,1980000,1950000,1.0,2.5,NULL,NULL,NULL,'',0,'2026-12-11')"
    )
    conn_tw.commit()
    conn_tw.close()

    q_tw = qdb.query(
        "SELECT code, rev_yi_twd, is_elec, price_type, verified_segment FROM v_tw_revenue_labeled ORDER BY code",
        db_path=db_file,
    )
    assert q_tw["ok"] is True
    by_code = {r[0]: r for r in q_tw["rows"]}
    assert by_code["2330"][1:4] == [561.9, 1, None]  # 无备注半导体大厂 is_elec=1 而非 NULL
    assert by_code["2412"][2] == 0                    # 电信运营商 2412 剔除出电子硬件口径
    assert by_code["5289"][1:4] == [10.5, 1, "supply_tight"]
    assert "DRAM" in str(by_code["5289"][4])

    # 2c. 只读 query_db 查 v_eia_steo：自动带中文 series_name 与单位
    q_steo = qdb.query(
        "SELECT series_id, series_name, period, value, unit FROM v_eia_steo",
        db_path=db_file,
    )
    assert q_steo["ok"] is True
    assert q_steo["rows"] == [["PAPR_WORLD", "全球液态燃料产量", "2026-12", 104.8, "million barrels per day"]]

    # 3. MCP get_data_catalog 暴露 views 列表，并支持查询视图/维表的 schemas、sample_rows 与 code_maps
    tk = AtomicToolkit(db_path=db_file, tp_root=tp_dir, today=_dt.date(2026, 12, 13))
    cat = tk.call(
        "get_data_catalog",
        {
            "tables": [
                "v_china_ports_daily", "v_esr_weekly", "v_tw_revenue_labeled", "v_eia_steo",
                "dim_china_ports", "dim_esr_codes", "dim_twse_segments", "dim_eia_steo",
                "eia_steo", "eia_steo_vintage",
            ],
            "lookup_term": "沙特",
        },
    )
    assert cat["ok"] is True
    assert "v_china_ports_daily" in cat["views"]
    assert "v_esr_weekly" in cat["views"]
    assert "v_tw_revenue_labeled" in cat["views"]
    assert "v_eia_steo" in cat["views"]
    assert cat["tables"]["eia_steo"]["latest"] == "2026-12"
    assert any(c["name"] == "region" for c in cat["schemas"]["v_china_ports_daily"])
    assert any(c["name"] == "commodity_name" for c in cat["schemas"]["v_esr_weekly"])
    assert any(c["name"] == "verified_segment" for c in cat["schemas"]["v_tw_revenue_labeled"])
    assert any(c["name"] == "series_name" for c in cat["schemas"]["v_eia_steo"])
    assert cat["sample_rows"]["v_china_ports_daily"][0]["region"] == "环渤海"
    assert cat["sample_rows"]["v_esr_weekly"][0]["commodity_name"] == "SORGHUM"
    assert cat["sample_rows"]["v_tw_revenue_labeled"][0]["rev_yi_twd"] == 10.5
    assert cat["sample_rows"]["v_eia_steo"][0]["series_name"] == "全球液态燃料产量"
    assert cat["code_maps"]["v_esr_weekly"]["commodities"]["701"] == "SORGHUM"
    assert cat["code_maps"]["v_tw_revenue_labeled"]["verified_elec_segments"]["count"] >= 50
    assert cat["code_maps"]["v_eia_steo"]["count"] == 20
    assert cat["code_maps"]["eia_steo"] == {"same_as": "v_eia_steo"}
    assert cat["code_maps"]["eia_steo_vintage"] == {"same_as": "v_eia_steo"}
    assert any(h["kind"] == "eia_steo_series" and h["key"] == "COPR_SA" for h in cat["dictionary_matches"])

    # 3b. Research Graph 验证 eia_steo / v_eia_steo 正确映射至 cross_verify module='eia'
    from src.research.graph import _EXTRA_KNOWN_TABLES, _TABLE_VERIFY_ALIASES, _VIEW_BASE_TABLE
    assert _TABLE_VERIFY_ALIASES["eia_steo"] == ("eia",)
    assert _TABLE_VERIFY_ALIASES["eia_steo_vintage"] == ("eia",)
    assert _TABLE_VERIFY_ALIASES["v_eia_steo"] == ("eia",)
    assert {"eia_steo", "dim_eia_steo", "v_eia_steo"}.issubset(_EXTRA_KNOWN_TABLES)
    assert _VIEW_BASE_TABLE["v_eia_steo"] == "eia_steo"

    # 4. 确认 china-ports-structure/SKILL.md 的全部 SQL 模板已改用标量子查询 + v_china_ports_daily，废除 bounds 笛卡尔连接
    import re

    ports_skill = (
        config.PROJECT_ROOT / "src" / "research" / "skills" / "china-ports-structure" / "SKILL.md"
    ).read_text(encoding="utf-8")
    sql_blocks = re.findall(r"```sql\s*\n(.*?)\n```", ports_skill, re.S | re.I)
    assert len(sql_blocks) >= 3
    for blk in sql_blocks:
        assert "bounds b" not in blk
        assert "WITH maxd" not in blk
        assert "v_china_ports_daily" in blk
        assert "(SELECT date(MAX(date)" in blk


def test_runtime_kernel_db_uses_only_stdlib(runtime_root):
    """严守 AGENTS.md 红线：runtime/skills/kernel/db.py 零第三方依赖。"""
    db_src = (runtime_root / "skills" / "kernel" / "db.py").read_text(encoding="utf-8")
    tree = ast.parse(db_src)
    stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in stdlib, f"检测到非标准库导入: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            top = node.module.split(".", 1)[0]
            assert top in stdlib, f"检测到非标准库导入: {node.module}"
