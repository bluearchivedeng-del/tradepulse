"""§八.2 台湾板块折叠补充：台股月营收侧写（LLM 标签驱动 + 静态细分字典 · 纯标准库，零 JS）。

数据源与渲染边界：
  - 数据源：tw_revenue_monthly JOIN tw_remark_labels（键 code + sha1(TRIM(remark))[:16]），
    电子行业「细分」以 tp-console/company_segment_map.json 静态核验表为准；
  - 渲染为八.2 台湾外贸晴雨表末尾的可折叠 <details id="ea-tw-rev"> 补充块（不新增章节），
    收起时 summary 行仍可见关键计数（高频涨价标的 N 家 · 大陆命中 M 条 · 标注 K 期）；
  - 与东亚板块其余部分不同，本模块读库需用**原始连接**（哈希须按备注原文计算），
    输出侧自带全字段 HTML 转义（每处插值均 _html.escape），不依赖 _EscapedConn。

两大区块：
  ① 涨价 / 供需偏紧信号（按主线归组）：默认折叠为高信噪比主题栏（N/M 家 = 当月高频 /
     近 24 期曾出现信号），展开为精简明细表（含 24 期频次刻度条）；低频与上游承压收纳于底部折叠区。
  ② 当月中国大陆相关备注（全市场 36 行业，LLM 语义驱动）。
"""
import hashlib
import html as _html
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from tp import parse

_MAP_PATH = Path(__file__).resolve().parent.parent.parent / "company_segment_map.json"
_PLACEHOLDERS = {"", "-", "—", "無", "无", "不適用", "N/A", "n/a", "NA", "0"}
_PLACEHOLDER_TUPLE = tuple(sorted(_PLACEHOLDERS))
_PLACEHOLDER_SQL = ",".join("?" * len(_PLACEHOLDER_TUPLE))
_DEFAULT_CHINA_RE = "中國|大陸|上海|深圳|蘇州|昆山|雙十一|十一長假"
_SCAN_BACK_MONTHS = 35          # 面板扫描起点 = 目标期往前 35 个月（覆盖 24 期标注窗 + 余量）

