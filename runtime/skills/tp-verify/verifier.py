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
      * eia：周报原油/成品油/SPR/进口/产量正值与量级带（防量级错 1000 倍）、库欣 < 同周商业原油、炼厂开工率 (0,105]、
        STEO 全球产需与 OPEC 产量/剩余产能/非 OPEC 产量量级带、商业原油库存单周环比 |>15%| 跳变留痕；
      * paj：日本石連週報原油库存/处理量 kl 带与常压蒸馏实稼働率 (0,110]；
      * oilcurve：布伦特/WTI 期货分月价格带 (10,300) 与相邻月跳变 |>25| $ 留痕。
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


# EIA 周报量级带(下限, 上限):单位千桶(产量/进口千桶/日);史界留宽余量,专防量级错 1000 倍与符号翻转
_EIA_STOCK_BANDS = (
    ("WCESTUS1", "商业原油库存(剔 SPR)", 300000.0, 700000.0),
    ("WCSSTUS1", "战略石油储备(SPR)", 100000.0, 800000.0),
    ("W_EPC0_SAX_YCUOK_MBBL", "库欣原油库存", 0.0, 80000.0),
    ("WGTSTUS1", "车用汽油库存", 50000.0, 350000.0),
    ("WDISTUS1", "馏分油库存", 20000.0, 250000.0),
    ("WCRFPUS2", "美国原油产量", 2000.0, 20000.0),
    ("WCRIMUS2", "美国原油进口", 1000.0, 15000.0),
)
# EIA 周频现货价量级带（原油 $/BBL，美湾成品油 $/GAL；专防桶/加仑 42 倍单位漂移）
_EIA_SPOT_BANDS = (
    ("RWTC", "WTI 原油现货价", 10.0, 300.0),
    ("RBRTE", "Brent 原油现货价", 10.0, 300.0),
    ("EER_EPMRU_PF4_RGC_DPG", "美湾汽油现货价", 0.3, 15.0),
    ("EER_EPD2DXL0_PF4_RGC_DPG", "美湾超低硫柴油现货价", 0.3, 15.0),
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
    spot_issues, spot_seen, spot_wk = [], 0, ""
    for sid, name, lo, hi in _EIA_SPOT_BANDS:
        rows = _eia_series(conn, sid)
        if not rows:
            continue
        spot_seen += 1
        wk, v = rows[-1]
        if wk > spot_wk:
            spot_wk = wk
        if not (lo <= v <= hi):
            spot_issues.append(f"{name} {wk}={v:g} 越出 [{lo:g},{hi:g}]")
    if spot_seen:
        out["spot|latest"] = {
            "module": "eia", "item_key": "spot|latest", "metric": "spot_price_bands",
            "db_value": f"{spot_seen}序列@{spot_wk}",
            "verdict": "mismatch" if spot_issues else "verified",
            "evidence": "; ".join(spot_issues)[:500] if spot_issues else
            f"EIA {spot_seen} 条周频现货价($/BBL、$/GAL)均在合理物理量级带内(至 {spot_wk})",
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
                         "korea_cross,freight,twse,eia,paj,oilcurve)")
    args = ap.parse_args()

    mods = [m.strip() for m in args.modules.split(",") if m.strip()] or None
    conn = db.connect()
    try:
        run(conn, modules=mods)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
