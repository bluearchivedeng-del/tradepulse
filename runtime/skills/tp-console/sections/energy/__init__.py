"""§九：全球能源供需与库存时钟（极简纯物理 STEO 版，零金融价格噪音）。

包结构：
  - eia.py       EIA STEO 全球/分国别产需历史与预测、全球结构博弈折线图与跨月修订考古
  - __init__.py  对外入口 `render_energy(conn, cfg, charts_dir=None)`、顶部纯物理诊断条与 4 项全球 KPI 速览条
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


def _render_regime_banner(meta, today):
    """顶部 1 行纯规则物理供需诊断条（0 Token、零价格噪音，以 STEO 全球平衡与 OPEC 安全垫为主轴）。"""
    steo_bal = meta.get("steo_global_balance_mmbd") or {}
    y_lbl = f"{today.year} 年"
    ny_lbl = f"{today.year + 1} 年"
    cur_bal = steo_bal.get(y_lbl)
    if cur_bal is None:
        cur_bal = next((v for v in steo_bal.values() if v is not None), None)
    nxt_bal = steo_bal.get(ny_lbl)
    rev_map = meta.get("steo_rev_balance_mmbd") or {}
    cur_rev = rev_map.get(y_lbl)
    spare = meta.get("steo_opec_spare_mmbd")

    if cur_bal is None:
        return "", ""

    steo_tight = cur_bal < -0.25
    steo_loose = cur_bal > 0.35

    if steo_tight and spare is not None and spare < 2.0:
        bcls = "s5-banner--alert"
        verdict = "🔥 结构性紧缺 · OPEC 几无余能（高确定性物理多头格局）"
    elif steo_tight:
        bcls = "s5-banner--surge"
        cap_note = "（OPEC 余能偏厚，留意增产压顶）" if (spare is not None and spare > 3.5) else ""
        verdict = f"🔥 STEO 中期结构性去库{cap_note}"
    elif steo_loose:
        bcls = "s5-banner--ok"
        verdict = "🧊 STEO 全球供过于求（中期累库周期）"
    else:
        bcls = "s5-banner--ok"
        rev_bit = (" · 本期修订收紧" if (cur_rev is not None and cur_rev < -0.05)
                   else " · 本期修订转松" if (cur_rev is not None and cur_rev > 0.05) else "")
        verdict = f"⚖️ 全球供需紧平衡震荡{rev_bit}"

    pills = []
    if cur_bal < -0.25 and nxt_bal is not None and nxt_bal > 0.5:
        pills.append(f"<span class='s5-pill s5-pill--ok'>次年转过剩 {nxt_bal:+.2f}</span>")
    elif cur_bal >= -0.25 and nxt_bal is not None and nxt_bal < -0.5:
        pills.append(f"<span class='s5-pill s5-pill--struct'>次年转紧缺 {nxt_bal:+.2f}</span>")
    if cur_rev is not None and abs(cur_rev) >= 0.05:
        if cur_rev < 0:
            pills.append(f"<span class='s5-pill s5-pill--struct'>STEO修订收紧 {cur_rev:+.2f}</span>")
        else:
            pills.append(f"<span class='s5-pill s5-pill--cancel'>STEO过剩扩大 {cur_rev:+.2f}</span>")
    if spare is not None:
        if spare < 2.0:
            pills.append(f"<span class='s5-pill s5-pill--struct'>OPEC余能极薄 {spare:.1f}</span>")
        elif spare > 3.5:
            pills.append(f"<span class='s5-pill s5-pill--ok'>OPEC余能厚 {spare:.1f}</span>")

    pills_html = f"<div style='display:flex;flex-wrap:wrap;gap:6px'>{''.join(pills)}</div>" if pills else ""
    html = (f"<div class='s5-banner {bcls}'>"
            f"<span class='s5-verdict'>{_esc(verdict)}</span>{pills_html}</div>")
    return html, verdict


def _render_kpi_row(meta, today):
    """§九 顶部纯物理全球宏观 KPI 速览条（STEO 当年/次年平衡、OPEC 余能与 OECD 库存）。"""
    cards = []
    y_lbl = f"{today.year} 年"
    ny_lbl = f"{today.year + 1} 年"
    steo_bal = meta.get("steo_global_balance_mmbd") or {}
    rev_map = meta.get("steo_rev_balance_mmbd") or {}

    # 1. STEO 当年全球隐含供需差
    cur_bal = steo_bal.get(y_lbl)
    if cur_bal is None:
        for k, v in steo_bal.items():
            if v is not None:
                y_lbl, cur_bal = k, v
                break
    if cur_bal is not None:
        tone = "en-kpi--bull" if cur_bal < -0.2 else ("en-kpi--bear" if cur_bal > 0.3 else "")
        cur_rev = rev_map.get(y_lbl)
        sub = (f"跨月修订 {cur_rev:+.2f} · 负=去库" if cur_rev is not None
               else ("去库偏紧" if cur_bal < 0 else "累库偏松"))
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>STEO {_esc(y_lbl)}供需差</div>"
                     f"<div class='en-kpi-v'>{cur_bal:+.2f} 百万桶/日</div>"
                     f"<div class='en-kpi-s'>{_esc(sub)}</div></div>")

    # 2. STEO 次年全球隐含供需差（前瞻周期切换）
    nxt_bal = steo_bal.get(ny_lbl) if ny_lbl != y_lbl else None
    if nxt_bal is not None:
        tone = "en-kpi--bull" if nxt_bal < -0.2 else ("en-kpi--bear" if nxt_bal > 0.3 else "")
        nxt_rev = rev_map.get(ny_lbl)
        sub = (f"跨月修订 {nxt_rev:+.2f} · 次年预测" if nxt_rev is not None
               else ("次年预测 · 去库偏紧" if nxt_bal < 0 else "次年预测 · 累库偏松"))
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>STEO {_esc(ny_lbl)}供需差</div>"
                     f"<div class='en-kpi-v'>{nxt_bal:+.2f} 百万桶/日</div>"
                     f"<div class='en-kpi-s'>{_esc(sub)}</div></div>")

    # 3. OPEC 剩余产能安全垫
    spare = meta.get("steo_opec_spare_mmbd")
    if spare is not None:
        tone = "en-kpi--alert" if spare < 2.0 else ("en-kpi--cool" if spare > 3.5 else "")
        sub = "极薄·高弹性" if spare < 2.0 else ("厚安全垫·压顶" if spare > 3.5 else "中性缓冲")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>OPEC 剩余产能</div>"
                     f"<div class='en-kpi-v'>{spare:.2f} 百万桶/日</div>"
                     f"<div class='en-kpi-s'>{sub}</div></div>")

    # 4. OECD 商业库存（期末预测，附历史分位、可用天数与次年变化）
    oecd = meta.get("steo_oecd_stocks_mmb")
    nxt_oecd = meta.get("steo_oecd_next_mmb")
    oecd_days = meta.get("steo_oecd_days")
    oecd_pct = meta.get("steo_oecd_pct")
    if oecd is not None:
        tone = ("en-kpi--alert" if (oecd_pct is not None and oecd_pct <= 15) else
                "en-kpi--warn" if (oecd_pct is not None and oecd_pct <= 35) else
                "en-kpi--cool" if (oecd_pct is not None and oecd_pct >= 80) else "")
        bits = []
        if oecd_days is not None:
            bits.append(f"约 {oecd_days:.1f} 天")
        if oecd_pct is not None:
            bits.append(f"历史分位 {oecd_pct:.0f}%")
        if nxt_oecd is not None:
            bits.append(f"→ {today.year + 1} 年 {nxt_oecd:,.0f} ({nxt_oecd - oecd:+,.0f})")
        elif not bits:
            bits.append(f"{today.year} 期末预测 · 全球可贸易池")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>OECD 商业库存</div>"
                     f"<div class='en-kpi-v'>{oecd:,.0f} 百万桶</div>"
                     f"<div class='en-kpi-s'>{_esc(' · '.join(bits))}</div></div>")

    if not cards:
        return ""
    return "<div class='en-kpi-row'>" + "".join(cards) + "</div>"


def render_energy(conn, cfg, charts_dir=None):
    """§九 入口：返回 (html_fragments, meta)。纯物理 STEO 全球/分国别供需、按月全史至预测折线图与修订考古。"""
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

    H = [
        f"<h2 id='energy'>{_esc(TITLE)}</h2>",
        f"<p class='note'><b>纯物理供需范式（原油版 WASDE · 零盘面价格噪音）</b>：聚焦 EIA STEO 全球/分国别产需历史与预测（{win_st}）及跨月修订考古；"
        f"海运油轮通行与港口挂靠直见 <a href='#s1'>§一</a>、<a href='#s2'>§二</a>。</p>",
    ]
    idx_after_head = len(H)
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

    # 顶部插入：1 行纯规则物理诊断条 + 4 项全球 KPI 速览条
    banner_html, verdict = _render_regime_banner(meta, today)
    if verdict:
        meta["regime_verdict"] = verdict
    kpi_html = _render_kpi_row(meta, today)
    top_blocks = [b for b in (banner_html, kpi_html) if b]
    if top_blocks:
        H[idx_after_head:idx_after_head] = top_blocks

    return H, meta
