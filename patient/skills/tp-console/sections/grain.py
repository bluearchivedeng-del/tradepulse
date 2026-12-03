"""§五~§六：对华粮食装船（ESR 签约 × FGIS 检验）与全球粮食供需库存时钟（PSD/WASDE）。"""
from datetime import date as _date, timedelta as _td
import re

from tp import charts, indicators
import console_ui as ui
from console_ui import (
    FGIS_CN,
    _ATTR_CN,
    _CIR_CN,
    _CTY_CN,
    _GRAN_B,
    _GRAN_C,
    _GRAN_D,
    _WT,
    _esc,
    _fig,
    _s6_spark,
    _safe_url,
    _spark_line,
)

def _psd_cons(d, my):
    """优先取官方 domestic_consumption，缺失时按总供给−出口−期末库存计算。"""
    v = d.get("domestic_consumption", {}).get(my)
    if v is not None:
        return v
    try:
        return d["total_supply"][my] - d["exports"][my] - d["ending_stocks"][my]
    except (KeyError, TypeError):
        return None


def _psd_stu_series(by_country):
    """PSD 品种全球库销比年度序列：期末库存 ÷ 国内消费，返回 [(my, 库销比%), ...]。"""
    world = by_country.get("World", {})
    mys = sorted(set(world.get("ending_stocks", {}))
                 & set(world.get("total_supply", {}))
                 & set(world.get("exports", {})))
    out = []
    for my in mys:
        cons = _psd_cons(world, my)
        st = world["ending_stocks"].get(my)
        if cons is not None and cons > 0 and st is not None:
            out.append((my, 100.0 * st / cons))
    return out


def _wasde_rel_avail(rel_date):
    """WASDE 发布日(美东 12:00)的北京数据可见日=次日凌晨起,故 +1 天。"""
    y, m, d = map(int, rel_date.split("-"))
    return (_date(y, m, d) + _td(days=1)).isoformat()


def _wasde_window(cfg, snap_dates):
    """按 config wasde_release_dates 计算最近一次 WASDE 修订锚定窗口。"""
    rel = sorted(cfg.get("wasde_release_dates") or [])
    if not rel or not snap_dates:
        return None
    last = snap_dates[-1]
    r_cur = max((r for r in rel if _wasde_rel_avail(r) <= last), default=None)
    base = (max((s for s in snap_dates if s < _wasde_rel_avail(r_cur)), default=None)
            if r_cur else None)
    v0 = (max((r[:7] for r in rel if _wasde_rel_avail(r) <= base), default=None)
          if base else None)
    pending = min((r for r in rel if _wasde_rel_avail(r) > last), default=None)
    return {"r": r_cur, "base": base, "last": last, "v0": v0,
            "v1": r_cur[:7] if r_cur else None, "pending": pending}


def _esr_season_pct(c, cc):
    """营销年 9/1 至最新周的对华累计净签约在历史同进度累计中的中秩分位(int | None)。"""
    g = c.execute("SELECT market_year, week_end FROM esr_weekly ORDER BY week_end DESC LIMIT 1").fetchone()
    if not g:
        return None
    my_cur, w_cur = g
    elapsed = (_date.fromisoformat(w_cur) - _date.fromisoformat(f"{my_cur - 1}-09-01")).days

    def _cum(m):
        end = (_date.fromisoformat(f"{m - 1}-09-01") + _td(days=elapsed)).isoformat()
        return c.execute(
            "SELECT COALESCE(SUM(net_sales),0) FROM esr_weekly WHERE commodity_code=? "
            "AND country_code=5700 AND market_year=? AND week_end<=?", (cc, m, end)).fetchone()[0], end

    dist = []
    for (m,) in c.execute(
            "SELECT DISTINCT market_year FROM esr_weekly WHERE commodity_code=? AND market_year<? "
            "ORDER BY market_year", (cc, my_cur)).fetchall():
        s, end = _cum(m)
        mx = c.execute("SELECT MAX(week_end) FROM esr_weekly WHERE commodity_code=? AND market_year=?",
                       (cc, m)).fetchone()[0]
        if mx and mx >= end:
            dist.append(s)
    if len(dist) < 3:
        return None
    cur_s = _cum(my_cur)[0]
    pct = 100.0 * (sum(1 for v in dist if v < cur_s) + 0.5 * sum(1 for v in dist if v == cur_s)) / len(dist)
    return round(pct)


