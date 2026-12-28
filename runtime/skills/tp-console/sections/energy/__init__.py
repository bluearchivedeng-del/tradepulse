"""§九：全球能源供需与库存时钟章节包（全自动、零信息损失宏观原油投资决策面板）。

对外暴露 render_energy(conn, cfg, charts_dir) 以及全部物理口径/单测辅助函数，
100% 兼容 `from sections import energy` 与单测 monkeypatch(`energy._date`)。
紧凑三块布局（无冗余导航，主屏 5 张短表 + 2 张核心图 + 3 个块末折叠，100% 零信息损失）：
  - 顶部一屏：纯规则周期共振/背离诊断条（0 Token）+ 6 卡核心 KPI 仪表条（裂解价差优先上屏）
  - ① 美国原油现货库存与实体流向（eia.py：4 行库存时钟 + 原油 5 年季节带主图 + 馏分油图折叠 + 裂解/炼厂/净进口/SPR）
  - ② 期货期限结构与 STEO 全球中期平衡（global_oil.py 期货月差 + eia.py STEO 最硬 2 行 + 合并折叠块含曲线快照/OECD/产需/修订考古）
  - ③ 亚洲实盘、东亚炼化与跨境油运地缘（global_oil.py：10 行带日/周/月角标统一印证表 + 完整拆解折叠块）
"""
from datetime import date as _date
from pathlib import Path

from console_ui import _esc
from tp import charts

from .eia import (  # noqa: F401
    _CHARTS,
    _MIN_CHART_WEEKS,
    _STOCK_ROWS,
    _YEARS,
    _avg_over,
    _delta,
    _diff,
    _flow_cls,
    _fmt_rev,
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
    _render_flows,
    _render_matrix_and_charts,
    _render_steo,
    _render_stock_row,
    _shift_ym,
    _signed,
    _signed_cls,
    _signed_price,
    _snapshot_dates,
    _status_text,
    _steo_periods,
    _yoy4,
    crack_spread_321_series,
    days_of_supply,
    flow_lag_days,
    rolling_5y_pct,
    same_week_history,
    seasonal_pct,
)
from .global_oil import (  # noqa: F401
    _KL_BBL,
    _PAJ_ROWS,
    _TWSE_OIL_INDUSTRIES,
    _TWSE_SPOTLIGHT,
    _TW_ENERGY_IMPORTS,
    _TW_REFINED_EXPORTS,
    _collect_maritime_geo_rows,
    _collect_paj_rows,
    _collect_tw_mof_rows,
    _collect_twse_rows,
    _curve_points_by_offset,
    _curve_snapshot,
    _freq_tag,
    _load_curve,
    _load_paj,
    _render_asia_and_geo,
    _render_curve,
)

TITLE = "九、全球能源供需与库存时钟"
CHART_PATTERNS = ("eia_*.svg", "curve_*.svg")


def _cleanup_charts(charts_root):
    if charts_root.exists():
        for pat in CHART_PATTERNS:
            for p in charts_root.glob(pat):
                try:
                    p.unlink()
                except OSError:
                    pass


