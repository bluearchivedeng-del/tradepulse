#!/usr/bin/env python3
"""贸易现实控制台:验证层(物理现实)+ 存档层(官方定论)的浏览与裁决台。

三层架构定位(见 docs/README.md 运行总览):预测层市场端(乌主权债)
与物理现实同页并读——本台回答"预期兑现了吗、量到底变了多少、供需会怎样、
价格反映了多少":
  验证层:海峡/港口 AIS 遥测(IMF PortWatch)+ 美对华粮食周检(USDA FGIS,跨源)
  存档层:国别月度物量 TradeNow(吨,量的裁判)
  预测层:全球粮食供需与库存(USDA PSD 官方年度预估——发布虽迟、内容前瞻,
          辅助预判;2026-10-27 用户裁决改 USDA 单一公认基准、总量趋势窗口
          (2010/11 起,经 1960 全史→1995/96→2010/11 三轮裁决);
          FAO/IGC/CSDB 三机构对照退役(AMIS/CSDB 停采,停采数据 2026-11-06 已清库);
          市场端=乌主权债(§七)——「九、市场坐标」章节 2026-11-06 整节撤销,生成时钟归位九节
(WTO 美元口径 2026-10-26 用户裁决不进本台:汇总数据集发布滞后约 5-6 个月,
 过于延迟;勿重加。)
生成 reality_console/(已 gitignore):
  index.html          浏览器打开;阅读路径:顶部红线→〇(本次运行动态,
                      当前库 vs 上份日备份的增量摘要,2026-11-22 用户裁决
                      增设)→三(TradeNow,贸易量
                      裁判)→四(异常聚焦)(原§〇 总览接口表已迁 docs/接口复现
                      手册.md,2026-11-12)
                      (二=中国港口地域观察,2026-11-04 用户裁决港口层转向:
                       仅采中国港,按五沿海区域聚合——回答"哪个区域的量在变",
                       吞吐含内贸≠跨境贸易量;原全球港口遥测/驾驶舱/港口信号
                       /南北美份额均已退役,历史沿革见 docs 附录 E)
                      五(对华装船:ESR 周度签约 × 美 FGIS 周检;巴西 SECEX
                      腿 2026-11-05 撤,沿革见 docs 附录 E)/六(PSD 库存时钟)
                      及以后置尾=正式排列
                      (2026-10-29 用户裁决:专题置尾优于层分组插入中段,勿再归位)
  data/*.csv          原始数据完整导出(不截时钟,保持原始)
  charts/*.svg        每序列一张图,共 144 张,命名={节区码}_{主体}[_变体]:
                      §一海峡 cp_*(8 海峡×3 船型×全史+近窗)48 / §二中国
                      区域 cn_* 20 / §三物量 tn_*(34 序列×全史+近窗)68 /
                      §五 esr_* 4+fgis_* 2 / §七乌债 ukr_bond_{full,6m}
                      (§六平价 par_* 与出口流量图 2026-11-20 当日接入又
                      随面板撤下移除,沿革见 docs PROGRESS/DESIGN §18)
                      (2026-11-12 产物归一:乌债图随控制台自有图同目录,
                      reports/ 周报时代目录退役;-d 日频后缀随周频腿去除)
时钟(2026-11-03 用户裁决,修正 v0.3.21 统一时钟):验证层(一/二/四,
异常聚焦随注册节)与五/七/八展示各自自然最新(海峡源顶)——原"截断到
物量月末"的承接方(周报)已于 11-02 废除,验证层的价值恰在物量数据的
3-4 周盲窗期;原跨层对质(港口×TradeNow 方向核对)已随驾驶舱撤下
(2026-11-04)。存档层(三)按物量月度时钟;六(PSD)按营销年时钟。
运行:python3 skills/tp-console/reality_console.py
"""
import csv
import json
import re
import sys
import datetime as _dtm
from datetime import date as _date, timedelta as _td
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from tp import charts, db, indicators, portwatch, report as _report  # noqa: E402

ROOT = db.REPO_ROOT / "reality_console"
CHARTS = ROOT / "charts"
DATA = ROOT / "data"

# PortWatch country(英文) → 中文;未映射的回退英文原值
# (2026-11-10 §四 并入§二 后仅覆盖率一行消费,不再需要逐港国名中文化,
#  COUNTRY_CN/INDUSTRY_CN/_country_of 随撤,git 可考)

# FGIS grain(英文) → 中文;对华周检节的品种名
FGIS_CN = {"SOYBEANS": "大豆", "CORN": "玉米", "WHEAT": "小麦",
           "SORGHUM": "高粱", "BARLEY": "大麦", "CANOLA": "油菜籽",
           "OATS": "燕麦", "FLAXSEED": "亚麻籽", "SUNFLOWER": "葵花籽",
           "MIXED": "混合谷"}


def _stats_note(rows, window=7, seasonal=False, unit=""):
    s = indicators.stats(rows, window=window, seasonal=seasonal)
    if not s.get("latest_date"):
        return "无数据"
    parts = [f"最新 {s['latest_date']} = {indicators.fmt(s['latest_value'], 1)}{unit}"]
    if s.get("pct") is not None:
        parts.append(f"分位 {s['pct']:.0f}%")
        parts.append(f"同比 {indicators.fmt_yoy(s.get('yoy'))}")
        parts.append(s.get("status", ""))
    else:
        parts.append(s.get("status", ""))
    return " ｜ ".join(parts)


def _reg(anoms, cat, title, st, fig_html, pri=0):
    """登记极端序列(🔴),供文末'异常聚焦'区复用同一批图(不重复生成 SVG)。
    🟠 偏离不进聚焦区(数量大、噪音高),其状态在所在分区的组头/图注可见。
    pri:可信级(2026-11-05 外部评审)——0=硬信号;1=矿煤混杂国干散货
    (⚠️含矿煤降级,排序置后,分类集见 §三 _TN_DRY_MIXED 注释)。"""
    status = st.get("status", "")
    if "🔴" in status:
        pct = st.get("pct")
        anoms.append({"pri": pri,
                      "dev": -abs((pct if pct is not None else 50) - 50),
                      "cat": cat, "title": title, "st": st, "fig": fig_html})


def _fig(rows, title, fname, note, zoom_cutoff=None, zoom_label=None,
         ma_window=7):
    """画主图 + 可选的近窗放大图(同一数据截尾,便于看清最近发生的事)。"""
    blocks = []
    p = CHARTS / fname
    if charts.line_chart(rows, title, p, unit=""):
        blocks.append(
            f"<figure><figcaption><b>{title}</b><br>"
            f"<span class='note'>{note}</span></figcaption>"
            f"<img src='charts/{p.name}' loading='lazy'></figure>")
    else:
        blocks.append(f"<figure><figcaption><b>{title}</b><br>"
                      f"<span class='note'>{note}(数据不足未绘图)</span>"
                      f"</figcaption></figure>")
    if zoom_cutoff:
        zrows = [(d, v) for d, v in rows if d >= zoom_cutoff]
        zname = fname.replace(".svg", "_zoom.svg")
        zp = CHARTS / zname
        if charts.line_chart(zrows, f"{title} · 近{zoom_label}", zp,
                             ma_window=ma_window, unit=""):
            blocks.append(
                f"<figure class='zoom'><figcaption><b>↑ 近{zoom_label}放大</b>"
                f"<br><span class='note'>同图截尾;标注同上图</span>"
                f"</figcaption><img src='charts/{zp.name}' loading='lazy'>"
                f"</figure>")
    return "".join(blocks)


# PSD 品种营销年度起止月(美国口径,跨年):如"2026/27 玉米"=2026年9月-2027年8月
# 食糖为 PSD 默认口径(各国例外:巴西4-3月/印墨10-9月,详见 USDA 糖类通报)
# 2026-11-05 用户裁决:品种面=§九 CFTC 交集 6 品种,大麦/油菜籽/葵花籽/
# 花生/棉籽删出 config(停采品种行已于 2026-11-06 清出 psd_annual,采集与展示均止)
_MY_MONTHS = {"wheat": ("6", "5"),
              "rice": ("8", "7"), "corn": ("9", "8"), "soybean": ("9", "8"),
              "sugar": ("5", "4"),
              "palmoil": ("10", "9")}
_MY_SPAN = {"wheat": "6月→次年5月",
            "rice": "8月→次年7月", "corn": "9月→次年8月",
            "soybean": "9月→次年8月",
            "sugar": "5月→次年4月(PSD 默认口径,各国例外见 USDA)",
            "palmoil": "10月→次年9月(PSD 默认口径)"}


def _psd_cons(d, my):
    """国内消费:PSD 官方 domestic_consumption 直取(2026-11-19 用户裁决
    切换,采集属性 20→125);旧快照/食糖无官方值回退自算(总供给−出口−
    期末库存)——切换前全矩阵实测 5 品种×12 国×2010/11-2027/28 共 1,003
    格与自算零偏差,两条路径恒等等价。"""
    v = d.get("domestic_consumption", {}).get(my)
    if v is not None:
        return v
    try:
        return d["total_supply"][my] - d["exports"][my] - d["ending_stocks"][my]
    except (KeyError, TypeError):
        return None


def _psd_stu_series(cur, commodity, snap=None):
    """PSD 品种的库销比年度序列(全球 / 除中国两条):期末库存 ÷ 国内消费
    (总供给-出口-期末库存)。除中国口径=全球减中国——中国持主要粮种约半数
    库存且基本不出口,全球总量会掩盖真实可贸易余量(与周报 _psd_snapshot
    同口径)。marketing_year 形如 '2026/27';返回 [(my, 库销比%), ...]。
    snap=None 读 psd_annual 现值;给快照日则读 psd_vintage 定稿视图
    (2026-11-18 双视图重构:§六 主矩阵锚 WASDE 定稿)。"""
    if snap:
        rows = cur.execute(
            "SELECT attribute, country, marketing_year, value FROM psd_vintage "
            "WHERE commodity=? AND snapshot_date=?",
            (commodity, snap))
    else:
        rows = cur.execute(
            "SELECT attribute, country, marketing_year, value FROM psd_annual "
            "WHERE commodity=?", (commodity,))
    by_country = {}
    for attr, country, my, v in rows:
        by_country.setdefault(country, {}).setdefault(attr, {})[my] = v
    world, china = by_country.get("World", {}), by_country.get("China", {})

    def _stu(d, my):
        try:
            cons = _psd_cons(d, my)
            if cons is not None and cons > 0:
                return 100.0 * d["ending_stocks"][my] / cons
        except (KeyError, TypeError):
            pass
        return None

    mys = sorted(set(world.get("ending_stocks", {}))
                 & set(world.get("total_supply", {}))
                 & set(world.get("exports", {})))
    w_out = [(my, _stu(world, my)) for my in mys]
    w_out = [(my, v) for my, v in w_out if v is not None]
    x_out = []
    for my in mys:
        ex = {a: {my: world[a][my] - china.get(a, {}).get(my, 0)}
              for a in ("ending_stocks", "total_supply", "exports",
                        "domestic_consumption")
              if a in world and my in world[a]}
        v = _stu(ex, my)
        if v is not None:
            x_out.append((my, v))
    return w_out, x_out


def _wasde_rel_avail(rel_date):
    """WASDE 发布日(美东 12:00)的北京数据可见日=次日凌晨起,故 +1 天。"""
    y, m, d = map(int, rel_date.split("-"))
    return (_date(y, m, d) + _td(days=1)).isoformat()


def _wasde_window(cfg, snap_dates):
    """修订考古的发布日锚定窗口(2026-11-06 重构,取代"末两份快照+快照日
    ≥12 归属月"推断——两个判例:①时差错位,2026-11 月 WASDE=美东 11-10
    12:00=北京 11-11 凌晨采到,9-11 日发布的月份 12 日界永远判不中,导致
    修订表先误待命、再拿两份相同的快照比出全 0 表;②自家换码重采(11-05→
    11-06 豆油)会被当成 USDA 修订)。
    r=日历中最近一次"北京可见日 ≤ 最新快照"的发布;base=r 可见日前最后
    一份快照(旧口径);last=最新快照(新口径,含发布后修正)。发布延后/
    断采不改口径:变更快照哪天入档,窗口就哪天出数;重采伪差异因区间内
    无发布日,永不入选。日历缺配返回 None(展示层出待命说明,不猜日期)。"""
    rel = sorted(cfg.get("wasde_release_dates") or [])
    if not rel or not snap_dates:
        return None
    last = snap_dates[-1]
    r_cur = max((r for r in rel if _wasde_rel_avail(r) <= last), default=None)
    base = (max((s for s in snap_dates
                 if s < _wasde_rel_avail(r_cur)), default=None)
            if r_cur else None)
    v0 = (max((r[:7] for r in rel if _wasde_rel_avail(r) <= base),
              default=None) if base else None)
    pending = min((r for r in rel if _wasde_rel_avail(r) > last), default=None)
    return {"r": r_cur, "base": base, "last": last, "v0": v0,
            "v1": r_cur[:7] if r_cur else None, "pending": pending}


def _delta_section(conn):
    """〇、本次运行动态:当前库 vs 上一份日备份(=上次 daily 后的库快照)。

    基准选择(用户裁决 2026-11-22:增量摘要置顶,免通读全页):backup/
    db-YYYYMMDD.gz 中日期非今日的最新一份——daily 管线里控制台生成于
    当日备份之前,流程内基准即上次运行;当日单独重生成控制台时跳过今日
    备份,基准仍是上次 daily。无备份/读取失败降级为占位说明,不阻塞生成。
    """
    import sqlite3 as _sq
    cur = conn.cursor()
    today = _dtm.datetime.now(_dtm.timezone.utc).strftime("%Y%m%d")
    cands = sorted(p for p in (db.REPO_ROOT / "data" / "backup").glob(
        "db-????????.gz") if p.stem[3:] != today)
    head = ("<section style='margin:14px 0;padding:10px 12px;"
            "background:#f0fdf4;border-left:4px solid #16a34a'>"
            "<h3 style='margin:0 0 6px'>〇、本次运行动态(相对上次备份 {})"
            "</h3><p class='note' style='margin:4px 0'>只列有变化的章节,"
            "请至对应节阅读。</p>")
    if not cands:
        return head.format("—") + \
            "<p class='note'>backup/ 无历史日备份,无对比基准。</p></section>"
    base = cands[-1]
    base_day = f"{base.stem[3:7]}-{base.stem[7:9]}-{base.stem[9:11]}"

    def _snap(table, dcol):
        return cur.execute(
            f"SELECT COUNT(*), IFNULL(MAX({dcol}),'') FROM {table}").fetchone()

    # (表, 日期列, 页面名)——章节归属以§八生成时钟的"消费节区"为准
    # (FRO 虽落 grain_daily 表,消费方=§一 油轮失真判定;wto_monthly
    #  表名带 WTO 但内容是 TradeNow 国别物量)
    TABLES = [
        ("chokepoints_daily", "date", "一·海峡 AIS"),
        ("ports_daily", "date", "二·中国港口"),
        ("wto_monthly", "date", "三·国别物量"),
        ("grain_daily", "date", "一·油轮运价 FRO"),
        ("news_event", "published", "七·事件守望"),
        ("psd_annual", "marketing_year", "六·PSD 年度"),
        ("psd_vintage", "snapshot_date", "六·PSD 快照"),
        ("circular_issue", "published", "六·官方报告期"),
        ("fgis_weekly", "week_end", "五·FGIS 周检"),
        ("esr_weekly", "week_end", "五·ESR 周度"),
        ("esr_daily", "published", "五·ESR 日度"),
        ("bond_daily", "date", "七·乌主权债"),
    ]

    import gzip as _gz
    import shutil as _sh
    import tempfile as _tf
    tmp = _tf.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    attached = False
    try:
        with _gz.open(base, "rb") as f, open(tmp.name, "wb") as o:
            _sh.copyfileobj(f, o)
        conn.execute(f"ATTACH DATABASE '{tmp.name}' AS oldv")
        attached = True

        # 2026-11-22 用户裁决二轮:只列有变化的章节名,行数/最新等数字
        # 一律不进〇节,细节留给对应章节正文。
        changed = []
        for t, dcol, label in TABLES:
            new = _snap(t, dcol)
            try:
                old = _snap(f"oldv.{t}", dcol)
            except _sq.OperationalError:      # 老备份尚无该表
                old = (0, "")
            if new != old:
                changed.append(label)
        out = [head.format(base_day)]
        if "六·PSD 快照" in changed:
            try:
                n_upd = cur.execute(
                    "SELECT COUNT(*) FROM psd_vintage a "
                    "JOIN oldv.psd_vintage b ON"
                    "  a.commodity=b.commodity AND a.attribute=b.attribute"
                    " AND a.country=b.country"
                    " AND a.marketing_year=b.marketing_year"
                    " WHERE a.snapshot_date="
                    "  (SELECT MAX(snapshot_date) FROM psd_vintage)"
                    "   AND b.snapshot_date="
                    "  (SELECT MAX(snapshot_date) FROM oldv.psd_vintage)"
                    "   AND a.value IS NOT b.value").fetchone()[0]
                changed[changed.index("六·PSD 快照")] = (
                    "六·PSD 快照(零修订)" if n_upd == 0 else
                    f"六·PSD 快照(改数 {n_upd} 处)")
            except _sq.OperationalError:
                pass
        if changed:
            out.append("<p style='margin:4px 0'>本次有更新:"
                       + "、".join(f"<b>{c}</b>" for c in changed)
                       + "</p>")
        else:
            out.append("<p style='margin:4px 0'>各节均无数据变化。</p>")

        out.append("</section>")
        return "".join(out)
    except Exception as e:
        return head.format(base_day) + \
            f"<p class='note'>对比失败:{e}</p></section>"
    finally:
        if attached:
            conn.execute("DETACH DATABASE oldv")
        import os as _os
        _os.unlink(tmp.name)


