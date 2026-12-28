"""§九：全球能源供需与库存时钟章节包（宏观原油核心看板）。

对外暴露 render_energy(conn, cfg, charts_dir) 以及全部物理口径/单测辅助函数，
100% 兼容原有 `from sections import energy` 与单测 monkeypatch(`energy._date` / `energy._render_consensus`)。
内部拆分为：
  - eia.py       : ① EIA 原油库存时钟(+北美天然气独立折叠)、② 炼厂/SPR/进出口实体流、③ STEO 全球平衡/OPEC 剩余产能与修订考古
  - global_oil.py: ④ 三机构对照(待投喂时折叠)、⑤ JODI 全球库存+中国隐含补库、⑥ PAJ 日本周度锚、⑦ 期货曲线与月差、⑧ 海运/油轮联动
"""
from datetime import date as _date
from pathlib import Path

from console_ui import _esc
from tp import charts

from .eia import (  # noqa: F401
    _CHARTS,
    _MIN_CHART_WEEKS,
    _NATGAS_ROW,
    _OIL_STOCK_ROWS,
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
    _JODI_ROWS,
    _KL_BBL,
    _OIL_SOURCES,
    _PAJ_ROWS,
    _curve_points_by_offset,
    _curve_snapshot,
    _eia_annual,
    _jodi_yoy,
    _load_curve,
    _load_jodi,
    _load_jodi_cn_implied,
    _load_oil,
    _load_paj,
    _render_consensus,
    _render_curve,
    _render_jodi,
    _render_maritime_link,
    _render_paj,
    consensus_table,
)

TITLE = "九、全球能源供需与库存时钟"
CHART_PATTERNS = ("eia_*.svg", "jodi_*.svg", "curve_*.svg")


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
    # 5. 海运油轮/中国隐含补库
    bdti = meta.get("maritime_bdti")
    cn_imp = meta.get("jodi_cn_implied_mmbd")
    if bdti is not None:
        hmz = meta.get("maritime_hormuz_tankers_14d")
        sub = (f"霍尔木兹 {hmz:.0f} 艘/日" if hmz is not None else "原油轮运价 §一")
        cards.append(f"<div class='en-kpi'><div class='en-kpi-k'>原油轮运价 BDTI</div>"
                     f"<div class='en-kpi-v'>{bdti:,.0f} 点</div><div class='en-kpi-s'>{_esc(sub)}</div></div>")
    elif cn_imp is not None:
        tone = "en-kpi--bull" if cn_imp < 0 else ("en-kpi--bear" if cn_imp > 0 else "")
        cards.append(f"<div class='en-kpi {tone}'><div class='en-kpi-k'>中国隐含原油补库</div>"
                     f"<div class='en-kpi-v'>{cn_imp:+.2f}</div>"
                     f"<div class='en-kpi-s'>百万桶/日 · {_esc(meta.get('jodi_cn_implied_as_of') or '')}</div></div>")
    if not cards:
        return ""
    return "<div class='en-kpi-row'>" + "".join(cards) + "</div>"


