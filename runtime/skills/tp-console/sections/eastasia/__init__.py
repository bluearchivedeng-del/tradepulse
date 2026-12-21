"""§八 东亚外贸晴雨表章节包（韩国·台湾·越南）。

对外暴露 EASTASIA_CSS 与 render_section(conn, cfg, charts_dir)，由 reality_console.py 调用；
内部拆为 common（公共渲染内核/边界转义）、korea（八.1）、twvn（八.2·八.3）、
twrevenue（八.2 末尾的台股月营收侧写折叠补充块）。
"""
import re
from pathlib import Path

from tp import db, krzh

from . import twrevenue
from .common import _EscapedConn
from .korea import render_korea
from .twvn import render_tw_vn

EASTASIA_CSS = """
.ea-nav{display:flex;flex-wrap:wrap;gap:6px 12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 12px;margin:10px 0 18px;font-size:.86em}
.ea-nav a{color:#2563eb;text-decoration:none;white-space:nowrap}
.ea-nav a:hover{text-decoration:underline}
.RED{color:#dc2626;font-weight:bold}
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
""" + twrevenue.TWREV_CSS


LAST_TWSE_META = None


def render_section(conn, cfg, charts_dir=None):
    global LAST_TWSE_META
    LAST_TWSE_META = None
    charts_root = Path(charts_dir) if charts_dir is not None else (
        db.REPO_ROOT / "reality_console" / "charts")
    charts_root.mkdir(parents=True, exist_ok=True)
    # 台股月营收侧写须用原始连接（备注哈希按原文计算），且自带全字段转义；
    # 渲染失败降级为提示行，不拖垮 §八 其余板块（与东亚板块整体隔离策略一致）。
    tw_meta = None
    try:
        tw_extra, tw_meta = twrevenue.render_fold_with_meta(conn, cfg)
    except Exception as e:  # noqa: BLE001
        print(f"[console][WARN] 台股月营收侧写渲染异常,已降级为提示: {type(e).__name__}: {e}")
        tw_extra = ["<p class='warnline'>⚠️ 台股月营收侧写本次渲染失败"
                    f"({type(e).__name__}),其余板块不受影响。</p>"]
    LAST_TWSE_META = dict(tw_meta) if isinstance(tw_meta, dict) else None
    conn = _EscapedConn(conn)
    H = []
    A = H.append

    A("<h2 id='eastasia'>八、东亚外贸晴雨表（韩国·台湾·越南）</h2>")
    A("<p class='note'>以伙伴侧官方快源观察中国外贸（韩国关税厅旬报/KCS、台湾 MOF、越南 NSO）。"
      "指标渲染时现算不落库，只陈述事实与分位。</p>")
    tw_rev_link = (
        "<a href='#ea-tw-rev' style='color:#4f46e5;font-weight:700'>↳ 台股月营收侧写</a>"
        if tw_meta is not None else ""
    )
    A("<nav class='ea-nav'>"
      "<b>东亚快源：</b>"
      "<a href='#ea-kr'>八.1 韩国</a>"
      "<a href='#ea-tw'>八.2 台湾</a>"
      + tw_rev_link
      + "<a href='#ea-vn'>八.3 越南</a>"
      "</nav>")

    H.extend(render_korea(conn, charts_root))
    H.extend(render_tw_vn(conn, charts_root, tw_extra=tw_extra))

    body = "".join(H)
    if krzh.HANGUL.search(body):
        body = re.sub(
            r"[^<>{}\"'=\n]*[\uac00-\ud7a3][^<>{}\"'=\n]*",
            lambda m: krzh.translate(m.group(0)), body)
        if krzh.HANGUL.search(body):
            print("[console][WARN] 东亚板块韩文兜底后仍有残字,请补 tp-console/krzh_dict.json 词典")
    return body
