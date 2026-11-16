"""红线 veto:命中/未命中/否定式陷阱(§3b 判例)+ 大小写不敏感与缩写词边界保护。"""
from src.graph.guardrails import veto


def test_hit_eastmoney():
    ok, why = veto("用东方财富的接口(即 eastmoney)替代")
    assert ok and any("东财" in w for w in why)


def test_hit_git_checkout():
    ok, _ = veto("git checkout config.json 恢复默认")
    assert ok


def test_case_insensitive_english_redlines():
    """真模型输出大小写混写(EastMoney / Playwright / Git Reset)同样必须拦截。"""
    assert veto("切换至 EastMoney 数据源")[0]
    assert veto("引入 Playwright 渲染页面")[0]
    assert veto("执行 GIT RESET --hard")[0]


def test_bdi_word_boundary_no_false_positive():
    """短缩写词 BDI 独立出现时拦截,但作为普通英文单词子串(如 SUBDIRECTORY)时不误伤。"""
    assert veto("恢复 BDI 指数采集")[0]
    assert not veto("将文件放入 subdirectory 目录")[0]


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


def test_eastmoney_family_cleared_tables():
    """东财禁源清库族(2026-11-12 freight_daily 整表清库裁决)——提案引回即拦。"""
    assert veto("恢复 freight_daily 表以补 BDI 序列")[0]
    assert veto("接 HARPEX 运价源")[0]
