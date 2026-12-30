"""§五：对华粮食装船（ESR 签约 × FGIS 检验，聚焦大豆）。"""
from datetime import date as _date, timedelta as _td

from console_ui import _WT, _esc, _fig, _spark_line
from tp import indicators

# FGIS 品种英文名到中文映射（§五聚焦大豆）
FGIS_CN = {"SOYBEANS": "大豆"}


def _s5_spark(vals, width=76, height=26):
    """近 N 周净签约正负双向微柱：正=红柱向上(红涨)，负=洗船绿柱向下，零=灰点。"""
    n = len(vals)
    if not n:
        return ""
    mx = max((v for v in vals if v > 0), default=1.0) or 1.0
    mn = abs(min((v for v in vals if v < 0), default=0.0))
    if mn == 0 and max(vals) == 0:
        y0 = height // 2
    elif mn == 0:
        y0 = height - 4
    else:
        y0 = int(height * (1.0 - max(0.32, min(0.65, mn / (mx + mn)))))
    up, dn = max(y0 - 2, 4), max(height - y0 - 2, 4)
    step = width // n
    bw = max(step - 3, 4)
    el = [f'<line x1="0" y1="{y0}" x2="{width}" y2="{y0}" '
          'stroke="#cbd5e1" stroke-width="1" stroke-dasharray="2,1"/>']
    for i, v in enumerate(vals):
        x = i * step + 2
        last = i == n - 1
        if v > 0:
            h = max(2, int(v / mx * up))
            col = "#b91c1c" if last else ("#ef4444" if v > mx * 0.6 else "#fca5a5")
            el.append(f'<rect x="{x}" y="{y0 - h}" width="{bw + (1 if last else 0)}"'
                      f' height="{h}" fill="{col}" rx="1"/>')
        elif v < 0:
            h = max(4, int(abs(v) / max(mn, 1e-9) * dn))
            col = "#15803d" if last else "#4ade80"
            el.append(f'<rect x="{x}" y="{y0}" width="{bw + (1 if last else 0)}"'
                      f' height="{h}" fill="{col}" rx="1"/>')
        else:
            el.append(f'<circle cx="{x + bw // 2}" cy="{y0}" '
                      f'r="{2.5 if last else 1.8}" '
                      f'fill="{"#94a3b8" if last else "#cbd5e1"}"/>')
    return (f'<svg width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" style="flex-shrink:0;">'
            + "".join(el) + "</svg>")


def _midrank_pct(cur, dist):
    """中秩分位（并列计半）：返回 0~100 浮点分位，样本 <3 返回 None。"""
    if len(dist) < 3:
        return None
    return 100.0 * (sum(1 for v in dist if v < cur) + 0.5 * sum(1 for v in dist if v == cur)) / len(dist)


def _esr_latest_week(c):
    return c.execute("SELECT market_year, week_end FROM esr_weekly ORDER BY week_end DESC LIMIT 1").fetchone()


def _esr_season_pct(c, cc):
    """营销年 9/1 至最新周的对华累计净签约在历史同进度累计中的中秩分位(int | None)。"""
    g = _esr_latest_week(c)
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
    pct = _midrank_pct(_cum(my_cur)[0], dist)
    return round(pct) if pct is not None else None


