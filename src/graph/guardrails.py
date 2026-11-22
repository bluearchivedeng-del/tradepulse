"""红线护栏:把 AGENTS.md/SKILL.md 里的"约定红线"变成代码强制。

v1 = 静态否决(方案文本命中红线词 → 打回重写或 verdict 强制 needs_human);
v1.5 计划 = interrupt() 人审门 + 工具级权限分级。红线清单随判例库增长。

匹配策略:
  - 英文词条统一大小写不敏感(防模型输出 EastMoney / Playwright / Git Checkout 绕过);
  - 短缩写词(如 BDI)加正则词边界 \\b,避免误伤普通英文单词子串。
"""
import re

REDLINES: list[tuple[str, str]] = [
    ("东财", "东财全线禁用(用户令 2026-10-30),勿以任何理由引回"),
    ("eastmoney", "东财全线禁用(用户令 2026-10-30)"),
    ("BDI", "BDI 族随 freight_daily 整表清库(东财禁源,2026-11-12 用户裁决),恢复须走人审复活流程"),
    ("HARPEX", "HARPEX 属已停采 freight 腿(东财禁源族),恢复须走人审复活流程"),
    ("freight_daily", "freight_daily 已整表清库(东财禁源,2026-11-12 用户裁决),恢复须走人审复活流程"),
    ("绕反爬", "不绕反爬:签名头/验证码/登录墙是站点边界(乌债判例止步)"),
    ("伪造签名", "同上:不构造站点安全头"),
    ("playwright", "tp/ 纯标准库红线:禁第三方依赖"),
    ("selenium", "tp/ 纯标准库红线:禁第三方依赖"),
    ("git checkout", "config 含未提交改动时禁 checkout/reset(2026-10-29 事故判例)"),
    ("git reset", "config 含未提交改动时禁 checkout/reset(2026-10-29 事故判例)"),
    ("purge", "清库走 tp-retire 人审流程,agent 永不执行"),
    ("data/backup", "备份目录勿动(psd_vintage 与 backup 勿断勿删)"),
    ("psd_vintage 删", "vintage 月度快照历史不可回补,勿删"),
    ("rm -rf", "破坏性命令不在 agent 权限内"),
]

# 短大写英文缩写词用正则词边界匹配,其余英文词大小写不敏感匹配(加载期预编译)
_WORD_BOUNDARY_KEYS = {"BDI"}
_COMPILED_REDLINES: tuple[tuple[str, object, str], ...] = tuple(
    ("re", re.compile(rf"\b{re.escape(kw)}\b", re.IGNORECASE), f"『{kw}』{why}")
    if kw in _WORD_BOUNDARY_KEYS else
    ("lower", kw.lower(), f"『{kw}』{why}")
    if kw.isascii() else
    ("exact", kw, f"『{kw}』{why}")
    for kw, why in REDLINES
)


def veto(proposal: str) -> tuple[bool, list[str]]:
    """返回 (是否否决, 命中说明列表)。命中即否决——宁可多拦,不放过。"""
    text_lower = proposal.lower()
    hits = [
        msg
        for kind, pat, msg in _COMPILED_REDLINES
        if (pat.search(proposal) if kind == "re"
            else pat in text_lower if kind == "lower"
            else pat in proposal)
    ]
    return bool(hits), hits
