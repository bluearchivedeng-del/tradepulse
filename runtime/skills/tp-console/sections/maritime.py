"""§一~§四：海峡通行与航贸运价、中国港口地域观察、国别月度物量与异常聚焦。"""
from datetime import timedelta as _td

from tp import indicators, portwatch
from console_ui import _IMF_START, _WT, _fig, _reg, _stats_note

_FREIGHT_META = (
    ("BDTI", "原油轮运价指数 BDTI",
     "波罗的海原油轮即期运价加权(点);与海峡油轮通行并读的运价对照——通行塌而本值极端高≈真实断流/绕行"),
    ("BCTI", "成品油轮运价指数 BCTI", "成品油(汽油/柴油等白油)轮即期运价加权(点)"),
    ("BSI", "超灵便型干散船运价指数 BSI", "粮食海运主力船型之一(点);粮运研判优先本列与 BCI"),
    ("BCI", "好望角型干散船运价指数 BCI", "大宗干散(铁矿/煤炭为主兼粮食,点);读数多由矿煤驱动"),
    ("BDI", "干散货综合运价指数 BDI", "全船型加权(点);含铁矿权重大,粮价运价研判勿单独依赖"),
)

_REGION_KEY = {
    "环渤海": "bohai", "长三角": "yangtze", "东南沿海": "seast",
    "珠三角": "prd", "西南沿海": "swest",
}

_TN_DRY_MIXED = frozenset({"CHN", "BRA", "AUS", "IDN", "RUS", "JPN", "KOR", "IND"})

def _render_chokepoints_and_freight(c, cfg, cp_min, cp_edge, zoom6, anomalies):
    """§一、海峡日度通行与航贸运价参考。"""
    out = [
        "<h2 id='s1'>一、海峡日度通行</h2>"
        "<p class='note'>通行读数与下方航贸运价并读:通行塌而运价平稳≈AIS 遥测失真;"
        "通行塌而运价极端高≈真实断流/绕行。</p>",
        "<p class='note'>数据来源:IMF PortWatch。</p>"
        f"<p class='note'>数据窗口:{cp_min} 至 {cp_edge}。</p>",
    ]
    for cp in cfg["chokepoints"]:
        chips, figs = [], []
        for metric, cn in (("n_tanker", "油轮"), ("n_dry_bulk", "干散货"), ("n_container", "集装箱")):
            rows = c.execute(
                f"SELECT date, {metric} FROM chokepoints_daily "
                f"WHERE portname=? AND {metric} IS NOT NULL", (cp["name"],)).fetchall()
            st = indicators.stats(rows)
            chips.append(f"{cn} {st.get('status', '')}")
            t = f"{cp['label']} · {cn}通行"
            fig = _fig(rows, t, f"cp_{cp['name'].split()[0].lower()}_{metric}.svg",
                       _stats_note(st, " 艘/日"), zoom_cutoff=zoom6, zoom_label="6月")
            figs.append(fig)
            _reg(anomalies, "海峡通行", f"IMF {cp['label']} · {cn}通行", st, fig)
        out.append(f"<h3 class='grp'>{cp['label']} <span class='note'>{' ｜ '.join(chips)}</span></h3>")
        out.append(f"<details><summary>📊 {cp['label']}图表(干散货/油轮/集装箱 × 全史+近6月)</summary>"
                   + "".join(figs) + "</details>")

    fr_chips, fr_figs = [], []
    for fid, ftile, fnote in _FREIGHT_META:
        frows = c.execute(
            "SELECT date, value FROM freight_daily WHERE index_id=? AND value IS NOT NULL "
            "AND date>=? ORDER BY date", (fid, _IMF_START)).fetchall()
        fst = indicators.stats(frows)
        fr_chips.append(f"{fid} {fst.get('status', '')}")
        if frows:
            fnote = f"{_IMF_START} 起(与海峡 AIS 同窗);最新 {frows[-1][1]:.0f}({frows[-1][0]})。" + fnote
        fr_figs.append(_fig(frows, f"航贸运价 · {ftile}", f"fr_{fid.lower()}.svg",
                            fnote, zoom_cutoff=zoom6, zoom_label="6月"))
    out.append(f"<h3 class='grp'>航贸运价参考 <span class='note'>{' ｜ '.join(fr_chips)}</span></h3>")
    out.append("<p class='note'>数据来源:新浪财经宏观库(波罗的海指数族转载);指数点口径,7 日均线;"
               "图窗 2019 起(与海峡 AIS 同基期),全史数据见 data/freight_daily.csv。</p>"
               "<details><summary>📊 航贸运价图表(油轮双指数+干散三兄弟 × 2019起+近6月)</summary>"
               + "".join(fr_figs) + "</details>")
    return out


