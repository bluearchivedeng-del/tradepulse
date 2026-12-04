"""tp-extract HTML/原文 → 紧凑 Markdown 缩减器（纯标准库）。

职责（所有公告文本源共享，新源只需在 PRESETS 添加一份 ReduceSpec）：
  1. 剔除脚本、样式、导航、页眉页脚与表单噪声；
  2. 将 HTML 表格（含 colspan/rowspan 合并表头）还原为 GFM 管道表，保住二维列对齐；
  3. 按声明式起止锚点裁剪出核心数据章节，并控制最大字符预算；
  4. 同样兼容历史库内已去标签的纯文本（如既有 korea_flash.content），裁除页脚/JS 残渣。
"""
from dataclasses import dataclass
import hashlib
import html as html_mod
from html.parser import HTMLParser
import re

_SKIP_TAGS = frozenset({
    "head", "script", "style", "noscript", "svg", "nav", "header", "footer",
    "select", "button", "iframe", "template",
})
_BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "main", "blockquote", "pre",
    "ul", "ol", "dl", "dt", "dd", "hr",
})
_HEADING_TAGS = {"h1": "##", "h2": "##", "h3": "###", "h4": "####"}
_MAX_SPAN = 20
_HAS_HTML_TAG = re.compile(
    r"<(?:!doctype|html|head|body|div|p|table|tr|td|th|br|span|a|h[1-6]|ul|li|script)\b", re.I)


def _clean_inline(text):
    return re.sub(r"[\xa0\s]+", " ", text or "").strip()


def _parse_span(attrs, key):
    for k, v in attrs:
        if k.lower() == key and v:
            try:
                return max(1, min(int(v.strip()), _MAX_SPAN))
            except ValueError:
                return 1
    return 1


def _render_md_table(rows):
    """二维单元格矩阵 → GFM Markdown 管道表（单列布局表退化为普通段落）。"""
    cleaned = [[_clean_inline(c).replace("|", r"\|") for c in r] for r in rows]
    cleaned = [r for r in cleaned if any(c for c in r)]
    if not cleaned:
        return ""
    ncols = max(len(r) for r in cleaned)
    if ncols <= 1:
        return "\n".join(r[0] for r in cleaned if r and r[0])
    padded = [r + [""] * (ncols - len(r)) for r in cleaned]
    lines = ["| " + " | ".join(padded[0]) + " |"]
    if len(padded) >= 2:
        lines.append("| " + " | ".join(["---"] * ncols) + " |")
        for row in padded[1:]:
            lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _render_layout_table(rows):
    """含嵌套表格的外层布局表（如政府站公告详情容器）：展平为块级流，保留内层 GFM 表格。"""
    blocks = []
    for row in rows:
        non_empty = [c.strip() for c in row if c and c.strip()]
        if not non_empty:
            continue
        if any("\n" in c or c.startswith("| ") for c in non_empty):
            blocks.extend(non_empty)
        else:
            blocks.append(" | ".join(non_empty))
    return "\n\n".join(blocks)


def _clean_cell_block(parts):
    """单元格文本按行归一：保留内层表格与段落换行，避免 <span> 拆字。"""
    raw = "".join(parts).replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for ln in raw.split("\n"):
        s = _clean_inline(ln)
        if s:
            lines.append(s)
        elif lines and lines[-1] != "":
            lines.append("")
    return "\n".join(lines).strip()


class _TableState:
    __slots__ = ("rows", "cur_row", "cur_cell", "colspan", "rowspan", "pending",
                 "has_nested_table")

    def __init__(self):
        self.rows = []
        self.cur_row = None
        self.cur_cell = None
        self.colspan = 1
        self.rowspan = 1
        self.pending = {}
        self.has_nested_table = False

    def _fill_pending(self):
        while len(self.cur_row) in self.pending:
            col = len(self.cur_row)
            rem, txt = self.pending[col]
            self.cur_row.append(txt)
            if rem <= 1:
                del self.pending[col]
            else:
                self.pending[col] = (rem - 1, txt)

    def start_row(self):
        if self.cur_row is not None:
            self.end_row()
        self.cur_row = []

    def start_cell(self, colspan, rowspan):
        if self.cur_row is None:
            self.cur_row = []
        self._fill_pending()
        self.cur_cell = []
        self.colspan = colspan
        self.rowspan = rowspan

    def add_text(self, data):
        if self.cur_cell is not None:
            self.cur_cell.append(data)

    def end_cell(self):
        if self.cur_cell is None or self.cur_row is None:
            return
        txt = _clean_cell_block(self.cur_cell)
        start_col = len(self.cur_row)
        for i in range(self.colspan):
            val = txt if i == 0 else ""
            self.cur_row.append(val)
            if self.rowspan > 1:
                self.pending[start_col + i] = (self.rowspan - 1, val)
        self.cur_cell = None
        self.colspan = 1
        self.rowspan = 1

    def end_row(self):
        if self.cur_row is None:
            return
        if self.cur_cell is not None:
            self.end_cell()
        self._fill_pending()
        if any(c for c in self.cur_row):
            self.rows.append(self.cur_row)
        self.cur_row = None


