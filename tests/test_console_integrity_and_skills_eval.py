"""控制台验收回归、10 专题研究 Skill SQL 实库验证、检索 Top-1 基准、每日 AI 速读与自动告警测试。"""
from __future__ import annotations

from datetime import date, timedelta
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import sys

import pytest

from src import config
from src.llm import provider
from src.mcp import AtomicToolkit
from src.orchestrator import graph as orch_graph
from src.orchestrator.runlog import format_errors_report
from src.research import generate_daily_brief
from src.skills import SkillIndex, default_skill_roots
from src.tools import query_db as qdb


def _load_alert_module():
    path = config.PROJECT_ROOT / "scripts" / "alert_issue.py"
    spec = importlib.util.spec_from_file_location("tp_alert_issue", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed_full_db(db_path: Path, runtime_root: Path) -> sqlite3.Connection:
    """使用真实 db.ensure_schema 建表并注入覆盖全部现役表的代表性测试样本。"""
    if str(runtime_root) not in sys.path:
        sys.path.insert(0, str(runtime_root))
    from tp import db

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    db.ensure_schema(conn)

    # 1. 海峡 + 运价 + 港口 + TradeNow
    for i in range(30):
        day = f"2026-11-{i + 1:02d}"
        conn.execute(
            "INSERT INTO chokepoints_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (day, "chokepoint1", "Suez Canal", 60 + (i % 5), 20, 15, 18, 2, 5, 60,
             120000.0, 40000.0, 35000.0, 38000.0, 7000.0),
        )
        conn.execute(
            "INSERT INTO ports_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (day, "port999", "Shanghai", "China", 180 + (i % 7), 90, 40, 20, 10,
             450000.0, 520000.0, 150000.0, 40000.0, 5000.0, 22000.0),
        )
        conn.execute("INSERT INTO freight_daily VALUES('BDI', ?, ?)", (day, 1800.0 + i * 5.0))
        conn.execute("INSERT INTO freight_daily VALUES('BDTI', ?, ?)", (day, 950.0 + i * 2.0))
    conn.execute(
        "INSERT INTO ports_meta VALUES('port999','Shanghai','China','CHN',31.2,121.5,"
        "1000,200,'Container','Dry Bulk','Auto',0.22,0.28,'CNSHA')"
    )
    for m in range(1, 13):
        conn.execute("INSERT INTO wto_monthly VALUES('TN_CHN_M', ?, ?)", (f"2026-{m:02d}", 100.0 + m))
        conn.execute("INSERT INTO wto_monthly VALUES('TN_KOR_M', ?, ?)", (f"2026-{m:02d}", 95.0 + m))

    # 2. 全球粮食 PSD + WASDE vintage + circulars + ESR + FGIS
    for my, st_w, cons_w, st_cn, cons_cn in (
        ("2024/25", 112000.0, 390000.0, 38000.0, 120000.0),
        ("2025/26", 118000.0, 405000.0, 42000.0, 125000.0),
    ):
        for com in ("soybean", "wheat", "corn", "rice", "sugar", "palmoil"):
            for ct, st_v, co_v in (("World", st_w, cons_w), ("China", st_cn, cons_cn), ("United States", 10000.0, 65000.0)):
                for attr, val in (
                    ("ending_stocks", st_v),
                    ("domestic_consumption", co_v),
                    ("total_supply", st_v + co_v + 20000.0),
                    ("production", co_v + 5000.0),
                    ("exports", 20000.0),
                    ("imports", 15000.0),
                ):
                    conn.execute(
                        "INSERT INTO psd_annual VALUES(?,?,?,?,?,?)",
                        (com, attr, ct, my, val, "1000 MT"),
                    )
                    conn.execute(
                        "INSERT INTO psd_vintage VALUES('2026-11-11',?,?,?,?,?,?)",
                        (com, attr, ct, my, val, "1000 MT"),
                    )
                    conn.execute(
                        "INSERT INTO psd_vintage VALUES('2026-12-10',?,?,?,?,?,?)",
                        (com, attr, ct, my, val * 1.01, "1000 MT"),
                    )
    conn.execute("INSERT INTO circular_issue VALUES('grain', '2026-12-10', '2026-12-11')")
    conn.execute("INSERT INTO circular_issue VALUES('oilseeds', '2026-12-10', '2026-12-11')")

    for idx, wk in enumerate(("2026-10-29", "2026-11-05", "2026-11-12", "2026-11-19", "2026-11-26", "2026-12-03")):
        conn.execute(
            "INSERT INTO esr_weekly VALUES(801, 5700, ?, 2026, 400000.0, ?, 350000.0, 2100000.0, 5000000.0, 0.0, 0.0)",
            (wk, -50000.0 if idx == 4 else 320000.0),
        )
        conn.execute(
            "INSERT INTO esr_weekly VALUES(801, 9990, ?, 2026, 200000.0, 150000.0, 0.0, 800000.0, 0.0, 0.0, 0.0)",
            (wk,),
        )
        conn.execute(
            "INSERT INTO fgis_weekly VALUES(?, 'SOYBEANS', 'CHINA', ?)",
            (wk, 480000.0 + idx * 10000.0),
        )

    # 3. 东亚三源（韩/台/越）
    conn.execute(
        "INSERT INTO korea_flash VALUES('2026-11-30','M','final',1,30,58000.0,7.2,52000.0,3.1,6000.0,5.5,12500.0,'11月终值','https://example.com','ok')"
    )
    conn.execute("INSERT INTO korea_kcs_monthly VALUES('2026-10','854232',1800000000.0,900000000.0)")
    conn.execute("INSERT INTO korea_kcs_partner VALUES('2025-10','854232','CN','China',400000000.0,100000000.0)")
    conn.execute("INSERT INTO korea_kcs_partner VALUES('2026-10','854232','CN','China',260000000.0,90000000.0)")
    conn.execute("INSERT INTO partner_monthly VALUES('TW','2026-11',42000.0,34000.0,13000.0,7000.0,'{}')")
    conn.execute("INSERT INTO partner_monthly VALUES('VN','2026-11',35000.0,32000.0,5800.0,12100.0,'{}')")
    conn.execute("INSERT INTO tw_item VALUES('2026-11','X','Electronic Parts',16000000000.0)")
    conn.execute("INSERT INTO tw_item_partner VALUES('2026-11','X','Electronic Parts','USA',5500000000.0)")
    conn.execute("INSERT INTO tw_item_partner VALUES('2026-11','X','Electronic Parts','CHN',4200000000.0)")
    conn.execute("INSERT INTO vn_fast_monthly VALUES('2026-11',35.2,31.9,110.5,120.3,'https://example.com/vn','2026-12-06')")
    conn.execute("INSERT INTO vn_item_monthly VALUES('X','Computers','USA','2026-10',2400.0,0.0)")
    # 台股 TWSE 月营收与标注样本（覆盖涨价/紧缺、上游承压与大陆关联三类查询）
    tw_rev_samples = (
        ("2026-09", "5289", "宜鼎", "電腦及週邊設備業", 950000, 900000, 700000, 5.5, 35.7, "工控記憶體需求強勁且售價上漲"),
        ("2026-10", "5289", "宜鼎", "電腦及週邊設備業", 980000, 950000, 720000, 3.2, 36.1, "工控記憶體需求強勁且售價上漲"),
        ("2026-11", "5289", "宜鼎", "電腦及週邊設備業", 1050000, 980000, 750000, 7.1, 40.0, "工控記憶體需求強勁且售價上漲"),
        ("2026-11", "2603", "長榮", "航運業", 32000000, 30000000, 26000000, 6.7, 23.1, "大陸雙十一拉貨帶動貨量與運價回升"),
        ("2026-11", "1101", "台泥", "水泥工業", 11000000, 11500000, 12000000, -4.3, -8.3, "上游原料漲價壓抑接單動能"),
    )
    for ym, code, nm, ind, rv, rv_pm, rv_py, mom, yoy, rem in tw_rev_samples:
        conn.execute(
            "INSERT INTO tw_revenue_monthly VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ym, "TWSE", "domestic", code, nm, ind, rv, rv_pm, rv_py, mom, yoy, None, None, None, rem, 1, "2026-12-11"),
        )
    tw_lbl_samples = (
        ("5289", "宜鼎", "電腦及週邊設備業", 1, 3, "2026-11", "工控記憶體需求強勁且售價上漲", 0, "supply_tight", 0, "none", "工控存储需求强劲且涨价"),
        ("2603", "長榮", "航運業", 0, 1, "2026-11", "大陸雙十一拉貨帶動貨量與運價回升", 0, "cost_pass", 1, "pos", "大陆双十一拉货运价回升"),
        ("1101", "台泥", "水泥工業", 0, 1, "2026-11", "上游原料漲價壓抑接單動能", 0, "hurt", 0, "none", "上游原料涨价承压"),
    )
    for code, nm, ind, is_el, mcnt, sym, rem, noise, pt, cn_rel, cn_sent, rsum in tw_lbl_samples:
        rh = hashlib.sha1(rem.strip().encode("utf-8")).hexdigest()[:16]
        conn.execute(
            "INSERT INTO tw_remark_labels VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"{code}_{rh}", code, nm, ind, is_el, rh, mcnt, sym, rem,
             noise, pt, "", cn_rel, cn_sent, rsum, 0, "test-seed", "2026-12-11T00:00:00+00:00"),
        )

    # 3b. EIA 能源周报(60 周,11 序列) + STEO 两份跨月快照 + 霍尔木兹/博斯普鲁斯油轮 + BCTI(供研究 Skill 模板 ③ 对齐)
    eia_vals = {
        "WCESTUS1": ("MBBL", 420000.0, 1000.0), "W_EPC0_SAX_YCUOK_MBBL": ("MBBL", 23600.0, 50.0),
        "WGTSTUS1": ("MBBL", 226000.0, 300.0), "WDISTUS1": ("MBBL", 113340.0, 200.0),
        "NW2_EPG0_SWO_R48_BCF": ("BCF", 3756.0, 20.0), "WPULEUS3": ("%", 96.9, 0.1),
        "WCRRIUS2": ("MBBL/D", 16400.0, 5.0), "WCRFPUS2": ("MBBL/D", 14200.0, 4.0),
        "WCREXUS2": ("MBBL/D", 4280.0, 10.0), "WGFUPUS2": ("MBBL/D", 8460.0, 8.0),
        "WDIUPUS2": ("MBBL/D", 3810.0, 3.0),
    }
    eia_end = date(2026, 12, 11)
    for k in range(60):
        wk = (eia_end - timedelta(weeks=59 - k)).isoformat()
        for sid, (unit, base, step) in eia_vals.items():
            conn.execute(
                "INSERT INTO eia_weekly VALUES (?,?,?,?,?)",
                (sid, wk, base - step * (59 - k), unit, "2026-12-23T00:00:00Z"))
    for snap, cons in (("2026-11-10", 103.0), ("2026-12-09", 103.4)):
        for m in range(1, 13):
            p = f"2026-{m:02d}"
            conn.execute("INSERT INTO eia_steo_vintage VALUES (?,?,?,?,?)",
                         (snap, "PAPR_WORLD", p, 102.0, "million barrels per day"))
            conn.execute("INSERT INTO eia_steo_vintage VALUES (?,?,?,?,?)",
                         (snap, "PATC_WORLD", p, cons, "million barrels per day"))
            if snap == "2026-12-09":
                conn.execute("INSERT INTO eia_steo VALUES (?,?,?,?)",
                             ("PAPR_WORLD", p, 102.0, "million barrels per day"))
                conn.execute("INSERT INTO eia_steo VALUES (?,?,?,?)",
                             ("PATC_WORLD", p, cons, "million barrels per day"))
    for i in range(30):
        day = f"2026-11-{i + 1:02d}"
        for pid, nm, tankers in (("chokepoint3", "Strait of Hormuz", 70 + (i % 6)),
                                 ("chokepoint8", "Bosporus Strait", 22 + (i % 4))):
            conn.execute(
                "INSERT INTO chokepoints_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (day, pid, nm, 110 + (i % 5), 25, tankers, 15, 1, 4, 45,
                 150000.0, 50000.0, 60000.0, 30000.0, 2000.0))
        conn.execute("INSERT INTO freight_daily VALUES('BCTI', ?, ?)", (day, 720.0 + i * 3.0))
    # 3c. IEA OMR / OPEC MOMR 月报供需快照 + JODI / PAJ / 期货曲线(供研究 Skill 模板 ④–⑥ 与 §九④–⑦)
    for src, s, d, sc, dc in (("iea_omr", 105.2, 104.0, 4.1, 1.8), ("opec_momr", 106.5, 105.4, 1.1, 1.2)):
        conn.execute(
            "INSERT INTO oil_balance_snapshot(source, report_month, period, supply_mmbd, demand_mmbd,"
            " balance_mmbd, supply_chg_yoy_mmbd, demand_chg_yoy_mmbd, evidence_quote, release_date)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (src, "2026-12", "2027", s, d, round(s - d, 4), sc, dc, "seed evidence", "2026-12-11"))
    conn.execute("INSERT INTO jodi_stocks VALUES ('SA','CRUDEOIL','CLOSTLV','2026-10',145000.0,'KBBL','2026-12-20')")
    for fl, val in (("INDPROD", 4200.0), ("TOTIMPSB", 11200.0), ("REFINOBS", 14600.0)):
        conn.execute("INSERT INTO jodi_stocks VALUES ('CN','CRUDEOIL',?,'2026-10',?,'KBD','2026-12-20')", (fl, val))
    conn.execute("INSERT INTO paj_weekly VALUES ('CRUDE_STOCK_KL','2026-12-19',10500000.0,'KL','2026-12-23')")
    conn.execute("INSERT INTO paj_weekly VALUES ('REFINERY_UTIL_PCT','2026-12-19',88.5,'PCT','2026-12-23')")
    for dt in ("2026-12-25", "2026-12-26"):
        for prod, base in (("brent", 75.0), ("wti", 71.0)):
            for m, off in (("2027-02", 0.0), ("2027-03", -0.4), ("2027-07", -1.5)):
                conn.execute("INSERT INTO oil_curve_daily VALUES (?,?,?,?)", (prod, m, dt, base + off))

    # 4. 乌债 + 新闻 + 审计 + 校验 + changelog
    for d, p in (("2026-10-25", 52.5), ("2026-11-30", 56.8)):
        conn.execute("INSERT INTO bond_daily VALUES('UKRBOND_2034D', ?, ?, 11.2)", (d, p))
    conn.execute(
        "INSERT INTO news_event VALUES('ev1','2026-12-09T10:00','Rice export update','大米出口政策更新',"
        "'Reuters','reuters.com','https://example.com/news1','rice','大米','2026-12-10')"
    )
    conn.execute(
        "INSERT INTO cross_verify VALUES('korea_flash','2026-11','prelim_vs_final','50000/58000',"
        "'needs_review','暂确漂移超阈值',NULL,'2026-12-10 01:00:00')"
    )
    conn.execute(
        "INSERT INTO llm_extract_log(source, item_key, content_hash, verdict, raw_json, checked_at,"
        " model, system_prompt, user_prompt, extracted_json, evidence)"
        " VALUES('korea_flash','2026-11-30|M|final','abc123','verified',"
        "'{}','2026-12-10 01:05:00','deepseek-chat','sys','usr','{}','证据句')"
    )
    conn.execute(
        "INSERT INTO console_changelog(run_date,base_date,highlights,routines,extremes,updated_at,token_usage,daily_brief) "
        "VALUES('2026-12-10','2026-12-09','[]','[]','[]','2026-12-10 02:00','{\"prompt_tokens\":1000,\"completion_tokens\":200,\"total_tokens\":1200,\"calls\":2,\"planner_mode\":\"llm\"}',NULL)"
    )
    conn.commit()
    return conn


# ==================== 1. 全部 10 个研究 Skill 的 SQL 模板实库执行测试 ====================

def test_all_research_skill_sql_templates_execute_against_real_schema(tmp_path, runtime_root):
    db_path = tmp_path / "full.db"
    conn = _seed_full_db(db_path, runtime_root)
    conn.close()

    skills_dir = config.PROJECT_ROOT / "src" / "research" / "skills"
    skill_files = sorted(skills_dir.glob("*/SKILL.md"))
    assert len(skill_files) >= 10, f"预期至少 10 个研究 Skill，实得 {len(skill_files)}"

    sql_re = re.compile(r"```sql\s*\n(.*?)\n```", re.S | re.I)
    total_executed = 0
    for sf in skill_files:
        text = sf.read_text(encoding="utf-8")
        blocks = sql_re.findall(text)
        assert len(blocks) >= 2, f"{sf.parent.name} 缺少足够的 SQL 模板"
        for idx, sql in enumerate(blocks, 1):
            res = qdb.query(sql.strip(), db_path=db_path, limit=100)
            assert res.get("ok") is True, f"{sf.parent.name} SQL #{idx} 执行失败: {res}"
            assert len(res.get("rows") or []) >= 1, f"{sf.parent.name} SQL #{idx} 在种子库上返回 0 行"
            total_executed += 1

    assert total_executed >= 23


# ==================== 2. 10 个研究 Skill 检索 Top-1 基准评测（30 组中英查询） ====================

@pytest.mark.parametrize(
    ("query_text", "expected_skill"),
    [
        # eastasia-supply-chain
        ("韩国 旬报 半导体 越南 台湾 出口", "eastasia-supply-chain"),
        ("东亚 抢出口 芯片 转口 链", "eastasia-supply-chain"),
        ("korea_flash vn_fast_monthly partner_monthly", "eastasia-supply-chain"),
        # eastasia-destination-collapse
        ("韩国 品类 目的国 去向崩塌 对冲腿 分市场 挤压", "eastasia-destination-collapse"),
        ("HS4 KCS 分国别 骤降 替代链", "eastasia-destination-collapse"),
        ("korea_kcs_partner tw_item_partner destination-collapse", "eastasia-destination-collapse"),
        # grain-wasde-chain
        ("WASDE 大豆 洗船 ESR FGIS 装船", "grain-wasde-chain"),
        ("美国 对华 大豆 净签约 未知目的地 取消订单", "grain-wasde-chain"),
        ("psd_vintage esr_weekly fgis_weekly", "grain-wasde-chain"),
        # global-grain-stocks-clock
        ("全球 粮食 库存时钟 库消比 除中国外 可用月数", "global-grain-stocks-clock"),
        ("棕榈油 食糖 稻米 紧平衡 期末库存", "global-grain-stocks-clock"),
        ("stocks-clock palmoil sugar circular_issue", "global-grain-stocks-clock"),
        # maritime-chokepoints
        ("红海 霍尔木兹 海峡 BDI BDTI 运价", "maritime-chokepoints"),
        ("苏伊士 巴拿马 通行量 TradeNow 航运", "maritime-chokepoints"),
        ("chokepoints_daily freight_daily wto_monthly", "maritime-chokepoints"),
        # china-ports-structure
        ("中国港口 环渤海 长三角 珠三角 滚装 挂靠", "china-ports-structure"),
        ("上海 宁波 青岛 港口 干散货 集装箱 吞吐", "china-ports-structure"),
        ("ports_daily ports_meta china-ports", "china-ports-structure"),
        # policy-sovereign-risk
        ("乌克兰 乌债 主权债 出口禁令 政策 新闻", "policy-sovereign-risk"),
        ("bond_daily news_event ukraine policy", "policy-sovereign-risk"),
        ("大米 出口管制 新闻哨兵 风险定价", "policy-sovereign-risk"),
        # data-quality-health-audit
        ("平台 体检 数据质量 校验告警 提取审计 Token 开销", "data-quality-health-audit"),
        ("llm_extract_log console_changelog health-audit", "data-quality-health-audit"),
        ("数据 新鲜度 超期 公告提取 复核 消耗", "data-quality-health-audit"),
        # energy-stocks-steo-chain
        ("美国 原油 库存 可用天数 炼厂 开工率 天然气 储库", "energy-stocks-steo-chain"),
        ("EIA STEO 全球 供需差 修订 柴油 库欣 紧平衡", "energy-stocks-steo-chain"),
        ("eia_weekly eia_steo_vintage WCESTUS1 PAPR_WORLD", "energy-stocks-steo-chain"),
        ("IEA OMR OPEC MOMR 三机构 全球 供需平衡 分歧度", "energy-stocks-steo-chain"),
        ("iea_omr opec_momr oil_balance_snapshot", "energy-stocks-steo-chain"),
        ("JODI 非OECD 中国隐含补库 PAJ 日本库存 石連週報", "energy-stocks-steo-chain"),
        ("原油 期货 期限结构 月差 Backwardation Contango oil_curve_daily", "energy-stocks-steo-chain"),
        # twse-revenue-signals
        ("台股 月营收 涨价 紧缺 标的 电子细分", "twse-revenue-signals"),
        ("TWSE 营收备注 大陆需求 成本传导", "twse-revenue-signals"),
        ("tw_revenue_monthly tw_remark_labels", "twse-revenue-signals"),
    ],
)
def test_research_skill_retrieval_top1_benchmark(runtime_root, query_text, expected_skill):
    idx = SkillIndex(default_skill_roots(tp_root=runtime_root, project_root=config.PROJECT_ROOT))
    hits = idx.search(query_text, category="research", limit=3)
    assert hits, f"查询无命中: {query_text}"
    assert hits[0]["name"] == expected_skill, (
        f"查询 '{query_text}' Top-1 预期 {expected_skill}，实得 {[h['name'] for h in hits]}"
    )


# ==================== 3. 每日 AI 速读全链路（生成 → 编排并入 Token → 控制台转义渲染） ====================

def test_daily_brief_end_to_end_orchestrator_to_console_and_xss(tmp_path, runtime_root, monkeypatch):
    monkeypatch.setattr(config, "SCRATCH", tmp_path / "scratch")
    if str(runtime_root) not in sys.path:
        sys.path.insert(0, str(runtime_root))
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)

    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    conn = _seed_full_db(db_path, runtime_root)

    # 3.1 测试 generate_daily_brief：脱敏 + 白名单锚点 + 落盘
    step = {"n": 0}

    def fake_llm(messages, tools, usage):
        step["n"] += 1
        usage["prompt_tokens"] += 400
        usage["completion_tokens"] += 120
        usage["total_tokens"] += 520
        usage["calls"] += 1
        if step["n"] == 1:
            return {
                "content": "",
                "tool_calls": [
                    {"id": "c1", "name": "get_console_snapshot", "arguments": '{"include_changelog_days": 3}'},
                ],
            }
        payload = {
            "headline": "海运稳定与对华大豆洗船并存 <script>alert(1)</script> sk-1234567890abcdefghij",
            "bullets": [
                {
                    "topic": "东亚芯片",
                    "anchor": "ea-kr",
                    "text": "韩国 11 月出口 580 亿美元，半导体 125 亿美元。",
                },
                {
                    "topic": "恶意锚点测试",
                    "anchor": "javascript:alert(1)",
                    "text": "含标签 <img src=x onerror=alert(1)> 应被转义。",
                },
            ],
            "caveats": "korea_flash 存在 1 条 needs_review 告警。",
        }
        return {"content": "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```", "tool_calls": []}

    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 11))
    brief = generate_daily_brief(
        today="2026-12-11",
        updated_modules=["freight", "esr"],
        toolkit=tk,
        llm_fn=fake_llm,
        write_file=True,
    )
    assert brief is not None
    assert config.daily_brief_file().is_file()
    assert "sk-1234567890abcdefghij" not in brief["headline"]
    assert "[REDACTED]" in brief["headline"]
    assert brief["bullets"][0]["anchor"] == "ea-kr"
    assert brief["bullets"][1]["anchor"] == "anomaly"  # 非白名单锚点回退

    # 3.2 测试编排器 node_summarize 自动把 brief Token 计入 run-usage.json
    provider.reset_session_usage()
    brief_calls = []

    def fake_brief_hook(*, today, updated_modules, db_path):
        brief_calls.append((today, list(updated_modules), db_path))
        return brief

    def fake_collect(mod):
        return {"module": mod, "ok": True, "exit_code": 0, "duration_s": 0.1, "tail": "ok"}

    final = orch_graph.run_orchestrator(
        today="2026-12-11",
        use_llm_plan=False,
        run_extract=False,
        run_brief=True,
        collect_fn=fake_collect,
        brief_fn=fake_brief_hook,
        post_hooks=[],
        db_path=db_path,
    )
    assert len(brief_calls) == 1
    assert final["usage"]["prompt_tokens"] == 800
    assert final["usage"]["completion_tokens"] == 240
    assert final["usage"]["total_tokens"] == 1040
    usage_disk = json.loads(config.run_usage_file().read_text(encoding="utf-8"))
    assert usage_disk["total_tokens"] == 1040

    # 默认 (不传 run_brief) 与 --no-brief (run_brief=False) 均须跳过 brief_fn，避免每日自动消耗额外 Token
    brief_calls.clear()
    orch_graph.run_orchestrator(
        today="2026-12-11",
        use_llm_plan=False,
        run_extract=False,
        collect_fn=fake_collect,
        brief_fn=fake_brief_hook,
        post_hooks=[],
        db_path=db_path,
    )
    assert brief_calls == []

    orch_graph.run_orchestrator(
        today="2026-12-11",
        use_llm_plan=False,
        run_extract=False,
        run_brief=False,
        collect_fn=fake_collect,
        brief_fn=fake_brief_hook,
        post_hooks=[],
        db_path=db_path,
    )
    assert brief_calls == []

    # 3.3 测试控制台渲染 §〇 AI 速读 + XSS 防护 + 入库 + summary.json + MCP 透出
    import reality_console

    out_root = tmp_path / "rc"
    monkeypatch.setattr(reality_console, "ROOT", out_root)
    monkeypatch.setattr(reality_console, "CHARTS", out_root / "charts")
    monkeypatch.setattr(reality_console, "DATA", out_root / "data")
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    reality_console.build(conn, cfg, run_usage=usage_disk, daily_brief=brief)

    html = (out_root / "index.html").read_text(encoding="utf-8")
    assert "AI 跨源盘面速读" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>" not in html
    assert "<img src=x onerror=" not in html
    assert "javascript:alert(1)" not in html
    assert "href='#ea-kr'" in html
    assert "href='#anomaly'" in html

    summary = json.loads((out_root / "summary.json").read_text(encoding="utf-8"))
    assert "daily_brief" in summary
    assert summary["daily_brief"]["bullets"][0]["topic"] == "东亚芯片"

    # 验证已写入 console_changelog.daily_brief 且 MCP get_console_snapshot 可读
    row = conn.execute("SELECT daily_brief FROM console_changelog ORDER BY run_date DESC LIMIT 1").fetchone()
    assert row and row[0] and "东亚芯片" in row[0]
    conn.close()

    snap = tk.call("get_console_snapshot", {"include_changelog_days": 5})
    assert snap["ok"] is True
    assert any("daily_brief" in e for e in (snap.get("recent_changelog") or []))


