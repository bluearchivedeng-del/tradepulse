"""render_sections:payload → XML 分节(§5 2026-11-18 修订)。

长文本字段(源码/docstring/SKILL.md)以原始换行进标签,不再被 JSON
字符串转义压扁;结构字段(列表/字典)在标签内以 JSON 保形。
"""
from src.llm.provider import render_sections


def test_string_keeps_newlines_unescaped():
    out = render_sections({"target_file": "A = 1\nB = 2"})
    assert "<target_file>\nA = 1\nB = 2\n</target_file>" in out
    assert "\\n" not in out and '\\"' not in out   # 换行/引号不被转义


def test_structured_fields_json_inside_tags():
    out = render_sections({"past_incidents": [{"module": "usda",
                                               "hypothesis": "T_transient"}]})
    assert "<past_incidents>" in out and '"module": "usda"' in out


def test_multi_section_order_preserved():
    out = render_sections({"module": "usda", "error": "HTTP 500",
                           "reproduce_tail": "...x"})
    assert out.index("<module>") < out.index("<error>") < out.index(
        "<reproduce_tail>")


def test_empty_string_and_none():
    out = render_sections({"e": "", "n": None, "ok": True})
    assert "<e>\n\n</e>" in out
    assert "<n>\nnull\n</n>" in out and "<ok>\ntrue\n</ok>" in out


def test_reproduce_polarity_wording_and_classify_tail_preserved():
    """防止 AI 把 reproduce_ok=True / 『复现成功』反向理解为故障稳定复现，
    且确保 11 张表新鲜度摘要不会把采集器写入日志截断。"""
    from src.graphs.diagnosis import nodes as N
    from src.graphs.diagnosis import models as deepseek

    captured = {}

    class CaptureLLM:
        name = "capture"
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}

        def decide(self, node, payload):
            captured[node] = payload
            if node == "classify":
                return {"hypothesis": "T_transient", "rationale": "单跑通过已自愈"}
            return {"proposal": "单跑恢复无需改码", "verdict": "diagnosed"}

    freshness_block = "\n".join(
        f"  table_{i:<18} 最新 2026-11-30  共 {10000 + i} 行" for i in range(11)
    )
    replay_ok_out = (
        "[portwatch] 海峡 since=2026-11-10, 港口 since=2026-11-08(合并增量)\n"
        "[portwatch] 海峡写入 104 行\n"
        "[portwatch] 港口写入 936 行\n"
        "[portwatch] 港口静态属性写入 2071 行(全量,含未监控港)\n"
        "[adapter] run() 完成\n"
        "[adapter] 各表新鲜度:\n"
        + freshness_block
    )
    assert len(freshness_block) > 450

    nodes = N.make_nodes(CaptureLLM())
    inc = {
        "module": "portwatch",
        "kind": "error",
        "source": "fixture:reproduce-polarity",
        "error": "海峡层: PortWatch API 错误: {'code': 400, 'message': 'Invalid URL'}",
        "replay_stdout": replay_ok_out,
    }
    rep_out = nodes["step_reproduce"]({"incident": inc})
    assert "单跑采集通过(原报错未复现/已恢复)" in rep_out["evidence"][0]
    assert "] 成功(" not in rep_out["evidence"][0]

    cls_out = nodes["classify"]({"incident": inc, "reproduce": rep_out["reproduce"]})
    assert cls_out["hypothesis"] == "T_transient"
    cls_payload = captured["classify"]
    assert cls_payload["reproduce_ok"] is True
    assert "原报错未复现/已恢复" in cls_payload["reproduce_status"]
    assert "[portwatch] 海峡写入 104 行" in cls_payload["reproduce_tail"]

    rep_fail_out = nodes["step_reproduce"]({
        "incident": {**inc, "replay_stdout": "[adapter] FAIL run RuntimeError: 400 Invalid URL"}
    })
    assert "单跑采集仍报错(故障复现)" in rep_fail_out["evidence"][0]

    rpt_out = nodes["step_report"]({
        "incident": inc,
        "reproduce": rep_out["reproduce"],
        "hypothesis": "T_transient",
        "verdict": "diagnosed",
        "fix_proposal": "单跑恢复",
        "evidence": rep_out["evidence"],
    })
    assert "单跑采集通过(原报错未复现/已恢复)" in rpt_out["report"]

    assert "严禁理解反" in deepseek.PROMPTS["classify"]
    assert "原报错未复现/已恢复" in deepseek.PROMPTS["classify"]
    assert "原报错未复现/已恢复" in deepseek.PROMPTS["propose"]
