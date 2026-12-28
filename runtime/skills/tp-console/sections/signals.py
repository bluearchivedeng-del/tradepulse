"""§七、§九：出口政策哨兵、乌克兰主权债与数据源生成时钟。"""
from datetime import date as _date, timedelta as _td
import importlib.util
from pathlib import Path
import re
import sys

from tp import charts, indicators
import console_ui as ui
from console_ui import _esc, _month_floor, _safe_url


def _load_twse_labels():
    """按路径懒加载 tp-extract/twse_labels.py（纯标准库，仅用只读统计函数，不依赖围栏文件）。"""
    cached = sys.modules.get("_tp_twse_labels") or sys.modules.get("twse_labels")
    if cached is not None:
        return cached
    path = Path(__file__).resolve().parents[2] / "tp-extract" / "twse_labels.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_tp_twse_labels", path)
    if not spec or not spec.loader:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_tp_twse_labels"] = mod
    spec.loader.exec_module(mod)
    return mod

def _ukr_bonds_table(conn):
    """生成乌克兰主权债（2029/2035）交易所日收盘与近 4 周涨跌 HTML 表格。"""
    rows = []
    for sid, label in (("UKRBOND_2029D", "2029"), ("UKRBOND_2035D", "2035")):
        hist = conn.execute(
            "SELECT date, price FROM bond_daily WHERE series_id=? AND price IS NOT NULL ORDER BY date",
            (sid,)).fetchall()
        if len(hist) < 2:
            continue
        d, price = hist[-1]
        tgt = (_date.fromisoformat(d) - _td(days=28)).isoformat()
        cands = [r for r in hist if r[0] <= tgt]
        base = cands[-1][1] if cands else hist[0][1]
        chg4w = (100.0 * (price - base) / base) if base else None
        rows.append(f"<tr><td>乌债 {label}</td><td>{d}</td><td>{price:.1f}</td>"
                    f"<td>{indicators.fmt_yoy(chg4w)}</td></tr>")
    if not rows:
        return ""
    return "<table><tr><th>债券</th><th>最新收盘</th><th>价格(美分)</th><th>近4周</th></tr>" + "".join(rows) + "</table>"


def _render_news_and_bonds(conn, c, cfg, today):
    """§七、事件守望与乌主权债。"""
    try:
        nw_days = int((cfg.get("newswatch") or {}).get("days", 30))
    except (TypeError, ValueError):
        nw_days = 30
    nw_since = (today - _td(days=nw_days)).isoformat()
    nw_rows = c.execute(
        "SELECT published, title, title_cn, publisher, link FROM news_event "
        "WHERE published >= ? ORDER BY published DESC", (nw_since + "T00:00",)).fetchall()
    out = ["<h2 id='s7'>七、事件守望与乌主权债</h2>"]
    if nw_rows:
        out.append("<table><tr><th>时间</th><th>事件(点击标题读原文)</th><th>来源</th></tr>")
        for pub, title, title_cn, publisher, link in nw_rows:
            t_show = (title_cn or "").split(" - ")[0] or (title or "").split(" - ")[0]
            out.append(
                f"<tr><td class='note'>{_esc((pub or '')[5:10])}</td>"
                f"<td><a href='{_esc(_safe_url(link))}' target='_blank' rel='noopener noreferrer'>"
                f"{_esc(t_show)}</a></td><td class='note'>{_esc(publisher)}</td></tr>")
        out.append("</table>")
    else:
        out.append("<p>数据待积累:需要 config newswatch 配置并运行一次采集;窗口内无白名单事件时自动收起。</p>")

    charts.generate(conn, charts_dir=ui.CHARTS)
    bond_tbl = _ukr_bonds_table(conn)
    out.append("<h3>乌主权债</h3>")
    out.append(bond_tbl or "<p class='note'>乌债数据待采集(src-ukrbonds Onvista 日频腿)。</p>")
    for slug, cap in (("ukr_bond_full", "全史 2024-09 上市起"), ("ukr_bond_6m", "近6月")):
        if (ui.CHARTS / f"{slug}.svg").exists():
            out.append(
                f"<figure><img src='charts/{slug}.svg' loading='lazy' alt='乌主权债 2029/2035 价格·{cap}'>"
                f"<figcaption>乌主权债 2029/2035 价格·{cap}</figcaption></figure>")
    return out