class _HTMLToMarkdown(HTMLParser):
    def __init__(self, *, collect_tables=False):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.tables = []
        self._collect_tables = collect_tables
        self._skip_stack = []
        self._table_stack = []

    def _emit(self, text):
        if self._table_stack:
            self._table_stack[-1].add_text(text)
        else:
            self.out.append(text)

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        # HTML5 中 <body> 隐式闭合未显式关闭的 <head>
        if t == "body" and "head" in self._skip_stack:
            while self._skip_stack:
                if self._skip_stack.pop() == "head":
                    break
        if t in _SKIP_TAGS:
            self._skip_stack.append(t)
            return
        if self._skip_stack:
            return
        if t == "table":
            self._table_stack.append(_TableState())
            return
        if self._table_stack:
            st = self._table_stack[-1]
            if t == "tr":
                st.start_row()
            elif t in ("td", "th"):
                st.start_cell(_parse_span(attrs, "colspan"),
                              _parse_span(attrs, "rowspan"))
            elif t in ("br", "p", "div", "li"):
                st.add_text("\n")
            return
        if t in _HEADING_TAGS:
            self.out.append(f"\n\n{_HEADING_TAGS[t]} ")
        elif t == "li":
            self.out.append("\n- ")
        elif t == "br":
            self.out.append("\n")
        elif t in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._skip_stack:
            if t in self._skip_stack:
                while self._skip_stack:
                    if self._skip_stack.pop() == t:
                        break
            return
        if t == "table" and self._table_stack:
            st = self._table_stack.pop()
            st.end_row()
            if self._collect_tables and st.rows and not st.has_nested_table:
                self.tables.append([[_clean_inline(c) for c in r] for r in st.rows])
            rendered = (_render_layout_table(st.rows)
                        if st.has_nested_table else _render_md_table(st.rows))
            if rendered:
                if self._table_stack:
                    for anc in self._table_stack:
                        anc.has_nested_table = True
                    self._table_stack[-1].add_text(f"\n\n{rendered}\n\n")
                else:
                    self.out.append(f"\n\n{rendered}\n\n")
            return
        if self._table_stack:
            st = self._table_stack[-1]
            if t in ("td", "th"):
                st.end_cell()
            elif t == "tr":
                st.end_row()
            elif t in ("p", "div", "li"):
                st.add_text("\n")
            return
        if t in _HEADING_TAGS or t in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_data(self, data):
        if self._skip_stack or not data:
            return
        self._emit(data)


def extract_html_tables(html_text):
    """HTML → 所有非空二维表格矩阵列表 [[row, ...], ...]（处理 colspan/rowspan）。"""
    if not html_text:
        return []
    parser = _HTMLToMarkdown(collect_tables=True)
    parser.feed(html_text)
    parser.close()
    return parser.tables


def html_to_md(raw):
    """HTML 或纯文本 → 清洗后的紧凑 Markdown（自动解码实体、保留表格）。"""
    if not raw:
        return ""
    if _HAS_HTML_TAG.search(raw):
        parser = _HTMLToMarkdown()
        parser.feed(raw)
        parser.close()
        text = "".join(parser.out)
    else:
        text = html_mod.unescape(raw)
    lines = []
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = re.sub(r"[\xa0\t ]+", " ", raw_line).strip()
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            lines.append("")
    return "\n".join(lines).strip()


@dataclass(frozen=True)
class ReduceSpec:
    """声明式公告正文缩减规约（新源接入只需新增一份配置）。"""
    start_patterns: tuple = ()
    stop_patterns: tuple = ()
    drop_line_patterns: tuple = ()
    lookback_chars: int = 160
    min_keep_chars: int = 80
    max_chars: int = 10000