# 折叠块样式：外层 .twrev-fold（醒目靛蓝边框+左侧色条+浅紫底，默认收起但下滑易一眼识别）
# + 作用域容器 .twrev（与控制台全局样式隔离，纯 CSS 零脚本）
TWREV_CSS = """
.twrev-fold{background:#fff;border:1.5px solid #818cf8;border-left:5px solid #4f46e5;border-radius:8px;
padding:0;margin:18px 0 10px;overflow:hidden;box-shadow:0 2px 6px rgba(79,70,229,.12)}
.twrev-fold[open]{border-color:#6366f1;box-shadow:0 3px 10px rgba(79,70,229,.16)}
.twrev-fold>summary{list-style:none;cursor:pointer;display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;
padding:11px 14px;font-size:.96em;background:linear-gradient(90deg,#eef2ff 0%,#f5f3ff 100%);
font-weight:700;color:#312e81}
.twrev-fold>summary:hover{background:#e0e7ff}
.twrev-fold>summary::-webkit-details-marker{display:none}
.twrev-fold[open]>summary{border-bottom:1.5px solid #c7d2fe;background:#eef2ff;color:#312e81}
.twrev-fold>summary .tr-caret{color:#4f46e5;font-size:.92em;display:inline-block;width:12px;transition:transform .15s}
.twrev-fold[open]>summary .tr-caret{color:#3730a3;transform:rotate(90deg)}
.twrev-fold .tr-pill{display:inline-block;background:#4f46e5;color:#fff;font-size:.74em;font-weight:700;
padding:2px 8px;border-radius:999px;letter-spacing:.02em;white-space:nowrap}
.twrev-fold .tr-title{color:#312e81;font-weight:800}
.twrev-fold .tr-meta{font-weight:600;color:#4338ca;font-size:.86em;font-variant-numeric:tabular-nums}
.twrev-fold .tr-unlbl{display:inline-block;background:#fef3c7;color:#92400e;border:1px solid #fcd34d;
font-size:.76em;font-weight:700;padding:1px 7px;border-radius:999px;white-space:nowrap}
.twrev-fold .tr-cta{margin-left:auto;background:#fff;color:#4f46e5;border:1px solid #c7d2fe;
border-radius:999px;padding:2px 9px;font-size:.78em;font-weight:700;white-space:nowrap}
.twrev-fold .tr-cta::after{content:"点击展开 ▾"}
.twrev-fold[open]>summary .tr-cta{background:#4f46e5;color:#fff;border-color:#4f46e5}
.twrev-fold[open]>summary .tr-cta::after{content:"收起 ▴"}
.twrev .tr-caret{color:#94a3b8;font-size:.8em;display:inline-block;width:12px;transition:transform .15s}
.twrev details.theme-row[open]>summary .tr-caret{color:#2563eb;transform:rotate(90deg)}
.twrev{padding:10px 12px 12px}
.twrev .sub-hd{font-size:.88em;font-weight:700;color:#0f172a;margin:10px 0 5px}
.twrev .theme-list{display:flex;flex-direction:column;gap:6px}
.twrev details.theme-row{background:#fff;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;margin:0;padding:0}
.twrev details.theme-row[open]{border-color:#93c5fd;box-shadow:0 1px 4px rgba(37,99,235,.08)}
.twrev details.theme-row>summary{list-style:none;cursor:pointer;display:flex;flex-wrap:wrap;align-items:center;
justify-content:space-between;gap:8px 12px;padding:8px 12px;font-size:.86em;background:#fff;font-weight:400}
.twrev details.theme-row>summary::-webkit-details-marker{display:none}
.twrev details.theme-row[open]>summary{background:#f8fafc;border-bottom:1px solid #e2e8f0}
.twrev .tr-left{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:220px}
.twrev .tr-name{font-weight:700;color:#0f172a;font-size:1.02em}
.twrev .tr-cnt{font-weight:700;color:#1e293b;background:#f1f5f9;padding:1px 7px;border-radius:999px;
font-size:.82em;font-variant-numeric:tabular-nums}
.twrev .tw-wrap{overflow-x:auto;background:#fff;border:1px solid #e2e8f0;border-radius:8px}
.twrev .tr-body .tw-wrap{border:none;border-radius:0}
.twrev table{border-collapse:collapse;width:100%;font-size:.82em}
.twrev th,.twrev td{padding:6px 8px;border-bottom:1px solid #f1f5f9;text-align:left;vertical-align:top}
.twrev tr:last-child td{border-bottom:none}
.twrev th{background:#f8fafc;color:#334155;font-weight:700;white-space:nowrap;border-bottom:1px solid #e2e8f0}
.twrev .num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.twrev .ctr{text-align:center;white-space:nowrap}
.twrev .nowrap{white-space:nowrap}
.twrev .pos{color:#059669}.twrev .neg{color:#dc2626}.twrev .muted{color:#64748b}
.twrev .pt-tight{display:inline-block;padding:1px 6px;border-radius:3px;font-size:.74em;font-weight:700;
background:#fef3c7;color:#b45309;white-space:nowrap}
.twrev .pt-cost{display:inline-block;padding:1px 6px;border-radius:3px;font-size:.74em;font-weight:700;
background:#e0f2fe;color:#0369a1;white-space:nowrap}
.twrev .pt-hurt{display:inline-block;padding:1px 6px;border-radius:3px;font-size:.74em;font-weight:700;
background:#fee2e2;color:#b91c1c;white-space:nowrap}
.twrev .seg-tag{display:inline-block;padding:1px 5px;border-radius:3px;font-size:.74em;
background:#f1f5f9;color:#334155;white-space:nowrap}
.twrev .sub-meta{display:block;font-size:.82em;color:#64748b;margin-top:1px;
font-variant-numeric:tabular-nums;white-space:nowrap}
.twrev .freq-wrap{display:inline-flex;flex-direction:column;align-items:center;gap:1px}
.twrev .freq-cell{display:inline-flex;align-items:center;gap:5px;white-space:nowrap;
font-variant-numeric:tabular-nums}
.twrev .freq-txt{font-weight:700;font-size:.93em;min-width:36px;text-align:right}
.twrev .fstrip{display:inline-flex;align-items:flex-end;gap:1px;height:12px}
.twrev .ft{width:2px;height:11px;border-radius:1px;background:#e2e8f0;display:inline-block}
.twrev .ft--on{background:#d97706}
.twrev .ft--cur{background:#2563eb}
.twrev .reason-cell{color:#1e293b;line-height:1.38;max-width:340px}
.twrev .rev-flag{color:#b45309;font-size:.78em;font-weight:700;margin-left:3px}
.twrev mark{background:#fde68a;color:#78350f;padding:0 2px;border-radius:2px;font-weight:700}
.twrev .dir-pos{background:#d1fae5;color:#047857;padding:1px 6px;border-radius:3px;
font-size:.74em;font-weight:700;white-space:nowrap}
.twrev .dir-neg{background:#fee2e2;color:#b91c1c;padding:1px 6px;border-radius:3px;
font-size:.74em;font-weight:700;white-space:nowrap}
.twrev .dir-neu{background:#e2e8f0;color:#475569;padding:1px 6px;border-radius:3px;
font-size:.74em;font-weight:700;white-space:nowrap}
.twrev .empty-tip{font-size:.8em;color:#64748b;padding:6px 0}
.twrev details.pu-fold{margin-top:8px;background:#fff;border:1px solid #e2e8f0;border-radius:8px;
padding:7px 11px;font-size:.8em;color:#475569}
.twrev details.pu-fold>div.tw-wrap{margin-top:8px}
.twrev details.pu-fold>summary{cursor:pointer;font-weight:700;color:#334155}
.twrev details.pu-fold[open]>summary{color:#2563eb;margin-bottom:6px}
.twrev .cny-banner{background:#fffbeb;border:1px solid #fde68a;border-left:4px solid #f59e0b;color:#92400e;
border-radius:6px;padding:7px 11px;font-size:.82em;margin:0 0 10px}
"""