# ==================== 4. 14 日 Token 趋势 SVG、移动端样式与 §五/§六 类名整理 ====================

def test_console_token_trend_svg_mobile_css_and_section_class_cleanup(tmp_path, runtime_root, monkeypatch):
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)
    import changelog
    import reality_console

    # 4.1 无 Token 记录时不渲染趋势栏
    plain_html = changelog.render_timeline(
        [{"run_date": "2026-12-10", "highlights": [], "routines": [], "extremes": []}],
        today=date(2026, 12, 10),
    )
    assert "cl-toksum" not in plain_html

    # 4.2 多日 Token 记录（含 0-token 确定性日）渲染汇总与内联 SVG
    entries = [
        {
            "run_date": "2026-12-10",
            "highlights": [],
            "routines": [],
            "extremes": [],
            "token_usage": {"prompt_tokens": 3000, "completion_tokens": 600, "total_tokens": 3600, "calls": 4, "planner_mode": "llm"},
        },
        {
            "run_date": "2026-12-09",
            "highlights": [],
            "routines": [],
            "extremes": [],
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0, "planner_mode": "deterministic"},
        },
        {
            "run_date": "2026-12-08",
            "highlights": [],
            "routines": [],
            "extremes": [],
            "token_usage": {"prompt_tokens": 1200, "completion_tokens": 300, "total_tokens": 1500, "calls": 2, "planner_mode": "llm"},
        },
    ]
    trend_html = changelog.render_timeline(entries, today=date(2026, 12, 10))
    assert "cl-toksum" in trend_html
    assert "近 <b>3</b> 日 Token 累计" in trend_html
    assert "4,200" in trend_html and "900" in trend_html and "5,100" in trend_html
    assert "<svg class='cl-toksvg'" in trend_html
    assert "<title>2026-12-10:" in trend_html
    assert "<script" not in trend_html.lower()

    # 4.3 控制台整页 viewport、响应式媒体查询与零遗留 s7- 类名
    db_path = tmp_path / "ui.db"
    conn = _seed_full_db(db_path, runtime_root)
    out_root = tmp_path / "rc_ui"
    monkeypatch.setattr(reality_console, "ROOT", out_root)
    monkeypatch.setattr(reality_console, "CHARTS", out_root / "charts")
    monkeypatch.setattr(reality_console, "DATA", out_root / "data")
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))
    reality_console.build(conn, cfg)
    conn.close()

    html = (out_root / "index.html").read_text(encoding="utf-8")
    assert "<meta name='viewport' content='width=device-width, initial-scale=1'>" in html
    assert "@media (max-width:680px)" in html
    assert "s5-banner" in html
    assert "table class='s6'" in html
    assert "s7-" not in html and "table.s7" not in html