def _esr_win4(c, cc):
    """近 4 周对华净签约历史同窗分位（day-of-season 中心化 28 天窗、中秩分位与量级门槛）。"""
    rows = c.execute(
        "SELECT market_year, week_end, net_sales FROM esr_weekly WHERE commodity_code=? "
        "AND country_code=5700 ORDER BY week_end", (cc,)).fetchall()
    g = c.execute("SELECT market_year, week_end FROM esr_weekly ORDER BY week_end DESC LIMIT 1").fetchone()
    if not g:
        return None
    my_cur, w_cur = g
    start_of = lambda m: _date.fromisoformat(f"{m - 1}-09-01")  # noqa: E731
    D = (_date.fromisoformat(w_cur) - start_of(my_cur)).days
    n_gw = c.execute(
        "SELECT COUNT(DISTINCT week_end) FROM esr_weekly WHERE market_year=? AND week_end<=?",
        (my_cur, w_cur)).fetchone()[0]
    if D < 21 or n_gw < 4:
        return None

    def _win(m, dlo, dhi):
        return [v or 0 for my, w, v in rows if my == m and dlo < (_date.fromisoformat(w) - start_of(m)).days <= dhi]

    s_cur = sum(_win(my_cur, D - 28, D))
    gate = {801: 25e4, 401: 15e4, 701: 6e4}.get(cc, 0)
    base = []
    for (m,) in c.execute(
            "SELECT DISTINCT market_year FROM esr_weekly WHERE commodity_code=? AND market_year<? "
            "ORDER BY market_year", (cc, my_cur)).fetchall():
        mx = c.execute("SELECT MAX(week_end) FROM esr_weekly WHERE market_year=?", (m,)).fetchone()[0]
        if mx and (_date.fromisoformat(mx) - start_of(m)).days >= D:
            dh = min(D, 361)
            base.append(sum(_win(m, dh - 25, dh + 3)))
    if len(base) < 3:
        return None
    pct = 100.0 * (sum(1 for s in base if s < s_cur) + 0.5 * sum(1 for s in base if s == s_cur)) / len(base)
    if s_cur < 0:
        word = "净洗船"
    elif s_cur == 0:
        word = "零签约"
    elif s_cur < gate:
        word = "零星采购"
    else:
        word = "偏高" if pct >= 70 else "偏低" if pct <= 30 else "正常"
    top = s_cur > max(base) and s_cur >= gate
    return dict(sum=s_cur, pct=pct, word=word, top=top)


