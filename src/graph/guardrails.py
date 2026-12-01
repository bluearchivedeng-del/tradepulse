"""红线护栏:把工程红线变成确定性代码强制拦截。

静态否决(方案文本或代码 diff 命中红线词 → 打回重写或 verdict 强制 needs_human)。
注:原 2026-11-12 随东财停采的 freight_daily / BDI 已于 2026-11-22 经新浪财经宏观库
合法复活(见 src/registry.py),故仅保留东财/HARPEX 等禁源红线,避免误杀 src-freight。

匹配策略:
  - 英文词条统一大小写不敏感(防模型输出 EastMoney / Playwright / Git Checkout 绕过);
  - 短缩写词加正则词边界 \\b,避免误伤普通英文单词子串。
"""
import re

REDLINES: list[tuple[str, str]] = [
    ("东财", "东财全线禁用,勿以任何理由引回"),
    ("eastmoney", "东财全线禁用"),
    ("HARPEX", "HARPEX 属已停采禁源族,恢复须走人审流程"),
    ("绕反爬", "不绕反爬:签名头/验证码/登录墙是站点边界(乌债判例止步)"),
    ("伪造签名", "同上:不构造站点安全头"),
    ("playwright", "tp/ 纯标准库红线:禁第三方依赖"),
    ("selenium", "tp/ 纯标准库红线:禁第三方依赖"),
    ("git checkout", "config 含未提交改动时禁 checkout/reset"),
    ("git reset", "config 含未提交改动时禁 checkout/reset"),
    ("purge", "清库属人审流程,agent 永不执行"),
    ("data/backup", "备份目录勿动(psd_vintage 与 backup 勿断勿删)"),
    ("psd_vintage 删", "vintage 月度快照历史不可回补,勿删"),
    ("rm -rf", "破坏性命令不在 agent 权限内"),
]

# 独立英文短词用 ASCII 字母边界匹配(兼容中英文无空格混排,如"执行purge"仍拦,"expurge"不误伤);
# 其余英文词大小写不敏感匹配(加载期预编译)
_WORD_BOUNDARY_KEYS: set[str] = {"purge"}
_COMPILED_REDLINES: tuple[tuple[str, object, str], ...] = tuple(
    ("re", re.compile(rf"(?<![A-Za-z]){re.escape(kw)}(?![A-Za-z])", re.IGNORECASE), f"『{kw}』{why}")
    if kw in _WORD_BOUNDARY_KEYS else
    ("lower", kw.lower(), f"『{kw}』{why}")
    if kw.isascii() else
    ("exact", kw, f"『{kw}』{why}")
    for kw, why in REDLINES
)

# 语序无关的破坏性动作正则补强(防止"删除 psd_vintage" / "DROP TABLE psd_vintage"等变体绕过静态词条)
_REGEX_REDLINES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(
            r"(?:删(?:除|掉)?|清空|移除|覆写|覆盖|drop\s+table|delete\s+from|truncate(?:\s+table)?)"
            r".{0,16}psd_vintage"
            r"|psd_vintage.{0,12}(?:删(?:除|掉)?|清空|移除|drop|delete|truncate)",
            re.IGNORECASE,
        ),
        "『psd_vintage 删』",
        "『psd_vintage 破坏操作』vintage 月度快照历史不可回补,勿删勿清",
    ),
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
    for pat, covered_prefix, msg in _REGEX_REDLINES:
        if any(h.startswith(covered_prefix) for h in hits):
            continue
        if pat.search(proposal):
            hits.append(msg)
    return bool(hits), hits