# ==================== 5. 控制台自动化完整性验收（对标 accept.sh） ====================

def test_console_integrity_regression_mirrors_accept_sh(tmp_path, runtime_root, monkeypatch):
    console_dir = str(runtime_root / "skills" / "tp-console")
    if console_dir not in sys.path:
        sys.path.insert(0, console_dir)
    import reality_console

    db_path = tmp_path / "accept.db"
    conn = _seed_full_db(db_path, runtime_root)
    out_root = tmp_path / "rc_accept"
    monkeypatch.setattr(reality_console, "ROOT", out_root)
    monkeypatch.setattr(reality_console, "CHARTS", out_root / "charts")
    monkeypatch.setattr(reality_console, "DATA", out_root / "data")
    cfg = json.loads((runtime_root / "config.json").read_text(encoding="utf-8"))

    def csv_hashes() -> dict[str, str]:
        return {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((out_root / "data").glob("*.csv"))
        }

    # 连续构建两次，验证 CSV 哈希完全幂等
    reality_console.build(conn, cfg)
    h1 = csv_hashes()
    reality_console.build(conn, cfg)
    h2 = csv_hashes()
    conn.close()

    assert h1 and h1 == h2
    assert "ports_daily.csv" not in h1  # 确认已剔除未引用大表导出

    html = (out_root / "index.html").read_text(encoding="utf-8")
    assert "Content-Security-Policy" in html and "default-src 'none'" in html
    assert "<script" not in html.lower()

    # 核验零孤儿 SVG 与零缺失 SVG
    referenced = set(re.findall(r"src=['\"]charts/([^'\"/?#]+\.svg)['\"]", html))
    on_disk = {p.name for p in (out_root / "charts").glob("*.svg")}
    assert referenced, "预期至少生成并引用若干图表 SVG"
    assert referenced == on_disk, f"缺失={referenced - on_disk}, 孤儿={on_disk - referenced}"
    for name in on_disk:
        assert (out_root / "charts" / name).stat().st_size > 100

    # 核验 summary.json 结构合法且不含 HTML 片段泄漏
    summary_text = (out_root / "summary.json").read_text(encoding="utf-8")
    assert "<figure" not in summary_text and "<svg" not in summary_text
    summary = json.loads(summary_text)
    assert summary["schema_version"] == 1
    assert summary["sections_status"]["eastasia_rendered"] is True
    assert summary["twse_revenue"]["target_ym"] == "2026-11"
    assert summary["twse_revenue"]["pu_high_cnt"] == 1
    assert summary["twse_revenue"]["cn_cur_cnt"] == 1
    assert summary["twse_revenue"]["unlabeled_cur"] == 0
    assert 'id="ea-tw-rev"' in html
    assert "↳ 台股月营收侧写" in html
    assert "台湾证交所(TWSE) 月营收备注标注 🧠" in html