def _render_regime_banner(meta, today):
    """纯确定性规则（0 Token）生成顶部 1 行原油周期定性与共振/背离诊断条。"""
    pct = meta.get("crude_pct_5y")
    sp = meta.get("curve_brent_m1m6_usd")
    bal_map = meta.get("steo_global_balance_mmbd") or {}
    cur_bal = bal_map.get(f"{today.year} 年")
    opec_sp = meta.get("steo_opec_spare_mmbd")
    crack_pct = meta.get("crack_321_pct_5y")
    fpc_yoy = meta.get("twse_6505_yoy_pct")
    tight_n = int(meta.get("twse_oil_tight_cnt") or 0)
    pass_n = int(meta.get("twse_oil_cost_pass_cnt") or 0)
    hurt_n = int(meta.get("twse_oil_hurt_cnt") or 0)
    crude_d1 = meta.get("crude_d1_wan")
    net_imp_d1 = meta.get("crude_net_imports_d1_mmbd")
    hmz_pct = meta.get("maritime_hormuz_pct")
    hmz_14d = meta.get("maritime_hormuz_tankers_14d")
    bdti = meta.get("maritime_bdti")
    bdti_chg = meta.get("maritime_bdti_chg4w_pct")

    spot_tight = pct is not None and pct <= 35
    spot_loose = pct is not None and pct >= 75
    curve_back = sp is not None and sp > 0.5
    curve_cont = sp is not None and sp < -0.5
    steo_draw = cur_bal is not None and cur_bal < -0.1
    steo_build = cur_bal is not None and cur_bal > 0.1
    opec_thick = opec_sp is not None and opec_sp >= 3.5
    opec_thin = opec_sp is not None and opec_sp <= 2.0
    asia_pass = (fpc_yoy is not None and fpc_yoy > 10) and hurt_n == 0 and (tight_n + pass_n >= 1)
    asia_hurt = hurt_n >= 2 or (hurt_n >= 1 and hurt_n > tight_n + pass_n)
    fake_draw = (crude_d1 is not None and crude_d1 <= -300.0
                 and net_imp_d1 is not None and net_imp_d1 <= -0.5)
    choke_shock = (((hmz_pct is not None and hmz_pct <= 15) or (hmz_14d is not None and hmz_14d <= 20))
                   and ((bdti_chg is not None and bdti_chg >= 15) or (bdti is not None and bdti >= 2000)))

    # 至少有现货/期货/STEO 其中一项才渲染诊断条
    if pct is None and sp is None and cur_bal is None:
        return "", None

    if (spot_tight or curve_back) and steo_draw and not opec_thick:
        verdict = "🔥 多维共振紧平衡（近月/库存偏紧 + 中期预期去库）"
        tone = "s5-banner--alert"
    elif (spot_tight or curve_back) and steo_build:
        tail = " · OPEC 余能厚，警惕地缘/短期脉冲回落" if opec_thick else " · 警惕远期过剩压制"
        verdict = f"⚡ 短紧长松背离（近月/现货偏紧 vs 中期 STEO 累库{tail}）"
        tone = "s5-banner--surge"
    elif (spot_loose or curve_cont) and steo_build:
        verdict = "🧊 供需宽松累库（现货/月差与中期平衡共振偏弱）"
        tone = ""
    elif (spot_loose or curve_cont) and steo_draw:
        verdict = "🔄 短期偏松 · 中期趋紧（关注月差能否转升水）"
        tone = "s5-banner--surge"
    elif spot_tight or curve_back:
        verdict = "🟠 短期现货/月差偏紧（持续跟踪中期平衡与炼油利润）"
        tone = "s5-banner--surge"
    else:
        verdict = "⚖️ 供需中性分化（紧盯布伦特月差与 3-2-1 裂解方向）"
        tone = ""

    pills = []
    if pct is not None:
        p_cls = "s5-pill--struct" if spot_tight else ("s5-pill--cancel" if spot_loose else "s5-pill--ok")
        p_txt = f"美油库存 {'极紧' if pct <= 15 else '偏紧' if spot_tight else '宽松' if spot_loose else '中性'}({pct:.0f}%)"
        pills.append(f"<span class='s5-pill {p_cls}'>{_esc(p_txt)}</span>")
    if sp is not None:
        p_cls = "s5-pill--cancel" if curve_back else ("s5-pill--struct" if curve_cont else "s5-pill--ok")
        p_txt = f"布伦特 {'升水' if curve_back else '贴水' if curve_cont else '扁平'}({sp:+.1f}$)"
        pills.append(f"<span class='s5-pill {p_cls}'>{_esc(p_txt)}</span>")
    if cur_bal is not None:
        p_cls = "s5-pill--cancel" if steo_draw else ("s5-pill--struct" if steo_build else "s5-pill--ok")
        opec_s = "·OPEC余能厚" if opec_thick else ("·OPEC余能薄" if opec_thin else "")
        pills.append(f"<span class='s5-pill {p_cls}'>STEO {'去库' if steo_draw else '累库' if steo_build else '平衡'}{opec_s}</span>")
    if crack_pct is not None:
        p_cls = "s5-pill--cancel" if crack_pct >= 70 else ("s5-pill--struct" if crack_pct <= 25 else "s5-pill--ok")
        pills.append(f"<span class='s5-pill {p_cls}'>裂解分位 {crack_pct:.0f}%</span>")
    elif asia_pass:
        pills.append("<span class='s5-pill s5-pill--cancel'>东亚炼化顺价共振</span>")
    if asia_hurt:
        pills.append("<span class='s5-pill s5-pill--warn'>⚠️ 塑化成本承压</span>")
    if fake_draw:
        pills.append("<span class='s5-pill s5-pill--warn'>⚠️ 疑似船期假去库</span>")
    if choke_shock:
        pills.append("<span class='s5-pill s5-pill--warn'>🚨 海运咽喉扰动</span>")

    pills_html = "<div style='display:flex;flex-wrap:wrap;gap:5px'>" + "".join(pills) + "</div>" if pills else ""
    html = (f"<div class='s5-banner {tone}'><span class='s5-verdict'>{_esc(verdict)}</span>"
            f"{pills_html}</div>")
    return html, verdict


