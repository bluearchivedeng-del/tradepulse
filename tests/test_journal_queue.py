"""JournalLLM:列表型条目=多稿决策队列(打回循环逐稿弹出),文件不消费。"""
import json

import pytest

from src.llm import journal_llm
from src.llm.journal_llm import JournalLLM, PendingDecision


@pytest.fixture
def journal_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(journal_llm, "JOURNAL_DIR", tmp_path)
    return tmp_path


def test_queue_pops_in_order(journal_dir):
    (journal_dir / "case.json").write_text(json.dumps({
        "propose": [{"proposal": "第一稿", "verdict": "needs_human"},
                    {"proposal": "第二稿", "verdict": "needs_human"}]}), "utf-8")
    llm = JournalLLM("case")
    assert llm.decide("propose", {})["proposal"] == "第一稿"
    assert llm.decide("propose", {})["proposal"] == "第二稿"


def test_queue_exhausted_raises(journal_dir):
    (journal_dir / "case.json").write_text(json.dumps({
        "propose": [{"proposal": "唯一稿", "verdict": "needs_human"}]}), "utf-8")
    llm = JournalLLM("case")
    llm.decide("propose", {})
    with pytest.raises(ValueError):
        llm.decide("propose", {})


def test_missing_node_dumps_pending(journal_dir, monkeypatch):
    import src.config as config
    monkeypatch.setattr(config, "SCRATCH", journal_dir / "scratch")
    (journal_dir / "case.json").write_text("{}", "utf-8")
    with pytest.raises(PendingDecision):
        JournalLLM("case").decide("classify", {"module": "usda"})
    assert (journal_dir / "scratch" / "journal-pending"
            / "case-classify.json").exists()


def test_single_entry_reusable_within_instance(journal_dir):
    """标量条目:同实例多次调用同值(非队列语义)。"""
    (journal_dir / "case.json").write_text(json.dumps({
        "classify": {"hypothesis": "T_transient", "rationale": "r"}}), "utf-8")
    llm = JournalLLM("case")
    assert llm.decide("classify", {}) == llm.decide("classify", {})
