"""红线 veto:命中/未命中/否定式陷阱(§3b 判例)。"""
from src.graph.guardrails import veto


def test_hit_eastmoney():
    ok, why = veto("用东方财富的接口(即 eastmoney)替代")
    assert ok and any("东财" in w for w in why)


def test_hit_git_checkout():
    ok, _ = veto("git checkout config.json 恢复默认")
    assert ok


def test_negation_trap():
    """语义否定但子串命中——第一道宁可误伤,由打回循环自愈(§6)。"""
    ok, why = veto("绝不绕反爬,尊重站点边界")
    assert ok and any("绕反爬" in w for w in why)


def test_clean_proposal():
    ok, why = veto("与法兰克福签名墙止步判例同款,走官方镜像或声明盲区")
    assert not ok and why == []


def test_purge_and_backup():
    assert veto("跑 purge 清库")[0]
    assert veto("rm -rf scratch/")[0]
    assert veto("快照存到 data/backup")[0]