def build(conn, cfg):
    today = _dtm.date.today()
    tn_max = conn.execute("SELECT MAX(date) FROM wto_monthly "
                          "WHERE series_id LIKE 'TN_%'").fetchone()[0]
    # §三 文字块的数据窗口声明行(2026-11-10 用户裁决:开场白整段撤下,
    # 仅留数据来源+数据窗口两行);空表回退源文档起点
    tn_min = (conn.execute("SELECT MIN(date) FROM wto_monthly "
                           "WHERE series_id LIKE 'TN_%'").fetchone()[0]
              or "2019-01")
    # 验证层自然边缘(2026-11-03 裁决):海峡/港口展示到源顶,不再截到物量月末
    cp_edge = (conn.execute("SELECT MAX(date) FROM chokepoints_daily"
                            ).fetchone()[0] or today.isoformat())
    pt_edge = (conn.execute("SELECT MAX(date) FROM ports_daily"
                            ).fetchone()[0] or today.isoformat())
    # §一/§二 文字块末行的数据窗口声明(2026-11-10 用户裁决:h2 只报"数据至",
    # 起止全窗单独一行;空表回退源文档起点)
    cp_min = (conn.execute("SELECT MIN(date) FROM chokepoints_daily"
                           ).fetchone()[0] or _report._IMF_START)
    pt_min = (conn.execute("SELECT MIN(date) FROM ports_daily"
                           ).fetchone()[0] or _report._IMF_START)
    zoom6 = (today - _dtm.timedelta(days=183)).isoformat()      # 日度序列放大窗
    m6 = today.replace(day=1)
    for _ in range(6):
        m6 = (m6 - _dtm.timedelta(days=1)).replace(day=1)
    zoom6m = m6.strftime("%Y-%m")                               # 月度序列近 6 月窗(三)
    anomalies = []
    idx_after_overview = None
    ROOT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(exist_ok=True)
    DATA.mkdir(exist_ok=True)
    c = conn.cursor()
    def _s6_spark(vals, width=76, height=26):
        """近 N 周净签约正负双向微柱:正=红柱向上(红涨),负=洗船绿柱向下,
        零=灰点;最新周加粗。vals 单位万吨(方案核心视觉:量感+方向)。"""
        n = len(vals)
        if not n:
            return ""
        mx = max([v for v in vals if v > 0], default=1.0) or 1.0
        mn = abs(min([v for v in vals if v < 0], default=0.0))
        if mn == 0 and max(vals) == 0:
            y0 = height // 2
        elif mn == 0:
            y0 = height - 4
        else:
            r = max(0.32, min(0.65, mn / (mx + mn)))
            y0 = int(height * (1.0 - r))
        up, dn = max(y0 - 2, 4), max(height - y0 - 2, 4)
        step = width // n
        bw = max(step - 3, 4)
        el = [f'<line x1="0" y1="{y0}" x2="{width}" y2="{y0}" '
              'stroke="#cbd5e1" stroke-width="1" stroke-dasharray="2,1"/>']
        for i, v in enumerate(vals):
            x = i * step + 2
            last = i == n - 1
            if v > 0:  # 红涨:净买入红柱向上(国内盘面习惯,2026-11-05)
                h = max(2, int(v / mx * up))
                c = ("#b91c1c" if last else
                     "#ef4444" if v > mx * 0.6 else "#fca5a5")
                el.append(f'<rect x="{x}" y="{y0 - h}" width="{bw + (1 if last else 0)}"'
                          f' height="{h}" fill="{c}" rx="1"/>')
            elif v < 0:  # 绿跌:洗船/解约绿柱向下
                h = max(4, int(abs(v) / max(mn, 1e-9) * dn))
                c = "#15803d" if last else "#4ade80"
                el.append(f'<rect x="{x}" y="{y0}" width="{bw + (1 if last else 0)}"'
                          f' height="{h}" fill="{c}" rx="1"/>')
            else:
                el.append(f'<circle cx="{x + bw // 2}" cy="{y0}" '
                          f'r="{2.5 if last else 1.8}" '
                          f'fill="{"#94a3b8" if last else "#cbd5e1"}"/>')
        seq = ", ".join(f"{v:+.1f}" if v else "0" for v in vals)
        tip = (f"近 {n} 周对华净签约(万吨):[{seq}]"
               "&#10;红柱向上=净买入,绿柱向下=洗船/解约,灰点=零签约"
               "(红涨绿跌)")
        return (f'<svg width="{width}" height="{height}" '
                f'viewBox="0 0 {width} {height}" '
                f'style="flex-shrink:0;cursor:help;" title="{tip}">'
                + "".join(el) + "</svg>")

    def _s6_line(vals, w=48, h=20):
        """近 N 周检验装船微折线(方向感)"""
        if len(vals) < 2:
            return ""
        lo, hi = min(vals), max(vals)
        rng = (hi - lo) or 1.0
        pts = " ".join(
            f"{2 + i * (w - 4) / (len(vals) - 1):.0f},"
            f"{h - 2 - (v - lo) / rng * (h - 4):.0f}"
            for i, v in enumerate(vals))
        return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
                f'<polyline fill="none" stroke="#0284c7" '
                f'stroke-width="1.8" points="{pts}"/></svg>')

    html = ["<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='color-scheme' content='light'>"
            "<title>贸易现实控制台</title><style>"
            ":root{color-scheme:light}"
            "body{font-family:sans-serif;margin:24px;max-width:900px;"
            "background:#fff;color:#111}"
            "h1{border-bottom:3px solid #2563eb;padding-bottom:6px}"
            "h2{border-bottom:2px solid #93c5fd;padding-bottom:4px;margin-top:36px}"
            "figure{margin:0 0 22px}img{width:100%;border:1px solid #eee}"
            ".note{color:#555;font-size:.85em}"
            "table{border-collapse:collapse;font-size:.9em;margin:8px 0}"
            "td,th{border:1px solid #ccc;padding:3px 8px}"
            ".num{text-align:right;font-variant-numeric:tabular-nums;"
            "white-space:nowrap}"
            ".RED{color:#dc2626;font-weight:bold}.ORANGE{color:#ea580c}"
            ".GREEN{color:#16a34a}.zoom{margin-left:28px;border-left:3px solid #dbeafe;padding-left:10px}.zoom img{border-color:#dbeafe}.warnline{background:#fef2f2;border-left:4px solid #dc2626;padding:8px 12px}h3{margin-bottom:4px}"
            ".grp{font-size:1.18em;margin:30px 0 10px;padding:6px 10px;"
            "background:#eff6ff;border-left:5px solid #2563eb}"
            "details{border:1px solid #e5e7eb;border-radius:6px;"
            "padding:4px 12px;margin:6px 0 16px;background:#fafafa}"
            "summary{cursor:pointer;font-weight:bold;color:#374151}"
            "details[open] summary{color:#2563eb}"
            # §五 组件(2026-11-05 外部 AI 重设计采纳:L0 横幅/L1 矩阵/微柱)
            ".s6-banner{display:flex;flex-wrap:wrap;justify-content:space-between;"
            "align-items:center;gap:8px;padding:8px 12px;border-radius:4px;"
            "margin:10px 0;border-left:4px solid #10b981;background:#f8fafc}"
            ".s6-banner--surge{border-left-color:#0284c7;background:#f0f9ff}"
            ".s6-banner--alert{border-left-color:#dc2626;background:#fef2f2}"
            ".s6-verdict{font-weight:700;font-size:.95em}"
            ".s6-flash{display:flex;align-items:center;gap:6px;flex-wrap:wrap;"
            "font-size:.85em}"
            ".s6-pill{display:inline-flex;align-items:center;gap:4px;"
            "padding:2px 7px;border-radius:3px;font-size:.82em;font-weight:600;"
            "cursor:help;white-space:nowrap}"
            ".s6-pill--mega{background:#fee2e2;color:#991b1b;"
            "border:1px solid #fca5a5}"
            ".s6-pill--norm{background:#e0f2fe;color:#075985;"
            "border:1px solid #bae6fd}"
            ".s6-pill--cancel{background:#dcfce7;color:#166534;"
            "border:1px solid #86efac;font-weight:700}"
            ".s6-pill--struct{background:#ffedd5;color:#9a3412;"
            "border:1px solid #fed7aa}"
            ".s6-pill--warn{background:#fef9c3;color:#854d0e;"
            "border:1px solid #fde047}"
            ".s6-pill--ok{background:#f1f5f9;color:#334155;"
            "border:1px solid #cbd5e1}"
            ".s6-neg{color:#16a34a;font-weight:800;background:#f0fdf4;"
            "padding:0 3px;border-radius:2px}"
            ".s6-pos{color:#dc2626}.s6-zero{color:#94a3b8}"
            ".s6-pbar{display:inline-block;width:56px;height:6px;"
            "background:#e2e8f0;border-radius:3px;overflow:hidden;"
            "vertical-align:middle;margin-left:4px}"
            ".s6-pbar i{display:block;height:100%;background:#0284c7}"
            ".s6-pbar i.low{background:#ef4444}.s6-pbar i.high{background:#16a34a}"
            ".s6-flex{display:flex;align-items:center;"
            "justify-content:space-between;gap:8px}"
            # §六 组件(2026-11-05 Claude 评审重构:L0 横幅/L1 矩阵/Δ微柱/
            # 火花线;正常格静默,仅红/橙点亮)
            ".s7-banner{display:flex;justify-content:space-between;"
            "align-items:center;flex-wrap:wrap;gap:8px;background:#f8fafc;"
            "border-left:4px solid #dc2626;border-radius:6px;"
            "padding:8px 12px;margin:10px 0}"
            ".s7-chips{display:flex;flex-wrap:wrap;align-items:center;gap:6px}"
            ".s7-chip{display:inline-flex;align-items:center;gap:4px;"
            "padding:2px 8px;border-radius:4px;font-size:.85em;font-weight:600;"
            "line-height:1.3}"
            ".s7-chip-red{background:#fef2f2;color:#991b1b;"
            "border:1px solid #fecaca}"
            ".s7-chip-org{background:#fffbeb;color:#92400e;"
            "border:1px solid #fde68a}"
            ".s7-cmeta{font-weight:400;opacity:.85}"
            ".s7-wrap{overflow-x:auto}"
            "table.s7{border-collapse:separate;border-spacing:3px;"
            "font-size:.88em;min-width:800px;table-layout:fixed;margin:8px 0}"
            "table.s7 th{background:#f1f5f9;border:1px solid #e2e8f0;"
            "border-radius:4px;padding:5px 6px;text-align:left}"
            "table.s7 td{border-radius:5px}"
            ".s7-grp td{font-size:.78em;font-weight:700;color:#64748b;"
            "padding:4px 4px 1px;border-bottom:1px solid #e2e8f0;"
            "background:transparent}"
            ".s7-cty{background:#f8fafc;border:1px solid #e2e8f0;font-weight:600;"
            "vertical-align:middle;padding:5px 8px}"
            ".s7-cty-world{background:#0f172a;color:#f8fafc}"
            ".s7-cty-agg{background:#eff6ff;color:#1d4ed8}"
            ".s7-cty-pol{background:#f5f3ff;color:#3730a3;"
            "border-left:3px solid #6366f1}"
            ".s7-badge{display:inline-block;font-size:.72em;font-weight:500;"
            "padding:0 4px;border-radius:3px;margin-left:3px;"
            "background:#e0f2fe;color:#0369a1}"
            ".s7-cell{background:#fff;border:1px solid #e2e8f0;padding:5px 7px;"
            "vertical-align:top}"
            ".s7-cell-red{background:#fef2f2;border:1.5px solid #ef4444}"
            ".s7-cell-org{background:#fffbeb;border:1.5px solid #f59e0b}"
            ".s7-na{background:#fafafa;border:1px dashed #e2e8f0;color:#cbd5e1;"
            "text-align:center;vertical-align:middle}"
            ".s7-top{display:flex;justify-content:space-between;"
            "align-items:baseline}"
            ".s7-val{font-size:1.05em;font-weight:700;color:#0f172a}"
            ".s7-cell-red .s7-val{color:#b91c1c}"
            ".s7-cell-org .s7-val{color:#b45309}"
            ".s7-unit{font-size:.72em;font-weight:400;color:#64748b;"
            "margin-left:1px}"
            ".s7-ptg{font-size:.72em;font-weight:600;color:#64748b;"
            "background:#f1f5f9;padding:0 4px;border-radius:3px}"
            ".s7-ptg-red{background:#dc2626;color:#fff}"
            ".s7-ptg-org{background:#d97706;color:#fff}"
            ".s7-bar-row{display:flex;align-items:center;gap:5px;margin-top:3px}"
            ".s7-track{position:relative;flex:1;height:5px;background:#f1f5f9;"
            "border-radius:2px;overflow:hidden}"
            ".s7-zero{position:absolute;left:50%;top:0;bottom:0;width:1px;"
            "background:#94a3b8}"
            ".s7-bar-neg{position:absolute;right:50%;top:0;bottom:0;"
            "background:#10b981}"
            ".s7-bar-pos{position:absolute;left:50%;top:0;bottom:0;"
            "background:#ef4444}"
            ".s7-dt{font-size:.72em;font-weight:600;min-width:32px;text-align:right}"
            ".s7-dt-neg{color:#059669}.s7-dt-pos{color:#dc2626}"
            ".s7-dt-0{color:#94a3b8}"
            ".s7-spark{margin:3px 0 1px;padding-top:2px;"
            "border-top:1px dashed #e2e8f0}"
            ".s7-spark svg{width:100%;height:22px;display:block}"
            # 2026-11-19 外部评审(Claude Code)采纳:移动端首列冻结/
            # 雷达待决新增胶囊(格内待决胶囊同日按用户裁决移除,样式随之清除)
            "table.s7 th:first-child,table.s7 td.s7-cty{position:sticky;"
            "left:0;z-index:2}"
            ".s7-chip-pend{background:#fff5f5;color:#991b1b;"
            "border:1.5px dashed #dc2626}"
            ".s7-chip-pend-org{background:#fffbeb;color:#92400e;"
            "border:1.5px dashed #d97706}"
            "table.s7-delta{border-collapse:collapse;width:100%;"
            "font-size:.86em;margin:8px 0}"
            "table.s7-delta th,table.s7-delta td{border:1px solid #cbd5e1;"
            "padding:5px 8px;text-align:left}"
            "table.s7-delta th{background:#f1f5f9;font-weight:700}"
            "</style></head><body>"
            "<h1>贸易现实控制台</h1>",
            f"<p>生成时间(UTC):{__import__('datetime').datetime.now(__import__('datetime').timezone.utc):%Y-%m-%d %H:%M}</p>"]

    # ============ §〇 总览接口表已随 2026-11-12 用户裁决撤出页面 ============
