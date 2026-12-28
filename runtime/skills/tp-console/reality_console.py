#!/usr/bin/env python3
"""贸易现实控制台生成器：编排各章节模块，输出 index.html、charts/*.svg、data/*.csv 与 summary.json。"""
import datetime as _dtm
from datetime import date as _date, timedelta as _td
import json
import os
from pathlib import Path
import sys

_CONSOLE_DIR = Path(__file__).resolve().parent
_RUNTIME_ROOT = _CONSOLE_DIR.parent.parent
for _p in (str(_RUNTIME_ROOT), str(_CONSOLE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import changelog as _changelog  # noqa: E402
import console_ui as ui  # noqa: E402
from sections import eastasia as _eastasia  # noqa: E402
from sections.energy import render_energy as _render_energy  # noqa: E402
from sections.grain import _render_china_grain, _render_psd  # noqa: E402
from sections.maritime import (  # noqa: E402
    _render_anomalies,
    _render_chokepoints_and_freight,
    _render_ports,
    _render_tradenow,
)
from sections.signals import _render_freshness_clock, _render_news_and_bonds  # noqa: E402
from summary import build_summary, write_summary  # noqa: E402
from tp import db  # noqa: E402

ROOT = db.REPO_ROOT / "reality_console"
CHARTS = ROOT / "charts"
DATA = ROOT / "data"


def _sync_output_dirs() -> None:
    """将顶层 ROOT/CHARTS/DATA 同步给公共 UI 模块（兼容单测 monkeypatch）。"""
    ui.ROOT = ROOT
    ui.CHARTS = CHARTS
    ui.DATA = DATA


def _load_run_usage(usage_path: Path | None = None) -> dict | None:
    """只读加载当次 Action 全进程 Token 汇总（复用 changelog 归一化口径）。"""
    candidates: list[Path] = []
    if usage_path is not None:
        candidates.append(Path(usage_path))
    else:
        env_p = (os.environ.get("TPA_RUN_USAGE_FILE") or "").strip()
        if env_p:
            candidates.append(Path(env_p))
        candidates.append(db.REPO_ROOT.parent / "scratch" / "reports" / "run-usage.json")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        norm = _changelog._normalize_token_usage(raw)
        if norm is not None:
            norm["run_date"] = str(raw.get("run_date") or "").strip()
            return norm
    return None


def _load_daily_brief(brief_path: Path | None = None, *, today: _date | None = None) -> dict | None:
    """只读加载当次 Action 生成的 AI 跨源盘面速读（含白名单锚点校验与过期防护）。"""
    candidates: list[Path] = []
    explicit = brief_path is not None
    if explicit:
        candidates.append(Path(brief_path))
    else:
        env_p = (os.environ.get("TPA_DAILY_BRIEF_FILE") or "").strip()
        if env_p:
            candidates.append(Path(env_p))
        candidates.append(db.REPO_ROOT.parent / "scratch" / "reports" / "daily-brief.json")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        norm = _changelog._normalize_daily_brief(raw)
        if norm is None:
            continue
        if not explicit and today is not None and norm.get("run_date"):
            try:
                if abs((today - _date.fromisoformat(norm["run_date"])).days) > 1:
                    continue
            except ValueError:
                pass
        return norm
    return None


def build(conn, cfg, *, run_usage: dict | None = None, daily_brief: dict | None = None):
    _sync_output_dirs()
    today = _date.today()
    eff_usage = run_usage if run_usage is not None else _load_run_usage()
    eff_brief = (
        _changelog._normalize_daily_brief(daily_brief)
        if daily_brief is not None
        else _load_daily_brief(today=today)
    )
    tn_max = conn.execute("SELECT MAX(date) FROM wto_monthly WHERE series_id LIKE 'TN_%'").fetchone()[0]
    tn_min = conn.execute("SELECT MIN(date) FROM wto_monthly WHERE series_id LIKE 'TN_%'").fetchone()[0] or "2019-01"
    cp_max, cp_min = conn.execute("SELECT MAX(date), MIN(date) FROM chokepoints_daily").fetchone()
    pt_max, pt_min = conn.execute("SELECT MAX(date), MIN(date) FROM ports_daily").fetchone()
    cp_edge, pt_edge = cp_max or today.isoformat(), pt_max or today.isoformat()
    cp_min, pt_min = cp_min or ui._IMF_START, pt_min or ui._IMF_START
    zoom6 = (today - _td(days=183)).isoformat()
    zoom6m = ui._month_floor(today, 6).strftime("%Y-%m")

    ROOT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(exist_ok=True)
    DATA.mkdir(exist_ok=True)
    c = conn.cursor()
    anomalies = []

    html = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<meta name='color-scheme' content='light'>"
        "<meta http-equiv='Content-Security-Policy' "
        "content=\"default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline';\">"
        "<title>贸易现实控制台</title><style>"
        + ui.CONSOLE_CSS + _changelog.CHANGELOG_CSS + _eastasia.EASTASIA_CSS + "</style></head><body>"
        "<h1>贸易现实控制台</h1>",
        f"<p>生成时间(UTC):{_dtm.datetime.now(_dtm.timezone.utc):%Y-%m-%d %H:%M}</p>",
        "<nav class='topnav' aria-label='章节目录'>"
        "<a href='#s1'>一、海峡与运价</a><a href='#s2'>二、中国港口</a>"
        "<a href='#s3'>三、国别物量</a><a href='#anomaly'>四、异常聚焦</a>"
        "<a href='#s5'>五、对华粮食</a><a href='#s6'>六、全球供需</a>"
        "<a href='#s7'>七、事件与乌债</a>"
        "<a href='#eastasia'>八、东亚晴雨表</a>"
        "<a class='tn-sub' href='#ea-kr'>八.1 韩</a>"
        "<a class='tn-sub' href='#ea-tw'>八.2 台</a>"
        "<a class='tn-sub' href='#ea-vn'>八.3 越</a>"
        "<a href='#energy'>九、能源库存</a>"
        "<a href='#s10'>十、发布状态</a></nav>",
    ]
    idx_after_overview = len(html)

    html.extend(ui._export_csvs(c))
    html.extend(_render_chokepoints_and_freight(c, cfg, cp_min, cp_edge, zoom6, anomalies))
    html.extend(_render_ports(conn, c, cfg, today, pt_min, pt_edge, zoom6))
    html.extend(_render_tradenow(c, cfg, tn_min, tn_max, zoom6m, anomalies))
    anom_html, tn_anoms, cp_anoms = _render_anomalies(cp_min, cp_edge, tn_min, tn_max, anomalies)
    html.extend(anom_html)
    grain_html, esr_hi, fg_hi = _render_china_grain(c, zoom6)
    html.extend(grain_html)
    psd_html, snap_dates, cir_all = _render_psd(c, cfg, today)
    html.extend(psd_html)
    html.extend(_render_news_and_bonds(conn, c, cfg, today))

    eastasia_ok = True
    twse_meta: dict = {}
    if hasattr(_eastasia, "LAST_TWSE_META"):
        _eastasia.LAST_TWSE_META = None
    try:
        html.append(_eastasia.render_section(conn, cfg, CHARTS))
        if isinstance(getattr(_eastasia, "LAST_TWSE_META", None), dict):
            twse_meta = dict(_eastasia.LAST_TWSE_META)
    except Exception as e:  # noqa: BLE001 §八 为独立大板块：半份数据/上游改版不得拖垮其余八节
        eastasia_ok = False
        print(f"[reality-console][WARN] §八 东亚板块渲染异常,已降级为提示: {type(e).__name__}: {e}")
        html.append(
            "<h2 id='eastasia'>八、东亚外贸晴雨表（韩国·台湾·越南）</h2>"
            f"<p class='warnline'>⚠️ 东亚板块本次渲染失败({type(e).__name__}),"
            "其余节区不受影响;按 tp-collect 排查后重新生成。</p>")

    energy_meta: dict = {}
    try:
        energy_html, energy_meta = _render_energy(conn, cfg, CHARTS)
        html.extend(energy_html)
    except Exception as e:  # noqa: BLE001 §九 为独立大板块：半份数据/上游改版不得拖垮其余九节
        for pat in ("eia_*.svg", "jodi_*.svg", "curve_*.svg"):  # 失败即清全节图表，杜绝孤儿 SVG
            for stale in CHARTS.glob(pat):
                stale.unlink(missing_ok=True)
        print(f"[reality-console][WARN] §九 能源板块渲染异常,已降级为提示: {type(e).__name__}: {e}")
        html.append(
            "<h2 id='energy'>九、全球能源供需与库存时钟</h2>"
            f"<p class='warnline'>⚠️ 能源板块本次渲染失败({type(e).__name__}),"
            "其余节区不受影响;按 tp-collect 排查后重新生成。</p>")

    html.extend(_render_freshness_clock(c, today, cp_max, pt_max, tn_max, fg_hi, esr_hi, snap_dates, cir_all, cfg=cfg))

    html.append("</body></html>")
    today_extremes = sorted({
        a["title"] for a in tn_anoms + cp_anoms if isinstance(a, dict) and a.get("title")
    })
    html.insert(
        idx_after_overview,
        f"<p class='warnline'>⚠️ <b>异常聚焦:</b>国家贸易量极端 {len(tn_anoms)} 项"
        f" ｜ 海峡极端 {len(cp_anoms)} 项 ——<a href='#anomaly'>直达「四、异常聚焦」</a></p>")
    html.insert(
        idx_after_overview + 1,
        _changelog.record_and_render(
            conn, cfg, today_extremes=today_extremes, today=today,
            run_usage=eff_usage, daily_brief=eff_brief,
        ),
    )

    (ROOT / "index.html").write_text("\n".join(html), encoding="utf-8")
    write_summary(
        ROOT,
        build_summary(
            as_of={
                "chokepoints": cp_max,
                "ports": pt_max,
                "tradenow": tn_max,
                "fgis": fg_hi,
                "esr": esr_hi,
                "psd_latest_snapshot": snap_dates[-1] if snap_dates else None,
                **({"twse": twse_meta["target_ym"]} if twse_meta.get("target_ym") else {}),
            },
            tn_anoms=tn_anoms,
            cp_anoms=cp_anoms,
            eastasia_ok=eastasia_ok,
            token_usage=eff_usage,
            daily_brief=eff_brief,
            twse_revenue=twse_meta or None,
            energy=energy_meta or None,
        ),
    )
    n_svg = len(list(CHARTS.glob("*.svg")))
    print(f"[reality-console] index.html + summary.json + {n_svg} 张图 + {len(list(DATA.glob('*.csv')))} 个 CSV → {ROOT}")


if __name__ == "__main__":
    with open(db.REPO_ROOT / "config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    conn = db.connect()
    try:
        build(conn, cfg)
    finally:
        conn.close()