def _earliest_match(patterns, text, pos=0):
    best = None
    for pat in patterns:
        m = re.search(pat, text[pos:], re.I)
        if m:
            idx = pos + m.start()
            if best is None or idx < best:
                best = idx
    return best


def reduce_announcement(raw, spec=None):
    """HTML/原始正文 + ReduceSpec → 缩减后的紧凑 Markdown。"""
    md = html_to_md(raw)
    if not md:
        return ""
    spec = spec or ReduceSpec()

    if spec.drop_line_patterns:
        compiled = [re.compile(p, re.I) for p in spec.drop_line_patterns]
        kept = [ln for ln in md.split("\n")
                if not any(rx.search(ln) for rx in compiled)]
        md = "\n".join(kept).strip()

    if spec.start_patterns:
        s_idx = _earliest_match(spec.start_patterns, md, 0)
        # 若首处命中紧邻停止锚点（典型如网页目录 TOC / 面包屑），向后寻找正文真实起点
        if s_idx is not None and spec.stop_patterns:
            while True:
                near_stop = _earliest_match(spec.stop_patterns, md, s_idx + 1)
                if near_stop is None or (near_stop - s_idx) >= spec.min_keep_chars:
                    break
                nxt = _earliest_match(spec.start_patterns, md, near_stop + 1)
                if nxt is None:
                    break
                s_idx = nxt
        if s_idx is not None and s_idx > spec.lookback_chars:
            line_start = md.rfind("\n", 0, s_idx) + 1
            if s_idx - line_start <= spec.lookback_chars:
                cut = line_start
            else:
                cut = s_idx - spec.lookback_chars
                nl = md.rfind("\n", cut, s_idx)
                if nl >= 0:
                    cut = nl + 1
            md = md[cut:].lstrip()

    if spec.stop_patterns and len(md) > spec.min_keep_chars:
        e_idx = _earliest_match(spec.stop_patterns, md, spec.min_keep_chars)
        if e_idx is not None:
            md = md[:e_idx].rstrip()

    if spec.max_chars and len(md) > spec.max_chars:
        nl = md.rfind("\n", 0, spec.max_chars)
        md = md[:nl if nl > spec.max_chars // 2 else spec.max_chars].rstrip()

    return md


def content_hash(text):
    """稳定短摘要（16 位 hex），用于判定缩减后公告内容是否变更。"""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


# ==================== 现役公告源缩减规约（单一事实源） ====================
PRESETS = {
    "korea_flash": ReduceSpec(
        start_patterns=(
            r"수출입\s*(?:현황|동향|실적)",
            r"요\s*약",
            r"총\s*괄",
        ),
        stop_patterns=(
            r"첨부파일",
            r"바로보기",
            r"//\s*만족도\s*조사",
            r"\$\(\s*function",
            r"공공누리",
            r"이전글\s|다음글\s",
        ),
        lookback_chars=240,
        min_keep_chars=120,
        max_chars=6000,
    ),
    "motie": ReduceSpec(
        start_patterns=(
            r"【\s*품목\s*】",
            r"20\s*대\s*주요\s*품목별\s*수출",
            r"증감률\s*\(\s*%\s*\)",
        ),
        stop_patterns=(
            r"\(\s*IT\s*\)",
            r"【\s*지역\s*】",
            r"【\s*수입\s*】",
            r"첨부파일",
            r"담당\s*부서",
            r"보도자료\s*문의",
            r"만족도\s*조사",
            r"이전글\s|다음글\s",
        ),
        lookback_chars=40,
        min_keep_chars=120,
        max_chars=2600,
    ),
    "vnfast": ReduceSpec(
        start_patterns=(
            r"xuất[,\s]+nhập\s*khẩu\s*hàng\s*hóa",
            r"kim\s*ngạch\s*xuất\s*khẩu\s*hàng\s*hóa",
        ),
        stop_patterns=(
            r"xuất[,\s]+nhập\s*khẩu\s*dịch\s*vụ",
            r"chỉ\s*số\s*giá\s*tiêu\s*dùng",
            r"chỉ\s*số\s*giá\s*xuất",
            r"vận\s*tải\s*hành\s*khách",
            r"khách\s*quốc\s*tế\s*đến\s*việt\s*nam",
            r"tổng\s*mức\s*bán\s*lẻ",
            r"thu[,\s]+chi\s*ngân\s*sách",
        ),
        lookback_chars=180,
        min_keep_chars=100,
        max_chars=6000,
    ),
}