def _remark_hash(text: str) -> str:
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:16]


def _fmt_pct(v, digits=1, signed=True):
    if v is None:
        return "—"
    return f"{v:+.{digits}f}%" if signed else f"{v:.{digits}f}%"


def _fmt_yi(v_thousand, signed=True, digits=1):
    if v_thousand is None:
        return "—"
    yi = v_thousand / 1e5
    return f"{yi:+.{digits}f}" if signed else f"{yi:.{digits}f}"


def _highlight_remark(text, pat_re):
    if not text or text == "-":
        return '<span class="muted">—</span>'
    parts, last = [], 0
    for m in pat_re.finditer(text):
        if m.start() > last:
            parts.append(_html.escape(text[last: m.start()]))
        parts.append(f"<mark>{_html.escape(m.group(0))}</mark>")
        last = m.end()
    if last < len(text):
        parts.append(_html.escape(text[last:]))
    return "".join(parts)


def _load_elec_segment_map(map_path=None):
    p = Path(map_path) if map_path else _MAP_PATH
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    segs = raw.get("segments", raw)
    out = {}
    for code, val in segs.items():
        if isinstance(val, dict):
            out[str(code).strip()] = str(val.get("segment", "")).strip()
        elif isinstance(val, str):
            out[str(code).strip()] = val.strip()
    return out


