#!/usr/bin/env python3
"""tp-verify：跨模块确定性数据守门器（无网络、无模型密钥、零成本）。

职责边界（与 tp-extract 解耦）：
  - 公告文本的语义提取由独立技能 tp-extract（make daily 阶段）完成；
  - 本技能专注事后表内不变式与跨表对账守门，为控制台 §九 徽章与人工审计提供告警：
      * korea_flash：balance≈exp−imp（±150M）、同月 P1≤P2≤M、M 段 prelim↔final 漂移 >10%；
      * taiwan：partner_monthly ↔ tw_item Total（±1%，镜像 tw_verify）；
      * vietnam：vn_fast_monthly 表内 exp!=imp 与单月量级带 + vn_fast ↔ E01/E02 双边终值（±3%）；
      * motie：品目数量与合计占 KCS 月出口覆盖率带；
      * korea_cross：flash(M,final) ↔ Σkcs_item lvl3 比率中位带（±2pp）、semis ↔ 44300（±5%）；
      * freight：BDI 日环比 |>15%| 跳变标记。
  - 产出：cross_verify（+ korea_verify / tw_verify 控制台徽章镜像）与 reality_console/verify_report.json。
"""
import argparse
import datetime as _dtm
import json
from pathlib import Path
import statistics
import sys
import time

_VERIFY_DIR = Path(__file__).resolve().parent
_PATIENT_ROOT = _VERIFY_DIR.parent.parent
if str(_PATIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PATIENT_ROOT))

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
        if bal is not None and exp is not None and imp is not None:
            expected = exp - imp
            if abs(bal - expected) > 150.0:
                out[key] = {
                    "module": "korea_flash", "item_key": key, "metric": "balance",
                    "db_value": f"{bal:.0f}", "verdict": "mismatch",
                    "evidence": (f"不变式 exp−imp={expected:,.0f} 与存储 balance"
                                 f"={bal:,.0f} 差 {abs(bal - expected):,.0f}(>150)"),
                    "mirror": mirror,
                }
            elif key not in out:
                out.setdefault(key, _ok_kf(key, mirror))
        else:
            out.setdefault(key, _ok_kf(key, mirror))
        by_month_basis.setdefault((period[:7], basis), {})[seg] = (exp, imp)
        if seg == "M":
            by_month_m.setdefault(period[:7], {})[basis] = (period, exp, imp)

    for (ym, basis), segs in by_month_basis.items():
        vals = {s: segs.get(s, (None, None))[0] for s in ("P1", "P2", "M")}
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
        _pp, pe, pi = bases["prelim"]
        _fp, fe, fi = bases["final"]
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


def _det_motie(conn):
    """MOTIE 品目表占 KCS 月出口覆盖率上限守门。"""
    out = {}
    for month, cnt, tot_v in conn.execute(
            "SELECT month, COUNT(*), COALESCE(SUM(value_usd), 0) FROM korea_motie"
            " WHERE kind='item' GROUP BY month ORDER BY month"):
        issues = []
        krow = conn.execute(
            "SELECT exp_usd FROM korea_flash WHERE substr(period,1,7)=? AND seg='M'"
            " ORDER BY CASE basis WHEN 'final' THEN 2 ELSE 1 END DESC LIMIT 1",
            (month,)).fetchone()
        if krow and krow[0] and tot_v:
            ratio = tot_v / krow[0]
            if ratio > 1.25 or (cnt >= 15 and ratio < 0.50):
                issues.append(f"{cnt} 品目合计 {tot_v:.0f}M 占总出口比率 {ratio:.2f} 异常")
        if issues:
            out[month] = {
                "module": "motie", "item_key": month, "metric": "motie_gate",
                "db_value": f"{cnt}项/{tot_v:.0f}M", "verdict": "needs_review",
                "evidence": "; ".join(issues), "mirror": None,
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


DET_CHECKS = {
    "korea_flash": _det_korea_flash,
    "taiwan": _det_taiwan,
    "vietnam": _det_vietnam,
    "motie": _det_motie,
    "korea_cross": _det_korea_cross,
    "freight": _det_freight,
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
        tbl, key_cols, key_vals = res["mirror"]
        cols = list(key_cols) + ["verdict", "evidence", "dom", "checked_at"]
        ph = ",".join("?" * len(cols))
        conflict = ",".join(key_cols)
        # 保留 tp-extract 写入的 corrected / needs_review 徽章与证据；仅在更高严重度
        # （mismatch / needs_review）或原状态非二者时才更新镜像行
        conn.execute(
            f"INSERT INTO {tbl}({','.join(cols)}) VALUES({ph}) "
            f"ON CONFLICT({conflict}) DO UPDATE SET "
            "verdict=excluded.verdict, evidence=excluded.evidence, "
            "dom=excluded.dom, checked_at=excluded.checked_at "
            f"WHERE {tbl}.verdict NOT IN ('corrected', 'needs_review')"
            " OR excluded.verdict IN ('mismatch', 'needs_review')",
            (*key_vals, res["verdict"], res["evidence"], res.get("dom"), checked_at))
    conn.commit()


def run(conn, cfg=None, *, modules=None, report_dir=None):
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

    out_dir = report_dir or (db.REPO_ROOT / "reality_console")
    if out_dir.exists():
        summary = {
            "generated_utc": _dtm.datetime.now(_dtm.timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "checked": len(results),
            "counts": {v: sum(1 for r in results if r["verdict"] == v)
                       for v in _VERDICTS},
            "flags": [r for r in results if r["verdict"] in
                      ("mismatch", "needs_review")],
        }
        (out_dir / "verify_report.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    n_flags = sum(1 for r in results if r["verdict"] in ("mismatch", "needs_review"))
    print(f"[tp-verify] 确定性守门完成: {len(results)} 项(告警 {n_flags})")
    return results


def main():
    ap = argparse.ArgumentParser(description="tp-verify：跨模块确定性数据守门器")
    ap.add_argument("--modules", default="",
                    help="限定守门模块(逗号分隔: korea_flash,taiwan,vietnam,"
                         "motie,korea_cross,freight)")
    args = ap.parse_args()

    cfg = json.loads((db.REPO_ROOT / "config.json").read_text(encoding="utf-8"))
    mods = [m.strip() for m in args.modules.split(",") if m.strip()] or None
    conn = db.connect()
    try:
        run(conn, cfg, modules=mods)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