def _render_ports(conn, c, cfg, today, pt_min, pt_edge, zoom6):
    """§二、中国港口地域观察。"""
    cn_ports = [p for p in cfg["ports"] if p.get("region")]
    by_region = {}
    for p in cn_ports:
        by_region.setdefault(p["region"], []).append(p)
    if not conn.execute("SELECT COUNT(*) FROM ports_meta").fetchone()[0]:
        try:
            portwatch.collect_ports_meta(conn)
        except Exception:  # noqa: BLE001 离线或空库渲染时不因静态表拉取失败而崩溃
            pass
    cov = conn.execute(
        "SELECT COUNT(*), SUM(share_country_maritime_import), "
        "SUM(share_country_maritime_export) FROM ports_meta WHERE portid IN "
        f"({','.join('?' * len(cn_ports))})", [p["id"] for p in cn_ports]).fetchone()
    out = [
        "<h2 id='s2'>二、中国港口地域观察</h2>"
        "<p>干散货吞吐与集装箱挂靠按五沿海区域聚合(国内沿海转运 + 跨境贸易)。</p>"
        "<p class='note'>数据来源:IMF PortWatch。</p>"
        f"<p class='note'>数据窗口:{pt_min} 至 {pt_edge}。</p>"
        f"<p class='note'>监控覆盖:{cov[0]} 港,占中国海运进口 "
        f"{indicators.fmt(cov[1], 1, '%')} / 出口 "
        f"{indicators.fmt(cov[2], 1, '%')}(IMF 静态份额)。</p>",
    ]
    prof_since = (today - _td(days=365)).isoformat()
    reg_list = []
    for region, plist in by_region.items():
        ids = [p["id"] for p in plist]
        fm = ",".join("?" * len(ids))
        day_d, day_b, day_c = {}, {}, {}
        pr_tot = pr_box = pr_dry = pr_tnk = 0
        by_port = {p["id"]: ([], [], []) for p in plist}
        for pid, d, pc, pcb, pcd, pct_, ed, idr in c.execute(
                "SELECT portid, date, portcalls, portcalls_container, "
                "portcalls_dry_bulk, portcalls_tanker, exports_dry_bulk, imports_dry_bulk "
                f"FROM ports_daily WHERE portid IN ({fm})", (*ids,)):
            bp = by_port[pid]
            if pc is not None:
                day_c[d] = day_c.get(d, 0) + pc
                bp[0].append((d, pc))
                if d >= prof_since:
                    pr_tot += pc
                    pr_box += pcb or 0
                    pr_dry += pcd or 0
                    pr_tnk += pct_ or 0
            if ed is not None and idr is not None:
                v_dry = ed + idr
                day_d[d] = day_d.get(d, 0.0) + v_dry
                bp[1].append((d, v_dry))
            if pcb is not None:
                day_b[d] = day_b.get(d, 0) + pcb
                bp[2].append((d, pcb))
        rows_d, rows_b, rows_c = list(day_d.items()), list(day_b.items()), list(day_c.items())
        reg_list.append((region, plist, rows_d, rows_b, rows_c,
                         indicators.stats(rows_d, seasonal=True),
                         indicators.stats(rows_b, seasonal=True),
                         indicators.stats(rows_c, seasonal=True),
                         (pr_tot, pr_box, pr_dry, pr_tnk), by_port))
    reg_list.sort(key=lambda x: -abs((x[5]["pct"] if x[5].get("pct") is not None else 50) - 50))
    for region, plist, rows_d, rows_b, rows_c, st_d, st_b, st_c, pr, by_port in reg_list:
        key = _REGION_KEY.get(region, "unloc")
        out.append(f"<h3 class='grp'>{region} <span class='note'>"
                   f"{len(plist)} 港 ｜ 干散货吞吐 {st_d.get('status', '⏳回填中')}"
                   f" ｜ 集装箱 {st_b.get('status', '⏳回填中')}"
                   f" ｜ 总挂靠 {st_c.get('status', '⏳回填中')}</span></h3>")
        if pr[0]:
            ng = sum(1 for q in plist if q.get("grain"))
            pd_ = round(100 * pr[2] / pr[0])
            pb_ = round(100 * pr[1] / pr[0])
            pt_ = round(100 * pr[3] / pr[0])
            out.append(
                "<p class='note'>挂靠构成(近12月):干散货船 "
                f"{pd_}% · 集装箱船 {pb_}% · 油轮 {pt_}% · "
                f"其他 {100 - pd_ - pb_ - pt_}%(滚装/杂货等)"
                + (f" · 🌾 核心粮港 {ng}" if ng else "") + "</p>")
        fig_d = _fig(rows_d, f"中国{region} · 干散货吞吐({len(plist)} 港合计)",
                     f"cn_{key}_dry.svg",
                     "国内沿海转运 + 跨境贸易 ｜ " + _stats_note(st_d, " 吨/日"),
                     zoom_cutoff=zoom6, zoom_label="6月")
        fig_b = _fig(rows_b, f"中国{region} · 集装箱挂靠({len(plist)} 港合计)",
                     f"cn_{key}_box.svg",
                     "区域监控港集装箱船挂靠合计(船次,非箱量) ｜ " + _stats_note(st_b, " 艘/日"),
                     zoom_cutoff=zoom6, zoom_label="6月")
        tbl = ["<table><tr><th>港口</th><th>角色</th><th>挂靠分位</th>"
               "<th>干散货分位</th><th>集装箱分位</th></tr>"]
        for p in sorted(plist, key=lambda q: (not q.get("grain"), q["label"])):
            cells = []
            for rr in by_port[p["id"]]:
                s = indicators.stats(rr, seasonal=True)
                cells.append(f"{indicators.fmt(s.get('pct'), 0, '%')} {s.get('status', '')}"
                             if s.get("pct") is not None else "⏳回填中")
            tbl.append(f"<tr><td>{'🌾 ' if p.get('grain') else ''}{p['label']}({p['name']})</td>"
                       f"<td>{p.get('role', '—')}</td>"
                       f"<td>{cells[0]}</td><td>{cells[1]}</td><td>{cells[2]}</td></tr>")
        tbl.append("</table>")
        out.append("<details><summary>📊 图表与分港明细(干散货/集装箱 × 全史+近6月;分港三分位表)</summary>"
                   + fig_d + fig_b + "".join(tbl) + "</details>")
    return out