def _render_china_grain(c, zoom6):
    """§五、对华粮食装船（ESR 签约 × FGIS 检验，聚焦大豆）。"""
    fgis_by_grain = {}
    for w, g, t in c.execute(
            "SELECT week_end, grain, tons FROM fgis_weekly WHERE destination LIKE 'CHINA%' ORDER BY week_end"):
        fgis_by_grain.setdefault(g, []).append((w, t))
    fgis_max = max((s[-1][0] for s in fgis_by_grain.values()), default=None)
    esr_lo, esr_hi = c.execute("SELECT MIN(week_end), MAX(week_end) FROM esr_weekly").fetchone()
    fg_lo, fg_hi = c.execute("SELECT MIN(week_end), MAX(week_end) FROM fgis_weekly").fetchone()
    out = [
        "<h2 id='s5'>五、对华粮食装船</h2>"
        "<p class='note'>数据来源:USDA FAS(ESR 出口销售周报)+ USDA FGIS(出口检验)。</p>"
        f"<p class='note'>数据窗口:签约 {_esc(esr_lo or '—')} 至 {_esc(esr_hi or '—')}"
        f" · 检验 {_esc(fg_lo or '—')} 至 {_esc(fg_hi or '—')}。</p>",
    ]

    radar_spec = ((801, "SOYBEANS", "大豆"),)
    esr_grid = [w for (w,) in c.execute("SELECT DISTINCT week_end FROM esr_weekly ORDER BY week_end")]
    radar_info = {}  # cn -> {light, since, fric, fbad, net4}
    for cc, g, cn in radar_spec:
        net = dict(c.execute(
            "SELECT week_end, net_sales FROM esr_weekly WHERE commodity_code=? AND country_code=5700",
            (cc,)).fetchall())

        def _fric(t):
            return not any(
                0 <= (_date.fromisoformat(t) - _date.fromisoformat(w)).days <= 28 and v and v > 0
                for w, v in net.items())

        w_now = esr_grid[-1] if esr_grid else None
        fric_now = bool(w_now) and _fric(w_now)
        since = None
        if fric_now:
            i = len(esr_grid) - 1
            while i >= 0 and _fric(esr_grid[i]):
                since = esr_grid[i]
                i -= 1
        weeks4 = set(esr_grid[-4:])
        net4 = sum(v for w, v in net.items() if w in weeks4 and v)
        frows = fgis_by_grain.get(g) or []
        fp = indicators.stats(frows, window=4).get("pct") if frows else None
        f_stale = bool(fgis_max and frows and (_date.fromisoformat(fgis_max) - _date.fromisoformat(frows[-1][0])).days > 70)
        f_bad = f_stale or (fp is not None and fp <= 15)
        if fric_now and since and (_date.fromisoformat(w_now) - _date.fromisoformat(since)).days >= 84:
            light = "🟠 停买持续"
        elif fric_now and f_bad:
            light = "🔴 摩擦信号"
        elif fric_now or f_bad:
            light = "🟡 单腿异常"
        else:
            light = "🟢 正常"
        radar_info[cn] = dict(light=light, since=since or "?", fric=fric_now, fbad=f_bad, net4=net4)

    fgis_figs = []
    for g, rows in sorted(fgis_by_grain.items()):
        if g != "SOYBEANS":
            continue
        s = indicators.stats(rows, window=4)
        w4 = rows[-4:]
        ly4 = sum(
            next((t for x, t in rows
                  if abs(_date.fromisoformat(x).toordinal() - (_date.fromisoformat(w).toordinal() - 364)) <= 14), 0.0)
            for w, _ in w4)
        cur4 = sum(t for _, t in w4)
        yoy = 100.0 * (cur4 - ly4) / ly4 if ly4 else None
        yoy_tag = ""
        if yoy is None and ly4 == 0 and len(rows) >= 9:
            pq = sum(t for _, t in rows[-13:-9])
            if pq >= 1000 and cur4 < 0.2 * pq:
                yoy = 100.0 * (cur4 - pq) / pq
                yoy_tag = "(较3个月前)"
        cn = FGIS_CN.get(g, g)
        note = f"最新 {s['latest_date']} = {indicators.fmt(s['latest_value'])} 吨/周"
        if s.get("pct") is not None:
            note += f" ｜ 分位 {s['pct']:.0f}%"
        note += f" ｜ 同比(近4周vs去年同窗) {indicators.fmt_yoy(yoy)}{yoy_tag} ｜ {s.get('status', '')}"
        dead = bool(fgis_max and (_date.fromisoformat(fgis_max) - _date.fromisoformat(rows[-1][0])).days > 70)
        t = (f"FGIS 对华周检 · {cn}"
             + (f"【⛔ 停流 止于 {rows[-1][0]}】" if dead
                else f"【{(s.get('status') or '').strip()} · {indicators.fmt(s.get('pct'), 0, '%')}】"))
        fig = _fig(rows, t, f"fgis_{g.lower()}.svg", note, zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)
        w4_keys = [w for w, _ in w4]
        tot4 = c.execute(
            f"SELECT SUM(tons) FROM fgis_weekly WHERE grain=? AND week_end IN ({','.join('?' * len(w4_keys))})",
            (g, *w4_keys)).fetchone()[0]
        share = 100.0 * cur4 / tot4 if tot4 else None
        fgis_figs.append((g, cn, s, share, fig))

    esr_figs, esr_data = [], {}
    for cc, fg_name, cn in radar_spec:
        hist = c.execute(
            "SELECT week_end, net_sales, outstanding FROM esr_weekly "
            "WHERE commodity_code=? AND country_code=5700 ORDER BY week_end", (cc,)).fetchall()
        if not hist:
            ever = c.execute(
                "SELECT 1 FROM esr_weekly WHERE commodity_code=? AND country_code=5700 AND market_year >= ? LIMIT 1",
                (cc, _date.today().year - 1)).fetchone()
            if ever:
                esr_data[fg_name] = dict(
                    cc=cc, cn=cn, ns=0, net4=0, out=0, ns8=[],
                    season_pct=_esr_season_pct(c, cc), win4=None)
            continue
        w, ns, out_v = hist[-1]
        unk = c.execute(
            "SELECT outstanding FROM esr_weekly WHERE commodity_code=? AND country_code=9990 AND week_end=?",
            (cc, w)).fetchone()
        unk_out = unk[0] if unk else 0
        net4 = sum(v or 0 for _, v, _ in hist[-4:])
        esr_data[fg_name] = dict(
            cc=cc, cn=cn, ns=ns or 0, net4=net4, out=out_v or 0,
            ns8=[(d, v or 0) for d, v, _ in hist[-8:]],
            season_pct=_esr_season_pct(c, cc), win4=_esr_win4(c, cc))
        if len(hist) > 30:
            otag = "【枯竭·停买】" if not out_v else f"【在手 {indicators.fmt(out_v)} 吨】"
            esr_figs.append((fg_name, _fig(
                [(d, o) for d, _, o in hist],
                f"ESR 未装船在手 · {cn}{otag}", f"esr_out_{fg_name.lower()}.svg",
                f"已签约未装船的在手订单——采购意愿的领先库存;最新 {w} = {indicators.fmt(out_v)} 吨"
                f"(未知目的地另有 {indicators.fmt(unk_out)})",
                zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)))
            ntag = ("【🚱 洗船周】" if (ns or 0) < 0 else
                    "【⚡ 尖峰周】" if net4 > 0 and (ns or 0) >= net4 else "")
            esr_figs.append((fg_name, _fig(
                [(d, n) for d, n, _ in hist],
                f"ESR 当周净签约 · {cn}(负值=洗船){ntag}", f"esr_ns_{fg_name.lower()}.svg",
                f"签约−取消的净额:正=新采购节奏,负=洗船/撤单;最新 {w} = {indicators.fmt(ns)} 吨",
                zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)))

    fg_by_g = {f[0]: f for f in fgis_figs}

    def _row_key(kv):
        f = fg_by_g.get(kv[0])
        return f[2].get("pct") if f and f[2].get("pct") is not None else 50

    ordered = sorted(esr_data.items(), key=_row_key)

    # L0: 横幅
    parts, alert = [], False
    for _, e in ordered:
        ri = radar_info.get(e["cn"], {})
        lite = ri.get("light", "")
        if "停买持续" in lite:
            parts.append(f"{e['cn']}结构性停买(自 {ri.get('since', '?')})")
        elif "摩擦" in lite:
            parts.append(f"🔴 {e['cn']}摩擦信号")
            alert = True
        elif (e["ns"] or 0) < 0:
            parts.append(f"{e['cn']}洗船 {e['ns'] / _WT:+.1f} 万吨")
        elif "正常" in lite and ri.get("net4"):
            parts.append(f"{e['cn']}采购正常(近4周 {ri['net4'] / _WT:+,.0f} 万吨)")
    banner_cls = "s6-banner--alert" if alert else ("s6-banner--surge" if not parts else "")
    out.append(
        f'<div class="s6-banner {banner_cls}">'
        f'<div class="s6-verdict"><span>⚡ 3秒结论:</span>'
        f'<span>{";".join(parts) or "全部正常"}</span></div></div>')

    # L1: 双腿矩阵
    mtx = ["<table><tr><th>品种 / 判定</th><th>周净签约(近8周微柱)</th>"
           "<th>在手未装 / 同季分位</th><th>物理装船(检验腿)</th><th>传导诊断</th></tr>"]
    for g, e in ordered:
        cn = e["cn"]
        ri = radar_info.get(cn, {})
        lite = ri.get("light", "—")
        pillc = ("cancel" if "摩擦" in lite else "struct" if "停买" in lite else
                 "warn" if "单腿" in lite or (e["ns"] or 0) < 0 else "ok")
        ps = e["season_pct"]
        f = fg_by_g.get(g)
        if f:
            fp = f[2].get("pct")
            last_fg = f[2].get("latest_value") or 0
            share = f[3]
            fg8 = [t for _, t in (fgis_by_grain.get(g) or [])[-8:]]
        else:
            fp, last_fg, share, fg8 = None, 0, None, []
        fric, fbad = ri.get("fric"), ri.get("fbad")
        chain = ('<span class="s6-pill s6-pill--cancel">双腿停流</span>' if (fric and fbad) else
                 '<span class="s6-pill s6-pill--warn">签约断流</span>' if fric else
                 '<span class="s6-pill s6-pill--warn">存量消耗</span>' if fbad else
                 '<span class="s6-pill s6-pill--ok">双腿顺畅</span>')
        ns8 = [v / _WT for _, v in e["ns8"]]
        ns_cls = "s6-neg" if (e["ns"] or 0) < 0 else ("s6-pos" if (e["ns"] or 0) > 0 else "s6-zero")
        w4 = e.get("win4")
        if w4 and w4["sum"] > 0:
            w4note = (f"<span class='note'>近4周净 {w4['sum'] / _WT:+,.1f} 万吨 · "
                      f"同窗 {w4['pct']:.0f}%·{w4['word']}"
                      + ("⚡同窗最高" if w4["top"] else "") + "</span>")
        elif w4:
            w4note = f"<span class='note'>近4周净 {w4['sum'] / _WT:+,.1f} 万吨·{w4['word']}</span>"
        else:
            w4note = f"<span class='note'>近4周净 {e['net4'] / _WT:+,.1f} 万吨</span>"
        pbar = (f"<br><span class='note'>同季 {ps}%<span class='s6-pbar'>"
                f"<i class='{'low' if ps <= 30 else 'high' if ps >= 70 else ''}' style='width:{ps}%;'></i>"
                f"</span></span>" if ps is not None else "<br><span class='note'>—</span>")
        mtx.append(
            f"<tr><td><b>{cn}</b><br><span class='s6-pill s6-pill--{pillc}'>{lite}</span></td>"
            f"<td><div class='s6-flex'><b class='{ns_cls}'>{e['ns'] / _WT:+,.1f}</b>"
            f"{_s6_spark(ns8)}</div>{w4note}</td>"
            f"<td class='s6-flex' style='display:block'>{e['out'] / _WT:,.1f} 万吨{pbar}</td>"
            f"<td><div class='s6-flex'><div><b>{last_fg / _WT:,.1f}</b> 万吨/周<br>"
            f"<span class='note'>4周分位 {f'{fp:.0f}%' if fp is not None else '—'} ｜ 占美 "
            f"{f'{share:.0f}%' if share is not None else '—'}</span></div>"
            f"{_spark_line(fg8)}</div></td>"
            f"<td>{chain}</td></tr>")
    mtx.append("</table>")
    out.append("".join(mtx))

    # L2 抽屉 1: 近 12 周全链对齐
    wk_rows = []
    for g, e in ordered:
        cc = e["cc"]
        wk = c.execute(
            "SELECT week_end, net_sales, outstanding, nextmy_outstanding FROM esr_weekly "
            "WHERE commodity_code=? AND country_code=5700 ORDER BY week_end DESC LIMIT 12", (cc,)).fetchall()
        wk_u = dict(c.execute(
            "SELECT week_end, net_sales FROM esr_weekly WHERE commodity_code=? AND country_code=9990", (cc,)))
        fg_d = dict(fgis_by_grain.get(g) or [])
        for w_end, ns, out_v, nmo in sorted(wk, reverse=True):
            wk_rows.append(
                f"<tr><td class='note'>{w_end}</td><td><b>{e['cn']}</b></td>"
                f"<td class='{'s6-neg' if (ns or 0) < 0 else 's6-pos' if ns else 's6-zero'}'>{(ns or 0) / _WT:+,.1f}</td>"
                f"<td class='note'>{(wk_u.get(w_end) or 0) / _WT:+,.1f}</td>"
                f"<td>{(out_v or 0) / _WT:,.1f}</td>"
                f"<td class='note'>{(nmo or 0) / _WT:,.1f}</td>"
                f"<td>{(fg_d.get(w_end) or 0) / _WT:,.1f}</td></tr>")
    if wk_rows:
        out.append(
            "<details><summary>📅 近 12 周全链对齐明细(周净签约×在手×FGIS 装船,按周并排跨源印证)</summary>"
            "<table><tr><th>周结束</th><th>品种</th><th>对华周净签约</th><th>未知周净</th>"
            "<th>在手未装</th><th>新季预售</th><th>FGIS 装船</th></tr>" + "".join(wk_rows) + "</table></details>")

    # L2 抽屉 2: 指标计算口径
    out.append(
        "<details><summary>🧭 指标计算口径</summary><ul>"
        "<li><b>状态胶囊</b>:签约腿异常=近 4 个发布周对华无正净签约;"
        "检验腿异常=FGIS 对华 4 周分位 ≤15% 或停流(>10 周无检验)——"
        "双腿 🔴 摩擦 / 单腿 🟡 / 无 🟢 / 红段 ≥12 周 🟠 停买持续。</li>"
        "<li><b>周净签约同窗分位</b>:近 4 周对华净签约(day-of-season 锚定 28 天窗,零活动周计 0)"
        "在历史各季同窗分布中的分位(中秩,并列计半)——≥70% 偏高 / 30-70 正常 / ≤30% 偏低 / "
        "⚡=严格破同窗纪录;4 周合计 <25 万吨=零星采购,不触发偏高。</li>"
        "<li><b>在手同季分位</b>:本季累计净签约在历史各季同进度累计的分布中的分位。</li>"
        "</ul></details>")

    # L2 抽屉 3: 序列图
    fig_order = [
        f[0] for f in sorted(
            (f for f in fgis_figs if f[0] in esr_data),
            key=lambda x: x[2].get("pct") if x[2].get("pct") is not None else 50)
    ]
    all_figs = []
    for g in fig_order:
        all_figs.append(fg_by_g[g][4])
        all_figs.extend(fig for fg_g, fig in esr_figs if fg_g == g)
    if all_figs:
        tagline = " · ".join(
            f"{esr_data[g]['cn']} {radar_info.get(esr_data[g]['cn'], {}).get('light', '—')}"
            for g in fig_order if g in esr_data)
        out.append(
            f"<details><summary>📊 {len(all_figs)} 张对华采购序列图"
            f"(异常在前,标题带状态;检验/在手/净签约 × 全史+近 6 月放大,4 周均线)——{tagline}</summary>"
            + "".join(all_figs) + "</details>")
    return out, esr_hi, fg_hi


