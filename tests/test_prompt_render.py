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