def render_energy(conn, cfg, charts_dir=None):
    """§九 入口：返回 (html_fragments, meta)。空表时返回紧凑待采集提示且不产任何 SVG。"""
    c = conn.cursor()
    charts_root = Path(charts_dir) if charts_dir is not None else charts.CHARTS_DIR
    _cleanup_charts(charts_root)

    weekly = _load_weekly(c)
    steo = _load_steo(c)
    snaps = _snapshot_dates(c)
    jodi = _load_jodi(c)
    cn_implied = _load_jodi_cn_implied(c)
    paj = _load_paj(c)
    curve = _load_curve(c)

    if not weekly and not steo and not jodi and not cn_implied and not paj and not curve:
        return [f"<h2 id='energy'>{_esc(TITLE)}</h2>",
                "<p class='note'>⏳ EIA 能源周报与 STEO 尚未采集:配置 EIA_API_KEY 后由 eia 采集器回填"
                "(docker compose run --rm --no-deps skill-runner python3 main.py run eia --backfill)。</p>"], {}

    today = _date.today()
    wk_all = [d for s in weekly.values() for d, _v in s]
    steo_all = [p for s in steo.values() for p in s]
    has_ext = bool(jodi or cn_implied or paj or curve)
    src_note = ("<p class='note'>数据来源:美国能源信息署(EIA) Open Data API v2(周度 WPSR/天然气周报 + 月度 STEO)"
                " + JODI-Oil 世界数据库(非 OECD 月度库存与中国隐含平衡) + 日本 PAJ 石連週報(亚洲周度锚)"
                " + 新浪外盘期货分月合约(期限结构)。</p>" if has_ext else
                "<p class='note'>数据来源:美国能源信息署(EIA) Open Data API v2——周度石油周报 WPSR / 天然气储存周报 + 月度短期能源展望 STEO。</p>")

    H = [
        f"<h2 id='energy'>{_esc(TITLE)}</h2>",
        src_note,
        "<p class='note'>数据窗口:周报 " + (_esc(min(wk_all)) + " 至 " + _esc(max(wk_all)) if wk_all else "—")
        + ";STEO " + (_esc(min(steo_all)) + " 至 " + _esc(max(steo_all)) if steo_all else "—") + "(含预测期)。</p>",
    ]
    idx_after_head = len(H)
    meta = {}
    nav_links = []

    if weekly:
        nav_links.append("<a href='#en-stocks'>① 原油库存</a>")
        nav_links.append("<a href='#en-flows'>② 炼厂/SPR/流向</a>")
        H.append("<h3 id='en-stocks'>① 能源周度库存时钟</h3>")
        blk_figs, minfo = _render_matrix_and_charts(weekly, charts_root)
        H.extend(blk_figs)
        last_wk = max(wk_all)
        meta.update({
            "weekly_as_of": last_wk,
            "crude_ex_spr_days": minfo["WCESTUS1"].get("days"),
            "crude_ex_spr_flow_as_of": minfo["WCESTUS1"].get("flow_as_of"),
            "crude_pct_5y": minfo["WCESTUS1"].get("pct"),
            "distillate_pct_5y": minfo["WDISTUS1"].get("pct"),
            "natgas_pct_5y": minfo["NW2_EPG0_SWO_R48_BCF"].get("pct"),
        })
        flow_html, fmeta = _render_flows(weekly)
        meta["refinery_util_pct"] = fmeta.get("refinery_util_pct")
        meta["crude_exports_yoy4_pct"] = (fmeta.get("WCREXUS2") or {}).get("yoy4")
        if "spr_mmb" in fmeta:
            meta["spr_mmb"] = fmeta["spr_mmb"]
        if "crude_net_imports_mmbd" in fmeta:
            meta["crude_net_imports_mmbd"] = fmeta["crude_net_imports_mmbd"]
        H.append(flow_html)

    if steo:
        nav_links.append("<a href='#en-steo'>③ STEO 全球平衡</a>")
        steo_html, smeta = _render_steo(c, steo, snaps, today)
        H.append(steo_html)
        meta.update(smeta)

    # ④ 三机构对照独立隔离：IEA/OPEC 月报快照的任何异常都不得拖垮 ①–③
    nav_links.append("<a href='#en-cons'>④ 三机构对照</a>")
    try:
        cons_html, cons_meta = _render_consensus(c, steo, snaps, today)
    except Exception as e:  # noqa: BLE001
        print(f"[reality-console][WARN] §九④ 三机构对照渲染异常,已降级为提示: {type(e).__name__}: {e}")
        cons_html = ("<h3 id='en-cons'>④ 三机构全球供需平衡对照(EIA STEO · IEA OMR · OPEC MOMR)</h3>"
                     f"<p class='warnline'>⚠️ 三机构对照本次渲染失败({type(e).__name__}),①–③ 不受影响。</p>")
        cons_meta = {}
    H.append(cons_html)
    meta.update(cons_meta)

    # ⑤⑥⑦⑧ 独立隔离：任一子源异常只降级自身
    nav_links.extend(["<a href='#en-global'>⑤⑥ JODI/PAJ</a>", "<a href='#en-curve'>⑦ 期货月差</a>"])
    for label, fn in (
        ("⑤ JODI", lambda: _render_jodi(jodi, charts_root, cn_implied=cn_implied)),
        ("⑥ PAJ", lambda: _render_paj(paj)),
        ("⑦ 期货月差", lambda: _render_curve(curve, charts_root)),
        ("⑧ 海运油轮联动", lambda: _render_maritime_link(c)),
    ):
        try:
            blk_html, blk_meta = fn()
        except Exception as e:  # noqa: BLE001
            print(f"[reality-console][WARN] §九{label} 渲染异常,已降级为提示: {type(e).__name__}: {e}")
            blk_html, blk_meta = f"<p class='warnline'>⚠️ {label} 本次渲染失败({type(e).__name__}),其余节不受影响。</p>", {}
        if blk_html:
            if label == "⑧ 海运油轮联动":
                nav_links.append("<a href='#en-maritime'>⑧ 油轮/油运联动</a>")
            H.append(blk_html)
        meta.update(blk_meta)

    # 将节内导航与一屏核心 KPI 仪表条插在章节头部之下
    top_blocks = []
    if nav_links:
        top_blocks.append("<nav class='ea-nav'><b>原油宏观导航：</b>" + "".join(nav_links) + "</nav>")
    kpi_html = _render_kpi_bar(meta, today)
    if kpi_html:
        top_blocks.append(kpi_html)
    if top_blocks:
        H[idx_after_head:idx_after_head] = top_blocks

    return H, meta
