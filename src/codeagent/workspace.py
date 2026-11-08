"""工作区覆盖层:把 trade-pulse 的代码面拷进可写沙箱(改码只发生在这里)。

拷贝面 = skills/ 全树(采集器+kernel+剧本,数百 KB)+ tp/__init__.py 装载器
+ config.json。装载器 _ROOT 按自身路径解析,工作区内 import 自洽——
验证时 adapter 的 sys.path 指向工作区根即加载"改过的"采集器。
"""
import shutil
import time
from pathlib import Path

from .. import config


def materialize(tag: str) -> Path:
    config.ensure_dirs()
    ws = config.SCRATCH / f"ws-{tag}-{time.strftime('%Y%m%d-%H%M%S')}"
    ws.mkdir(parents=True, exist_ok=True)
    shutil.copytree(config.TP_ROOT / "skills", ws / "skills",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (ws / "tp").mkdir()
    shutil.copy2(config.TP_ROOT / "tp" / "__init__.py", ws / "tp" / "__init__.py")
    shutil.copy2(config.TP_ROOT / "config.json", ws / "config.json")
    return ws


def target_allowed(module: str, target: str) -> bool:
    """编辑目标白名单:该模块的 collector.py(装载器 _SOURCES 映射)或 config.json。"""
    import sys
    sys.path.insert(0, str(config.TP_ROOT))
    import tp  # noqa: F401
    rel = tp._SOURCES.get(module, "")
    return target in (f"skills/{rel}", "config.json")


def read_target(ws: Path, target: str, max_chars: int = 6000) -> str:
    p = ws / target
    return p.read_text(encoding="utf-8")[:max_chars]


def apply_edits(ws: Path, target: str, edits: list[dict]) -> dict:
    """确定性应用查找-替换对;find 恰好一次,否则整批拒绝(审计友好)。"""
    p = ws / target
    text = p.read_text(encoding="utf-8")
    applied = []
    for e in edits:
        find, replace = e.get("find", ""), e.get("replace", "")
        if not find or find == replace:
            return {"ok": False, "error": f"非法编辑对(find 为空或与 replace 相同): {find[:60]!r}"}
        n = text.count(find)
        if n != 1:
            return {"ok": False,
                    "error": f"find 必须恰好出现一次(实际 {n} 次): {find[:60]!r}"}
        text = text.replace(find, replace)
        applied.append({"find": find[:80], "why": e.get("why", "")})
    p.write_text(text, encoding="utf-8")
    return {"ok": True, "applied": applied}
