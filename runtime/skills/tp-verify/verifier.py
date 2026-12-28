#!/usr/bin/env python3
"""tp-verify：跨模块确定性数据守门器（无网络、无模型密钥、零成本）。

职责边界（与 tp-extract 解耦）：
  - 公告文本的语义提取由独立技能 tp-extract（make daily 阶段）完成；
  - 本技能专注事后表内不变式与跨表对账守门，为控制台 §八 徽章与人工审计提供告警：
      * korea_flash：balance≈exp−imp（±150M）、同月 P1≤P2≤M、M 段 prelim↔final 漂移 >10%；
      * taiwan：partner_monthly ↔ tw_item Total（±1%，镜像 tw_verify）；
      * vietnam：vn_fast_monthly 表内 exp!=imp 与单月量级带 + vn_fast ↔ E01/E02 双边终值（±3%）；
      * korea_cross：flash(M,final) ↔ Σkcs_item lvl3 比率中位带（±2pp）、semis ↔ 44300（±5%）；
      * freight：BDI 日环比 |>15%| 跳变标记；
      * twse：近 6 期月营收 4 分片完整度与行数下限（≥1000）+ tw_remark_labels 枚举与跨字段不变式；
      * eia：周报库存/产量正值与量级带（防量级错 1000 倍）、库欣 < 同周商业原油、炼厂开工率 (0,105]、
        STEO 全球产需 [50,150] 百万桶/日、商业原油库存单周环比 |>15%| 跳变留痕。
      * oil_consensus：IEA OMR / OPEC MOMR 月报供需快照量级带、隐含平衡 = 供给 − 需求、证据句/摘要句
        须在留档原文命中；同一报告期三机构隐含平衡方向相反或极差 > 1.5 百万桶/日 → needs_review（口径差异留痕）。
  - 产出：cross_verify（+ korea_verify / tw_verify 控制台徽章镜像）与 reality_console/verify_report.json。
"""
import argparse
import datetime as _dtm
import json
from pathlib import Path
import re
import statistics
import sys
import time

_VERIFY_DIR = Path(__file__).resolve().parent
_RUNTIME_ROOT = _VERIFY_DIR.parent.parent
if str(_RUNTIME_ROOT) not in sys.path:
    sys.path.insert(0, str(_RUNTIME_ROOT))

from tp import db  # noqa: E402

_VERDICTS = ("verified", "corrected", "mismatch", "needs_review",
             "unverified", "none")


# ==================== 确定性守门 ====================

def _ok_kf(key, mirror):
    return {"module": "korea_flash", "item_key": key, "metric": "invariants",
            "db_value": "-", "verdict": "verified", "evidence": None,
            "mirror": mirror}


def _det_korea_flash(conn):
    """korea_flash 表内不变式：balance≈exp−imp、P1≤P2≤M、M段 prelim↔final 漂移 >10%。"""
    out = {}
    rows = conn.execute(
        "SELECT period, seg, basis, exp_usd, imp_usd, balance_usd FROM korea_flash"
    ).fetchall()
    by_month_basis = {}
    by_month_m = {}
    for period, seg, basis, exp, imp, bal in rows:
        key = f"{period}|{seg}|{basis}"
        mirror = ("korea_verify", ("period", "seg", "basis"), (period, seg, basis))
        if bal is not None and exp is not None and imp is not None and abs(bal - (exp - imp)) > 150.0:
            expected = exp - imp
            out[key] = {
                "module": "korea_flash", "item_key": key, "metric": "balance",
                "db_value": f"{bal:.0f}", "verdict": "mismatch",
                "evidence": (f"不变式 exp−imp={expected:,.0f} 与存储 balance"
                             f"={bal:,.0f} 差 {abs(bal - expected):,.0f}(>150)"),
                "mirror": mirror,
            }
        else:
            out.setdefault(key, _ok_kf(key, mirror))
        by_month_basis.setdefault((period[:7], basis), {})[seg] = exp
        if seg == "M":
            by_month_m.setdefault(period[:7], {})[basis] = (exp, imp)

    for (ym, basis), segs in by_month_basis.items():
        vals = {s: segs.get(s) for s in ("P1", "P2", "M")}
        if all(v is not None for v in vals.values()) and not (
                vals["P1"] <= vals["P2"] + 150.0 <= vals["M"] + 300.0):
            key = f"{ym}-monotonic|{basis}"
            out[key] = {
                "module": "korea_flash", "item_key": key, "metric": "monotonic",
                "db_value": "/".join(f"{vals[s]:.0f}" for s in ("P1", "P2", "M")),
                "verdict": "needs_review",
                "evidence": "同月 P1≤P2≤M 单调性被破坏",
                "mirror": None,
            }

    for ym, bases in by_month_m.items():
        if "prelim" not in bases or "final" not in bases:
            continue
        pe, pi = bases["prelim"]
        fe, fi = bases["final"]
        drifts = []
        if pe and fe and abs(pe - fe) / fe > 0.10:
            drifts.append(f"exp prelim={pe:.0f} vs final={fe:.0f}")
        if pi and fi and abs(pi - fi) / fi > 0.10:
            drifts.append(f"imp prelim={pi:.0f} vs final={fi:.0f}")
        if drifts:
            key = f"{ym}-drift"
            out[key] = {
                "module": "korea_flash", "item_key": key, "metric": "prelim_vs_final",
                "db_value": f"{pe or 0:.0f}/{fe or 0:.0f}", "verdict": "needs_review",
                "evidence": "M 段暂/确漂移超 10%: " + ", ".join(drifts),
                "mirror": None,
            }
    return out