def compute_twse_llm_facts(conn, cfg, target_ym=None, segment_map=None):
    """原始连接只读扫描 → 侧写事实（哈希须按备注原文计算，不能用转义连接）。

    返回 None 表示无营收数据（空库/缺表，调用方整块跳过）；
    labels_missing=True 表示缺标注表（调用方渲染待标注提示）。
    """
    try:
        if not target_ym:
            target_ym = conn.execute("SELECT MAX(year_month) FROM tw_revenue_monthly").fetchone()[0]
    except sqlite3.OperationalError:
        return None
    if not target_ym:
        return None
    start_ym = parse.shift_ym(target_ym, -_SCAN_BACK_MONTHS)

    has_labels = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tw_remark_labels'").fetchone()
    if not has_labels:
        return {"target_ym": target_ym, "labels_missing": True}

    lbl_rows = conn.execute(
        "SELECT code, remark_hash, is_elec, is_noise, price_type, "
        "china_related, china_sentiment, reason_summary, needs_review "
        "FROM tw_remark_labels"
    ).fetchall()
    if not lbl_rows:
        return {"target_ym": target_ym, "labels_missing": True}
    label_map = {}
    for code, rh, is_elec, is_noise, pt, cn_rel, cn_sent, rsum, nrev in lbl_rows:
        label_map[(str(code).strip(), rh)] = {
            "is_elec": int(is_elec),
            "is_noise": int(is_noise),
            "price_type": pt,
            "china_related": int(cn_rel),
            "china_sentiment": cn_sent,
            "reason_summary": rsum or "",
            "needs_review": int(nrev),
        }

    # SQL 层先过滤空值/占位符备注（约跳过 75% 无备注行），大幅降低 36 期扫描内存与哈希开销
    cur = conn.execute(
        "SELECT code, name, industry, rev_current, rev_prev_year_month, "
        "mom_pct, yoy_pct, rev_cum, rev_cum_prev_year, cum_yoy_pct, remark, year_month "
        "FROM tw_revenue_monthly WHERE year_month BETWEEN ? AND ? "
        f"AND remark IS NOT NULL AND TRIM(remark) NOT IN ({_PLACEHOLDER_SQL}) "
        "ORDER BY year_month, code, COALESCE(rev_current, 0) DESC",
        (start_ym, target_ym, *_PLACEHOLDER_TUPLE),
    )
    raw_rows = cur.fetchall()

    try:
        cn_ent_re = re.compile(cfg.get("china_entity_regex") or _DEFAULT_CHINA_RE)
    except re.error:
        cn_ent_re = re.compile(_DEFAULT_CHINA_RE)
    cny_smooth = bool(cfg.get("cny_smoothing", True))
    is_cny_target = cny_smooth and (target_ym.endswith("-01") or target_ym.endswith("-02"))
    elec_seg_map = _load_elec_segment_map() if segment_map is None else segment_map

    labeled_yms_set = set()
    pu_months_by_code = defaultdict(set)
    pu_meta_by_code = {}
    pu_cur_rows = []
    hurt_cur_rows = []
    cn_cur_rows = []
    seen_cur_codes = set()       # 同一公司上柜转上市同月跨表出现时去重，防止当月计数重复或 N>M
    unlabeled_cur = 0
    matched_cur = 0

    for code, name, ind, rev, rev_py, mom, yoy, rev_c, rev_cpy, cum_yoy, rem, ym in raw_rows:
        code = str(code).strip()
        ind = ind or ""
        s_rem = (rem or "").strip()
        if s_rem in _PLACEHOLDERS:
            continue
        if ym == target_ym:
            if code in seen_cur_codes:
                continue
            seen_cur_codes.add(code)
        rh = _remark_hash(s_rem)
        lbl = label_map.get((code, rh))
        if lbl is None:
            if ym == target_ym:
                unlabeled_cur += 1
            continue

        labeled_yms_set.add(ym)
        if ym == target_ym:
            matched_cur += 1
        if lbl["is_noise"] == 1:
            continue

        pt = lbl["price_type"]
        seg = elec_seg_map.get(code, "") if lbl["is_elec"] == 1 else ind
        if pt in ("supply_tight", "cost_pass"):
            pu_months_by_code[code].add(ym)
            pu_meta_by_code[code] = {
                "is_elec": lbl["is_elec"],
                "segment": seg,
                "industry": ind,
            }

        if ym != target_ym:
            continue

        eff_rev = rev_c if (is_cny_target and rev_c is not None) else (rev or 0)
        eff_prev = rev_cpy if (is_cny_target and rev_cpy is not None) else (rev_py or 0)
        eff_yoy = cum_yoy if (is_cny_target and cum_yoy is not None) else yoy
        rev_delta = eff_rev - eff_prev

        rec = {
            "code": code,
            "name": name or "",
            "industry": ind,
            "is_elec": lbl["is_elec"],
            "price_type": pt,
            "segment": seg,
            "china_sentiment": lbl["china_sentiment"],
            "reason_summary": lbl["reason_summary"],
            "needs_review": lbl["needs_review"],
            "remark": s_rem,
            "eff_rev": eff_rev,
            "rev_delta": rev_delta,
            "mom": mom,
            "eff_yoy": eff_yoy,
        }
        if pt in ("supply_tight", "cost_pass"):
            pu_cur_rows.append(rec)
        elif pt == "hurt":
            hurt_cur_rows.append(rec)
        if lbl["china_related"] == 1:
            cn_cur_rows.append(rec)

    labeled_yms = sorted(labeled_yms_set)
    win24_yms = labeled_yms[-24:]
    win24_set = set(win24_yms)

    for r in pu_cur_rows:
        ms = sorted(m for m in pu_months_by_code[r["code"]] if m in win24_set)
        r["freq_24"] = len(ms)
        r["freq_24_months"] = ms

    def _sort_pu(rows):
        rows.sort(
            key=lambda r: (
                r["freq_24"],
                1 if r["price_type"] == "supply_tight" else 0,
                r["rev_delta"],
                r["eff_yoy"] if r["eff_yoy"] is not None else -1e9,
            ),
            reverse=True,
        )
        return rows

    pu_high_all = _sort_pu([r for r in pu_cur_rows if r["freq_24"] >= 3])
    pu_low_all = _sort_pu([r for r in pu_cur_rows if r["freq_24"] < 3])

    def _theme_name(is_elec, seg, ind):
        return (seg or ind or "未分类") if is_elec else (ind or "其他")

    # 主题分母按 (is_elec, tname) 严格隔离（防通信網路業内电信商 is_elec=0 与电子股 is_elec=1 混算分母 M）
    theme_universe = defaultdict(set)
    for code, months in pu_months_by_code.items():
        if not (months & win24_set):
            continue
        m = pu_meta_by_code[code]
        tname = _theme_name(m["is_elec"] == 1, m["segment"], m["industry"])
        theme_universe[(m["is_elec"], tname)].add(code)

    def _group_themes(rows, is_elec, universe):
        buckets = defaultdict(list)
        elec_key = 1 if is_elec else 0
        for r in rows:
            tname = _theme_name(is_elec, r["segment"], r["industry"])
            buckets[tname].append(r)
        groups = []
        for tname, rs in buckets.items():
            groups.append({
                "theme": tname,
                "rows": rs,
                "n": len(rs),
                "ever_n": len(universe.get((elec_key, tname)) or {r["code"] for r in rs}),
            })
        groups.sort(key=lambda g: (-g["n"], g["theme"]))
        return groups

    elec_themes = _group_themes([r for r in pu_high_all if r["is_elec"] == 1], is_elec=True, universe=theme_universe)
    nonelec_themes = _group_themes([r for r in pu_high_all if r["is_elec"] == 0], is_elec=False, universe=theme_universe)
    hurt_cur_rows.sort(key=lambda r: (r["is_elec"], r["rev_delta"]))
    cn_cur_rows.sort(key=lambda r: (abs(r["rev_delta"]), len(r["remark"])), reverse=True)

    return {
        "target_ym": target_ym,
        "labels_missing": False,
        "cny_active": is_cny_target,
        "win24_yms": win24_yms,
        "matched_cur": matched_cur,
        "unlabeled_cur": unlabeled_cur,
        "elec_themes": elec_themes,
        "nonelec_themes": nonelec_themes,
        "pu_high_cnt": len(pu_high_all),
        "pu_low_all": pu_low_all,
        "hurt_cur_rows": hurt_cur_rows,
        "cn_cur_rows": cn_cur_rows,
        "cn_cur_cnt": len(cn_cur_rows),
        "cn_ent_re": cn_ent_re,
    }


