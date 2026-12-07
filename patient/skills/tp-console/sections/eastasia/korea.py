"""§八.1 韩国外贸晴雨表：旬报总量、KCS 性质分类环比矩阵、HS 分解与 MOTIE 先行归因。"""
from collections import defaultdict as _dd

from tp import charts, indicators, krzh

from .common import _badge, _f, _flow_gate, _mend, _pmm, _render_mom_matrix

_SEG_LBL = {"P1": "上旬 1-10", "P2": "累计 1-20", "M": "全月"}


def render_korea(conn, charts_dir):
    """八.1 韩国板块（① 旬报总量 → ② KCS 矩阵/HS 分解/自同比/崩塌榜 → ③ MOTIE 归因）。"""
    H = []
    A = H.append

    A(f"<h3 id='ea-kr'>八.1、韩国外贸晴雨表{_badge()}</h3>")

    kf = conn.execute(
        "SELECT period, seg, basis, exp_usd, imp_usd, balance_usd FROM korea_flash "
        "ORDER BY period DESC,"
        " CASE seg WHEN 'M' THEN 3 WHEN 'P2' THEN 2 WHEN 'P1' THEN 1 ELSE 0 END DESC,"
        " CASE basis WHEN 'final' THEN 2 ELSE 1 END DESC LIMIT 60").fetchall()
    kv = {(r[0], r[1], r[2]): r[3] for r in conn.execute(
        "SELECT period, seg, basis, verdict FROM korea_verify")}

    def _vcell(key):
        v = kv.get(key)
        if not v or v == "unreachable":
            return "<span class='note'>—</span>"
        return {"verified": "✓", "semis_only": "△", "none": "·",
                "corrected": "✓*", "mismatch": "<b>✗</b>",
                "needs_review": "<b>✗</b>"}.get(v, v[:2])

    A("<h4>进出口变化 ①:总量</h4>")
    if not kf:
        A("<p class='note'>⏳ 旬报待采集(skills/src-korea/customs.py)。</p>")
    else:
        _spos = {}
        for _r in kf:
            _k = (_r[1], _r[0][:7])
            if _k not in _spos or _r[2] == "final":
                _spos[_k] = _r

        def _mm_cell(r, idx):
            _b = _spos.get((r[1], _pmm(r[0][:7])))
            if not _b or not _b[idx] or r[idx] is None:
                return "<td><span class='note'>—</span></td>"
            pct = 100.0 * (r[idx] / _b[idx] - 1)
            cls = " class='neg'" if pct < 0 else ""
            return f"<td{cls}>{pct:+.1f}%</td>"

        _fin_pairs = {(r[0], r[1]) for r in kf if r[2] == "final"}
        _kf_show = [r for r in kf if r[2] == "final" or (r[0], r[1]) not in _fin_pairs]
        _cur = kf[0][0][:7]
        _cur_m = int(_cur[:4]) * 12 + int(_cur[5:7])
        _slim = [r for r in _kf_show
                 if r[0][:7] == _cur
                 or (_cur_m - (int(r[0][:4]) * 12 + int(r[0][5:7])) in (1, 2, 3, 4, 5, 6)
                     and r[1] == "M")]
        A("<table><tr><th>期</th><th>口径</th><th>出口(亿$)</th>"
          "<th>出口环比</th><th>进口(亿$)</th><th>进口环比</th>"
          "<th>收支(亿$)</th><th>验</th></tr>"
          + "".join(
              f"<tr><td>{r[0]}</td>"
              f"<td class='note'>{_SEG_LBL.get(r[1], r[1])}·{'暂' if r[2] == 'prelim' else '确'}</td>"
              f"<td>{_f(r[3] / 100.0, 1)}</td>{_mm_cell(r, 3)}"
              f"<td>{_f(r[4] / 100.0, 1)}</td>{_mm_cell(r, 4)}"
              f"<td>{_f(r[5] / 100.0, 1) if r[5] is not None else '—'}</td>"
              f"<td>{_vcell((r[0], r[1], r[2]))}</td></tr>"
              for r in _slim)
          + "</table>")

        m_pre = [(d, v) for d, v in conn.execute(
            "SELECT period, exp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='prelim' ORDER BY period") if v is not None]
        m_fin = [(d, v) for d, v in conn.execute(
            "SELECT period, exp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='final' ORDER BY period") if v is not None]
        _kmx_last = conn.execute(
            "SELECT MAX(month) FROM korea_kcs_item WHERE flow='X' AND lvl=3"
        ).fetchone()[0]
        _shade = None
        if _kmx_last and m_fin:
            _t0 = _pmm(_kmx_last, 11)
            _shade = (f"{_t0}-01", _mend(_kmx_last),
                      f"② 环比矩阵覆盖的近 12 个月({_t0} 起)")
        if charts.tenday_lines_chart(
                {"暂报": [(d, v / 100.0) for d, v in m_pre],
                 "确报": [(d, v / 100.0) for d, v in m_fin]},
                "韩国出口月度:暂报 vs 确报(亿美元)",
                charts_dir / "ea_kr_ksm.svg", shade=_shade):
            A("<figure><img src='charts/ea_kr_ksm.svg' "
              "alt='韩国出口月度暂报vs确报' loading='lazy'></figure>")

        m_pre_i = [(d, v) for d, v in conn.execute(
            "SELECT period, imp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='prelim' ORDER BY period") if v is not None]
        m_fin_i = [(d, v) for d, v in conn.execute(
            "SELECT period, imp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='final' ORDER BY period") if v is not None]
        if charts.tenday_lines_chart(
                {"暂报": [(d, v / 100.0) for d, v in m_pre_i],
                 "确报": [(d, v / 100.0) for d, v in m_fin_i]},
                "韩国进口月度:暂报 vs 确报(亿美元)",
                charts_dir / "ea_kr_ksm_imp.svg", shade=_shade):
            A("<figure><img src='charts/ea_kr_ksm_imp.svg' "
              "alt='韩国进口月度暂报vs确报' loading='lazy'></figure>")

    # —— 韩国 ② KCS 성질별 L3 出口/进口矩阵 + HS 分解 + 自同比榜 + 去向崩塌榜 ——
    _si, _si_name = _dd(list), {}
    for _c, _n, _m, _v in conn.execute(
            "SELECT code, name, month, usd FROM korea_kcs_item "
            "WHERE flow='X' AND lvl=3 AND usd IS NOT NULL ORDER BY code, month"):
        _si[_c].append((_m, _v))
        _si_name[_c] = _n

    if not _si:
        A("<p class='note'>⏳ 性质分类品目数据待采集(skills/src-korea/kcs.py)。</p>")
    else:
        _tot = {}
        for _lst in _si.values():
            for _m, _v in _lst:
                _tot[_m] = _tot.get(_m, 0.0) + _v
        _tms = sorted(_tot)
        _last = _tms[-1]
        _pm1 = _pmm(_last, 1)
        _klasty = f"{int(_last[:4]) - 1}{_last[4:]}"

        def _cn(c):
            return krzh.item_cn(_si_name.get(c, c))

        A(_flow_gate())
        _mx_html, _meta_x = _render_mom_matrix(_si, _cn, _tot, "出口", tms=_tms)
        H.extend(_mx_html)
        _momw = _meta_x["momw"]

        _kmv2, _kmv2i = {}, {}
        for _h, _m2, _e2, _i2 in conn.execute(
                "SELECT hs, month, exp_usd, imp_usd FROM korea_kcs_monthly "
                "WHERE month IN (?, ?, ?)", (_last, _pm1, _klasty)):
            _kmv2[(_h, _m2)] = _e2
            _kmv2i[(_h, _m2)] = _i2

        _pd, _pdi = {}, {}
        for _h, _cy, _v in conn.execute(
                "SELECT hs, cnty_nm, exp_usd FROM korea_kcs_partner "
                "WHERE month=? AND exp_usd IS NOT NULL", (_last,)):
            _pd.setdefault(_h, []).append((_v, _cy))
        for _h, _cy, _v in conn.execute(
                "SELECT hs, cnty_nm, imp_usd FROM korea_kcs_partner "
                "WHERE month=? AND imp_usd IS NOT NULL", (_last,)):
            _pdi.setdefault(_h, []).append((_v, _cy))

        def _dest(h, imp=False):
            lst = (_pdi if imp else _pd).get(h)
            if not lst:
                return "<span class='note'>—</span>"
            return " · ".join(
                f"{krzh.item_cn(_cy)} {_v / 1e8:.1f}"
                for _v, _cy in sorted(lst, reverse=True)[:2])

        def _hs3(c, base_m, vals, cmap):
            _mv = []
            for _h in (cmap.get(c) or ()):
                _a, _b = vals.get((_h, _last)), vals.get((_h, base_m))
                if _a is not None and _b is not None and _a != _b:
                    _mv.append((_a - _b, _h, _a))
            _mv.sort(key=lambda t: abs(t[0]), reverse=True)
            return _mv[:3]

        def _top_tbl(momw, si_map, nm_fn, base_m, imp=False):
            _rank = sorted((c for c in momw if momw[c][-1] is not None),
                           key=lambda c: -abs(momw[c][-1]))
            if not _rank:
                return
            _vals, _cmap = (_kmv2i, krzh.M_SI2HS) if imp else (_kmv2, krzh.X_SI2HS)
            _top = _rank[0]
            _cls = "tag-top" if momw[_top][-1] >= 0 else "tag-topn"
            _tag = f"<span class='{_cls}'>贡献第1</span>"
            _mv = _hs3(_top, base_m, _vals, _cmap)
            _rows = []
            if not _mv:
                _cv = dict(si_map[_top]).get(_last)
                _rows.append(
                    f"<tr><td style='text-align:left'><b>{nm_fn(_top)}</b> {_tag}</td>"
                    f"<td>{momw[_top][-1] / 1e8:+.1f}</td>"
                    + (f"<td>{_cv / 1e8:.1f}</td>" if _cv is not None else "<td>—</td>")
                    + "<td class='note'>—</td></tr>")
            else:
                for _i2, (_d2, _h, _a2) in enumerate(_mv):
                    _cat = ("" if _i2 else
                            f"<td rowspan='{len(_mv)}' style='text-align:left'>"
                            f"<b>{nm_fn(_top)}</b> {_tag}</td>")
                    _rows.append(
                        f"<tr>{_cat}<td style='text-align:left'>{krzh.HS_CN.get(_h, _h)}</td>"
                        f"<td class='note'>{_h}</td><td>{_d2 / 1e8:+.1f}</td>"
                        f"<td>{_a2 / 1e8:.1f}</td>"
                        f"<td style='text-align:left'>{_dest(_h, imp)}</td></tr>")
            A("<p class='note' style='border-top:1px solid #e5e7eb;"
              "padding-top:4px;margin-bottom:2px'><b>本月贡献第一</b></p>"
              "<table class='mtx' style='width:auto'><tr><th>品类</th>"
              + ("<th>HS 商品</th><th>码</th>" if _mv else "")
              + f"<th>环比Δ</th><th>{'本期进口' if imp else '本期出口'}</th>"
              f"<th>{'主要来源(亿$)' if imp else '主要去向(亿$)'}</th></tr>"
              + "".join(_rows) + "</table>")

        _top_tbl(_momw, _si, _cn, _pm1)

        # 品类自同比榜(HS4 去年同月 >= 1 亿$)
        _h4c, _h4p = {}, {}
        for (_h, _m2), _v in _kmv2.items():
            if _v:
                if _m2 == _last:
                    _h4c[_h[:4]] = _h4c.get(_h[:4], 0.0) + _v
                elif _m2 == _klasty:
                    _h4p[_h[:4]] = _h4p.get(_h[:4], 0.0) + _v
        _sy = sorted(
            (100.0 * (_h4c[_h4] - _h4p[_h4]) / _h4p[_h4], _h4,
             _h4c[_h4], _h4c[_h4] - _h4p[_h4])
            for _h4 in set(_h4c) & set(_h4p) if _h4p[_h4] >= 1e8)
        _dn3 = [r for r in _sy if r[0] < 0][:3]
        _up3 = [r for r in reversed(_sy) if r[0] > 0][:3]
        if _dn3 or _up3:
            def _syrow(y, h4, cv, dv, lab):
                _t3 = (f" <span class='{'tag-top' if y > 0 else 'tag-topn'}'>{lab}</span>"
                       if lab else "")
                return (f"<tr><td style='text-align:left'>{krzh.HS_CN.get(h4, h4)}{_t3}</td>"
                        f"<td class='note'>{h4}</td>"
                        f"<td><span class='{'RED' if y > 0 else 'neg'}'>{y:+.0f}%</span></td>"
                        f"<td>{cv / 1e8:.1f}</td><td>{dv / 1e8:+.1f}</td></tr>")

            _srows = ([_syrow(*r, "跌幅前3" if not i else "") for i, r in enumerate(_dn3)]
                      + [_syrow(*r, "涨幅前3" if not i else "") for i, r in enumerate(_up3)])
            A(f"<p class='note' style='border-top:1px solid #e5e7eb;"
              f"padding-top:4px;margin-bottom:2px'><b>品类自同比榜({_last},较去年同月)</b></p>"
              "<table class='mtx' style='width:auto'>"
              "<tr><th>HS 商品</th><th>码</th><th>自身同比</th>"
              "<th>本期出口</th><th>同比Δ</th></tr>" + "".join(_srows) + "</table>")

        # 去向崩塌榜(HS4×目的国,去年同月 >= 0.5 亿$)
        _d2 = {}
        for _h4, _cy, _c, _p in conn.execute(
                "SELECT substr(hs,1,4), cnty_nm, "
                "SUM(CASE WHEN month=? THEN exp_usd ELSE 0 END), "
                "SUM(CASE WHEN month=? THEN exp_usd ELSE 0 END) "
                "FROM korea_kcs_partner WHERE month IN (?, ?) "
                "AND exp_usd IS NOT NULL GROUP BY 1, 2",
                (_last, _klasty, _last, _klasty)):
            if _c is not None and _p is not None and _p:
                _d2.setdefault(_h4, []).append((_c, _p, _cy))
        _excl = {r[1] for r in _dn3}
        _sy_tot = {r[1]: r[0] for r in _sy}
        _cand = []
        for _h4 in set(_h4c) & set(_h4p):
            if _h4 in _excl:
                continue
            worst = None
            for _c, _p, _cy in _d2.get(_h4, ()):
                if _p >= 0.5e8 and _c < _p and krzh.CAT_CN.get(_cy):
                    _y2 = 100.0 * (_c - _p) / _p
                    if worst is None or _y2 < worst[0]:
                        worst = (_y2, _cy, _c, _c - _p)
            if worst is not None:
                _cand.append((worst[0], _h4, worst[1], worst[2], worst[3]))
        _cand.sort()
        _dst3 = _cand[:3]
        if _dst3:
            def _dsrow(y, h4, cy, cv, dv, lab):
                _t4 = f" <span class='tag-topn'>{lab}</span>" if lab else ""
                _tv = _sy_tot.get(h4)
                if _tv is not None:
                    _tcls = "RED" if _tv > 0 else ("neg" if _tv < 0 else "note")
                    _tot_h = f"<span class='{_tcls}'>{_tv:+.0f}%</span>"
                else:
                    _tot_h = "—"
                return (f"<tr><td style='text-align:left'>{krzh.HS_CN.get(h4, h4)}{_t4}</td>"
                        f"<td class='note'>{h4}</td>"
                        f"<td style='text-align:left'>{krzh.item_cn(cy)}</td>"
                        f"<td><span class='neg'>{y:+.0f}%</span></td>"
                        f"<td>{cv / 1e8:.1f}</td><td>{dv / 1e8:+.1f}</td>"
                        f"<td>{_tot_h}</td></tr>")

            A(f"<p class='note' style='border-top:1px solid #e5e7eb;"
              f"padding-top:4px;margin-bottom:2px;margin-top:8px'>"
              f"<b>去向崩塌榜({_last},品类×目的国)</b></p>"
              "<table class='mtx' style='width:auto'>"
              "<tr><th>HS 商品</th><th>码</th><th>对(目的国)</th>"
              "<th>该去向同比</th><th>本期出口</th><th>同比Δ</th>"
              "<th>品类总额</th></tr>"
              + "".join(_dsrow(*r, "去向崩塌前3" if not i else "")
                        for i, r in enumerate(_dst3))
              + "</table>"
              "<p class='note' style='margin-top:2px'>上表按品类自身同比"
              "排序(贡献第一按金额,小基数品类被挤压/起飞时会沉底);下表按"
              "品类×目的国——总额被对冲腿掩盖的分市场挤压在此显形(对照列"
              "=品类总额同比)。基数门槛:上表去年同月≥1亿$、下表目的国"
              "≥0.5亿$。</p>")

        # 进口侧矩阵 + 本月贡献第一
        _siM, _siM_name = _dd(list), {}
        for _c, _n, _m, _v in conn.execute(
                "SELECT code, name, month, usd FROM korea_kcs_item "
                "WHERE flow='M' AND lvl=3 AND usd IS NOT NULL ORDER BY code, month"):
            _siM[_c].append((_m, _v))
            _siM_name[_c] = _n

        def _cnM(c):
            return krzh.item_cn(_siM_name.get(c, c))

        _totM = {}
        for _lst in _siM.values():
            for _m, _v in _lst:
                _totM[_m] = _totM.get(_m, 0.0) + _v
        A(_flow_gate(imp=True))
        if _totM:
            _mi_html, _meta_m = _render_mom_matrix(_siM, _cnM, _totM, "进口", tms=_tms)
            H.extend(_mi_html)
            _top_tbl(_meta_m["momw"], _siM, _cnM, _pm1, imp=True)
        else:
            A("<p class='note'>⏳ 进口侧品目级待采集。</p>")

        # ③ MOTIE 20 品目月内先行归因(KCS 月度未到窗口期显示)
        _mt_last = conn.execute(
            "SELECT MAX(month) FROM korea_motie WHERE kind='item'"
        ).fetchone()[0]
        if _mt_last and _mt_last > _last:
            _mi = [(n, v, y) for n, v, y in conn.execute(
                "SELECT name, value_usd, yoy FROM korea_motie "
                "WHERE month=? AND kind='item' AND value_usd IS NOT NULL",
                (_mt_last,))]
            _md = sorted(
                ((v - v / (1 + y / 100.0), n, v, y)
                 for n, v, y in _mi if y is not None and y > -100),
                reverse=True)
            _mdt = sum(d for d, *_ in _md)
            _cov = (_mi and _tot.get(_last)
                    and sum(v for _, v, _ in _mi) * 1e6 / _tot[_last]) or None
            _md_show = _md[:5] + (_md[-2:] if len(_md) > 7 else [])
            if _mdt:
                A(f"<h4>进出口变化 ③:月内先行归因(MOTIE 20 品目行,{_mt_last})</h4>"
                  "<table><tr><th>品目</th><th>出口(亿$/YoY)</th>"
                  "<th>Δ亿$</th><th>贡献率</th></tr>"
                  + "".join(
                      f"<tr><td>{krzh.item_cn(n)}</td>"
                      f"<td>{v / 100.0:.1f}<br><span class='note'>{indicators.fmt_yoy(y)}</span></td>"
                      f"<td>{d / 100.0:+.1f}</td><td>{d / _mdt:+.0%}</td></tr>"
                      for d, n, v, y in _md_show)
                  + "</table>"
                  "<p class='note'>注:MTI 产业分类≠海关分类,只作方向先行"
                  + (f",覆盖总量约 {_cov:.0%}" if _cov else "")
                  + ";KCS 月度约 12 日到后本块让位。</p>")

    return H
