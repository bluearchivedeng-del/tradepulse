"""§九 子模块：三机构平衡对照(④) + JODI 全球库存与中国隐含平衡(⑤) + PAJ 日本周度锚(⑥)
+ 期货期限结构与月差(⑦) + 跨境海运油轮联动(⑧)。

已修复与增强：
  - 修复 JODI 同比配色反转（去库=利多·绿 / 累库=利空·红）；删除死字段 jodi_cn_mmb；
  - 新增 JODI 中国隐含原油补库/去库（产量 + 进口 − 炼厂加工量，百万桶/日）与主要上报国(非美)合计；
  - 去掉与表内 36 月 Sparkline 重复的 jodi_in.svg / jodi_sa.svg 大图，JODI 分国详表折叠收拢；
  - 修复 PAJ 炼厂处理量与稼働率上升被染红的 Bug，统一转义 badge；
  - 修复期货月差数值列颜色与期限结构列打架、WTI 图注写错颜色（紫非橙）、以及按数组下标取 M6 的漂移 Bug；
  - 新增期货 M1−M2（即期挤仓）与 Brent−WTI（美油出口套利窗口）；
  - 新增海运/油轮交叉印证（直连既有 chokepoints_daily / freight_daily / ports_daily）。
"""
from datetime import date as _date, timedelta as _td
import re

from console_ui import _esc, _safe_url, _spark_line
from tp import charts, indicators

from .eia import (
    _avg_over,
    _diff,
    _flow_cls,
    _fmt_rev,
    _iso_date,
    _iso_month,
    _num,
    _shift_ym,
    _signed,
    _signed_cls,
    _signed_price,
)

# ---- ④ 三机构全球供需平衡对照(EIA STEO / IEA OMR / OPEC MOMR) ----

_OIL_SOURCES = (("iea_omr", "IEA OMR", "国际能源署"), ("opec_momr", "OPEC MOMR", "石油输出国组织"))
_OIL_PERIOD_RE = re.compile(r"^\d{4}$")


