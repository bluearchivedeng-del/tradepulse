"""纯标准库解析与年月工具（ODS 表格、数值清洗、HTML 去标签、年月运算）。"""
import calendar
import html as html_mod
import io
import math
import re
import xml.etree.ElementTree as ET
import zipfile

_NS_T = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
_NS_X = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_NS_O = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_TAG_TABLE = f"{{{_NS_T}}}table"
_TAG_ROW = f"{{{_NS_T}}}table-row"
_TAG_CELL = f"{{{_NS_T}}}table-cell"
_TAG_COVERED = f"{{{_NS_T}}}covered-table-cell"
_ATTR_NAME = f"{{{_NS_T}}}name"
_ATTR_REP = f"{{{_NS_T}}}number-columns-repeated"
_ATTR_VAL = f"{{{_NS_O}}}value"
_TAG_P = f"{{{_NS_X}}}p"


_DEFAULT_MAX_ODS_XML_BYTES = 32 * 1024 * 1024


def ods_tables(zbytes, max_repeat=200, max_xml_bytes=_DEFAULT_MAX_ODS_XML_BYTES):
    """ODS 字节 → [(sheet_name, rows), ...]。

    同时兼容 table-cell 与 covered-table-cell，段落间补空格避免标签粘连，
    并对 number-columns-repeated 及 content.xml 解压体积设上限，防空列膨胀与 zip 炸弹。
    """
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        try:
            info = zf.getinfo("content.xml")
        except KeyError:
            raise ValueError("非 ODS(无 content.xml)") from None
        if info.file_size > max_xml_bytes:
            raise ValueError(f"ODS content.xml 解压体积超限({info.file_size} > {max_xml_bytes})")
        with zf.open(info, "r") as fp:
            raw_xml = fp.read(max_xml_bytes + 1)
        if len(raw_xml) > max_xml_bytes:
            raise ValueError(f"ODS content.xml 实际解压体积超限(>{max_xml_bytes})")
        root = ET.fromstring(raw_xml)
    sheets = []
    for tbl in root.iter(_TAG_TABLE):
        name = tbl.get(_ATTR_NAME, "")
        rows = []
        for row in tbl.iter(_TAG_ROW):
            vals = []
            for cell in row:
                if cell.tag not in (_TAG_CELL, _TAG_COVERED):
                    continue
                v = cell.get(_ATTR_VAL)
                if v is None:
                    ps = ["".join(p.itertext()) for p in cell.findall(_TAG_P)]
                    v = " ".join(ps) if ps else " ".join(cell.itertext())
                rep = min(int(cell.get(_ATTR_REP, "1")), max_repeat)
                vals.extend([v.strip()] * rep)
            rows.append(vals)
        sheets.append((name, rows))
    return sheets


def ods_rows(zbytes, max_repeat=200, max_xml_bytes=_DEFAULT_MAX_ODS_XML_BYTES):
    """ODS 字节 → 全部工作表扁平行列表。"""
    return [
        row
        for _, rows in ods_tables(zbytes, max_repeat=max_repeat, max_xml_bytes=max_xml_bytes)
        for row in rows
    ]


def parse_num(v):
    """解析有限数值（兼容千分位逗号、星号标注与空白，拒绝 NaN/Inf），不可解析返回 None。"""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        return f if math.isfinite(f) else None
    if isinstance(v, str):
        s = v.replace(",", "").replace("*", "").strip()
        try:
            f = float(s)
        except ValueError:
            return None
        return f if math.isfinite(f) else None
    return None


def strip_scripts(html_text):
    """仅移除 <script>/<style>/<noscript> 块，保留完整 HTML 正文结构供 tp-extract 缩减与审计。"""
    if not html_text:
        return ""
    return re.sub(
        r"<(script|style|noscript)\b[^>]*>.*?</\1\s*>",
        "",
        html_text,
        flags=re.I | re.S,
    )


def strip_html(text, *, unescape=True):
    """去除 HTML 标签并折叠空白。"""
    t = re.sub(r"<[^>]+>", " ", text or "")
    if unescape:
        t = html_mod.unescape(t)
    else:
        t = t.replace("&nbsp;", " ").replace("&middot;", "·")
    return re.sub(r"[\xa0\s]+", " ", t).strip()


def shift_ym(ym, delta):
    """YYYY-MM 平移 delta 个月。"""
    y, m = int(ym[:4]), int(ym[5:7]) + delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def month_range(start, end):
    """返回 [start, end] 闭区间 YYYY-MM 列表。"""
    out, cur = [], start
    while cur <= end:
        out.append(cur)
        cur = shift_ym(cur, 1)
    return out


def month_end(y, m):
    """返回 YYYY-MM-DD 格式的当月最后一日。"""
    return f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"
