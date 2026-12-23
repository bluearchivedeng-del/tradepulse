"""§六：全球粮食供需与库存时钟（USDA PSD + WASDE 修订考古 + 滚动修订 + FAS circular）。"""
from datetime import date as _date, timedelta as _td
import re

from console_ui import _esc, _spark_line
from tp import indicators

_GRAN_B = (
    ("United States", "美国", "玉米·大豆"), ("Brazil", "巴西", "大豆·食糖"),
    ("Argentina", "阿根廷", "大豆·玉米"), ("European Union", "欧盟", "小麦主产"),
    ("Russia", "俄罗斯", "小麦出口锚"), ("Ukraine", "乌克兰", "小麦·玉米"),
    ("Australia", "澳大利亚", "小麦出口"),
)
_GRAN_C = (("India", "印度", "政策市"), ("China", "中国", "国储池"))
_GRAN_D = (
    ("Indonesia", "印尼", "棕榈主产", frozenset({"palmoil", "rice", "sugar"})),
    ("Malaysia", "马来西亚", "棕榈主产", frozenset({"palmoil"})),
)

_ATTR_CN = {"production": "产量", "ending_stocks": "库存", "imports": "进口", "exports": "出口"}
_CTY_CN = {
    "World": "世界", "China": "中国", "United States": "美国", "Brazil": "巴西",
    "India": "印度", "European Union": "欧盟", "Russia": "俄罗斯", "Ukraine": "乌克兰",
    "Australia": "澳大利亚", "Argentina": "阿根廷", "Indonesia": "印尼", "Malaysia": "马来西亚",
    "Thailand": "泰国", "Vietnam": "越南", "Pakistan": "巴基斯坦", "Turkey": "土耳其",
    "Mexico": "墨西哥", "Canada": "加拿大", "Japan": "日本", "South Korea": "韩国",
    "Egypt": "埃及", "Iran": "伊朗", "Nigeria": "尼日利亚", "Bangladesh": "孟加拉国",
    "Philippines": "菲律宾", "Algeria": "阿尔及利亚",
}
_CIR_CN = {
    "grain": "谷物业(麦/玉米/稻米/大麦)",
    "oilseeds": "油籽业(大豆/棕榈油)",
    "sugar": "食糖(半年刊)",
}


def _psd_cons(d, my):
    """优先取官方 domestic_consumption，缺失时按总供给−出口−期末库存计算。"""
    v = d.get("domestic_consumption", {}).get(my)
    if v is not None:
        return v
    try:
        return d["total_supply"][my] - d["exports"][my] - d["ending_stocks"][my]
    except (KeyError, TypeError):
        return None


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


def _load_psd_cache(c, snap):
    cache = {}
    q = (c.execute("SELECT commodity, country, attribute, marketing_year, value "
                   "FROM psd_vintage WHERE snapshot_date=?", (snap,)) if snap
         else c.execute("SELECT commodity, country, attribute, marketing_year, value FROM psd_annual"))
    for com, ct, attr, my, val in q:
        cache.setdefault(com, {}).setdefault(ct, {}).setdefault(attr, {})[my] = val
    return cache


def _s6_lit(pct, d, pct_only):
    if pct is None or (not pct_only and not (d is not None and d <= -0.3)):
        return None
    return "red" if pct <= 15 else ("org" if pct <= 35 else None)


def _s6_cell(m, d, pct, pct_only, mid=""):
    if d is not None and abs(d) < 0.05:
        d = 0.0
    lit = _s6_lit(pct, d, pct_only)
    if m is None:
        return "<td class='s6-na'>—</td>"
    cls = f" s6-cell-{lit}" if lit else ""
    ptg = (f"<span class='s6-ptg{f' s6-ptg-{lit}' if lit else ''}'>分位{pct:.0f}%</span>"
           if pct is not None else "")
    bar = dtxt = ""
    if d is not None:
        if d < 0:
            bar = f"<div class='s6-bar-neg' style='width:{min(-d * 24.0, 48.0):.0f}%'></div>"
            tc = "s6-dt-neg"
        elif d > 0:
            bar = f"<div class='s6-bar-pos' style='width:{min(d * 24.0, 48.0):.0f}%'></div>"
            tc = "s6-dt-pos"
        else:
            tc = "s6-dt-0"
        dtxt = f"<span class='s6-dt {tc}'>{d:+.1f}月</span>"
    return (f"<td class='s6-cell{cls}'><div class='s6-top'><span class='s6-val'>{m:.1f}"
            f"<span class='s6-unit'>月</span></span>{ptg}</div>{mid}"
            f"<div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div>"
            f"{bar}</div>{dtxt}</div></td>")


