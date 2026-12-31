"""§九 中国海关月报（供需与量价透视）独立章节包。

对外暴露 CHINA_CSS 与 render_section(conn, cfg, charts_dir=None) -> (html_str, china_meta | None)，
由 reality_console.py 以隔离 try/except 调用；数据缺表/空库优雅降级，渲染前清理陈旧 cn_*.svg 防孤儿图。
"""
from pathlib import Path

from tp import db

from .data import build_research_meta, load_china_snapshot
from .render import CHINA_CSS, render_china_html

__all__ = ["CHINA_CSS", "render_section"]


def _clean_stale_charts(charts_root: Path) -> None:
    """清理过期的 cnc_*.svg（专用前缀，绝不碰 §二 中国港口 cn_*.svg）。"""
    if not charts_root.is_dir():
        return
    for p in charts_root.glob("cnc_*.svg"):
        p.unlink(missing_ok=True)


def render_section(conn, cfg, charts_dir=None) -> tuple[str, dict | None]:
    """渲染独立章节 #china 并产出零 HTML 结构化摘要（供 summary.json / Agent Research 消费）。"""
    charts_root = Path(charts_dir) if charts_dir is not None else (
        db.REPO_ROOT / "reality_console" / "charts"
    )
    charts_root.mkdir(parents=True, exist_ok=True)
    _clean_stale_charts(charts_root)
    snap = load_china_snapshot(conn)
    html_str = render_china_html(snap, charts_root)
    meta = build_research_meta(snap)
    return html_str, meta