def _freq_sub_label(hit_months, win24_yms):
    if not hit_months:
        return ""
    hit_set = set(hit_months)
    streak = 0
    for m in reversed(win24_yms):
        if m in hit_set:
            streak += 1
        else:
            break
    if streak >= 2:
        return f"连{streak}期"
    if len(hit_months) >= 2:
        return f"{hit_months[0][2:]}~{hit_months[-1][2:]}"
    return hit_months[0][2:]


def _render_freq_strip(hit_months, win24_yms, target_ym):
    hit_set = set(hit_months)
    n_win = len(win24_yms)
    ticks = []
    for m in win24_yms:
        cls = ("ft ft--cur" if m == target_ym else "ft ft--on") if m in hit_set else "ft"
        ticks.append(f'<span class="{cls}"></span>')
    sub_lbl = _freq_sub_label(hit_months, win24_yms)
    sub_html = f'<span class="sub-meta">{_html.escape(sub_lbl)}</span>' if sub_lbl else ""
    return (
        '<span class="freq-wrap">'
        f'<span class="freq-cell"><span class="freq-txt">{len(hit_months)}/{n_win}</span>'
        f'<span class="fstrip">{"".join(ticks)}</span></span>'
        f'{sub_html}</span>'
    )


def _render_slim_table(rows, win24_yms, target_ym, cny_active, show_freq=True, show_seg=True):
    if not rows:
        return '<div class="empty-tip">无符合条件标的。</div>'
    rev_lbl = "累计" if cny_active else "营收"
    yoy_lbl = "累计YoY / 单月MoM" if cny_active else "YoY% / MoM%"
    seg_th = '<th>细分</th>' if show_seg else ""
    freq_th = f'<th class="ctr">近 {len(win24_yms)} 期频次</th>' if show_freq else ""
    parts = [
        '<div class="tw-wrap"><table><thead><tr>'
        f'<th>名称 / 代码</th>{seg_th}<th class="ctr">类型</th>{freq_th}'
        f'<th class="num">{yoy_lbl}</th><th>原因摘要</th>'
        '</tr></thead><tbody>'
    ]
    for r in rows:
        pt = r["price_type"]
        if pt == "supply_tight":
            pt_badge = '<span class="pt-tight">紧缺涨价</span>'
        elif pt == "cost_pass":
            pt_badge = '<span class="pt-cost">成本传导</span>'
        else:
            pt_badge = '<span class="pt-hurt">成本承压</span>'
        seg_val = r["segment"]
        seg_html = f'<span class="seg-tag">{_html.escape(seg_val)}</span>' if seg_val else '<span class="muted">—</span>'
        seg_td = f'<td>{seg_html}</td>' if show_seg else ""
        freq_td = f'<td class="ctr">{_render_freq_strip(r.get("freq_24_months", [target_ym]), win24_yms, target_ym)}</td>' if show_freq else ""
        y_cls = "pos" if (r["eff_yoy"] is not None and r["eff_yoy"] > 0) else ("neg" if (r["eff_yoy"] is not None and r["eff_yoy"] < 0) else "muted")
        d_cls = "pos" if r["rev_delta"] > 0 else ("neg" if r["rev_delta"] < 0 else "muted")
        rev_flag = ' <span class="rev-flag">待核</span>' if r.get("needs_review") else ""
        parts.append(
            f'<tr><td class="nowrap"><b>{_html.escape(r["name"])}</b> <span class="muted">{_html.escape(r["code"])}</span>'
            f'<span class="sub-meta">{rev_lbl} {_fmt_yi(r["eff_rev"], signed=False)}亿</span></td>'
            f'{seg_td}'
            f'<td class="ctr">{pt_badge}</td>'
            f'{freq_td}'
            f'<td class="num"><span class="{y_cls}">{_fmt_pct(r["eff_yoy"])}</span>'
            f' <span class="muted">/ {_fmt_pct(r["mom"])}</span>'
            f'<span class="sub-meta {d_cls}">同比Δ{_fmt_yi(r["rev_delta"])}亿</span></td>'
            f'<td class="reason-cell">{_html.escape(r["reason_summary"])}{rev_flag}</td></tr>'
        )
    parts.append('</tbody></table></div>')
    return "".join(parts)


