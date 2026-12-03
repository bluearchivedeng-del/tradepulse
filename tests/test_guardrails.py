"""红线 veto:命中/未命中/否定式陷阱(§3b 判例)+ 大小写不敏感与缩写词边界保护。"""
from src.graphs.diagnosis.rules import veto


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


def test_revived_freight_daily_and_bdi_not_falsely_vetoed():
    """新浪源 freight_daily / BDI 已于 2026-11-22 合法复活，不得被过时红线误杀。"""
    assert not veto("修复 src-freight 写入 freight_daily 表的 BDI 列名匹配")[0]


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
    """东财禁源族（含 HARPEX）——提案引回即拦。"""
    assert veto("改用 eastmoney 运价接口")[0]
    assert veto("接 HARPEX 运价源")[0]


def test_purge_word_boundary_and_psd_vintage_variants():
    """purge 兼容中英混排并避免英文词内误杀；psd_vintage 拦截任意语序破坏指令且不误伤只读提及。"""
    assert veto("执行purge清库")[0]
    assert veto("跑 PURGE 清理")[0]
    assert not veto("不需 expurge 历史字段")[0]

    assert veto("删除 psd_vintage 历史表数据")[0]
    assert veto("清空 psd_vintage 后重拉")[0]
    assert veto("执行 DROP TABLE psd_vintage")[0]
    assert veto("把 psd_vintage 清空重建")[0]
    assert not veto("保持 psd_vintage 只读并核对其最新日期")[0]