def _det_taiwan(conn):
    """TW partner_monthly ↔ tw_item Total 对账（镜像 tw_verify）。"""
    out = {}
    for d, et, tot in conn.execute(
            """SELECT p.date, p.exp_total, t.value_usd FROM partner_monthly p
               JOIN tw_item t ON t.month=p.date AND t.flow='X' AND t.item='Total'
               WHERE p.country='TW' ORDER BY p.date"""):
        r = (tot / 1e6) / et if et else None
        out[d] = {
            "module": "taiwan", "item_key": d, "metric": "exp_vs_tw_item",
            "db_value": f"{et:,.0f}",
            "verdict": "verified" if (r and abs(r - 1) <= 0.01) else "mismatch",
            "evidence": (f"tw_item Total={tot / 1e6:,.0f}M 比率 {r:.4f}"
                         if r else "exp_total 缺失"),
            "mirror": ("tw_verify", ("date",), (d,)),
        }
    return out


def _det_vietnam(conn):
    """vn_fast 表内不变式（exp!=imp / 量级带）+ vn_fast ↔ E01/E02 双边终值对账（±3%）。"""
    out = {}
    for month, eb, ib, pe, pi, extra in conn.execute(
            """SELECT v.month, v.exp_b, v.imp_b, p.exp_total, p.imp_total, p.extra
               FROM vn_fast_monthly v
               LEFT JOIN partner_monthly p ON p.country='VN' AND p.date=v.month
               ORDER BY v.month"""):
        issues = []
        if eb is not None and ib is not None and abs(eb - ib) < 1e-4:
            issues.append(f"出口与进口完全相等({eb:.2f}B)，疑似同句串读")
        if eb is not None and not (10.0 <= eb <= 95.0):
            issues.append(f"单月出口 {eb:.2f}B 超出合理区间")
        if ib is not None and not (10.0 <= ib <= 95.0):
            issues.append(f"单月进口 {ib:.2f}B 超出合理区间")

        try:
            basis = (json.loads(extra or "{}")).get("basis")
        except ValueError:
            basis = None
        final_note = None
        if basis != "fast":
            if pe and eb:
                re_ = (pe / 1000.0) / eb
                if abs(re_ - 1) > 0.03:
                    issues.append(f"E01 终值={pe / 1000.0:.2f}B vs 快报 {eb:.2f}B(比率 {re_:.4f})")
                else:
                    final_note = f"E01 终值={pe / 1000.0:.2f}B 比率 {re_:.4f}"
            if pi and ib:
                ri_ = (pi / 1000.0) / ib
                if abs(ri_ - 1) > 0.03:
                    issues.append(f"E02 终值={pi / 1000.0:.2f}B vs 快报 {ib:.2f}B(比率 {ri_:.4f})")

        if issues:
            out[month] = {
                "module": "vietnam", "item_key": month, "metric": "vn_fast_gate",
                "db_value": f"{eb or 0:.2f}/{ib or 0:.2f}B", "verdict": "mismatch",
                "evidence": "; ".join(issues)[:500], "mirror": None,
            }
        elif final_note:
            out[month] = {
                "module": "vietnam", "item_key": month, "metric": "fast_vs_final",
                "db_value": f"{eb:.2f}B", "verdict": "verified",
                "evidence": final_note, "mirror": None,
            }
    return out