def _esr_win4(c, cc):
    """近 4 周对华净签约历史同窗分位（day-of-season 中心化 28 天窗、中秩分位与量级门槛）。"""
    rows = c.execute(
        "SELECT market_year, week_end, net_sales FROM esr_weekly WHERE commodity_code=? "
        "AND country_code=5700 ORDER BY week_end", (cc,)).fetchall()
    g = _esr_latest_week(c)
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
    gate = 25e4 if cc == 801 else 0
    base = []
    for (m,) in c.execute(
            "SELECT DISTINCT market_year FROM esr_weekly WHERE commodity_code=? AND market_year<? "
            "ORDER BY market_year", (cc, my_cur)).fetchall():
        mx = c.execute("SELECT MAX(week_end) FROM esr_weekly WHERE market_year=?", (m,)).fetchone()[0]
        if mx and (_date.fromisoformat(mx) - start_of(m)).days >= D:
            dh = min(D, 361)
            base.append(sum(_win(m, dh - 25, dh + 3)))
    pct = _midrank_pct(s_cur, base)
    if pct is None:
        return None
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
        # 一对一最近周配对(±6 天，严禁多周重复命中同一历史行或早偏 2 周)
        row_ords = [(_date.fromisoformat(x).toordinal(), t) for x, t in rows]
        w4_ords = [_date.fromisoformat(w).toordinal() - 364 for w, _ in w4]
        pairs = sorted(
            (abs(xo - tgt), wi, xi)
            for wi, tgt in enumerate(w4_ords)
            for xi, (xo, _) in enumerate(row_ords)
            if abs(xo - tgt) <= 6
        )
        used_w, used_x, ly4 = set(), set(), 0.0
        for _, wi, xi in pairs:
            if wi not in used_w and xi not in used_x:
                used_w.add(wi)
                used_x.add(xi)
                ly4 += row_ords[xi][1]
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
            continue
        hist_by_w = {d: (n, o) for d, n, o in hist}
        w = esr_grid[-1] if esr_grid else hist[-1][0]
        if w in hist_by_w:
            ns, out_v = hist_by_w[w]
        else:
            # 全球 ESR 已发新周但缺 5700 行 = 当周对华零活动（无新签约且无在手订单）
            ns, out_v = 0.0, 0.0
        unk = c.execute(
            "SELECT outstanding FROM esr_weekly WHERE commodity_code=? AND country_code=9990 AND week_end=?",
            (cc, w)).fetchone()
        unk_out = unk[0] if unk else 0
        tail4 = esr_grid[-4:] if esr_grid else [d for d, _, _ in hist[-4:]]
        tail8 = esr_grid[-8:] if esr_grid else [d for d, _, _ in hist[-8:]]
        net4 = sum((hist_by_w.get(d, (0.0, 0.0))[0] or 0.0) for d in tail4)
        esr_data[fg_name] = dict(
            cc=cc, cn=cn, ns=ns or 0, net4=net4, out=out_v or 0,
            ns8=[(d, (hist_by_w.get(d, (0.0, 0.0))[0] or 0.0)) for d in tail8],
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
        elif "单腿异常" in lite:
            sub = "签约断流" if ri.get("fric") else "检验偏低"
            parts.append(f"🟡 {e['cn']}单腿异常({sub})")
        elif (e["ns"] or 0) < 0:
            parts.append(f"{e['cn']}洗船 {e['ns'] / _WT:+.1f} 万吨")
        elif "正常" in lite and ri.get("net4"):
            parts.append(f"{e['cn']}采购正常(近4周 {ri['net4'] / _WT:+,.0f} 万吨)")
    banner_cls = "s5-banner--alert" if alert else ("s5-banner--surge" if not parts else "")
    out.append(
        f'<div class="s5-banner {banner_cls}">'
        f'<div class="s5-verdict"><span>⚡ 3秒结论:</span>'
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
        chain = ('<span class="s5-pill s5-pill--cancel">双腿停流</span>' if (fric and fbad) else
                 '<span class="s5-pill s5-pill--warn">签约断流</span>' if fric else
                 '<span class="s5-pill s5-pill--warn">存量消耗</span>' if fbad else
                 '<span class="s5-pill s5-pill--ok">双腿顺畅</span>')
        ns8 = [v / _WT for _, v in e["ns8"]]
        ns_cls = "s5-neg" if (e["ns"] or 0) < 0 else ("s5-pos" if (e["ns"] or 0) > 0 else "s5-zero")
        w4 = e.get("win4")
        if w4 and w4["sum"] > 0:
            w4note = (f"<span class='note'>近4周净 {w4['sum'] / _WT:+,.1f} 万吨 · "
                      f"同窗 {w4['pct']:.0f}%·{w4['word']}"
                      + ("⚡同窗最高" if w4["top"] else "") + "</span>")
        elif w4:
            w4note = f"<span class='note'>近4周净 {w4['sum'] / _WT:+,.1f} 万吨·{w4['word']}</span>"
        else:
            w4note = f"<span class='note'>近4周净 {e['net4'] / _WT:+,.1f} 万吨</span>"
        pbar = (f"<br><span class='note'>同季 {ps}%<span class='s5-pbar'>"
                f"<i class='{'low' if ps <= 30 else 'high' if ps >= 70 else ''}' style='width:{ps}%;'></i>"
                f"</span></span>" if ps is not None else "<br><span class='note'>—</span>")
        mtx.append(
            f"<tr><td><b>{cn}</b><br><span class='s5-pill s5-pill--{pillc}'>{lite}</span></td>"
            f"<td><div class='s5-flex'><b class='{ns_cls}'>{e['ns'] / _WT:+,.1f}</b>"
            f"{_s5_spark(ns8)}</div>{w4note}</td>"
            f"<td>{e['out'] / _WT:,.1f} 万吨{pbar}</td>"
            f"<td><div class='s5-flex'><div><b>{last_fg / _WT:,.1f}</b> 万吨/周<br>"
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
        for w_end, ns, out_v, nmo in wk:
            wk_rows.append(
                f"<tr><td class='note'>{_esc(w_end)}</td><td><b>{e['cn']}</b></td>"
                f"<td class='{'s5-neg' if (ns or 0) < 0 else 's5-pos' if ns else 's5-zero'}'>{(ns or 0) / _WT:+,.1f}</td>"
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

    # L2 抽屉 3: 序列图（任一腿有图均纳入展示，杜绝磁盘孤立 SVG）
    esr_fig_grains = {fg_g for fg_g, _ in esr_figs}
    fig_order = list(dict.fromkeys(
        [g for g, _ in ordered if g in fg_by_g or g in esr_fig_grains]
        + [g for g in fg_by_g if g not in esr_data]
    ))
    all_figs = []
    for g in fig_order:
        if g in fg_by_g:
            all_figs.append(fg_by_g[g][4])
        all_figs.extend(fig for fg_g, fig in esr_figs if fg_g == g)
    if all_figs:
        tagline = " · ".join(
            f"{(esr_data[g]['cn'] if g in esr_data else FGIS_CN.get(g, g))} "
            f"{radar_info.get(esr_data[g]['cn'] if g in esr_data else FGIS_CN.get(g, g), {}).get('light', '—')}"
            for g in fig_order)
        out.append(
            f"<details><summary>📊 {len(all_figs)} 张对华采购序列图"
            f"(异常在前,标题带状态;检验/在手/净签约 × 全史+近 6 月放大,4 周均线)——{tagline}</summary>"
            + "".join(all_figs) + "</details>")
    return out, esr_hi, fg_hi