def _render_psd(c, cfg, today):
    """§六、全球粮食供需与库存时钟（USDA PSD + WASDE 修订考古 + 滚动修订 + FAS circular）。"""
    def _load_cache(snap):
        cache = {}
        q = (c.execute("SELECT commodity, country, attribute, marketing_year, value "
                       "FROM psd_vintage WHERE snapshot_date=?", (snap,)) if snap
             else c.execute("SELECT commodity, country, attribute, marketing_year, value FROM psd_annual"))
        for com, ct, attr, my, val in q:
            cache.setdefault(com, {}).setdefault(ct, {}).setdefault(attr, {})[my] = val
        return cache

    def _s7_lit(pct, d, pct_only):
        if pct is None or (not pct_only and not (d is not None and d <= -0.3)):
            return None
        return "red" if pct <= 15 else ("org" if pct <= 35 else None)

    def _s7_cell(m, d, pct, pct_only, mid=""):
        if d is not None and abs(d) < 0.05:
            d = 0.0
        lit = _s7_lit(pct, d, pct_only)
        if m is None:
            return "<td class='s7-na'>—</td>"
        cls = f" s7-cell-{lit}" if lit else ""
        ptg = (f"<span class='s7-ptg{f' s7-ptg-{lit}' if lit else ''}'>分位{pct:.0f}%</span>"
               if pct is not None else "")
        bar = dtxt = ""
        if d is not None:
            if d < 0:
                bar = f"<div class='s7-bar-neg' style='width:{min(-d * 24.0, 48.0):.0f}%'></div>"
                tc = "s7-dt-neg"
            elif d > 0:
                bar = f"<div class='s7-bar-pos' style='width:{min(d * 24.0, 48.0):.0f}%'></div>"
                tc = "s7-dt-pos"
            else:
                tc = "s7-dt-0"
            dtxt = f"<span class='s7-dt {tc}'>{d:+.1f}月</span>"
        return (f"<td class='s7-cell{cls}'><div class='s7-top'><span class='s7-val'>{m:.1f}"
                f"<span class='s7-unit'>月</span></span>{ptg}</div>{mid}"
                f"<div class='s7-bar-row'><div class='s7-track'><div class='s7-zero'></div>"
                f"{bar}</div>{dtxt}</div></td>")

    def _psd_view(snap):
        cache = _load_cache(snap)

        def _pd(com, attr, ct="World"):
            return cache.get(com, {}).get(ct, {}).get(attr, {})

        def _excn_series(com):
            ts_d, st_d = _pd(com, "total_supply"), _pd(com, "ending_stocks")
            ts_cn, st_cn = _pd(com, "total_supply", "China"), _pd(com, "ending_stocks", "China")
            out_s = []
            for my in sorted(set(st_d) & set(ts_d)):
                try:
                    num = st_d[my] - st_cn.get(my, 0)
                    den = (ts_d[my] - ts_cn.get(my, 0)) - num
                    if den > 0 and num:
                        out_s.append((my, 12.0 * num / den))
                except TypeError:
                    pass
            return out_s

        def _mo_series(com, ct):
            ct_d = cache.get(com, {}).get(ct, {})
            st_d = ct_d.get("ending_stocks", {})
            if not st_d:
                return []
            if ct == "World":
                out_m = []
                for my in sorted(st_d):
                    cons = _psd_cons(ct_d, my)
                    if st_d[my] is not None and cons is not None and cons > 0:
                        out_m.append((my, 12.0 * st_d[my] / cons))
                return out_m
            ts_d = ct_d.get("total_supply", {})
            return [(my, 12.0 * st_d[my] / (ts_d[my] - st_d[my]))
                    for my in sorted(set(st_d) & set(ts_d))
                    if None not in (st_d[my], ts_d[my]) and ts_d[my] - st_d[my] > 0]

        psd_items = []
        for e in cfg.get("psd", []):
            wser = _psd_stu_series(cache.get(e["id"], {}))
            if not wser:
                continue
            my = wser[-1][0]
            excn_pairs = _excn_series(e["id"])
            excn_hist = [v for _, v in excn_pairs]
            excn_m = dict(excn_pairs).get(my)
            psd_items.append({
                "id": e["id"], "name": e["name"], "my": my, "wser": wser,
                "excn": excn_m, "excn_hist": excn_hist,
                "excn_pct": (indicators.percentile_of(excn_m, excn_hist)
                             if excn_m and len(excn_hist) >= 6 else None),
            })
        psd_my = max((it["my"] for it in psd_items), default=None)
        psd_first = min((it["wser"][0][0] for it in psd_items), default="—")
        by_id = {it["id"]: it for it in psd_items}
        cols = [e["id"] for e in cfg.get("psd", []) if e["id"] in by_id]
        cn_of = {x: by_id[x]["name"] for x in cols}

        def _render_cell(pairs, pct_only, spark=False):
            if not pairs:
                return _s7_cell(None, None, None, pct_only)
            ms = [v for _, v in pairs]
            m, d = ms[-1], (ms[-1] - ms[-2] if len(ms) > 1 else None)
            pct = indicators.percentile_of(m, ms[:-1]) if len(ms) >= 6 else None
            mid = ""
            if spark and len(ms) >= 4:
                lit = _s7_lit(pct, d, True)
                col = ("#dc2626" if lit == "red" else "#d97706" if lit == "org"
                       else "#10b981" if (pct is not None and pct >= 80) else "#64748b")
                mid = f"<div class='s7-spark'>{_spark_line(ms, w=100, h=24, stroke=col, dot=True)}</div>"
            return _s7_cell(m, d, pct, pct_only, mid)

        def _excn_cell(x):
            it = by_id[x]
            m, hist, pct = it["excn"], it["excn_hist"], it["excn_pct"]
            if m is None or not hist:
                return _s7_cell(None, None, None, True)
            return _s7_cell(m, (hist[-1] - hist[-2] if len(hist) > 1 else None), pct, True)

        mtx = [
            "<div class='s7-wrap'><table class='s7'><tr><th style='width:158px'>视角 / 粮仓</th>"
            + "".join(f"<th>{cn_of[x]}<br><span class='note'>{psd_my} 季末结转</span></th>" for x in cols)
            + "</tr><tr><td class='s7-cty s7-cty-world'>🌍 世界<span class='s7-badge'>仅消费分母</span></td>",
            *(_render_cell(_mo_series(x, "World"), True, spark=True) for x in cols),
            "</tr><tr><td class='s7-cty s7-cty-agg'>全球(除中国)<span class='s7-badge'>可贸易</span></td>",
            *(_excn_cell(x) for x in cols),
            f"</tr><tr class='s7-grp'><td colspan='{1 + len(cols)}'>▼ 主要可贸易粮仓(分母=国内消费+出口)</td></tr>",
        ]
        for code, cn, badge in _GRAN_B:
            mtx.append(f"<tr><td class='s7-cty'>{cn}<span class='s7-badge'>{badge}</span></td>"
                       + "".join(_render_cell(_mo_series(x, code), False) for x in cols) + "</tr>")
        mtx.append(f"<tr class='s7-grp'><td colspan='{1 + len(cols)}'>▼ 政策市与战略缓冲池"
                   "(库存哲学不同于商业粮仓:受出口管制/收储政策主导,高库存≠国际可贸易余量)</td></tr>")
        for code, cn, badge in _GRAN_C:
            mtx.append(f"<tr><td class='s7-cty s7-cty-pol'>{cn}<span class='s7-badge'>{badge}</span></td>"
                       + "".join(_render_cell(_mo_series(x, code), False) for x in cols) + "</tr>")
        mtx.append(f"<tr class='s7-grp'><td colspan='{1 + len(cols)}'>▼ 棕榈油主产国(出口政策市;热带纯进口列已静音)</td></tr>")
        for code, cn, badge, allow in _GRAN_D:
            mtx.append(f"<tr><td class='s7-cty'>{cn}<span class='s7-badge'>{badge}</span></td>"
                       + "".join(_render_cell(_mo_series(x, code), False) if x in allow
                                 else "<td class='s7-na'>—</td>" for x in cols) + "</tr>")
        mtx.append("</table></div>")
        return psd_items, psd_my, psd_first, "".join(mtx)

    snap_dates = [r[0] for r in c.execute("SELECT DISTINCT snapshot_date FROM psd_vintage ORDER BY snapshot_date")]
    win = _wasde_window(cfg, snap_dates) if snap_dates else None
    sync = None
    if win and win["base"] and win["r"]:
        a_cur = _wasde_rel_avail(win["r"])
        a_next = _wasde_rel_avail(win["pending"]) if win["pending"] else None
        for s in snap_dates:
            if s < a_cur:
                continue
            if a_next and s >= a_next:
                break
            if c.execute(
                    "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity AND b.attribute=a.attribute "
                    "AND b.country=a.country AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.value <> b.value", (win["base"], s)).fetchone()[0]:
                sync = s
                break

    psd_live = _psd_view(None) if sync else None
    psd_items, psd_my, psd_first, mtx_html = _psd_view(sync)
    pend_n = (c.execute(
        "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
        "ON b.snapshot_date=? AND b.commodity=a.commodity AND b.attribute=a.attribute "
        "AND b.country=a.country AND b.marketing_year=a.marketing_year "
        "WHERE a.snapshot_date=? AND a.marketing_year=? "
        "AND a.value <> b.value AND ABS(a.value - b.value) >= ABS(b.value) * 0.001",
        (win["last"], sync, psd_my)).fetchone()[0] if (sync and win and psd_my) else 0)

    out = [
        "<h2 id='s6'>六、全球粮食供需与库存时钟</h2>"
        "<p class='note'>数据来源:USDA PSD。</p>"
        f"<p class='note'>数据窗口:{psd_first} 至 {psd_my} 营销年(WASDE 月度修订)。</p>",
        mtx_html,
        f"<p class='note'>各列={psd_my or '—'} 营销年季末结转——季末日期随国家而异,"
        "南半球(巴/阿/澳)错约半年,勿与北半球行比水平。"
        "格内:主数=<b>可撑月数</b>,「分位%」=自身历史分位,微柱=较上年增减"
        "(左<b>绿</b>=变薄·利多/右<b>红</b>=变厚·利空);红/橙格=分位告警,"
        "正常格静默,非主产格「—」。🌍世界行折线=全窗走势,分母=全球国内消费;"
        "「全球(除中国)」=剔国储后的可贸易缓冲。</p>",
    ]
    if sync and win:
        out.append(f"<p class='note'>本矩阵锚={win['v1']} 月 WASDE 定稿快照({sync});"
                   "其后的 PSD 滚动修订见下方对应节。</p>")

    # WASDE 修订考古
    if snap_dates:
        if win and win["base"]:
            v0l = f"{win['v0']} 月 WASDE" if win["v0"] else "归档前基线"
            out.append(f"<h3>WASDE 修订考古:{v0l} → {win['v1']} 月 WASDE 改了什么</h3>")
        elif win:
            out.append(f"<h3>WASDE 修订考古:待 {win['pending']} WASDE 开窗</h3>")
        else:
            out.append("<h3>WASDE 修订考古:待配置发布日历</h3>")
    if win and win["base"]:
        d0, d1 = win["base"], sync
        if d1 is None:
            out.append(
                f"<p class='note'>⏸ <b>月度修订幅度表:待数据</b>——<b>{win['v1']} 月 WASDE</b> "
                f"已于 {win['r']} 发布,发布前基线 {d0} 之后尚未检测到数值变更快照:PSD 接口随发布更新偶有延后"
                "(数小时至数日),每日 collect 检测到变更即追加当日快照,数值入档当天本表自动出现。</p>")
        else:
            v_cache = {d0: _load_cache(d0), d1: _load_cache(d1)}

            def _vat(cid, ct, attr, sd):
                return v_cache[sd].get(cid, {}).get(ct, {}).get(attr, {}).get(psd_my)

            def _dpct(a_, b_):
                return (100.0 * (b_ - a_) / a_) if (a_ is not None and b_ is not None and a_) else None

            def _rv(v, unit="", cap=3):
                if v is None:
                    return "—"
                for p in range(1, cap + 1):
                    if round(abs(v), p) >= 10 ** -p:
                        return f"{v:+.{p}f}{unit}"
                return "持平"

            def _mo_at(cid, ct, sd):
                ct_d = v_cache[sd].get(cid, {}).get(ct, {})
                st_ = ct_d.get("ending_stocks", {}).get(psd_my)
                cons_ = _psd_cons(ct_d, psd_my)
                return (12.0 * st_ / cons_) if (st_ is not None and cons_ is not None and cons_ > 0) else None

            rv_rows = ["<table><tr><th>品种</th><th>产量修订</th><th>期末库存修订</th>"
                       "<th>可撑月数修订</th><th>解读</th></tr>"]
            for cid, nm, ct in ([(it["id"], it["name"], "World") for it in psd_items]
                                + [("rice", "稻米(印度)", "India"), ("wheat", "小麦(印度)", "India")]):
                dp = _dpct(_vat(cid, ct, "production", d0), _vat(cid, ct, "production", d1))
                ds = _dpct(_vat(cid, ct, "ending_stocks", d0), _vat(cid, ct, "ending_stocks", d1))
                m0v, m1v = _mo_at(cid, ct, d0), _mo_at(cid, ct, d1)
                dm = (m1v - m0v) if (m0v is not None and m1v is not None) else None
                notes = []
                if ds is not None and abs(ds) >= 3:
                    notes.append("⚠️ 库存大修订")
                if dp is not None and abs(dp) >= 1:
                    notes.append("⚠️ 产量大修订")
                if ds is not None and abs(ds) < 1 and (dp is None or abs(dp) < 0.3):
                    notes.append("基本持平")
                rv_rows.append(
                    f"<tr><td>{nm}</td><td>{_rv(dp, '%')}</td><td>{_rv(ds, '%')}</td>"
                    f"<td>{_rv(dm, ' 月', cap=2)}</td><td class='note'>{'，'.join(notes) or '—'}</td></tr>")
            rv_rows.append("</table>")
            out.append("".join(rv_rows))
    elif snap_dates:
        if win is None:
            out.append("<p class='note'>⏸ <b>月度修订幅度表:待命</b>——config 缺 wasde_release_dates"
                       "(USDA 官方发布日历;每年 12 月补充次年日程)。</p>")
        else:
            if win["pending"]:
                stat = "已发布、待 PSD 数值入档" if win["pending"] <= today.isoformat() else "待发布"
                pend = f"下一版 {win['pending']} WASDE({stat})"
                nb = max((s for s in snap_dates if s < _wasde_rel_avail(win["pending"])), default=None)
            else:
                pend, nb = "日历已尽——请补次年发布日程(USDA 每年 12 月)", None
            out.append(
                f"<p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照({snap_dates[0]}→{snap_dates[-1]})"
                f"均在最近一次发布之后,无发布前基线可比;{pend}"
                + (f",发布前基线 {nb} 已在档" if nb else "")
                + "。数值变更快照入档当天本表自动出现;窗口锚定官方发布日历。</p>")

    # PSD 滚动修订
    if win and win["r"]:
        if not sync:
            out.append(f"<p class='note'>⏸ <b>PSD 滚动修订:待数据</b>——{win['v1']} 月 WASDE 定稿值尚未在 PSD 入库"
                       "(同步延后数小时至数日),定稿锚建立后本表自动出现。</p>")
        else:
            ptail = f"(待 {win['pending'][:7]} 月 WASDE 验证)" if win["pending"] else ""
            out.append(f"<h3>PSD 滚动修订:依据当前 PSD,较 {win['v1']} 月 WASDE 定稿{ptail}</h3>")
            com_cn = {it["id"]: it["name"] for it in psd_items}
            batches = []
            ss = [s for s in snap_dates if sync < s <= win["last"]]
            for idx, s in enumerate(ss):
                sp = sync if idx == 0 else ss[idx - 1]
                movers = c.execute(
                    "SELECT a.commodity, a.country, a.attribute, 100.0*(a.value-b.value)/b.value AS pct "
                    "FROM psd_vintage a JOIN psd_vintage b ON b.snapshot_date=? AND b.commodity=a.commodity "
                    "AND b.attribute=a.attribute AND b.country=a.country AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.marketing_year=? "
                    "AND a.attribute IN ('production','ending_stocks','imports','exports') AND b.value <> 0 "
                    "AND ABS(a.value-b.value) >= ABS(b.value)*(CASE WHEN a.country='World' THEN 0.03 ELSE 0.10 END) "
                    "ORDER BY (a.country<>'World'), ABS(a.value-b.value)/ABS(b.value) DESC LIMIT 12",
                    (sp, s, psd_my)).fetchall()
                n_all = c.execute(
                    "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity AND b.attribute=a.attribute "
                    "AND b.country=a.country AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.value <> b.value", (sp, s)).fetchone()[0]
                if movers:
                    by_com = {}
                    for com, ct, at, _ in movers:
                        by_com.setdefault(com, {}).setdefault(_CTY_CN.get(ct, ct), []).append(_ATTR_CN.get(at, at))
                    parts = [
                        f"{com_cn.get(k, k)}——" + "、".join(f"{ct}({'/'.join(ats)})" for ct, ats in v.items())
                        for k, v in by_com.items()]
                    batches.append(f"📄 {s}:" + ";".join(parts))
                elif n_all:
                    batches.append(f"📄 {s} 批次:仅历史营销年微调({n_all} 行)")
            out.append(f"<p class='note'>{'<br>'.join(batches)}</p>" if batches
                       else "<p class='note'>📋 当前 PSD 与定稿一致,无滚动修订。</p>")
            if psd_live and pend_n:
                out.append("<p class='note'>下表=同一矩阵,数据源切换为当前 PSD(数据库最新状态,含未发布修订):</p>")
                out.append(psd_live[3])
    else:
        out.append(f"<p class='note'>📅 WASDE 修订轨迹归档已启用(现有快照 {len(snap_dates)} 份)——"
                   "每月首采与数值变更自动追加;自第二份起此处显示<b>「月度修订幅度表」</b>。</p>")

    # USDA 官方报告（FAS circular）
    cir_all = c.execute("SELECT series, published FROM circular_issue ORDER BY published DESC, series").fetchall()
    out.append("<h3>USDA 官方报告(FAS circular)</h3>")
    if cir_all:
        cir_cut = (today - _td(days=7)).isoformat()
        latest = {}
        for s_, pub in cir_all:
            latest.setdefault(s_, pub)
        cir_rows = sorted(latest.items(), key=lambda kv: (kv[1] >= cir_cut, kv[1]), reverse=True)
        out.append("<table><tr><th>发布</th><th>系列</th><th>原文</th></tr>")
        for s_, pub in cir_rows:
            s_safe = re.sub(r"[^A-Za-z0-9_-]", "", str(s_))
            out.append(
                f"<tr><td class='note'>{_esc(pub)}{' 🆕' if pub >= cir_cut else ''}</td>"
                f"<td>{_esc(_CIR_CN.get(s_, s_))}</td>"
                f"<td><a href='https://apps.fas.usda.gov/psdonline/circulars/{s_safe}.pdf' "
                "target='_blank' rel='noopener noreferrer'>源站 PDF</a></td></tr>")
        out.append("</table><p class='note'>🆕=近 7 日新刊;每系列常驻一行最新刊;链接直达源站当前期"
                   "(同名 URL 每期覆盖,历史期不存档)。节奏:月刊族随每月 WASDE(10-12 日),糖报 5/11 月半年刊。</p>")
    else:
        out.append("<p class='note'>circular 归档待采集(src-usda collect_circulars)。</p>")
    return out, snap_dates, cir_all