def _excn_series(cache, com):
    """全球(除中国)可用月数：分子=世界库存−中国库存，分母=世界国内消费−中国国内消费（不重复计出口）。"""
    w_d = cache.get(com, {}).get("World", {})
    cn_d = cache.get(com, {}).get("China", {})
    st_d, st_cn = w_d.get("ending_stocks", {}), cn_d.get("ending_stocks", {})
    out_s = []
    for my in sorted(st_d):
        w_cons = _psd_cons(w_d, my)
        cn_cons = _psd_cons(cn_d, my) or 0.0
        if st_d.get(my) is None or w_cons is None:
            continue
        try:
            num = st_d[my] - (st_cn.get(my) or 0.0)
            den = w_cons - cn_cons
            if den > 0 and num >= 0:
                out_s.append((my, 12.0 * num / den))
        except TypeError:
            pass
    return out_s


def _mo_series(cache, com, ct):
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


def _render_psd_cell(pairs, pct_only, spark=False):
    if not pairs:
        return _s6_cell(None, None, None, pct_only)
    ms = [v for _, v in pairs]
    m, d = ms[-1], (ms[-1] - ms[-2] if len(ms) > 1 else None)
    pct = indicators.percentile_of(m, ms[:-1]) if len(ms) >= 6 else None
    mid = ""
    if spark and len(ms) >= 4:
        lit = _s6_lit(pct, d, True)
        col = ("#dc2626" if lit == "red" else "#d97706" if lit == "org"
               else "#10b981" if (pct is not None and pct >= 80) else "#64748b")
        mid = f"<div class='s6-spark'>{_spark_line(ms, w=100, h=24, stroke=col, dot=True)}</div>"
    return _s6_cell(m, d, pct, pct_only, mid)


def _render_excn_cell(it):
    m, hist, pct = it["excn"], it["excn_hist"], it["excn_pct"]
    if m is None or not hist:
        return _s6_cell(None, None, None, True)
    return _s6_cell(m, (hist[-1] - hist[-2] if len(hist) > 1 else None), pct, True)


def _build_psd_view(c, cfg, snap):
    cache = _load_psd_cache(c, snap)
    psd_items = []
    for e in cfg.get("psd", []):
        wser = _mo_series(cache, e["id"], "World")
        if not wser:
            continue
        my = wser[-1][0]
        excn_pairs = _excn_series(cache, e["id"])
        excn_hist = [v for _, v in excn_pairs]
        excn_m = dict(excn_pairs).get(my)
        excn_prior = [v for m_y, v in excn_pairs if m_y != my]
        psd_items.append({
            "id": e["id"], "name": e["name"], "my": my, "first_my": wser[0][0],
            "excn": excn_m, "excn_hist": excn_hist,
            "excn_pct": (indicators.percentile_of(excn_m, excn_prior)
                         if excn_m is not None and len(excn_hist) >= 6 else None),
        })
    psd_my = max((it["my"] for it in psd_items), default=None)
    psd_first = min((it["first_my"] for it in psd_items), default="—")
    by_id = {it["id"]: it for it in psd_items}
    cols = [e["id"] for e in cfg.get("psd", []) if e["id"] in by_id]
    cn_of = {x: by_id[x]["name"] for x in cols}

    mtx = [
        "<div class='s6-wrap'><table class='s6'><tr><th style='width:158px'>视角 / 粮仓</th>"
        + "".join(f"<th>{_esc(cn_of[x])}<br><span class='note'>{_esc(psd_my or '—')} 季末结转</span></th>" for x in cols)
        + "</tr><tr><td class='s6-cty s6-cty-world'>🌍 世界<span class='s6-badge'>仅消费分母</span></td>",
        *(_render_psd_cell(_mo_series(cache, x, "World"), True, spark=True) for x in cols),
        "</tr><tr><td class='s6-cty s6-cty-agg'>全球(除中国)<span class='s6-badge'>可贸易</span></td>",
        *(_render_excn_cell(by_id[x]) for x in cols),
        f"</tr><tr class='s6-grp'><td colspan='{1 + len(cols)}'>▼ 主要可贸易粮仓(分母=国内消费+出口)</td></tr>",
    ]
    for code, cn, badge in _GRAN_B:
        mtx.append(f"<tr><td class='s6-cty'>{cn}<span class='s6-badge'>{badge}</span></td>"
                   + "".join(_render_psd_cell(_mo_series(cache, x, code), False) for x in cols) + "</tr>")
    mtx.append(f"<tr class='s6-grp'><td colspan='{1 + len(cols)}'>▼ 政策市与战略缓冲池"
               "(库存哲学不同于商业粮仓:受出口管制/收储政策主导,高库存≠国际可贸易余量)</td></tr>")
    for code, cn, badge in _GRAN_C:
        mtx.append(f"<tr><td class='s6-cty s6-cty-pol'>{cn}<span class='s6-badge'>{badge}</span></td>"
                   + "".join(_render_psd_cell(_mo_series(cache, x, code), False) for x in cols) + "</tr>")
    mtx.append(f"<tr class='s6-grp'><td colspan='{1 + len(cols)}'>▼ 棕榈油主产国(出口政策市;热带纯进口列已静音)</td></tr>")
    for code, cn, badge, allow in _GRAN_D:
        mtx.append(f"<tr><td class='s6-cty'>{cn}<span class='s6-badge'>{badge}</span></td>"
                   + "".join(_render_psd_cell(_mo_series(cache, x, code), False) if x in allow
                             else "<td class='s6-na'>—</td>" for x in cols) + "</tr>")
    mtx.append("</table></div>")
    return psd_items, psd_my, psd_first, "".join(mtx)