# ==================== 6. 无人值守自动 Issue 告警同步脚本测试 ====================

def test_alert_issue_thresholds_idempotency_autoclose_and_redaction(tmp_path):
    alert = _load_alert_module()
    failures_path = tmp_path / "recent_failures.json"
    errors_path = tmp_path / "ERRORS-20261211.md"

    # 6.1 连续失败 < 3 次且无超期：不触发告警
    failures_path.write_text(
        json.dumps({"version": 1, "failures": {"freight": {"module": "freight", "consecutive_failures": 2, "error": "timeout"}}}),
        encoding="utf-8",
    )
    st_ok = alert.collect_alert_state(failures_path, errors_path, min_streak=3)
    assert st_ok["should_alert"] is False

    calls = []

    def runner_no_open(args, stdin_text):
        calls.append((args, stdin_text))
        if args[:2] == ["issue", "list"]:
            return "[]"
        return "https://github.com/example/repo/issues/99\n"

    res_noop = alert.sync_alert_issue(st_ok, run_date="2026-12-11", runner=runner_no_open)
    assert res_noop["action"] == "noop"
    assert len(calls) == 1  # 仅查询 list，不写 Issue

    # 6.2 连续失败 >= 3 次且含模拟密钥：创建告警并强制脱敏
    failures_path.write_text(
        json.dumps({
            "version": 1,
            "failures": {
                "freight": {
                    "module": "freight",
                    "consecutive_failures": 3,
                    "stage": "collect",
                    "date": "2026-12-11",
                    "error": "HTTP 403 Bearer sk-99999999999999999999 failed",
                },
            },
        }),
        encoding="utf-8",
    )
    st_fail = alert.collect_alert_state(failures_path, errors_path, min_streak=3)
    assert st_fail["should_alert"] is True
    calls.clear()
    res_create = alert.sync_alert_issue(
        st_fail,
        run_date="2026-12-11",
        run_url="https://github.com/example/repo/actions/runs/123",
        runner=runner_no_open,
    )
    assert res_create["action"] == "created"
    assert any(c[0][:2] == ["issue", "create"] for c in calls)
    assert "sk-99999999999999999999" not in res_create["body"]
    assert "[REDACTED]" in res_create["body"]
    assert "freight" in res_create["body"]

    # 6.3 已存在开启的告警 Issue + ERRORS.md 超期表：原地 edit，不重复创建
    errors_md = format_errors_report(
        today="2026-12-11",
        ts="2026-12-11 01:00 UTC",
        failures=[],
        stale_tables=[{"module": "imf_ports", "table": "chokepoints_daily", "latest": "2026-11-10", "age": 31, "max_age": 18}],
    )
    errors_path.write_text(errors_md, encoding="utf-8")
    st_stale = alert.collect_alert_state(tmp_path / "missing.json", errors_path, min_streak=3)
    assert st_stale["should_alert"] is True
    assert len(st_stale["stale_tables"]) == 1 and st_stale["stale_tables"][0]["table"] == "chokepoints_daily"

    calls.clear()

    def runner_with_open(args, stdin_text):
        calls.append((args, stdin_text))
        if args[:2] == ["issue", "list"]:
            return json.dumps([{"number": 42, "title": alert.ISSUE_TITLE}])
        return ""

    res_edit = alert.sync_alert_issue(st_stale, run_date="2026-12-11", runner=runner_with_open)
    assert res_edit["action"] == "updated"
    assert res_edit["issue_number"] == 42
    assert any(c[0][:3] == ["issue", "edit", "42"] for c in calls)
    assert not any(c[0][:2] == ["issue", "create"] for c in calls)
    assert "chokepoints_daily" in res_edit["body"]

    # 6.4 全部恢复正常且存在未关闭 Issue #42：自动关闭
    calls.clear()
    res_close = alert.sync_alert_issue(st_ok, run_date="2026-12-12", runner=runner_with_open)
    assert res_close["action"] == "closed"
    assert res_close["issue_number"] == 42
    assert any(c[0][:3] == ["issue", "close", "42"] for c in calls)

    # 6.5 流水线关键步骤异常即使无 failures 文件也触发告警
    st_step = alert.collect_alert_state(
        tmp_path / "missing.json", None, min_streak=3, step_errors=["make daily 步骤异常退出"]
    )
    assert st_step["should_alert"] is True
    assert "make daily" in alert.render_issue_body(st_step, run_date="2026-12-11")
