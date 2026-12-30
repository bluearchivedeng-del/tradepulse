"""§九：全球能源供需与库存时钟（纯物理图表直出 · 零盘面价格噪音）。

包结构：
  - eia.py       EIA STEO 按月全史至预测折线图、跨月修订考古与结构化摘要导出
  - __init__.py  对外入口 `render_energy(conn, cfg, charts_dir=None)` 与供研究 Agent 消费的 `regime_verdict` 规则判定
"""
from datetime import date as _date
from pathlib import Path

from console_ui import _esc
from tp import charts

from .eia import (  # noqa: F401 复导核心纯物理函数，供单测与外部直接 import sections.energy
    _avg_over,
    _diff,
    _flow_cls,
    _fmt_rev,
    _iso_date,
    _iso_month,
    _load_steo,
    _quarter_months,
    _render_revision_movers_note,
    _render_steo,
    _render_steo_charts,
    _shift_ym,
    _signed_price,
    _snapshot_dates,
    _steo_forecast_shade,
    _steo_history_years,
    _steo_month_window,
    _steo_periods,
)

TITLE = "九、全球能源供需与库存时钟"


def _cleanup_charts(charts_root):
    """清理历史遗留的能源图表（每次重绘前清空 eia_*.svg / curve_*.svg，杜绝孤儿 SVG）。"""
    for pat in ("eia_*.svg", "curve_*.svg"):
        for stale in Path(charts_root).glob(pat):
            stale.unlink(missing_ok=True)


def _compute_regime_verdict(meta, today):
    """纯规则物理供需判定文本（仅写入 summary.json 供研究 Agent 消费，控制台不再渲染冗余诊断横幅）。"""
    steo_bal = meta.get("steo_global_balance_mmbd") or {}
    y_lbl = f"{today.year} 年"
    cur_bal = steo_bal.get(y_lbl)
    if cur_bal is None:
        cur_bal = next((v for v in steo_bal.values() if v is not None), None)
    rev_map = meta.get("steo_rev_balance_mmbd") or {}
    cur_rev = rev_map.get(y_lbl)
    spare = meta.get("steo_opec_spare_mmbd")

    if cur_bal is None:
        return ""

    steo_tight = cur_bal < -0.25
    steo_loose = cur_bal > 0.35

    if steo_tight and spare is not None and spare < 2.0:
        return "🔥 结构性紧缺 · OPEC 几无余能（高确定性物理多头格局）"
    if steo_tight:
        cap_note = "（OPEC 余能偏厚，留意增产压顶）" if (spare is not None and spare > 3.5) else ""
        return f"🔥 STEO 中期结构性去库{cap_note}"
    if steo_loose:
        return "🧊 STEO 全球供过于求（中期累库周期）"
    rev_bit = (" · 本期修订收紧" if (cur_rev is not None and cur_rev < -0.05)
               else " · 本期修订转松" if (cur_rev is not None and cur_rev > 0.05) else "")
    return f"⚖️ 全球供需紧平衡震荡{rev_bit}"


def render_energy(conn, cfg, charts_dir=None):
    """§九 入口：返回 (html_fragments, meta)。图表直出（不重复图中可见结论），完整结构化数据落盘 summary.json。"""
    c = conn.cursor()
    charts_root = Path(charts_dir) if charts_dir is not None else charts.CHARTS_DIR
    _cleanup_charts(charts_root)

    steo = _load_steo(c)
    snaps = _snapshot_dates(c)

    if not steo:
        return [f"<h2 id='energy'>{_esc(TITLE)}</h2>",
                "<p class='note'>⏳ EIA STEO 尚未采集：配置 EIA_API_KEY 后由 eia 采集器回填"
                "（docker compose run --rm --no-deps skill-runner python3 main.py run eia --backfill）。</p>"], {}

    today = _date.today()
    steo_all = [p for s in steo.values() for p in s]
    win_st = (_esc(min(steo_all)) + " 至 " + _esc(max(steo_all))) if steo_all else "—"
    has_cross_month = bool(snaps and any(s[:7] != snaps[-1][:7] for s in snaps[:-1]))
    rev_hint = "" if has_cross_month else " · 跨月修订待下月快照"

    H = [
        f"<h2 id='energy'>{_esc(TITLE)}</h2>",
        f"<p class='note'>数据来源：EIA STEO（{win_st}{rev_hint}）· 油轮见 <a href='#s1'>§一</a>、<a href='#s2'>§二</a>。</p>",
    ]
    meta = {}

    try:
        steo_html, smeta = _render_steo(c, steo, snaps, today, charts_dir=charts_root)
    except Exception as e:  # noqa: BLE001
        _cleanup_charts(charts_root)
        print(f"[reality-console][WARN] §九 STEO 平衡渲染异常,已降级为提示: {type(e).__name__}: {e}")
        steo_html = f"<p class='warnline'>⚠️ STEO 平衡本次渲染失败({type(e).__name__}),其余节不受影响。</p>"
        smeta = {}
    if steo_html:
        H.append(steo_html)
    meta.update(smeta)

    verdict = _compute_regime_verdict(meta, today)
    if verdict:
        meta["regime_verdict"] = verdict

    return H, meta