def _render_freshness_clock(c, today, cp_max, pt_max, tn_max, fg_hi, esr_hi, snap_dates, cir_all, cfg=None):
    """§十、生成时钟与数据源发布状态。"""
    def _mx(sql):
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

    def _lag(actual, ok, wait, wait_txt="待发布"):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        lag = (today - a).days
        return "✅ 已更新" if lag <= ok else (f"⏳ {wait_txt}" if lag <= wait else "⚠️ 滞后(查采集)")

    def _last_dow(dow):
        d = today - _td(days=1)
        return d - _td(days=(d.weekday() - dow) % 7)

    def _weekly(actual, exp_dow, grace_txt):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        exp = _last_dow(exp_dow)
        return "✅ 已更新" if a >= exp else (f"⏳ {grace_txt}" if a >= exp - _td(days=7) else "⚠️ 滞后(查采集)")

    def _monthly(actual, back_ok):
        try:
            a = _date(int(actual[:4]), int(actual[5:7]), 1)
        except (ValueError, TypeError):
            return "⚠️ 无数据"
        if a >= _month_floor(today, back_ok):
            return "✅ 已更新"
        return "⏳ 待发布" if a >= _month_floor(today, back_ok + 1) else "⚠️ 滞后(查采集)"

    def _psd_stat(actual):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        if a >= _month_floor(today, 0):
            return "✅ 已更新"
        if 10 <= today.day <= 12:
            return "⏳ WASDE 窗口(10-12 日),待发布"
        if today.day >= 13:
            return "⚠️ 滞后(查采集)"
        return "✅ 已更新" if a >= _month_floor(today, 1) else "⚠️ 滞后(查采集)"

    def _fgis_stat(actual):
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        exp = _last_dow(0) - _td(days=4)
        return "✅ 已更新" if a >= exp else ("⏳ 待周一覆盖更新" if a >= exp - _td(days=7) else "⚠️ 滞后(查采集)")

    def _eia_weekly_stat(actual_oil, actual_ng=None):
        """周报以周五为数据截止日:石油周三/天然气周四 10:30 ET 发布,UTC 次日晨跑起可见——
        预期截止周 = 最新一个「周五 + 6 天 ≤ 今日」;若两腿并存且周五后天然气仍落后石油,显式提示待补采。"""
        a = _d9(actual_oil)
        if a is None:
            return "⚠️ 无数据"
        d = today - _td(days=6)
        exp = d - _td(days=(d.weekday() - 4) % 7)
        if a < exp:
            return ("⏳ 待发布/待采集(石油周四、天然气周五 UTC 晨跑可见)"
                    if a >= exp - _td(days=7) else "⚠️ 滞后(查采集)")
        ng = _d9(actual_ng) if actual_ng else None
        if ng is not None and ng < exp:
            # 周四晨跑刚入石油、天然气美东周四 10:30 才发 → 周四等待,周五及以后仍缺则待补/滞后
            if today.weekday() == 3:
                return "⏳ 石油已更·待天然气周报(周四 ET 发布)"
            return "⏳ 待天然气周报补采" if ng >= exp - _td(days=7) else "⚠️ 天然气腿滞后(查采集)"
        return "✅ 已更新"

    def _steo_stat(actual):
        """STEO 月度发布(日历取 config steo_release_dates):发布次日 UTC 晨跑起可见,0-2 天窗内未落快照属等待。"""
        avails = []
        for raw in (cfg or {}).get("steo_release_dates") or []:
            try:
                avails.append(_date.fromisoformat(str(raw)[:10]) + _td(days=1))
            except ValueError:
                continue
        avail = max((d for d in avails if d <= today), default=None)
        a = _d9(actual)
        if a is None:
            return "⏳ STEO 发布窗,待采集" if (avail and (today - avail).days <= 2) else ("⚠️ 无数据" if avail else "⏳ 待发布")
        if avail is None or a >= avail:
            return "✅ 已更新"
        return "⏳ STEO 发布窗,待采集" if (today - avail).days <= 2 else "⚠️ 滞后(查采集)"

    def _oil_report_stat(actual):
        """IEA/OPEC 月报(期号=发布月,约 10-15 日发布;源站有人机验证,靠投喂箱留档后自动提取):
        理应已发布的最近一期 = 当月(10 日起)否则上月；到期未留档先提示待投喂，过了月底仍缺才记滞后。"""
        actual = actual if (actual and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", actual)) else None
        exp = today.strftime("%Y-%m") if today.day >= 10 else _month_floor(today, 1).strftime("%Y-%m")
        if actual and actual >= exp:
            return "✅ 已更新"
        if not actual:
            return "⏳ 月报待投喂/待采集"
        return "⏳ 本月报待发布/待投喂" if 10 <= today.day <= 20 else "⚠️ 滞后(待投喂月报)"

    def _paj_stat(actual):
        """PAJ 石連週報:対象周至周六截止,下周二发布、免费版次日(周三)正午开放——
        预期最新免费可见周 = 距今 ≥4 天的最近一个周六。"""
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        d = today - _td(days=4)
        exp = d - _td(days=(d.weekday() - 5) % 7)      # 周六=5
        return "✅ 已更新" if a >= exp else ("⏳ 待免费版(发布次日正午)" if a >= exp - _td(days=7) else "⚠️ 滞后(查采集)")

    psd_max = snap_dates[-1] if snap_dates else None
    cir_max = cir_all[0][1] if cir_all else None
    nw_max = _mx("SELECT MAX(published) FROM news_event")
    bd_max = _mx("SELECT MAX(date) FROM bond_daily WHERE series_id LIKE '%D'")
    fr_max = _mx("SELECT MAX(date) FROM freight_daily")
    kf_max = _mx("SELECT MAX(period) FROM korea_flash")
    kc_max = _mx("SELECT MAX(month) FROM korea_kcs_monthly")
    tw_max = _mx("SELECT MAX(date) FROM partner_monthly WHERE country='TW'")
    twi_max = _mx("SELECT MAX(month) FROM tw_item")
    twse_max = _mx("SELECT MAX(year_month) FROM tw_revenue_monthly")
    vn_max = _mx("SELECT MAX(date) FROM partner_monthly WHERE country='VN'")
    vnf_max = _mx("SELECT MAX(month) FROM vn_fast_monthly")
    vi_max = _mx("SELECT MAX(month) FROM vn_item_monthly")
    eia_wk = _mx("SELECT MAX(week_end) FROM eia_weekly WHERE series_id <> 'NW2_EPG0_SWO_R48_BCF'") or _mx(
        "SELECT MAX(week_end) FROM eia_weekly")
    eia_ng = _mx("SELECT MAX(week_end) FROM eia_weekly WHERE series_id = 'NW2_EPG0_SWO_R48_BCF'")
    eia_steo = _mx("SELECT MAX(snapshot_date) FROM eia_steo_vintage")
    iea_m = _mx("SELECT MAX(report_month) FROM oil_balance_snapshot WHERE source='iea_omr'")
    opec_m = _mx("SELECT MAX(report_month) FROM oil_balance_snapshot WHERE source='opec_momr'")
    jodi_m = _mx("SELECT MAX(period) FROM jodi_stocks")
    paj_wk = _mx("SELECT MAX(week_end) FROM paj_weekly")
    oc_max = _mx("SELECT MAX(date) FROM oil_curve_daily")

    src_rows = (
        ("IMF PortWatch · 海峡通行", "日度发布,滞后 8-10 天", cp_max, _lag(cp_max, 11, 15), "§一"),
        ("IMF PortWatch · 港口活动", "日度,滞后 8-10 天(港口层常再慢 1-2 天)", pt_max, _lag(pt_max, 13, 17), "§二"),
        ("IMF PortWatch · 港口静态属性", "静态全量,空表或回填时刷新", None, "✅ 静态", "§二"),
        ("IMF TradeNow · 国别物量", "月度:M 月数据约 M+1 月下旬发布", tn_max, _monthly(tn_max, 2), "§三"),
        ("USDA FGIS · 出口检验周报", "周度:数据周四截止,周一覆盖更新,滞后约 4 天", fg_hi, _fgis_stat(fg_hi), "§五"),
        ("USDA FAS · 出口销售周报(ESR)", "周度:周四 08:30 ET(北京 21:30)当日可得",
         esr_hi, _weekly(esr_hi, 3, "待发布/待采集(周四)"), "§五"),
        ("USDA PSD · 供需平衡(WASDE)", "月度:10-12 日发布;数值变更日追加快照", psd_max, _psd_stat(psd_max), "§六"),
        ("USDA FAS · 官方报告 circular", "月刊族随 WASDE 日出品;糖报 5/11 月半年刊(稀疏属正常)",
         cir_max, _lag(cir_max, 40, 46, "半年刊/月刊间隔"), "§六"),
        ("Google News · 政策哨兵", "日度(受限网络需代理)", nw_max, _lag(nw_max, 1, 4, "周末/新闻稀疏"), "§七"),
        ("Onvista (斯图加特) · 乌债日频收盘", "日度:交易日收盘(周末/欧洲假日跳空属正常;受限网络可选代理)",
         bd_max, _lag(bd_max, 1, 4, "周末/假日窗"), "§七"),
        ("新浪财经 · 航贸运价指数(波罗的海族转载)", "工作日发布,当日可得(直连免 Key)",
         fr_max, _lag(fr_max, 1, 4, "周末/假日窗"), "§一"),
        ("韩国关税厅 · 旬报快报 🧠", "旬度:1-10/1-20/全月,段后 1-2 天(直连)", kf_max, _lag(kf_max, 12, 22), "§八"),
        ("韩国 KCS · HS6/品目/国别月度", "月度:T+6 周,2-3 月回刷上年修订(直连免 Key)", kc_max, _monthly(kc_max, 2), "§八"),
        ("台湾 MOF · 月度进出口", "月度:7-8 日发布上月(受限网络需代理)", tw_max, _monthly(tw_max, 1), "§八"),
        ("台湾 MOF · 品目级(Table 6-9)", "月度:随月度新闻稿同步发布(受限网络需代理)", twi_max, _monthly(twi_max, 1), "§八"),
        ("台湾证交所(TWSE) · 上市/上柜月营收 🧠", "月度:法定次月 10 日前申报,11 日起可得(直连免 Key；落库后增量标注备注)", twse_max, _monthly(twse_max, 1), "§八"),
        ("越南 NSO · 月度进出口(E 表/快报补位)", "月度:月末发初步值,次月修订覆盖(直连)", vn_max, _monthly(vn_max, 1), "§八"),
        ("越南 NSO · 越语站快报(M+6) 🧠", "月度:次月约 6 日发布上月(直连)", vnf_max, _monthly(vnf_max, 1), "§八"),
        ("越南 NSO · 品目表(E04-E07)", "月度:较总量表滞后约 1 个月(直连)", vi_max, _monthly(vi_max, 2), "§八"),
        ("EIA · 石油周报 WPSR / 天然气储存周报", "周度:数据周五截止;石油周三、天然气周四 10:30 ET 发布(UTC 次日晨跑可见;需 EIA_API_KEY)",
         eia_wk, _eia_weekly_stat(eia_wk, eia_ng), "§九"),
        ("EIA · 短期能源展望 STEO(月度)", "月度:每月 6-13 日 12:00 ET 发布(日历 steo_release_dates),发布次日 0-2 天窗落快照",
         eia_steo, _steo_stat(eia_steo), "§九"),
        ("IEA · 月度石油市场报告 OMR 🧠", "月度:约 10-15 日发布,期号=发布月(源站有人机验证:靠投喂箱留档后自动提取)",
         iea_m, _oil_report_stat(iea_m), "§九"),
        ("OPEC · 月度石油市场报告 MOMR 🧠", "月度:约 10-15 日发布,期号=发布月(源站有人机验证:靠投喂箱留档后自动提取)",
         opec_m, _oil_report_stat(opec_m), "§九"),
        ("JODI-Oil · 全球月度油品库存(含非 OECD)", "月度:各国官方上报,滞后 1-2 月,回溯修订由当年文件全覆盖吸收(免注册直连)",
         jodi_m, _monthly(jodi_m, 2), "§九"),
        ("日本 PAJ · 石連週報(原油库存/炼厂)", "周度:対象周至周六截止,下周二发布,免费版次日正午(经免费公开同意通道,直连)",
         paj_wk, _paj_stat(paj_wk), "§九"),
        ("新浪财经 · 原油期货分月合约(布伦特/WTI)", "交易日行情,当日可得(直连免 Key;已到期合约自动跳过)",
         oc_max, _lag(oc_max, 3, 7, "周末/假日窗"), "§九"),
    )
    return [
        "<h2 id='s10'>十、生成时钟与数据源发布状态</h2>"
        "<table><tr><th>数据源</th><th>发布节奏</th><th>数据至</th><th>状态</th><th>消费节区</th></tr>"
        + "".join(
            f"<tr><td>{n}</td><td class='note'>{r}</td><td class='note'>{_esc((v or '—')[:10])}</td>"
            f"<td>{st}</td><td class='note'>{sec}</td></tr>"
            for n, r, v, st, sec in src_rows)
        + "</table>"
        "<p class='note'>状态口径:✅ 已更新=数据至落在发布节奏预期内;"
        "⏳=落后但仍在节奏窗口内(等待发布/覆盖更新/正常稀疏,如每月 10-12 日 WASDE 窗口);"
        "⚠️ 滞后=超出节奏窗口——采集失败或上游断流,按 tp-collect 排查。"
        "发布节奏为 USDA/IMF 长年惯例而非官方实时日程,节假日挪期会使 ⏳ 偶现,连续 ⚠️ 才是故障。"
        "🧠=公告文本腿:数值由 LLM 语义提取+三道守门产出,原文留档与提取状态见下表。</p>",
    ] + _llm_extract_leg_status(c, cfg=cfg)


def _llm_extract_leg_status(c, cfg=None):
    """§九附表：公告文本腿原文留档与语义提取状态（无 llm_extract_log 旧库优雅降级）。

    所有取自数据库的字段（item_key / fetched_at / verdict / evidence）均经 _esc 转义，
    evidence 含公告原文引文，属外部输入，绝不可裸拼进 HTML。
    """
    def _q(sql, params=()):
        try:
            return c.execute(sql, params).fetchone()
        except Exception:  # noqa: BLE001 旧库缺 llm_extract_log / text_archive 列时降级
            return None

    def _arch_of(src):
        row = _q("SELECT MAX(item_key), MAX(fetched_at), COUNT(*) FROM text_archive WHERE source=?",
                 (src,))
        key, at, n = row or (None, None, 0)
        n = int(n or 0)
        legacy_fb = False
        if src == "korea_flash" and n == 0:
            fb = _q("SELECT MAX(period), COUNT(*) FROM korea_flash")
            key, n = ((fb[0], int(fb[1] or 0)) if fb else (None, 0))
            at = None
            legacy_fb = n > 0
        return key, at, n, legacy_fb

    legs = (
        ("korea_flash", "韩国关税厅 旬/月报公告"),
        ("vnfast", "越南 NSO 越语快报公告"),
        ("iea_omr", "IEA 月度石油市场报告 OMR"),
        ("opec_momr", "OPEC 月度石油市场报告 MOMR"),
    )
    has_log = _q("SELECT COUNT(*) FROM llm_extract_log") is not None
    rows = []
    for src, label in legs:
        arch_key, arch_at, arch_n, legacy_fb = _arch_of(src)
        if has_log:
            cnt = _q("SELECT COUNT(*), SUM(verdict='needs_review') FROM llm_extract_log WHERE source=?",
                     (src,))
            n_ext, n_nr = (int((cnt and cnt[0]) or 0), int((cnt and cnt[1]) or 0)) if cnt else (0, 0)
            latest = _q(
                "SELECT item_key, verdict FROM llm_extract_log WHERE source=?"
                " ORDER BY substr(item_key, 1, 10) DESC, checked_at DESC LIMIT 1",
                (src,))
            if n_ext == 0 or not latest:
                ext_key = "—"
                if legacy_fb:
                    stat = f"📜 历史已入库至 {_esc((arch_key or '')[:10])}(待新期首跑 LLM 提取)"
                else:
                    stat = "⏳ 待首跑提取"
            else:
                ext_key, v = latest
                stat = {
                    "verified": "✅ 最新期提取通过",
                    "extracted": "✅ 最新期已提取建行",
                    "corrected": "🔧 最新期已纠错",
                    "needs_review": "⚠️ 最新期待复核",
                }.get(v, f"⚠️ 最新期 {_esc(v)}")
                if n_nr:
                    stat += f"(累计待复核 {n_nr})"
        else:
            ext_key, stat = "—", "⏳ 语义提取腿尚未运行"
        # 月报类条目键为「报告期|目标年份」(如 2026-12|2027)，完整展示才看得出提到了哪一年
        ext_show = ext_key if re.fullmatch(r"\d{4}-\d{2}\|\d{4}", ext_key or "") else (ext_key or "—")[:10]
        rows.append(
            f"<tr><td>{_esc(label)} 🧠</td>"
            f"<td class='note'>{_esc((arch_key or '—')[:10])}"
            + (f"(抓于 {_esc((arch_at or '')[:10])})" if arch_at else "")
            + f"</td><td class='note'>{arch_n}</td>"
            f"<td class='note'>{_esc(ext_show)}</td><td>{stat}</td></tr>")

    # 台股月营收备注增量标注腿（复用 twse_labels.label_coverage 单一口径）
    tw_cov = None
    tw_mod = _load_twse_labels()
    if tw_mod is not None and getattr(c, "connection", None) is not None:
        try:
            tw_win = tw_mod.load_label_config(cfg)["window_months"]
            tw_cov = tw_mod.label_coverage(c.connection, window_months=tw_win)
        except Exception:  # noqa: BLE001 旧库缺表或异常连接时降级跳过
            tw_cov = None
    if tw_cov and tw_cov.get("latest_rev_ym"):
        tw_ym = str(tw_cov["latest_rev_ym"])
        tw_n_months = int(tw_cov.get("total_rev_months") or 0)
        tw_lbl_ym = str(tw_cov.get("latest_label_ym") or "")
        tw_lbl_n = int(tw_cov.get("total_labels") or 0)
        tw_lbl_nr = int(tw_cov.get("needs_review") or 0)
        tw_unlbl = int(tw_cov.get("window_unlabeled") or 0)
        tw_win = int(tw_cov.get("window_months") or 6)
        if tw_lbl_n == 0:
            tw_stat = f"⏳ 标注表待回填（近 {tw_win} 期未标 {tw_unlbl} 条）"
        elif tw_unlbl > 0:
            tw_stat = f"⏳ 近 {tw_win} 期尚余 {tw_unlbl} 条新备注待增量标注"
        else:
            tw_stat = f"✅ 近 {tw_win} 期有效备注已全标（缓存 {tw_lbl_n} 条" + (f"，待核 {tw_lbl_nr}" if tw_lbl_nr else "") + "）"
        rows.append(
            "<tr><td>台湾证交所(TWSE) 月营收备注标注 🧠</td>"
            f"<td class='note'>{_esc(tw_ym)}</td>"
            f"<td class='note'>{tw_n_months} 期 / 标 {tw_lbl_n} 条</td>"
            f"<td class='note'>{_esc(tw_lbl_ym or '—')}</td>"
            f"<td>{tw_stat}</td></tr>")

    out = [
        "<h3>公告文本腿 · 原文留档与语义提取状态</h3>"
        "<table><tr><th>公告腿</th><th>原文留档至</th><th>留档期数</th><th>语义提取至</th><th>提取状态</th></tr>"
        + "".join(rows) + "</table>",
    ]
    active_sources = tuple(src for src, _ in legs)
    placeholders = ",".join("?" * len(active_sources))

    def _brief_evidence(ev, head=140, tail=59):
        """evidence 首尾截断：尾部常是「缺少必填字段(...)」「不变式拦截(...)」等裁决关键信息，纯头部截断会把它丢掉。"""
        ev = ev or ""
        return ev if len(ev) <= head + tail + 1 else ev[:head] + "…" + ev[-tail:]

    try:
        nr = c.execute(
            "SELECT source, item_key, coalesce(evidence,'') FROM llm_extract_log"
            f" WHERE verdict='needs_review' AND source IN ({placeholders})"
            " ORDER BY source, item_key",
            active_sources,
        ).fetchall()
    except Exception:  # noqa: BLE001
        nr = []
    if nr:
        shown = "；".join(f"{_esc(s)}/{_esc(k)}({_esc(_brief_evidence(e))})"
                         for s, k, e in nr[:12])
        more = f" …等共 {len(nr)} 条" if len(nr) > 12 else ""
        out.append(
            "<p class='warnline'>⚠️ <b>语义提取待复核 " + str(len(nr)) + " 条</b>"
            "(该批公告可能数据缺失、引文无法锚定或不变式未过,已拒写库,留待人工/强模型校验;"
            "明细查 llm_extract_log 或 --export-audit): " + shown + more + "</p>")
    else:
        out.append("<p class='note'>✅ 语义提取无待复核条目(needs_review=0)。</p>")
    return out