def _vintage_diff_count(c, d_new, d_old, *, marketing_year=None, min_rel_diff=0.0):
    sql = (
        "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
        "ON b.snapshot_date=? AND b.commodity=a.commodity AND b.attribute=a.attribute "
        "AND b.country=a.country AND b.marketing_year=a.marketing_year "
        "WHERE a.snapshot_date=? AND a.value <> b.value"
    )
    params = [d_old, d_new]
    if marketing_year is not None:
        sql += " AND a.marketing_year=?"
        params.append(marketing_year)
    if min_rel_diff > 0:
        sql += " AND ABS(a.value - b.value) >= ABS(b.value) * ?"
        params.append(min_rel_diff)
    return c.execute(sql, params).fetchone()[0]


def _dpct(a_, b_):
    return (100.0 * (b_ - a_) / a_) if (a_ is not None and b_ is not None and a_) else None


def _fmt_rev(v, unit="", cap=3):
    if v is None:
        return "—"
    for p in range(1, cap + 1):
        if round(abs(v), p) >= 10 ** -p:
            return f"{v:+.{p}f}{unit}"
    return "持平"


def _mo_at(cache, cid, ct, my):
    ct_d = cache.get(cid, {}).get(ct, {})
    st_ = ct_d.get("ending_stocks", {}).get(my)
    cons_ = _psd_cons(ct_d, my)
    return (12.0 * st_ / cons_) if (st_ is not None and cons_ is not None and cons_ > 0) else None


def _render_wasde_archaeology(c, snap_dates, win, sync, psd_items, psd_my, today):
    out = []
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
                f"<p class='note'>⏸ <b>月度修订幅度表:待数据</b>——<b>{_esc(win['v1'])} 月 WASDE</b> "
                f"已于 {_esc(win['r'])} 发布,发布前基线 {_esc(d0)} 之后尚未检测到数值变更快照:PSD 接口随发布更新偶有延后"
                "(数小时至数日),每日 collect 检测到变更即追加当日快照,数值入档当天本表自动出现。</p>")
        else:
            c0, c1 = _load_psd_cache(c, d0), _load_psd_cache(c, d1)
            rv_rows = ["<table><tr><th>品种</th><th>产量修订</th><th>期末库存修订</th>"
                       "<th>可撑月数修订</th><th>解读</th></tr>"]
            for cid, nm, ct in ([(it["id"], it["name"], "World") for it in psd_items]
                                + [("rice", "稻米(印度)", "India"), ("wheat", "小麦(印度)", "India")]):
                dp = _dpct(c0.get(cid, {}).get(ct, {}).get("production", {}).get(psd_my),
                           c1.get(cid, {}).get(ct, {}).get("production", {}).get(psd_my))
                ds = _dpct(c0.get(cid, {}).get(ct, {}).get("ending_stocks", {}).get(psd_my),
                           c1.get(cid, {}).get(ct, {}).get("ending_stocks", {}).get(psd_my))
                m0v, m1v = _mo_at(c0, cid, ct, psd_my), _mo_at(c1, cid, ct, psd_my)
                dm = (m1v - m0v) if (m0v is not None and m1v is not None) else None
                notes = []
                if ds is not None and abs(ds) >= 3:
                    notes.append("⚠️ 库存大修订")
                if dp is not None and abs(dp) >= 1:
                    notes.append("⚠️ 产量大修订")
                if ds is not None and abs(ds) < 1 and (dp is None or abs(dp) < 0.3):
                    notes.append("基本持平")
                rv_rows.append(
                    f"<tr><td>{nm}</td><td>{_fmt_rev(dp, '%')}</td><td>{_fmt_rev(ds, '%')}</td>"
                    f"<td>{_fmt_rev(dm, ' 月', cap=2)}</td><td class='note'>{'，'.join(notes) or '—'}</td></tr>")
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
                f"<p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照({_esc(snap_dates[0])}→{_esc(snap_dates[-1])})"
                f"均在最近一次发布之后,无发布前基线可比;{_esc(pend)}"
                + (f",发布前基线 {_esc(nb)} 已在档" if nb else "")
                + "。数值变更快照入档当天本表自动出现;窗口锚定官方发布日历。</p>")
    return out