def _render_kpi_bar(meta, today):
    """顶部一屏宏观原油核心仪表条：仅展示已有数据的核心信号，0.5 秒掌握周期全貌。"""
    cards = []
    # 1. 美国商业原油(剔 SPR)
    days = meta.get("crude_ex_spr_days")
    pct = meta.get("crude_pct_5y")
    wk = meta.get("weekly_as_of")
    if days is not None or pct is not None:
        tone = ("en-kpi--alert" if (pct is not None and pct <= 15)
                else "en-kpi--warn" if (pct is not None and pct <= 35)
                else "en-kpi--cool" if (pct is not None and pct >= 80) else "")
        main = (f"{days:.1f} 天" if days is not None else "—")
        sub = (f"5 年分位 {pct:.0f}%" if pct is not None else "分位积累中") + (f" · 至 {wk[5:]}" if wk else "")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>美商业原油(剔SPR)</div>"
                     f"<div class='en-kpi-v'>{_esc(main)}</div><div class='en-kpi-s'>{_esc(sub)}</div></div>")
    # 2. 布伦特 M1−M6 期限结构
    sp = meta.get("curve_brent_m1m6_usd")
    if sp is not None:
        tone = "en-kpi--bull" if sp > 0.5 else ("en-kpi--bear" if sp < -0.5 else "")
        st = "升水·紧" if sp > 0.5 else ("贴水·松" if sp < -0.5 else "扁平")
        bw = meta.get("curve_brent_wti_usd")
        sub = f"{st}" + (f" · B-W {bw:+.1f}$" if bw is not None else "")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>布伦特 M1−M6</div>"
                     f"<div class='en-kpi-v'>{sp:+.2f} $</div><div class='en-kpi-s'>{_esc(sub)}</div></div>")
    # 3. STEO 全球供需差（当年）+ OPEC 剩余产能
    bal_map = meta.get("steo_global_balance_mmbd") or {}
    cur_bal = bal_map.get(f"{today.year} 年")
    if cur_bal is not None:
        tone = "en-kpi--bull" if cur_bal < -0.1 else ("en-kpi--bear" if cur_bal > 0.1 else "")
        sp_cap = meta.get("steo_opec_spare_mmbd")
        sub = ("去库·利多" if cur_bal < 0 else "累库·利空") + (f" · OPEC余能 {sp_cap:.1f}" if sp_cap is not None else "")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>STEO {today.year} 供需差</div>"
                     f"<div class='en-kpi-v'>{cur_bal:+.2f}</div><div class='en-kpi-s'>{_esc(sub)}</div></div>")
    # 4. 优先美湾 3-2-1 裂解价差（内嵌炼厂开工率），未回填现货时回退美国炼厂开工率
    crack = meta.get("crack_321_usd")
    util = meta.get("refinery_util_pct")
    if crack is not None:
        cpct = meta.get("crack_321_pct_5y")
        tone = ("en-kpi--bull" if (cpct is not None and cpct >= 70)
                else "en-kpi--bear" if (cpct is not None and cpct <= 25) else "")
        sub_bits = [f"分位 {cpct:.0f}%"] if cpct is not None else ["炼油利润锚"]
        if util is not None:
            sub_bits.append(f"开工 {util:.1f}%")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>美湾 3-2-1 裂解</div>"
                     f"<div class='en-kpi-v'>{crack:.1f} $/桶</div>"
                     f"<div class='en-kpi-s'>{_esc(' · '.join(sub_bits))}</div></div>")
    elif util is not None:
        tone = "en-kpi--bull" if util >= 90 else ""
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>美国炼厂开工</div>"
                     f"<div class='en-kpi-v'>{util:.1f}%</div>"
                     f"<div class='en-kpi-s'>{'高负荷抢货' if util >= 90 else '常规负荷'}</div></div>")
    # 5. 海运油轮 BDTI
    bdti = meta.get("maritime_bdti")
    if bdti is not None:
        hmz = meta.get("maritime_hormuz_tankers_14d")
        sub = (f"霍尔木兹 {hmz:.0f} 艘/日" if hmz is not None else "原油轮运价 §一")
        cards.append(f"<div class='en-kpi'><div class='en-kpi-k'>原油轮运价 BDTI</div>"
                     f"<div class='en-kpi-v'>{bdti:,.0f} 点</div><div class='en-kpi-s'>{_esc(sub)}</div></div>")
    # 6. 东亚炼化快源（优先 6505 台塑化月营收同比，否则回退台湾成品油出口同比）
    fpc_yoy = meta.get("twse_6505_yoy_pct")
    tw_ref_yoy = meta.get("tw_refined_exp_yoy_pct")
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
    if not cards:
        return ""
    return "<div class='en-kpi-row'>" + "".join(cards) + "</div>"