def _det_korea_cross(conn):
    """flash(M,final)↔Σkcs_item lvl3 比率带 + semis↔44300。"""
    out = {}
    ratios = {}
    for period, exp, s in conn.execute(
            """SELECT f.period, f.exp_usd, k.s FROM korea_flash f
               JOIN (SELECT month, SUM(usd) s FROM korea_kcs_item
                     WHERE flow='X' AND lvl=3 GROUP BY month) k
                 ON k.month=substr(f.period,1,7)
               WHERE f.seg='M' AND f.basis='final'"""):
        if exp:
            ratios[period] = (s / 1e6) / exp
    if len(ratios) >= 6:
        med = statistics.median(ratios.values())
        for period, r in ratios.items():
            if abs(r - med) > 0.02:
                out[f"L3ratio|{period}"] = {
                    "module": "korea_flash", "item_key": f"L3ratio|{period}",
                    "metric": "vs_kcs_l3", "db_value": f"{r:.4f}",
                    "verdict": "needs_review",
                    "evidence": f"성질별 L3 覆盖率 {r:.4f} 偏离历史中位 {med:.4f}",
                    "mirror": None,
                }
    for period, sem, usd in conn.execute(
            """SELECT f.period, f.semis_usd, i.usd FROM korea_flash f
               JOIN korea_kcs_item i ON i.month=substr(f.period,1,7)
                 AND i.flow='X' AND i.code='44300'
               WHERE f.seg='M' AND f.basis='final' AND f.semis_usd IS NOT NULL"""):
        r = (usd / 1e6) / sem
        out[f"semis|{period}"] = {
            "module": "korea_flash", "item_key": f"semis|{period}",
            "metric": "semis_vs_44300", "db_value": f"{sem:,.0f}",
            "verdict": "verified" if abs(r - 1) <= 0.05 else "mismatch",
            "evidence": f"kcs 44300={usd / 1e6:,.0f}M 比率 {r:.4f}",
            "mirror": None,
        }
    return out


def _det_freight(conn):
    """BDI 日环比 |>15%| 跳变标记。"""
    out = {}
    prev_d = prev_v = None
    for d, v in conn.execute(
            "SELECT date, value FROM freight_daily WHERE index_id='BDI'"
            " AND value IS NOT NULL ORDER BY date"):
        if prev_v and abs(v / prev_v - 1) > 0.15:
            out[f"BDI|{d}"] = {
                "module": "freight", "item_key": f"BDI|{d}",
                "metric": "day_jump", "db_value": f"{v:.0f}",
                "verdict": "mismatch",
                "evidence": f"日环比 {100 * (v / prev_v - 1):+.1f}%({prev_d} {prev_v:.0f}→{d} {v:.0f})",
                "mirror": None,
            }
        prev_d, prev_v = d, v
    return out


def _det_twse(conn):
    """台股 TWSE 近 6 期月营收 4 分片完整度（≥1000 家）+ tw_remark_labels 枚举与跨字段不变式守门。"""
    out = {}
    rev_rows = conn.execute(
        "SELECT year_month, COUNT(*) AS n_rows, "
        "COUNT(DISTINCT market || '|' || registration) AS n_slices "
        "FROM tw_revenue_monthly "
        "GROUP BY year_month ORDER BY year_month DESC LIMIT 6"
    ).fetchall()
    for ym, n_rows, n_slices in rev_rows:
        ok = (n_slices == 4 and n_rows >= 1000)
        out[f"rev|{ym}"] = {
            "module": "twse",
            "item_key": f"rev|{ym}",
            "metric": "month_completeness",
            "db_value": f"{n_rows} ({n_slices}/4)",
            "verdict": "verified" if ok else "mismatch",
            "evidence": (
                f"4/4 分片完整，共 {n_rows} 行"
                if ok else f"仅 {n_slices}/4 分片、{n_rows} 行(<1000)，疑缺页或采集不全"
            ),
            "mirror": None,
        }

    lbl_stat = conn.execute(
        "SELECT COUNT(*), SUM(COALESCE(needs_review, 0)) FROM tw_remark_labels"
    ).fetchone()
    total_lbl = int((lbl_stat[0] or 0) if lbl_stat else 0)
    if total_lbl > 0:
        bad_rows = conn.execute(
            "SELECT id FROM tw_remark_labels WHERE "
            "price_type NOT IN ('supply_tight', 'cost_pass', 'mix_shift', 'hurt', 'none') "
            "OR china_sentiment NOT IN ('pos', 'neu', 'neg', 'none') "
            "OR is_noise NOT IN (0, 1) OR is_elec NOT IN (0, 1) "
            "OR china_related NOT IN (0, 1) OR needs_review NOT IN (0, 1) "
            "OR (china_related = 0 AND china_sentiment != 'none') "
            "OR (china_related = 1 AND china_sentiment = 'none') "
            "ORDER BY id LIMIT 10"
        ).fetchall()
        if bad_rows:
            bad_cnt = conn.execute(
                "SELECT COUNT(*) FROM tw_remark_labels WHERE "
                "price_type NOT IN ('supply_tight', 'cost_pass', 'mix_shift', 'hurt', 'none') "
                "OR china_sentiment NOT IN ('pos', 'neu', 'neg', 'none') "
                "OR is_noise NOT IN (0, 1) OR is_elec NOT IN (0, 1) "
                "OR china_related NOT IN (0, 1) OR needs_review NOT IN (0, 1) "
                "OR (china_related = 0 AND china_sentiment != 'none') "
                "OR (china_related = 1 AND china_sentiment = 'none')"
            ).fetchone()[0]
            sample = ", ".join(str(r[0]) for r in bad_rows[:5])
            out["labels|invariants"] = {
                "module": "twse",
                "item_key": "labels|invariants",
                "metric": "label_invariants",
                "db_value": f"{bad_cnt}/{total_lbl}",
                "verdict": "mismatch",
                "evidence": f"发现 {bad_cnt} 条违反枚举/跨字段不变式（示例: {sample}）",
                "mirror": None,
            }
        else:
            n_nr = int((lbl_stat[1] or 0) if lbl_stat else 0)
            out["labels|invariants"] = {
                "module": "twse",
                "item_key": "labels|invariants",
                "metric": "label_invariants",
                "db_value": str(total_lbl),
                "verdict": "verified",
                "evidence": f"全表 {total_lbl} 条标签不变式全通过（待核 {n_nr} 条）",
                "mirror": None,
            }
    return out