def _render_tradenow(c, cfg, tn_min, tn_max, zoom6m, anomalies):
    """§三、国别月度物量（TradeNow）。"""
    out = [
        "<h2 id='s3'>三、国别月度物量</h2>"
        "<p class='note'>数据来源:IMF PortWatch。</p>"
        f"<p class='note'>数据窗口:{tn_min} 至 {tn_max}。</p>",
    ]
    tn_figs = []
    for e in cfg.get("tradenow", []):
        rows = c.execute("SELECT date, value FROM wto_monthly WHERE series_id=?", (e["id"],)).fetchall()
        s = indicators.stats(rows, window=3, seasonal=True)
        t = f"TradeNow · {e['label']}"
        fig = _fig(rows, t, f"tn_{e['id']}.svg", _stats_note(s, " 吨/月"),
                   zoom_cutoff=zoom6m, zoom_label="6月", ma_window=3)
        tn_figs.append((t, s, fig))
        mixed = e.get("iso3") in _TN_DRY_MIXED and "_dry" in e.get("metric", "")
        _reg(anomalies, "国家信号·贸易量", t, s, fig, pri=1 if mixed else 0)
    wt = lambda v: indicators.fmt(v / _WT, 1) if v is not None else "—"  # noqa: E731
    tbl = ["<table><tr><th>序列</th><th>最新月</th><th>月度(万吨)</th>"
           "<th>近3月均(万吨)</th><th>同月分位</th><th>同比</th><th>状态</th></tr>"]
    for t, s, _ in sorted(tn_figs, key=lambda x: -abs((x[1]["pct"] if x[1].get("pct") is not None else 50) - 50)):
        tbl.append(
            f"<tr><td>{t.replace('TradeNow · ', '')}</td>"
            f"<td>{s.get('latest_date') or '—'}</td>"
            f"<td>{wt(s.get('latest_value'))}</td><td>{wt(s.get('mean7'))}</td>"
            f"<td>{indicators.fmt(s.get('pct'), 0, '%')}</td>"
            f"<td>{indicators.fmt_yoy(s.get('yoy'))}</td>"
            f"<td>{s.get('status', '—')}</td></tr>")
    tbl.append("</table>")
    out.append("".join(tbl))
    out.append(f"<details><summary>📊 {len(tn_figs)} 张序列图(全史曲线 + 近 6 个月放大,蓝粗线为 3 月均线)</summary>"
               + "".join(fig for _, _, fig in tn_figs) + "</details>")
    return out