def render_energy(conn, cfg, charts_dir=None):
    """§九 入口：返回 (html_fragments, meta)。核心能源表全空时返回紧凑待采集提示且不产任何 SVG。"""
    c = conn.cursor()
    charts_root = Path(charts_dir) if charts_dir is not None else charts.CHARTS_DIR
    _cleanup_charts(charts_root)

    weekly = _load_weekly(c)
    steo = _load_steo(c)
    snaps = _snapshot_dates(c)
    paj = _load_paj(c)
    curve = _load_curve(c)

    if not weekly and not steo and not paj and not curve:
        return [f"<h2 id='energy'>{_esc(TITLE)}</h2>",
                "<p class='note'>⏳ EIA 原油周报与 STEO 尚未采集:配置 EIA_API_KEY 后由 eia 采集器回填"
                "(docker compose run --rm --no-deps skill-runner python3 main.py run eia --backfill)。</p>"], {}

    today = _date.today()
    wk_all = [d for s in weekly.values() for d, _v in s]
    steo_all = [p for s in steo.values() for p in s]
    win_wk = (_esc(min(wk_all)) + " 至 " + _esc(max(wk_all))) if wk_all else "—"
    win_st = (_esc(min(steo_all)) + " 至 " + _esc(max(steo_all))) if steo_all else "—"

    H = [
        f"<h2 id='energy'>{_esc(TITLE)}</h2>",
        f"<p class='note'>EIA WPSR/现货/STEO（周报 {win_wk} · STEO {win_st}）· 新浪期货 · PAJ · "
        "站内联动（§一/§二油运 · §七乌债 · §八台湾成品油/LNG/台塑化）。</p>",
    ]
    idx_after_head = len(H)
    meta = {}

    # ① 美国原油现货库存与实体流向
    if weekly:
        H.append("<h3 id='en-stocks'>① 美国原油现货库存与实体流向</h3>")
        blk_figs, minfo = _render_matrix_and_charts(weekly, charts_root)
        H.extend(blk_figs)
        last_wk = max(wk_all)
        meta.update({
            "weekly_as_of": last_wk,
            "crude_ex_spr_days": minfo["WCESTUS1"].get("days"),
            "crude_ex_spr_flow_as_of": minfo["WCESTUS1"].get("flow_as_of"),
            "crude_pct_5y": minfo["WCESTUS1"].get("pct"),
            "distillate_pct_5y": minfo["WDISTUS1"].get("pct"),
        })
        if minfo["WCESTUS1"].get("d1") is not None:
            meta["crude_d1_wan"] = round(minfo["WCESTUS1"]["d1"], 1)
        flow_html, fmeta = _render_flows(weekly)
        meta["refinery_util_pct"] = fmeta.get("refinery_util_pct")
        meta["crude_exports_yoy4_pct"] = (fmeta.get("WCREXUS2") or {}).get("yoy4")
        for k in ("spr_mmb", "crude_net_imports_mmbd", "crude_net_imports_d1_mmbd",
                  "crack_321_usd", "crack_321_pct_5y", "crack_321_as_of",
                  "spot_brent_usd", "spot_brent_pct_5y", "spot_wti_usd"):
            if k in fmeta:
                meta[k] = fmeta[k]
        if flow_html:
            H.append(flow_html)

    # ② 期货期限结构与 STEO 全球中期平衡（有 STEO 时将期货单日曲线快照并入 STEO 折叠块，减少主屏折叠栏）
    H.append("<h3 id='en-balance'>② 期货期限结构与全球中期平衡</h3>")
    deferred_curve_fig, deferred_curve_lbl = "", ""
    try:
        curve_html, cmeta = _render_curve(curve, charts_root, defer_snapshot_fig=bool(steo))
        deferred_curve_fig = cmeta.pop("_deferred_curve_fig", "")
        deferred_curve_lbl = cmeta.pop("_deferred_curve_label", "")
    except Exception as e:  # noqa: BLE001
        print(f"[reality-console][WARN] §九② 期货月差渲染异常,已降级为提示: {type(e).__name__}: {e}")
        curve_html = f"<p class='warnline'>⚠️ ② 期货月差本次渲染失败({type(e).__name__}),其余节不受影响。</p>"
        cmeta = {}
    if curve_html:
        H.append(curve_html)
    meta.update(cmeta)

    if steo:
        try:
            steo_html, smeta = _render_steo(
                c, steo, snaps, today,
                extra_fold_html=deferred_curve_fig,
                extra_fold_label=deferred_curve_lbl,
            )
            deferred_curve_fig = ""  # 已成功并入 STEO 折叠块
        except Exception as e:  # noqa: BLE001
            print(f"[reality-console][WARN] §九② STEO 平衡渲染异常,已降级为提示: {type(e).__name__}: {e}")
            steo_html = f"<p class='warnline'>⚠️ ② STEO 平衡本次渲染失败({type(e).__name__}),其余节不受影响。</p>"
            smeta = {}
        if steo_html:
            H.append(steo_html)
        meta.update(smeta)
    # 兜底：若 STEO 异常导致 deferred_curve_fig 未挂载，立即补挂折叠块杜绝孤儿 SVG
    if deferred_curve_fig:
        H.append(f"<details><summary>📈 展开 {_esc(deferred_curve_lbl or '原油期货曲线快照')}</summary>{deferred_curve_fig}</details>")

    # ③ 亚洲实盘、东亚炼化与跨境油运地缘
    try:
        asia_html, asia_meta = _render_asia_and_geo(c, paj)
    except Exception as e:  # noqa: BLE001
        print(f"[reality-console][WARN] §九③ 亚洲与地缘联动渲染异常,已降级为提示: {type(e).__name__}: {e}")
        asia_html = f"<p class='warnline'>⚠️ ③ 亚洲与地缘联动本次渲染失败({type(e).__name__}),其余节不受影响。</p>"
        asia_meta = {}
    if asia_html:
        H.append(asia_html)
    meta.update(asia_meta)

    # 顶部插入：纯规则周期诊断条 + 6 卡 KPI 仪表条（不再插冗余节内导航）
    top_blocks = []
    banner_html, verdict_txt = _render_regime_banner(meta, today)
    if banner_html:
        top_blocks.append(banner_html)
    if verdict_txt:
        meta["regime_verdict"] = verdict_txt
    kpi_html = _render_kpi_bar(meta, today)
    if kpi_html:
        top_blocks.append(kpi_html)
    if top_blocks:
        H[idx_after_head:idx_after_head] = top_blocks

    return H, meta