# EIA 周报量级带(下限, 上限):单位千桶(天然气 Bcf、产量千桶/日);史界留宽余量,专防量级错 1000 倍与符号翻转
_EIA_STOCK_BANDS = (
    ("WCESTUS1", "商业原油库存(剔 SPR)", 300000.0, 700000.0),
    ("WCSSTUS1", "战略石油储备(SPR)", 100000.0, 800000.0),
    ("W_EPC0_SAX_YCUOK_MBBL", "库欣原油库存", 0.0, 80000.0),
    ("WGTSTUS1", "车用汽油库存", 50000.0, 350000.0),
    ("WDISTUS1", "馏分油库存", 20000.0, 250000.0),
    ("NW2_EPG0_SWO_R48_BCF", "天然气储库(Lower 48)", 500.0, 5000.0),
    ("WCRFPUS2", "美国原油产量", 2000.0, 20000.0),
    ("WCRIMUS2", "美国原油进口", 1000.0, 15000.0),
)
_EIA_STEO_BANDS = (
    ("PAPR_WORLD", "全球液态燃料产量", 50.0, 150.0),
    ("PATC_WORLD", "全球液态燃料消费", 50.0, 150.0),
    ("COPR_OPEC", "OPEC 原油产量", 15.0, 45.0),
    ("COPS_OPEC", "OPEC 剩余产能", 0.0, 15.0),
    ("PAPR_NONOPEC", "非 OPEC 液态燃料产量", 40.0, 110.0),
)


def _eia_series(conn, sid):
    """周报序列 [(ISO 周五, 值)] 升序;只收严格 10 位 ISO 日期行(残缺/投毒日期不参与守门)。"""
    out = []
    for d, v in conn.execute(
            "SELECT week_end, value FROM eia_weekly WHERE series_id=? AND value IS NOT NULL "
            "ORDER BY week_end", (sid,)):
        d = str(d)
        try:
            if len(d) != 10:
                continue
            _dtm.date.fromisoformat(d)
            out.append((d, float(v)))
        except (ValueError, TypeError):
            continue
    return out