def _render_anomalies(cp_min, cp_edge, tn_min, tn_max, anomalies):
    """§四、异常聚焦。"""
    def _nature(st):
        yoy = st.get("yoy")
        if yoy is None:
            return "—"
        return f"⚡ 同比大{'增' if yoy > 0 else '减'}" if abs(yoy) >= 10 else "趋势延续"

    anomalies.sort(key=lambda a: (a["pri"], 0 if abs(a["st"].get("yoy") or 0) >= 10 else 1, a["dev"]))
    tn_anoms = [a for a in anomalies if a["cat"].startswith("国家信号")]
    cp_anoms = [a for a in anomalies if a["cat"] == "海峡通行"]
    out = [
        "<h2 id='anomaly'>四、异常聚焦</h2>"
        "<p class='note'>数据来源:§一/§三 注册的极端序列(仅🔴,生成时现算)。</p>"
        f"<p class='note'>数据窗口:海峡 {cp_min} 至 {cp_edge} · 物量 {tn_min} 至 {tn_max}。</p>",
        "<table><tr><th>类别</th><th>状态</th><th>趋势性质</th><th>序列</th>"
        "<th>最新日</th><th>分位</th><th>同比</th></tr>",
    ]
    for a in tn_anoms + cp_anoms:
        st = a["st"]
        out.append(
            f"<tr><td>{a['cat']}</td><td>{st.get('status', '')}</td>"
            f"<td>{_nature(st)}</td><td>{a['title']}</td>"
            f"<td>{st.get('latest_date') or '—'}</td>"
            f"<td>{indicators.fmt(st.get('pct'), 0, '%')}</td>"
            f"<td>{indicators.fmt_yoy(st.get('yoy'))}</td></tr>")
    out.append("</table>")
    for a in tn_anoms + cp_anoms:
        out.append(f"<details><summary>{a['st'].get('status', '')} {a['cat']} ｜ {a['title']}</summary>"
                   + a["fig"] + "</details>")
    return out, tn_anoms, cp_anoms

