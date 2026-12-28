"""§九：全球能源供需与库存时钟（纯物理 STEO 主角版，零金融价格噪音）。

包结构（每子模块职责清晰、单文件易读）：
  - eia.py         EIA STEO 全球/分国别产需预测与跨月修订考古（主角）+ 美国周报纯物理流向
  - global_oil.py  高频纯物理流向整合（美国周报 + §一/§二海运油轮船数 + §八东亚炼化实体贸易与台塑化月营收）
  - __init__.py    对外入口 `render_energy(conn, cfg, charts_dir=None)`、顶部纯物理诊断条与 KPI 速览条
"""
from datetime import date as _date
from pathlib import Path

from console_ui import _esc
from tp import charts

from .eia import (  # noqa: F401 复导核心纯物理函数，供单测与外部直接 import sections.energy
    _avg_over,
    _collect_us_weekly_rows,
    _delta,
    _diff,
    _flow_cls,
    _fmt_rev,
    _freq_tag,
    _iso_date,
    _iso_month,
    _iso_week_near,
    _lit,
    _load_steo,
    _load_weekly,
    _mean4,
    _nearest,
    _net_imports_series,
    _num,
    _quarter_months,
    _render_steo,
    _shift_ym,
    _signed,
    _signed_cls,
    _signed_price,
    _snapshot_dates,
    _status_text,
    _steo_periods,
    _yoy4,
    days_of_supply,
    flow_lag_days,
    same_week_history,
    seasonal_pct,
)
from .global_oil import (  # noqa: F401
    _collect_maritime_physical_rows,
    _collect_tw_mof_rows,
    _collect_twse_rows,
    _render_physical_flows,
)

TITLE = "九、全球能源供需与库存时钟"


def _cleanup_charts(charts_root):
    """清理历史遗留的能源图表（本节现为纯物理零图版，升级旧控制台目录时杜绝孤儿 SVG）。"""
    for pat in ("eia_*.svg", "curve_*.svg"):
        for stale in Path(charts_root).glob(pat):
            stale.unlink(missing_ok=True)


def _render_regime_banner(meta, today):
    """顶部 1 行纯规则物理供需诊断条（0 Token、零价格噪音，以 STEO 全球平衡与 OPEC 安全垫为主轴）。"""
    steo_bal = meta.get("steo_global_balance_mmbd") or {}
    y_lbl = f"{today.year} 年"
    cur_bal = steo_bal.get(y_lbl)
    if cur_bal is None:
        cur_bal = next((v for v in steo_bal.values() if v is not None), None)
    rev_map = meta.get("steo_rev_balance_mmbd") or {}
    cur_rev = rev_map.get(y_lbl)
    spare = meta.get("steo_opec_spare_mmbd")
    cpct = meta.get("crude_pct_5y")
    cd1 = meta.get("crude_d1_wan")
    nimp_d1 = meta.get("crude_net_imports_d1_mmbd")
    hmz_pct = meta.get("maritime_hormuz_pct")
    hmz_14d = meta.get("maritime_hormuz_tankers_14d")
    fpc_yoy = meta.get("twse_6505_yoy_pct")
    hurt_cnt = int(meta.get("twse_oil_hurt_cnt") or 0)
    pass_cnt = int(meta.get("twse_oil_cost_pass_cnt") or 0)

    if cur_bal is None and cpct is None:
        return "", ""

    steo_tight = cur_bal is not None and cur_bal < -0.25
    steo_loose = cur_bal is not None and cur_bal > 0.35
    us_short_tight = (cpct is not None and cpct <= 25.0) or (cd1 is not None and cd1 <= -250.0)

    if steo_tight and spare is not None and spare < 2.0:
        bcls = "s5-banner--alert"
        verdict = "🔥 结构性紧缺 · OPEC 几无余能（高确定性物理多头格局）"
    elif steo_tight:
        bcls = "s5-banner--surge"
        cap_note = "（OPEC 余能偏厚，留意增产压顶）" if (spare is not None and spare > 3.5) else ""
        verdict = f"🔥 STEO 中期结构性去库{cap_note}"
    elif steo_loose and us_short_tight:
        bcls = "s5-banner--alert"
        spare_note = " · OPEC 余能厚" if (spare is not None and spare > 3.5) else ""
        verdict = f"⚡ 短紧长松背离（美国短期去库 vs STEO 全球累库{spare_note}，防追高）"
    elif steo_loose:
        bcls = "s5-banner--ok"
        verdict = "🧊 STEO 全球供过于求（中期累库周期）"
    elif cur_bal is not None:
        bcls = "s5-banner--ok"
        rev_bit = (" · 本期修订收紧" if (cur_rev is not None and cur_rev < -0.05)
                   else " · 本期修订转松" if (cur_rev is not None and cur_rev > 0.05) else "")
        verdict = f"⚖️ 全球供需紧平衡震荡{rev_bit}"
    else:
        bcls = "s5-banner--ok"
        verdict = "📊 全球物理流向观测中（待 STEO 数据补齐）"

    pills = []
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
    if cd1 is not None and cd1 <= -300.0 and nimp_d1 is not None and nimp_d1 <= -0.5:
        pills.append("<span class='s5-pill s5-pill--warn'>⚠️ 疑似船期假去库</span>")
    if (hmz_pct is not None and hmz_pct <= 15.0) or (hmz_14d is not None and hmz_14d < 10.0):
        pills.append("<span class='s5-pill s5-pill--struct'>🚨 霍尔木兹油轮骤降</span>")
    if hurt_cnt >= 1:
        pills.append(f"<span class='s5-pill s5-pill--warn'>⚠️ 塑化成本承压({hurt_cnt}家)</span>")
    elif fpc_yoy is not None and fpc_yoy > 10.0 and pass_cnt >= 1:
        pills.append("<span class='s5-pill s5-pill--cancel'>东亚炼化顺价共振</span>")

    pills_html = f"<div style='display:flex;flex-wrap:wrap;gap:6px'>{''.join(pills)}</div>" if pills else ""
    html = (f"<div class='s5-banner {bcls}'>"
            f"<span class='s5-verdict'>{_esc(verdict)}</span>{pills_html}</div>")
    return html, verdict