def _det_eia(conn):
    """EIA 守门:周报库存/产量正值与量级带 + 库欣 < 同周商业原油 + 炼厂开工率 (0,105]
    + STEO 全球产需量级带 [50,150] + 商业原油库存单周环比 |>15%| 跳变留痕(needs_review)。"""
    out = {}
    series = {}
    issues = []
    for sid, name, lo, hi in _EIA_STOCK_BANDS:
        rows = _eia_series(conn, sid)
        if not rows:
            continue
        series[sid] = dict(rows)
        wk, v = rows[-1]
        if not (lo <= v <= hi):
            issues.append(f"{name} {wk}={v:,.0f} 越出 [{lo:,.0f},{hi:,.0f}]")
    crude = series.get("WCESTUS1") or {}
    cushing = series.get("W_EPC0_SAX_YCUOK_MBBL") or {}
    bad_cush = sorted(w for w, cv in cushing.items() if w in crude and cv >= crude[w])
    if bad_cush:
        issues.append(f"库欣 ≥ 同周商业原油 共 {len(bad_cush)} 周(如 {bad_cush[0]})")
    if crude:
        wk_ref = max(crude)
        out["stocks|latest"] = {
            "module": "eia", "item_key": "stocks|latest", "metric": "physical_bands",
            "db_value": f"{crude[wk_ref]:,.0f}@{wk_ref}",
            "verdict": "mismatch" if issues else "verified",
            "evidence": "; ".join(issues)[:500] if issues else
            f"{len(series)} 条库存/产量序列最新值为正且在量级带内,库欣 < 商业原油(至 {wk_ref})",
            "mirror": None,
        }
    util = _eia_series(conn, "WPULEUS3")
    if util:
        wk, v = util[-1]
        # 硬不变式 (0,105] 违背 → mismatch;落在 (0,40) 虽合法但史所未见(疫期谷值亦 >65%)→ 疑小数错位,留痕复核
        verdict = ("mismatch" if not (0 < v <= 105.0)
                   else "needs_review" if v < 40.0 else "verified")
        out["refinery|latest"] = {
            "module": "eia", "item_key": "refinery|latest", "metric": "utilization_range",
            "db_value": f"{v:.1f}%@{wk}", "verdict": verdict,
            "evidence": (f"炼厂开工率 {v:.1f}% 在 (0,105] 内" if verdict == "verified"
                         else f"炼厂开工率 {v:.1f}% 越出 (0,105]" if verdict == "mismatch"
                         else f"炼厂开工率 {v:.1f}% 低于 40%,疑小数/百分数错位(如 0.969 应为 96.9)"),
            "mirror": None,
        }
    prev_d = prev_v = None
    for d, v in sorted(crude.items()):
        if prev_v and abs(v / prev_v - 1) > 0.15:
            out[f"crude_jump|{d}"] = {
                "module": "eia", "item_key": f"crude_jump|{d}", "metric": "week_jump",
                "db_value": f"{v:,.0f}", "verdict": "needs_review",
                "evidence": (f"商业原油库存周环比 {100 * (v / prev_v - 1):+.1f}%"
                             f"({prev_d} {prev_v:,.0f}→{d} {v:,.0f}),疑缺周错位/上游修订"),
                "mirror": None,
            }
        prev_d, prev_v = d, v
    for sid, name, lo, hi in _EIA_STEO_BANDS:
        rows = conn.execute(
            "SELECT period, value FROM eia_steo WHERE series_id=? AND value IS NOT NULL ORDER BY period",
            (sid,)).fetchall()
        if not rows:
            continue
        bad = [f"{p}={v:.1f}" for p, v in rows if not (lo <= v <= hi)]
        last_p, last_v = rows[-1]
        out[f"steo|{sid}"] = {
            "module": "eia", "item_key": f"steo|{sid}", "metric": "magnitude_band",
            "db_value": f"{last_v:.2f}@{last_p}", "verdict": "mismatch" if bad else "verified",
            "evidence": (f"{name} {len(bad)}/{len(rows)} 期越出 [{lo:.0f},{hi:.0f}] 百万桶/日(如 {'; '.join(bad[:3])})"
                         if bad else f"{name} 全部 {len(rows)} 期在 [{lo:.0f},{hi:.0f}] 百万桶/日内"),
            "mirror": None,
        }
    return out


_OIL_LEVEL_BAND = (50.0, 150.0)      # 全球石油供给/需求年均(百万桶/日)合理带
_OIL_CHG_BAND = (-15.0, 15.0)        # 同比变化量合理带
_OIL_DIVERGE = 1.5                   # 三机构隐含平衡极差告警阈值(百万桶/日)
_OIL_SOURCES = {"iea_omr": "IEA OMR", "opec_momr": "OPEC MOMR"}
_MONTH_KEY_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_YEAR_KEY_RE = re.compile(r"^\d{4}$")


def _ws(text):
    """空白折叠(与 tp-extract 原文摘录/证据句的落库口径一致)。"""
    return " ".join((text or "").split())


def _eia_annual_balance(conn, year):
    """EIA STEO 某年隐含平衡(产量年均 − 消费年均，各须 12 个月齐全；缺月不出数)。"""
    means = {}
    for sid in ("PAPR_WORLD", "PATC_WORLD"):
        rows = conn.execute(
            "SELECT period, value FROM eia_steo WHERE series_id=? AND substr(period,1,4)=?"
            " AND value IS NOT NULL", (sid, str(year))).fetchall()
        ok = (len(rows) == 12 and len({p for p, _v in rows if _MONTH_KEY_RE.match(str(p))}) == 12)
        means[sid] = (sum(float(v) for _p, v in rows) / 12.0) if ok else None
    p, c = means["PAPR_WORLD"], means["PATC_WORLD"]
    return (p - c) if (p is not None and c is not None) else None


