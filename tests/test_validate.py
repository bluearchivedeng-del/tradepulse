"""决策校验(三 provider 共用的第 2 道防线)。"""
from src.graphs.diagnosis.schema import validate_decision


def test_classify_valid():
    assert validate_decision("classify",
                             {"hypothesis": "A_endpoint", "rationale": "r"}) == ""


def test_classify_bad_enum():
    assert "hypothesis 非法" in validate_decision(
        "classify", {"hypothesis": "Z_magic", "rationale": "r"})


def test_classify_missing_rationale():
    assert validate_decision("classify", {"hypothesis": "unknown"}) != ""
    assert validate_decision("classify", {"hypothesis": "unknown", "rationale": "   "}) != ""


def test_propose_bad_verdict():
    assert "verdict 非法" in validate_decision(
        "propose", {"proposal": "p", "verdict": "maybe"})


def test_unknown_node_rejected():
    """未知 node 名必须报错拒绝,不得静默返回空串放行。"""
    err = validate_decision("clasify_typo", {"hypothesis": "unknown", "rationale": "r"})
    assert "未知决策点" in err


def test_not_dict():
    assert validate_decision("classify", ["not", "dict"]) != ""


def test_investigate_valid_and_invalid_contracts():
    assert validate_decision(
        "investigate",
        {"action": "http_probe", "args": {"url": "https://services9.arcgis.com/x"}, "reason": "核查元数据"},
    ) == ""
    assert validate_decision(
        "investigate",
        {"action": "query_db", "args": {"sql": "SELECT COUNT(*) FROM ports_daily", "db": "live"}, "reason": "核查行数"},
    ) == ""
    assert validate_decision(
        "investigate",
        {"action": "read_config", "args": {"section": "chokepoints"}, "reason": "核查海峡配置"},
    ) == ""
    assert validate_decision(
        "investigate",
        {"action": "done", "args": {"summary": "证据已闭环"}, "reason": "收敛"},
    ) == ""

    assert "action 非法" in validate_decision("investigate", {"action": "shell", "args": {}, "reason": "r"})
    assert "缺 reason" in validate_decision("investigate", {"action": "done", "args": {}, "reason": ""})
    nested_err = validate_decision(
        "investigate",
        {"action": "done", "args": {"summary": "ok", "reason": "误放内层"}},
    )
    assert "缺 reason" in nested_err and "勿放入 args 内" in nested_err
    assert "url" in validate_decision("investigate", {"action": "http_probe", "args": {"url": "file:///etc/passwd"}, "reason": "r"})
    assert "sql" in validate_decision("investigate", {"action": "query_db", "args": {}, "reason": "r"})
    assert "db 非法" in validate_decision(
        "investigate",
        {"action": "query_db", "args": {"sql": "SELECT 1", "db": "evil"}, "reason": "r"},
    )
    assert "section" in validate_decision("investigate", {"action": "read_config", "args": {}, "reason": "r"})
