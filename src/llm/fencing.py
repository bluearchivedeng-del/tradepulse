"""外部不可信文本的清洗与围栏隔离工具（纯标准库，供各 LLM 入口共用）。

设计原则：
  1. 静态标签边界：每个业务角色定义独立的 ``Fence``，其 ``label`` 为源码常量而非运行期拼接，
     使外部文本无法预测或伪造围栏边界。
  2. 线性复杂度：全部正则采用占有量词与有界重复，在恶意未闭合标签或超长空白输入下保持
     O(n) 线性耗时，可在截断之前安全执行。
  3. 纵深消毒：兼容归一（默认保留统计脚注上标/圆圈数字/分数，防 457¹→4571 数值串改）、
     剥除零宽/双向/标签隐形字符、清洗 C0/C1 控制符、不动点剥离闭合/伪造围栏标签及模型
     特殊控制令牌、并中和空行后及段首伪造的对话轮次标记。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
import json
import re
from typing import Any
import unicodedata

# 零宽、双向控制、格式符、变体选择符与 Unicode 标签字符（常见隐藏指令载体）。
_INVISIBLE_RANGES = (
    (0x00AD, 0x00AD),    # soft hyphen
    (0x061C, 0x061C),    # Arabic letter mark
    (0x180E, 0x180E),    # Mongolian vowel separator
    (0x200B, 0x200F),    # zero-width space/joiners, LRM/RLM
    (0x2028, 0x2029),    # line/paragraph separators
    (0x202A, 0x202E),    # bidi embedding/overrides
    (0x2060, 0x2064),    # word joiner, invisible operators
    (0x2066, 0x2069),    # bidi isolates
    (0x206A, 0x206F),    # deprecated format controls
    (0xFE00, 0xFE0F),    # variation selectors
    (0xFEFF, 0xFEFF),    # BOM / zero-width no-break space
    (0xFFF9, 0xFFFB),    # interlinear annotation controls
    (0xE0000, 0xE007F),  # Unicode tag characters (invisible ASCII)
    (0xE0100, 0xE01EF),  # variation selectors supplement
)
_INVISIBLE = re.compile(
    "[" + "".join(f"{chr(lo)}-{chr(hi)}" for lo, hi in _INVISIBLE_RANGES) + "]"
)

# 除 \t \n \r 外的 C0/C1 控制字符。
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

# 统计公告中常见的上标/下标/圆圈/括号序号与分数字符：NFKC 会把 457¹ 拼成 4571，
# 且它们均不含 ASCII 字母或标签元字符（< > / : |），默认在 NFKC 阶段原样保留。
_NUMERIC_COMPAT_SPLIT = re.compile(
    r"(["
    r"\u00b2\u00b3\u00b9"            # ² ³ ¹
    r"\u00bc-\u00be"                 # ¼ ½ ¾
    r"\u2070\u2074-\u2079"           # ⁰ ⁴-⁹
    r"\u2080-\u2089"                 # ₀-₉
    r"\u2150-\u215f"                 # ⅐-⅟
    r"\u2460-\u249b\u24ea"           # ①-⑳ ⑴-⒇ ⒈-⒛ ⓪
    r"]++)"
)

# 伪造对话轮次边界：空行后紧跟完整角色词与冒号（不误伤单换行小标题、句中词或单字母项）。
_TURN_INDICATOR = re.compile(
    r"((?:\r\n|\r|\n)[ \t]*+(?:\r\n|\r|\n)[ \t]*+)(human|assistant|system|user)[ \t]*+:",
    re.IGNORECASE,
)

# 位于正文开头的伪造轮次标记：围栏开标签自带换行会与之凑成伪边界，在包装时中和。
_LEADING_TURN_INDICATOR = re.compile(
    r"^(\s*+)(human|assistant|system|user)[ \t]*+:",
    re.IGNORECASE,
)

# 对话/工具调用类特权标签（可选命名空间）与 <|...|> 控制令牌。
# 仅匹配合法标签形态（裸标签、闭合标签或 name=val 属性），不误伤 "<system requirements>"；
# parameter / result 仅在带命名空间前缀时拦截；占有量词与有界重复确保恶意未闭合输入线性耗时。
_TAG_ATTRS = (
    r"(?:[ \t]++[\w:.-]{1,40}[ \t]*+=[ \t]*+"
    r"(?:\"[^\"]{0,200}\"|'[^']{0,200}'|[^\s\"'>]{1,200})){0,8}"
)
_SPECIAL_TOKEN = re.compile(
    r"<[ \t]*+(?:/[ \t]*+)?(?:"
    r"(?:[a-z][\w.-]{0,30}:)?(?:transcript|conversation|function_calls|function_results"
    r"|invoke|tool_use|tool_result|system|human|user|assistant)"
    r"|[a-z][\w.-]{0,30}:(?:parameter|result)"
    r")\b" + _TAG_ATTRS + r"[ \t]*+/?>"
    r"|<\|[^|<>\r\n]{1,64}\|>",
    re.IGNORECASE,
)

_WHITESPACE_RUN = re.compile(r"\s+")
_VALID_LABEL = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")

# 默认围栏最大字符预算。
MAX_FENCED_CHARS = 12_000
_MAX_FIXPOINT_PASSES = 32

MarkerRepl = str | Callable[[re.Match[str]], str]


def is_valid_label(label: str) -> bool:
    """校验标签名是否为合法静态 XML 标识符。"""
    return isinstance(label, str) and bool(_VALID_LABEL.match(label))


def _normalize_unicode(text: str, *, preserve_numeric_compat: bool) -> str:
    if not preserve_numeric_compat or not _NUMERIC_COMPAT_SPLIT.search(text):
        return unicodedata.normalize("NFKC", text)
    return "".join(
        seg if (idx & 1) else unicodedata.normalize("NFKC", seg)
        for idx, seg in enumerate(_NUMERIC_COMPAT_SPLIT.split(text))
        if seg
    )


def normalize_text(text: str, *, preserve_numeric_compat: bool = True) -> str:
    """字符级消毒：兼容归一、剥除零宽/双向/标签隐形字符、控制符转空格。"""
    if not text:
        return ""
    out = _normalize_unicode(text, preserve_numeric_compat=preserve_numeric_compat)
    out = _INVISIBLE.sub("", out)
    out = _CONTROL.sub(" ", out)
    return out


@cache
def _marker_pattern(label: str) -> re.Pattern[str]:
    """匹配同名围栏标签（含开/闭标签、空白变体、属性及未闭合前缀，严格线性耗时）。"""
    return re.compile(
        rf"<\s*+(?:/\s*+)?{re.escape(label)}(?![A-Za-z0-9_])(?:[^<>]*+>)?",
        re.IGNORECASE,
    )


@dataclass(frozen=True)
class Fence:
    """包裹第三方不可信内容的围栏（静态标签 + 系统提示说明）。"""

    label: str
    notice: str = ""
    preserve_numeric_compat: bool = True

    def __post_init__(self) -> None:
        if not is_valid_label(self.label):
            raise ValueError(f"非法 Fence 标签名: {self.label!r}")

    @property
    def open(self) -> str:
        return f"<{self.label}>"

    @property
    def close(self) -> str:
        return f"</{self.label}>"

    def sanitize_text(
        self,
        text: str,
        max_chars: int | None = None,
        *,
        marker_repl: MarkerRepl = "[removed]",
    ) -> str:
        """清洗单段文本；传入 ``max_chars`` 时返回值总长（含截断后缀）不超过上限。"""
        out = "" if text is None else str(text)
        if not out:
            return ""
        out = normalize_text(out, preserve_numeric_compat=self.preserve_numeric_compat)
        # 不动点剥离：防止嵌套构造（如 </label</label>>）在内层剥除后重新拼接成标签。
        marker = _marker_pattern(self.label)
        for _ in range(_MAX_FIXPOINT_PASSES):
            stripped = _SPECIAL_TOKEN.sub("[removed]", marker.sub(marker_repl, out))
            if stripped == out:
                break
            out = stripped
        out = _TURN_INDICATOR.sub(r"\1\2 -", out)
        if max_chars is not None and len(out) > max_chars:
            suffix = " ...[truncated]"
            if max_chars > len(suffix):
                out = out[: max_chars - len(suffix)] + suffix
            else:
                out = out[:max_chars]
        return out

    def sanitize_value(
        self,
        value: Any,
        max_chars: int | None = None,
        *,
        marker_repl: MarkerRepl = "[removed]",
    ) -> Any:
        """递归清洗嵌套数据结构中的全部字符串叶子及字典键（含 tuple）。"""
        if isinstance(value, str):
            return self.sanitize_text(value, max_chars, marker_repl=marker_repl)
        if isinstance(value, dict):
            return {
                self.sanitize_text(str(k), 200, marker_repl=marker_repl): self.sanitize_value(
                    v, max_chars, marker_repl=marker_repl
                )
                for k, v in value.items()
            }
        if isinstance(value, (list, tuple)):
            # json.dumps 原生序列化 tuple，须与 list 一同递归清洗。
            return [
                self.sanitize_value(v, max_chars, marker_repl=marker_repl)
                for v in value
            ]
        return value

    def fence_payload(
        self,
        payload: Any,
        max_chars: int | None = MAX_FENCED_CHARS,
        *,
        json_indent: int | None = None,
        marker_repl: MarkerRepl = "[removed]",
    ) -> str:
        """清洗任意载荷并装入 ``<label>...</label>`` 围栏。

        字符串叶子原地清洗；非 JSON 原生对象在 ``default`` 字符串化时同样经过清洗，
        防止自定义 ``__str__`` 偷渡围栏标签。
        """
        sanitized = self.sanitize_value(payload, marker_repl=marker_repl)
        if isinstance(sanitized, str):
            body = sanitized
        else:
            body = json.dumps(
                sanitized,
                ensure_ascii=False,
                indent=json_indent,
                default=lambda v: self.sanitize_text(str(v), marker_repl=marker_repl),
            )
        if max_chars is not None and len(body) > max_chars:
            body = body[:max_chars] + " ...[truncated]"
        body = _LEADING_TURN_INDICATOR.sub(r"\1\2 -", body)
        return f"{self.open}\n{body}\n{self.close}"


def sanitize_label(text: Any, max_chars: int) -> str:
    """面向展示的单行文本清洗：剥除隐形/控制符、折叠空白并截断加省略号；无可见内容返回空串。"""
    if max_chars <= 0:
        return ""
    line = _INVISIBLE.sub("", str(text or ""))
    line = _CONTROL.sub(" ", line)
    line = _WHITESPACE_RUN.sub(" ", line).strip()
    if len(line) > max_chars:
        if max_chars == 1:
            return "…"
        line = line[: max_chars - 1].rstrip() + "…"
    return line


def truncate_display(text: str, max_chars: int) -> str:
    """面向展示的文本截断：优先在词边界截断并附加省略号。"""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars == 1:
        return "…"
    cut = text[: max_chars - 1]
    if " " in cut:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,;:-—–") + "…"
