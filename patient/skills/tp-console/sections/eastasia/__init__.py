"""§九 东亚外贸晴雨表章节包（韩国·台湾·越南）。

对外暴露 EASTASIA_CSS 与 render_section(conn, cfg, charts_dir)，由 reality_console.py 调用；
内部拆为 common（公共渲染内核/边界转义）、korea（九.1）、twvn（九.2·九.3）。
"""
import re
from pathlib import Path

from tp import db, krzh

from .common import _EscapedConn
from .korea import render_korea
from .twvn import render_tw_vn

EASTASIA_CSS = """
.ea-nav{display:flex;flex-wrap:wrap;gap:6px 12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 12px;margin:10px 0 18px;font-size:.86em}
.ea-nav a{color:#2563eb;text-decoration:none;white-space:nowrap}
.ea-nav a:hover{text-decoration:underline}
.RED{color:#dc2626;font-weight:bold}
.dim{color:#94a3b8}
.mtx{border-collapse:collapse;font-variant-numeric:tabular-nums}
.mtx th,.mtx td{padding:5px 8px;text-align:right;white-space:nowrap}
.mtx th:first-child,.mtx td:first-child{text-align:left}
.mtx th:last-child,.mtx td:last-child{text-align:left}
.mtx tr.tot-row td{background:#f8fafc;border-bottom:1.5px solid #94a3b8;font-weight:600}
.mtx tr.rest-row td{border-top:1px solid #cbd5e1;color:#64748b}
.mtx th.cur,.mtx td.cur{border-left:1px solid #cbd5e1;border-right:1px solid #cbd5e1}
.mtx td.cur{font-weight:600}
.mtx td.dim{color:#94a3b8}
.cat-cell{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.tag-new{font-size:11px;color:#0369a1;background:#f0f9ff;border:1px solid #bae6fd;border-radius:3px;padding:0 4px;font-weight:500}
.tag-top{font-size:11px;color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;border-radius:3px;padding:0 4px;font-weight:500}
.flow-gate{margin:18px 0 6px;padding-top:6px;border-top:2px solid #f59e0b;color:#92400e;font-size:1em;font-weight:600;display:flex;align-items:center;gap:10px}
.flow-gate::after{content:"";flex:1;border-top:1px solid #fde68a}
.flow-gate-x{border-top-color:#2563eb;color:#1e3a8a}
.flow-gate-x::after{border-top-color:#93c5fd}
.tag-topn{font-size:11px;color:#15803d;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:3px;padding:0 4px;font-weight:500}
.tag-cnt{font-size:11px;color:#94a3b8}
.tag-fade{font-size:11px;color:#64748b}
.mtx tr.fade-sep td{text-align:left;font-size:11px;color:#64748b;background:#f8fafc;border-top:1px dashed #cbd5e1;padding:3px 8px}
.mtx tr.fade-row td{color:#64748b}
.neg{color:#15803d}
.lay{color:#fff;font-size:.72em;padding:2px 8px;border-radius:10px;font-weight:bold;margin-left:6px;white-space:nowrap;vertical-align:middle}
.l-phy{background:#16a34a}
"""


def render_section(conn, cfg, charts_dir=None):
    charts_root = Path(charts_dir) if charts_dir is not None else (
        db.REPO_ROOT / "reality_console" / "charts")
    charts_root.mkdir(parents=True, exist_ok=True)
    conn = _EscapedConn(conn)
    H = []
    A = H.append

    A("<h2 id='eastasia'>九、东亚外贸晴雨表（韩国·台湾·越南）</h2>")
    A("<p class='note'>以伙伴侧官方快源观察中国外贸（韩国关税厅旬报/MOTIE/KCS、台湾 MOF、越南 NSO）。"
      "指标渲染时现算不落库，只陈述事实与分位。</p>")
    A("<nav class='ea-nav'>"
      "<b>东亚快源：</b>"
      "<a href='#ea-kr'>九.1 韩国</a>"
      "<a href='#ea-tw'>九.2 台湾</a>"
      "<a href='#ea-vn'>九.3 越南</a>"
      "</nav>")

    H.extend(render_korea(conn, charts_root))
    H.extend(render_tw_vn(conn, charts_root))

    body = "".join(H)
    if krzh.HANGUL.search(body):
        body = re.sub(
            r"[^<>{}\"'=\n]*[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]"
            r"[^<>{}\"'=\n]*",
            lambda m: krzh.translate(m.group(0)), body)
        if krzh.HANGUL.search(body):
            print("[console][WARN] 东亚板块韩文兜底后仍有残字,请补 tp-console/krzh.py 词典")
    return body
