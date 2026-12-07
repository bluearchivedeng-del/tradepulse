"""东亚外贸控制台静态中译词典（韩/越品名与 HS 映射）。

词典数据已抽离至同目录 krzh_dict.json，本模块仅负责加载与对外提供翻译函数。
"""
import json
from pathlib import Path
import re

HANGUL = re.compile(r"[\uac00-\ud7a3]")

_DATA = json.loads((Path(__file__).resolve().parent / "krzh_dict.json").read_text(encoding="utf-8"))
CAT_CN: dict[str, str] = _DATA["CAT_CN"]
HS_CN: dict[str, str] = _DATA["HS_CN"]
X_SI2HS: dict[str, list[str]] = _DATA["X_SI2HS"]
M_SI2HS: dict[str, list[str]] = _DATA["M_SI2HS"]
VN_GOODS_CN: dict[str, str] = _DATA["VN_GOODS_CN"]

_CAT_KEYS = sorted(CAT_CN, key=len, reverse=True)


def translate(text: str) -> str:
    """按最长键优先将韩文品名/国别词替换为中文。"""
    if not text or not HANGUL.search(text):
        return text
    if text in CAT_CN:
        return CAT_CN[text]
    out = text
    for k in _CAT_KEYS:
        if k in out:
            out = out.replace(k, CAT_CN[k])
    return out


def item_cn(name: str) -> str:
    """优先精确命中词典，未命中时回退子串翻译。"""
    if not name:
        return ""
    return CAT_CN.get(name) or HS_CN.get(name) or translate(name)