def _render_kpi_row(meta, today):
    """§九 顶部 5 格纯物理宏观 KPI 速览条（以 STEO 全球预测为主角，零金融价格）。"""
    cards = []
    y_lbl = f"{today.year} 年"
    # 1. STEO 全球隐含供需差（绝对主角）
    steo_bal = meta.get("steo_global_balance_mmbd") or {}
    rev_map = meta.get("steo_rev_balance_mmbd") or {}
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
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>STEO {y_lbl}供需差</div>"
                     f"<div class='en-kpi-v'>{cur_bal:+.2f} 百万桶/日</div>"
                     f"<div class='en-kpi-s'>{_esc(sub)}</div></div>")
    # 2. OPEC 剩余产能安全垫
    spare = meta.get("steo_opec_spare_mmbd")
    if spare is not None:
        tone = "en-kpi--alert" if spare < 2.0 else ("en-kpi--cool" if spare > 3.5 else "")
        sub = "极薄·高弹性" if spare < 2.0 else ("厚安全垫·压顶" if spare > 3.5 else "中性缓冲")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>OPEC 剩余产能</div>"
                     f"<div class='en-kpi-v'>{spare:.2f} 百万桶/日</div>"
                     f"<div class='en-kpi-s'>{sub}</div></div>")
    # 3. OECD 商业库存（期末预测）
    oecd = meta.get("steo_oecd_stocks_mmb")
    if oecd is not None:
        cards.append(f"<div class='en-kpi'><div class='en-kpi-k'>OECD 商业库存</div>"
                     f"<div class='en-kpi-v'>{oecd:,.0f} 百万桶</div>"
                     f"<div class='en-kpi-s'>{today.year} 期末预测 · 全球可贸易池</div></div>")
    # 4. 美国商业原油可用天数（纯物理高频验证）
    days = meta.get("crude_ex_spr_days")
    cpct = meta.get("crude_pct_5y")
    if days is not None:
        tone = ("en-kpi--alert" if (cpct is not None and cpct <= 15) else
                "en-kpi--warn" if (cpct is not None and cpct <= 35) else
                "en-kpi--cool" if (cpct is not None and cpct >= 80) else "")
        cd4 = meta.get("crude_d4_wan")
        bits = []
        if cd4 is not None:
            bits.append(f"4周 {cd4:+.0f}万桶")
        if cpct is not None:
            bits.append(f"分位 {cpct:.0f}%")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>美国商业原油(剔SPR)</div>"
                     f"<div class='en-kpi-v'>{days:.1f} 天</div>"
                     f"<div class='en-kpi-s'>{_esc(' · '.join(bits) or 'EIA 周报实盘')}</div></div>")
    # 5. 东亚实盘 / 海运咽喉验证（优先 6505 台塑化月营收同比，否则回退台湾成品油出口或霍尔木兹油轮）
    fpc_yoy = meta.get("twse_6505_yoy_pct")
    tw_ref_yoy = meta.get("tw_refined_exp_yoy_pct")
    hmz = meta.get("maritime_hormuz_tankers_14d")
    if fpc_yoy is not None:
        tone = "en-kpi--bull" if fpc_yoy > 5 else ("en-kpi--bear" if fpc_yoy < -5 else "")
        ym = meta.get("twse_oil_ym") or ""
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>台塑化(6505)营收</div>"
                     f"<div class='en-kpi-v'>{fpc_yoy:+.1f}%</div>"
                     f"<div class='en-kpi-s'>{_esc(ym)} 同比 · §八炼化</div></div>")
    elif tw_ref_yoy is not None:
        tone = "en-kpi--bull" if tw_ref_yoy > 5 else ("en-kpi--bear" if tw_ref_yoy < -5 else "")
        ym = meta.get("tw_oil_as_of") or ""
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>台湾成品油出口</div>"
                     f"<div class='en-kpi-v'>{tw_ref_yoy:+.1f}%</div>"
                     f"<div class='en-kpi-s'>{_esc(ym)} 同比 · §八快源</div></div>")
    elif hmz is not None:
        cards.append(f"<div class='en-kpi'><div class='en-kpi-k'>霍尔木兹油轮</div>"
                     f"<div class='en-kpi-v'>{hmz:.1f} 艘/日</div>"
                     f"<div class='en-kpi-s'>14日均 · §一纯船数</div></div>")
    if not cards:
        return ""
    return "<div class='en-kpi-row'>" + "".join(cards) + "</div>"