def _f(v):
    """数值化：None/非数/NaN → None。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _load_oil(c):
    """oil_balance_snapshot → {source: {report_month, release_date, source_url, periods: {YYYY: {字段: 值}}}}。"""
    try:
        rows = c.execute(
            "SELECT source, report_month, period, supply_mmbd, demand_mmbd, balance_mmbd,"
            " demand_chg_yoy_mmbd, supply_chg_yoy_mmbd, rev_balance_mmbd, key_note,"
            " evidence_quote, release_date, source_url FROM oil_balance_snapshot").fetchall()
    except Exception:  # noqa: BLE001 旧库缺表时降级为空
        return {}
    by_src = {}
    for r in rows:
        src, month, period = str(r[0]), _iso_month(r[1]), str(r[2])
        if src not in {s for s, _n, _o in _OIL_SOURCES} or month is None or not _OIL_PERIOD_RE.match(period):
            continue
        by_src.setdefault(src, {})[(month, period)] = r
    out = {}
    for src, d in by_src.items():
        latest = max(m for m, _p in d)
        rec = {"report_month": latest, "release_date": None, "source_url": None, "periods": {}}
        for (m, p), r in d.items():
            if m != latest:
                continue
            rec["release_date"] = rec["release_date"] or _iso_date(r[11])
            rec["source_url"] = rec["source_url"] or (str(r[12]) if r[12] else None)
            rec["periods"][p] = {
                "supply": _f(r[3]), "demand": _f(r[4]), "balance": _f(r[5]),
                "supply_chg": _f(r[7]), "demand_chg": _f(r[6]), "rev": _f(r[8]),
                "key_note": (str(r[9]) if r[9] else None),
            }
        out[src] = rec
    return out


def _eia_annual(steo, year):
    """EIA STEO 年度口径：某年 12 个月齐全才出年均；同比变化 = 本年均 − 上年均(两年都齐才出)。"""
    def _mean(sid, y):
        return _avg_over(steo.get(sid, {}), [f"{y:04d}-{i:02d}" for i in range(1, 13)])

    p, c_ = _mean("PAPR_WORLD", year), _mean("PATC_WORLD", year)
    pp, cc = _mean("PAPR_WORLD", year - 1), _mean("PATC_WORLD", year - 1)
    return {"supply": p, "demand": c_,
            "balance": (p - c_) if (p is not None and c_ is not None) else None,
            "supply_chg": _diff(p, pp), "demand_chg": _diff(c_, cc), "rev": None, "key_note": None}


def consensus_table(c, steo, snaps, today):
    """三机构对照纯数据(不产 HTML)：rows=机构行，by_year=各年平衡的来源数/均值/极差(≥2 家才出均值)。"""
    oil = _load_oil(c)
    years = (today.year, today.year + 1)
    rows = [{
        "key": "eia", "name": "EIA STEO", "report": snaps[-1] if snaps else None,
        "url": None, "cells": {y: _eia_annual(steo, y) for y in years},
    }]
    for key, name, _org in _OIL_SOURCES:
        rec = oil.get(key)
        rows.append({
            "key": key, "name": name,
            "report": rec["report_month"] if rec else None,
            "url": rec["source_url"] if rec else None,
            "cells": ({y: rec["periods"].get(str(y)) for y in years} if rec else {y: None for y in years}),
        })
    by_year = {}
    for y in years:
        have = [v for v in ((r["cells"][y] or {}).get("balance") for r in rows) if v is not None]
        by_year[y] = {
            **{r["key"]: (round(r["cells"][y]["balance"], 4) if (r["cells"][y] or {}).get("balance") is not None else None)
               for r in rows},
            "n_sources": len(have),
            "mean": round(sum(have) / len(have), 4) if len(have) >= 2 else None,
            "range": round(max(have) - min(have), 4) if len(have) >= 2 else None,
        }
    return rows, by_year


def _render_consensus(c, steo, snaps, today):
    rows, by_year = consensus_table(c, steo, snaps, today)
    years = sorted(by_year)
    has_manual = any(r["report"] is not None for r in rows if r["key"] != "eia")

    def _cell(v, side):
        if not v or (v[side] is None and v[f"{side}_chg"] is None):
            return "<td>—</td>"
        chg = v[f"{side}_chg"]
        sub = (f"<div class='s6-dt {_flow_cls(chg, side)}' style='text-align:left'>同比 {_num(chg, 1)}</div>"
               if chg is not None else "")
        return f"<td><span class='s6-val'>{'—' if v[side] is None else f'{v[side]:,.1f}'}</span>{sub}</td>"

    def _bal(v):
        if not v or v["balance"] is None:
            return "<td>—</td>"
        rev = (f"<div class='s6-dt' style='text-align:left'>较上期 {_fmt_rev(v['rev'], 1)}</div>"
               if v["rev"] is not None else "")
        return f"<td>{_signed(v['balance'], 1)}{rev}</td>"

    head = ("<tr><th rowspan='2'>机构(最新报告期)</th>"
            + "".join(f"<th colspan='3'>{y} 年</th>" for y in years) + "</tr>"
            + "<tr>" + "<th>供给</th><th>需求</th><th>隐含平衡</th>" * len(years) + "</tr>")
    body = []
    for r in rows:
        if r["report"] is None:
            tag = "—" if r["key"] == "eia" else "⏳ 月报待采集"
            body.append(f"<tr><td>{_esc(r['name'])}<br><span class='note'>{tag}</span></td>"
                        f"<td class='s6-na' colspan='{3 * len(years)}'>—</td></tr>")
            continue
        label = (f"<a href='{_esc(_safe_url(r['url']))}' target='_blank' rel='noopener noreferrer'>{_esc(r['name'])}</a>"
                 if r["url"] else _esc(r["name"]))
        stamp = (f"快照 {_esc(r['report'])}" if r["key"] == "eia" else f"{_esc(r['report'])} 期")
        note = next((r["cells"][y]["key_note"] for y in years
                     if r["cells"][y] and r["cells"][y]["key_note"]), None)
        note_html = f"<div class='note' style='max-width:280px'>{_esc(note)}</div>" if note else ""
        cells = "".join(_cell(r["cells"][y], "supply") + _cell(r["cells"][y], "demand") + _bal(r["cells"][y])
                        for y in years)
        body.append(f"<tr><td>{label}<br><span class='note'>{stamp}</span>{note_html}</td>{cells}</tr>")
    if any(by_year[y]["n_sources"] >= 2 for y in years):
        agg = "".join(
            (f"<td colspan='3'>均值 <b>{by_year[y]['mean']:+.2f}</b> ｜ 极差 {by_year[y]['range']:.2f}"
             f"({by_year[y]['n_sources']} 家)</td>") if by_year[y]["n_sources"] >= 2
            else "<td colspan='3'>—</td>" for y in years)
        body.append(f"<tr><td><b>三机构均值 / 分歧度</b><br><span class='note'>仅 ≥2 家有平衡值的年份出数</span></td>"
                    f"{agg}</tr>")
    tbl_and_note = (
        f"<table>{head}{''.join(body)}</table>"
        "<p class='note'>单位:百万桶/日。三家口径不同——EIA STEO 为「全球液态燃料」产量−消费的月度年均(须 12 个月齐全);"
        "IEA OMR、OPEC MOMR 为各机构「世界石油」供需年均(仅取最新一期月报公开摘要,原文未给出的年份留空,不由代码倒推)。"
        "统计边界、定义与发布时点各异,只看方向与量级,不可视作同一口径。"
        "<span class='s6-dt-neg'>隐含平衡为负=去库·利多</span> / <span class='s6-dt-pos'>为正=累库·利空</span>;"
        "同比配色按价格含义(需求增长=利多·绿,供给增长=利空·红)。"
        "IEA/OPEC 源站有人机验证,月报正文靠投喂箱留档后自动提取。</p>"
    )
    out = ["<h3 id='en-cons'>④ 三机构全球供需平衡对照(EIA STEO · IEA OMR · OPEC MOMR)</h3>"]
    if has_manual:
        out.append(tbl_and_note)
    else:
        # IEA/OPEC 尚未投喂时折叠收拢，保持主屏聚焦全自动实盘数据
        out.append(
            "<details><summary>⏳ IEA OMR / OPEC MOMR 尚未投喂（当前仅 EIA STEO 单腿，点开查看对照表）</summary>"
            + tbl_and_note + "</details>")
    return "".join(out), {"consensus_balance_mmbd": {str(y): by_year[y] for y in years}}


# ---- ⑤ JODI 全球库存拼图（非 OECD + 中国隐含补库） / ⑥ PAJ 日本周度锚 ----

# 精简实报国清单：剔除永久不披露库存的 CN/RU 空行（CN 改由隐含流向测算、RU 放注脚说明）
_JODI_ROWS = (
    ("IN", "印度"), ("SA", "沙特"), ("AE", "阿联酋"), ("IQ", "伊拉克"),
    ("JP", "日本"), ("KR", "韩国"), ("NL", "荷兰(ARA 枢纽)"), ("US", "美国(JODI 全口径)"),
)
_JODI_NON_US = ("IN", "SA", "AE", "IQ", "JP", "KR", "NL")
# (序列, 名称, kl→展示单位换算, 展示单位, 价格语义 stock/demand, 角标): 1 kl 原油 = 6.2898 桶
_PAJ_ROWS = (
    ("CRUDE_STOCK_KL", "原油周末库存", 6.2898e-6, "百万桶", "stock", "不含洋上在库"),
    ("SEMI_STOCK_KL", "半制品+装置原料", 6.2898e-6, "百万桶", "stock", "炼厂中间缓冲"),
    ("CRUDE_RUNS_KL", "周间原油处理量", 6.2898 / 7e6, "百万桶/日", "demand", "炼厂抢货强度"),
    ("REFINERY_UTIL_PCT", "常压蒸馏实稼働率", 1.0, "%", "demand", ">90% 高负荷"),
)
_KL_BBL = 6.2898


def _load_jodi(c):
    """jodi_stocks(CRUDEOIL×CLOSTLV, KBBL) → {ref_area: [(YYYY-MM, 千桶)] 升序}。"""
    out = {}
    try:
        rows = c.execute(
            "SELECT ref_area, period, value FROM jodi_stocks "
            "WHERE energy_product='CRUDEOIL' AND flow='CLOSTLV' AND (unit='KBBL' OR unit IS NULL) "
            "AND value IS NOT NULL ORDER BY ref_area, period").fetchall()
    except Exception:  # noqa: BLE001 旧库缺表时降级为空
        return {}
    for area, p, v in rows:
        p = _iso_month(p)
        if p is None:
            continue
        try:
            out.setdefault(str(area), []).append((p, float(v)))
        except (TypeError, ValueError):
            continue
    return out


def _load_jodi_cn_implied(c):
    """中国隐含原油补库/去库（百万桶/日）= (INDPROD + TOTIMPSB − REFINOBS) / 1000（KBD 口径）。

    仅在同月三项流向齐全时出数，返回 [(YYYY-MM, implied_mmbd, prod_mmbd, imp_mmbd, ref_mmbd)] 升序。
    """
    try:
        rows = c.execute(
            "SELECT flow, period, value FROM jodi_stocks "
            "WHERE ref_area='CN' AND energy_product='CRUDEOIL' "
            "AND flow IN ('INDPROD','TOTIMPSB','REFINOBS') AND unit='KBD' "
            "AND value IS NOT NULL ORDER BY period").fetchall()
    except Exception:  # noqa: BLE001
        return []
    by_p = {}
    for fl, p, v in rows:
        p = _iso_month(p)
        if p is None:
            continue
        try:
            by_p.setdefault(p, {})[str(fl)] = float(v)
        except (TypeError, ValueError):
            continue
    out = []
    for p in sorted(by_p):
        d = by_p[p]
        if all(k in d for k in ("INDPROD", "TOTIMPSB", "REFINOBS")):
            prod, imp, ref = d["INDPROD"] / 1000.0, d["TOTIMPSB"] / 1000.0, d["REFINOBS"] / 1000.0
            out.append((p, prod + imp - ref, prod, imp, ref))
    return out


def _jodi_yoy(series, cur_p):
    """最新期 vs 去年同月(±2 月内就近取;千桶差与 % 一起返回)。"""
    smap = dict(series)

    def _near(ym):
        if ym in smap:
            return smap[ym]
        vals = {p: v for p, v in series if abs((int(p[:4]) * 12 + int(p[5:7]))
                                               - (int(ym[:4]) * 12 + int(ym[5:7]))) <= 2}
        return vals.get(max(vals)) if vals else None

    y, m = int(cur_p[:4]), int(cur_p[5:7])
    base_ym = f"{y - 1:04d}-{m:02d}"
    cur, base = smap.get(cur_p), _near(base_ym)
    if cur is None or base is None:
        return None, None
    return cur - base, (100.0 * (cur - base) / base if base else None)


def _render_jodi(jodi, charts_root, *, cn_implied=None):
    out = ["<h3 id='en-global'>⑤ JODI 全球库存拼图:非 OECD 月度库存与中国隐含补库</h3>"]
    cn_imp = list(cn_implied or ())
    if not jodi and not cn_imp:
        out.append("<p class='note'>⏸ JODI 世界数据库尚未采集(jodi 采集器免 Key 直连,月度)。</p>")
        return "".join(out), {}

    meta = {"jodi_as_of": None}
    summary_bits = []

    # 1. 中国隐含原油补库/去库（破解中国不向 JODI 报库存的盲区）
    cn_block = ""
    if cn_imp:
        p_cn, imp_val, prod_v, import_v, ref_v = cn_imp[-1]
        m3 = sum(x[1] for x in cn_imp[-3:]) / min(len(cn_imp), 3)
        spark_cn = (f"<div class='s6-spark'>{_spark_line([x[1] for x in cn_imp[-36:]], w=100, h=24, stroke='#0284c7', dot=True)}</div>"
                    if len(cn_imp) >= 4 else "")
        # 隐含补库为正=净吸纳/累库（短期买货托底，中期库存变厚），颜色保持与全局库存语义一致：去库绿 / 补库红
        cn_block = (
            "<table><tr><th>中国原油隐含平衡(JODI KBD)</th><th>数据至</th><th>产量</th><th>进口</th>"
            "<th>炼厂加工</th><th>隐含补库(产+进−加工)</th><th>近 3 月均</th><th>近 36 月走势</th></tr>"
            f"<tr><td><b>中国(隐含估算)</b><span class='s6-badge'>补盲口径</span></td>"
            f"<td class='note'>{_esc(p_cn)}</td><td>{prod_v:,.2f}</td><td>{import_v:,.2f}</td>"
            f"<td>{ref_v:,.2f}</td><td>{_signed(imp_val, 2, ' 百万桶/日')}</td>"
            f"<td>{_signed(m3, 2, ' 百万桶/日')}</td><td>{spark_cn}</td></tr></table>"
        )
        meta["jodi_cn_implied_as_of"] = p_cn
        meta["jodi_cn_implied_mmbd"] = round(imp_val, 2)
        summary_bits.append(f"中国隐含补库 {imp_val:+.2f} 百万桶/日({p_cn})")

    # 2. 非美上报国合计 + 分国明细（修复去库=绿/累库=红配色，去掉重复大图，保留 36 月 Sparkline）
    rows = ["<table><tr><th>国家/地区</th><th>数据至</th><th>期末库存(百万桶)</th>"
            "<th>同比 Δ(百万桶)</th><th>同比</th><th>近 36 月走势</th></tr>"]
    non_us_cur = non_us_diff = 0.0
    non_us_n = 0
    latest_non_us_p = None
    for area, name in _JODI_ROWS:
        s = jodi.get(area)
        if not s:
            rows.append(f"<tr><td>{_esc(name)}</td><td class='s6-na' colspan='5'>—</td></tr>")
            continue
        cur_p, cur_v = s[-1]
        diff, pct = _jodi_yoy(s, cur_p)
        spark = (f"<div class='s6-spark'>{_spark_line([v / 1000.0 for _p, v in s[-36:]], w=100, h=24, stroke='#64748b', dot=True)}</div>"
                 if len(s) >= 4 else "")
        # 修复配色 Bug：_signed_cls 本身即「负=去库·利多·绿 / 正=累库·利空·红」，不可再对 diff 取负
        cls = _signed_cls(diff)
        d_txt = "—" if diff is None else f"<span class='s6-dt {cls}'>{diff / 1000.0:+,.0f}</span>"
        p_txt = "—" if pct is None else f"<span class='s6-dt {cls}'>{pct:+.1f}%</span>"
        rows.append(
            f"<tr><td>{_esc(name)}</td><td class='note'>{_esc(cur_p)}</td>"
            f"<td><b>{cur_v / 1000.0:,.0f}</b></td><td>{d_txt}</td><td>{p_txt}</td><td>{spark}</td></tr>")
        if area == "SA":
            meta["jodi_as_of"], meta["jodi_sa_mmb"] = cur_p, round(cur_v / 1000.0, 1)
        if area in _JODI_NON_US:
            non_us_cur += cur_v
            if diff is not None:
                non_us_diff += diff
                non_us_n += 1
            if latest_non_us_p is None or cur_p > latest_non_us_p:
                latest_non_us_p = cur_p

    if non_us_n >= 2:
        agg_cls = _signed_cls(non_us_diff)
        agg_base = non_us_cur - non_us_diff
        agg_pct = (100.0 * non_us_diff / agg_base) if agg_base > 0 else None
        rows.insert(
            1,
            f"<tr class='tot-row'><td><b>非美主要上报国合计({non_us_n} 国)</b></td>"
            f"<td class='note'>{_esc(latest_non_us_p or '—')}</td>"
            f"<td><b>{non_us_cur / 1000.0:,.0f}</b></td>"
            f"<td><span class='s6-dt {agg_cls}'>{non_us_diff / 1000.0:+,.0f}</span></td>"
            f"<td>{'—' if agg_pct is None else f'<span class=\"s6-dt {agg_cls}\">{agg_pct:+.1f}%</span>'}</td>"
            "<td class='note'>印/沙/阿/伊/日/韩/荷加总</td></tr>",
        )
        meta["jodi_non_us_yoy_mmb"] = round(non_us_diff / 1000.0, 1)
        if not meta["jodi_as_of"]:
            meta["jodi_as_of"] = latest_non_us_p
        summary_bits.append(f"非美 {non_us_n} 国同比 {non_us_diff / 1000.0:+.0f} 百万桶")
    rows.append("</table>")

    if cn_block:
        out.append(cn_block)
    sum_lbl = " ｜ ".join(summary_bits) if summary_bits else "已入库"
    out.append(
        f"<details><summary>📊 JODI 分国原油库存明细与 36 月走势（{_esc(sum_lbl)}，点开查看 8 国明细）</summary>"
        + "".join(rows)
        + "<p class='note'>JODI-Oil 世界数据库(IEF/IEA/OPEC 等联合维护,各国官方上报,免注册):库存单位千桶→百万桶;"
        "同比配色按价格含义(<span class='s6-dt-neg'>去库·利多·绿</span>/<span class='s6-dt-pos'>累库·利空·红</span>)。"
        "口径提醒:各国库存含政府/战略储备(如日本 JODI≈3.4 亿桶 vs PAJ 商业口径 0.66 亿桶),"
        "美国行为跨口径对照(JODI 全口径 vs ① 商业剔 SPR)。"
        "<b>中国与俄罗斯不向 JODI 披露库存水平</b>(俄罗斯已停报;中国通过同源 KBD 产量+进口−炼厂加工量测算隐含补库)。</p>"
        "</details>")
    return "".join(out), meta


def _load_paj(c):
    out = {}
    try:
        rows = c.execute(
            "SELECT series_id, week_end, value FROM paj_weekly "
            "WHERE value IS NOT NULL ORDER BY series_id, week_end").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    for sid, d, v in rows:
        d = _iso_date(d)
        if d is None:
            continue
        try:
            out.setdefault(str(sid), []).append((d, float(v)))
        except (TypeError, ValueError):
            continue
    return out


def _render_paj(paj):
    out = ["<h3>⑥ 亚洲周度锚:日本 PAJ 石連週報</h3>"]
    if not paj:
        out.append("<p class='note'>⏸ PAJ 石連週報尚未采集(paj 采集器经免费公开通道直连,周度)。</p>")
        return "".join(out), {}
    rows = ["<table><tr><th>序列(全国口径)</th><th>最新周</th><th>最新值</th><th>周环比</th><th>近 40 周走势</th></tr>"]
    meta = {"paj_as_of": None, "paj_jp_crude_mmb": None}
    for sid, name, div, unit, sem, badge in _PAJ_ROWS:
        s = paj.get(sid)
        if not s:
            rows.append(f"<tr><td>{_esc(name)}</td><td class='s6-na' colspan='4'>—</td></tr>")
            continue
        wk, cur = s[-1]
        base = dict(s).get((_date.fromisoformat(wk) - _td(days=7)).isoformat())
        wow = (cur - base) if base is not None else None
        spark = (f"<div class='s6-spark'>{_spark_line([v * div for _d, v in s[-40:]], w=100, h=24, stroke='#64748b', dot=True)}</div>"
                 if len(s) >= 4 else "")
        digits = 1 if unit == "%" else 2
        if wow is None:
            wow_td = "<td class='s6-na'>—</td>"
        elif sem == "stock":
            wow_td = f"<td>{_signed(wow * div, digits)}</td>"
        else:
            # 炼厂处理量与稼働率属需求侧：上升=炼厂抢货·利多·绿，下降=利空·红
            wow_td = f"<td>{_signed_price(wow * div, 'demand', digits)}</td>"
        rows.append(
            f"<tr><td>{_esc(name)}<span class='s6-badge'>{_esc(badge)}</span></td>"
            f"<td class='note'>{_esc(wk)}</td><td><b>{cur * div:,.{digits}f}</b> <span class='s6-unit'>{_esc(unit)}</span></td>"
            f"{wow_td}<td>{spark}</td></tr>")
        if sid == "CRUDE_STOCK_KL":
            meta["paj_as_of"], meta["paj_jp_crude_mmb"] = wk, round(cur * _KL_BBL / 1e6, 1)
    rows.append("</table>")
    sum_txt = (f"日本原油库存 {meta['paj_jp_crude_mmb']:.1f} 百万桶({meta['paj_as_of']})"
               if meta.get("paj_jp_crude_mmb") is not None else "已入库")
    out.append(
        f"<details><summary>🇯🇵 PAJ 周度原油库存与炼厂稼働率（{_esc(sum_txt)}，点开查看明细）</summary>"
        + "".join(rows)
        + "<p class='note'>日本石油连盟(PAJ)原油・石油製品供給統計週報:対象周周日至周六截止,下周二发布(免费版次日正午)。"
        "单位 kl,展示按 1 kl=6.2898 桶换算;原油周末库存<b>不含洋上在库</b>,与 JODI 日本行(含国家储备)口径不同;"
        "成品油库存 2026 年起源方暂停推估(国际局势致推计精度不保)。"
        "配色按价格含义：库存下降=利多·绿，炼厂处理量/稼働率上升=利多·绿。</p></details>")
    return "".join(out), meta


# ---- ⑦ 期货隐含库存:原油期限结构与月差(布伦特 / WTI) ----

def _load_curve(c):
    """oil_curve_daily → {product: {month: {date: price}}}。"""
    out = {}
    try:
        rows = c.execute(
            "SELECT product, month, date, price FROM oil_curve_daily "
            "WHERE price IS NOT NULL").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    for prod, m, d, v in rows:
        if _iso_month(m) is None or _iso_date(d) is None:
            continue
        try:
            out.setdefault(str(prod), {}).setdefault(str(m), {})[str(d)] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def _curve_snapshot(curve):
    """最新行情日的 {(product): [(month, price) 升序]} 与该日期;月差在此现算不落库。"""
    all_dates = sorted({d for m in curve.values() for ds in m.values() for d in ds})
    if not all_dates:
        return None, {}
    latest = all_dates[-1]
    snaps = {}
    for prod, months in curve.items():
        pts = sorted((m, ds[latest]) for m, ds in months.items() if latest in ds)
        if pts:
            snaps[prod] = pts
    return latest, snaps


def _curve_points_by_offset(pts):
    """按真实合约月历差（而非数组下标）提取 M1 / M2 / M6 / M12，避免中间缺月或换月错位造成月差漂移。"""
    if not pts:
        return None, None, None, None, None
    m1_ym, m1 = pts[0]
    by_m = dict(pts)
    return (
        m1_ym,
        m1,
        by_m.get(_shift_ym(m1_ym, 1)),
        by_m.get(_shift_ym(m1_ym, 5)),
        by_m.get(_shift_ym(m1_ym, 11)),
    )


def _render_curve(curve, charts_root):
    out = ["<h3 id='en-curve'>⑦ 期货隐含库存:原油期限结构与月差(布伦特 / WTI)</h3>"]
    meta = {}
    latest, snaps = _curve_snapshot(curve)
    if not snaps:
        out.append("<p class='note'>⏸ 期货分月合约尚未采集(oilcurve 采集器直连新浪,交易日)。</p>")
        return "".join(out), meta
    names = {"brent": "ICE 布伦特", "wti": "NYMEX WTI"}
    rows = ["<table><tr><th>品种(M1 合约月)</th><th>M1</th><th>M6</th><th>M12</th>"
            "<th>M1−M2(即期)</th><th>M1−M6 月差</th><th>期限结构</th></tr>"]
    m1_prices = {}
    for prod in ("brent", "wti"):
        pts = snaps.get(prod)
        if not pts or len(pts) < 2:
            rows.append(f"<tr><td>{_esc(names.get(prod, prod))}</td><td class='s6-na' colspan='6'>—</td></tr>")
            continue
        m1_ym, m1, m2, m6, m12 = _curve_points_by_offset(pts)
        m1_prices[prod] = (m1_ym, m1)
        sp12 = (m1 - m2) if m2 is not None else None
        spread = (m1 - m6) if m6 is not None else None
        if spread is None:
            state, cls = "—", "s6-dt-0"
        elif spread > 0.5:
            state, cls = "Backwardation · 近月升水(现货紧)", "s6-dt-bull"
        elif spread < -0.5:
            state, cls = "Contango · 近月贴水(过剩)", "s6-dt-bear"
        else:
            state, cls = "扁平", "s6-dt-0"
        # 修复配色打架：月差正值=升水(现货紧·利多·绿)，负值=贴水(过剩·利空·红)，与右侧状态列语义完全一致
        rows.append(
            f"<tr><td>{_esc(names.get(prod, prod))}<span class='s6-badge'>{_esc(m1_ym)}</span></td>"
            f"<td><b>{m1:,.2f}</b></td>"
            f"<td>{'—' if m6 is None else f'{m6:,.2f}'}</td>"
            f"<td>{'—' if m12 is None else f'{m12:,.2f}'}</td>"
            + (f"<td>{_signed_price(sp12, 'demand', 2, ' 美元')}</td>" if sp12 is not None else "<td class='s6-na'>—</td>")
            + (f"<td>{_signed_price(spread, 'demand', 2, ' 美元')}</td>" if spread is not None else "<td class='s6-na'>—</td>")
            + f"<td><span class='s6-dt {cls}'>{_esc(state)}</span></td></tr>")
        if prod == "brent":
            meta["curve_brent_m1_usd"] = round(m1, 2)
            meta["curve_brent_m1m2_usd"] = round(sp12, 2) if sp12 is not None else None
            meta["curve_brent_m1m6_usd"] = round(spread, 2) if spread is not None else None
        elif prod == "wti":
            meta["curve_wti_m1_usd"] = round(m1, 2)
            meta["curve_wti_m1m6_usd"] = round(spread, 2) if spread is not None else None

    # Brent − WTI M1 价差（美油出口套利窗口，联动 ② 美国原油出口与 §一 BDTI 吨海里）
    if "brent" in m1_prices and "wti" in m1_prices:
        bw = m1_prices["brent"][1] - m1_prices["wti"][1]
        meta["curve_brent_wti_usd"] = round(bw, 2)
        bw_note = ("出口套利窗口打开（利好美油出口与 VLCC 吨海里）" if bw >= 4.0 else
                   "价差偏窄（美油出口动能偏弱）" if bw <= 2.0 else "常态区间")
        rows.append(
            f"<tr class='tot-row'><td><b>Brent − WTI 价差</b><span class='s6-badge'>套利窗</span></td>"
            f"<td colspan='4'><b>{bw:+.2f} 美元/桶</b>"
            f"<span class='note'>（布伦特 {_esc(m1_prices['brent'][0])} − WTI {_esc(m1_prices['wti'][0])}）</span></td>"
            f"<td colspan='2' class='note'>{_esc(bw_note)}</td></tr>")
    rows.append("</table>")
    out.append("".join(rows))

    # 双曲线图:布伦特 vs WTI(最新行情日,自下月起;dual_line_chart 配色为 蓝=#2563eb / 紫=#7c3aed)
    charts_root.mkdir(parents=True, exist_ok=True)
    ba = snaps.get("brent") or []
    wa = snaps.get("wti") or []
    if len(ba) >= 2 and len(wa) >= 2:
        p = charts.dual_line_chart(ba, wa, ("布伦特", "WTI"),
                                   f"原油期货期限结构(行情日 {latest})",
                                   "连续合约月收盘价;近月高=现货紧(Backwardation)",
                                   charts_root / "curve_brent_wti.svg", unit=" 美元/桶")
        if p is not None:
            out.append(f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='原油期货期限结构'>"
                       "<figcaption><b>原油期货期限结构</b><br><span class='note'>蓝=布伦特 紫=WTI;"
                       "曲线右倾下行=近月升水(现货紧) / 上行=贴水(过剩)</span></figcaption></figure>")

    # 月差时序：同样按真实月份差(+5 月)计算历史 M1−M6，防缺月错位
    spread_hist = []
    for d in sorted({d for months in (curve.get("brent") or {}).values() for d in months}):
        pts = sorted((m, ds[d]) for m, ds in (curve.get("brent") or {}).items() if d in ds)
        if pts:
            _m1y, m1v, _m2v, m6v, _m12v = _curve_points_by_offset(pts)
            if m6v is not None:
                spread_hist.append((d, m1v - m6v))
    if len(spread_hist) >= 2:
        p = charts.line_chart(spread_hist, "布伦特 M1−M6 月差时序", charts_root / "curve_spread.svg",
                              ma_window=5, unit=" 美元")
        if p is not None:
            out.append(f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='布伦特月差时序'>"
                       "<figcaption><b>布伦特 M1−M6 月差时序</b><br><span class='note'>"
                       "<span class='s6-dt-bull'>正值=升水·现货紧</span> / <span class='s6-dt-bear'>负值=贴水·过剩</span>"
                       ";免费库存数据的滞后窗口内,这是最灵敏的实时隐含库存代理</span></figcaption></figure>")
    else:
        out.append("<p class='note'>📈 布伦特 M1−M6 月差时序图:待积累——期货快照自本轮起日频落库,"
                   "自第 2 个交易日起自动出现。</p>")
    out.append(
        "<p class='note'>新浪财经外盘期货分月合约(直连免 Key,交易日行情;已到期合约自动跳过)。"
        "月差按真实日历月差(M1+1月 / M1+5月)匹配，缺月留空防错位:"
        "<span class='s6-dt-bull'>升水(Backwardation)=现货紧俏→隐含去库·利多·绿</span>;"
        "<span class='s6-dt-bear'>贴水(Contango)=囤油套利→隐含累库·利空·红</span>。"
        "M1−M2 灵敏反映即期/库欣挤仓，M1−M6 反映中期宏观平衡，Brent−WTI 反映美油出口套利窗口。</p>")
    meta["curve_as_of"] = latest
    return "".join(out), meta


# ---- ⑧ 跨境海运油轮与油运交叉印证（直连既有 §一 / §二 物理数据，零新增外部源） ----

_OIL_CHOKEPOINTS = (
    ("Strait of Hormuz", "霍尔木兹海峡", "全球 ~20% 海运原油咽喉"),
    ("Bab el-Mandeb Strait", "曼德海峡(红海)", "欧亚油品/苏伊士绕行锚"),
    ("Bosporus Strait", "博斯普鲁斯海峡(黑海)", "俄/哈黑海原油出海口"),
)
_CN_OIL_PORTS = (
    "port824",   # 宁波
    "port1429",  # 舟山(鱼山石化)
    "port1069",  # 青岛
    "port1070",  # 董家口
    "port273",   # 大连
    "port484",   # 惠州
    "port1409",  # 洋浦
    "port1426",  # 湛江
)


def _render_maritime_link(c):
    """汇总既有 chokepoints_daily / freight_daily / ports_daily 的原油物理运输脉搏；三表均空则静默跳过。"""
    rows = []
    meta = {}

    # 1. 油轮运价 BDTI / BCTI（日频最灵敏）
    for fid, label, note in (
        ("BDTI", "原油轮运价 BDTI", "VLCC/油轮即期景气(联动美油出口与长航距绕行)"),
        ("BCTI", "成品油轮运价 BCTI", "白油/成品油跨区套利热度"),
    ):
        try:
            frows = c.execute(
                "SELECT date, value FROM freight_daily WHERE index_id=? AND value IS NOT NULL "
                "ORDER BY date", (fid,)).fetchall()
        except Exception:  # noqa: BLE001
            frows = []
        if not frows:
            continue
        st = indicators.stats(frows)
        last_d, last_v = frows[-1]
        base_d = (_date.fromisoformat(last_d) - _td(days=28)).isoformat() if _iso_date(last_d) else ""
        base_cand = [v for d, v in frows if d <= base_d]
        chg4w = (100.0 * (last_v - base_cand[-1]) / base_cand[-1]) if (base_cand and base_cand[-1]) else None
        pct = st.get("pct")
        rows.append(
            f"<tr><td>{_esc(label)}<span class='s6-badge'>§一运价</span></td>"
            f"<td class='note'>{_esc(last_d)}</td><td><b>{last_v:,.0f} 点</b></td>"
            f"<td>{'—' if chg4w is None else _signed_price(chg4w, 'demand', 1, '%')}</td>"
            f"<td>{'—' if pct is None else f'分位 {pct:.0f}%'} {_esc(st.get('status', ''))}</td>"
            f"<td class='note'>{_esc(note)}</td></tr>")
        if fid == "BDTI":
            meta["maritime_bdti"] = round(last_v, 1)
            meta["maritime_bdti_as_of"] = last_d

    # 2. 战略海峡油轮通行（近 14 日均 vs 前 14 日均）
    for pname, label, note in _OIL_CHOKEPOINTS:
        try:
            crows = c.execute(
                "SELECT date, n_tanker FROM chokepoints_daily WHERE portname=? AND n_tanker IS NOT NULL "
                "ORDER BY date", (pname,)).fetchall()
        except Exception:  # noqa: BLE001
            crows = []
        if not crows:
            continue
        last_d = crows[-1][0]
        if _iso_date(last_d) is None:
            continue
        cut14 = (_date.fromisoformat(last_d) - _td(days=14)).isoformat()
        cut28 = (_date.fromisoformat(last_d) - _td(days=28)).isoformat()
        r14 = [v for d, v in crows if d > cut14]
        p14 = [v for d, v in crows if cut28 < d <= cut14]
        if not r14:
            continue
        avg14 = sum(r14) / len(r14)
        chg14 = (100.0 * (avg14 - sum(p14) / len(p14)) / (sum(p14) / len(p14))) if (p14 and sum(p14)) else None
        st = indicators.stats(crows)
        pct = st.get("pct")
        rows.append(
            f"<tr><td>{_esc(label)} · 油轮<span class='s6-badge'>§一海峡</span></td>"
            f"<td class='note'>{_esc(last_d)}</td><td><b>{avg14:.1f} 艘/日</b><span class='note'>(14日均)</span></td>"
            f"<td>{'—' if chg14 is None else f'{chg14:+.1f}% (较前14日)'}</td>"
            f"<td>{'—' if pct is None else f'分位 {pct:.0f}%'} {_esc(st.get('status', ''))}</td>"
            f"<td class='note'>{_esc(note)}</td></tr>")
        if pname == "Strait of Hormuz":
            meta["maritime_hormuz_tankers_14d"] = round(avg14, 1)

    # 3. 中国 8 大核心油气港油轮挂靠（近 30 日均 + 同比，直接旁证中国原油到港节奏）
    try:
        ph = ",".join("?" * len(_CN_OIL_PORTS))
        prows = c.execute(
            f"SELECT date, SUM(portcalls_tanker) FROM ports_daily "
            f"WHERE portid IN ({ph}) AND portcalls_tanker IS NOT NULL GROUP BY date ORDER BY date",
            _CN_OIL_PORTS,
        ).fetchall()
    except Exception:  # noqa: BLE001
        prows = []
    if prows and _iso_date(prows[-1][0]):
        last_d = prows[-1][0]
        cut30 = (_date.fromisoformat(last_d) - _td(days=30)).isoformat()
        r30 = [v for d, v in prows if d > cut30]
        avg30 = sum(r30) / len(r30) if r30 else None
        st = indicators.stats(prows, seasonal=True)
        pct, yoy = st.get("pct"), st.get("yoy")
        if avg30 is not None:
            rows.append(
                f"<tr><td>中国 8 大油气港 · 油轮挂靠<span class='s6-badge'>§二港口</span></td>"
                f"<td class='note'>{_esc(last_d)}</td><td><b>{avg30:.1f} 艘/日</b><span class='note'>(30日均)</span></td>"
                f"<td>{'—' if yoy is None else _signed_price(yoy, 'demand', 1, '% 同比')}</td>"
                f"<td>{'—' if pct is None else f'同季分位 {pct:.0f}%'} {_esc(st.get('status', ''))}</td>"
                "<td class='note'>宁波/舟山/青岛/董家口/大连/惠州/洋浦/湛江合计(旁证中国原油到港需求)</td></tr>")
            meta["maritime_cn_oil_ports_30d"] = round(avg30, 1)

    if not rows:
        return "", {}
    html = (
        "<h3 id='en-maritime'>⑧ 跨境实体与油运交叉印证（直连 §一海峡/运价 · §二中国油气港）</h3>"
        "<table><tr><th>物理通道 / 运价</th><th>数据至</th><th>最新水平</th><th>边际变化</th><th>历史分位</th><th>读法</th></tr>"
        + "".join(rows) + "</table>"
        "<p class='note'>油轮运价与海峡/港口存在 1–2 周发布差：海峡油轮骤降若伴随 BDTI 飙升=真实断流/绕行；"
        "中国油气港挂靠走强+JODI 隐含补库为正=亚洲实物买盘落地。详细曲线见 <a href='#s1'>§一</a> 与 <a href='#s2'>§二</a>。</p>"
    )
    return html, meta