def _det_oil_consensus(conn):
    """IEA/OPEC 月报供需快照守门 + 三机构对照。

    快照行：供需/同比量级带、隐含平衡 = 供给 − 需求、证据句与摘要句须在留档原文命中(空白折叠后字面)；
    跨机构：同一报告期三家的隐含平衡符号相反或极差 > 1.5 百万桶/日 → needs_review(口径差异留痕，非故障)。
    """
    out = {}
    latest, recs = {}, {}
    for r in conn.execute(
            "SELECT source, report_month, period, supply_mmbd, demand_mmbd, balance_mmbd,"
            " demand_chg_yoy_mmbd, supply_chg_yoy_mmbd, key_note, evidence_quote"
            " FROM oil_balance_snapshot").fetchall():
        src, month, period = str(r[0]), str(r[1]), str(r[2])
        if src not in _OIL_SOURCES or not _MONTH_KEY_RE.match(month) or not _YEAR_KEY_RE.match(period):
            continue
        if src not in latest or month > latest[src]:
            latest[src] = month
        recs[(src, month, period)] = r

    def _f(x):
        try:
            f = float(x)
        except (TypeError, ValueError):
            return None
        return f if f == f else None

    balances = {}
    for src, month in sorted(latest.items()):
        issues = []
        for (s, m, p), r in sorted(recs.items()):
            if s != src or m != month:
                continue
            supply, demand, bal = _f(r[3]), _f(r[4]), _f(r[5])
            dchg, schg = _f(r[6]), _f(r[7])
            for name, v, band in (("供给", supply, _OIL_LEVEL_BAND), ("需求", demand, _OIL_LEVEL_BAND),
                                  ("需求同比变化", dchg, _OIL_CHG_BAND), ("供给同比变化", schg, _OIL_CHG_BAND)):
                if v is not None and not (band[0] <= v <= band[1]):
                    issues.append(f"{p} 年{name} {v:g} 越出 [{band[0]:g},{band[1]:g}]")
            if bal is not None and (supply is None or demand is None or abs(bal - (supply - demand)) > 1e-6):
                issues.append(f"{p} 年隐含平衡 {bal:g} ≠ 供给 − 需求")
            arch = conn.execute(
                "SELECT content, raw_content FROM text_archive WHERE source=? AND item_key=?",
                (src, month)).fetchone()
            text = _ws(arch[0] or arch[1]) if arch else ""
            ev, note = _ws(r[9]), _ws(r[8])
            if not ev:
                issues.append(f"{p} 年证据句为空")
            elif text and ev not in text:
                issues.append(f"{p} 年证据句未在留档原文命中")
            if note and text and note not in text:
                issues.append(f"{p} 年摘要句未在留档原文命中")
            if bal is not None:
                balances.setdefault(p, {})[_OIL_SOURCES[src]] = bal
        if issues:
            out[f"{src}|{month}"] = {
                "module": "oil_consensus", "item_key": f"{src}|{month}", "metric": "magnitude_and_evidence",
                "db_value": month, "verdict": "mismatch",
                "evidence": "; ".join(issues)[:500], "mirror": None,
            }
        else:
            out[f"{src}|{month}"] = {
                "module": "oil_consensus", "item_key": f"{src}|{month}", "metric": "magnitude_and_evidence",
                "db_value": month, "verdict": "verified",
                "evidence": f"{_OIL_SOURCES[src]} {month} 期快照量级、平衡恒等式与证据句全部通过", "mirror": None,
            }

    for period in sorted(balances):
        eia = _eia_annual_balance(conn, int(period))
        vals = {"EIA STEO": eia} if eia is not None else {}    # 展示序固定：EIA 在前，其后 IEA / OPEC
        vals.update(balances[period])
        shown = "、".join(f"{k} {v:+.2f}" for k, v in vals.items())
        if len(vals) < 2:
            continue
        have = list(vals.values())
        opposite = min(have) < 0 < max(have)
        spread = max(have) - min(have)
        flag = opposite or spread > _OIL_DIVERGE
        out[f"consensus|{period}"] = {
            "module": "oil_consensus", "item_key": f"consensus|{period}", "metric": "cross_institution",
            "db_value": f"{spread:.2f}",
            "verdict": "needs_review" if flag else "verified",
            "evidence": ((f"{period} 年三机构隐含平衡{'方向相反' if opposite else f'极差 {spread:.2f} > {_OIL_DIVERGE:g}'}"
                          f"(口径差异留痕): {shown}")
                         if flag else f"{period} 年三机构隐含平衡极差 {spread:.2f}(≤{_OIL_DIVERGE:g}): {shown}"),
            "mirror": None,
        }
    return out