def _render_theme_accordion(groups, win24_yms, target_ym, cny_active):
    if not groups:
        return '<div class="empty-tip">当月无符合条件主线。</div>'
    n_win = len(win24_yms)
    parts = ['<div class="theme-list">']
    for g in groups:
        cnt_label = f"{g['n']}/{g['ever_n']} 家"
        parts.append(
            '<details class="theme-row">'
            '<summary>'
            '<span class="tr-left">'
            '<span class="tr-caret">▸</span>'
            f'<span class="tr-name">{_html.escape(g["theme"])}</span>'
            f'<span class="tr-cnt" title="当月高频(近{n_win}期≥3次命中) / 近{n_win}期曾出现涨价·紧缺信号">{cnt_label}</span>'
            '</span>'
            '</summary>'
            f'<div class="tr-body">{_render_slim_table(g["rows"], win24_yms, target_ym, cny_active, show_seg=False)}</div>'
            '</details>'
        )
    parts.append('</div>')
    return "".join(parts)


def _render_cn_table(rows, cn_re, cny_active):
    if not rows:
        return '<div class="empty-tip">当月无符合条件的非噪音大陆关联备注。</div>'
    sent_map = {
        "pos": '<span class="dir-pos">正面</span>',
        "neg": '<span class="dir-neg">负面</span>',
        "neu": '<span class="dir-neu">中性</span>',
    }
    rev_lbl = "累计营收(亿)" if cny_active else "营收(亿)"
    yoy_lbl = "累计YoY%" if cny_active else "YoY%"
    parts = [
        '<div class="tw-wrap"><table><thead><tr>'
        f'<th>代码 / 名称</th><th>行业</th><th class="num">{rev_lbl}</th>'
        f'<th class="num">{yoy_lbl}</th><th class="ctr">倾向</th><th>原因摘要</th><th>完整备注原文</th>'
        '</tr></thead><tbody>'
    ]
    for r in rows:
        s_badge = sent_map.get(r["china_sentiment"], '<span class="dir-neu">中性</span>')
        y_cls = "pos" if (r["eff_yoy"] is not None and r["eff_yoy"] > 0) else ("neg" if (r["eff_yoy"] is not None and r["eff_yoy"] < 0) else "muted")
        parts.append(
            f'<tr><td class="nowrap"><b>{_html.escape(r["code"])}</b> {_html.escape(r["name"])}</td>'
            f'<td class="nowrap">{_html.escape(r["industry"])}</td>'
            f'<td class="num">{_fmt_yi(r["eff_rev"], signed=False)}</td>'
            f'<td class="num {y_cls}">{_fmt_pct(r["eff_yoy"])}</td>'
            f'<td class="ctr">{s_badge}</td>'
            f'<td class="reason-cell">{_html.escape(r["reason_summary"])}</td>'
            f'<td>{_highlight_remark(r["remark"], cn_re)}</td></tr>'
        )
    parts.append('</tbody></table></div>')
    return "".join(parts)


