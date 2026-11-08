"""决策校验(三 provider 共用的第 2 道防线)。"""
from src.llm.validate import validate_decision


def test_classify_valid():
    assert validate_decision("classify",
                             {"hypothesis": "A_endpoint", "rationale": "r"}) == ""


def test_classify_bad_enum():
    assert "hypothesis 非法" in validate_decision(
        "classify", {"hypothesis": "Z_magic", "rationale": "r"})


def test_classify_missing_rationale():
    assert validate_decision("classify", {"hypothesis": "unknown"}) != ""


def test_propose_bad_verdict():
    assert "verdict 非法" in validate_decision(
        "propose", {"proposal": "p", "verdict": "maybe"})


def test_not_dict():
    assert validate_decision("classify", ["not", "dict"]) != ""