def render_energy(conn, cfg, charts_dir=None):
    """§九 入口：返回 (html_fragments, meta)。纯物理 STEO 主角版，不产任何 SVG。"""
    c = conn.cursor()
    charts_root = Path(charts_dir) if charts_dir is not None else charts.CHARTS_DIR
    _cleanup_charts(charts_root)

    weekly = _load_weekly(c)
    steo = _load_steo(c)
    snaps = _snapshot_dates(c)

    if not weekly and not steo:
        return [f"<h2 id='energy'>{_esc(TITLE)}</h2>",
                "<p class='note'>⏳ EIA STEO 与原油周报尚未采集：配置 EIA_API_KEY 后由 eia 采集器回填"
                "（docker compose run --rm --no-deps skill-runner python3 main.py run eia --backfill）。</p>"], {}

    today = _date.today()
    wk_all = [d for s in weekly.values() for d, _v in s]
    steo_all = [p for s in steo.values() for p in s]
    win_wk = (_esc(min(wk_all)) + " 至 " + _esc(max(wk_all))) if wk_all else "—"
    win_st = (_esc(min(steo_all)) + " 至 " + _esc(max(steo_all))) if steo_all else "—"

    H = [
        f"<h2 id='energy'>{_esc(TITLE)}</h2>",
        f"<p class='note'><b>纯物理供需范式（零盘面价格噪音）</b>：EIA STEO 全球/分国别预测与修订（{win_st}）· "
        f"EIA 周报实盘流向（{win_wk}）· 站内纯物理联动（§一/§二油轮船数 · §八台湾成品油/LNG/台塑化月营收）。</p>",
    ]
    idx_after_head = len(H)
    meta = {}

    # ① 全球原油供需预测与跨月修订考古（EIA STEO，绝对主角，置顶）
    if steo:
        try:
            steo_html, smeta = _render_steo(c, steo, snaps, today)
        except Exception as e:  # noqa: BLE001
            print(f"[reality-console][WARN] §九① STEO 平衡渲染异常,已降级为提示: {type(e).__name__}: {e}")
            steo_html = f"<p class='warnline'>⚠️ ① STEO 平衡本次渲染失败({type(e).__name__}),其余节不受影响。</p>"
            smeta = {}
        if steo_html:
            H.append(steo_html)
        meta.update(smeta)
    else:
        H.append("<h3 id='en-steo'>① 全球原油供需预测与跨月修订考古（EIA STEO）</h3>"
                 "<p class='note'>⏸ STEO 预测尚未入库；运行 eia 采集器后自动点亮全球与分国别供需预测及修订考古。</p>")

    # ② 高频纯物理流向验证（美国 EIA 周报 + 海运油轮船数 + 东亚炼化实盘）
    try:
        flows_html, fmeta = _render_physical_flows(c, weekly)
    except Exception as e:  # noqa: BLE001
        print(f"[reality-console][WARN] §九② 高频物理流向渲染异常,已降级为提示: {type(e).__name__}: {e}")
        flows_html = f"<p class='warnline'>⚠️ ② 高频物理流向本次渲染失败({type(e).__name__}),其余节不受影响。</p>"
        fmeta = {}
    if flows_html:
        H.append(flows_html)
    meta.update(fmeta)

    # 顶部插入：1 行纯规则物理诊断条 + 5 格纯物理 KPI 速览条
    banner_html, verdict = _render_regime_banner(meta, today)
    if verdict:
        meta["regime_verdict"] = verdict
    kpi_html = _render_kpi_row(meta, today)
    top_blocks = [b for b in (banner_html, kpi_html) if b]
    if top_blocks:
        H[idx_after_head:idx_after_head] = top_blocks

    return H, meta