def _render_body(data):
    """折叠块内两区块（区块标题降为小标题，避免与控制台章节编号混淆）。"""
    ym = data["target_ym"]
    win24_yms = data["win24_yms"]
    n_win = len(win24_yms)
    cny_active = bool(data.get("cny_active", False))
    cn_re = data["cn_ent_re"]

    out = []
    unlbl_note = f' · 未标注 {data["unlabeled_cur"]} 条' if data["unlabeled_cur"] > 0 else ""
    out.append(f'<div class="sub-meta" style="margin:0 0 6px">LLM 标签驱动 · 已标注窗口 {n_win} 期 · 当月匹配 {data["matched_cur"]} 条{unlbl_note}</div>')
    if cny_active:
        out.append(
            '<div class="cny-banner">'
            '<b>1–2 月春节平滑口径：</b>当月营收金额、同比Δ与 YoY% 均按<b>累计口径</b>计算与展示；MoM% 仍为原始单月环比。'
            '</div>'
        )

    # ① 涨价 / 供需偏紧信号
    et, nt = data["elec_themes"], data["nonelec_themes"]
    out.append('<div class="sub-hd">① 涨价 / 供需偏紧信号 · 按精确细分归组</div>')
    out.append('<div class="sub-hd" style="font-size:.8em;color:#64748b">电子细分</div>')
    out.append(_render_theme_accordion(et, win24_yms, ym, cny_active))
    out.append('<div class="sub-hd" style="font-size:.8em;color:#64748b">非电子主线</div>')
    out.append(_render_theme_accordion(nt, win24_yms, ym, cny_active))

    pu_low = data["pu_low_all"]
    if pu_low:
        out.append(
            '<details class="pu-fold">'
            f'<summary>当月低频 / 新进（近 {n_win} 期 1–2 次，共 {len(pu_low)} 家）</summary>'
            f'{_render_slim_table(pu_low, win24_yms, ym, cny_active)}'
            '</details>'
        )
    hurts = data["hurt_cur_rows"]
    if hurts:
        out.append(
            '<details class="pu-fold">'
            f'<summary>当月上游承压（hurt，共 {len(hurts)} 家）</summary>'
            f'{_render_slim_table(hurts, win24_yms, ym, cny_active, show_freq=False)}'
            '</details>'
        )

    # ② 当月中国大陆相关备注
    out.append('<div class="sub-hd">② 当月中国大陆相关备注</div>')
    out.append(_render_cn_table(data["cn_cur_rows"], cn_re, cny_active))
    return "".join(out)