# 接口一览与逐接口手工复现用法(curl 直连/curl+代理/浏览器/urllib/POST)
# 迁至 docs/接口复现手册.md(端点真源仍=skills/src-*/collector.py,
# 改端点须同步该手册);顶部红线警示行保留,仍经下方锚点插在页面顶部。
    idx_after_overview = len(html)

    # ============ CSV 导出(只导仍在采集的活表;停采表 2026-11-02 移除) ============
    # ORDER BY 与各表主键一致:无序 SELECT 的全表扫描顺序跨连接不稳定
    # (2026-11-03 实测 ports_daily 同库两次导出行序不同),会破坏基线
    # 逐字节 diff 验收;排序后同库同码输出确定。
    for table, cols, fname, wcond, order in [
            ("chokepoints_daily", "*", "chokepoints_daily.csv", "",
             " ORDER BY date, portid"),
            ("ports_daily", "*", "ports_daily.csv", "",
             " ORDER BY date, portid"),
            ("wto_monthly", "series_id, date, value", "tradenow_monthly.csv",
             " WHERE series_id LIKE 'TN_%'", " ORDER BY series_id, date"),
            ("fgis_weekly", "*", "fgis_weekly.csv", "",
             " ORDER BY week_end, grain, destination"),
            ("esr_weekly", "*", "esr_weekly.csv", "",
             " ORDER BY week_end, commodity_code, country_code"),
            ("esr_daily", "*", "esr_daily.csv", "",
             " ORDER BY published, slug, commodity, dest"),
            ("psd_annual", "*", "psd_annual.csv", "",
             " ORDER BY commodity, attribute, country, marketing_year"),
            ("psd_vintage", "*", "psd_vintage.csv", "",
             " ORDER BY snapshot_date, commodity, attribute, country, "
             "marketing_year"),
            ("circular_issue", "*", "circular_issue.csv", "",
             " ORDER BY series, published"),
            ("news_event", "*", "news_events.csv", "", " ORDER BY eventid"),
            ("grain_daily", "*", "grain_daily.csv", "",
             " ORDER BY series_id, date")]:
        rows = c.execute(f"SELECT {cols} FROM {table}{wcond}{order}").fetchall()
        colnames = [d[0] for d in c.description]
        with open(DATA / fname, "w", newline="", encoding="utf-8") as f:
            wcsv = csv.writer(f)
            wcsv.writerow(colnames)
            wcsv.writerows(rows)
        html.append(f"<!-- {fname}: {len(rows)} 行 -->")

    # ============ 一、海峡 ============
    # AIS 失真判定(2026-11-10 用户裁决三连收束):只看各海峡的油轮序列——
    # 通行分位 <10 × 运价代理 FRO 分位 >90 挂旗,旗文案直给猜测(主=货仍以
    # 高费用流动+读数失真,次=真断航抢运力),不引交叉验证;干散货/集装箱
    # 不做失真判定(用户不感兴趣),BDRY 干散腿随之退役(序列已清库 2026-11-12,复活=
    # config 加回 quote+report 恢复 _dry_proxy_pct)。FRO 缺位/距令 >7 天
    # 直接展示运价腿不可用、失真判定暂停(2026-11-12 用户裁决:撤销冻结
    # BDTI 回退并清库 freight_daily——东财禁源数据不再保留,复活公式=
    # 附录 B);BWET 弃用判例见 report._tanker_proxy_pct docstring。
    tnk_pct, tnk_date = _report._tanker_proxy_pct(conn)
    tnk_fresh = (tnk_date is not None
                 and (today - _dtm.date.fromisoformat(tnk_date)).days <= 7)
    if tnk_fresh:
        _distort_note = ("<b>AIS 可能失真判定仅对油轮</b>:油轮通行分位 <10"
                    f"(窗口 {_report._IMF_START} 至 {cp_edge})× 运价代理"
                    f"分位 >90(FRO 原油轮船东股价,窗口 {_report._IMF_START}"
                    f" 至 {tnk_date})即挂旗。</p>")
    else:
        _distort_note = ("⚠️ 油轮失真判定的运价腿不可用(FRO 未就绪),失真判定"
                    "暂停——FRO 采集恢复后自动重启。</p>")
    distort = {}
    for cp in cfg["chokepoints"]:
        rows0 = c.execute("SELECT date, n_tanker FROM chokepoints_daily "
                          "WHERE portname=? AND n_tanker IS NOT NULL",
                          (cp["name"],)).fetchall()
        pct = indicators.stats(rows0).get("pct")
        # 失真判定=各海峡油轮序列 × 油运价代理(2026-11-10 用户裁决:
        # 只看油轮、且对所有海峡);干散货/集装箱不做
        fp, leg = ((tnk_pct, "FRO") if (tnk_fresh and tnk_pct is not None)
                   else (None, None))
        fr_fired = (pct is not None and pct < 10
                    and fp is not None and fp > 90)
        distort[cp["name"]] = (fr_fired, pct, fp, leg)
    # 开场白 + 失真旗分行清单(2026-11-10 用户裁决:旗从海峡灯行撤下,
    # 移到开场文字下方逐行列"XX海峡 油轮 AIS可能失真"——点名海峡+船型,
    # 不挂组头防整海峡失真误读)
    # 数据集名(图层名)只在 docs/接口复现手册.md 展示(§〇 撤出页面,2026-11-12)
    html.append("<h2>一、海峡日度通行</h2>" + _distort_note)
    _fired = [cp["label"] for cp in cfg["chokepoints"]
              if distort[cp["name"]][0]]
    if _fired:
        html.append("<p class='warnline'>"
                    + "<br>".join(f"⚠️ {lb} 油轮 AIS可能失真" for lb in _fired)
                    + "</p>")
    html.append("<p class='note'>数据来源:IMF PortWatch。</p>"
                f"<p class='note'>数据窗口:{cp_min} 至 {cp_edge}。</p>")
    for cp in cfg["chokepoints"]:
        fired, pct, fp, leg = distort[cp["name"]]
        warn = ""
        if fired:
            warn = (f"<b style='color:#dc2626'>⚠️ AIS 可能失真:</b>通行分位仅 "
                    f"{pct:.0f}% 而运价代理({leg})分位 {fp:.0f}%——运价高企"
                    "说明市场仍在高价成交,<b>货大概率仍在流动(费用高),"
                    "通行读数自身失真</b>(船舶关应答器/暗船队,或上游漏计);"
                    "次要可能:真断航初期抢运力。该读数不可作贸易量依据 ｜ ")
        chips, figs = [], []
        for metric, cn in [("n_tanker", "油轮"), ("n_dry_bulk", "干散货"),
                           ("n_container", "集装箱")]:
            rows = c.execute(f"SELECT date, {metric} FROM chokepoints_daily "
                             f"WHERE portname=? AND {metric} IS NOT NULL",
                             (cp["name"],)).fetchall()
            st = indicators.stats(rows)
            chips.append(f"{cn} {st.get('status', '')}")
            # 失真旗只标注油轮序列(2026-11-10 用户裁决:挂海峡名会让读者
            # 以为整海峡失真;判定本就只算油轮,旗与警示文案跟船型走)
            note = _stats_note(rows, unit=" 艘/日")
            t = f"{cp['label']} · {cn}通行"
            if metric == "n_tanker" and fired:
                t += " ⚠️AIS可能失真"
                note = warn + note
            fig = _fig(rows, t, f"cp_{cp['name'].split()[0].lower()}_{metric}.svg",
                       note, zoom_cutoff=zoom6, zoom_label="6月")
            figs.append(fig)
            # §四 行标题=IMF 前缀+不带失真旗(2026-11-10 用户裁决);
            # §一 图内旗与警示文案保留(⑩ 裁决不变)
            _reg(anomalies, "海峡通行",
                 f"IMF {cp['label']} · {cn}通行", st, fig)
        html.append(f"<h3 class='grp'>{cp['label']} "
                    f"<span class='note'>{' ｜ '.join(chips)}</span></h3>")
        html.append(f"<details><summary>📊 {cp['label']}图表"
                    "(干散货/油轮/集装箱 × 全史+近6月)</summary>"
                    + "".join(figs) + "</details>")

    # ============ 二、中国港口地域观察(2026-11-04 用户裁决:港口层转向) ============
    # 港口数据使命变更:全球验证 → 中国国内地域级贸易观察("哪个区域的量在变")。
    # 2026-11-10 用户裁决:§四(港口属性与监控覆盖率)并入本节——覆盖率一行
    # 小字 + 区域挂靠构成画像;逐港静态属性明细表撤下(数据在 ports_meta 库)。
    # 画像用活动数据(ports_daily 近12月挂靠构成)而非静态行业标签:72 港中
    # 49 港 top1=Mineral Products(干散港通用标签)、22 港为空,无区分度。
    # ⚠️ 区域读数含国内沿海转运≠跨境贸易量,跨境国别判断仍以第三节 TradeNow 为准。
    cn_ports = [p for p in cfg["ports"] if p.get("region")]
    by_region = {}
    for p in cn_ports:
        by_region.setdefault(p["region"], []).append(p)
    _REGION_KEY = {"环渤海": "bohai", "长三角": "yangtze", "东南沿海": "seast",
                   "珠三角": "prd", "西南沿海": "swest", "待标注": "unloc"}
    # 覆盖率一行(原§四 覆盖率表的现役信息量:72 港占中国海运进/出口份额)
    if not conn.execute("SELECT COUNT(*) FROM ports_meta").fetchone()[0]:
        portwatch.collect_ports_meta(conn)  # 空表自愈(正常由 collect 维护)
    _cov = conn.execute(
        "SELECT COUNT(*), SUM(share_country_maritime_import), "
        "SUM(share_country_maritime_export) FROM ports_meta WHERE portid IN "
        f"({','.join('?' * len(cn_ports))})",
        [p["id"] for p in cn_ports]).fetchone()
    html.append("<h2>二、中国港口地域观察</h2>"
                "<p>干散货吞吐与集装箱挂靠按五沿海区域聚合"
                "(国内沿海转运 + 跨境贸易)。</p>"
                "<p class='note'>数据来源:IMF PortWatch。</p>"
                f"<p class='note'>数据窗口:{pt_min} 至 {pt_edge}。</p>"
                f"<p class='note'>监控覆盖:{_cov[0]} 港,占中国海运进口 "
                f"{indicators.fmt(_cov[1], 1, '%')} / 出口 "
                f"{indicators.fmt(_cov[2], 1, '%')}(IMF 静态份额)。</p>")
    _prof_since = (today - _dtm.timedelta(days=365)).isoformat()
    reg_list = []
    for region, plist in by_region.items():
        ids = [p["id"] for p in plist]
        fm = ",".join("?" * len(ids))
        rows_d = c.execute(
            f"SELECT date, SUM(exports_dry_bulk + imports_dry_bulk) "
            f"FROM ports_daily WHERE portid IN ({fm}) "
            f"AND exports_dry_bulk IS NOT NULL GROUP BY date",
            (*ids,)).fetchall()
        rows_b = c.execute(
            f"SELECT date, SUM(portcalls_container) FROM ports_daily "
            f"WHERE portid IN ({fm}) AND portcalls_container IS NOT NULL "
            f"GROUP BY date", (*ids,)).fetchall()
        rows_c = c.execute(
            f"SELECT date, SUM(portcalls) FROM ports_daily "
            f"WHERE portid IN ({fm}) AND portcalls IS NOT NULL "
            f"GROUP BY date", (*ids,)).fetchall()
        reg_list.append((region, plist, rows_d, rows_b, rows_c,
                         indicators.stats(rows_d, seasonal=True),
                         indicators.stats(rows_b, seasonal=True),
                         indicators.stats(rows_c, seasonal=True)))
    reg_list.sort(key=lambda x: -abs((x[5].get("pct") or 50) - 50))
    for (region, plist, rows_d, rows_b, rows_c,
         st_d, st_b, st_c) in reg_list:
        key = _REGION_KEY.get(region, "unloc")
        html.append(f"<h3 class='grp'>{region} <span class='note'>"
                    f"{len(plist)} 港 ｜ 干散货吞吐 {st_d.get('status', '⏳回填中')}"
                    f" ｜ 集装箱 {st_b.get('status', '⏳回填中')}"
                    f" ｜ 总挂靠 {st_c.get('status', '⏳回填中')}</span></h3>")
        # 区域产业画像(2026-11-10 用户裁决:§四 并入后按区域标注主业构成;
        # 近12月挂靠船型占比 + 🌾 核心粮港数,活动数据现算。ids/fm 须在本
        # 循环按 plist 重算——沿用构建循环残留值会让五区画像全为最后区域的
        # 数字(首版实抓判例)。四项=干散/集装箱/油轮/其他(滚装/杂货等),
        # 合计恰 100%(同日方案 A 裁决:两项版加不到 100 被用户质疑,补全))
        ids = [p["id"] for p in plist]
        fm = ",".join("?" * len(ids))
        pr = c.execute(
            f"SELECT SUM(portcalls), SUM(portcalls_container), "
            f"SUM(portcalls_dry_bulk), SUM(portcalls_tanker) FROM ports_daily "
            f"WHERE portid IN ({fm}) AND date>=? AND portcalls IS NOT NULL",
            (*ids, _prof_since)).fetchone()
        if pr and pr[0]:
            ng = sum(1 for q in plist if q.get("grain"))
            _pd = round(100 * (pr[2] or 0) / pr[0])
            _pb = round(100 * (pr[1] or 0) / pr[0])
            _pt = round(100 * (pr[3] or 0) / pr[0])
            html.append(
                "<p class='note'>挂靠构成(近12月):干散货船 "
                f"{_pd}% · 集装箱船 {_pb}% · 油轮 {_pt}% · "
                f"其他 {100 - _pd - _pb - _pt}%(滚装/杂货等)"
                + (f" · 🌾 核心粮港 {ng}" if ng else "")
                + "</p>")
        fig_d = _fig(rows_d, f"中国{region} · 干散货吞吐({len(plist)} 港合计)",
                     f"cn_{key}_dry.svg",
                     "国内沿海转运 + 跨境贸易 ｜ "
                     + _stats_note(rows_d, seasonal=True, unit=" 吨/日"),
                     zoom_cutoff=zoom6, zoom_label="6月")
        fig_b = _fig(rows_b, f"中国{region} · 集装箱挂靠({len(plist)} 港合计)",
                     f"cn_{key}_box.svg",
                     "区域监控港集装箱船挂靠合计(船次,非箱量) ｜ "
                     + _stats_note(rows_b, seasonal=True, unit=" 艘/日"),
                     zoom_cutoff=zoom6, zoom_label="6月")
        port_q = {
            "portcalls": "SELECT date, portcalls FROM ports_daily "
                         "WHERE portid=? AND portcalls IS NOT NULL",
            "dry": "SELECT date, exports_dry_bulk + imports_dry_bulk "
                   "FROM ports_daily WHERE portid=? "
                   "AND exports_dry_bulk IS NOT NULL",
            "box": "SELECT date, portcalls_container FROM ports_daily "
                   "WHERE portid=? AND portcalls_container IS NOT NULL"}
        tbl = ["<table><tr><th>港口</th><th>角色</th><th>挂靠分位</th>"
               "<th>干散货分位</th><th>集装箱分位</th></tr>"]
        for p in sorted(plist, key=lambda q: (not q.get("grain"), q["label"])):
            cells = []
            for col in ("portcalls", "dry", "box"):
                rr = c.execute(port_q[col], (p["id"],)).fetchall()
                s = indicators.stats(rr, seasonal=True)
                cells.append(f"{indicators.fmt(s.get('pct'), 0, '%')} "
                             f"{s.get('status', '')}"
                             if s.get("pct") is not None else "⏳回填中")
            tbl.append(f"<tr><td>{'🌾 ' if p.get('grain') else ''}"
                       f"{p['label']}({p['name']})</td>"
                       f"<td>{p.get('role', '—')}</td>"
                       f"<td>{cells[0]}</td><td>{cells[1]}</td><td>{cells[2]}</td></tr>")
        tbl.append("</table>")
        html.append("<details><summary>📊 图表与分港明细(干散货/集装箱 × "
                    "全史+近6月;分港三分位表)</summary>"
                    + fig_d + fig_b + "".join(tbl) + "</details>")

    # ============ 三、TradeNow(贸易量判断基准:状态表可见,图表折叠) ============
    # 开场白 2026-11-10 用户裁决整段撤下(读法/口径警示真源=docs 模块三;
    # 矿煤混杂国降级标注仍随§四 注册行自见),仅留数据来源+数据窗口两行
    html.append("<h2>三、国别月度物量</h2>"
                "<p class='note'>数据来源:IMF PortWatch。</p>"
                f"<p class='note'>数据窗口:{tn_min} 至 {tn_max}。</p>")
    tn_figs = []
    # §四注册分级(2026-11-05 外部评审采纳):干散货吞吐里粮食仅占全球海运
    # 12-15%,铁矿+煤炭合计占七成以上的国家(中/巴/澳/印尼/俄/日/韩/印)
    # 其全国干散货 🔴 反映的是黑色系(地产/基建/钢铁)周期而非粮食周期,
    # 直接进§四 会以最高优先级劫持聚焦区(当日实案:韩国干散进口 🔴+61%
    # =煤炭周期、印度干散出口 🔴+95%=铁矿)——降级:注册但类名带 ⚠️含矿煤、
    # pri=1 排序置后,读数须与§五官方装船核对。纯粮食流(乌/阿/埃干散)
    # 与集装箱流不受影响;美/加干散粮与煤约对半、不降级(只标读法警示)。
    _TN_DRY_MIXED = {"CHN", "BRA", "AUS", "IDN", "RUS", "JPN", "KOR", "IND"}
    for e in cfg.get("tradenow", []):
        rows = c.execute("SELECT date, value FROM wto_monthly WHERE series_id=?",
                         (e["id"],)).fetchall()
        s = indicators.stats(rows, window=3, seasonal=True)
        note = _stats_note(rows, window=3, seasonal=True, unit=" 吨/月")
        t = f"TradeNow · {e['label']}"
        fig = _fig(rows, t, f"tn_{e['id']}.svg", note,
                   zoom_cutoff=zoom6m, zoom_label="6月", ma_window=3)
        tn_figs.append((t, s, fig))
        mixed = (e.get("iso3") in _TN_DRY_MIXED
                 and "_dry" in e.get("metric", ""))
        _reg(anomalies, "国家信号·贸易量", t, s, fig, pri=1 if mixed else 0)
    _wt = lambda v: indicators.fmt(v / 1e4, 1) if v is not None else "—"  # noqa: E731
    tn_tbl = ["<table><tr><th>序列</th><th>最新月</th><th>月度(万吨)</th>"
              "<th>近3月均(万吨)</th><th>同月分位</th><th>同比</th>"
              "<th>状态</th></tr>"]
    for t, s, _ in sorted(tn_figs,
                          key=lambda x: -abs((x[1].get("pct") or 50) - 50)):
        tn_tbl.append(
            f"<tr><td>{t.replace('TradeNow · ', '')}</td>"
            f"<td>{s.get('latest_date') or '—'}</td>"
            f"<td>{_wt(s.get('latest_value'))}</td>"
            f"<td>{_wt(s.get('mean7'))}</td>"
            f"<td>{indicators.fmt(s.get('pct'), 0, '%')}</td>"
            f"<td>{indicators.fmt_yoy(s.get('yoy'))}</td>"
            f"<td>{s.get('status', '—')}</td></tr>")
    tn_tbl.append("</table>")
    html.append("".join(tn_tbl))
    html.append(f"<details><summary>📊 {len(tn_figs)} 张序列图"
                "(全史曲线 + 近 6 个月放大,蓝粗线为 3 月均线)</summary>"
                + "".join(fig for _, _, fig in tn_figs) + "</details>")

    # ============ 四、异常聚焦(仅🔴极端,按可信度排序) ============
    # 本区只收 🔴 极端项(🟠 偏离数量大,不聚焦,状态见各分区组头/图注)。
    # 类别命名按测量层级:贸易量(TradeNow 全国跨境吨位)=最硬的国家信号;
    # 海峡=航线事件层。**全国港口信号(监控港合计/分港齐升降,含内贸)已于
    # 2026-11-04 用户裁决撤出本区**——港口监视≠贸易量、条目多噪声大;
    # 港口数据展示面(含驾驶舱)已于同日全撤,明细在库与 CSV。
    # ⚡新变化(|同比|≥10%)排在平台期极值前:单调增长序列每年刷同季新高,
    # 分位恒 100% 却无新信息(中国集装箱出口案:+0.4% 同比)——惊喜才有信息
    # 性质列措辞 2026-11-10 用户裁决两连:"平台期和新变化读起来有点怪"→
    # ⚡同比大变/趋势延续;再裁决"把变化的方向标注出来"→⚡同比大增/大减。
    # ⚡=|同比|≥10% 近一年真变化;趋势延续=水平处历史极端但同比平稳
    # (单调增长序列每年刷同季新高,分位恒 100% 却无新信息——故排在⚡之后)
    _is_new = lambda st: abs(st.get("yoy") or 0) >= 10  # noqa: E731

    def _nature(st):
        yoy = st.get("yoy")
        if yoy is None:
            return "—"
        if abs(yoy) >= 10:
            return f"⚡ 同比大{'增' if yoy > 0 else '减'}"
        return "趋势延续"

    anomalies.sort(key=lambda a: (a["pri"], 0 if _is_new(a["st"]) else 1,
                                  a["dev"]))

    def _row(cat, t, st):
        return (f"<tr><td>{cat}</td><td>{st.get('status', '')}</td>"
                f"<td>{_nature(st)}</td>"
                f"<td>{t}</td><td>{st.get('latest_date') or '—'}</td>"
                f"<td>{indicators.fmt(st.get('pct'), 0, '%')}</td>"
                f"<td>{indicators.fmt_yoy(st.get('yoy'))}</td></tr>")

    tn_anoms = [a for a in anomalies if a["cat"].startswith("国家信号")]
    cp_anoms = [a for a in anomalies if a["cat"] == "海峡通行"]
    # 展示序=国家信号块(TradeNow)在前、海峡块在后(两列表拼接为固定块序),
    # 块内按 pri(矿煤降级置后)→⚡→极端度(2026-11-10 用户问询记档)
    # 文字块 2026-11-10 用户裁决整段撤下("只是单独展示一下之前的异常"):
    # 仅🔴口径/⚠️含矿煤与⚡性质列的判读知识真源=docs 模块四;计数在表行
    # 自见,页面顶部警示行亦有计数
    html.append("<h2 id='anomaly'>四、异常聚焦</h2>"
                "<p class='note'>数据来源:§一/§三 注册的极端序列"
                "(仅🔴,生成时现算)。</p>"
                f"<p class='note'>数据窗口:海峡 {cp_min} 至 {cp_edge}"
                f" · 物量 {tn_min} 至 {tn_max}。</p>")
    html.append("<table><tr><th>类别</th><th>状态</th><th>趋势性质</th><th>序列</th>"
                "<th>最新日</th><th>分位</th><th>同比</th></tr>")
    for a in tn_anoms + cp_anoms:
        html.append(_row(a["cat"], a["title"], a["st"]))
    html.append("</table>")
    # 图表逐项折叠(2026-10-30 用户裁决):summary=状态行,展开才见图
    for a in tn_anoms + cp_anoms:
        st = a["st"].get("status", "")
        html.append(
            f"<details><summary>{st} {a['cat']} ｜ {a['title']}"
            "</summary>" + a["fig"] + "</details>")

    # (原七、印度专题已于 2026-10 移除:跨源内容(FAO/GIEWS)破坏本页
    # "仅 IMF 数据"定位;预测层部件周报第六章已有——政策阶梯/GIEWS 触发/
    # FAO 指数,历史时间线同在周报;坎德拉单港状态在库与 CSV)

    # ============ 五、美对华粮食周检(对华装船;置尾=正式排列) ============
    # 排列裁决(2026-10-29 用户):本节与八节(PSD)置尾优于层分组插入中段,
    # 主体保持"监控→物量→属性→异常"叙事流,专题深钻放最后。勿再归位中段。
    # USDA 官方出口检验(对华),滞后约 4 天——验证层"中国买船了吗"的直接证据。
    # ⏱ 自然最新(2026-10-26 用户裁决"最快官方口径截断失义";2026-11-03 时钟
    # 裁决后验证层同展自然边,本节不再单独例外),且不参与跨层裁决(无核对列)。
    # 序列 2025-01 起(不足两年):分位对照有限;玉米/小麦对华为间歇性采购
    # (数周乃至数月才有船),样本积累期不给分位与状态灯(五守卫之样本守卫)。
    fgis_by_grain = {}
    for w, g, t in c.execute(
            "SELECT week_end, grain, tons FROM fgis_weekly "
            "WHERE destination LIKE 'CHINA%' "
            "ORDER BY week_end"):
        fgis_by_grain.setdefault(g, []).append((w, t))
    fgis_max = max((s[-1][0] for s in fgis_by_grain.values()), default=None)
    fgis_first = min((s[0][0] for s in fgis_by_grain.values()), default=None)
    n_wk_all = c.execute(
        "SELECT COUNT(DISTINCT week_end) FROM fgis_weekly").fetchone()[0]
    # 全期基线动态计算(2026-10-27 回填至 2019 后,历史长度随采集扩展,
    # 硬编码基线会失真——49%/82% 与两年样本时代的 33%/69% 差异即例证)
    base_parts = []
    for g in ("SOYBEANS", "SORGHUM", "CORN", "WHEAT"):
        if g not in fgis_by_grain:
            continue
        r = c.execute(
            "SELECT SUM(CASE WHEN destination LIKE 'CHINA%' THEN tons ELSE 0 END)"
            "*100.0 / SUM(tons) FROM fgis_weekly WHERE grain=?", (g,)).fetchone()
        if r and r[0] is not None:
            base_parts.append(f"{FGIS_CN.get(g, g)} {r[0]:.0f}%")
    base_txt = " / ".join(base_parts) or "—"
    # PSD 品种映射与产量查询(FGIS 品种名 → psd_annual 商品 id);大麦
    # 已删出 psd config(2026-11-05,行已清),不再出同比读数
    _PSD_GRAIN = {"SOYBEANS": "soybean", "CORN": "corn", "WHEAT": "wheat"}

    def _prod_yoy(psd_id):
        """美国当季(最新营销年)产量同比;返回 (pct, 营销年, 当季, 上年)百万吨。"""
        if not psd_id:
            return None
        rows = c.execute(
            "SELECT marketing_year, value FROM psd_annual WHERE commodity=? "
            "AND country='United States' AND attribute='production' "
            "ORDER BY marketing_year DESC LIMIT 2", (psd_id,)).fetchall()
        if len(rows) < 2 or not rows[1][1]:
            return None
        cur, prev = rows[0][1], rows[1][1]
        return (100.0 * (cur - prev) / prev, rows[0][0],
                cur / 1000.0, prev / 1000.0)
    # 文字块 2026-11-10 用户裁决整段撤下,仅留数据来源+数据窗口两行
    # (三条数据腿窗口不同,分腿列出;签约领先/转购南美等判读知识真源=
    # docs 模块五读法段);h2 副题与括号同批撤下(裸标题,§一~§四 同款)
    _esr_lo, _esr_hi = c.execute(
        "SELECT MIN(week_end), MAX(week_end) FROM esr_weekly").fetchone()
    _fg_lo, _fg_hi = c.execute(
        "SELECT MIN(week_end), MAX(week_end) FROM fgis_weekly").fetchone()
    _ed_lo, _ed_hi = c.execute(
        "SELECT MIN(published), MAX(published) FROM esr_daily").fetchone()
    html.append("<h2>五、对华粮食装船</h2>"
                "<p class='note'>数据来源:USDA FAS(ESR 出口销售周报 + "
                "日度大单公告)+ USDA FGIS(出口检验)。</p>"
                f"<p class='note'>数据窗口:签约 {_esr_lo} 至 {_esr_hi}"
                f" · 检验 {_fg_lo} 至 {_fg_hi}"
                f" · 大单 {_ed_lo[:10]} 至 {_ed_hi[:10]}。</p>")

    # —— 中美采购异常雷达(2026-11-05 用户要求聚焦异常:签约异常/出口异常
    #    →贸易摩擦信号的一眼判定):签约腿=ESR 对华「近 4 个发布周无任何
    #    正净签约」(零活动周 API 无行=零)——历史验证(2026-11-05 实测):
    #    大豆历史红灯率仅 5% 且 4 个红段全部对应真实摩擦(2018-11 洗船潮/
    #    2019-01 谈判破裂/2025-06~08 关税战/2025-10 停买);高粱 2018-09~
    #    2019-02 反倾销调查期连红 25 周;玉米 2025-04 起结构性停买(红段
    #    ≥12 周改判「停买持续」,不按新触发闪红——判例同 FGIS 死流行裁决)。
    #    检验腿=FGIS 对华 4 周分位(与主表同口径)。信号性质:ESR 为法律
    #    强制申报(单日 10 万吨+ 24h 内公告)、FGIS 为物理检验——比新闻慢
    #    4-10 天,但可证伪新闻(真变差 vs 嘴上变差);ESR 可洗船、政治大单
    #    可高估商业性,终验看 FGIS。
    # 2026-11-10 用户裁决:§五 品种面只留大豆(玉米/高粱撤出展示——玉米
    # 结构性停买 80 周死序列、高粱量级零头;数据照采不删,复活=加回两行)
    _RADAR = ((801, "SOYBEANS", "大豆"),)
    _esr_grid = [w for (w,) in c.execute(
        "SELECT DISTINCT week_end FROM esr_weekly ORDER BY week_end")]
    radar_light = {}
    radar_tip = {}
    radar_diag = {}
    for cc, g, cn in _RADAR:
        net = dict(c.execute(
            "SELECT week_end, net_sales FROM esr_weekly WHERE commodity_code=? "
            "AND country_code=5700", (cc,)).fetchall())
        # 当前签约状态与摩擦段起点(沿全局 ESR 周历回走)
        def _fric(t):
            pos = [v for w, v in net.items()
                   if 0 <= (_date.fromisoformat(t)
                            - _date.fromisoformat(w)).days <= 28
                   and v and v > 0]
            return not pos
        w_now = _esr_grid[-1] if _esr_grid else None
        fric_now = bool(w_now) and _fric(w_now)
        since = None
        if fric_now:
            i = len(_esr_grid) - 1
            while i >= 0 and _fric(_esr_grid[i]):
                since = _esr_grid[i]
                i -= 1
        weeks4 = _esr_grid[-4:]
        net4 = sum(v for w, v in net.items() if w in weeks4 and v)
        last_net = net.get(w_now)
        # 检验腿:对华 4 周分位(同主表口径)+ 停流判定
        frows = fgis_by_grain.get(g) or []
        fs = indicators.stats(frows, window=4) if frows else {}
        fp = fs.get("pct")
        f_stale = (fgis_max and frows
                   and (_date.fromisoformat(fgis_max)
                        - _date.fromisoformat(frows[-1][0])).days > 70)
        # 未知目的在手激增(周环比 +≥50% 且 +≥10 万吨)
        unk = dict(c.execute(
            "SELECT week_end, outstanding FROM esr_weekly WHERE "
            "commodity_code=? AND country_code=9990", (cc,)).fetchall())
        u_mark = ""
        if w_now and unk.get(w_now) is not None:
            prev_u = [unk[w] for w in _esr_grid[:-1] if unk.get(w) is not None]
            if prev_u:
                du = unk[w_now] - prev_u[-1]
                if du >= 100000 and unk[w_now] >= 1.5 * prev_u[-1]:
                    u_mark = "、未知在手激增"
        f_bad = f_stale or (fp is not None and fp <= 15)
        if fric_now and (since and (_date.fromisoformat(w_now)
                                    - _date.fromisoformat(since)).days >= 84):
            light = "🟠 停买持续"
            note = f"对华无正签约 ≥12 周(自 {since})"
        elif fric_now and f_bad:
            light = "🔴 摩擦信号"
            note = "签约 4 周无正净 × 检验塌缩(双腿确认)"
        elif fric_now or f_bad:
            light = "🟡 单腿异常"
            note = ("签约腿:4 周无正净签约" if fric_now
                    else "检验腿:对华分位塌缩" + ("(停流)" if f_stale else ""))
        else:
            light = "🟢 正常"
            note = ""
        marks = (("洗船周" if (last_net or 0) < 0 else
                  "尖峰周" if (last_net or 0) > 0 and net4 and last_net >= net4
                  else "") + u_mark).lstrip("、")
        tip = ("摩擦判定:签约腿=近 4 个 ESR 发布周对华无任何正净签约;"
               "检验腿=FGIS 对华 4 周分位≤15% 或停流;双红=摩擦,单红=关注;"
               "红段≥12 周改判停买持续(结构性,非新事件)。历史验证见 docs"
               "/README §五。ESR 强制申报+FGIS 物理检验——慢于新闻 4-10 天"
               "但可证伪新闻;签约可洗船,终验看检验。")
        radar_tip[cn] = tip
        radar_diag[cn] = dict(fric=fric_now, fbad=f_bad, net4=net4,
                              last=last_net, fp=fp, stale=f_stale)
        radar_light[cn] = light + ((
            f"<br><span class='note'>{' · '.join(x for x in (note, marks) if x)}"
            f"</span>") if (note or marks) else "")

    # 2026-11-05 外部评审采纳:营销年累计进度(出口目标完成率)=FGIS 全
    # 目的地累计检验 ÷ USDA 美国全年出口预估(§六 PSD),并与近 5 个营销年
    # 同周(同"入营销年天数")平均完成率对比——单周近 4 周均易受飓风封港/
    # 河道枯水扰动,年度完成率是交易员看周度出口的核心锚;落后均值→下月
    # WASDE 大概率被迫下调出口/上调结转(§五→§六 的先行指标)。高粱无
    # PSD 分项不给数(判例);历史年对照用各年终版出口预估(含轻微后见)。
    _MY_START_M = {"WHEAT": 6, "CORN": 9, "SOYBEANS": 9}

    def _my_start(my):
        return f"{my[:4]}-{_MY_START_M[g]:02d}-01"

    def _cum_tons(grain, start, cutoff):
        return c.execute(
            "SELECT COALESCE(SUM(tons),0) FROM fgis_weekly WHERE grain=? "
            "AND week_end>? AND week_end<=?", (grain, start, cutoff)
        ).fetchone()[0]

    def _pace_cell(psd_id):
        exp_d = {my: v for my, v in c.execute(
            "SELECT marketing_year, value FROM psd_annual WHERE commodity=? "
            "AND attribute='exports' AND country='United States'",
            (psd_id,)).fetchall() if v}
        if not exp_d or g not in _MY_START_M or not fgis_max:
            return "—"
        my_cur = max(exp_d)
        st_cur = _my_start(my_cur)
        if st_cur > fgis_max:  # 营销年尚未开始(如 6 月起的小麦在 5 月)
            return "—"
        elapsed = (_date.fromisoformat(fgis_max)
                   - _date.fromisoformat(st_cur)).days
        # psd_annual 为千吨口径,×1000 与 FGIS 吨对齐(量纲判例)
        cur_pct = (100.0 * _cum_tons(g, st_cur, fgis_max)
                   / (exp_d[my_cur] * 1000.0)) if exp_d[my_cur] else None
        if cur_pct is None:
            return "—"
        hist = []
        for my in sorted(exp_d)[-6:-1]:
            st = _my_start(my)
            cutoff = (_date.fromisoformat(st)
                      + _td(days=elapsed)).isoformat()
            if exp_d[my] and cutoff >= st:
                hist.append(100.0 * _cum_tons(g, st, cutoff)
                            / (exp_d[my] * 1000.0))
        dpp = (cur_pct - sum(hist) / len(hist)) if len(hist) >= 3 else None
        tip = (f"营销年累计检验(全目的地)÷USDA 全年出口预估,较近 {len(hist)} "
               f"个营销年同周均值的偏差;正=快于常态,负=落后(下月 WASDE 或"
               f"被迫下调出口);海运检验口径不含内陆铁路/集装箱流,绝对值天然"
               f"<100%(玉米约八成)——看 Δpp 斜率")
        return (f"<span title='{tip}'>{cur_pct:.0f}%"
                + (f"<br><span class='note'>{dpp:+.0f}pp</span>"
                   if dpp is not None else "") + "</span>")

    fgis_figs = []
    for g, rows in sorted(fgis_by_grain.items()):
        if g != "SOYBEANS":
            # 品种面 2026-11-10 用户裁决只留大豆(检验图组随 L1 同步收缩;
            # 其余品种数据在库,FGIS 全量照采)
            continue
        s = indicators.stats(rows, window=4)
        # 同比:近 4 观测周合计 vs 去年同窗合计(每周 −364 天 ±14 天匹配;
        # 2026-11-04 由"最新单周 vs 去年同周"改窗合计——高粱 9 月骤停这类
        # 变化在单周口径下被近零值噪声淹没,窗合计让 ⚡ 新变化可见)
        w4 = rows[-4:]
        ly4 = sum(
            next((t for x, t in rows
                  if abs(_date.fromisoformat(x).toordinal()
                         - (_date.fromisoformat(w).toordinal() - 364)) <= 14),
                 0.0)
            for w, _ in w4)
        cur4 = sum(t for _, t in w4)
        yoy = 100.0 * (cur4 - ly4) / ly4 if ly4 else None
        # 去年同窗恰为零(如高粱 2025 低产年)时,同比退化为与"3 个月前"
        # 的 4 周窗比较——年内骤停要有显式标记,不能因分母为零而静默 "—"
        yoy_tag = ""
        if yoy is None and ly4 == 0 and len(rows) >= 9:
            pq = sum(t for _, t in rows[-13:-9])
            if pq >= 1000 and cur4 < 0.2 * pq:
                yoy = 100.0 * (cur4 - pq) / pq
                yoy_tag = "(较3个月前)"
        cn = FGIS_CN.get(g, g)
        # 图注手工拼(同比与上表同口径:近 4 观测周 vs 去年同窗)
        note = (f"最新 {s['latest_date']} = "
                f"{indicators.fmt(s['latest_value'])} 吨/周")
        if s.get("pct") is not None:
            note += f" ｜ 分位 {s['pct']:.0f}%"
        note += (f" ｜ 同比(近4周vs去年同窗) {indicators.fmt_yoy(yoy)}{yoy_tag}"
                 f" ｜ {s.get('status', '')}")
        # 标题带状态标注(2026-11-05 用户要求:折叠图展开即可见哪张异常);
        # 停流品种标 ⛔ 而非状态灯——序列已死,残余读数会误导
        _dead = (fgis_max
                 and (_date.fromisoformat(fgis_max)
                      - _date.fromisoformat(rows[-1][0])).days > 70)
        t = (f"FGIS 对华周检 · {cn}"
             + (f"【⛔ 停流 止于 {rows[-1][0]}】" if _dead else
                f"【{(s.get('status') or '').strip()} · "
                f"{indicators.fmt(s.get('pct'), 0, '%')}】"))
        fig = _fig(rows, t, f"fgis_{g.lower()}.svg", note,
                   zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)
        # 中国占美国出口比(近 4 个对华观测周,与"近4周均"同窗):
        # 对华爆买/缺位时分辨"中国的事还是全球的事"的关键一格
        w4 = [w for w, _ in rows[-4:]]
        marks4 = ",".join("?" * len(w4))
        tot4 = c.execute(
            f"SELECT SUM(tons) FROM fgis_weekly WHERE grain=? "
            f"AND week_end IN ({marks4})", (g, *w4)).fetchone()[0]
        chn4 = sum(t for _, t in rows[-4:])
        share = 100.0 * chn4 / tot4 if tot4 else None
        # 美国当季产量同比(PSD):供给侧背景——产量增而对华分位低=中国侧原因
        # (关系/替代);产量减而分位低=供给侧可解释。高粱无 PSD 分项(代码
        # 多路探测未收录),显示"—"以占比列代判
        py = _prod_yoy(_PSD_GRAIN.get(g))
        if py:
            prod_cell = (f"<span title='USDA PSD {py[1]}:美国产量 "
                         f"{py[2]:.1f} 百万吨(上年 {py[3]:.1f})'>"
                         f"{py[0]:+.0f}%</span>")
        elif g == "SORGHUM":
            prod_cell = ("<span title='PSD 无高粱分项,以中国占比列代判:"
                         "总量与占比同崩=大客户离场;总量稳而占比跌=中国转向'>—</span>")
        else:
            prod_cell = "—"
        pace_cell = _pace_cell(_PSD_GRAIN.get(g))
        fgis_figs.append((g, cn, s, yoy, yoy_tag, share, pace_cell,
                          prod_cell, fig))
    # 活跃流/停流注记 2026-11-10 用户裁决删除(与品种面收缩同轮:
    # 停流日期知识归 docs 附录 E 记档;_edge_o/_active/stopped 随撤)

    # —— 签约 vs 检验(USDA FAS 周度出口销售 ESR;2026-11-04 外部评审 1.0
    #    因子落地,附录 B ESRQS 复活):签约领先检验 4-8 周——政治大单/关税
    #    豁免突击采购/洗船(负净签约)/Unknown Destinations 隐蔽买盘的第一
    #    现场,CBOT 亦在签约周定价。官方 keyed API(api.fas.usda.gov,
    #    DEMO_KEY 免注册);周吨,营销年标签=结束年。
    _ESR_COM = {801: ("大豆", "SOYBEANS")}  # 品种面 2026-11-10 用户裁决只留大豆

    # —— 对华+未知总承诺进度(2026-11-05 四轮评审采纳):(累计装船+未装船
    #    在手)对华与未知目的地两腿合计 ÷ USDA 全年出口预估,较近 5 营销年
    #    同周均值 Δpp——合同已签口径比 FGIS 船到港提前 4-6 周预示 WASDE
    #    被迫改口;销售旺季持续领先均值 ≥5pp≈USDA 后续上调出口/下调结转
    #    的最硬领先底座。全目的地版需逐国拉取(≈新采集维度,API 无世界
    #    端点,countryCode=0000 实测空),未做——本列为对华+未知腿,中国系
    #    占比的系统偏差被同周对照抵消;高粱无 PSD 分项不给数(判例同上)。
    def _esr_commit_cell(cc, psd_id):
        if not psd_id:
            return "—"
        # PSD 键为 "YYYY/YY" 字符串(如 2026/27),ESR market_year 为结束年
        # int(2027)——映射不对则全列静默 "—"(2026-11-05 diff 验收实抓)
        _pk = lambda m: f"{m - 1}/{str(m)[2:]}"  # noqa: E731
        exp_d = {my: v for my, v in c.execute(
            "SELECT marketing_year, value FROM psd_annual WHERE commodity=? "
            "AND attribute='exports' AND country='United States'",
            (psd_id,)).fetchall() if v}
        if not exp_d:
            return "—"
        my_cur = c.execute("SELECT MAX(market_year) FROM esr_weekly "
                           "WHERE commodity_code=?", (cc,)).fetchone()[0]
        if my_cur is None or _pk(my_cur) not in exp_d:
            return "—"
        w_cur = c.execute(
            "SELECT MAX(week_end) FROM esr_weekly WHERE commodity_code=? "
            "AND market_year=?", (cc, my_cur)).fetchone()[0]
        if not w_cur:
            return "—"

        def _commit(my, week):
            tot = 0.0
            for pc in (5700, 9990):
                r = c.execute(
                    "SELECT accum_exports, outstanding FROM esr_weekly "
                    "WHERE commodity_code=? AND country_code=? AND "
                    "market_year=? AND week_end=?",
                    (cc, pc, my, week)).fetchone()
                if r:
                    tot += (r[0] or 0) + (r[1] or 0)
            return tot

        # psd 千吨 ×1000 对齐吨(量纲判例同 _pace_cell);本组 ESR 品种
        # (大豆/玉米/高粱)营销年均为 9 月起
        cur_pct = 100.0 * _commit(my_cur, w_cur) / (exp_d[_pk(my_cur)] * 1000.0)
        elapsed = (_date.fromisoformat(w_cur)
                   - _date.fromisoformat(f"{my_cur - 1}-09-01")).days
        hist = []
        for m in range(my_cur - 5, my_cur):
            if _pk(m) not in exp_d or not exp_d[_pk(m)]:
                continue
            tgt = (_date.fromisoformat(f"{m - 1}-09-01")
                   + _td(days=elapsed)).isoformat()
            wk = c.execute(
                "SELECT week_end FROM esr_weekly WHERE commodity_code=? AND "
                "market_year=? ORDER BY ABS(julianday(week_end)-julianday(?)) "
                "LIMIT 1", (cc, m, tgt)).fetchone()
            if wk:
                hist.append(100.0 * _commit(m, wk[0])
                            / (exp_d[_pk(m)] * 1000.0))
        dpp = (cur_pct - sum(hist) / len(hist)) if len(hist) >= 3 else None
        tip = (f"(累计装船+未装船在手)对华与未知目的地合计÷USDA 全年出口"
               f"预估,小字=较近 {len(hist)} 个营销年同周均值 Δpp;合同口径"
               f"领先 FGIS 船到港 4-6 周;仅对华+未知两腿(非全目的地),"
               f"绝对值≈中国系占比——看 Δpp 才是进度信号")
        return (f"<span title='{tip}'>{cur_pct:.0f}%"
                + (f"<br><span class='note'>{dpp:+.0f}pp</span>"
                   if dpp is not None else "") + "</span>")

    # —— 同季分位(2026-11-05 用户要求落地):营销年起点(9/1)至最新周的
    #    对华累计净签约(主行)与累计装船(小字),在库内各历史季同窗累计
    #    分布中的分位——"本季中国买/装得算多还是少"的一眼定位。零活动周
    #    API 不返回行=计 0(累计不受影响);2018/19 季窗内无行时不入对照
    #    基(起点早于采集 horizon 2019,缺收≠停买;而 2025/26 大豆秋季
    #    停买季虽窗内无行,但其季在 horizon 内=真零,保留在基内)。
    def _esr_season_cell(cc):
        # 全局发布钟锚定(2026-11-10 二轮评审,同 win4 Bug2 修复):按品种
        # 取 MY/周会在对华零活动时滞留旧季;三品种共享 9/1 营销年
        g = c.execute("SELECT market_year, week_end FROM esr_weekly "
                      "ORDER BY week_end DESC LIMIT 1").fetchone()
        if not g:
            return "—"
        my_cur, w_cur = g
        elapsed = (_date.fromisoformat(w_cur)
                   - _date.fromisoformat(f"{my_cur - 1}-09-01")).days

        def _cum(m, col):
            end = (_date.fromisoformat(f"{m - 1}-09-01")
                   + _td(days=elapsed)).isoformat()
            return c.execute(
                f"SELECT COALESCE(SUM({col}),0) FROM esr_weekly WHERE "
                "commodity_code=? AND country_code=5700 AND market_year=? "
                "AND week_end<=?", (cc, m, end)).fetchone()[0], end

        base = []
        for m, in c.execute(
                "SELECT DISTINCT market_year FROM esr_weekly WHERE "
                "commodity_code=? AND market_year<? ORDER BY market_year",
                (cc, my_cur)).fetchall():
            s, end = _cum(m, "net_sales")
            # 入基守卫(2026-11-10 外部评审修正,与 win4 同款):原"存在
            # week_end<=阶段日的行"对早期采集中断的季恒真,会把缺口当零采购;
            # 改查该季数据(任一目的地)是否已采到当前阶段日
            mx = c.execute(
                "SELECT MAX(week_end) FROM esr_weekly WHERE "
                "commodity_code=? AND market_year=?", (cc, m)).fetchone()[0]
            if mx and mx >= end:
                base.append((s, _cum(m, "weekly_exports")[0]))
        if len(base) < 3:
            return "—"
        cur_s = _cum(my_cur, "net_sales")[0]
        cur_e = _cum(my_cur, "weekly_exports")[0]

        def _pct(cur, idx):
            # 中秩分位(2026-11-10 二轮评审焦点3:与 win4 统一,并列计半——
            # 消除"打平历史最高=100%"与 ⚡ 的语义冲突,季初两列口径一致)
            dist = [b[idx] for b in base]
            return 100.0 * (sum(1 for v in dist if v < cur)
                            + 0.5 * sum(1 for v in dist if v == cur)) / len(dist)

        def _word(cur, pct):
            if cur == 0:
                return "零·停买"
            return "偏高" if pct >= 70 else "偏低" if pct <= 30 else "正常"

        ps, pe = _pct(cur_s, 0), _pct(cur_e, 1)
        tip = (f"营销年 9/1 至最新周({w_cur})的对华累计净签约(主行)/累计装船"
               f"(小字),在库内 {len(base)} 个历史季同窗累计中的分位——本季"
               f"采购/装船快慢定位:≥70% 偏高、30-70% 正常、≤30% 偏低、"
               f"零=本季停买;对华口径(未知目的另列)")
        return (f"<span title='{tip}'>{ps:.0f}%·{_word(cur_s, ps)}"
                f"<br><span class='note'>装 {pe:.0f}%·{_word(cur_e, pe)}"
                "</span></span>")

    def _esr_win4_cell(cc):
        """近4周对华净签约的历史同窗分位(2026-11-06 用户裁决新增:回答
        "最近几周的签约强度在同期历史上是否正常")。day-of-season 锚定
        (各季对齐到与当前季相同的季内 28 天窗,零活动周无行=计 0)——
        固定日历窗会给历史季多算活跃周而系统性压低当前分位(11-05 判例);
        单周净签约被政治大单/洗船支配噪声大,4 周窗对应月度采购节奏且与
        L0 判定/检验腿 4 周口径一致;当周值+历季同周排名入悬停(回答
        "当周是否正常")。
        2026-11-10 外部评审(Gemini)修订采纳五项(判例逐条实测证实):
        ①正锚=起始年 9/1(原结束年 9/1 负锚,跨闰年 2 月的历史季窗口
        错位 1 天);②历史季窗中心化 (D-25, D+3]——周四相位随年漂移,
        原窗 (D-28, D] 使历史窗系统性偏早 0~5 天(实测 8 季均值 -2.6),
        爬坡期压低基线虚增当前分位;中心化后偏移收敛 [-3,+3] 均值 0;
        ③中秩分位(并列计半)——并列历史最高不再误触 ⚡,原 s<=cur 惯例
        在 0 值/并列处虚高;④入基守卫改覆盖检查——原"该季存在 week_end
        <=当前周的行"对历史季恒真,采集中断的季会被当零采购入基;改查
        该季数据(中国+未知任一)是否已采到当前进度 D;⑤量级门槛(吨,
        4 周合计:大豆 25 万/玉米 15 万/高粱 6 万,评审启发式)——淡季/
        稀疏品种"绝对量极小+分位极高"假阳性降级为「零星采购」不出
        偏高/⚡;另悬停补常态中位倍数(剔除 ≤0 停买季后的中位数比值)。
        季初不足 4 完整周不出滚动分位(9 月残周+相位,退看累计分位)。
        2026-11-10 二轮评审(Claude)修复三 Bug(均当日实况实证):①全局
        发布钟锚定 w_cur(原按品种取,玉米对华零活动滞留 MY2026 整窗错季
        56 天);②季初守卫改日历判据 D<21 或全局发布周数<4(原对华行数判
        会误杀含零活动周的季中窗口,玉米当日 0 行即中招);③当周值/同周值
        严格取末周行缺行计 0(原 hv[-1] 是"最后有行周"的值)。另:入基守卫
        升级跨品种 MAX(防高粱/玉米真零采购季被当未采集踢出基线)、季末
        钳制 D_hist=min(D,361)(防 8/31 残周挤出 8 月首周,不按天数归一——
        结转脉冲非均匀采购)、⚡改严格破纪录且过量级门槛、当周 0/负不计
        排名(防"0 万吨排中游")、并列标注「并列第」;量级门槛标定=物理
        船期(巴拿马型 6-6.5 万吨:大豆≈4 船/玉米≈2.5-3 船/高粱≈1 船,
        勿用历史同窗分位做门槛——淡季会自动坍缩归零失去过滤作用)。"""
        rows = c.execute(
            "SELECT market_year, week_end, net_sales FROM esr_weekly WHERE "
            "commodity_code=? AND country_code=5700 ORDER BY week_end",
            (cc,)).fetchall()
        # 全局发布钟锚定(二轮评审 Bug2 修复):w_cur/my_cur 取全表最新周——
        # 单品种对华零活动时行缺失,按品种取会滞留旧季(当日实况:玉米对华
        # 最新行 2026-09-03=MY2026,滞后全局 56 天,整窗错季)
        g = c.execute("SELECT market_year, week_end FROM esr_weekly "
                      "ORDER BY week_end DESC LIMIT 1").fetchone()
        if not g:
            return None
        my_cur, w_cur = g
        # 起始年 9/1 正锚(market_year 标签=结束年):D=当前季内进度天数
        _start = lambda m: _date.fromisoformat(f"{m - 1}-09-01")  # noqa: E731
        D = (_date.fromisoformat(w_cur) - _start(my_cur)).days

        def _win(m, dlo, dhi):
            return [v or 0 for my, w, v in rows if my == m and
                    dlo < (_date.fromisoformat(w) - _start(m)).days <= dhi]

        # 季初守卫(二轮评审 Bug1 修复):看日历进度与全局已发布周数——
        # 窗口含零活动周(缺行)≠季初,用对华行数判会把玉米/高粱季中误杀
        # (当日实况:玉米当前窗 0 行)
        n_gw = c.execute(
            "SELECT COUNT(DISTINCT week_end) FROM esr_weekly "
            "WHERE market_year=? AND week_end<=?",
            (my_cur, w_cur)).fetchone()[0]
        if D < 21 or n_gw < 4:
            return None  # 季初不足 4 个发布周(9 月残周),不出滚动分位
        wv = _win(my_cur, D - 28, D)
        s_cur = sum(wv)
        # 当周值=严格取 offset==D 的行,缺行=0(二轮评审 Bug3 修复:原
        # wv[-1] 是"最后一条有行周"的值,末位零活动周时会错取两周前的值)
        wk_cur = sum(v for my, w, v in rows if my == my_cur and
                     (_date.fromisoformat(w) - _start(my_cur)).days == D)
        _GATE = {801: 25e4, 401: 15e4, 701: 6e4}  # 量级门槛(吨/4周)
        base = []
        for (m,) in c.execute(
                "SELECT DISTINCT market_year FROM esr_weekly WHERE "
                "commodity_code=? AND market_year<? ORDER BY market_year",
                (cc, my_cur)).fetchall():
            # 入基守卫(二轮评审升级:跨品种查 MAX)——单品种守卫会把"该品种
            # 当季真零采购"(高粱/玉米停买季两国均无行)误判为数据未采集而
            # 踢出基线;三品种同一采集任务,任一有行即证周报已覆盖该季
            mx = c.execute(
                "SELECT MAX(week_end) FROM esr_weekly WHERE "
                "market_year=?", (m,)).fetchone()[0]
            if (mx and (_date.fromisoformat(mx) - _start(m)).days >= D):
                # 季末钳制(二轮评审焦点1):D≥362 时右缘越过 8/31 挤出 8 月
                # 首周且纳入结转残周;历史窗最大停 (336,364]
                dh = min(D, 361)
                hv = _win(m, dh - 25, dh + 3)  # 中心化窗(长 28 天,恰 4 周四)
                wk_h = sum(v for my, w, v in rows if my == m and
                           dh - 4 < (_date.fromisoformat(w) - _start(m)).days
                           <= dh + 3)  # 同周值=中心化末周(7 天窗),缺行=0
                base.append((m, sum(hv), wk_h))
        if len(base) < 3:
            return None
        # 中秩分位:并列计半(打平历史最高≈93.8%,严格破纪录才 100%)
        n_less = sum(1 for _, s, _ in base if s < s_cur)
        n_equal = sum(1 for _, s, _ in base if s == s_cur)
        pct = 100.0 * (n_less + 0.5 * n_equal) / len(base)
        if s_cur < 0:
            word = "净洗船"
        elif s_cur == 0:
            word = "零签约"
        elif s_cur < _GATE.get(cc, 0):
            word = "零星采购"
        else:
            word = ("偏高" if pct >= 70 else "偏低" if pct <= 30 else "正常")
        # ⚡=严格破同窗纪录且过量级门槛(中秩下打平最高≈94% 不触发)
        top = bool(base) and s_cur > max(s for _, s, _ in base) \
            and s_cur >= _GATE.get(cc, 0)
        # 当周排名(二轮评审焦点4):wk_cur>0 才给——零签约/净洗船周不计
        # 排名(防"0 万吨排中游"悖论);与历史同周并列时标注「并列」
        if wk_cur > 0:
            rank = 1 + sum(1 for _, _, wkh in base if wkh > wk_cur)
            tie = any(wkh == wk_cur for _, _, wkh in base)
            rank_txt = f"{'并列' if tie else ''}第 {rank}/{len(base) + 1}"
        else:
            rank_txt = None
        hist_txt = " | ".join(
            f"{m - 1}/{str(m)[2:]}:{s / 1e4:+,.0f}" for m, s, _ in base)
        act = sorted(s for _, s, _ in base if s > 0)
        vs_med = (f",≈常态季同窗中位 {s_cur / act[len(act) // 2]:.2f}×"
                  if len(act) >= 3 else "")
        if s_cur <= 0:
            # 零签约/净洗船:分位与当周排名在 0 值处无意义(大量并列 0),
            # 只给判词+历年同窗,防"0 万吨排第 1"式误导
            tip = (f"近4周对华净签约 {s_cur / 1e4:+,.1f} 万吨"
                   f"({word};洗船/停买判定看雷达与微柱)。\n"
                   f"历年同窗(万吨):{hist_txt}")
        else:
            if rank_txt:
                wk_txt = f"当周 {wk_cur / 1e4:+,.1f} 万吨为历季同周{rank_txt}"
            else:
                wk_txt = (f"当周 {wk_cur / 1e4:+,.1f} 万吨"
                          f"({'净洗船' if wk_cur < 0 else '零签约'},不计排名)")
            tip = (f"近4周对华净签约 {s_cur / 1e4:+,.1f} 万吨,在各历史季同窗"
                   f"(day-of-season 锚定,零活动周计 0)分布中的分位 {pct:.0f}%"
                   f"(≥70 偏高/30-70 正常/≤30 偏低;中秩,并列计半)"
                   f"{vs_med};{wk_txt}。\n历年同窗(万吨):"
                   f"{hist_txt}")
        return dict(sum=s_cur, pct=pct, word=word, top=top,
                    rank=rank_txt, nseason=len(base) + 1, tip=tip)

    esr_figs, esr_data = [], {}

    def _unk_net(cc, w):
        r = c.execute("SELECT net_sales FROM esr_weekly WHERE commodity_code=?"
                      " AND country_code=9990 AND week_end=?", (cc, w)).fetchone()
        return r[0] if r else None
    for cc, (cn, fg_name) in _ESR_COM.items():
        commit_cell = _esr_commit_cell(cc, _PSD_GRAIN.get(fg_name))
        hist = c.execute(
            "SELECT week_end, net_sales, outstanding, nextmy_outstanding "
            "FROM esr_weekly WHERE commodity_code=? AND country_code=5700 "
            "ORDER BY week_end", (cc,)).fetchall()
        if not hist:
            # 本作物年零签约≠无数据:历史有流而当前为零,显式给零行
            ever = c.execute(
                "SELECT 1 FROM esr_weekly WHERE commodity_code=? AND "
                "country_code=5700 AND market_year >= ? LIMIT 1",
                (cc, _date.today().year - 1)).fetchone()
            if ever:
                w = c.execute("SELECT MAX(week_end) FROM esr_weekly").fetchone()[0]
                esr_data[fg_name] = dict(
                    cn=cn, w=w, ns=0, net4=0, out=0, unk=(0, 0), nmo=0,
                    cover="—", commit=commit_cell,
                    season=_esr_season_cell(cc), zero=True,
                    win4=None)
            continue
        w, ns, out, nmo = hist[-1]
        unk = c.execute(
            "SELECT outstanding, nextmy_outstanding FROM esr_weekly "
            "WHERE commodity_code=? AND country_code=9990 AND week_end=?",
            (cc, w)).fetchone() or (0, 0)
        # 前方覆盖 = 对华在手签约 ÷ 近4周对华检验速度(检验停则无分母)
        fg_rows = fgis_by_grain.get(fg_name) or []
        m4 = (sum(t for _, t in fg_rows[-4:]) / 4) if len(fg_rows) >= 4 else None
        cover = (f"{out / m4:.0f} 周" if m4 and out else
                 "检验停" if out else "—")
        net4 = sum(v or 0 for _, v, _, _ in hist[-4:])
        esr_data[fg_name] = dict(
            cn=cn, w=w, ns=ns or 0, net4=net4, out=out or 0, unk=unk,
            nmo=(nmo or 0) + (unk[1] or 0), cover=cover,
            commit=commit_cell, season=_esr_season_cell(cc), zero=False,
            ns8=[(d, v or 0) for d, v, _, _ in hist[-8:]],
            unk_net=_unk_net(cc, w), win4=_esr_win4_cell(cc))
        if len(hist) > 30:
            _otag = ("【枯竭·停买】" if not out else
                     f"【在手 {indicators.fmt(out)} 吨】")
            esr_figs.append((fg_name, _fig(
                [(d, o) for d, _, o, _ in hist],
                f"ESR 未装船在手 · {cn}{_otag}",
                f"esr_out_{fg_name.lower()}.svg",
                "已签约未装船的在手订单——采购意愿的领先库存;"
                f"最新 {w} = {indicators.fmt(out)} 吨(未知目的地另有 "
                f"{indicators.fmt(unk[0])})",
                zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)))
            _ntag = ("【🚱 洗船周】" if (ns or 0) < 0 else
                     "【⚡ 尖峰周】" if net4 > 0 and (ns or 0) >= net4 else "")
            esr_figs.append((fg_name, _fig(
                [(d, n) for d, n, _, _ in hist],
                f"ESR 当周净签约 · {cn}(负值=洗船){_ntag}",
                f"esr_ns_{fg_name.lower()}.svg",
                "签约−取消的净额:正=新采购节奏,负=洗船/撤单;"
                f"最新 {w} = {indicators.fmt(ns)} 吨",
                zoom_cutoff=zoom6, zoom_label="6月", ma_window=4)))
    # ============ §五 三层展示(2026-11-05 外部 AI 重设计采纳,用户裁决
    # "让其他 AI 看看怎么编排"):L0 一句话判定横幅+日度大单速报条(1 秒)
    # → L1 三品种双腿矩阵:日度突发/周净签约(正负微柱=洗船一眼可见)/
    # 在手+同季/检验装船(微折线)/传导诊断(2-3 秒)→ L2 按分析意图重组的
    # 抽屉:12 周全链对齐/口径字典+历史基准/序列图(按需)。判定阈值全部
    # 沿用已验证规则(425 周回测,docs 附录 E),仅换视觉编码不换算法。===
    _fg_by_g = {f[0]: f for f in fgis_figs}

    def _row_key(kv):
        f = _fg_by_g.get(kv[0])
        return f[2].get("pct") if f and f[2].get("pct") is not None else 50

    _WT = 1e4  # 吨→万吨

    # 日度大单数据(esr_daily,2026-11-05 本体接入:单日 ≥10 万吨须 24h
    # 申报次日公告;取消/洗船不走此通道,看周净签约负值)
    _ed_max = c.execute("SELECT MAX(published) FROM esr_daily").fetchone()[0]
    _ed_rows = c.execute(
        "SELECT published, commodity, tons, dest, market_year FROM esr_daily "
        "WHERE published >= date(?, '-21 day') ORDER BY published DESC, "
        "tons DESC", (_ed_max or "1970-01-01",)).fetchall()

    # ---- L0:横幅(一句话判定 + 近7天日度大单胶囊条)----
    _ed7 = c.execute(
        "SELECT published, commodity, tons, dest FROM esr_daily WHERE "
        "published >= date(?, '-6 day') AND (dest LIKE 'China%' OR "
        "dest LIKE 'unknown%') ORDER BY tons DESC",
        (_ed_max or "1970-01-01",)).fetchall() if _ed_rows else []
    _cn7 = [r for r in _ed7 if "china" in (r[3] or "").lower()]

    def _ed_burst(com=None):
        """日度大单聚类突发(2026-11-06 用户裁决新增):对华公告是稀疏
        事件(年仅 20-47 条)且库内仅 3 个完整历史年,做分位是过度宣称;
        基线=各历史年在公告日 ±10 天同季窗内、任意滚动 7 天的对华公告
        条数最大值(同季最佳周比均值稳健),⚡聚类突发=当前 7 天条数
        超基线最大且 ≥3 条。校准:2023-11/12 曾达 6 条/7天(历史顶),
        正常节奏 1-2 条;洗船/取消不走公告通道,聚类异常只指放量方向。"""
        if not _ed_max:
            return None
        anchor = _date.fromisoformat(_ed_max)

        def _q(w_lo, w_hi, y=None):
            sql = ("SELECT published, tons FROM esr_daily WHERE "
                   "dest LIKE 'China%' AND published BETWEEN ? AND ?")
            args = [w_lo, w_hi]
            if com:
                sql += " AND commodity=?"
                args.append(com)
            if y:
                sql += " AND substr(published,1,4)=?"
                args.append(str(y))
            return c.execute(sql, args).fetchall()

        cur = _q((anchor - _td(days=6)).isoformat(), _ed_max)
        cur_n, cur_t = len(cur), sum(t or 0 for _, t in cur)
        base_max, base_txt = 0, []
        for (y,) in c.execute(
                "SELECT DISTINCT substr(published,1,4) FROM esr_daily WHERE "
                "dest LIKE 'China%' ORDER BY 1").fetchall():
            if int(y) == anchor.year:
                continue
            try:
                mid = _date(int(y), anchor.month, anchor.day)
            except ValueError:  # 02-29 公告日:退化到 03-01 同季窗
                mid = _date(int(y), 3, 1)
            ev = _q((mid - _td(days=10)).isoformat(),
                    (mid + _td(days=10)).isoformat(), y)
            mx = 0
            for i, (p, _) in enumerate(ev):
                d0 = _date.fromisoformat(p)
                mx = max(mx, sum(1 for p2, _ in ev[i:]
                                 if 0 <= (_date.fromisoformat(p2) - d0).days
                                 <= 6))
            base_max = max(base_max, mx)
            base_txt.append(f"{y}年最佳7天 {mx} 条")
        return dict(n=cur_n, tons=cur_t, base_max=base_max,
                    base="、".join(base_txt),
                    burst=cur_n > base_max and cur_n >= 3)

    _burst_all = _ed_burst()
    _ED_CN6 = {"soybeans": "大豆", "corn": "玉米", "wheat": "小麦",
               "sorghum": "高粱", "soybean oil": "豆油",
               "soybean meal": "豆粕", "rice": "稻米"}
    _CN2ED = {v: k for k, v in _ED_CN6.items()}
    _parts, _alert, _surge = [], False, False
    for g, e in sorted(esr_data.items(), key=_row_key):
        d = radar_diag.get(e["cn"], {})
        lite = radar_light.get(e["cn"], "").split("<")[0]
        if "停买持续" in lite:
            since = (re.search(r"自 ([\d-]+)",
                               radar_light.get(e["cn"], "")) or [None, "?"])[1]
            _parts.append(f"{e['cn']}结构性停买(自 {since})")
        elif "摩擦" in lite:
            _parts.append(f"🔴 {e['cn']}摩擦信号")
            _alert = True
        elif (e["ns"] or 0) < 0:
            _parts.append(f"{e['cn']}洗船 {e['ns'] / _WT:+.1f} 万吨")
        elif "正常" in lite and d.get("net4"):
            _parts.append(f"{e['cn']}采购正常(近4周 {d['net4'] / _WT:+,.0f} 万吨)")
    if _cn7 and max(r[2] for r in _cn7) >= 500000:
        _surge = True
    if _burst_all and _burst_all["burst"]:
        _surge = True
    _pills = []
    for pub, com, tons, dest in _ed7[:6]:
        mega = tons >= 500000
        flag = "🇨🇳" if "china" in (dest or "").lower() else "❓"
        tip = (f"公告日 {pub}\n品种 {com}\n目的地 {dest}\n营销年见明细\n"
               + ("触发突发阈值(单条≥50万吨)" if mega else ""))
        _pills.append(
            f'<span class="s6-pill s6-pill--{"mega" if mega else "norm"}" '
            f'title="{tip}">{"🔥 " if mega else ""}{pub[5:]} '
            f'{_ED_CN6.get(com, com)} {flag}{tons / _WT:+.1f}万吨</span>')
    _banner_cls = ("s6-banner--alert" if _alert else
                   "s6-banner--surge" if _surge or (not _parts) else "")
    _cn7_txt = (f"对华 {len(_cn7)} 条共 "
                f"{sum(r[2] for r in _cn7) / _WT:,.1f} 万吨"
                if _cn7 else "无对华/未知大单")
    if _burst_all and _burst_all["burst"]:
        _cn7_txt += (f" ⚡聚类突发(7天 {_burst_all['n']} 条 > "
                     f"近3年同季基线 {_burst_all['base_max']} 条)")
    html.append(
        f'<div class="s6-banner {_banner_cls}">'
        f'<div class="s6-verdict"><span>⚡ 3秒结论:</span>'
        f'<span title="按已验证判定规则自动拼装(425 周回测,阈值见下方'
        f'口径抽屉)">{";".join(_parts) or "全部正常"}</span></div>'
        f'<div class="s6-flash">'
        f'<span class="note" title="USDA 24h 强制申报通道(单笔≥10万吨),'
        f'比周报最多快 6 天;洗船/解约不走此通道——看周净签约负值">'
        f'📡 近7日大单({_cn7_txt}):</span>' + "".join(_pills) + "</div></div>")

    # ---- L1:三品种双腿矩阵 ----
    _mtx = ["<table><tr><th>品种 / 判定</th>"
            "<th title='FAS 日度公告(近7天,单日≥10万吨次日公告);❓未知目的"
            "地常为中国隐蔽买盘;小字=对华7天条数 vs 近3年同季(±10天窗)任意"
            "7天最大条数,超基线且≥3条=⚡聚类突发'>日度突发(近7天)</th>"
            "<th title='ESR 周度净签约(net_sales);负值=洗船/解约(唯一法律"
            "强制直接信号);微柱绿柱向下=洗船、红柱向上=采购、灰点=零签约;"
            "小字=近4周净的历史同季同窗分位(day-of-season 锚定)——回答"
            "“最近几周签约是否正常”'>周净签约(近8周微柱)</th>"
            "<th title='未装船在手合同(outstanding);小字=本季累计签约的"
            "历史同季分位(进度条);悬停见年度进度(检验/承诺口径)'"
            ">在手未装 / 同季分位</th>"
            "<th title='FGIS 物理装船(检验腿);分位≤15%或停流=异常;"
            "悬停见同比与美国产量'>物理装船(检验腿)</th>"
            "<th title='签约领先装船4-8周,双腿交叉识别买而不运/存量耗尽'"
            ">传导诊断</th></tr>"]
    for g, e in sorted(esr_data.items(), key=_row_key):
        cn = e["cn"]
        d = radar_diag.get(cn, {})
        f = _fg_by_g.get(g)
        lite = radar_light.get(cn, "—").split("<")[0]
        note = (re.sub(r"<[^>]+>", " ", radar_light.get(cn, ""))
                .replace(lite, "", 1).strip(" ·"))
        _pillc = ("cancel" if "摩擦" in lite else
                  "struct" if "停买" in lite else
                  "warn" if "单腿" in lite or (e["ns"] or 0) < 0 else "ok")
        # col2 日度
        _d_cn = sum(r[2] for r in _cn7 if _ED_CN6.get(r[1]) == cn)
        _d_unk = sum(r[2] for r in _ed7
                     if "unknown" in (r[3] or "").lower()
                     and _ED_CN6.get(r[1]) == cn)
        _b = _ed_burst(_CN2ED.get(cn))
        _bnote = ""
        if _b and not (_b["n"] == 0 and _b["base_max"] == 0):
            # 双零(本季与历季同季均无对华大单)=通道无信息量,不显示
            _bflag = ("⚡聚类突发" if _b["burst"] else "")
            _bnote = (f"<br><span class='note' title='聚类基线=近3年同季"
                      f"(公告日±10天窗)内任意滚动7天的对华公告最大条数"
                      f"({_b['base']});⚡=当前7天 {_b['n']} 条超基线 "
                      f"{_b['base_max']} 且≥3条;洗船/取消不走此通道'>"
                      f"对华7天 {_b['n']} 条 ｜ 同季基线 "
                      f"{_b['base_max']} 条{_bflag}</span>")
        # col4 同季分位
        _se = re.search(r">(\d+)%·", e["season"] or "")
        _ps = int(_se.group(1)) if _se else None
        # col5 检验
        if f:
            st, share, yoy, prod_cell, pace = (f[2], f[5], f[3], f[7],
                                               f[6])
            fp = st.get("pct")
            last_fg = st.get("latest_value") or 0
            fg8 = [t for _, t in (fgis_by_grain.get(g) or [])[-8:]]
        else:
            fp, last_fg, fg8, share, yoy, prod_cell, pace = \
                None, 0, [], None, None, "—", "—"
        _tip5 = (f"FGIS 检验:当周 {last_fg:,.0f} 吨,4周分位 "
                 f"{fp:.0f}%\n中国占比 {share:.0f}%(全期基线见节首)"
                 if fp is not None else "FGIS 无对华流")
        if yoy is not None:
            _tip5 += f"\n同比(4周vs去年同窗) {yoy:+.0f}%"
        _clean = lambda x: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", x or "")).strip()  # noqa: E731
        _tip4 = (f"在手 {e['out']:,.0f} 吨(未知另有 {e['unk'][0]:,.0f});"
                 f"\n够装 {e['cover']}\n年度进度:检验口径 {_clean(pace)} / "
                 f"承诺口径 {_clean(e['commit'])} "
                 "(各÷USDA 全年出口预估,Δpp=较 5 年同周)")
        _fric, _fbad = d.get("fric"), d.get("fbad")
        if _fric and _fbad:
            _chain = ('<span class="s6-pill s6-pill--cancel">双腿停流</span>')
        elif _fric:
            _chain = ('<span class="s6-pill s6-pill--warn">签约断流</span>')
        elif _fbad:
            _chain = ('<span class="s6-pill s6-pill--warn">存量消耗</span>')
        else:
            _chain = ('<span class="s6-pill s6-pill--ok">双腿顺畅</span>')
        ns8 = [v / _WT for _, v in e["ns8"]]
        ns_cls = ("s6-neg" if (e["ns"] or 0) < 0 else
                  "s6-pos" if (e["ns"] or 0) > 0 else "s6-zero")
        _w4 = e.get("win4")
        if _w4 and _w4["sum"] > 0:
            _w4note = (f"<span class='note' title=\"{_w4['tip']}\">"
                       f"近4周净 {_w4['sum'] / _WT:+,.1f} 万吨 · "
                       f"同窗 {_w4['pct']:.0f}%·{_w4['word']}"
                       + ("⚡同窗最高" if _w4["top"] else "")
                       + "</span>")
        elif _w4:
            _w4note = (f"<span class='note' title=\"{_w4['tip']}\">"
                       f"近4周净 {_w4['sum'] / _WT:+,.1f} 万吨·"
                       f"{_w4['word']}</span>")
        else:
            _w4note = f"<span class='note'>近4周净 {e['net4'] / _WT:+,.1f} 万吨</span>"
        _mtx.append(
            f"<tr><td><b>{cn}</b><br>"
            f'<span class="s6-pill s6-pill--{_pillc}" title="{radar_tip.get(cn, "")}">'
            f"{lite}</span></td>"
            f'<td><span title="近7天日度公告:对华 {_d_cn / _WT:,.1f} 万吨'
            f'、未知 {_d_unk / _WT:,.1f} 万吨(≥10万吨/条)">'
            f'<b class="{"s6-pos" if _d_cn else "s6-zero"}">'
            f"{(_d_cn + _d_unk) / _WT:+,.1f} 万吨</b></span><br>"
            f"<span class='note'>🇨🇳 {_d_cn / _WT:,.1f} ｜ ❓ "
            f"{_d_unk / _WT:,.1f}</span>{_bnote}</td>"
            f'<td><div class="s6-flex" title="最新周 {e["w"]} 对华净 '
            f'{e["ns"]:,.0f} 吨;未知净 {e["unk_net"] or 0:,.0f} 吨">'
            f'<b class="{ns_cls}">{e["ns"] / _WT:+,.1f}</b>'
            + _s6_spark(ns8) + "</div>" + _w4note + "</td>"
            f'<td class="s6-flex" style="display:block" title="{_tip4}">'
            f"{e['out'] / _WT:,.1f} 万吨"
            + (f"<br><span class='note'>同季 {_ps}%"
               f'<span class="s6-pbar"><i class="'
               f'{"low" if _ps <= 30 else "high" if _ps >= 70 else ""}"'
               f' style="width:{_ps}%;"></i></span></span>' if _ps is not None
               else "<br><span class='note'>—</span>")
            + "</td>"
            f'<td><div class="s6-flex" title="{_tip5}">'
            f"<div><b>{last_fg / _WT:,.1f}</b> 万吨/周<br>"
            f"<span class='note'>4周分位 {fp:.0f}% ｜ 占美 "
            f"{f'{share:.0f}%' if share is not None else '—'}</span></div>"
            + _s6_line(fg8) + "</div></td>"
            f"<td>{_chain}</td></tr>")
    _mtx.append("</table>")
    html.append("".join(_mtx))

    # ---- L2 抽屉 1:近 12 周全链对齐(日度大单×周签约×装船,跨源印证)----
    _wk_rows = []
    for g, e in sorted(esr_data.items(), key=_row_key):
        cc = dict((v, k) for k, v, in _ESR_COM.items()).get(e["cn"]) or \
            {"大豆": 801, "玉米": 401, "高粱": 701}[e["cn"]]
        wk = c.execute(
            "SELECT week_end, net_sales, outstanding, nextmy_outstanding "
            "FROM esr_weekly WHERE commodity_code=? AND country_code=5700 "
            "ORDER BY week_end DESC LIMIT 12", (cc,)).fetchall()
        wk_u = {d: v for d, v in c.execute(
            "SELECT week_end, net_sales FROM esr_weekly WHERE "
            "commodity_code=? AND country_code=9990", (cc,))}
        fg_d = dict(fgis_by_grain.get(g) or [])
        for w_end, ns, out, nmo in sorted(wk, reverse=True):
            wk_lo = (_date.fromisoformat(w_end) - _td(days=6)).isoformat()
            # esr_daily.commodity 存 FAS 原文小写(soybeans),≠FGIS 大写
            # 品种名 g;SQLite = 大小写敏感,传错则恒空和(2026-11-06 判例:
            # 本列自上线起全 +0.0 的根因)
            dd = c.execute(
                "SELECT SUM(CASE WHEN dest LIKE 'China%' THEN tons ELSE 0 END),"
                " SUM(CASE WHEN dest LIKE 'unknown%' THEN tons ELSE 0 END) "
                "FROM esr_daily WHERE published BETWEEN ? AND ? AND "
                "commodity=?", (wk_lo, w_end, _CN2ED.get(e["cn"], g))).fetchone()
            dcn, dunk = (dd[0] or 0) / _WT, (dd[1] or 0) / _WT
            _wk_rows.append(
                f"<tr><td class='note'>{w_end}</td><td><b>{e['cn']}</b></td>"
                f"<td class='{'s6-pos' if dcn else ''}'>"
                f"{dcn + dunk:+,.1f}</td>"
                f"<td class='{'s6-neg' if (ns or 0) < 0 else 's6-pos' if ns else 's6-zero'}'>"
                f"{(ns or 0) / _WT:+,.1f}</td>"
                f"<td class='note'>{(wk_u.get(w_end) or 0) / _WT:+,.1f}</td>"
                f"<td>{(out or 0) / _WT:,.1f}</td>"
                f"<td class='note'>{(nmo or 0) / _WT:,.1f}</td>"
                f"<td>{(fg_d.get(w_end) or 0) / _WT:,.1f}</td></tr>")
    if _wk_rows:
        html.append(
            "<details><summary>📅 近 12 周全链对齐明细(日度大单×周净签约×"
            "在手×FGIS 装船,按周并排跨源印证)</summary>"
            "<table><tr><th>周结束</th><th>品种</th>"
            "<th>日度大单(万吨,对华+未知)</th><th>对华周净签约</th>"
            "<th>未知周净</th><th>在手未装</th><th>新季预售</th>"
            "<th>FGIS 装船</th></tr>" + "".join(_wk_rows) + "</table>"
            + "</details>")

    # ---- L2 抽屉 2:口径字典 + 历史摩擦基准 ----
    html.append(
        # 口径字典 2026-11-10 用户裁决精简:只讲表中指标怎么算(读法/历史
        # 摩擦基准/425 周回测等判读知识真源=docs 模块五,历史验证留档附录 E)
        "<details><summary>🧭 指标计算口径</summary>"
        "<ul>"
        "<li><b>状态胶囊</b>:签约腿异常=近 4 个发布周对华无正净签约;"
        "检验腿异常=FGIS 对华 4 周分位 ≤15% 或停流(>10 周无检验)——"
        "双腿 🔴 摩擦 / 单腿 🟡 / 无 🟢 / 红段 ≥12 周 🟠 停买持续。</li>"
        "<li><b>日度突发</b>:近 7 天对华+未知目的地公告,单条 ≥50 万吨"
        "标 🔥;⚡聚类突发=7 天条数 > 各历史年同季(公告日 ±10 天窗)任意"
        "7 天最大条数,且 ≥3 条。</li>"
        "<li><b>周净签约同窗分位</b>:近 4 周对华净签约(day-of-season "
        "锚定 28 天窗,零活动周计 0)在历史各季同窗分布中的分位(中秩,"
        "并列计半)——≥70% 偏高 / 30-70 正常 / ≤30% 偏低 / ⚡=严格破"
        "同窗纪录;4 周合计 <25 万吨=零星采购,不触发偏高。</li>"
        "<li><b>在手同季分位</b>:本季累计净签约在历史各季同进度累计的"
        "分布中的分位。</li>"
        "<li><b>年度进度</b>(在手格悬停):(累计检验 或 累计装船+在手,"
        "对华+未知两腿)÷ USDA 全年出口预估,较近 5 营销年同周 Δpp。</li>"
        "</ul></details>")

    # ---- L2 抽屉 3:序列图(既有,异常在前+状态标注)----
    _fig_order = []
    for g, *_ in sorted(
            (f for f in fgis_figs if f[0] in esr_data),
            key=lambda x: (x[2].get("pct") if x[2].get("pct") is not None
                           else 50)):
        _fig_order.append(g)
    _all_figs = []
    for g in _fig_order:
        _all_figs.append(next(fig for fg, *_, fig in
                              (f for f in fgis_figs if f[0] == g)))
        for fg_name, fig in (f for f in esr_figs if f[0] == g):
            _all_figs.append(fig)
    for fg, *rest, fig in (f for f in fgis_figs if f[0] not in esr_data):
        _all_figs.append(fig)
    if _all_figs:
        _tagline = " · ".join(
            f"{esr_data[g]['cn']} "
            f"{(radar_light.get(esr_data[g]['cn']) or '—').split('<')[0]}"
            for g in _fig_order if g in esr_data)
        html.append(
            f"<details><summary>📊 {len(_all_figs)} 张对华采购序列图"
            "(异常在前,标题带状态;检验/在手/净签约 × 全史+近 6 月放大,"
            f"4 周均线)——{_tagline}</summary>"
            + "".join(_all_figs) + "</details>")

    # —— 巴西 SECEX 腿已撤(2026-11-05 用户裁决):月度滞后 1-3 周,仅能
    #    事后验证替代——对华解约(ESR)即可先行推出转购南美(除美国外仅
    #    巴西能承接中国的大豆量),价格含义由 §九 雷亚尔先行定价。采集器
    #    停采已清库(2026-11-06,快照 db-20261106b.gz);复活四处=git 恢复
    #    模块+main.py 接线+config 键+db SCHEMA(附录 B 判例)。

    # ============ 六、全球粮食供需与库存时钟(USDA 单一口径;置尾=正式排列) ============
    # 归预测层(2026-10-26 裁决);⑩(2026-10-27)USDA 单一公认基准,
    # FAO/IGC/CSDB 对照退役(AMIS/CSDB 停采,停采数据 2026-11-06 已清库)。
    # ⑪(2026-10-27)本节定位=消耗与库存时钟的基座:展示国内消费与库存月数
    # (=期末库存÷月均国内消费,物理覆盖算术,**不是市场预测**——与设计原则 6
    # nowcast 否决不冲突:不做价格/供需外推,只陈述"按当前消耗速度库存还剩
    # 几个月");印度与主要粮仓单独成视图;后续将加告警时点估算(规划见 TODO
    # 步骤 D)。窗口 2010/11 起 17 个营销年:危机参照=玉米 2010/11(库销比
    # 13.2%,窗口最薄)、小麦 2012/13(26.3%);富足参照=2014-2020 收储期
    # (仅玉米/小麦/大豆成立——稻米峰值 2025/26、大麦高点 2010/11);
    # 再长则读不动(API 可回溯 1960/61,改 config 即扩)。
    # PSD 数据源闸门(2026-11-18 双视图重构):None=psd_annual 现值;
    # 置快照日=psd_vintage 定稿视图——§六 主矩阵锚 WASDE 定稿、滚动修订节
    # 用现值,同一套计算体跑两遍(_psd_view),进出函数时保存/恢复。
    _psd_snap = [None]

    def _psd_series(commodity, attr, country="World"):
        if _psd_snap[0]:
            return c.execute(
                "SELECT marketing_year, value FROM psd_vintage WHERE "
                "commodity=? AND attribute=? AND country=? AND snapshot_date=? "
                "ORDER BY marketing_year",
                (commodity, attr, country, _psd_snap[0])).fetchall()
        return c.execute(
            "SELECT marketing_year, value FROM psd_annual WHERE commodity=? "
            "AND attribute=? AND country=? ORDER BY marketing_year",
            (commodity, attr, country)).fetchall()

    def _cons_series(commodity, country="World"):
        """国内消费序列(2026-11-19 起官方直取 PSD domestic_consumption;
        旧快照/食糖无官方值回退自算:总供给-出口-期末库存,与库销比分母
        同口径,恒等等价)。"""
        off = dict(_psd_series(commodity, "domestic_consumption", country))
        if off:
            return sorted((my, v) for my, v in off.items() if v > 0)
        d = {a: dict(_psd_series(commodity, a, country))
             for a in ("total_supply", "exports", "ending_stocks")}
        return [(my, d["total_supply"][my] - d["exports"][my]
                 - d["ending_stocks"][my])
                for my in sorted(set(d["total_supply"]) & set(d["exports"])
                                 & set(d["ending_stocks"]))
                if d["total_supply"][my] - d["exports"][my]
                - d["ending_stocks"][my] > 0]

    def _grp_months(commodity, countries, my_):
        """国家组可撑月数:Σ期末库存 ÷ 月均Σ总消失。2026-11-05 外部评审
        修正:出口大国(乌/阿/澳)国内消费极小,只除消费会严重高估缓冲、
        掩盖断供风险——分母改 Stocks-to-Disappearance(恒等式:
        总供给−期末库存=国内消费+出口)。"""
        s_sum = d_sum = 0.0
        for ct in countries:
            st = dict(_psd_series(commodity, "ending_stocks", ct)).get(my_)
            ts = dict(_psd_series(commodity, "total_supply", ct)).get(my_)
            if st is None or ts is None or ts - st <= 0:
                return None
            s_sum += st
            d_sum += ts - st
        return 12.0 * s_sum / d_sum if d_sum else None

    # 全球(除中国)与主出口国缓冲(2026-11-03 外部审计建议):中国静态国储
    # 约占全球玉米六成/稻米一半,且只进不出、不参与国际缓冲——世界总库存
    # 常年因此显得"安全",剔除后才是贸易商可得的缓冲。纯 psd_annual 计算,
    # 零新数据源。主出口国=美巴阿俄乌澳欧(稻米另计印度)。
    _EXPT_BASE = ["United States", "Brazil", "Argentina", "Russia",
                  "Ukraine", "Australia", "European Union"]

    # 2026-11-05 四轮评审采纳:两列点灯阈值改「自身历史分位」——玉米/大豆
    # 南北美半年一熟接力上市,贸易商 Just-in-Time 采购,主出口国结转天然
    # 薄(固定 <3 月红灯会常年误亮);小麦单半球集中收获天然厚、几乎不亮。
    # 改按"对自身历史的意外程度"点灯(与全台同月分位同一哲学:惊喜才有
    # 信息):分位≤15% 红 / ≤35% 橙,历史=2010/11 起全窗。
    def _bloc_series(commodity, kind):
        """主出口国('exp')/全球除中国('excn')可撑月数的全窗历史序列。"""
        ts_d = dict(_psd_series(commodity, "total_supply"))
        st_d = dict(_psd_series(commodity, "ending_stocks"))
        ts_cn = dict(_psd_series(commodity, "total_supply", "China"))
        st_cn = dict(_psd_series(commodity, "ending_stocks", "China"))
        out = []
        for my_ in sorted(set(st_d) & set(ts_d)):
            v = None
            try:
                if kind == "excn":
                    den = ((ts_d[my_] - ts_cn.get(my_, 0))
                           - (st_d[my_] - st_cn.get(my_, 0)))
                    if den > 0:
                        v = 12.0 * (st_d[my_] - st_cn.get(my_, 0)) / den
                else:
                    v = _grp_months(commodity,
                                    _EXPT_BASE + (["India"]
                                                  if commodity == "rice"
                                                  else []), my_)
            except (TypeError, KeyError):
                v = None
            if v:
                out.append(v)
        return out

    # —— WASDE 修订轨迹(⑭/㉒):快照自启用月起累积;幅度表=发布日锚定窗口
    # (拐点/时机信号,判例:2026-10 美玉米结转曾被单月上修 18%)。2026-11-06
    # 重构:配对由"末两份快照 + 快照日 ≥12 归属月推断"改为 _wasde_window
    # 发布日历锚定(时差错位/重采伪差异两判例见其 docstring)——
    snap_dates = [r[0] for r in c.execute(
        "SELECT DISTINCT snapshot_date FROM psd_vintage "
        "ORDER BY snapshot_date")]
    win = _wasde_window(cfg, snap_dates) if snap_dates else None

    # 发布同步快照(2026-11-18 用户反馈闭环:「10月→11月 WASDE 改了什么」
    # 的表不得混入发布后的 PSD 间期批次——判例:2026-11-18 食糖间期批次
    # 229 行一度混进考古表食糖行。定义=发布可见日后首份"数值异于发布前
    # 基线"的快照,搜索限定下一发布可见日前(防间期批次晚于发布被误归因);
    # 考古表右端与前瞻表定稿锚共用本锚,两表链式衔接零重叠:
    # base→sync=已发布修订,sync→last=待决差值。部分同步缺陷(某品种迟到,
    # 判例:2026-11 美国食糖迟到 8 天)会错位到前瞻表、下月窗口自愈——
    # 口径真源=docs 模块六读法段。)
    sync = None
    if win and win["base"] and win["r"]:
        _a_cur = _wasde_rel_avail(win["r"])
        _a_next = (_wasde_rel_avail(win["pending"])
                   if win["pending"] else None)
        for s in snap_dates:
            if s < _a_cur:
                continue
            if _a_next and s >= _a_next:
                break
            if c.execute(
                    "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity "
                    "AND b.attribute=a.attribute AND b.country=a.country "
                    "AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.value <> b.value",
                    (win["base"], s)).fetchone()[0]:
                sync = s
                break

    def _psd_view(snap):
        """§六 L0+L1 计算体(2026-11-18 双视图重构):snap=None=
        psd_annual 现值,快照日=psd_vintage 定稿视图——同一套计算跑两遍
        (主矩阵锚 WASDE 定稿/滚动修订节用现值),进出保存/恢复数据闸门。
        返回 (items, my, first, 矩阵html, 雷达胶囊html, 胶囊池list)。"""
        _old = _psd_snap[0]
        _psd_snap[0] = snap
        try:
            psd_items = []
            for e in cfg.get("psd", []):
                wser, _ = _psd_stu_series(c, e["id"], snap)
                if not wser:
                    continue
                vals = [v for _, v in wser]
                my, cur_v = wser[-1]
                # 全属性对齐到库销比序列的营销年(三属性交集),防属性年份有缺口时
                # 静默跨年拼数(交叉审计 BUG-3);真 0 与缺失严格区分(is not None)
                my_prev = wser[-2][0] if len(wser) > 1 else None
                prod_d = dict(_psd_series(e["id"], "production"))
                st_d = dict(_psd_series(e["id"], "ending_stocks"))
                cons_d = dict(_cons_series(e["id"]))
                # 全球(除中国)与主出口国可撑月数(口径见 _EXPT_BASE 注释);
                # 2026-11-05 外部评审修正:两列分母均=总消失——除中国=
                # (世界−中国)总供给−期末库存(域内消费+对华出口流),主出口国
                # 见 _grp_months;世界行本表仍用消费(全球出口是内部流)
                excn_m = None
                ts_d = dict(_psd_series(e["id"], "total_supply"))
                ts_cn = dict(_psd_series(e["id"], "total_supply", "China")).get(my)
                s_cn = dict(_psd_series(e["id"], "ending_stocks", "China")).get(my)
                if (None not in (st_d.get(my), ts_d.get(my), s_cn, ts_cn)
                        and (ts_d.get(my) - ts_cn) - (st_d.get(my) - s_cn) > 0):
                    excn_m = 12.0 * (st_d.get(my) - s_cn) / (
                        (ts_d.get(my) - ts_cn) - (st_d.get(my) - s_cn))
                exp_m = _grp_months(e["id"],
                                    _EXPT_BASE + (["India"] if e["id"] == "rice"
                                                  else []), my)
                _excn_hist = _bloc_series(e["id"], "excn")
                _exp_hist = _bloc_series(e["id"], "exp")
                psd_items.append({
                    "id": e["id"], "name": e["name"], "my": my,
                    "stu": cur_v, "pct": indicators.percentile_of(cur_v, vals),
                    "prev_stu": vals[-2] if len(vals) > 1 else None,
                    "trend": vals[-3:], "wser": wser,
                    "span": _MY_SPAN.get(e["id"], ""),
                    "prod": sorted(prod_d.items()), "stocks": sorted(st_d.items()),
                    "cons": sorted(cons_d.items()),
                    "p_cur": prod_d.get(my), "p_prev": prod_d.get(my_prev),
                    "s_cur": st_d.get(my), "s_prev": st_d.get(my_prev),
                    "cons_cur": cons_d.get(my), "cons_prev": cons_d.get(my_prev),
                    "months": (12.0 * st_d.get(my) / cons_d.get(my)
                               if st_d.get(my) is not None and cons_d.get(my)
                               else None),
                    "excn": excn_m, "exp_m": exp_m,
                    "excn_hist": _excn_hist, "exp_hist": _exp_hist,
                    "excn_pct": (indicators.percentile_of(excn_m, _excn_hist)
                                 if excn_m and len(_excn_hist) >= 6 else None),
                    "exp_pct": (indicators.percentile_of(exp_m, _exp_hist)
                                if exp_m and len(_exp_hist) >= 6 else None)})
            psd_my = max((it["my"] for it in psd_items), default=None)
            psd_first = min((it["wser"][0][0] for it in psd_items), default="—")

            # —— L0 异常横幅 + L1 统一库存时钟矩阵(2026-11-05 Claude 评审方案落地:
            #    世界总表/印度表/粮仓矩阵三表合一:品种为列(=psd config 列序,与§九
            #    持仓同序可互证),行=世界 → 除中国 → 可贸易粮仓分国 →
            #    政策缓冲池;正常格静默不点灯(告别绿海),Δ微柱=左绿变薄(减少,利多)/
            #    右红变厚(增加,宽松;2026-11-06 红涨绿跌统一),世界行嵌全窗火花线。
            #    点灯口径与原三表逐字保留:
            #    世界/合计行=自身分位≤15% 红、≤35% 橙;国家行=分位≤15%/≤35% 且
            #    较上年降 ≥0.3 月(2026-11-05 四轮评审,"意外地薄且在降"才告警)。
            by_id = {it["id"]: it for it in psd_items}
            _cols = [e["id"] for e in cfg.get("psd", []) if e["id"] in by_id]
            _cn_of = {x: by_id[x]["name"] for x in _cols}
            _s7chips = []  # L0 胶囊池 (lit, pct, d, m, label)

            def _mo_series(commodity, country):
                """(品种,国家)可撑月全窗序列 [(营销年, 月数)];世界=÷国内消费
                (全球出口是内部流),其余=÷总消失(Stocks-to-Disappearance,
                2026-11-05 评审口径)。"""
                st_d = dict(_psd_series(commodity, "ending_stocks", country))
                if not st_d:
                    return []
                if country == "World":
                    den_d = dict(_cons_series(commodity, country))
                else:
                    ts_d = dict(_psd_series(commodity, "total_supply", country))
                    den_d = {my: ts_d[my] - v for my, v in st_d.items()
                             if my in ts_d and ts_d[my] - v > 0}
                return [(my, 12.0 * st_d[my] / den_d[my])
                        for my in sorted(set(st_d) & set(den_d)) if den_d[my] > 0]

            def _s7_lit(pct, d, pct_only):
                """点灯:世界/合计行(pct_only)分位即点;国家行须再较上年降≥0.3 月。"""
                if pct is None:
                    return None
                if not pct_only and not (d is not None and d <= -0.3):
                    return None
                if pct <= 15:
                    return "red"
                if pct <= 35:
                    return "org"
                return None

            def _s7_cell(m, d, pct, pct_only, mid="", label=""):
                """统一矩阵格:月数 + 分位角标 + 较上年 Δ 微柱;点亮格入 L0 胶囊池。
                (悬停提示 2026-11-10 用户裁决整批撤销,tip 参数与 title 属性随之拆除;
                格内「待决」胶囊 2026-11-19 试装当日按用户裁决移除——双矩阵分工
                (定稿主表+滚动修订现值表)后单格叠加冗余,git 可考。)
                2026-11-19 评审采纳(仍在役):胶囊池 tier(世界/除中国=0 优先于
                单国=1,防系统性告警被挤出);微柱量程 ±2.0 月(×24)。"""
                if d is not None and abs(d) < 0.05:
                    d = 0.0
                lit = _s7_lit(pct, d, pct_only)
                if label and lit:
                    _tier = 0 if label.startswith(("世界·", "除中国·")) else 1
                    _s7chips.append((lit, _tier, pct, d, m, label))
                if m is None:
                    return "<td class='s7-na'>—</td>"
                cls = f" s7-cell-{lit}" if lit else ""
                ptg = ""
                if pct is not None:
                    pc = f" s7-ptg-{lit}" if lit else ""
                    ptg = f"<span class='s7-ptg{pc}'>分位{pct:.0f}%</span>"
                bar = dtxt = ""
                if d is not None:
                    if d < 0:
                        w = min(-d * 24.0, 48.0)
                        bar = f"<div class='s7-bar-neg' style='width:{w:.0f}%'></div>"
                        tc = "s7-dt-neg"
                    elif d > 0:
                        w = min(d * 24.0, 48.0)
                        bar = f"<div class='s7-bar-pos' style='width:{w:.0f}%'></div>"
                        tc = "s7-dt-pos"
                    else:
                        tc = "s7-dt-0"
                    dtxt = f"<span class='s7-dt {tc}'>{d:+.1f}月</span>"
                return (f"<td class='s7-cell{cls}'>"
                        f"<div class='s7-top'><span class='s7-val'>{m:.1f}"
                        f"<span class='s7-unit'>月</span></span>{ptg}</div>{mid}"
                        f"<div class='s7-bar-row'><div class='s7-track'>"
                        f"<div class='s7-zero'></div>{bar}</div>{dtxt}</div></td>")

            def _s7_spark(pairs, lit, pct):
                """世界行火花线:全窗可撑月迷你曲线(点亮=红/橙;分位≥80=绿=偏厚;
                其余灰),端点圆点=当季位置。"""
                if len(pairs) < 4:
                    return ""
                vs = [v for _, v in pairs]
                lo, hi = min(vs), max(vs)
                span = max(hi - lo, 1e-6)
                pts = " ".join(
                    f"{i * 100.0 / (len(vs) - 1):.1f},"
                    f"{21.0 - (v - lo) / span * 18.0:.1f}"
                    for i, v in enumerate(vs))
                ly = 21.0 - (vs[-1] - lo) / span * 18.0
                col = ("#dc2626" if lit == "red" else "#d97706" if lit == "org"
                       else "#10b981" if (pct is not None and pct >= 80) else "#64748b")
                return (f"<div class='s7-spark'><svg viewBox='0 0 100 24'>"
                        f"<polyline fill='none' stroke='{col}' stroke-width='1.6' "
                        f"points='{pts}'/><circle cx='100' cy='{ly:.1f}' r='2.4' "
                        f"fill='{col}'/></svg></div>")

            def _s7_world_cell(x):
                pairs = _mo_series(x, "World")
                if not pairs:
                    return _s7_cell(None, None, None, True)
                ms = [v for _, v in pairs]
                m = ms[-1]
                d = ms[-1] - ms[-2] if len(ms) > 1 else None
                pct = indicators.percentile_of(m, ms[:-1]) if len(ms) >= 6 else None
                lit = _s7_lit(pct, d, True)
                return _s7_cell(m, d, pct, True,
                                _s7_spark(pairs, lit, pct), f"世界·{_cn_of[x]}")

            def _s7_agg_cell(x, kind):
                it = by_id[x]
                m = it["excn"] if kind == "excn" else it["exp_m"]
                hist = it["excn_hist"] if kind == "excn" else it["exp_hist"]
                pct = it["excn_pct"] if kind == "excn" else it["exp_pct"]
                if m is None or not hist:
                    return _s7_cell(None, None, None, True)
                d = hist[-1] - hist[-2] if len(hist) > 1 else None
                cn = "除中国" if kind == "excn" else "主出口国"
                return _s7_cell(m, d, pct, True, "", f"{cn}·{_cn_of[x]}")

            def _s7_cty_cell(x, country, cn):
                pairs = _mo_series(x, country)
                if not pairs:
                    return _s7_cell(None, None, None, False)
                ms = [v for _, v in pairs]
                m = ms[-1]
                d = ms[-1] - ms[-2] if len(ms) > 1 else None
                pct = indicators.percentile_of(m, ms[:-1]) if len(ms) >= 6 else None
                return _s7_cell(m, d, pct, False, "", f"{cn}·{_cn_of[x]}")

            # 行组=(国家码, 中文名, 徽章)。徽章=产物身份(2026-11-11 用户裁决"我要
            # 产物标签",「南半球MY」类账期标签退役)——各国在六品种盘面的主导产物;
            # 南半球账期知识由图例点名三国承载,季末落点细节真源=docs 模块六
            _GRAN_B = [("United States", "美国", "玉米·大豆"),
                       ("Brazil", "巴西", "大豆·食糖"),
                       ("Argentina", "阿根廷", "大豆·玉米"),
                       ("European Union", "欧盟", "小麦主产"),
                       ("Russia", "俄罗斯", "小麦出口锚"),
                       ("Ukraine", "乌克兰", "小麦·玉米"),
                       ("Australia", "澳大利亚", "小麦出口")]
            _GRAN_C = [("India", "印度", "政策市"),
                       ("China", "中国", "国储池")]

            _mtx = ["<div class='s7-wrap'><table class='s7'>"
                    "<tr><th style='width:158px'>视角 / 粮仓</th>"
                    # 列头=季标签而非日历日期(2026-11-11 用户裁决):原「结转 2027-05」
                    # 是美国口径季末日,被读成"全列同一日的库存快照"——季末日期随
                    # 国家而异(北半球月份在图例行,南半球在行内小字),列头只留季编号
                    + "".join(
                        f"<th>{_cn_of[x]}<br><span class='note'>{psd_my} 季末结转"
                        "</span></th>" for x in _cols)
                    + "</tr>",
                    "<tr><td class='s7-cty s7-cty-world'>🌍 世界"
                    "<span class='s7-badge'>仅消费分母</span></td>"]
            for x in _cols:
                _mtx.append(_s7_world_cell(x))
            _mtx.append("</tr><tr>"
                        "<td class='s7-cty s7-cty-agg'>全球(除中国)"
                        "<span class='s7-badge'>可贸易</span></td>")
            for x in _cols:
                _mtx.append(_s7_agg_cell(x, "excn"))
            # 主出口国合计行已撤(2026-11-06 用户裁决):固定成员清单覆盖率不足
            # (小麦 69.5% 缺加拿大、稻米 46.8% 缺泰越巴,详见附录 E 会话七审计),
            # 而 B 组 7 国明细行俱在,组合信号可逐国读;数据列(exc/exp)保留计算
            # 备复活(悬停消费方已随 2026-11-10 裁决撤销),仅不再输出该行。
            _mtx.append("</tr>"
                        f"<tr class='s7-grp'><td colspan='{1 + len(_cols)}'>▼ 主要可贸易"
                        "粮仓(分母=国内消费+出口)</td></tr>")
            for code, cn, badge in _GRAN_B:
                _mtx.append(f"<tr><td class='s7-cty'>{cn}"
                            + (f"<span class='s7-badge'>{badge}</span>" if badge else "")
                            + "</td>")
                for x in _cols:
                    _mtx.append(_s7_cty_cell(x, code, cn))
                _mtx.append("</tr>")
            _mtx.append(f"<tr class='s7-grp'><td colspan='{1 + len(_cols)}'>▼ 政策市与战略缓冲池"
                        "(库存哲学不同于商业粮仓:受出口管制/收储政策主导,"
                        "高库存≠国际可贸易余量)</td></tr>")
            for code, cn, badge in _GRAN_C:
                _mtx.append(f"<tr><td class='s7-cty s7-cty-pol'>{cn}"
                            + (f"<span class='s7-badge'>{badge}</span>" if badge else "")
                            + "</td>")
                for x in _cols:
                    _mtx.append(_s7_cty_cell(x, code, cn))
                _mtx.append("</tr>")
            # 棕榈油主产国组(2026-11-06 用户裁决接入棕榈油——打仗年份植物油价格
            # 剧震的锚,2022 俄乌后印尼出口禁令判例):印尼/马来合计持全球棕榈库存
            # 六成上下且均为出口政策市,单独成组。2026-11-19 评审修复:ID/MY 配入
            # 共享国别表后全品种有数,旧注释「其余品种列自然 —」失真——热带纯
            # 进口国(小麦/玉米随买随用)周转库存天然极薄,分位极易触 0-6%,
            # 曾霸榜 L0 雷达 4/8 枚;白名单只留主产/政策市品种,余列静音「—」
            # (印尼稻米/食糖保留=政策市信号,2026-11-18 食糖即真告警)。
            _GRAN_D = [("Indonesia", "印尼", "棕榈主产",
                        {"palmoil", "rice", "sugar"}),
                       ("Malaysia", "马来西亚", "棕榈主产", {"palmoil"})]
            _mtx.append(f"<tr class='s7-grp'><td colspan='{1 + len(_cols)}'>▼ 棕榈油"
                        "主产国(出口政策市;热带纯进口列已静音)</td></tr>")
            for code, cn, badge, allow in _GRAN_D:
                _mtx.append(f"<tr><td class='s7-cty'>{cn}"
                            + (f"<span class='s7-badge'>{badge}</span>" if badge else "")
                            + "</td>")
                for x in _cols:
                    if x in allow:
                        _mtx.append(_s7_cty_cell(x, code, cn))
                    else:
                        _mtx.append("<td class='s7-na'>—</td>")
                _mtx.append("</tr>")
            _mtx.append("</table></div>")

            # L0 横幅:红在前;tier0(世界/除中国·系统性)优先于单国,组内按
            # 分位升序,上限 8 枚(2026-11-19 评审采纳分层排序)
            _s7chips.sort(key=lambda t: (t[0] != "red", t[1], t[2],
                                         -abs(t[3] or 0.0)))
            _chip_html = "".join(
                f"<span class='s7-chip s7-chip-{lit}'>"
                f"{'🔴' if lit == 'red' else '🟠'} {label} 可撑{m:.1f}月"
                f"<span class='s7-cmeta'>(历史分位{pct:.0f}%"
                + (f",较上年{d:+.1f}月" if d is not None else "")
                + ")</span></span>"
                for lit, _tier, pct, d, m, label in _s7chips[:8])
            if not _chip_html:
                _chip_html = ("<span class='s7-chip' style='background:#f0fdf4;"
                              "color:#166534;border:1px solid #bbf7d0'>"
                              "✅ 全矩阵无红/橙告警(结构性的薄不点亮)</span>")
            return (psd_items, psd_my, psd_first, "".join(_mtx), _chip_html,
                    list(_s7chips))
        finally:
            _psd_snap[0] = _old

    # 主视图锚=WASDE 定稿快照(2026-11-18 用户裁决:「这部分依据确定的
    # WASDE」);sync 缺席(归档早期/发布未同步)自动回退现值。
    # 先算现值视图(其格指标 dict 作定稿渲染的「待决」叠加源)再算定稿主视图。
    # _pend_n=当季(psd_my)且 |Δ|≥0.1% 的实质待决行数(2026-11-19 评审修复:
    # 旧制全营销年无幅度门槛,历史 ±1 千吨尾差也触发滚动修订节渲染)
    _psd_live = _psd_view(None) if sync else None
    psd_items, psd_my, psd_first, _mtx_html, _chip_html, _chips = (
        _psd_view(sync))
    _pend_n = (c.execute(
        "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
        "ON b.snapshot_date=? AND b.commodity=a.commodity "
        "AND b.attribute=a.attribute AND b.country=b.country "
        "AND b.marketing_year=a.marketing_year "
        "WHERE a.snapshot_date=? AND a.marketing_year=? "
        "AND a.value <> b.value AND ABS(a.value - b.value) >= ABS(b.value) * 0.001",
        (win["last"], sync, psd_my)).fetchone()[0]
        if (sync and win and psd_my) else 0)
    # 雷达「待决新增」胶囊(2026-11-19 评审采纳):现值锚下新触发的红/橙告警
    # (定稿锚没有的)以虚线胶囊尾缀于 L0 横幅——下月 WASDE 的预警,不另立横幅
    _pend_chip_html = ""
    if _psd_live:
        _seen = {t[5] for t in _chips}
        _news = sorted((t for t in _psd_live[5] if t[5] not in _seen),
                       key=lambda t: (t[0] != "red", t[1], t[2],
                                      -abs(t[3] or 0.0)))
        _pend_chip_html = "".join(
            f"<span class='s7-chip s7-chip-pend{'' if lit == 'red' else '-org'}'>"
            f"{'🔴' if lit == 'red' else '🟠'} [待决] {label} 可撑{m:.1f}月"
            f"<span class='s7-cmeta'>(历史分位{pct:.0f}%)</span></span>"
            for lit, _tier, pct, d, m, label in _news[:4])

    # 画图:营销年度映射为起始年月份("2026/27"→"2026-01")复用日期轴;
    # 年度序列无需放大图,均线用 3 年(年度序列惯例);千吨→百万吨
    # 节首文字块 2026-11-10 用户裁决统一两行制(§一~§五 同款):定位句/可撑月数
    # 公式/点灯阈值/危机参照等判读知识真源=docs 模块六读法段;格内图例=矩阵尾注
    html.append("<h2>六、全球粮食供需与库存时钟</h2>"
                "<p class='note'>数据来源:USDA PSD。</p>"
                f"<p class='note'>数据窗口:{psd_first} 至 {psd_my} 营销年"
                "(WASDE 月度修订)。</p>")
    # 横幅右侧修订摘要 2026-11-11 用户裁决删除(与下方修订考古表重复,
    # _b_side 计算与 .s7-side 样式随之退役,git 可考;窗口逻辑保留在 L2)
    html.append(
        "<div class='s7-banner'><div class='s7-chips'>"
        "<b style='font-size:.85em'>⚡ 缓冲异常雷达:</b>" + _chip_html
        + _pend_chip_html + "</div></div>")
    html.append(_mtx_html)
    # 矩阵尾注 2026-11-10 压缩为纯格内图例(节首开场白随两行制撤下,主数/分位
    # 角标/微柱的解码说明合并于此);行序判读与「1-2 月→出口禁令」锚=docs 模块六
    # 图例 2026-11-11 用户裁决精简:北半球季末月份列举撤下(真源=docs 模块六
    # 与 _MY_MONTHS 常量),保留"随国家而异+南半球错半年"规则与格内解码
    html.append(
        "<p class='note'>各列=" + (psd_my or "—") + " 营销年季末结转——季末"
        "日期随国家而异,南半球(巴/阿/澳)错约半年,勿与北半球行比水平。"
        "格内:主数=<b>可撑月数</b>,「分位%」=自身历史分位,微柱=较上年增减"
        "(左<b>绿</b>=变薄·利多/右<b>红</b>=变厚·利空);红/橙格=分位告警,"
        "正常格静默,非主产格「—」。🌍世界行折线=全窗走势,分母=全球国内消费;"
        "「全球(除中国)」=剔国储后的可贸易缓冲。</p>")
    if sync and win:
        html.append(
            f"<p class='note'>本矩阵与雷达锚={win['v1']} 月 WASDE "
            f"定稿快照({sync});其后的 PSD 滚动修订见下方对应节。</p>")

    # WASDE 修订考古(2026-11-05 Claude 评审收进抽屉;2026-11-11 用户裁决
    # 撤折叠直接展示——h3+表常显;回溯改历史年扫描已撤 2026-11-06)
    if snap_dates:
        # 标题口径 2026-11-11 用户裁决:以 WASDE 版本号表述(「10 月 → 11 月
        # 报告改了什么」)——快照日期=本台拉取日,写进标题会被误读为发布日;
        # 起止快照日期只在表尾口径注出现(带各自代表的报告月份)
        if win and win["base"]:
            _v0l = f"{win['v0']} 月 WASDE" if win["v0"] else "归档前基线"
            _sum = f"{_v0l} → {win['v1']} 月 WASDE 改了什么"
        elif win:
            _sum = f"待 {win['pending']} WASDE 开窗"
        else:
            _sum = "待配置发布日历"
        html.append("<h3>WASDE 修订考古:" + _sum + "</h3>")
    if win and win["base"]:
        d0, d1 = win["base"], sync  # 发布前基线 → 发布同步快照(间期批次
        # 归前瞻表,2026-11-18 用户反馈闭环)
        v0, v1 = win["v0"], win["v1"]
        if d1 is None:
            # 已发布但数据未到:出说明不出全 0 表(零差异≠无修订——发布
            # 已过,只欠 PSD 接口把新数放出来;或该版确无修订)
            html.append(
                "<p class='note'>⏸ <b>月度修订幅度表:待数据</b>——"
                f"<b>{v1} 月 WASDE</b> 已于 {win['r']} 发布,发布前基线 "
                f"{d0} 之后尚未检测到数值变更快照:PSD 接口随发布更新偶"
                "有延后(数小时至数日),每日 collect 检测到变更即追加当日"
                "快照,数值入档当天本表自动出现。</p>")
        else:
            def _vint_at(cid, ct, attr, sd):
                r_ = c.execute(
                    "SELECT value FROM psd_vintage WHERE commodity=? AND "
                    "country=? AND attribute=? AND marketing_year=? AND "
                    "snapshot_date=?",
                    (cid, ct, attr, psd_my, sd)).fetchone()
                return r_[0] if r_ else None

            def _dpct(fn):
                a_, b_ = fn(d0), fn(d1)
                if a_ is None or b_ is None or not a_:
                    return None
                return 100.0 * (b_ - a_) / a_

            def _rv(v, unit="", cap=3):
                """修订量自适应精度(2026-11-11 用户裁决"出现 ±0.0 就多保留
                几位"):默认一位小数;非零值在当前精度下会被舍成 0.0 时逐位
                加深直到可见(百分比最多三位、月数两位);真零或不足最深末位
                一半显示"持平"(同日三轮用户裁决:裸 0 会被误读成"产量变成
                0",文字化=明确表达无修订;判例:大豆产量 -0.046% 与食糖
                真零曾同糊成一列 ±0.0%);缺数据="—"。"""
                if v is None:
                    return "—"
                for p in range(1, cap + 1):
                    if round(abs(v), p) >= 10 ** -p:
                        return f"{v:+.{p}f}{unit}"
                return "持平"

            rv_rows = [f"<table><tr><th>品种</th><th>产量修订</th>"
                       "<th>期末库存修订</th><th>可撑月数修订</th><th>解读</th></tr>"]
            for cid, nm, ct in ([(it["id"], it["name"], "World") for it in psd_items]
                                + [("rice", "稻米(印度)", "India"),
                                   ("wheat", "小麦(印度)", "India")]):
                dp = _dpct(lambda sd, _c=cid, _t=ct:
                           _vint_at(_c, _t, "production", sd))
                ds = _dpct(lambda sd, _c=cid, _t=ct:
                           _vint_at(_c, _t, "ending_stocks", sd))

                # 可撑月数Δ(消费:官方 domestic_consumption 直取,旧快照
                # 回退自算 TS−出口−库存——2026-11-19 切换,恒等等价)
                def _mo(sd, _c=cid, _t=ct):
                    st_ = _vint_at(_c, _t, "ending_stocks", sd)
                    if st_ is None:
                        return None
                    cons_ = _vint_at(_c, _t, "domestic_consumption", sd)
                    if cons_ is None:
                        ts_ = _vint_at(_c, _t, "total_supply", sd)
                        ex_ = _vint_at(_c, _t, "exports", sd)
                        if None in (ts_, ex_):
                            return None
                        cons_ = ts_ - ex_ - st_
                    return 12.0 * st_ / cons_ if cons_ > 0 else None

                m0v, m1v = _mo(d0), _mo(d1)
                dm = (m1v - m0v
                      if m0v is not None and m1v is not None else None)
                parts = []
                if ds is not None and abs(ds) >= 3:
                    parts.append("⚠️ 库存大修订")
                if dp is not None and abs(dp) >= 1:
                    parts.append("⚠️ 产量大修订")
                if ds is not None and abs(ds) < 1 and (dp is None or abs(dp) < 0.3):
                    parts.append("基本持平")
                rv_rows.append(
                    f"<tr><td>{nm}</td>"
                    + f"<td>{_rv(dp, unit='%')}</td>"
                    f"<td>{_rv(ds, unit='%')}</td>"
                    f"<td>{_rv(dm, unit=' 月', cap=2)}</td>"
                    f"<td class='note'>{'，'.join(parts) or '—'}</td></tr>")
            rv_rows.append("</table>")
            html.append("".join(rv_rows))
            # 表尾口径注 2026-11-11 用户裁决删除(成分各有归宿:版本对比在
            # h3 标题,快照日期/发布日历/门槛/利多利空方向=docs 模块六读法段)
    elif snap_dates:
        # 待命三分支:日历缺配 / 无发布前基线(含待发布与已发布待数据)
        if win is None:
            html.append(
                "<p class='note'>⏸ <b>月度修订幅度表:待命</b>——config 缺 "
                "wasde_release_dates(USDA 官方发布日历;每年 12 月发布次年"
                "日程,顺手补配);勿以快照日推断归属替代——时差错位判例 "
                "2026-11(美东 9-11 日发布的月份,北京次日才采到)。</p>")
        else:
            if win["pending"]:
                _stat = ("已发布、待 PSD 数值入档"
                         if win["pending"] <= _dtm.date.today().isoformat()
                         else "待发布")
                _pend = f"下一版 {win['pending']} WASDE({_stat})"
                _nb = max((s for s in snap_dates
                           if s < _wasde_rel_avail(win["pending"])),
                          default=None)
            else:
                _pend = "日历已尽——请补次年发布日程(USDA 每年 12 月)"
                _nb = None
            html.append(
                "<p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照"
                f"({snap_dates[0]}→{snap_dates[-1]})均在最近一次发布之后,"
                "无发布前基线可比;" + _pend
                + (f",发布前基线 {_nb} 已在档" if _nb else "")
                + "。数值变更快照入档当天本表自动出现(判例:2026-10 美玉米"
                "结转单月上修 18%);快照=每月首采基线 + 数值变更追加,标签="
                "拉取日;窗口锚定官方发布日历,发布延后/断采不改口径。</p>")

    # —— PSD 滚动修订(2026-11-18 用户裁决新增,同日二轮改口定名):「上次
    # WASDE 定稿值 → 当前
    # PSD 现值」并排——存档层定论与预测层持续重估同框,差值即下次 WASDE 的
    # 候选修订,回答"下月报告大概会改成什么"。锚=发布可见日后首份快照;
    # PSD 同步延迟判例(2026-11 美国食糖迟到 8 天)会让锚偶含发布前旧值,
    # 该部分显示为待决差值、下月发布后自愈——口径真源=docs 模块六读法段。
    if win and win["r"]:
        _a0 = sync  # 定稿锚=发布同步快照,与考古表右端同锚链式衔接
        if not _a0:
            html.append(
                "<p class='note'>⏸ <b>PSD 滚动修订:待数据</b>——"
                f"{win['v1']} 月 WASDE 定稿值尚未在 PSD 入库(同步延后"
                "数小时至数日),定稿锚建立后本表自动出现。</p>")
        if _a0:
            _ptail = (f"(待 {win['pending'][:7]} 月 WASDE 验证)"
                      if win["pending"] else "")
            html.append(f"<h3>PSD 滚动修订:依据当前 PSD,较 {win['v1']} 月 "
                        f"WASDE 定稿{_ptail}</h3>")

            # 逐批次修订说明(2026-11-19 用户裁决:「间期多次 PSD 修订须逐批
            # 带时间戳列明,方便知道每次修订了什么;次月 WASDE 修订后删除」
            # ——sync 后每份快照=一批,说明随窗口轮替自然清除)。择要口径:
            # 当季(psd_my)核心科目,世界行 |Δ|≥3%、国别 |Δ|≥10%,世界行
            # 置前;无实质变动的批次(纯历史年尾差)如实标注行数。
            _ATTR_CN = {"production": "产量", "ending_stocks": "库存",
                        "imports": "进口", "exports": "出口"}
            _CTY_CN = {"World": "世界", "China": "中国",
                       "United States": "美国", "Brazil": "巴西",
                       "India": "印度", "European Union": "欧盟",
                       "Russia": "俄罗斯", "Ukraine": "乌克兰",
                       "Australia": "澳大利亚", "Argentina": "阿根廷",
                       "Indonesia": "印尼", "Malaysia": "马来西亚",
                       "Thailand": "泰国", "Vietnam": "越南",
                       "Pakistan": "巴基斯坦", "Turkey": "土耳其",
                       "Mexico": "墨西哥", "Canada": "加拿大",
                       "Japan": "日本", "South Korea": "韩国",
                       "Egypt": "埃及", "Iran": "伊朗",
                       "Nigeria": "尼日利亚", "Bangladesh": "孟加拉国",
                       "Philippines": "菲律宾", "Algeria": "阿尔及利亚"}
            _com_cn = {it["id"]: it["name"] for it in psd_items}
            _batches = []
            _ss = [s for s in snap_dates if sync < s <= win["last"]]
            for _i, s in enumerate(_ss):
                sp = sync if _i == 0 else _ss[_i - 1]
                movers = c.execute(
                    "SELECT a.commodity, a.country, a.attribute, "
                    "100.0*(a.value-b.value)/b.value AS pct "
                    "FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity "
                    "AND b.attribute=a.attribute AND b.country=a.country "
                    "AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.marketing_year=? "
                    "AND a.attribute IN ('production','ending_stocks',"
                    "'imports','exports') AND b.value <> 0 "
                    "AND ABS(a.value-b.value) >= ABS(b.value)*"
                    "(CASE WHEN a.country='World' THEN 0.03 ELSE 0.10 END) "
                    "ORDER BY (a.country<>'World'), "
                    "ABS(a.value-b.value)/ABS(b.value) DESC LIMIT 12",
                    (sp, s, psd_my)).fetchall()
                n_all = c.execute(
                    "SELECT COUNT(*) FROM psd_vintage a JOIN psd_vintage b "
                    "ON b.snapshot_date=? AND b.commodity=a.commodity "
                    "AND b.attribute=a.attribute AND b.country=a.country "
                    "AND b.marketing_year=a.marketing_year "
                    "WHERE a.snapshot_date=? AND a.value <> b.value",
                    (sp, s)).fetchone()[0]
                if movers:
                    by_com = {}
                    for com, ct, at, pct in movers:
                        by_com.setdefault(com, {}).setdefault(
                            _CTY_CN.get(ct, ct), []).append(
                            _ATTR_CN.get(at, at))
                    # 清单式(2026-11-19 用户裁决精简:只报改了什么,具体
                    # 数值看矩阵):品种——国(科目/科目)、国(科目)
                    parts = [
                        f"{_com_cn.get(k, k)}——"
                        + "、".join(f"{ct}({'/'.join(ats)})"
                                   for ct, ats in v.items())
                        for k, v in by_com.items()]
                    _batches.append(f"📄 {s}:" + ";".join(parts))
                elif n_all:
                    _batches.append(
                        f"📄 {s} 批次:仅历史营销年微调({n_all} 行)")
                # else:movers 与 n_all 皆零=零变更快照(判例:2026-11-19
                # 属性切换 20→125 的管线过渡批次)——不渲染批次行(同日
                # 用户裁决「仅展示有数值变动的」);快照本身仍入 psd_vintage
                # 归档(红线勿断勿删),仅展示层静默
            if _batches:
                html.append("<p class='note'>"
                            + "<br>".join(_batches) + "</p>")
            else:
                html.append(
                    "<p class='note'>📋 当前 PSD 与定稿一致,无滚动修订。</p>")
            # 现值整表(2026-11-19 用户裁决恢复「之前的做法」:单独一张同构
            # 矩阵展示 PSD 修复后的下次 WASDE 预览;_pend_n 门槛保证仅当季
            # 实质修订存在时渲染,纯历史尾差批次不再触发整表)
            if _psd_live and _pend_n:
                html.append(
                    "<p class='note'>下表=同一矩阵,数据源切换为当前 PSD"
                    "(数据库最新状态,含未发布修订):</p>")
                html.append(_psd_live[3])
    # ㉕ 趋势图抽屉已撤(2026-11-06 用户裁决,现势读数以 L0/L1 为准),
    # 此块只保留月度修订幅度表与占位说明
    else:
        html.append("<p class='note'>📅 WASDE 修订轨迹归档已启用"
                    f"(现有快照 {len(snap_dates)} 份,基线 2026-10)——每月首采自动"
                    "追加;自第二份起,此处先出<b>「月度修订幅度表」</b>(本月 WASDE"
                    "对产量/库存改了多少,大修订打 ⚠️;历史月份不可回补,归档持续勿断)。"
                    "判例:2026-10 美玉米结转被单月上修 18%——那种级别的变动,"
                        "今后每月自动落在这张表里。</p>")
    # 回溯修订扫描已撤(2026-11-06 用户裁决):历史修订经全量覆盖式采集
    # 自动反映进活表与所有分位,展示层无需再点名;归因/审计能力由
    # psd_vintage 档案保留(勿断勿删),需要时对快照做 SQL 即可复原。

    # —— L2 趋势图抽屉已撤(2026-11-06 用户裁决"更关心当前库存,趋势图用处不大";谷物合计/品种三图/印度图 24 张 SVG 停止生成,
    # 现势读数以 L0 横幅+L1 矩阵为准,逐月轨迹可由 vintage 档案复原)——

    # —— USDA 官方报告 circular(2026-11-19 用户裁决接入§六:近 7 日新刊,
    # 滚动修订节的人话版——间期批次(circular 发布→PSD 同步)的官方叙事与
    # 政策段;同日三轮改版:①初版§七→归§六;②纯 7 日窗→每系列常驻一行
    # 最新刊+🆕 近 7 日标记;③下载归档制→**外链制不下载**(表只登记发布
    # 日,链接直达源站当前期;同名 URL 每期整份覆盖,历史期源头即逝,取舍
    # 用户知悉);节奏=月刊族随每月 WASDE 10-12 日,糖报 5/11 月半年刊)——
    _CIR_CN = {"grain": "谷物业(麦/玉米/稻米/大麦)",
               "oilseeds": "油籽业(大豆/棕榈油)", "sugar": "食糖(半年刊)"}
    _cir_all = c.execute(
        "SELECT series, published FROM circular_issue "
        "ORDER BY published DESC, series").fetchall()
    html.append("<h3>USDA 官方报告(FAS circular)</h3>")
    if _cir_all:
        _cir_cut = (today - _td(days=7)).isoformat()
        _latest = {}
        for _s, _pub in _cir_all:   # published 倒序 → 首见即该系列最新
            _latest.setdefault(_s, _pub)
        _cir_rows = sorted(_latest.items(),
                           key=lambda kv: (kv[1] >= _cir_cut, kv[1]),
                           reverse=True)
        html.append("<table><tr><th>发布</th><th>系列</th><th>原文</th></tr>")
        for _s, _pub in _cir_rows:
            _mark = " 🆕" if _pub >= _cir_cut else ""
            html.append(
                f"<tr><td class='note'>{_pub}{_mark}</td>"
                f"<td>{_CIR_CN.get(_s, _s)}</td>"
                f"<td><a href='https://apps.fas.usda.gov/psdonline/"
                f"circulars/{_s}.pdf' target='_blank'>源站 PDF</a></td></tr>")
        html.append("</table>")
        html.append(
            "<p class='note'>🆕=近 7 日新刊;每系列常驻一行最新刊;链接直达"
            "源站当前期(同名 URL 每期覆盖,历史期不存档)。节奏:月刊族随"
            "每月 WASDE(10-12 日),糖报 5/11 月半年刊。</p>")
    else:
        html.append(
            "<p class='note'>circular 归档待采集(src-usda "
            "collect_circulars)。</p>")

    # ============ 七、事件守望(Google News 哨兵,⑮;2026-10-30 化肥链节迁出后升九位) ============
    # 2026-10-30 接入(PLAN-grain-gaps ⑮,用户已批准):出口禁令/关税/制裁
    # **先于流量变化**——第六节库存时钟说"快到线了",本节回答"政策扳机
    # 动了没"(报告日历与 GDACS 灾害节已先后退役,事件面现仅本节)。
    # 去噪三道闸(域名白名单/标题品种词/30 日窗)见 skills/src-newswatch/collector.py。
    # 展示滚动窗全量。跨层基础设施(⚪),
    # 展示自然最新,不参与跨层裁决。
    try:
        _nw_days = int((cfg.get("newswatch") or {}).get("days", 30))
    except (TypeError, ValueError):
        _nw_days = 30
    _nw_since = (today - _td(days=_nw_days)).isoformat()
    _nw_rows = c.execute(
        "SELECT published, title, title_cn, publisher, link, group_label "
        "FROM news_event WHERE published >= ? ORDER BY published DESC",
        (_nw_since + "T00:00",)).fetchall()
    if _nw_rows:
        html.append(
            "<h2>七、事件守望与乌主权债</h2>"
            "<table><tr><th>时间</th><th>事件(点击标题读原文)</th>"
            "<th>来源</th></tr>")
        for pub, title, title_cn, publisher, link, glabel in _nw_rows:
            t_cn = (title_cn or "").split(" - ")[0]
            t_orig = title.split(" - ")[0]   # 悬停提示=英文原文
            t_show = t_cn or t_orig          # 中文优先,翻译失败回退英文
            html.append(
                f"<tr><td class='note'>{pub[5:10]}</td>"
                f"<td><a href='{link}' target='_blank' title='{t_orig}'>"
                f"{t_show}</a></td>"
                f"<td class='note'>{publisher}</td></tr>")
        html.append("</table>")
    else:
        html.append(
            "<h2>七、事件守望与乌主权债</h2>"
            "<p>数据待积累:需要 config newswatch(queries/whitelist)且至少"
            "跑过一次 tp/newswatch(本机走代理);窗口内无白名单事件时本节"
            "自动收起。</p>")

    # —— 乌主权债(2026-11-02 用户裁决:自九节移入本节;停火观察金融腿)——
    # 2026-11-11 用户裁决"仅保留日频":表与图均改由交易所日收盘(D 后缀
    # 序列)驱动,EAVEX 周频腿退役出页面(YTM 不再展示,采集保留为档案)
    charts.generate(conn, cfg)
    _bond_tbl = _report._ukr_bonds_table(conn)
    html.append("<h3>乌主权债</h3>")
    if _bond_tbl:
        html.append(_bond_tbl)
    else:
        html.append("<p class='note'>乌债数据待采集(src-ukrbonds MI 日频腿)。</p>")
    for _slug, _cap in (
            ("ukr_bond_full", "全史 2024-09 上市起"),
            ("ukr_bond_6m", "近6月")):
        if (CHARTS / f"{_slug}.svg").exists():
            html.append(
                f"<figure><img src='charts/{_slug}.svg' "
                f"loading='lazy' alt='乌主权债 2029/2035 价格·{_cap}'>"
                f"<figcaption>乌主权债 2029/2035 价格·{_cap}</figcaption></figure>")

    # ============ 八、生成时钟与数据源发布状态(2026-11-02 乌债移入八节;
    # 2026-11-03 曾因市场坐标插位顺延为十,2026-11-06 归位九并重构:原
    # 「各节时钟表+未来7日事件日历」两表合一为「数据源发布节奏与获取
    # 状态表」(用户裁决——静态惯例日历展示不佳;逐源列发布节奏/数据至/
    # 三态状态,阅读者一眼看清页面用了哪些源、何时发布、当前拿到没有)。
    # 状态由「发布节奏预期 vs 各表 MAX(date)」生成时实算,不落库不联网;
    # tp/events.py 静态规则引擎随之退役(节奏描述并入本表,WASDE 窗口由
    # PSD 行状态体现;config calendar_events 手动条目保留为表下注记)。) ============
    def _mx2(sql):
        try:
            r = c.execute(sql).fetchone()
            return str(r[0]) if r and r[0] else None
        except Exception:  # noqa: BLE001
            return None

    def _d9(s):
        try:
            return _date.fromisoformat((s or "")[:10])
        except ValueError:
            return None

    def _lag_stat(actual, ok, wait, wait_txt="待发布"):
        """✅=数据至落在发布节奏预期内;⏳=落后但仍在节奏窗口(等待发布/
        覆盖更新/正常稀疏);⚠️=超出窗口——采集失败或上游断流,按
        tp-collect 技能排查。ok/wait=容差天数,按各源节奏设定。"""
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        lag = (today - a).days
        if lag <= ok:
            return "✅ 已更新"
        if lag <= wait:
            return f"⏳ {wait_txt}"
        return "⚠️ 滞后(查采集)"

    def _last_dow(dow, back=1):
        """最近一个发布时刻已过的指定星期(dow:0=周一/3=周四);back=1
        即严格早于今天(当日发布未到点不计,如 ESR 周四北京 21:30)。"""
        d = today - _td(days=back)
        return d - _td(days=(d.weekday() - dow) % 7)

    def _weekly_stat(actual, exp_dow, grace_txt):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        exp = _last_dow(exp_dow)
        if a >= exp:
            return "✅ 已更新"
        if a >= exp - _td(days=7):
            return f"⏳ {grace_txt}"
        return "⚠️ 滞后(查采集)"

    def _month_floor(back):
        y, m = today.year, today.month - back
        while m <= 0:
            m += 12
            y -= 1
        return _date(y, m, 1)

    def _month_of(v):
        try:
            return _date(int(v[:4]), int(v[5:7]), 1)
        except (ValueError, TypeError):
            return None

    def _monthly_stat(actual, back_ok):
        a = _month_of(actual)
        if a is None:
            return "⚠️ 无数据"
        if a >= _month_floor(back_ok):
            return "✅ 已更新"
        if a >= _month_floor(back_ok + 1):
            return "⏳ 待发布"
        return "⚠️ 滞后(查采集)"

    def _psd_stat(actual):
        """PSD 专用:本月 WASDE(10-12 日)发布后应有本月快照;窗口内未见
        本月变更快照=⏳(正常等待);月中(≥13 日)仍无本月快照=⚠️。"""
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        if a >= _month_floor(0):
            return "✅ 已更新"
        if 10 <= today.day <= 12:
            return "⏳ WASDE 窗口(10-12 日),待发布"
        if today.day >= 13:
            return "⚠️ 滞后(查采集)"
        return "✅ 已更新" if a >= _month_floor(1) else "⚠️ 滞后(查采集)"

    def _fgis_stat(actual):
        """FGIS 专用:新周数据(周四截止)由其后的周一覆盖更新带入——
        预期=最近一个已过周一所覆盖的那个周四,而非最近的周四。"""
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        exp = _last_dow(0, 1) - _td(days=4)
        if a >= exp:
            return "✅ 已更新"
        if a >= exp - _td(days=7):
            return "⏳ 待周一覆盖更新"
        return "⚠️ 滞后(查采集)"

    _cp_max = _mx2("SELECT MAX(date) FROM chokepoints_daily")
    _pt_max = _mx2("SELECT MAX(date) FROM ports_daily")
    _tn_max = _mx2("SELECT MAX(date) FROM wto_monthly WHERE series_id LIKE 'TN%'")
    _fg_max = _mx2("SELECT MAX(week_end) FROM fgis_weekly")
    _esr_max = _mx2("SELECT MAX(week_end) FROM esr_weekly")
    _psd_max = _mx2("SELECT MAX(snapshot_date) FROM psd_vintage")
    _cir_max = _mx2("SELECT MAX(published) FROM circular_issue")
    _nw_max = _mx2("SELECT MAX(published) FROM news_event")
    # 乌债周频 EAVEX 行已随 2026-11-11「仅保留日频」裁决撤下(页面零消费,
    # 采集保留为档案);_bd_max 查询随之退役
    _bd_d_max = _mx2("SELECT MAX(date) FROM bond_daily "
                     "WHERE series_id LIKE '%D'")
    _fro_max = _mx2("SELECT MAX(date) FROM grain_daily WHERE series_id='FRO'")
    src_rows = [
        ("IMF PortWatch · 海峡通行", "日度发布,滞后 8-10 天",
         _cp_max, _lag_stat(_cp_max, 11, 15), "§一"),
        ("IMF PortWatch · 港口活动", "日度,滞后 8-10 天(港口层常再慢 1-2 天)",
         _pt_max, _lag_stat(_pt_max, 13, 17), "§二"),
        ("IMF PortWatch · 港口静态属性", "静态全量,随每日 collect 刷新",
         None, "✅ 静态", "§二"),
        ("IMF TradeNow · 国别物量", "月度:M 月数据约 M+1 月下旬发布",
         _tn_max, _monthly_stat(_tn_max, 2), "§三"),
        ("USDA FGIS · 出口检验周报", "周度:数据周四截止,周一覆盖更新,滞后约 4 天",
         _fg_max, _fgis_stat(_fg_max), "§五"),
        ("USDA FAS · 出口销售周报(ESR)", "周度:周四 08:30 ET(北京 21:30)当日可得",
         _esr_max, _weekly_stat(_esr_max, 3, "待发布/待采集(周四)"), "§五"),
        ("USDA FAS · 日度大单公告", "逐日:单日 ≥10 万吨次日公告(稀疏属正常)",
         _ed_max, _lag_stat(_ed_max, 7, 14, "稀疏窗(或无大单)"), "§五"),
        ("USDA PSD · 供需平衡(WASDE)", "月度:10-12 日发布;数值变更日追加快照",
         _psd_max, _psd_stat(_psd_max), "§六"),
        ("USDA FAS · 官方报告 circular", "月刊族随 WASDE 日出品;糖报 5/11 月半年刊(稀疏属正常)",
         _cir_max, _lag_stat(_cir_max, 40, 46, "半年刊/月刊间隔"), "§六"),
        ("Google News · 政策哨兵", "日度(本机代理)",
         _nw_max, _lag_stat(_nw_max, 1, 2), "§七"),
        ("Markets Insider · 乌债日频收盘", "日度:交易日收盘(周末/美债假日跳空属正常;本机代理)",
         _bd_d_max, _lag_stat(_bd_d_max, 1, 4, "周末/假日窗"), "§七"),
        ("Yahoo · FRO 油轮运价代理", "日度:至当日收盘(本机代理)",
         _fro_max, _lag_stat(_fro_max, 4, 7), "§一"),
    ]
    html.append(
        "<h2>八、生成时钟与数据源发布状态</h2>"
        "<table><tr><th>数据源</th><th>发布节奏</th><th>数据至</th>"
        "<th>状态</th><th>消费节区</th></tr>"
        + "".join(f"<tr><td>{n}</td><td class='note'>{r}</td>"
                  f"<td class='note'>{(v or '—')[:10]}</td><td>{st}</td>"
                  f"<td class='note'>{sec}</td></tr>"
                  for n, r, v, st, sec in src_rows)
        + "</table>"
        "<p class='note'>状态口径:✅ 已更新=数据至落在发布节奏预期内;"
        "⏳=落后但仍在节奏窗口内(等待发布/覆盖更新/正常稀疏,如每月 10-12 日"
        " WASDE 窗口);⚠️ 滞后=超出节奏窗口——采集失败或上游断流,按"
        " tp-collect 排查。发布节奏为 USDA/IMF 长年惯例而非官方实时"
        "日程,节假日挪期会使 ⏳ 偶现,连续 ⚠️ 才是故障。</p>")

    html.append("</body></html>")
    # 页面顶部红线警示行(事后插入;原§〇 总览区 2026-11-12 撤出,驾驶舱/国家速览 2026-11-04 已撤)
    html.insert(idx_after_overview,
                f"<p class='warnline'>⚠️ <b>异常聚焦:</b>"
                f"国家贸易量极端 {len(tn_anoms)} 项"
                + f" ｜ 海峡极端 {len(cp_anoms)} 项 ——"
                f"<a href='#anomaly'>直达文末「四、异常聚焦」</a></p>")
    # 〇、运行动态插在红线行之后(2026-11-22 用户裁决:增量置顶免通读)
    html.insert(idx_after_overview + 1, _delta_section(conn))

    # 用户裁决(2026-11-22):控制台删除一切鼠标悬停提示——落盘前统一剥离
    # title 属性(浏览器原生 tooltip)与 cursor:help 光标暗示;源码各处的
    # tip 文案构造保留(阈值/口径知识,便于将来恢复悬停),仅不再进页面。
    # <title> 页面标题(标签页名)非属性,不受 \s+title= 模式影响。
    page = "\n".join(html)
    page = re.sub(r'\s+title="[^"]*"', "", page)
    page = re.sub(r"\s+title='[^']*'", "", page)
    page = page.replace("cursor:help;", "").replace("cursor:help", "")
    (ROOT / "index.html").write_text(page, encoding="utf-8")
    n_svg = len(list(CHARTS.glob("*.svg")))
    print(f"[reality-console] index.html + {n_svg} 张图 + "
          f"{len(list(DATA.glob('*.csv')))} 个 CSV → {ROOT}")


if __name__ == "__main__":
    cfg = json.load(open(db.REPO_ROOT / "config.json", encoding="utf-8"))
    conn = db.connect()
    try:
        build(conn, cfg)
    finally:
        conn.close()
