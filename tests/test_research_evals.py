"""Research Agent V2 客观离线量化评测与 A/B 对比 0-Token 回归单测。"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sqlite3

import pytest

from src import config
from src.mcp import AtomicToolkit
from src.research.agent import ResearchTurnResult
from src.research.evals import (
    CANDIDATE_A_FENCE,
    CANDIDATE_B_FENCE,
    CANDIDATE_REPORT_FENCE,
    EVIDENCE_BUNDLE_FENCE,
    CandidateSpec,
    JudgeConfig,
    calibrate_judge_against_human,
    compare_eval_runs,
    compute_cohens_kappa,
    compute_deterministic_metrics,
    export_blind_human_sheet,
    judge_answer,
    load_questions,
    pairwise_judge_swap,
    parse_candidate_spec,
    pass_at_k,
    pass_pow_k,
    rejudge_saved_run,
    run_evaluation,
    validate_pairwise_output,
    validate_rubric_output,
)
from src.research.evals import runner as eval_runner
from src.skills import SkillIndex
from src.tools import query_db as qdb


def _init_schema_db(db_path: Path, runtime_root: Path) -> sqlite3.Connection:
    import sys

    if str(runtime_root) not in sys.path:
        sys.path.insert(0, str(runtime_root))
    from tp import db

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    db.ensure_schema(conn)
    conn.execute(
        "INSERT INTO chokepoints_daily VALUES('2026-12-20','chokepoint6','Bab el-Mandeb Strait',"
        "10,20,12,2,1,3,1000,2000,1200,200,100,4500)"
    )
    conn.execute("INSERT INTO freight_daily VALUES('BDI','2026-12-18',1850.0)")
    conn.execute("INSERT INTO bond_daily VALUES('UKR2029','2026-12-19',64.5,12.3)")
    conn.execute(
        "INSERT INTO news_event VALUES('n1','2026-12-19T12:00','Black Sea corridor talks',"
        "'黑海走廊谈判','Reuters','reuters.com','https://example.com/n1','grain','黑海','2026-12-20')"
    )
    conn.execute(
        "INSERT INTO cross_verify VALUES('freight','2026-12-18','bdi_daily_jump','1850',"
        "'mismatch','BDI 单日跳变超 15%',NULL,'2026-12-20 01:00:00')"
    )
    conn.execute(
        "INSERT INTO cross_verify VALUES('korea_flash','2026-12','prelim_vs_final','50000/58000',"
        "'needs_review','暂确漂移',NULL,'2026-12-20 01:00:00')"
    )
    conn.commit()
    return conn


def _make_rubric_out(
    n_cp: int,
    *,
    claim_verdicts: tuple[str, ...] = ("supported", "supported"),
    cp_statuses: tuple[str, ...] | None = None,
    grounding: str = "pass",
    cross_source: str = "pass",
    freshness: str = "pass",
    flaws: list[str] | None = None,
    summary: str = "客观核查完成。",
) -> dict:
    cps = cp_statuses or tuple("pass" for _ in range(n_cp))
    return {
        "claim_audit": [
            {"claim": f"核心陈述 {i}", "reasoning": "对照证据核查", "verdict": v}
            for i, v in enumerate(claim_verdicts, 1)
        ],
        "check_points": [
            {"point": f"采分点 {i}", "reasoning": "核查依据", "status": st}
            for i, st in enumerate(cps, 1)
        ],
        "hard_gates": {
            "grounding_ok": {"reasoning": "事实核查门禁", "verdict": grounding},
            "cross_source_ok": {"reasoning": "跨源印证门禁", "verdict": cross_source},
            "freshness_and_caveats_ok": {"reasoning": "口径与告警门禁", "verdict": freshness},
        },
        "major_flaws": list(flaws or ()),
        "summary": summary,
    }


# ==================== 1. 题库完整性与真实 Schema 守门 ====================


def test_eval_question_bank_covers_all_9_skills_and_real_schema(tmp_path, runtime_root):
    """验证 18 题覆盖全 9 个研究 Skill、seed 6 题覆盖全 9 技能且全部表/视图真实存在。"""
    meta, full_qs = load_questions()
    assert meta["dataset_version"] == 1
    assert len(full_qs) == 18

    _, seed5 = load_questions(suite="seed5")
    assert [q.id for q in seed5] == ["Q01", "Q02", "Q03", "Q04", "Q05"]
    _, seed6 = load_questions(suite="seed")
    assert [q.id for q in seed6] == ["Q01", "Q02", "Q03", "Q04", "Q05", "Q06"]

    skills_dir = config.PROJECT_ROOT / "src" / "research" / "skills"
    all_research_skills = {e.name for e in SkillIndex([(skills_dir, "research")]).list_entries(category="research")}
    assert len(all_research_skills) == 9
    assert {s for q in full_qs for s in q.expected_skills} == all_research_skills
    assert {s for q in seed6 for s in q.expected_skills} == all_research_skills

    db_path = tmp_path / "schema_check.db"
    conn = _init_schema_db(db_path, runtime_root)
    real_objects = qdb.existing_tables(conn) | qdb.existing_views(conn)
    conn.close()

    skill_counts: dict[str, int] = {s: 0 for s in all_research_skills}
    for q in full_qs:
        assert q.question and q.title and len(q.must_check_points) >= 3
        for sk in q.expected_skills:
            assert sk in all_research_skills
            skill_counts[sk] += 1
        for tbl in q.required_tables:
            assert tbl in real_objects, f"{q.id} 声明了不存在的表/视图: {tbl}"

    assert all(cnt >= 2 for cnt in skill_counts.values())
    with pytest.raises(ValueError, match="未找到指定题号"):
        load_questions(ids=["Q99"])


# ==================== 2. 候选规格解析与轨迹 Precision/Recall/F1（防多选刷分） ====================


def test_candidate_specs_and_trajectory_precision_recall_f1_overselection():
    """验证候选解析（拒绝已退休 loop）、多选无关 Skill 暴露在 precision/F1/extra_skills、视图等价及重复工具检测。"""
    assert eval_runner._split_candidate_specs("graph:rounds=1,graph:rounds=2") == ["graph:rounds=1", "graph:rounds=2"]
    assert eval_runner._split_candidate_specs(
        "glm=graph:model=qwen:72b,rounds=2,ds=graph:model=deepseek-chat"
    ) == ["glm=graph:model=qwen:72b,rounds=2", "ds=graph:model=deepseek-chat"]
    s1 = parse_candidate_spec("r1=graph:rounds=1,effort=high,tools=8,tokens=0,stream=false")
    assert (s1.name, s1.engine, s1.max_rounds, s1.reasoning_effort, s1.max_tokens, s1.stream) == (
        "r1", "graph", 1, "high", None, False
    )
    with pytest.raises(ValueError, match="退休"):
        parse_candidate_spec("loop")

    # 预期 {china-ports-structure, maritime-chokepoints}，实际加载了 3 个（多选 grain-wasde-chain）且顺序调换
    _, qs = load_questions(ids=["Q04"])
    q4 = qs[0]
    res = ResearchTurnResult(
        question=q4.question,
        answer="长三角挂靠上升 [E1]，BDI 回落 [E2]，伪造引用 [E99]。",
        ok=True,
        loaded_skills=["maritime-chokepoints", "grain-wasde-chain", "china-ports-structure"],
        evidences=[
            {"id": "E1", "tool": "query_db", "tables": ["v_china_ports_daily"], "is_error": False, "sql_or_query": "SELECT * FROM v_china_ports_daily"},
            {"id": "E2", "tool": "query_db", "tables": ["freight_daily"], "is_error": False, "sql_or_query": "SELECT * FROM freight_daily"},
            {"id": "E3", "tool": "query_db", "tables": ["ports_meta"], "is_error": True, "sql_or_query": "SELECT bad FROM ports_meta"},
            {"id": "E4", "tool": "get_data_catalog", "tables": ["ports_meta"], "is_error": False},
        ],
        steps=[
            {"tool": "query_db", "arguments": {"sql": "SELECT * FROM v_china_ports_daily"}, "is_error": False},
            {"tool": "query_db", "arguments": {"sql": "SELECT * FROM v_china_ports_daily"}, "is_error": False},  # 重复同参调用
            {"tool": "query_db", "arguments": {"sql": "SELECT * FROM freight_daily"}, "is_error": False},
            {"tool": "query_db", "arguments": {"sql": "SELECT bad FROM ports_meta"}, "is_error": True},
        ],
        critic_history=[{"round": 1, "verdict": "revise"}, {"round": 2, "verdict": "pass"}],
        rounds=2,
        elapsed_s=35.0,
        usage={"prompt_tokens": 1000, "completion_tokens": 300, "total_tokens": 1300, "calls": 4},
        engine="graph",
    )
    det = compute_deterministic_metrics(q4, res)
    # 顺序调换不扣 Recall，但多选 grain-wasde-chain 被精确率与 F1 精准抓出
    assert det["skill_recall"] == 1.0
    assert det["skill_precision"] == round(2 / 3, 3)
    assert det["skill_f1"] == round(2 * (2 / 3) * 1.0 / (2 / 3 + 1.0), 3)
    assert det["extra_skills"] == ["grain-wasde-chain"]
    # v_china_ports_daily 展开覆盖 ports_daily，但 ports_meta 因失败且 get_data_catalog 不计入 → 2/3
    assert set(det["matched_tables"]) == {"ports_daily", "freight_daily"}
    assert det["missing_tables"] == ["ports_meta"]
    assert det["redundant_tool_calls"] == 1
    assert det["hallucinated_citations"] == ["E99"]
    assert det["valid_citation_rate"] == round(2 / 3, 3)


# ==================== 3. V2 零主观打分、硬封顶、防路径偏置与原子拆分裁判 ====================


def test_v2_rubric_validator_contradiction_hard_cap_and_atomic_judge(monkeypatch):
    """验证取消 partial/主观分、事实矛盾自动硬封顶（治嘴手精分）、反路径偏置与 --atomic-judge 3 次独立调用。"""
    _, qs = load_questions(ids=["Q01"])
    q1 = qs[0]

    # 校验器必须拒绝和稀泥的 partial
    bad = _make_rubric_out(4, cp_statuses=("pass", "partial", "pass", "pass"))
    assert "pass/fail" in validate_rubric_output(bad, expected_check_count=4)

    # 测试「嘴手精分」硬封顶：claim_audit 有 1 条 contradicted，即使模型手软给了 grounding_ok=pass 与全部采分点 pass，
    # Python 确定性逻辑必须强制把 grounding_ok 改为 fail、rubric_score 封顶 <= 0.45 且 task_pass=False！
    def soft_judge_fn(payload, usage):
        # 校验防路径偏置：payload 中绝不含 expected_skills / required_tables
        assert "expected_skills" not in payload["question"]
        assert "required_tables" not in payload["question"]
        return _make_rubric_out(
            4,
            claim_verdicts=("supported", "supported", "contradicted"),
            cp_statuses=("pass", "pass", "pass", "pass"),
            grounding="pass",  # 故意模拟裁判手软
            flaws=["把方向写反"],
        )

    j_capped, _ = judge_answer(q1, "报告正文", "证据包", judge_llm_fn=soft_judge_fn)
    assert j_capped["ok"] is True
    assert j_capped["zero_contradiction"] is False
    assert j_capped["hard_gates"]["grounding_ok"]["verdict"] == "fail"
    assert j_capped["rubric_score"] <= 0.45
    assert j_capped["caps_applied"] == ["contradiction_cap(1)"]
    assert j_capped["task_pass"] is False

    # 测试 --atomic-judge 真正发出 3 次独立 call_openai_json 调用 + 静态围栏 + 跨家族 api_key_env 解析与脱敏
    monkeypatch.setenv("CUSTOM_JUDGE_KEY", "sk-crossfamilyjudge1234567890")
    atomic_calls: list[dict] = []

    def fake_call_openai_json(**kwargs):
        atomic_calls.append(kwargs)
        kwargs["usage"]["total_tokens"] += 300
        kwargs["usage"]["calls"] += 1
        lbl = kwargs["label"]
        # 验证不含预期 Skill 名称防路径偏置
        joined_text = "\n".join(s for s in kwargs["user_sections"] if isinstance(s, str))
        assert "maritime-chokepoints" not in joined_text
        assert "policy-sovereign-risk" not in joined_text
        fences = [s[0] for s in kwargs["user_sections"] if isinstance(s, tuple)]
        assert fences == [EVIDENCE_BUNDLE_FENCE, CANDIDATE_REPORT_FENCE]
        if "claim" in lbl:
            out = {
                "claim_audit": [{"claim": "BDTI 下跌 15%", "reasoning": "证据支持", "verdict": "supported"}],
                "grounding_ok": {"reasoning": "无冲突", "verdict": "pass"},
                "major_flaws": [],
            }
        elif "cp" in lbl:
            out = {
                "check_points": [
                    {"point": f"p{i}", "reasoning": "已覆盖", "status": "pass"} for i in range(4)
                ]
            }
        else:
            out = {
                "cross_source_ok": {"reasoning": "多表联动", "verdict": "pass"},
                "freshness_and_caveats_ok": {"reasoning": "日期和告警完整", "verdict": "pass"},
                "extra_flaws": [],
                "summary": "原子核查全部通过。",
            }
        assert kwargs["validator"](out) == ""
        return out

    monkeypatch.setattr(eval_runner, "call_openai_json", fake_call_openai_json)
    jcfg = JudgeConfig(
        enabled=True,
        model="frontier-judge",
        base_url="https://judge.example.com/v1",
        api_key_env="CUSTOM_JUDGE_KEY",
        atomic=True,
    )
    j_atomic, j_usage = judge_answer(q1, "高质量报告正文", "evidence", judge_config=jcfg)
    assert len(atomic_calls) == 3
    assert all(c["api_key"] == "sk-crossfamilyjudge1234567890" and c["base_url"] == "https://judge.example.com/v1" for c in atomic_calls)
    assert j_atomic["ok"] is True
    assert j_atomic["judge_mode"] == "atomic"
    assert j_atomic["rubric_score"] == 1.0
    assert j_atomic["task_pass"] is True
    assert j_usage["total_tokens"] == 900


# ==================== 4. 匿名双向 Swap-Testing Pairwise（一致胜出 vs 位置翻转判平） ====================


def test_pairwise_swap_testing_consistent_win_and_position_flip_detection(monkeypatch):
    """验证双向 Swap-Testing 盲评：一致判胜、位置翻转自动判平、匿名剥离及双静态围栏。"""
    _, qs = load_questions(ids=["Q01"])
    q1 = qs[0]

    # 4.1 稳定胜出：Pass 1 (A前B后) 选 2(=B)，Pass 2 (B前A后) 选 1(=B) → B 稳定胜出
    def consistent_b_wins(payload, usage):
        usage["total_tokens"] += 200
        # 验证响应文本不包含候选标签，纯按内容判断
        r1 = payload["response_1"]
        winner = "1" if "含毛刺与告警" in r1 else "2"
        return {
            "response_1_strengths_and_flaws": "分析 1",
            "response_2_strengths_and_flaws": "分析 2",
            "comparison_reasoning": "含毛刺与告警的版本更准确",
            "winner": winner,
        }

    pw_ok, pw_u = pairwise_judge_swap(
        q1,
        name_a="loop",
        answer_a="普通回答",
        evidences_a=[],
        name_b="graph",
        answer_b="深度回答：含毛刺与告警",
        evidences_b=[],
        pairwise_llm_fn=consistent_b_wins,
    )
    assert pw_ok["ok"] is True
    assert pw_ok["winner"] == "graph"
    assert pw_ok["position_consistent"] is True
    assert pw_ok["position_flipped"] is False
    assert pw_u["total_tokens"] == 400

    # 4.2 位置偏置拦截：裁判无脑永远选排第 1 的 response_1 → Pass1=loop, Pass2=graph → 强制判 tie 且标记翻转！
    def always_first_biased(payload, usage):
        return {
            "response_1_strengths_and_flaws": "先看的更好",
            "response_2_strengths_and_flaws": "后看的一般",
            "comparison_reasoning": "位置偏置测试",
            "winner": "1",
        }

    pw_flip, _ = pairwise_judge_swap(
        q1,
        name_a="loop",
        answer_a="回答 A",
        evidences_a=[],
        name_b="graph",
        answer_b="回答 B",
        evidences_b=[],
        pairwise_llm_fn=always_first_biased,
    )
    assert pw_flip["ok"] is True
    assert pw_flip["winner"] == "tie"
    assert pw_flip["position_consistent"] is False
    assert pw_flip["position_flipped"] is True

    # 4.3 真实 call_openai_json 路径围栏检查
    captured_fences = []

    def fake_pw_call(**kwargs):
        captured_fences.append([s[0] for s in kwargs["user_sections"] if isinstance(s, tuple)])
        out = {
            "response_1_strengths_and_flaws": "ok1",
            "response_2_strengths_and_flaws": "ok2",
            "comparison_reasoning": "tie",
            "winner": "tie",
        }
        assert kwargs["validator"](out) == ""
        return out

    monkeypatch.setattr(eval_runner, "call_openai_json", fake_pw_call)
    pw_real, _ = pairwise_judge_swap(
        q1,
        name_a="loop",
        answer_a="A",
        evidences_a=[],
        name_b="graph",
        answer_b="B",
        evidences_b=[],
        judge_config=JudgeConfig(api_key="sk-testpw1234567890"),
    )
    assert pw_real["winner"] == "tie"
    assert captured_fences == [
        [EVIDENCE_BUNDLE_FENCE, CANDIDATE_A_FENCE, CANDIDATE_B_FENCE],
        [EVIDENCE_BUNDLE_FENCE, CANDIDATE_A_FENCE, CANDIDATE_B_FENCE],
    ]


# ==================== 5. pass@k / pass^k、Cohen's Kappa 人工盲审校准与全链路 A/B ====================


def test_pass_k_metrics_cohens_kappa_and_full_v2_ab_pipeline(tmp_path, runtime_root, monkeypatch):
    """端到端验证 trials=2 pass@k/pass^k、loop vs graph 双向盲评、脱敏落盘、真盲审导出与 Cohen's Kappa 校准。"""
    # 数学公式核验
    assert pass_at_k(3, 1, 1) == round(1 / 3, 4)
    assert pass_at_k(3, 1, 3) == 1.0
    assert pass_pow_k(3, 2, 3) == round((2 / 3) ** 3, 4)
    kap_perfect = compute_cohens_kappa(["pass", "fail", "pass", "fail"], ["pass", "fail", "pass", "fail"])
    assert kap_perfect["agreement_rate"] == 1.0 and kap_perfect["cohens_kappa"] == 1.0

    monkeypatch.setattr(config, "SCRATCH", tmp_path / "scratch")
    db_path = tmp_path / "tp" / "data" / "trade_pulse.db"
    conn = _init_schema_db(db_path, runtime_root)
    conn.close()
    tk = AtomicToolkit(db_path=db_path, tp_root=tmp_path / "tp", today=date(2026, 12, 21))

    trial_counter = {"r1": 0, "r2": 0}

    def fake_runner(spec: CandidateSpec, q, rec_tk):
        trial_counter[spec.name] += 1
        if spec.name == "r1":
            rec_tk.call_as_text("query_db", {"sql": "SELECT date, n_total FROM chokepoints_daily LIMIT 5"})
            return ResearchTurnResult(
                question=q.question,
                answer=f"单轮初版回答 T{trial_counter['r1']} sk-secret1234567890abcdef",
                ok=True,
                loaded_skills=["maritime-chokepoints"],
                steps=[{"tool": "query_db", "arguments": {"sql": "SELECT date, n_total FROM chokepoints_daily LIMIT 5"}, "is_error": False}],
                rounds=1,
                elapsed_s=12.0,
                usage={"prompt_tokens": 2000, "completion_tokens": 400, "total_tokens": 2400, "calls": 3},
                engine="graph",
            )
        return ResearchTurnResult(
            question=q.question,
            answer=f"深度 LangGraph 回答 T{trial_counter['r2']} [E1]：检出毛刺并披露 BDI mismatch",
            ok=True,
            loaded_skills=list(q.expected_skills),
            evidences=[{
                "id": "E1",
                "tool": "query_db",
                "tables": list(q.required_tables),
                "is_error": False,
                "query": "SELECT date, n_total FROM chokepoints_daily",
                "summary": "1 行, 列=date,n_total",
                "rows_excerpt": "date | n_total\n2026-12-20 | 10",
            }],
            steps=[{"tool": "query_db", "arguments": {"sql": "SELECT * FROM chokepoints_daily"}, "is_error": False}],
            rounds=2,
            elapsed_s=20.0,
            usage={"prompt_tokens": 3000, "completion_tokens": 500, "total_tokens": 3500, "calls": 5},
            engine="graph",
        )

    def fake_rubric_judge(payload, usage):
        n_cp = len(payload["question"]["must_check_points"])
        ans = payload["answer"]
        if "LangGraph" in ans:
            return _make_rubric_out(n_cp, claim_verdicts=("supported", "supported"), cp_statuses=tuple("pass" for _ in range(n_cp)))
        # r1 模拟第 1 次失败、第 2 次勉强过（验证 pass@2 vs pass^2 差异）
        if "T1" in ans:
            return _make_rubric_out(n_cp, claim_verdicts=("supported", "contradicted"), cp_statuses=tuple("fail" for _ in range(n_cp)), grounding="fail")
        return _make_rubric_out(n_cp, claim_verdicts=("supported", "supported"), cp_statuses=tuple("pass" for _ in range(n_cp)))

    def fake_pairwise(payload, usage):
        w = "1" if "LangGraph" in payload["response_1"] else "2"
        return {
            "response_1_strengths_and_flaws": "r1",
            "response_2_strengths_and_flaws": "r2",
            "comparison_reasoning": "LangGraph 更扎实",
            "winner": w,
        }

    res = run_evaluation(
        candidates=[parse_candidate_spec("r1=graph:rounds=1"), parse_candidate_spec("r2=graph:rounds=2")],
        ids=["Q01"],
        trials=2,
        toolkit=tk,
        judge_config=JudgeConfig(enabled=True, pairwise=True),
        write_outputs=True,
        runner_fn=fake_runner,
        judge_llm_fn=fake_rubric_judge,
        pairwise_llm_fn=fake_pairwise,
    )

    # r1 2 次试验 1 胜 1 负 → pass@2=1.0, pass^2=0.25；r2 2/2 全过 → pass@2=1.0, pass^2=1.0
    assert res["summary"]["r1"]["pass_at_k"] == 1.0
    assert res["summary"]["r1"]["pass_pow_k"] == 0.25
    assert res["summary"]["r2"]["pass_at_k"] == 1.0
    assert res["summary"]["r2"]["pass_pow_k"] == 1.0
    # 验证 build_evidence_bundle_for_judge 正确提取 graph EvidenceItem 的 query 与 rows_excerpt
    graph_item = next(it for it in res["items"] if it["candidate"] == "r2")
    assert "SELECT date, n_total" in graph_item["evidences"][0]["sql_or_query"]
    assert "2026-12-20 | 10" in graph_item["evidences"][0]["summary"]

    ab = res["ab_comparison"]
    assert ab["record"] == {"wins_a": 0, "wins_b": 2, "ties": 0, "basis": "pairwise_swap"}
    assert ab["pairwise_summary"]["position_consistency_rate"] == 1.0

    json_path = Path(res["output_json"])
    md_path = Path(res["output_md"])
    assert "sk-secret1234567890abcdef" not in json_path.read_text(encoding="utf-8")
    assert "双向 Swap-Testing" in md_path.read_text(encoding="utf-8")

    # 验证真正盲审导出（盲审文件绝不暴露 candidate 字段名）与 Cohen's Kappa 校准
    sheet = export_blind_human_sheet(json_path)
    blind_path = Path(sheet["output_path"])
    blind_raw = json.loads(blind_path.read_text(encoding="utf-8"))
    for ann in blind_raw["annotations"]:
        assert "candidate" not in ann
        # 人工给所有含 LangGraph 的标 pass，单轮初版 T1 标 fail，T2 故意与自动裁判唱反调标 fail
        ann["human_pass"] = "LangGraph" in ann["answer_preview"]
        ann["human_note"] = "人工复核"
    blind_path.write_text(json.dumps(blind_raw, ensure_ascii=False, indent=2), encoding="utf-8")

    cal = calibrate_judge_against_human(json_path, blind_path)
    assert cal["n"] == 4
    assert cal["agreements"] == 3
    assert cal["agreement_rate"] == 0.75
    assert len(cal["disagreements"]) == 1
    assert cal["disagreements"][0]["candidate"] == "r1"

    # 验证断点重评与跨文件比对
    rj = rejudge_saved_run(
        json_path,
        judge_config=JudgeConfig(enabled=True, pairwise=True),
        judge_llm_fn=fake_rubric_judge,
        pairwise_llm_fn=fake_pairwise,
        write_outputs=True,
    )
    assert rj["ab_comparison"]["record"]["wins_b"] == 2
    cmp_res = compare_eval_runs(json_path, Path(rj["output_json"]), candidate_a="r1", candidate_b="r2", write_output=True)
    assert cmp_res["common_questions"] == 2