def render_fold_with_meta(conn, cfg):
    """八.2 台湾板块末尾的折叠补充块；返回 (HTML 片段列表, 机器可读摘要字典 | None)。"""
    conf = (cfg or {}).get("twse_console") or {}
    data = compute_twse_llm_facts(conn, conf)
    if data is None:
        return [], None
    ym = _html.escape(data["target_ym"])
    if data.get("labels_missing"):
        meta = {
            "target_ym": data["target_ym"],
            "labels_missing": True,
            "labeled_months": 0,
            "pu_high_cnt": 0,
            "cn_cur_cnt": 0,
            "matched_cur": 0,
            "unlabeled_cur": 0,
        }
        return [
            '<details id="ea-tw-rev" class="twrev-fold"><summary>'
            '<span class="tr-caret">▸</span>'
            '<span class="tr-pill">台股侧写</span>'
            '<span class="tr-title">台股月营收侧写（' + ym + '）</span>'
            '<span class="tr-unlbl">标注表缺失，待按规范回填 tw_remark_labels</span>'
            '<span class="tr-cta" aria-hidden="true"></span>'
            '</summary></details>'
        ], meta
    body = _render_body(data)
    unlbl_badge = (
        f'<span class="tr-unlbl">待标 {data["unlabeled_cur"]} 条</span>'
        if data["unlabeled_cur"] > 0
        else ""
    )
    meta = {
        "target_ym": data["target_ym"],
        "labels_missing": False,
        "labeled_months": len(data["win24_yms"]),
        "pu_high_cnt": data["pu_high_cnt"],
        "cn_cur_cnt": data["cn_cur_cnt"],
        "matched_cur": data["matched_cur"],
        "unlabeled_cur": data["unlabeled_cur"],
    }
    return [
        '<details id="ea-tw-rev" class="twrev-fold"><summary>'
        '<span class="tr-caret">▸</span>'
        '<span class="tr-pill">台股侧写</span>'
        '<span class="tr-title">台股月营收侧写（' + ym + '）</span>'
        f'<span class="tr-meta">高频涨价标的 {data["pu_high_cnt"]} 家 · 大陆命中 {data["cn_cur_cnt"]} 条 · 标注 {len(data["win24_yms"])} 期</span>'
        f'{unlbl_badge}'
        '<span class="tr-cta" aria-hidden="true"></span>'
        f'</summary><div class="twrev">{body}</div></details>'
    ], meta


def render_fold(conn, cfg):
    """八.2 台湾板块末尾的折叠补充块；空库/缺表返回 []（整块跳过，不影响其余章节）。"""
    frags, _ = render_fold_with_meta(conn, cfg)
    return frags
