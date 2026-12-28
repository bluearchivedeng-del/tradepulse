"""§九：全球能源供需与库存时钟章节包（方案 A：全自动、零信息损失紧凑宏观原油看板）。

对外暴露 render_energy(conn, cfg, charts_dir) 以及全部物理口径/单测辅助函数，
100% 兼容 `from sections import energy` 与单测 monkeypatch(`energy._date`)。
三块紧凑布局（主屏 4 张短表 + 2 张核心图，次要图表与细项拆解全部收入折叠块、零信息损失）：
  - 顶部一屏：6 卡核心 KPI 仪表条 + 节内导航
  - ① 美国原油现货库存与实体流向（eia.py：4 行库存时钟 + 原油 5 年季节带主图 + 馏分油图折叠 + 5 行精简流向）
  - ② 期货期限结构与 STEO 中期平衡（global_oil.py 期货月差 + eia.py STEO 核心 3 行 + 产需拆解/修订考古折叠）
  - ③ 亚洲实盘、东亚炼化与跨境油运地缘（global_oil.py：1 张分组印证表涵盖 PAJ / §八 台湾成品油·石脑油·LNG·台塑化·塑化备注 /
       §一 BDTI·霍尔木兹 / §二中国 8 大油气港 / §七乌债 2029 + 1 个完整拆解折叠块）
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
    days_of_supply,
    flow_lag_days,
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
    # 4. 美国炼厂开工率
    util = meta.get("refinery_util_pct")
    if util is not None:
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
        f"<p class='note'>来源：EIA WPSR/STEO（周报 {win_wk} · STEO {win_st} 含预测）+ 新浪布伦特/WTI 期货 + "
        "日本 PAJ 周报 + 站内联动（§一/§二油运 · §七乌债 · §八台湾成品油/LNG 与台塑化）。</p>",
    ]
    idx_after_head = len(H)
    meta = {}
    nav_links = []

    # ① 美国原油现货库存与实体流向（原 ① + ②）
    if weekly:
        nav_links.append("<a href='#en-stocks'>① 现货库存与流向</a>")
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
        flow_html, fmeta = _render_flows(weekly)
        meta["refinery_util_pct"] = fmeta.get("refinery_util_pct")
        meta["crude_exports_yoy4_pct"] = (fmeta.get("WCREXUS2") or {}).get("yoy4")
        if "spr_mmb" in fmeta:
            meta["spr_mmb"] = fmeta["spr_mmb"]
        if "crude_net_imports_mmbd" in fmeta:
            meta["crude_net_imports_mmbd"] = fmeta["crude_net_imports_mmbd"]
        if flow_html:
            H.append(flow_html)

    # ② 期货期限结构与 STEO 全球中期平衡（原 ④ + ③）
    nav_links.append("<a href='#en-balance'>② 期货月差与中期平衡</a>")
    H.append("<h3 id='en-balance'>② 期货期限结构与全球中期平衡</h3>")
    for label, fn in (
        ("② 期货月差", lambda: _render_curve(curve, charts_root)),
        ("② STEO 平衡", lambda: _render_steo(c, steo, snaps, today) if steo else ("", {})),
    ):
        try:
            blk_html, blk_meta = fn()
        except Exception as e:  # noqa: BLE001
            print(f"[reality-console][WARN] §九{label} 渲染异常,已降级为提示: {type(e).__name__}: {e}")
            blk_html, blk_meta = f"<p class='warnline'>⚠️ {label} 本次渲染失败({type(e).__name__}),其余节不受影响。</p>", {}
        if blk_html:
            H.append(blk_html)
        meta.update(blk_meta)

    # ③ 亚洲实盘、东亚炼化与跨境油运地缘（原 ⑤ + ⑥ 合为一张核心印证表 + 拆解折叠块）
    nav_links.append("<a href='#en-asia'>③ 亚洲炼化与油运地缘</a>")
    try:
        asia_html, asia_meta = _render_asia_and_geo(c, paj)
    except Exception as e:  # noqa: BLE001
        print(f"[reality-console][WARN] §九③ 亚洲与地缘联动渲染异常,已降级为提示: {type(e).__name__}: {e}")
        asia_html, asia_meta = f"<p class='warnline'>⚠️ ③ 亚洲与地缘联动本次渲染失败({type(e).__name__}),其余节不受影响。</p>", {}
    if asia_html:
        H.append(asia_html)
    meta.update(asia_meta)

    top_blocks = []
    if nav_links:
        top_blocks.append("<nav class='ea-nav'><b>原油宏观导航：</b>" + "".join(nav_links) + "</nav>")
    kpi_html = _render_kpi_bar(meta, today)
    if kpi_html:
        top_blocks.append(kpi_html)
    if top_blocks:
        H[idx_after_head:idx_after_head] = top_blocks

    return H, meta
