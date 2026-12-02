#!/usr/bin/env python3
"""东亚外贸快源控制台渲染模块（§九：韩国·台湾·越南，迁自 ship-pulse）。

对外暴露 EASTASIA_CSS 与 render_section(conn, cfg, charts_dir)，由 reality_console.py 调用。
"""
import calendar
import html as _html
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

_CONSOLE_DIR = Path(__file__).resolve().parent
_PATIENT_ROOT = _CONSOLE_DIR.parent.parent
for _p in (str(_PATIENT_ROOT), str(_CONSOLE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ea_charts as charts  # noqa: E402
from tp import db, indicators, koreakcs, krzh, vietnam  # noqa: E402

ROOT = db.REPO_ROOT / "reality_console"
CHARTS = ROOT / "charts"

EASTASIA_CSS = """
.topnav{display:flex;flex-wrap:wrap;gap:6px 12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px 12px;margin:10px 0 18px;font-size:.86em}
.topnav a{color:#2563eb;text-decoration:none;white-space:nowrap}
.topnav a:hover{text-decoration:underline}
.RED{color:#dc2626;font-weight:bold}
.dim{color:#94a3b8}
.mtx{border-collapse:collapse;font-variant-numeric:tabular-nums}
.mtx th,.mtx td{padding:5px 8px;text-align:right;white-space:nowrap}
.mtx th:first-child,.mtx td:first-child{text-align:left}
.mtx th:last-child,.mtx td:last-child{text-align:left}
.mtx tr.tot-row td{background:#f8fafc;border-bottom:1.5px solid #94a3b8;font-weight:600}
.mtx tr.rest-row td{border-top:1px solid #cbd5e1;color:#64748b}
.mtx tr.hit td{background:#eff6ff}
.mtx th.cur,.mtx td.cur{border-left:1px solid #cbd5e1;border-right:1px solid #cbd5e1}
.mtx td.cur{font-weight:600}
.mtx td.dim{color:#94a3b8}
.cat-cell{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.tag-new{font-size:11px;color:#0369a1;background:#f0f9ff;border:1px solid #bae6fd;border-radius:3px;padding:0 4px;font-weight:500}
.tag-top{font-size:11px;color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;border-radius:3px;padding:0 4px;font-weight:500}
/* ▍出口侧/▍进口侧 分隔线字号=本节"进出口变化 ①/③"小标题(h4,浏览器默认 1em;
   ship-pulse 原为 h3 的 1.17em,迁入后降为 §九 内的子标题,保持"与 ① 一样"的裁决) */
.flow-gate{margin:18px 0 6px;padding-top:6px;border-top:2px solid #f59e0b;color:#92400e;font-size:1em;font-weight:600;display:flex;align-items:center;gap:10px}
.flow-gate::after{content:"";flex:1;border-top:1px solid #fde68a}
.flow-gate-x{border-top-color:#2563eb;color:#1e3a8a}
.flow-gate-x::after{border-top-color:#93c5fd}
.tag-topn{font-size:11px;color:#15803d;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:3px;padding:0 4px;font-weight:500}
.tag-cnt{font-size:11px;color:#94a3b8}
.tag-fade{font-size:11px;color:#64748b}
.mtx tr.fade-sep td{text-align:left;font-size:11px;color:#64748b;background:#f8fafc;border-top:1px dashed #cbd5e1;padding:3px 8px}
.mtx tr.fade-row td{color:#64748b}
.mtx td.spk{text-align:center;padding:2px 6px}
.neg{color:#15803d}
.mtx tr.imp-row td{background:#fffbeb;border-top:1.5px solid #f59e0b}
details ul.note{margin:6px 0;padding-left:18px;line-height:1.55}
.lay{color:#fff;font-size:.72em;padding:2px 8px;border-radius:10px;font-weight:bold;margin-left:6px;white-space:nowrap;vertical-align:middle}
.l-phy{background:#16a34a}
"""

BADGE = {"实体": "l-phy"}


# ---- DB → HTML 边界转义(2026-12-01 迁入本项目时按 tp-console 安全红线加固)----
# 原 ship-pulse tools/console.py 不做任何转义:关税厅/KCS/MOF/NSO/媒体标题等外部
# 文本经 f-string 直落 HTML。这里把渲染代码拿到的连接换成只读视图:execute 的
# 结果集中所有文本列先转义(含引号,防属性上下文逃逸),渲染层无需逐处记忆。
def _esc_json(o):
    if isinstance(o, str):
        return _html.escape(o, quote=True)
    if isinstance(o, list):
        return [_esc_json(x) for x in o]
    if isinstance(o, dict):
        return {k: _esc_json(x) for k, x in o.items()}
    return o


def _esc_leaf(v):
    """单个列值:JSON 文本先解析再逐叶子转义后重序列化——渲染层随后要
    json.loads 取 basis/balance/verdict 等结构字段,整体转义会破坏 JSON;
    解析失败按普通文本转义。"""
    if not isinstance(v, str):
        return v
    if v.lstrip()[:1] in ("{", "["):
        try:
            return json.dumps(_esc_json(json.loads(v)), ensure_ascii=False)
        except ValueError:
            pass
    return _html.escape(v, quote=True)


class _EscRows:
    """已取出行集:可迭代 + fetchone/fetchall,文本列已转义。"""
    __slots__ = ("_rows",)

    def __init__(self, rows):
        self._rows = [tuple(_esc_leaf(v) for v in r) for r in rows]

    def __iter__(self):
        return iter(self._rows)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _EscapedConn:
    __slots__ = ("_conn",)

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, *args):
        return _EscRows(self._conn.execute(sql, *args).fetchall())

# 矩阵行门槛(2026-11-22 用户裁决"贡献度低的删除,淡出同样"):
# 末月环比|Δ|≥3亿$ 才进榜,榜内与淡出行同槛;被删行自动并入
# "其余合计",口径闭合不变。榜尾 1~2 亿的行=月度噪声,不承载交易信息。
ROW_MIN = 3e8


def _badge(layer):
    return f'<span class="lay {BADGE[layer]}">{layer}</span>'


def _f(v, dig=0, suffix=""):
    return indicators.fmt(v, dig, suffix)


def _fast_country_block(conn, code, title, figp, anchor_id=None):
    """快源国家月度板块①:台湾 MOF/越南 NSO(数据=partner_monthly,数据源
    与端点判例=MANUAL §5.16/§5.18;两国规格一致,差异只在参数)。

    展示与〇.1 韩国板块①逐项同构(2026-11-24 用户裁决"台湾和越南的展示
    应该和韩国一样",模板=docs/KOREA-MODULE-TEMPLATE.md):标题行(无副
    标题)→h3①总量→总量表(列与韩国旬表逐字同构)→出口/进口月度双图。
    原 h2 副标题/主线句/报头/表题/读法/进口结构句随韩国同款裁决下屏,
    原文存档 MANUAL §7.16。数据层决定的差异(判例留 MANUAL):台/越无
    旬报→表内只有全月行(最新月+上 6 个月,对齐韩国"本月+上六个月
    全月"的节奏);发布值修订不留痕→图只有一条线(韩国=暂/确双线)。
    """
    rows = conn.execute(
        "SELECT date, exp_total, imp_total, exp_to_chn, imp_from_chn,"
        " extra FROM partner_monthly WHERE country=? ORDER BY date",
        (code,)).fetchall()
    _aid = f" id='{anchor_id}'" if anchor_id else ""
    out = [f"<h3{_aid}>{title}{_badge('实体')}</h3>",
           "<h4>进出口变化 ①:总量</h4>"]
    if not rows:
        out.append(f"<p class='note'>⏳ 待采集(采集器与端点判例见 "
                   f"tp-collect/collectors.md 的 "
                   f"{'src-vietnam' if code == 'VN' else 'src-taiwan'})。</p>")
        return out
    by_date = {r[0]: r for r in rows}

    def _pmm(d, k=1):
        t = int(d[:4]) * 12 + int(d[5:7]) - 1 - k
        return f"{t // 12}-{t % 12 + 1:02d}"

    def _basis_tag(r, is_newest):
        """口径列(〇.1 同款语义):初=初步值,确=已被修订覆盖的值。
        TW=MOF 初步值体系,最新月恒初、次月发布时被修订覆盖→确;
        VN=basis=fast(NSO 快报补位)为初,E 表终值覆盖后为确
        (vnfast 2026-11-17 判例,basis 消失自动翻确)。"""
        if code == "TW":
            return "初" if is_newest else "确"
        try:
            _bx = json.loads(r[5]).get("basis") if r[5] else None
        except ValueError:
            _bx = None
        return "初" if _bx == "fast" else "确"

    def _mom_cell(cur, prev):
        if prev is not None and prev and cur is not None:
            cls = " class='neg'" if cur < prev else ""
            return (f"<td{cls}>{100.0 * (cur / prev - 1):+.1f}%</td>"
                    if cur else "<td>—</td>")
        return "<td>—</td>"

    # 验列=外部媒体交叉验证:台湾读 tw_verify 真值(Google News 繁体检索
    # 管线,2026-11-22 建),越南未建恒 —,不冒充;符号与无记录样式同〇.1
    _vv = ({d: v for d, v in conn.execute(
        "SELECT date, verdict FROM tw_verify")} if code == "TW" else {})

    def _vcell(d):
        return {"verified": "✓", "none": "·", "mismatch": "<b>✗</b>"}.get(
            _vv.get(d), "<span class='note'>—</span>")

    # 总量表:列结构/列名=〇.1 旬表逐字同构(含口径/验两列)
    out.append("<table><tr><th>期</th><th>口径</th><th>出口(亿$)</th>"
               "<th>出口环比</th><th>进口(亿$)</th><th>进口环比</th>"
               "<th>收支(亿$)</th><th>验</th></tr>")
    for r in rows[-7:][::-1]:
        _p = by_date.get(_pmm(r[0]))
        try:
            _exr = json.loads(r[5]) if r[5] else {}
        except ValueError:
            _exr = {}
        _br = _exr.get("balance")
        # VN 收支现算(2026-11-24 用户裁决"渲染层现算"):NSO 结构化表无
        # 收支列、extra 无官方 balance(采集侧缺口判例,曾恒 —);韩/台
        # 官方收支经逐月验证恒等于 出口−进口(韩旬报 774.0−503.0=271.0、
        # 台 6/6 月逐位一致)→现算与官方口径同构,初/确语义随口径列不变
        if (_br is None and code == "VN"
                and r[1] is not None and r[2] is not None):
            _br = r[1] - r[2]
        out.append(
            f"<tr><td>{r[0]}</td>"
            f"<td class='note'>全月·{_basis_tag(r, r is rows[-1])}</td>"
            f"<td>{_f(r[1] / 100.0, 1)}</td>"
            + _mom_cell(r[1], _p[1] if _p else None)
            + f"<td>{_f(r[2] / 100.0, 1)}</td>"
            + _mom_cell(r[2], _p[2] if _p else None)
            + (f"<td>{_f(_br / 100.0, 1)}</td>" if _br is not None
               else "<td>—</td>")
            + f"<td>{_vcell(r[0])}</td></tr>")
    out.append("</table>")

    # 出口/进口月度双图(〇.1 kr_ksm/kr_ksm_imp 同位):单序列——台/越发布
    # 值修订不留痕,无暂/确双线;单线不画图例(标签与标题重复),线色取
    # 韩国确报主线同色;数据点落月末、底纹带=②矩阵 12 个月窗口且标签带
    # 窗口起点——均与韩国同款(越南品目滞后时带止于矩阵锚月,不再错位)
    _cname = {"TW": "台湾", "VN": "越南"}[code]
    _sx, _tx = (_tw_series if code == "TW" else _vn_series)(conn, "X")
    _mx = _mx_last(_sx, _tx) if _sx else rows[-1][0]
    _t0 = _pmm(_mx, 11)
    _shd = (f"{_t0}-01", _mend(_mx),
            f"② 环比矩阵覆盖的近 12 个月({_t0} 起)")
    for _lbl, _col, _fn in (("出口", 1, "exp"), ("进口", 2, "imp")):
        _pts = [(_mend(r[0]), r[_col] / 100.0) for r in rows
                if r[_col] is not None]
        if charts.tenday_lines_chart(
                {_lbl: _pts}, f"{_cname}{_lbl}月度(亿美元)",
                CHARTS / f"ea_{figp}_{_fn}_m.svg", shade=_shd,
                legend=False, color="#2563eb"):
            out.append(f"<figure><img src='charts/ea_{figp}_{_fn}_m.svg' "
                       f"alt='{_cname}{_lbl}月度' loading='lazy'></figure>")
    return out


def _mend(ym):
    """'YYYY-MM' → 月末日期串(韩国旬表 period 即段末/月末,台/越月度点
    与底纹带同此落位)。"""
    return f"{ym}-{calendar.monthrange(int(ym[:4]), int(ym[5:7]))[1]:02d}"


def _mx_last(series, tot):
    """②矩阵锚月=min(总量,品目序列)最新月(VN 品目滞后 E03 一个月时
    矩阵止于品目可得月,不虚高);①双图底纹带与矩阵同取此窗口。
    任一侧为空(部分数据:品目到而 Total 行未到等)取另一侧;双空返回 None
    ——迁入 tradepulse 后 §九 与其余各节同页,不得因半份数据拖垮整页。"""
    smax = max((max(s) for s in series.values() if s), default=None)
    tmax = max(tot) if tot else None
    if smax and tmax:
        return min(tmax, smax)
    return tmax or smax


# —— 三十五裁:台越②矩阵(韩式改造,2026-11-20 用户裁决"画图展示等
#    全部按照韩国模块进行修改")。渲染器自〇.1 _render_matrix 复制
#    适配(2026-10-29 继承代码以复制方式裁决);总量锚:TW=tw_item 的
#    Total 行(表列口径,品目覆盖约 96%),VN=partner_monthly E03/E01;
#    品目域:TW 剔 Total+两子项(DRAM∈IC、晶棒∈设备)+Bicycles 年代
#    变体并轴;VN=WORLD 行按中文名并轴(英文变体同名聚和) ——

_TW_CANON = {
    "Bicycles and Other Cycles; Including Delivery Tricycles":
    "Bicycles and Other Cycles; Including Delivery Tricycles, not Motorised"}
_TW_SUB = ("Dynamic Random Access Memory",
           "Machines and Apparatus for the Manufacture of Semi")


def _tw_name(k):
    """tw_item 英文标签 → 显示名:_TW_ITEMS 前缀最长匹配中文,回退
    截断英文(零韩文判例不涉英文,〇.3 先例允许英文回退)。"""
    for lbl, cn, _main in _TW_ITEMS:
        if k.startswith(lbl):
            return cn.replace("(母项)", "")
    return k[:18] + "…" if len(k) > 19 else k


def _tw_series(conn, flow):
    """tw_item → (series={品目: {月: usd}}, tot={月: Total 行})。"""
    series, tot = {}, {}
    for m, it, v in conn.execute(
            "SELECT month, item, value_usd FROM tw_item "
            f"WHERE flow='{flow}' AND value_usd IS NOT NULL"):
        if it == "Total":
            tot[m] = v
        elif not it.startswith(_TW_SUB):
            series.setdefault(_TW_CANON.get(it, it), {})[m] = v
    return series, tot


def _tw_dest(conn, lm, flow="X"):
    """当月对大陆×对美(flow 流,品目级,亿$ 由调用方折算)。"""
    chn, usa = {}, {}
    for it, p_, v in conn.execute(
            "SELECT item, partner, value_usd FROM tw_item_partner "
            f"WHERE flow='{flow}' AND month=? AND value_usd IS NOT NULL",
            (lm,)):
        if it == "Total":
            k = "全部品目合计"      # 伙伴侧 Total 行=对大陆/对美总额
        else:
            k = _tw_name(_TW_CANON.get(it, it))
        if p_ == "CHN":
            chn[k] = v
        elif p_ == "USA":
            usa[k] = v
    return chn, usa


def _vn_series(conn, flow):
    """vn_item_monthly WORLD 行 → (series, tot);按中文名并轴,
    百万$→USD;tot=partner_monthly E03/E01(主品 Σ≈96%,其余行吃差额)。"""
    series = {}
    for g, m, v in conn.execute(
            "SELECT goods, month, value_usd_m FROM vn_item_monthly "
            f"WHERE flow='{flow}' AND dest='WORLD' AND value_usd_m "
            "IS NOT NULL"):
        cn = vietnam.GOODS_CN.get(g, g)
        d = series.setdefault(cn, {})
        d[m] = d.get(m, 0.0) + v * 1e6
    col = "exp_total" if flow == "X" else "imp_total"
    tot = {m: v * 1e6 for m, v in conn.execute(
        f"SELECT date, {col} FROM partner_monthly "
        "WHERE country='VN' AND " + col + " IS NOT NULL")}
    return series, tot


def _vn_dest(conn, lm, flow="X"):
    """当月对华×对美(flow 流,品目级,USD)。"""
    chn, usa = {}, {}
    for d_, g, v in conn.execute(
            "SELECT dest, goods, value_usd_m FROM vn_item_monthly "
            f"WHERE flow='{flow}' AND month=? AND value_usd_m IS NOT NULL "
            "AND dest IN ('China, PR','United States')", (lm,)):
        cn = vietnam.GOODS_CN.get(g, g)
        (chn if d_ == "China, PR" else usa)[cn] = v * 1e6
    return chn, usa


def _kr_matrix_2(series, names, tot, flow):
    """韩式②矩阵单张(〇.1 复制裁决适配):行=末月|Δ|前 8+淡出主力
    ≤3+其余合计;热力 P90 封顶(同比Δ/同比分位两列与 h3 尾注 2026-11-23
    随〇.1 同裁决删除;当时分位/极端月数随新破表 2026-11-24 删除停算);
    拐点=同月中位数游程≥3 双向。锚月=min(总量,品目序列)最新月
    (VN 品目滞后 E03 一个月时矩阵止于品目可得月,不虚高)。"""
    import statistics as _st
    _NW = 12
    last = _mx_last(series, tot)
    tms = [m for m in sorted(tot) if last and m <= last]
    if not tms:       # 总量锚缺位(品目先到/Total 行未到):整段让位,不出半张矩阵
        return ([], {"last": last, "momw": {}, "series": series})

    def _pmm(m, k=1):
        t = int(m[:4]) * 12 + int(m[5:7]) - 1 - k
        return f"{t // 12}-{t % 12 + 1:02d}"

    pm1 = _pmm(last, 1)

    def flip_of(t2):
        def med_mm(mm, excl=None):
            h = []
            for i in range(13, len(tms)):
                m = tms[i]
                if m[5:] == mm and m != excl:
                    pv = t2.get(_pmm(m, 1))
                    if pv:
                        h.append(t2[m] / pv - 1)
            return _st.median(h) if len(h) >= 3 else 0.0
        mom_t = (100.0 * (t2[last] / t2[pm1] - 1)
                 if t2.get(last) is not None and t2.get(pm1) else None)
        if mom_t is None:
            return None, None
        med_cur = med_mm(last[5:], excl=last)
        ex_cur = mom_t / 100.0 - med_cur
        old = "down" if ex_cur >= 0 else "up"
        run = 0
        for k in range(1, 24):
            m = _pmm(last, k)
            if t2.get(m) is None:
                break
            pv = t2.get(_pmm(m, 1))
            if not pv:
                break
            ex_m = (t2[m] / pv - 1) - med_mm(m[5:], excl=m)
            if ("up" if ex_m >= 0 else "down") == old:
                run += 1
            else:
                break
        return ((run, old, ex_cur, med_cur) if run >= 3 else None), mom_t

    out = []
    flip, mom_t = flip_of(tot)
    # (②h3 整行 2026-11-23 随〇.1 四删同步删除——分隔线已标流向;原尾注
    #  "·边际与拐点——近 N 个月环比增量矩阵(亿$,至…,<lag>)"同日先删,
    #  VN 品目滞后仍见 _mx_readnote)
    if flip:
        dirw = "走强" if flip[1] == "up" else "走弱"
        neww = "转弱" if flip[1] == "up" else "转强"
        out.append(f"<p class='warnline'>⚠ 拐点事实:扣除历史同月环比中位数"
                   f"(季节性)后,{flow}总量连续 {flip[0]} 个月{dirw},本月"
                   f"{neww}——本月环比 {indicators.fmt_yoy(mom_t)} vs "
                   f"历史 {last[5:]} 月环比中位数 {flip[3] * 100:+.1f}"
                   "%。下表回答'谁在减速、谁在接棒'。</p>")
    mwin = tms[-_NW:]
    n_m = len(mwin)
    momw = {}
    for c, lst in series.items():
        dd = dict(lst)
        momw[c] = [(dd.get(m) - (dd.get(_pmm(m, 1)) or 0))
                   if dd.get(m) is not None else None for m in mwin]
    top_sets = [{c for _, c in sorted(
        ((abs(momw[c][i]), c) for c in momw if momw[c][i] is not None),
        reverse=True)[:8]} for i in range(n_m)]
    mrows = [c for _, c in sorted(
        ((abs(momw[c][-1]), c) for c in momw
         if momw[c][-1] is not None), reverse=True)[:8]
        if abs(momw[c][-1]) >= ROW_MIN]      # 行门槛(2026-11-22 用户裁决)
    mset = set(mrows)
    cntw = {c: sum(1 for s_ in top_sets if c in s_) for c in momw}
    prev_cnt = {c: sum(1 for s_ in top_sets[:-1] if c in s_) for c in momw}
    faded = sorted(
        (c for c in momw if c not in mset
         and prev_cnt[c] >= (n_m - 1) // 2 + 1
         and momw[c][-1] is not None
         and abs(momw[c][-1]) >= ROW_MIN),   # 淡出行同槛
        key=lambda c: (-prev_cnt[c],
                       -max((abs(v) for v in momw[c][:-1] if v is not None),
                            default=0)))[:3]
    shown = mrows + faded

    abs_vals = sorted(abs(v) for c in shown for v in momw[c]
                      if v is not None)
    scale = (abs_vals[min(int(len(abs_vals) * 0.90), len(abs_vals) - 1)]
             or abs_vals[-1]) if abs_vals else 0

    def mtxt(v):
        return f"{v / 1e8:+.1f}" if v is not None else "—"

    def mcell(v, is_last=False):
        if v is None:
            return "<td class='cur'>—</td>" if is_last else "<td>—</td>"
        cls = []
        if v < 0:
            cls.append("neg")
        if abs(v) < 1e8:
            cls.append("dim")
        if is_last:
            cls.append("cur")
        heat = ""
        if scale and abs(v) >= 1e8:
            r = min(abs(v) / scale, 1.0)
            if r >= 0.20:
                a = (0.22 if r >= 0.80 else 0.14 if r >= 0.45 else 0.07)
                rgb = "22,163,74" if v < 0 else "220,38,38"
                heat = f" style='background:rgba({rgb},{a})'"
        ca = f" class='{' '.join(cls)}'" if cls else ""
        return f"<td{ca}{heat}>{mtxt(v)}</td>"

    tt6 = [(tot.get(m) - (tot.get(_pmm(m, 1)) or 0))
           if tot.get(m) is not None else None for m in mwin]
    rest = len(series) - len(shown)
    rest6 = [((tt6[i] if tt6[i] is not None else 0)
              - sum(v for v in (momw[c][i] for c in shown)
                    if v is not None)) for i in range(n_m)]

    def mheaders():
        o, yr = [], None
        for i, m in enumerate(mwin):
            y, mm = m[2:4], m[5:]
            lab = f"{y}-{mm}" if y != yr else mm
            yr = y
            o.append(f"<th class='cur'>{lab} ▼</th>" if i == n_m - 1
                     else f"<th>{lab}</th>")
        return "".join(o)

    def row_html(c, faded_row=False):
        if faded_row:
            tag = f"<span class='tag-fade'>{prev_cnt[c]}/{n_m} 淡出</span>"
            tr_cls = " class='fade-row'"
        elif cntw[c] == 1:
            tag = "<span class='tag-new'>首入</span>"
            tr_cls = ""
        else:
            tag = f"<span class='tag-cnt'>{cntw[c]}/{n_m}</span>"
            tr_cls = ""
        cells = "".join(mcell(v, is_last=(i == n_m - 1))
                        for i, v in enumerate(momw[c]))
        return (f"<tr{tr_cls}><td><div class='cat-cell'>"
                f"<span>{names(c)}</span>{tag}</div></td>{cells}</tr>")

    tot_cells = "".join(
        f"<td class='cur'>{mtxt(v)}</td>" if i == n_m - 1
        else f"<td>{mtxt(v)}</td>" for i, v in enumerate(tt6))
    rest_cells = "".join(
        f"<td class='cur'>{v / 1e8:+.1f}</td>" if i == n_m - 1
        else f"<td>{v / 1e8:+.1f}</td>" for i, v in enumerate(rest6))
    fade_block = ""
    if faded:
        fade_block = (
            f"<tr class='fade-sep'><td colspan='{n_m + 1}'>"
            f"本月淡出(前 {n_m - 1} 月 ≥{(n_m - 1) // 2 + 1} 次进前 8,"
            "按在榜次数排)</td></tr>"
            + "".join(row_html(c, faded_row=True) for c in faded))
    # (同比Δ/同比分位两列 2026-11-23 随〇.1 同裁决删除——三国②结构
    #  保持一致;列定义存档 MANUAL §7.15)
    out.append(
        "<div style='overflow-x:auto'><table class='mtx'>"
        "<tr><th>品类</th>" + mheaders()
        + "</tr>"
        + f"<tr class='tot-row'><td>{flow}总量</td>" + tot_cells
        + "</tr>"
        + "".join(row_html(c) for c in mrows)
        + fade_block
        + f"<tr class='rest-row'><td>其余 {rest} 类合计</td>"
        + rest_cells
        + "</tr>"
        + "</table></div>")
    # 回传内部量,供调用方渲染〇.1 同款"本月贡献第一"表
    # (台越品目×目的地 ≈ 〇.1 HS×国别,2026-11-22 对齐裁决)
    return out, {"last": last, "momw": momw, "series": series}


def _dest_cell(chn, usa, key, imp=False):
    pre = "自" if imp else "对"
    a = chn.get(key)
    b = usa.get(key)
    if not a and not b:
        return "<span class='note'>—</span>"
    return (f"{pre}大陆 {a / 1e8:.1f} · {pre}美 {b / 1e8:.1f}"
            if (a or 0) and (b or 0) else
            f"{pre}大陆 {a / 1e8:.1f}" if a else f"{pre}美 {b / 1e8:.1f}")


def _leaf_tbl(rows, title, dlbl, imp):
    """〇.1 _hs_tbl 的台越对应件(2026-11-24 对齐裁决):列与韩国同规则
    ——品类|{dlbl}|本期出口/进口|主要去向/来源(亿$)。台越品目即叶子层
    (MOF 英文品目名/NSO 商品组,数据无 HS 码),按同日用户裁决"如果数据
    中获取不到 HS 就减少列",不出"HS 商品/码"两列(=韩国表内无码级明细
    时的同款 4 列)。rows=[(显示名, 徽标 HTML, Δ$, 本期值, 去向/来源
    HTML)]。"""
    body = "".join(
        f"<tr><td style='text-align:left'><b>{nm}</b> {tag}</td>"
        + (f"<td>{d / 1e8:+.1f}</td>" if d is not None else "<td>—</td>")
        + (f"<td>{cur / 1e8:.1f}</td>" if cur is not None else "<td>—</td>")
        + f"<td style='text-align:left'>{dest}</td></tr>"
        for nm, tag, d, cur, dest in rows)
    return [f"<p class='note' style='border-top:1px solid #e5e7eb;"
            f"padding-top:4px;margin-bottom:2px'><b>{title}</b></p>"
            "<table class='mtx' style='width:auto'>"
            "<tr><th>品类</th>"
            f"<th>{dlbl}</th><th>{'本期进口' if imp else '本期出口'}</th>"
            f"<th>{'主要来源(亿$)' if imp else '主要去向(亿$)'}</th></tr>"
            + body + "</table>"]


def _kr2_top(meta, chn, usa, nm, flow):
    """②段"本月贡献第一"表=韩国 _top_tbl 的台越同款(2026-11-24 对齐
    裁决,原"贡献第一品目分解"TOP3 品目行收编为榜首 1 行):全品类环比
    |Δ| 最大者恒列一行,正负同席,徽标红=上涨/绿=回吐,与矩阵同语义;
    去向/来源=当月对/自大陆×美(品目级,亿$),未采显 —。(新破分解表
    2026-11-24 用户裁决删除——"我只要贡献第一,韩国模块也是"。)"""
    momw = meta["momw"]
    rank = sorted((c for c in momw if momw[c][-1] is not None),
                  key=lambda c: -abs(momw[c][-1]))
    if not rank:
        return []
    imp = flow == "进口"
    c = rank[0]
    tag = (f"<span class='{'tag-topn' if momw[c][-1] < 0 else 'tag-top'}'>"
           "贡献第1</span>")
    cur = dict(meta["series"][c]).get(meta["last"])
    return _leaf_tbl([(nm(c), tag, momw[c][-1], cur,
                       _dest_cell(chn, usa, nm(c), imp))],
                     "本月贡献第一", "环比Δ", imp)


def _tw_selfyoy(conn, last):
    """台湾品类自同比榜(2026-11-27 加,与韩国§二.1 同构但门槛不同):
    **光伏反向探测的可靠源**——MOF 自有品目体系不随 HS 改版,无韩国
    854140 式编码断裂伪影(§7.15 判例:854140 于 2022-01 单月精确归零、
    新码无承接=报关改版一刀切,韩国 8541 读数不可单独采信)。台湾品目
    基数小(Solar Cell 月均仅 ~900 万$),门槛=去年同月≥0.05 亿$(韩国
    版 1 亿$会杀掉光伏),小基数月度波动大,深跌需连续月佐证。回测档:
    2022 光伏窗口(中国组件 +74%),Solar Cell 于 8/9 月居跌幅前 2
    (9 月榜首 -82%);10/11 月被石化周期崩塌(乙二醇/苯乙烯 -73~-96%)
    挤出前 3——窗口级命中,月度 2/5。"""
    lasty = f"{int(last[:4]) - 1}{last[4:]}"
    cur = {i: v for i, v in conn.execute(
        "SELECT item, value_usd FROM tw_item WHERE flow='X' AND month=? "
        "AND value_usd IS NOT NULL", (last,))}
    prev = {i: v for i, v in conn.execute(
        "SELECT item, value_usd FROM tw_item WHERE flow='X' AND month=? "
        "AND value_usd IS NOT NULL", (lasty,))}
    rows = sorted((100.0 * (cur[i] - prev[i]) / prev[i], i)
                  for i in set(cur) & set(prev)
                  if prev[i] >= 0.05e8 and i != "Total")
    dn3 = [r for r in rows if r[0] < 0][:3]
    up3 = [r for r in reversed(rows) if r[0] > 0][:3]
    if not dn3 and not up3:
        return []

    def _row(y, it, lab):
        tag = (f" <span class='{'tag-topn' if y < 0 else 'tag-top'}'>{lab}</span>"
               if lab else "")
        return (f"<tr><td style='text-align:left'>{_tw_name(it)}{tag}</td>"
                f"<td><span class='{'RED' if y > 0 else 'neg'}'>"
                f"{y:+.0f}%</span></td>"
                f"<td>{cur[it] / 1e8:.2f}</td></tr>")

    srows = ([_row(y, it, "跌幅前3" if not k else "")
              for k, (y, it) in enumerate(dn3)]
             + [_row(y, it, "涨幅前3" if not k else "")
                for k, (y, it) in enumerate(up3)])
    return [f"<p class='note' style='border-top:1px solid #e5e7eb;"
            f"padding-top:4px;margin-bottom:2px'>"
            f"<b>品类自同比榜({last},较去年同月)</b></p>",
            "<table class='mtx' style='width:auto'>"
            "<tr><th>品目</th><th>自身同比</th><th>本期出口</th></tr>"
            + "".join(srows) + "</table>",
            "<p class='note' style='margin-top:2px'>按品目自身同比排序"
            "(贡献第一按金额);台湾品目基数小,门槛=去年同月≥0.05亿$,"
            "小品类月度波动大,深跌需连续月佐证。</p>"]


def _flow_gate(imp=False):
    """②段流向分隔线(2026-11-23 出口侧仿进口侧补齐,三国同步):蓝=出口/
    琥珀=进口,成对(二十四裁配色语义)。**仅留标签**——原随线说明
    "——矩阵+贡献第一+新破分解(下方进口侧同法镜像)"/"(与上方出口侧
    同法镜像)——矩阵+贡献第一+新破分解,品类树/口径注记均随流"同日
    用户裁决三删。"""
    return (f"<div class='flow-gate{'' if imp else ' flow-gate-x'}'>"
            f"▍{'进口侧' if imp else '出口侧'}</div>")


# 台越②段的国家适配器(规格一致,差异只在参数)
_FAST_KR2 = {
    "TW": dict(series=_tw_series, dest=_tw_dest, nm=_tw_name,
               empty="⏳ 品目级待采集(skills/src-taiwanitem,端点判例见 "
                     "tp-collect/collectors.md)。"),
    "VN": dict(series=_vn_series, dest=_vn_dest, nm=lambda k: k,
               empty="⏳ 品目级待采集(skills/src-vietnam 的 E04-E07 表,"
                     "端点判例见 tp-collect/collectors.md)。"),
}


def _fast_country_kr2(conn, code):
    """快源国家板块②(2026-11-20 三十五裁自〇.1 _render_matrix 复制适配;
    2026-11-24 对齐裁决收编为与韩国②逐项同构):出口侧分隔线→环比增量
    矩阵→本月贡献第一,进口侧镜像,块序同〇.1(新破分解表 2026-11-24
    用户裁决删除)。原②矩阵
    读法(_mx_readnote)/进口读法句/品目即叶子层注记随韩国同款裁决下屏,
    原文存档 MANUAL §7.16。总量锚:TW=tw_item 的 Total 行(表列口径,品目
    覆盖约 96%),VN=partner_monthly E03/E01;品目域:TW 剔 Total+两子项
    (DRAM∈IC、晶棒∈设备)+Bicycles 年代变体并轴;VN=WORLD 行按中文名
    并轴。"""
    _a = _FAST_KR2[code]
    sx, tx = _a["series"](conn, "X")
    if not tx:
        return [f"<p class='note'>{_a['empty']}</p>"]
    sm, tm = _a["series"](conn, "M")
    out = [_flow_gate()]     # 出口侧分隔线(与下方进口侧成对)
    mx, metaX = _kr_matrix_2(sx, _a["nm"], tx, "出口")
    out += mx
    out += _kr2_top(metaX, *_a["dest"](conn, metaX["last"], "X"),
                       _a["nm"], "出口")
    if code == "TW":       # 品类自同比榜(2026-11-27;仅台湾,越南品目
        out += _tw_selfyoy(conn, metaX["last"])   # 无 HS 体系且粒度粗)
    out.append(_flow_gate(imp=True))
    if tm:     # 进口品目/Total 行未到:进口侧让位(出口侧照常),不抛半张矩阵
        mi, metaM = _kr_matrix_2(sm, _a["nm"], tm, "进口")
        out += mi
        out += _kr2_top(metaM, *_a["dest"](conn, metaM["last"], "M"),
                        _a["nm"], "进口")
    else:
        out.append("<p class='note'>⏳ 进口侧品目级待采集。</p>")
    return out


# 台湾品目级关键品目清单(2026-11-12 品目管线,Table 6-9 官方选定品目;
# 匹配=归一标签前缀最长优先;标'子项'的行是母项子集,勿与母项相加)
_TW_ITEMS = [
    ("Machines and Apparatus for the Manufacture of Semiconductor",
     "└ 晶棒/晶圆制造设备(子项)", 0),
    ("Machines and Apparatus for Manufacturing, Measuring",
     "半导体/面板设备(母项)", 1),
    ("Dynamic Random Access Memory", "└ DRAM 存储器(IC 子项)", 0),
    ("Electronic Integrated Circuits", "IC·集成电路", 1),
    ("Discs, Solid-State", "SSD/固态存储", 1),
    ("Parts of Electronic Product Except Integrated Circuits",
     "电子零件(非 IC)", 1),
    ("Wafer (Chemical Elements)", "硅晶圆", 1),
    ("Automatic Data Processing Machines and Units Thereof",
     "计算机整机", 1),
    ("Parts and Accessories of the Machines of Heading",
     "计算机部件(SSD 板卡族)", 1),
    ("Telephones for Cellular", "手机", 1),
    ("Passenger Cars", "小客车", 1),
    # 三十五裁矩阵扩展(按 26-10 出进口值前 12 补映射,英文回退兜底):
    ("Memories", "存储器", 1),
    ("Machines for the Reception, Conversion", "通信设备", 1),
    ("Liquefied Natural Gas", "液化天然气", 1),
    ("Diesel Fuel", "柴油", 1),
    ("Printed Circuits", "印刷电路板", 1),
    ("Parts of Articles of Heading no.8517", "手机零件(8517)", 1),
    ("Products of Iron or Non-Alloy Steel", "非合金钢材", 1),
    ("Electrical Capacitors and Resistors", "电容电阻", 1),
    ("Aircraft and Parts of Heading", "航空器及零件", 1),
    ("Solar Cell", "光伏电池", 0),   # 仅名称字典(不入矩阵):自同比榜主角
]


# (〇.2/〇.3 品目级旧渲染块 2026-11-20 三十五裁整体退役:台湾品目
#  快照表/IC 按目的地构成图/电子家族构成图、越南重点商品表/自华×对美
#  双栏表/两张构成堆叠图——全部职能由上方韩式②矩阵[_kr_matrix_2 出口+
#  进口镜像+流向小表]承接;孤儿 SVG 留 charts/,tw_item/tw_item_partner/
#  vn_item_monthly 数据与采集不动;_TW_ITEMS 留作 _tw_name 名称字典;
#  _item_yoy/_stack_top 随之无消费端删除。判例史=MANUAL §5.16/5.18
#  与 F.3 2026-11-20 三十五裁)


def render_section(conn, cfg, charts_dir=None):
    global CHARTS
    if charts_dir is not None:
        CHARTS = Path(charts_dir)
    CHARTS.mkdir(parents=True, exist_ok=True)
    conn = _EscapedConn(conn)      # 此后所有查询结果的文本列均已 HTML 转义
    today = date.today()
    H = []
    A = H.append

    # ---------- §九 东亚外贸晴雨表（韩国·台湾·越南）----------
    A("<h2 id='eastasia'>九、东亚外贸晴雨表（韩国·台湾·越南）</h2>")
    A("<p class='note'>以伙伴侧官方快源观察中国外贸（韩国关税厅旬报/MOTIE/KCS、台湾 MOF、越南 NSO）。"
      "指标渲染时现算不落库，只陈述事实与分位。</p>")
    A("<nav class='topnav'>"
      "<b>东亚快源：</b>"
      "<a href='#ea-kr'>九.1 韩国</a>"
      "<a href='#ea-tw'>九.2 台湾</a>"
      "<a href='#ea-vn'>九.3 越南</a>"
      "</nav>")

    # ---------- 二 韩国外贸晴雨表(板块;2026-11-07 置顶优先→2026-11-24
    # 用户裁决换位居二,原§二运价仪表盘换〇——方便对运价节连续修改) ----------
    # 数据:korea_flash(关税厅旬报,滞后 1-2 天)+ korea_motie(MOTIE 月报
    # 结构:20 商品×9 地区×對中对美明细,次月 1-2 日)。定位:当月内最快的
    # 官方贸易数据,中国外贸前瞻代理;红线=只陈述事实,不做外推。
    # 展示顺序(2026-11-19 用户裁决"总量账本"整体重构:自下而上按品目
    # 罗列的"产品目录"式结构退役,改自上而下——总量→谁在推动/拖累
    # (环比矩阵)→月内先行(MOTIE 补窗);单极集中度图与 HS 下钻折叠
    # 2026-11-19 用户三裁删除;原产品异常四块判例史见附录 C 当日条)。
    from collections import defaultdict as _dd
    _SEG_LBL = {"P1": "上旬 1-10", "P2": "累计 1-20", "M": "全月"}
    _REG_CN = {"중국": "中国", "미국": "美国", "일본": "日本", "인도": "印度",
               "아세안": "东盟", "EU": "欧盟", "중남미": "中南美",
               "중동": "中东", "CIS": "独联体"}
    # 监控地区口径(2026-11-12 裁决 9→4;2026-11-13 目的地总表跟齐,此前
    # 面板已裁而总表仍全量 9 行):中国观察四个相关方=对华本体/需求总闸
    # 门(美)/东盟组装圈/欧盟;日本/印度/中南美/中东/独联体移出展示
    # (独联体 2022 后韩国对俄清零,线已死,首例);采集与库内 9 地区不动
    _REG_WATCH = ("중국", "미국", "아세안", "EU")
    _ITEM_CN = {"반도체": "半导体", "정보통신기기": "信息通信设备",
                "반도체 제조용 장비": "半导体制造设备",
                "디스플레이": "显示面板", "DP": "显示面板",
                "무선통신기기": "无线通信设备", "무선통신": "无线通信设备",
                "컴퓨터": "计算机",
                "자동차": "汽车", "자동차부품": "汽车零部件", "선박": "船舶",
                "석유제품": "石油制品", "석유화학": "石化",
                "이차전지": "二次电池", "일반기계": "通用机械",
                "전기기기": "电气设备", "철강": "钢铁", "비철금속": "有色金属",
                "농수산식품": "农水产食品", "화장품": "化妆品",
                "생활용품": "生活用品", "섬유": "纤维纺织", "가전": "家电",
                "바이오헬스": "生物健康", "에너지": "能源", "에너지 외": "非能源",
                "원유": "原油", "반도체장비": "半导体设备", "가스": "天然气",
                "석탄": "煤炭"}
    # (h2 副标题"KCS 旬报滞后 1-2 天 ｜ MOTIE 次月 1-2 日——当月内最快
    #  的官方数据,中国外贸当月前瞻代理"与主线句"① 总量→② 边际与拐点
    #  →③ 月内先行"2026-11-23 用户裁决三删;时效/定位说明存档 MANUAL
    #  §7.15)
    A(f"<h3 id='ea-kr'>九.1、韩国外贸晴雨表{_badge('实体')}</h3>")

    # —— 旬报仪表盘 ——
    # (2026-11-19 外部评审修复:basis 字典序 'prelim'>'final',M 段暂/确
    # 并存时头条会误选暂——改 CASE 确报优先;seg 在本表恒单值(period=
    # 完整日期,评审"P1/P2 排序错"实测不成立),CASE 仅防御;LIMIT 30→60)
    kf = conn.execute(
        "SELECT period, seg, basis, exp_usd, exp_yoy, imp_usd, imp_yoy,"
        " balance_usd, dayavg_exp_yoy, semis_usd FROM korea_flash "
        "ORDER BY period DESC,"
        " CASE seg WHEN 'M' THEN 3 WHEN 'P2' THEN 2 WHEN 'P1' THEN 1"
        " ELSE 0 END DESC,"
        " CASE basis WHEN 'final' THEN 2 ELSE 1 END DESC"
        " LIMIT 60").fetchall()
    # 外部交叉验证档案(2026-11-11):Google News 韩文检索独立媒体标题比对
    # +AI 双轨互验(ai 列,旧库可能未迁移,缺列回退 NULL)
    _ai_col = ", ai" if "ai" in {r[1] for r in conn.execute(
        "PRAGMA table_info(korea_verify)")} else ", NULL"
    kv = {tuple(r[:3]): r[3:] for r in conn.execute(
        "SELECT period, seg, basis, verdict, evidence, dom" + _ai_col +
        " FROM korea_verify")}

    def _vcell(key):
        # (2026-11-19 四裁:零悬停——符号含义移表下常显图例;媒体证据
        # 标题不再上屏,留 korea_verify 表可查)
        v = kv.get(key)
        if not v or not v[0] or v[0] == "unreachable":
            return "<span class='note'>—</span>"
        m = {"verified": "✓", "semis_only": "△", "none": "·",
             "mismatch": "<b>✗</b>", "unreachable": "—"}.get(
            v[0], v[0][:2])
        cell = m
        if len(v) > 3 and v[3]:
            try:
                aj = json.loads(v[3])
            except Exception:  # noqa: BLE001
                aj = {}
            av = aj.get("verdict")
            if av == "ai_agree":
                cell += "<span class='note'>·AI✓</span>"
            elif av == "ai_diff":
                cell += "<span class='note'>·<b>AI✗</b></span>"
            elif av == "ai_err":
                cell += "<span class='note'>·AI?</span>"
        return cell

    # —— 主线① 进出口变化 ——
    # (h3① 尾注"· KCS 旬报仪表盘(当月内最快,滞后 1-2 天)"2026-11-23
    #  用户裁决删除,与②同式仅余编号+主题)
    A("<h4>进出口变化 ①:总量</h4>")
    if not kf:
        A("<p class='note'>⏳ 旬报待采集(skills/src-koreacustoms)。</p>")
    else:
        # (二十二裁:旬度=最快估计依据,核心口径=同位环比为主+日均辅助,
        #  同比整线退役[用户裁决]——同位=段对段:上旬只比上月上旬、全月
        #  只比上月全月,控制月内位置无失真;上月同位值直接查库零口径差)
        _spos = {}   # (seg, 月份) → 该段最佳行(确报优先,暂报兜底)
        for _r in kf:
            _k = (_r[1], _r[0][:7])
            if _k not in _spos or _r[2] == "final":
                _spos[_k] = _r

        def _mom_row(r, i):
            """r[i] vs 上月同位行的同列比值% or None。"""
            _y, _m = int(r[0][:4]), int(r[0][5:7])
            _pm = f"{_y - 1}-12" if _m == 1 else f"{_y}-{_m - 1:02d}"
            _b = _spos.get((r[1], _pm))
            if not _b or not _b[i]:
                return None
            return 100.0 * (r[i] / _b[i] - 1), r[i] - _b[i]

        # (报头"最新一期…"整句 2026-11-23 用户裁决删除——原则"图表/表格
        #  能读到的信息不再用文字单独说明":出口/进口/收支/同位环比=旬表
        #  首行+暂确双线图可读,外部验证=验列可读。连带下屏两个仅报头
        #  独有的读数:工作日日均(正文일평균解析)与半导体亮点金额/占比
        #  [korea_flash.semis_usd 仍入库];随删无消费端 _prev_same/
        #  _daily_of;原文留档 MANUAL §7.15。原"当旬拆解句"同比增量版
        #  2026-11-19 二十二裁已先退役)
        # (月内进度句 2026-11-23 用户裁决删除——原"月内进度:<月> 累计
        #  1-20 日出口=上月全月的 X%;历史同位区间 a~b%、中位 m%(样本
        #  n)";算法=当月最宽累计段÷上月全月+同日历月历史进度比分布
        #  [全史查询,M 取确报、旬段确报优先,只给区间/中位不做外推];
        #  随删无消费端 p2s/p1s/ms;下屏时数值存档 MANUAL §7.15)

        def _mm_cell(r, i):
            v = _mom_row(r, i)
            if v is None:
                return "<td><span class='note'>—</span></td>"
            cls = " class='neg'" if v[0] < 0 else ""
            return f"<td{cls}>{v[0]:+.1f}%</td>"

        def _ten_row(r):
            return (f"<tr><td>{r[0]}</td>"
                    f"<td class='note'>{_SEG_LBL.get(r[1], r[1])}"
                    f"·{'暂' if r[2] == 'prelim' else '确'}</td>"
                    f"<td>{_f(r[3] / 100.0, 1)}</td>"
                    + _mm_cell(r, 3)
                    + f"<td>{_f(r[5] / 100.0, 1)}</td>"
                    + _mm_cell(r, 5)
                    + f"<td>{_f(r[7] / 100.0, 1) if r[7] is not None else '—'}</td>"
                    f"<td>{_vcell((r[0], r[1], r[2]))}</td></tr>")

        # (2026-11-13 六连裁决史留档;2026-11-19 二十二裁:YoY×2 与当时
        #  分位(YoY 口径)列随同比退役,换同位环比列——行结构不动
        #  [用户裁决"保持现状"],删列数据仍入库不删)
        _TEN_HDR = ("<tr><th>期</th><th>口径</th><th>出口(亿$)</th>"
                    "<th>出口环比</th><th>进口(亿$)</th><th>进口环比</th>"
                    "<th>收支(亿$)</th><th>验</th></tr>")
        # 表格瘦身(2026-11-13 用户裁决:旬度混排噪声多,只看本月已发
        # 各旬+上两个月全月;完整近 12 期表挪进下方旬度结构折叠块,
        # 最新旬的异常判读靠"当时分位"列)
        # 暂/确去重(2026-11-13 用户裁决:同段两版并存仅展确——确为
        # 终值,暂只是时效过渡;两版数据仍全量入库,验证档案不受影响)
        _fin_pairs = {(r[0], r[1]) for r in kf if r[2] == "final"}
        _kf_show = [r for r in kf
                    if r[2] == "final" or (r[0], r[1]) not in _fin_pairs]
        _cur = kf[0][0][:7]

        def _mkey(m):
            return int(m[:4]) * 12 + int(m[5:7])

        _slim = [r for r in _kf_show
                 if r[0][:7] == _cur
                 or (_mkey(_cur) - _mkey(r[0][:7]) in (1, 2, 3, 4, 5, 6)
                     and r[1] == "M")]
        # (表题"本月各旬 + 上六个月全月(同段暂/确并存仅展确)"2026-11-23
        #  用户裁决删除;表行选取规则不变[本月已发各旬+上六个月全月])
        A(f"<table>{_TEN_HDR}" + "".join(_ten_row(r) for r in _slim)
          + "</table>")
        # (①读法一行[环比语义+验列符号图例]2026-11-23 用户裁决删除——
        #  "图表/表格能读到的信息不再用文字说明";图例原文存档 MANUAL
        #  §7.15。判例史:2026-11-13 读法常显[不上悬停]→11-20 三十三裁
        #  压缩一行→本日下屏)
        # (旬度节奏图 kr_ten.svg 2026-11-20 用户裁决删除"不需要"——
        #  原=近 7 月 21 旬当旬出口额+半导体亮点折线,差分口径判例
        #  [中旬=P2−P1、下旬=月确−P2,月内累计差分]留档 F.3 并见
        #  ③事件簿半导体列同法;孤儿 SVG 留 charts/,数据采集不动)

        # (旬度异常检测整块 2026-11-20 用户裁决"设计过于冗余,先拆出
        #  独立成节再评审重构"——挪至进口端矩阵后独立成③;同日经
        #  二十六~三十一裁多轮演化后,三十二裁用户终裁连同③节整体
        #  删除;判例史全录 MANUAL F.3 当日条与 §7 墓志)
        # (进口结构一句话[MOTIE 进口总量+品目 Top]2026-11-23 用户裁决
        #  删除——文字复述;korea_motie 的 imp_total/imp_item 行仍全量
        #  采集、库内可查,页面不再有消费端。判例史:11-13 自原 MOTIE
        #  板块挪入→11-17 撤 HIDDEN_ITEMS 过滤→本日下屏)
        # 暂/确双线对照(2026-11-13 用户需求:同图并列看修正方向与幅度;
        # 分位/趋势判断仍以暂报单一口径序列为准,双线仅此一处展示)
        m_pre = [(d, v) for d, v in conn.execute(
            "SELECT period, exp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='prelim' ORDER BY period") if v is not None]
        m_fin = [(d, v) for d, v in conn.execute(
            "SELECT period, exp_usd FROM korea_flash WHERE seg='M' "
            "AND basis='final' ORDER BY period") if v is not None]
        # (十三裁后补:全史图上标矩阵窗口起点——浅蓝底纹带=②矩阵的
        # 12 个月覆盖范围,读者可从全史直接看到"矩阵从哪里开始";
        # 十八裁:标签带 ② 编号与前文小节挂钩,首次读者可对应到
        # "进出口变化 ②"矩阵节)
        _kmx_last = conn.execute(
            "SELECT MAX(month) FROM korea_kcs_item "
            "WHERE flow='X' AND lvl=3").fetchone()[0]
        _shade = None
        # KCS 月度未到(旬报先到)时无矩阵窗口可标:不画底纹带,不得因 None 切片抛错
        if _kmx_last and m_fin:
            _ky, _kmth = int(_kmx_last[:4]), int(_kmx_last[5:7])
            _t0 = _ky * 12 + _kmth - 12      # 窗口起始月(含)
            _shade = (f"{_t0 // 12}-{_t0 % 12 + 1:02d}-01",
                      m_fin[-1][0],
                      f"② 环比矩阵覆盖的近 12 个月({_t0 // 12}-"
                      f"{_t0 % 12 + 1:02d} 起)")
        if charts.tenday_lines_chart(
                {"暂报": [(d, v / 100.0) for d, v in m_pre],
                 "确报": [(d, v / 100.0) for d, v in m_fin]},
                "韩国出口月度:暂报 vs 确报(亿美元)",
                CHARTS / "ea_kr_ksm.svg", shade=_shade):
            A("<figure><img src='charts/ea_kr_ksm.svg' "
              "alt='韩国出口月度暂报vs确报' loading='lazy'></figure>")
        # (图下"暂→确修正"统计行 2026-11-23 用户裁决删除——修正方向与
        #  幅度双线图上可读;算法留档 MANUAL §7.15)

        # 韩国进口月度:暂报 vs 确报(2026-11-22 用户新增,出口暂确图
        # 同款镜像;当日先试的两张月度数字表按用户裁决撤除——要图不要表)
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
                CHARTS / "ea_kr_ksm_imp.svg", shade=_shade):
            A("<figure><img src='charts/ea_kr_ksm_imp.svg' "
              "alt='韩国进口月度暂报vs确报' loading='lazy'></figure>")
        # (进口"暂→确修正"统计行同裁决删除,算法同上)

        # —— 旬度结构折叠块整块移除(2026-11-13 用户裁决"上文已有出口
        # 总揽,不重复展示"):原含近 12 期全表/构成堆叠 kr_tenstack/
        # 爬坡双联 kr_month_tenday/半导体金额 kr_semis_val 四件;
        # 判例留档:korea_flash 数据与 P2=1-20 月累计语义不变,仅不渲染。

    # —— (原 MOTIE 结构数据+品目层矩阵 2026-11-13 终裁删除:全月品目值
    #    由商品层 HS 分解更细覆盖,芯片链叙述由守望腿承载,用户裁决
    #    "商品层可包括品目层";korea_motie 数据仍全量采集,进口结构一句
    #    话在①旬报块尾)——

    # —— 总量账本(2026-11-19 用户裁决整体重构:总量→贡献归因→边际拐点,
    #    原"产品异常"四块[119类扫描表/品目×国别榜/E项榜/关键节点趋势表/
    #    20品目全景堆叠]整块退役,数据全留库仅砍展示,恢复渲染见
    #    MANUAL 附录 C 当日条)——
    # 设计:①总量同比/环比增量按官方성질별中分类逐类分解(各类加总=
    # 官方总量,口径闭合),小品类自动出局(根治小基数噪声上屏);
    # ②状态列保留当时视角分位灯(⚡新破/🔵连续),归因与异常检测一张表;
    # ②环比矩阵=边际拐点(谁在减速/接棒;同比归因整表 2026-11-19
    # 用户二裁退役,头部归因保留在核心结论框);
    # ④MOTIE 20品目行做月内先行归因(每月 1-12 日窗口,KCS 月度到后
    # 自动消失)。
    _si = _dd(list)            # 성질별 lvl3 出口月度序列 code→[(month,usd$)]
    _si_name = {}
    for _c, _n, _m, _v in conn.execute(
            "SELECT code, name, month, usd FROM korea_kcs_item "
            "WHERE flow='X' AND lvl=3 AND usd IS NOT NULL "
            "ORDER BY code, month"):
        _si[_c].append((_m, _v))
        _si_name[_c] = _n
    if not _si:
        A("<p class='note'>⏳ 性质分类品目数据待采集(skills/src-koreakcs)。</p>")
    else:
        # —— 地基:月度总量、通用月份函数、当时视角分位 ——
        _tot = {}
        for _lst in _si.values():
            for _m, _v in _lst:
                _tot[_m] = _tot.get(_m, 0.0) + _v
        _tms = sorted(_tot)
        _last = _tms[-1]

        def _pmm(m, k=1):
            """k 个月前('YYYY-MM')。"""
            y, mm = int(m[:4]), int(m[5:7])
            t = y * 12 + mm - 1 - k
            return f"{t // 12}-{t % 12 + 1:02d}"

        _pm1 = _pmm(_last, 1)            # 上月
        # (当时视角分位 _pct_at 与极端月数 _extw——expanding 分位[值=(分位,
        #  样本数),样本<30 守卫;十一裁游程→窗口计数,近 12 月分位≥95% 的
        #  月数]——2026-11-24 随新破分解表删除而无消费端,一并下线;算法
        #  存档 MANUAL §7.15)
        _NW = 12     # 矩阵窗口月数(十三裁:6→12,用户"补充月份")

        # (_stat_cell 同比分位单元格 2026-11-23 随同比Δ/同比分位两列下屏
        #  一并删除;自 2026-11-19 二十裁 _attr_table 退役后已无消费端)

        def _cn(c):
            return krzh.CAT_CN.get(_si_name.get(c, c)) \
                or krzh.item_cn(_si_name.get(c, c))

        # —— 归因分解:cur 对 base 的逐类增量 ——
        def _attr(cur, base):
            rows = []
            for _c, _lst in _si.items():
                _d = dict(_lst)
                a, b = _d.get(cur), _d.get(base)
                if a is not None and b is not None:
                    rows.append((a - b, _c, a, b))
            return rows, sum(r[0] for r in rows)

        # (原 _attr_table 同比/环比单月归因表,2026-11-19 用户二裁退役:
        #    同比整表删——总量同比①已可见、头部归因核心结论一句已带,
        #    环比连看数月可自推同比形态;环比侧升级为近 6 月增量矩阵)

        # —— E项读数(头部品类流向注记) ——
        def _pl(m, hs, cy=None, col=0):
            if not m:
                return None
            _cs = "exp_usd" if col == 0 else "imp_usd"
            if cy:
                t = conn.execute(
                    f"SELECT {_cs} FROM korea_kcs_partner "
                    "WHERE month=? AND hs=? AND cnty=?",
                    (m, hs, cy)).fetchone()
                return (t[0] or None) if t else None
            return conn.execute(
                f"SELECT SUM({_cs}) FROM korea_kcs_partner "
                "WHERE month=? AND hs=?", (m, hs)).fetchone()[0]

        # —— 地基计算:环比/同比/拐点(2026-11-19 二十裁:核心结论框
        #    整块删除,总量读数①已可见、归因②矩阵+分解表已覆盖;
        #    _flip 拐点旗仍供②矩阵警告行使用,保留计算) ——
        import statistics as _st

        def _flip_of(tot):
            """环比拐点旗(评审 Q2:扣历史同月环比中位数去季节性——
            春节错位/季末冲量/交付节奏,残差游程≥3 才算转向,双向;
            同月样本<3 回退中位数 0)→(旗或 None, 环比%);tot=月度
            总量字典,二十一裁参数化出口/进口两用。"""
            def med_mm(mm, excl=None):
                h = []
                for i in range(13, len(_tms)):
                    m = _tms[i]
                    if m[5:] == mm and m != excl:
                        pv = tot.get(_pmm(m, 1))
                        if pv:
                            h.append(tot[m] / pv - 1)
                return _st.median(h) if len(h) >= 3 else 0.0
            mom_t = (100.0 * (tot[_last] / tot[_pm1] - 1)
                     if tot.get(_last) is not None and tot.get(_pm1)
                     else None)
            if mom_t is None:
                return None, None
            med_cur = med_mm(_last[5:], excl=_last)
            ex_cur = mom_t / 100.0 - med_cur
            old = "down" if ex_cur >= 0 else "up"    # 转向前旧方向
            run = 0
            for k in range(1, 24):
                m = _pmm(_last, k)
                if tot.get(m) is None:
                    break
                pv = tot.get(_pmm(m, 1))
                if not pv:
                    break
                ex_m = (tot[m] / pv - 1) - med_mm(m[5:], excl=m)
                if ("up" if ex_m >= 0 else "down") == old:
                    run += 1
                else:
                    break
            return ((run, old, ex_cur, med_cur) if run >= 3
                    else None), mom_t

    # —— ②:边际与拐点——近 N 个月环比增量矩阵(九~十七裁定型;二十一裁
    #    参数化 _render_matrix,出口/进口同构镜像,调优判例双侧同步) ——
        def _render_matrix(si, name_fn, tot, flow):
            """渲染一张环比增量矩阵,返回 momw 供本月贡献第一表复用。
            规则=当日裁定原样:行=本月|Δ|前 8+淡出主力≤3+其余合计;
            热力 P90 封顶(同比Δ/同比分位两列 2026-11-23 用户裁决删除
            ——"可以从图中看到";当时分位随新破分解表 2026-11-24 删除
            而停算);拐点旗=_flip_of(tot)。"""
            mwin = _tms[-_NW:]
            n_m = len(mwin)
            momw = {}         # code → [各月环比 Δ$(对上月), 顺序同 mwin]
            for c, lst in si.items():
                dd = dict(lst)
                # 闭合(评审 P1-4B):基期缺行视为 0,各行加总=总量行增量
                momw[c] = [
                    (dd.get(m) - (dd.get(_pmm(m, 1)) or 0))
                    if dd.get(m) is not None else None
                    for m in mwin]

            # 近 N 个月各月自己的 Top 8(在榜频次与淡出主力的口径,
            # 与表内滑窗对齐读者可自验)
            top_sets = [{c for _, c in sorted(
                ((abs(momw[c][i]), c) for c in momw
                 if momw[c][i] is not None), reverse=True)[:8]}
                for i in range(n_m)]

            # 主段:本月 |Δ| 前 8(严格按贡献度排序,正负同席;
            # 行门槛|Δ|≥ROW_MIN,低贡献榜尾不进榜→并入其余合计)
            mrows = [c for _, c in sorted(
                ((abs(momw[c][-1]), c) for c in momw
                 if momw[c][-1] is not None), reverse=True)[:8]
                if abs(momw[c][-1]) >= ROW_MIN]
            mset = set(mrows)

            cntw = {c: sum(1 for s_ in top_sets if c in s_) for c in momw}
            prev_cnt = {c: sum(1 for s_ in top_sets[:-1] if c in s_)
                        for c in momw}

            # 淡出主力:本月不在前 8、但前 5 月 ≥3 次在榜(最多 3 行,
            # 同受行门槛约束——本月贡献度过低的淡出直接删)
            faded = sorted(
                (c for c in momw if c not in mset
                 and prev_cnt[c] >= (n_m - 1) // 2 + 1
                 and momw[c][-1] is not None
                 and abs(momw[c][-1]) >= ROW_MIN),
                key=lambda c: (
                    -prev_cnt[c],
                    -max((abs(v) for v in momw[c][:-1] if v is not None),
                         default=0)))[:3]
            shown = mrows + faded

            flip, mom_t = _flip_of(tot)
            # (②h3 整行 2026-11-23 四删——用户裁决删除"进出口变化 ②:
            #  出口/进口":紧邻的▍出口侧/▍进口侧分隔线已标流向;原尾注
            #  "·边际与拐点——近 N 个月环比增量矩阵(亿$,至…,T+6 周)"
            #  同日先删;二十四裁的流向徽章 .flow-x/.flow-m 随 h3 无消费
            #  端删除;②含义存档 MANUAL §7.15)
            if flip:
                dirw = ("走强" if flip[1] == "up" else "走弱")
                neww = ("转弱" if flip[1] == "up" else "转强")
                A(f"<p class='warnline'>⚠ 拐点事实:扣除历史同月环比中位数"
                  f"(季节性)后,{flow}总量连续 {flip[0]} 个月{dirw},本月"
                  f"{neww}——本月环比 {indicators.fmt_yoy(mom_t)} vs "
                  f"历史 {_last[5:]} 月环比中位数 {flip[3] * 100:+.1f}"
                  "%。下表回答'谁在减速、谁在接棒'。</p>")

            # 热力标尺:表内非空|Δ|的 P90 封顶(极值不失明),<1亿降权浅灰
            abs_vals = sorted(
                abs(v) for c in shown for v in momw[c] if v is not None)
            if abs_vals:
                p90_idx = min(int(len(abs_vals) * 0.90),
                              len(abs_vals) - 1)
                scale = abs_vals[p90_idx] or abs_vals[-1]
            else:
                scale = 0

            def mtxt(v):
                return f"{v / 1e8:+.1f}" if v is not None else "—"

            def mcell(v, is_last=False):
                if v is None:
                    return ("<td class='cur'>—</td>" if is_last
                            else "<td>—</td>")
                cls = []
                if v < 0:
                    cls.append("neg")
                if abs(v) < 1e8:      # <1.0 亿$ 背景噪声,字色降权
                    cls.append("dim")
                if is_last:
                    cls.append("cur")
                heat = ""
                if scale and abs(v) >= 1e8:
                    r = min(abs(v) / scale, 1.0)
                    if r >= 0.20:
                        a = (0.22 if r >= 0.80 else
                             0.14 if r >= 0.45 else 0.07)
                        rgb = "22,163,74" if v < 0 else "220,38,38"
                        heat = f" style='background:rgba({rgb},{a})'"
                cls_attr = f" class='{' '.join(cls)}'" if cls else ""
                return f"<td{cls_attr}{heat}>{mtxt(v)}</td>"

            tt6 = [(tot.get(m) - (tot.get(_pmm(m, 1)) or 0))
                   if tot.get(m) is not None else None for m in mwin]

            rest = len(si) - len(shown)
            rest6 = [((tt6[i] if tt6[i] is not None else 0)
                      - sum(v for v in (momw[c][i] for c in shown)
                            if v is not None)) for i in range(n_m)]

            def mheaders():
                out, yr = [], None
                for i, m in enumerate(mwin):
                    y, mm = m[2:4], m[5:]
                    lab = f"{y}-{mm}" if y != yr else mm
                    yr = y
                    out.append(f"<th class='cur'>{lab} ▼</th>"
                               if i == n_m - 1 else f"<th>{lab}</th>")
                return "".join(out)

            def row_html(c, faded_row=False):
                if faded_row:
                    tag = (f"<span class='tag-fade'>{prev_cnt[c]}/"
                           f"{n_m} 淡出</span>")
                    tr_cls = " class='fade-row'"
                elif cntw[c] == 1:
                    tag = "<span class='tag-new'>首入</span>"
                    tr_cls = ""
                else:
                    tag = f"<span class='tag-cnt'>{cntw[c]}/{n_m}</span>"
                    tr_cls = ""
                cells = "".join(
                    mcell(v, is_last=(i == n_m - 1))
                    for i, v in enumerate(momw[c]))
                return (f"<tr{tr_cls}>"
                        "<td><div class='cat-cell'>"
                        f"<span>{name_fn(c)}</span>{tag}</div></td>"
                        f"{cells}</tr>")

            tot_cells = "".join(
                f"<td class='cur'>{mtxt(v)}</td>" if i == n_m - 1
                else f"<td>{mtxt(v)}</td>"
                for i, v in enumerate(tt6))
            rest_cells = "".join(
                f"<td class='cur'>{v / 1e8:+.1f}</td>" if i == n_m - 1
                else f"<td>{v / 1e8:+.1f}</td>"
                for i, v in enumerate(rest6))

            fade_block = ""
            if faded:
                fade_block = (
                    f"<tr class='fade-sep'><td colspan='{n_m + 1}'>"
                    f"本月淡出(前 {n_m - 1} 月 ≥{(n_m - 1) // 2 + 1} 次"
                    "进前 8,按在榜次数排)</td></tr>"
                    + "".join(row_html(c, faded_row=True)
                              for c in faded))

            # (同比Δ/同比分位两列 2026-11-23 用户裁决删除——"可以从图中
            #  看到";列定义与徽标语义存档 MANUAL §7.15)
            A("<div style='overflow-x:auto'><table class='mtx'>"
              "<tr><th>品类</th>"
              + mheaders()
              + "</tr>"
              + f"<tr class='tot-row'><td>{flow}总量</td>"
              + tot_cells
              + "</tr>"
              + "".join(row_html(c) for c in mrows)
              + fade_block
              + f"<tr class='rest-row'><td>其余 {rest} 类合计</td>"
              + rest_cells
              + "</tr>"
              + "</table></div>")
            return momw

        A(_flow_gate())     # 出口侧分隔线(与进口侧 .flow-gate 成对)
        _momw = _render_matrix(_si, _cn, _tot, "出口")

        # (十五裁:新破品类自动带出 HS 分解——"破的是什么商品";
        # 十七裁:本月贡献第一品类同式带出——"涨的是什么商品";
        # 8486 族剔除判例:拟合码表把它放进通用机械集只为 MOTIE행
        # 覆盖率,성질별 实际归 43A00 半导体制造设备桶[实测 Σ8486≈
        # 43A00 全桶],不剔会把芯片设备误记成机械桶)
        _si2hs = {}
        for _kr, _cn2, _sung, _hs in koreakcs.ITEMS:
            if _hs:
                for _sc in _sung:
                    _si2hs[_sc] = (
                        [h for h in _hs if not h.startswith("8486")]
                        if _sc == "43300" else list(_hs))
        _kmv2 = {}
        for _h, _m2, _e2 in conn.execute(
                "SELECT hs, month, exp_usd FROM korea_kcs_monthly"):
            _kmv2[(_h, _m2)] = _e2

        # 主要去向(十九裁):E项分国别当月 Top2,krzh 译国名保零韩文;
        # 未采码显 —(PARTNER_EXTRA 扩容默认关,17 核心码有缓存)
        _pd = {}
        for _h, _cy, _v in conn.execute(
                "SELECT hs, cnty_nm, exp_usd FROM korea_kcs_partner "
                "WHERE month=? AND exp_usd IS NOT NULL", (_last,)):
            _pd.setdefault(_h, []).append((_v, _cy))
        _pdi = {}          # 进口来源国(E项 imp_usd,同 17 码)
        for _h, _cy, _v in conn.execute(
                "SELECT hs, cnty_nm, imp_usd FROM korea_kcs_partner "
                "WHERE month=? AND imp_usd IS NOT NULL", (_last,)):
            _pdi.setdefault(_h, []).append((_v, _cy))
        _kmv2i = {}        # HS6 进口月度(二十裁:进口侧分解)
        for _h, _m2, _i2 in conn.execute(
                "SELECT hs, month, imp_usd FROM korea_kcs_monthly"):
            _kmv2i[(_h, _m2)] = _i2

        def _dest(h, imp=False):
            if not (_l := (_pdi if imp else _pd).get(h)):
                return "<span class='note'>—</span>"
            return " · ".join(
                f"{krzh.CAT_CN.get(_cy) or krzh.item_cn(_cy)} "
                f"{_v / 1e8:.1f}"
                for _v, _cy in sorted(_l, reverse=True)[:2])

        def _hs3(c, base_m, vals=None, cmap=None):
            """品类内拟合码对 base_m 的增量 TOP3(Δ$, hs, 本期值),按|Δ|
            排(贡献第一表:回吐腿的真身=最大跌码非残涨码;原 by_abs=
            False 的带符号排序只供新破表,2026-11-24 随新破删除)。
            vals=值字典(默认出口 _kmv2,进口传 _kmv2i);cmap=品类→HS
            映射(默认出口 _si2hs,进口传 M_SI2HS)。"""
            _vals = _kmv2 if vals is None else vals
            _cmap = _si2hs if cmap is None else cmap
            _mv = []
            for _h in (_cmap.get(c) or ()):
                _a = _vals.get((_h, _last))
                _b = _vals.get((_h, base_m))
                if _a is not None and _b is not None and _a != _b:
                    _mv.append((_a - _b, _h, _a))
            _mv.sort(key=lambda t: abs(t[0]), reverse=True)
            return _mv[:3]

        def _hs_tbl(groups, title, dlbl, imp=False):
            """groups=[(品类, 徽标 HTML, 码级行[(Δ$,hs,本期值)])];码级行
            为空=该品类无 HS 明细,只列品类一行。列裁剪(2026-11-24 用户
            裁决"如果数据中获取不到 HS 就减少列"):表内无码级行时不出
            "HS 商品/码"两列(台越 _leaf_tbl 同规则)。"""
            # (十六裁:一句话糊脸改结构化小表,与矩阵同排版语言;
            #  二十裁:imp=True 渲染进口侧——表头/去向列随流切换;
            #  2026-11-23 五改:徽标随组传入+支持"无码级行"的品类行
            #  [当时 HS/码列显 —];2026-11-24:无码级行=整两列不出)
            _nm = _cnM if imp else _cn
            _mw = _momwM if imp else _momw
            _sv = _siM if imp else _si
            _hs_cols = any(_mv for _c, _tag, _mv in groups)
            _rows = []
            for _c, _tag, _mv in groups:
                if not _mv:
                    # 无 HS 明细:只列品类行,环比Δ/本期值取品类自身
                    _cv = dict(_sv[_c]).get(_last)
                    _rows.append(
                        f"<tr><td style='text-align:left'>"
                        f"<b>{_nm(_c)}</b> {_tag}</td>"
                        f"<td>{_mw[_c][-1] / 1e8:+.1f}</td>"
                        + (f"<td>{_cv / 1e8:.1f}</td>"
                           if _cv is not None else "<td>—</td>")
                        + "<td class='note'>—</td></tr>")
                    continue
                for _i2, (_d2, _h, _a2) in enumerate(_mv):
                    _cat = ("" if _i2 else
                            f"<td rowspan='{len(_mv)}' "
                            "style='text-align:left'>"
                            f"<b>{_nm(_c)}</b> {_tag}</td>")
                    _rows.append(
                        f"<tr>{_cat}"
                        f"<td style='text-align:left'>"
                        f"{koreakcs.HS_CN.get(_h, _h)}</td>"
                        f"<td class='note'>{_h}</td>"
                        f"<td>{_d2 / 1e8:+.1f}</td>"
                        f"<td>{_a2 / 1e8:.1f}</td>"
                        f"<td style='text-align:left'>"
                        f"{_dest(_h, imp)}</td></tr>")
            # (题注括注"(环比Δ/同比Δ TOP3,亿$)"2026-11-23 四删——口径
            #  已在列头"环比Δ/同比Δ",括注冗余)
            A(f"<p class='note' style='border-top:1px solid #e5e7eb;"
              f"padding-top:4px;margin-bottom:2px'><b>{title}</b></p>"
              "<table class='mtx' style='width:auto'>"
              "<tr><th>品类</th>"
              + ("<th>HS 商品</th><th>码</th>" if _hs_cols else "")
              + f"<th>{dlbl}</th>"
              f"<th>{'本期进口' if imp else '本期出口'}</th>"
              f"<th>{'主要来源(亿$)' if imp else '主要去向(亿$)'}</th>"
              "</tr>"
              + "".join(_rows) + "</table>")

        def _top_tbl(momw, base_m, imp=False):
            """本月贡献第一表(2026-11-23 五改,用户裁决"还是应该展示贡献
            第一的,哪怕 HS 分解不了;分解不了就不分解"):榜首品类恒列——
            有码级明细则展开,无则只列品类一行。同日六改(用户裁决"仅需
            贡献第一,而不用可分解第一"):原其后续接的首个可分解品类
            (徽标"可分解第1")整块删除,表名统一"本月贡献第一"。"""
            _rank = sorted((c for c in momw if momw[c][-1] is not None),
                           key=lambda c: -abs(momw[c][-1]))
            if not _rank:
                return
            _vals, _cmap = ((_kmv2i, koreakcs.M_SI2HS) if imp
                            else (_kmv2, _si2hs))

            def _tg(c, label):
                # 徽标红=上涨/绿=回吐,与矩阵同语义(十七裁)
                _cls = "tag-top" if momw[c][-1] >= 0 else "tag-topn"
                return f"<span class='{_cls}'>{label}</span>"

            _top = _rank[0]
            _hs_tbl([(_top, _tg(_top, "贡献第1"),
                      _hs3(_top, base_m, vals=_vals, cmap=_cmap))],
                    "本月贡献第一", "环比Δ", imp)
        # (表下"拟合码表近似;去向/来源国=当月 Top2,未采码显 —"注记
        #  2026-11-23 用户裁决删除;口径说明留驻 MANUAL §7.15)

        # (十七裁:本月贡献第一=环比|Δ| 最大者,正负同席=矩阵榜首行
        #  [用户修正:"我要的是正或者负向的",回吐也是贡献——10 月半导体
        #  环比回吐仍是当月最大贡献];徽标红=上涨/绿=回吐,与矩阵同语义。
        #  2026-11-23 五改:经 _top_tbl 渲染,榜首无 HS 明细时也照列)
        _top_tbl(_momw, _pm1)
        # (品类自同比榜 2026-11-26 加,回测驱动:贡献第一按环比金额排序,
        #  小基数品类被挤压时月下拉仅 2-3 亿$永远沉底[2022 中国光伏挤压,
        #  韩国 8541 同比 -73% 但下拉榜只排第 5-8;2023H1 锂电窗口 8507
        #  排第 20+]——此榜按 HS4 自身同比排序,崩塌/暴涨两端各 ≤3 行=
        #  中国独大品类(光伏/电池/未来任何韩台越无产业链对手方的品类)
        #  爆增在本节的反向探测器。基数门槛=去年同月 ≥1 亿$,尘埃不入榜;
        #  与贡献第一的分工:贡献度答"谁在动总量",自同比答"谁在自己崩/
        #  自己飞"。回测档=2022 光伏窗口 8541 居跌幅榜首、2023H1 锂电
        #  窗口 8507 进跌幅前 3,详见 MANUAL §7.15)
        _klasty = f"{int(_last[:4]) - 1}{_last[4:]}"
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
        _dn3 = [r for r in _sy if r[0] < 0][:3]        # 跌幅前3(最负)
        _up3 = [r for r in reversed(_sy) if r[0] > 0][:3]   # 涨幅前3(最正)
        if _dn3 or _up3:
            def _syrow(y, h4, cv, dv, lab):
                _t3 = (f" <span class='{'tag-top' if y > 0 else 'tag-topn'}'>"
                       f"{lab}</span>" if lab else "")
                return (f"<tr><td style='text-align:left'>"
                        f"{koreakcs.HS_CN.get(h4, h4)}{_t3}</td>"
                        f"<td class='note'>{h4}</td>"
                        f"<td><span class='{'RED' if y > 0 else 'neg'}'>"
                        f"{y:+.0f}%</span></td>"
                        f"<td>{cv / 1e8:.1f}</td><td>{dv / 1e8:+.1f}</td></tr>")
            _srows = ([_syrow(*r, "跌幅前3" if not i else "")
                       for i, r in enumerate(_dn3)]
                      + [_syrow(*r, "涨幅前3" if not i else "")
                         for i, r in enumerate(_up3)])
            A(f"<p class='note' style='border-top:1px solid #e5e7eb;"
              f"padding-top:4px;margin-bottom:2px'>"
              f"<b>品类自同比榜({_last},较去年同月)</b></p>"
              "<table class='mtx' style='width:auto'>"
              "<tr><th>HS 商品</th><th>码</th><th>自身同比</th>"
              "<th>本期出口</th><th>同比Δ</th></tr>"
              + "".join(_srows) + "</table>")
        # 去向崩塌榜(品类×目的国,2026-11-26 二段):总额口径的挤压可能被
        # 对冲腿掩盖(回测:2023H1 韩国锂电对美 +25%[IRA 拉动、最大单一
        # 市场]对欧 -35~-76%,总额只剩 -5%~+24% 在自同比榜隐形;光伏无
        # 对冲腿,-73% 直接暴露)。此榜按 HS4×目的国的自身同比排序,取
        # 最差 ≤3——排除已在跌幅前3 的品类(信息已可见),每品类只取其
        # 最差去向一行。去向基数门槛=去年同月≥0.5 亿$(滤小国月度噪声,
        # 单一市场天然小于全球)。回测档见 MANUAL §7.15。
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
        _cand, _picked = [], set()
        for _h4 in set(_h4c) & set(_h4p):
            if _h4 in _excl or _h4 in _picked:
                continue
            worst = None
            for _c, _p, _cy in _d2.get(_h4, ()):
                # 只放行 CAT_CN 已译国名:未译小市场若落到 item_cn 会产生
                # 品目词典误译(判例:키르기스스탄→"助力"),宁可跳过
                if (_p >= 0.5e8 and _c < _p and krzh.CAT_CN.get(_cy)):
                    _y2 = 100.0 * (_c - _p) / _p
                    if worst is None or _y2 < worst[0]:
                        worst = (_y2, _cy, _c, _c - _p)
            if worst is not None:
                _cand.append((worst[0], _h4, worst[1], worst[2], worst[3]))
        _cand.sort()
        _dst3 = []
        for _y2, _h4, _cy, _cv2, _dv2 in _cand:
            if _h4 in _picked:
                continue
            _picked.add(_h4)
            _dst3.append((_y2, _h4, _cy, _cv2, _dv2))
            if len(_dst3) >= 3:
                break
        if _dst3:
            def _dsrow(y, h4, cy, cv, dv, lab):
                _t4 = (f" <span class='tag-topn'>{lab}</span>" if lab else "")
                _tot = (f"<span class='neg'>{_sy_tot.get(h4):+.0f}%</span>"
                        if _sy_tot.get(h4) is not None else "—")
                return (f"<tr><td style='text-align:left'>"
                        f"{koreakcs.HS_CN.get(h4, h4)}{_t4}</td>"
                        f"<td class='note'>{h4}</td>"
                        f"<td style='text-align:left'>{krzh.CAT_CN.get(cy) or krzh.item_cn(cy)}</td>"
                        f"<td><span class='neg'>{y:+.0f}%</span></td>"
                        f"<td>{cv / 1e8:.1f}</td><td>{dv / 1e8:+.1f}</td>"
                        f"<td>{_tot}</td></tr>")
            A(f"<p class='note' style='border-top:1px solid #e5e7eb;"
              f"padding-top:4px;margin-bottom:2px;margin-top:8px'>"
              f"<b>去向崩塌榜({_last},品类×目的国)</b></p>")
            A("<table class='mtx' style='width:auto'>"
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
        # (新破 HS 分解表[出口/进口两张]2026-11-24 用户裁决删除——"我不
        #  需要新破 HS 分解…我只要贡献第一":原=矩阵在榜行中当时同比分位
        #  ≥95%[样本≥30]且近 12 月首破的品类至多 2 个,各列对去年同月增量
        #  TOP3 码,与贡献第一重名时让位;规则与算法存档 MANUAL §7.15)

        # (②矩阵读法一行 2026-11-23 用户裁决删除——"图表能读到的信息
        #  不再用文字说明";行选取/热力/在榜计数/分位/新破规则存档
        #  MANUAL §7.15。台越②矩阵读法 _mx_readnote 2026-11-24 随
        #  "台越展示与韩国一样"裁决一并下屏,函数删除,原文 §7.16)

        # —— 进口侧(二十一裁:与出口②同构——同法矩阵+本月贡献第一
        #    [原"三件套"含新破分解表,2026-11-24 删];判例:进出口성질별
        #    树码系不同,品类名/拐点全部走 M 树自算[分位随新破停算];
        #    能源类不在 HS 宇宙仅影响分解表,矩阵照常显示) ——
        _siM = _dd(list)
        _siM_name = {}
        for _c, _n, _m, _v in conn.execute(
                "SELECT code, name, month, usd FROM korea_kcs_item "
                "WHERE flow='M' AND lvl=3 AND usd IS NOT NULL "
                "ORDER BY code, month"):
            _siM[_c].append((_m, _v))
            _siM_name[_c] = _n

        def _cnM(c):
            return krzh.CAT_CN.get(_siM_name.get(c, c)) \
                or krzh.item_cn(_siM_name.get(c, c))

        _totM = {}
        for _lst in _siM.values():
            for _m, _v in _lst:
                _totM[_m] = _totM.get(_m, 0.0) + _v
        # (二十四裁:出口/进口块视觉分界——带标签分隔线;2026-11-23 三删
        #  后与出口侧共用 _flow_gate,仅余标签)
        A(_flow_gate(imp=True))
        _momwM = _render_matrix(_siM, _cnM, _totM, "进口")
        # (进口读法句 2026-11-23 用户裁决删除——原"与出口同构;能源类
        #  环比天然大(价格与到港节奏主导)",存档 MANUAL §7.15)
        # (2026-11-22 用户报"贡献第一算错":真第一名常是无 HS 拟合码的
        #  能源类——原油/气/煤不在进口 HS6 采集宇宙,旧版静默落到可分解
        #  品类却仍戴"贡献第1"徽标=名不副实;当时改法=另起一句说明+下表
        #  改名"可分解品类贡献第一"。说明句同日三删后用户读来仍=误导
        #  ["10 月进口能源类最高,为何这里显示半导体"],2026-11-23 五改:
        #  榜首品类恒列、无 HS 明细则不分解,经 _top_tbl 渲染)
        _top_tbl(_momwM, _pm1, imp=True)


        # (单极集中度图 kr_contrib.svg+二阶归因注记,2026-11-19
        #  用户三裁删除"用处不大";判例与正贡献分母算法留档 F.3)

        # (③旬度前瞻指引整节 2026-11-20 三十二裁用户裁决删除——
        #  演化:二十三裁检测器→二十五裁拆独立节→二十六~三十裁异常
        #  事件簿迭代→三十一裁降维"当月指引+噪音校准"[实测全史旬段
        #  触发 16 次,全月同向兑现仅 3 次/19%]→终裁"连指引也不留"。
        #  检测算法/判例史全留档 MANUAL §7/F.3 与 REVIEW 文档;
        #  korea_flash 数据与采集不动(①旬报仪表盘仍消费);
        #  MOTIE 让位回③)

        # —— 归因③:MOTIE 20 品目先行归因(每月 1-12 日窗口;KCS 月度
        #    到后本块自动消失;三十二裁旬度节删除后让位回③) ——
        _mt_last = conn.execute(
            "SELECT MAX(month) FROM korea_motie WHERE kind='item'"
        ).fetchone()[0]
        if _mt_last and _mt_last > _last:
            _mi = [(n, v, y) for n, v, y in conn.execute(
                "SELECT name, value_usd, yoy FROM korea_motie "
                "WHERE month=? AND kind='item' AND value_usd IS NOT NULL",
                (_mt_last,))]
            _md = []
            for n, v, y in _mi:
                if y is not None and y > -100:
                    _pv = v / (1 + y / 100.0)
                    _md.append((v - _pv, n, v, y))
            _md.sort(reverse=True)
            _mdt = sum(d for d, *_ in _md)
            # (2026-11-19 外部评审修复:MOTIE 百万$ ×1e6 才能与 KCS 美元
            # 总量比,原公式恒渲染 0%)
            _cov = (_mi and _tot.get(_last)
                    and sum(v for _, v, _ in _mi) * 1e6 / _tot[_last]) or None
            _md_show = _md[:5] + (_md[-2:] if len(_md) > 7 else [])
            if _mdt:
                A(f"<h4>进出口变化 ③:月内先行归因(MOTIE 20 品目行,"
                  f"{_mt_last})</h4>")
                A("<table><tr><th>品目</th><th>出口(亿$/YoY)</th>"
                  "<th>Δ亿$</th><th>贡献率</th></tr>"
                  + "".join(
                      f"<tr><td>{_ITEM_CN.get(n) or krzh.item_cn(n)}</td>"
                      f"<td>{v / 100.0:.1f}"
                      f"<br><span class='note'>{indicators.fmt_yoy(y)}"
                      f"</span></td><td>{d / 100.0:+.1f}</td>"
                      f"<td>{d / _mdt:+.0%}</td></tr>"
                      for d, n, v, y in _md_show)
                  + "</table>")
                A("<p class='note'>注:MTI 产业分类≠海关分类,只作方向先行"
                  + (f",覆盖总量约 {_cov:.0%}" if _cov else "")
                  + ";KCS 月度约 12 日到后本块让位。</p>")

        # (下钻折叠:头部品目 HS 构成堆叠图 kr_attr_*.svg,2026-11-19
        #  用户三裁删除"用处不大";算法与 HS 映射判例留档 F.3,
        #  korea_kcs_monthly 数据与采集不动,孤儿 SVG 留 charts/)

    # ---------- 二.2-二.3 快源国家月度(台湾 MOF/越南 NSO;德国
    # Destatis 2026-11-17 用户裁决删除,慢于中国海关) ----------
    # 2026-11-08 三国快源任务:比中国海关更快的伙伴侧先行读数(判例=
    # MANUAL §5.16-5.18);各国规格一致,差异只在参数
    # 2026-11-13 用户裁决:台湾/越南对调——读完韩国(〇)接台湾(〇.2)
    # 2026-11-24 用户裁决"台湾和越南的展示应该和韩国一样":①②两段与
    # 〇.1 逐项同构(模板=docs/KOREA-MODULE-TEMPLATE.md),下屏文字存档
    # MANUAL §7.16
    for _code, _ttl, _figp, _aid in (
            ("TW", "九.2、台湾外贸晴雨表", "tw", "ea-tw"),
            ("VN", "九.3、越南外贸晴雨表", "vn", "ea-vn")):
        for _sec in _fast_country_block(conn, _code, _ttl, _figp, anchor_id=_aid):
            A(_sec)
        for _sec in _fast_country_kr2(conn, _code):
            A(_sec)

    body = "".join(H)
    if krzh.HANGUL.search(body):
        body = re.sub(
            r"[^<>{}\"'=\n]*[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]"
            r"[^<>{}\"'=\n]*",
            lambda m: krzh.translate(m.group(0)), body)
        if krzh.HANGUL.search(body):
            print("[console][WARN] 东亚板块韩文兜底后仍有残字,请补 tp-console/krzh.py 词典")
    return body