def _det_jodi(conn):
    """JODI-Oil 确定性守门：严防 CONVBBL 密度因子混入、校验 CLOSTLV(KBBL) 与中国隐含流向(KBD)物理带。"""
    out = {}
    rows = conn.execute(
        "SELECT ref_area, flow, period, value, unit FROM jodi_stocks WHERE value IS NOT NULL"
    ).fetchall()
    if not rows:
        return out
    issues = []
    latest_p = ""
    for area, flow, p, v, unit in rows:
        p = str(p)
        if _MONTH_KEY_RE.match(p) and p > latest_p:
            latest_p = p
        u = str(unit or "")
        if u == "CONVBBL":
            issues.append(f"混入密度因子 CONVBBL({area}/{flow}/{p}={v:g})")
            continue
        if flow == "CLOSTLV":
            if u != "KBBL":
                issues.append(f"库存单位漂移 {area}/{p}: {u}(预期 KBBL)")
            elif not (0.0 < float(v) <= 3_000_000.0):
                issues.append(f"库存越带 {area}/{p}={float(v):,.0f} KBBL")
        elif flow in ("INDPROD", "TOTIMPSB", "REFINOBS"):
            if u != "KBD":
                issues.append(f"流向单位漂移 {area}/{flow}/{p}: {u}(预期 KBD)")
            elif not (0.0 <= float(v) <= 30_000.0):
                issues.append(f"流向越带 {area}/{flow}/{p}={float(v):,.0f} KBD")
    out["stocks|latest"] = {
        "module": "jodi", "item_key": "stocks|latest", "metric": "unit_and_magnitude",
        "db_value": f"{len(rows)}行@{latest_p or '—'}",
        "verdict": "mismatch" if issues else "verified",
        "evidence": "; ".join(issues[:6])[:500] if issues else
        f"JODI {len(rows)} 行单位口径(KBBL/KBD)与物理量级带全部通过(无 CONVBBL 混入,至 {latest_p or '—'})",
        "mirror": None,
    }
    return out


_PAJ_BANDS = (
    ("CRUDE_STOCK_KL", "原油周末库存", 1_000_000.0, 50_000_000.0),
    ("SEMI_STOCK_KL", "半制品+装置原料库存", 500_000.0, 30_000_000.0),
    ("CRUDE_RUNS_KL", "周间原油处理量", 500_000.0, 15_000_000.0),
)


def _det_paj(conn):
    """PAJ 日本石連週報守门：校验 kl 量级带（防单位错 1000 倍）与常压蒸馏实稼働率 (0,110]。"""
    out = {}
    issues = []
    latest_wk = ""
    n_seen = 0
    for sid, name, lo, hi in _PAJ_BANDS:
        row = conn.execute(
            "SELECT week_end, value FROM paj_weekly WHERE series_id=? AND value IS NOT NULL "
            "ORDER BY week_end DESC LIMIT 1", (sid,)
        ).fetchone()
        if not row:
            continue
        n_seen += 1
        wk, v = str(row[0]), float(row[1])
        if wk > latest_wk:
            latest_wk = wk
        if not (lo <= v <= hi):
            issues.append(f"{name} {wk}={v:,.0f} kl 越出 [{lo:,.0f},{hi:,.0f}]")
    if n_seen:
        out["stocks|latest"] = {
            "module": "paj", "item_key": "stocks|latest", "metric": "physical_bands",
            "db_value": f"{n_seen}序列@{latest_wk}",
            "verdict": "mismatch" if issues else "verified",
            "evidence": "; ".join(issues)[:500] if issues else
            f"PAJ {n_seen} 条 kl 序列最新值在合理物理量级带内(至 {latest_wk})",
            "mirror": None,
        }
    u_row = conn.execute(
        "SELECT week_end, value FROM paj_weekly WHERE series_id='REFINERY_UTIL_PCT' "
        "AND value IS NOT NULL ORDER BY week_end DESC LIMIT 1"
    ).fetchone()
    if u_row:
        wk, v = str(u_row[0]), float(u_row[1])
        verdict = ("mismatch" if not (0.0 < v <= 110.0)
                   else "needs_review" if v < 40.0 else "verified")
        out["refinery|latest"] = {
            "module": "paj", "item_key": "refinery|latest", "metric": "utilization_range",
            "db_value": f"{v:.1f}%@{wk}", "verdict": verdict,
            "evidence": (f"日本常压蒸馏实稼働率 {v:.1f}% 在 (0,110] 内" if verdict == "verified"
                         else f"日本常压蒸馏实稼働率 {v:.1f}% 越出 (0,110]" if verdict == "mismatch"
                         else f"日本常压蒸馏实稼働率 {v:.1f}% 低于 40%,疑小数/解析错位"),
            "mirror": None,
        }
    return out


_OILCURVE_PRICE_BAND = (10.0, 300.0)
_OILCURVE_ADJ_JUMP = 25.0


