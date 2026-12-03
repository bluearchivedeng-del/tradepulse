#!/usr/bin/env python3
"""tp-verify：跨模块随机抽样外部交叉验证器（Google News RSS）。

从当前数据库多数据源抽取近期记录，与 Google News 新闻标题交叉核对：
  - korea   : 韩国关税厅旬/月报（korea_flash → cross_verify + korea_verify）
  - taiwan  : 台湾 MOF 月报（partner_monthly TW → cross_verify + tw_verify）
  - vietnam : 越南 NSO 月报（partner_monthly VN → cross_verify）
  - freight : 波罗的海干散货指数 BDI（freight_daily → cross_verify）

产出：写入 SQLite 统一表 cross_verify，并输出 reality_console/verify_report.json。
"""
import argparse
import datetime as _dtm
from datetime import date as _date, timedelta as _td
import json
from pathlib import Path
import random
import re
import sys
import time

_VERIFY_DIR = Path(__file__).resolve().parent
_PATIENT_ROOT = _VERIFY_DIR.parent.parent
if str(_PATIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PATIENT_ROOT))

from tp import db, net, news_verify  # noqa: E402

_MONTH_EN = (
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

# ==================== 各模块候选拉取与核验规则 ====================

def _candidates_korea(conn, cfg):
    days = int(((cfg or {}).get("koreacustoms") or {}).get("verify_days", 130))
    cutoff = (_date.today() - _td(days=days)).isoformat()
    done = {tuple(r) for r in conn.execute(
        "SELECT period, seg, basis FROM korea_verify WHERE verdict='verified'")}
    rows = conn.execute(
        "SELECT period, seg, basis, start_day, end_day, exp_usd, exp_yoy, semis_usd "
        "FROM korea_flash WHERE period >= ? ORDER BY period DESC",
        (cutoff,),
    ).fetchall()
    return [r for r in rows if tuple(r[:3]) not in done]


def _verify_korea(row, proxy=None):
    period, seg, basis, d1, d2, exp_usd, exp_yoy, semis_usd = row
    m = int(period[5:7])
    tol_eok, tol_yoy = 2.0, 0.3
    vq = f"{m}월 수출 {exp_usd / 100.0:.0f}억 달러" if exp_usd else None
    if seg in ("P1", "P2"):
        neutral = [f"{m}월 {d1}~{d2}일 수출", f"관세청 수출입 현황 {m}월 {d1}일"]
    else:
        neutral = [f"{m}월 수출입 {'잠정치' if basis == 'prelim' else '확정치'}",
                   f"관세청 {m}월 수출입"]
    queries = ([neutral[0], vq] + neutral[1:]) if vq else neutral
    hit_val = hit_semis = hit_yoy = False
    near_miss = evidence = dom = None
    for q in queries:
        items = news_verify.fetch_titles([q], proxy=proxy, timeout=12, hl="ko", gl="KR", ceid="KR:ko")
        if items is None:
            return _pack("korea", f"{period}|{seg}|{basis}", "exp_eok/yoy",
                         f"{exp_usd/100.0:.1f}억/{exp_yoy}%", "unreachable", None, None,
                         legacy=("korea_verify", ("period", "seg", "basis"), (period, seg, basis)))
        for title, d in items:
            ok = False
            for num in re.findall(r"(\d[\d,\.]*)\s*억\s*(?:달러|弗)", title):
                v = float(num.replace(",", ""))
                if exp_usd is not None and abs(v - exp_usd / 100.0) <= tol_eok:
                    hit_val = ok = True
                elif (semis_usd is not None and "반도체" in title
                      and abs(v - semis_usd / 100.0) <= tol_eok):
                    hit_semis = ok = True
                elif (vq and q == vq and exp_usd
                      and abs(v - exp_usd / 100.0) > tol_eok
                      and 0.75 <= v / (exp_usd / 100.0) <= 1.25
                      and near_miss is None):
                    near_miss = (title[:180], v, d or "?")
            for num, w in re.findall(r"(\d[\d\.]*)\s*%\s*(증가|감소|↑|↓)", title):
                s = 1.0 if w in ("증가", "↑") else -1.0
                if exp_yoy is not None and abs(s * float(num) - exp_yoy) <= tol_yoy:
                    hit_yoy = ok = True
            if ok and not evidence:
                evidence, dom = title[:180], (d or "?")
        if hit_val or hit_yoy:
            break
        net.polite_sleep(0.8)
    if hit_val or hit_yoy:
        verdict = "verified"
    elif hit_semis:
        verdict = "semis_only"
    elif near_miss:
        verdict = "mismatch"
        evidence = f"媒体 {near_miss[1]:.0f}억 vs 库内 {exp_usd / 100.0:.0f}억:{near_miss[0]}"
        dom = near_miss[2]
    else:
        verdict = "none"
    val_str = f"{exp_usd/100.0:.1f}억" if exp_usd is not None else "-"
    if exp_yoy is not None:
        val_str += f" ({exp_yoy:+.1f}%)"
    return _pack("korea", f"{period}|{seg}|{basis}", "exp_eok/yoy", val_str,
                 verdict, evidence, dom,
                 legacy=("korea_verify", ("period", "seg", "basis"), (period, seg, basis)))


def _candidates_taiwan(conn, cfg):
    days = int(((cfg or {}).get("taiwan") or {}).get("verify_days", 90))
    cutoff = (_date.today() - _td(days=days)).isoformat()[:7]
    done = {r[0] for r in conn.execute("SELECT date FROM tw_verify WHERE verdict='verified'")}
    rows = conn.execute(
        "SELECT date, exp_total, extra FROM partner_monthly "
        "WHERE country='TW' AND exp_total IS NOT NULL AND date >= ? ORDER BY date DESC",
        (cutoff,),
    ).fetchall()
    out = []
    for d, e, ex in rows:
        if d in done:
            continue
        try:
            yoy = json.loads(ex).get("yoy_exp") if ex else None
        except ValueError:
            yoy = None
        out.append((d, e / 100.0, yoy))
    return out


def _verify_taiwan(row, proxy=None):
    date_m, exp_eok, yoy = row
    m = int(date_m[5:7])
    tol_eok, tol_yoy = 2.0, 0.3
    vq = f"{m}月出口 {exp_eok:.1f}億美元" if exp_eok else None
    neutral = [f"台灣 {m}月 出口 財政部", f"{m}月出口 年增"]
    queries = ([neutral[0], vq] + neutral[1:]) if vq else neutral
    hit_val = hit_yoy = False
    near_miss = evidence = dom = None
    for q in queries:
        items = news_verify.fetch_titles([q], proxy=proxy, timeout=12,
                                         hl="zh-Hant", gl="TW", ceid="TW:zh-Hant")
        if items is None:
            return _pack("taiwan", date_m, "exp_eok/yoy", f"{exp_eok:.1f}億",
                         "unreachable", None, None, legacy=("tw_verify", ("date",), (date_m,)))
        for title, d in items:
            ok = False
            for num in re.findall(r"(\d[\d,\.]*)\s*億\s*美元", title):
                nv = float(num.replace(",", ""))
                if exp_eok is not None and abs(nv - exp_eok) <= tol_eok:
                    hit_val = ok = True
                elif (vq and q == vq and exp_eok
                      and abs(nv - exp_eok) > tol_eok
                      and 0.75 <= nv / exp_eok <= 1.25
                      and near_miss is None):
                    near_miss = (title[:180], nv, d or "?")
            yoy_hits = [
                (num, w) for w, num in re.findall(
                    r"(年增|成長|增加|增|年減|衰退|減)\s*(\d[\d\.]*)\s*%", title)
            ] + re.findall(
                r"(\d[\d\.]*)\s*%\s*(年增|成長|增加|增|年減|衰退|減)", title)
            for num, w in yoy_hits:
                s = -1.0 if w in ("年減", "衰退", "減") else 1.0
                if yoy is not None and abs(s * float(num) - yoy) <= tol_yoy:
                    hit_yoy = ok = True
            if ok and not evidence:
                evidence, dom = title[:180], (d or "?")
        if hit_val or hit_yoy:
            break
        net.polite_sleep(0.8)
    if hit_val or hit_yoy:
        verdict = "verified"
    elif near_miss:
        verdict = "mismatch"
        evidence = f"媒体 {near_miss[1]:.1f}億 vs 库内 {exp_eok:.1f}億:{near_miss[0]}"
        dom = near_miss[2]
    else:
        verdict = "none"
    val_str = f"{exp_eok:.1f}億" + (f" ({yoy:+.1f}%)" if yoy is not None else "")
    return _pack("taiwan", date_m, "exp_eok/yoy", val_str, verdict, evidence, dom,
                 legacy=("tw_verify", ("date",), (date_m,)))


def _candidates_vietnam(conn, cfg):
    cutoff = (_date.today() - _td(days=120)).isoformat()[:7]
    done = {r[0] for r in conn.execute(
        "SELECT item_key FROM cross_verify WHERE module='vietnam' AND verdict='verified'")}
    rows = conn.execute(
        "SELECT date, exp_total FROM partner_monthly "
        "WHERE country='VN' AND exp_total IS NOT NULL AND date >= ? ORDER BY date DESC LIMIT 4",
        (cutoff,),
    ).fetchall()
    return [(d, e / 1000.0) for d, e in rows if d not in done]  # 百万$ → 十亿$(B)


def _verify_vietnam(row, proxy=None):
    date_m, exp_b = row
    y, m = int(date_m[:4]), int(date_m[5:7])
    mon = _MONTH_EN[m]
    queries = [f"Vietnam {mon} {y} exports billion", f"Vietnam exports {exp_b:.1f} billion {y}"]
    hit = False
    near_miss = evidence = dom = None
    for q in queries:
        items = news_verify.fetch_titles([q], proxy=proxy, timeout=12, hl="en", gl="US", ceid="US:en")
        if items is None:
            return _pack("vietnam", date_m, "exp_billion_usd", f"${exp_b:.2f}B", "unreachable", None, None)
        for title, d in items:
            for num in re.findall(r"\$?\s*(\d+(?:\.\d+)?)\s*(?:billion|bln|bn)\b", title, re.I):
                v = float(num)
                if abs(v - exp_b) <= 0.6:
                    hit = True
                    if not evidence:
                        evidence, dom = title[:180], (d or "?")
                elif 0.75 <= v / exp_b <= 1.25 and near_miss is None:
                    near_miss = (title[:180], v, d or "?")
        if hit:
            break
        net.polite_sleep(0.8)
    if hit:
        verdict = "verified"
    elif near_miss:
        verdict = "mismatch"
        evidence = f"媒体 ${near_miss[1]:.2f}B vs 库内 ${exp_b:.2f}B:{near_miss[0]}"
        dom = near_miss[2]
    else:
        verdict = "none"
    return _pack("vietnam", date_m, "exp_billion_usd", f"${exp_b:.2f}B", verdict, evidence, dom)


def _candidates_freight(conn, cfg):
    cutoff = (_date.today() - _td(days=14)).isoformat()
    done = {r[0] for r in conn.execute(
        "SELECT item_key FROM cross_verify WHERE module='freight' AND verdict='verified'")}
    rows = conn.execute(
        "SELECT date, value FROM freight_daily "
        "WHERE index_id='BDI' AND value IS NOT NULL AND date >= ? ORDER BY date DESC LIMIT 3",
        (cutoff,),
    ).fetchall()
    return [(d, float(v)) for d, v in rows if f"BDI|{d}" not in done]


def _verify_freight(row, proxy=None):
    dt, val = row
    y = dt[:4]
    queries = [f'"Baltic Dry Index" {int(round(val))}', f'"Baltic Dry Index" {y}']
    hit = False
    near_miss = evidence = dom = None
    tol = max(30.0, val * 0.03)
    for q in queries:
        items = news_verify.fetch_titles([q], proxy=proxy, timeout=12, hl="en", gl="US", ceid="US:en")
        if items is None:
            return _pack("freight", f"BDI|{dt}", "bdi_points", f"{val:.0f}", "unreachable", None, None)
        for title, d in items:
            if "baltic" not in title.lower() and "bdi" not in title.lower():
                continue
            for num in re.findall(r"\b(\d{1,2},?\d{3}|\d{3,4})\b", title):
                v = float(num.replace(",", ""))
                if 200 <= v <= 15000 and abs(v - val) <= tol:
                    hit = True
                    if not evidence:
                        evidence, dom = title[:180], (d or "?")
                elif 200 <= v <= 15000 and 0.75 <= v / val <= 1.25 and near_miss is None:
                    near_miss = (title[:180], v, d or "?")
        if hit:
            break
        net.polite_sleep(0.8)
    if hit:
        verdict = "verified"
    elif near_miss:
        verdict = "mismatch"
        evidence = f"媒体 {near_miss[1]:.0f} vs 库内 {val:.0f}:{near_miss[0]}"
        dom = near_miss[2]
    else:
        verdict = "none"
    return _pack("freight", f"BDI|{dt}", "bdi_points", f"{val:.0f}", verdict, evidence, dom)


def _pack(module, item_key, metric, db_value, verdict, evidence, dom, *, legacy=None):
    return {
        "module": module,
        "item_key": item_key,
        "metric": metric,
        "db_value": db_value,
        "verdict": verdict,
        "evidence": evidence,
        "dom": dom,
        "legacy": legacy,
    }


VERIFIERS = {
    "korea": (_candidates_korea, _verify_korea),
    "taiwan": (_candidates_taiwan, _verify_taiwan),
    "vietnam": (_candidates_vietnam, _verify_vietnam),
    "freight": (_candidates_freight, _verify_freight),
}


# ==================== 抽样调度与落库 ====================

def _save_result(conn, res: dict, checked_at: str) -> None:
    conn.execute(
        "INSERT INTO cross_verify(module, item_key, metric, db_value, verdict, evidence, dom, checked_at) "
        "VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT(module, item_key) DO UPDATE SET "
        "metric=excluded.metric, db_value=excluded.db_value, verdict=excluded.verdict, "
        "evidence=excluded.evidence, dom=excluded.dom, checked_at=excluded.checked_at",
        (res["module"], res["item_key"], res["metric"], res["db_value"],
         res["verdict"], res["evidence"], res["dom"], checked_at),
    )
    if res.get("legacy"):
        tbl, key_cols, key_vals = res["legacy"]
        cols = list(key_cols) + ["verdict", "evidence", "dom", "checked_at"]
        ph = ",".join("?" * len(cols))
        conflict = ",".join(key_cols)
        conn.execute(
            f"INSERT INTO {tbl}({','.join(cols)}) VALUES({ph}) "
            f"ON CONFLICT({conflict}) DO UPDATE SET "
            "verdict=excluded.verdict, evidence=excluded.evidence, "
            "dom=excluded.dom, checked_at=excluded.checked_at",
            (*key_vals, res["verdict"], res["evidence"], res["dom"], checked_at),
        )
    conn.commit()


def select_samples(conn, cfg, *, sample_size: int = 5, modules=None, seed=None, mode: str = "sample"):
    """按模块拉取待核验候选；sample 模式跨模块均衡随机抽样，pending 模式全量返回。"""
    active = [m for m in (modules or list(VERIFIERS)) if m in VERIFIERS]
    pools = {}
    for m in active:
        cand_fn, _ = VERIFIERS[m]
        try:
            items = cand_fn(conn, cfg)
        except Exception:  # noqa: BLE001 单表缺失不影响其余模块抽检
            items = []
        if items:
            pools[m] = items

    if mode == "pending":
        return [(m, item) for m, items in pools.items() for item in items]

    rng = random.Random(seed)
    chosen = []
    # 先每模块随机保底抽 1 条（保证跨模块覆盖），剩余名额从总池随机补齐
    mod_names = list(pools.keys())
    rng.shuffle(mod_names)
    leftovers = []
    for m in mod_names:
        items = list(pools[m])
        rng.shuffle(items)
        if len(chosen) < sample_size:
            chosen.append((m, items[0]))
            leftovers.extend((m, it) for it in items[1:])
        else:
            leftovers.extend((m, it) for it in items)
    if len(chosen) < sample_size and leftovers:
        rng.shuffle(leftovers)
        chosen.extend(leftovers[: sample_size - len(chosen)])
    return chosen


def run(conn, cfg=None, *, sample_size: int = 5, modules=None, seed=None,
        mode: str = "sample", proxy=None, report_dir: Path | None = None, sleep_s: float = 1.0):
    """执行跨模块外部交叉验证并输出 verify_report.json。"""
    picks = select_samples(conn, cfg, sample_size=sample_size, modules=modules, seed=seed, mode=mode)
    if not picks:
        print("[tp-verify] 当前窗口无待核验记录，跳过")
        return []

    print(f"[tp-verify] 开始交叉验证({mode}): {len(picks)} 条样本", flush=True)
    results = []
    for i, (mod, row) in enumerate(picks, 1):
        _, verify_fn = VERIFIERS[mod]
        now_s = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            res = verify_fn(row, proxy=proxy)
        except Exception as e:  # noqa: BLE001
            res = _pack(mod, str(row[0]), "unknown", "-", "none", f"解析异常: {e}", None)
        _save_result(conn, res, now_s)
        clean = {k: v for k, v in res.items() if k != "legacy"}
        clean["checked_at"] = now_s
        results.append(clean)
        print(f"  ({i}/{len(picks)}) [{mod}] {res['item_key']} ({res['db_value']}) -> {res['verdict']}"
              + (f" ← {res['dom']}: {(res['evidence'] or '')[:56]}" if res.get("evidence") else ""),
              flush=True)
        if res["verdict"] == "unreachable":
            print("[tp-verify] Google News RSS 不可达，本轮中止（已验结果已落库）", flush=True)
            break
        if sleep_s > 0 and i < len(picks):
            net.polite_sleep(sleep_s)

    out_dir = report_dir or (db.REPO_ROOT / "reality_console")
    if out_dir.exists():
        summary = {
            "generated_utc": _dtm.datetime.now(_dtm.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mode": mode,
            "sampled": len(results),
            "counts": {
                v: sum(1 for r in results if r["verdict"] == v)
                for v in ("verified", "semis_only", "mismatch", "none", "unreachable")
            },
            "mismatches": [r for r in results if r["verdict"] == "mismatch"],
            "items": results,
        }
        (out_dir / "verify_report.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return results


def main():
    ap = argparse.ArgumentParser(description="tp-verify：跨模块随机抽样外部交叉验证")
    ap.add_argument("--sample", type=int, default=5, help="随机抽样条数（默认 5）")
    ap.add_argument("--mode", choices=["sample", "pending"], default="sample")
    ap.add_argument("--modules", default="", help="限定模块（逗号分隔，如 korea,taiwan,vietnam,freight）")
    ap.add_argument("--seed", type=int, default=None, help="随机种子（可选）")
    args = ap.parse_args()

    cfg = json.loads((db.REPO_ROOT / "config.json").read_text(encoding="utf-8"))
    mods = [m.strip() for m in args.modules.split(",") if m.strip()] or None
    conn = db.connect()
    try:
        run(conn, cfg, sample_size=args.sample, modules=mods, seed=args.seed, mode=args.mode)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