def _render_rolling_revisions(c, cfg, snap_dates, win, sync, psd_items, psd_my, pend_n):
    out = []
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
                n_all = _vintage_diff_count(c, s, sp)
                if movers:
                    by_com = {}
                    for com, ct, at, _ in movers:
                        by_com.setdefault(com, {}).setdefault(_CTY_CN.get(ct, ct), []).append(_ATTR_CN.get(at, at))
                    parts = [
                        f"{_esc(com_cn.get(k, k))}——"
                        + "、".join(f"{_esc(ct)}({'/'.join(_esc(a) for a in ats)})" for ct, ats in v.items())
                        for k, v in by_com.items()]
                    batches.append(f"📄 {_esc(s)}:" + ";".join(parts))
                elif n_all:
                    batches.append(f"📄 {_esc(s)} 批次:仅历史营销年微调({n_all} 行)")
            out.append(f"<p class='note'>{'<br>'.join(batches)}</p>" if batches
                       else "<p class='note'>📋 当前 PSD 与定稿一致,无滚动修订。</p>")
            if pend_n:
                psd_live = _build_psd_view(c, cfg, None)
                out.append("<p class='note'>下表=同一矩阵,数据源切换为当前 PSD(数据库最新状态,含未发布修订):</p>")
                out.append(psd_live[3])
    else:
        out.append(f"<p class='note'>📅 WASDE 修订轨迹归档已启用(现有快照 {len(snap_dates)} 份)——"
                   "每月首采与数值变更自动追加;自第二份起此处显示<b>「月度修订幅度表」</b>。</p>")
    return out


def _render_circulars(c, today):
    cir_all = c.execute("SELECT series, published FROM circular_issue ORDER BY published DESC, series").fetchall()
    out = ["<h3>USDA 官方报告(FAS circular)</h3>"]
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
    return out, cir_all


def _render_psd(c, cfg, today):
    """§六、全球粮食供需与库存时钟（USDA PSD + WASDE 修订考古 + 滚动修订 + FAS circular）。"""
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
            if _vintage_diff_count(c, s, win["base"]):
                sync = s
                break

    psd_items, psd_my, psd_first, mtx_html = _build_psd_view(c, cfg, sync)
    pend_n = (_vintage_diff_count(c, win["last"], sync, marketing_year=psd_my, min_rel_diff=0.001)
              if (sync and win and psd_my) else 0)

    out = [
        "<h2 id='s6'>六、全球粮食供需与库存时钟</h2>"
        "<p class='note'>数据来源:USDA PSD。</p>"
        f"<p class='note'>数据窗口:{_esc(psd_first)} 至 {_esc(psd_my or '—')} 营销年(WASDE 月度修订)。</p>",
        mtx_html,
        f"<p class='note'>各列={_esc(psd_my or '—')} 营销年季末结转——季末日期随国家而异,"
        "南半球(巴/阿/澳)错约半年,勿与北半球行比水平。"
        "格内:主数=<b>可撑月数</b>,「分位%」=自身历史分位,微柱=较上年增减"
        "(左<b>绿</b>=变薄·利多/右<b>红</b>=变厚·利空);红/橙格=分位告警,"
        "正常格静默,非主产格「—」。🌍世界行折线=全窗走势,分母=全球国内消费;"
        "「全球(除中国)」=剔国储后的可贸易缓冲。</p>",
    ]
    if sync and win:
        out.append(f"<p class='note'>本矩阵锚={_esc(win['v1'])} 月 WASDE 定稿快照({_esc(sync)});"
                   "其后的 PSD 滚动修订见下方对应节。</p>")

    out.extend(_render_wasde_archaeology(c, snap_dates, win, sync, psd_items, psd_my, today))
    out.extend(_render_rolling_revisions(c, cfg, snap_dates, win, sync, psd_items, psd_my, pend_n))
    cir_html, cir_all = _render_circulars(c, today)
    out.extend(cir_html)
    return out, snap_dates, cir_all