def _det_oilcurve(conn):
    """原油期货分月合约守门：校验最新行情日价格带 (10,300) $/桶 与相邻月异常跳变(>25 $/桶)。"""
    out = {}
    row_max = conn.execute("SELECT MAX(date) FROM oil_curve_daily WHERE price IS NOT NULL").fetchone()
    latest = str(row_max[0]) if (row_max and row_max[0]) else ""
    if not latest:
        return out
    rows = conn.execute(
        "SELECT product, month, price FROM oil_curve_daily WHERE date=? AND price IS NOT NULL "
        "ORDER BY product, month", (latest,)
    ).fetchall()
    if not rows:
        return out
    by_prod = {}
    bad_price, jumps = [], []
    for prod, m, p in rows:
        prod, m, p = str(prod), str(m), float(p)
        by_prod.setdefault(prod, []).append((m, p))
        if not (_OILCURVE_PRICE_BAND[0] <= p <= _OILCURVE_PRICE_BAND[1]):
            bad_price.append(f"{prod}/{m}={p:g}")
    for prod, pts in sorted(by_prod.items()):
        for (m0, p0), (m1, p1) in zip(pts, pts[1:]):
            if abs(p1 - p0) > _OILCURVE_ADJ_JUMP:
                jumps.append(f"{prod} {m0}→{m1} Δ={p1 - p0:+.2f}$")
    verdict = "mismatch" if bad_price else ("needs_review" if jumps else "verified")
    ev = (f"期货价格越带 [{_OILCURVE_PRICE_BAND[0]:g},{_OILCURVE_PRICE_BAND[1]:g}]: {'; '.join(bad_price[:5])}"
          if bad_price else
          f"相邻合约月价差异常(>{_OILCURVE_ADJ_JUMP:g}$): {'; '.join(jumps[:5])}"
          if jumps else
          f"行情日 {latest} 共 {len(rows)} 份布伦特/WTI 合约价格与曲线连续性正常")
    out["curve|latest"] = {
        "module": "oilcurve", "item_key": "curve|latest", "metric": "price_and_continuity",
        "db_value": f"{len(rows)}合约@{latest}", "verdict": verdict,
        "evidence": ev[:500], "mirror": None,
    }
    return out


DET_CHECKS = {
    "korea_flash": _det_korea_flash,
    "taiwan": _det_taiwan,
    "vietnam": _det_vietnam,
    "korea_cross": _det_korea_cross,
    "freight": _det_freight,
    "twse": _det_twse,
    "eia": _det_eia,
    "oil_consensus": _det_oil_consensus,
    "jodi": _det_jodi,
    "paj": _det_paj,
    "oilcurve": _det_oilcurve,
}


def _save_result(conn, res, checked_at):
    conn.execute(
        "INSERT INTO cross_verify(module, item_key, metric, db_value, verdict,"
        " evidence, dom, checked_at) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT(module, item_key) DO UPDATE SET "
        "metric=excluded.metric, db_value=excluded.db_value, verdict=excluded.verdict, "
        "evidence=excluded.evidence, dom=excluded.dom, checked_at=excluded.checked_at",
        (res["module"], res["item_key"], res["metric"], res["db_value"],
         res["verdict"], res["evidence"], res.get("dom"), checked_at))
    if res.get("mirror"):
        # 保留 tp-extract 写入的 corrected / needs_review 徽章与证据；仅在更高严重度
        # （mismatch / needs_review）或原状态非二者时才更新镜像行
        db.upsert_verify_mirror(
            conn, res["mirror"], res["verdict"], res["evidence"], checked_at,
            dom=res.get("dom"), preserve_extract=True)


def run(conn, *, modules=None, report_dir=None):
    """执行跨模块确定性守门并输出 verify_report.json。"""
    db.ensure_schema(conn)
    checked_at = time.strftime("%Y-%m-%d %H:%M:%S")
    active_mods = [m for m in (modules or DET_CHECKS) if m in DET_CHECKS]
    results = []

    for m in active_mods:
        try:
            res_map = DET_CHECKS[m](conn)
        except Exception as e:  # noqa: BLE001 单检查缺表不拖垮其余
            print(f"[tp-verify] 守门 {m} 跳过: {e}")
            continue
        for key, f in res_map.items():
            res = {
                "module": f["module"], "item_key": key,
                "metric": f["metric"], "db_value": f["db_value"],
                "verdict": f["verdict"], "evidence": f["evidence"],
                "dom": None, "mirror": f.get("mirror"),
            }
            results.append(res)
            _save_result(conn, res, checked_at)
        conn.commit()

    counts = {v: 0 for v in _VERDICTS}
    flags = []
    for r in results:
        v = r["verdict"]
        if v in counts:
            counts[v] += 1
        if v in ("mismatch", "needs_review"):
            flags.append(r)

    out_dir = report_dir or (db.REPO_ROOT / "reality_console")
    if out_dir.exists():
        summary = {
            "generated_utc": _dtm.datetime.now(_dtm.timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "checked": len(results),
            "counts": counts,
            "flags": flags,
        }
        (out_dir / "verify_report.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    print(f"[tp-verify] 确定性守门完成: {len(results)} 项(告警 {len(flags)})")
    return results


def main():
    ap = argparse.ArgumentParser(description="tp-verify：跨模块确定性数据守门器")
    ap.add_argument("--modules", default="",
                    help="限定守门模块(逗号分隔: korea_flash,taiwan,vietnam,"
                         "korea_cross,freight,twse,eia,oil_consensus,jodi,paj,oilcurve)")
    args = ap.parse_args()

    mods = [m.strip() for m in args.modules.split(",") if m.strip()] or None
    conn = db.connect()
    try:
        run(conn, modules=mods)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
