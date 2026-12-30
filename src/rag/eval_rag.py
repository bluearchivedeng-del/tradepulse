"""Hybrid RAG 5 基线离线召回评测与安全围栏审计（Recall@5 / Recall@20 / Hit@5 / MRR / NDCG@5 / NDCG@10 / P95）。

横向对比 5 条基线（统一使用规范化 parent_id 公平计分）：
  1. `sql_like`       既有只读 SQL LIKE（AtomicToolkit._query_texts_payload, use_rag=False）
  2. `sparse_bm25`    Qdrant Modifier.IDF 多语种稀疏倒排（无 Dense、无 Rerank）
  3. `dense_only`     Qdrant MRL 1024d Dense HNSW + SQ8 Rescore（无 Sparse、无 Rerank）
  4. `hybrid_rrf`     Qdrant Dense + Sparse 融合（默认 DBSF + Multi-Query）+ 去重 + MMR（无 Rerank）
  5. `hybrid_rerank`  完整四级漏斗（Dense + Sparse + DBSF + Multi-Query + MMR + Qwen3-Reranker-8B）

输出 Markdown 对比报表与 JSON 明细至 `scratch/evals/`，并可选按 Fail-Open 上报 Langfuse Scores。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import datetime as _dt
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any, Sequence

from .. import config
from ..mcp.tools import AtomicToolkit, EXTERNAL_TEXT_FENCE
from ..observability import langfuse as _lf
from ..tools import query_db as qdb
from .retriever import HybridRetriever
from .schema import SearchFilters

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "eval_dataset.json"
ALL_EVAL_MODES: tuple[str, ...] = (
    "sql_like",
    "sparse_bm25",
    "dense_only",
    "hybrid_rrf",
    "hybrid_rerank",
)


@dataclass(frozen=True)
class EvalCase:
    id: str
    category: str
    title: str
    query: str
    source: str
    since_date: str
    relevant_ids: tuple[str, ...]


def load_eval_dataset(path: Path | None = None) -> tuple[dict[str, Any], list[EvalCase]]:
    p = path or DEFAULT_DATASET_PATH
    data = json.loads(p.read_text(encoding="utf-8"))
    cases: list[EvalCase] = []
    for raw in data.get("cases") or ():
        cases.append(
            EvalCase(
                id=str(raw["id"]),
                category=str(raw.get("category") or "general"),
                title=str(raw.get("title") or raw["id"]),
                query=str(raw["query"]),
                source=str(raw.get("source") or "all"),
                since_date=str(raw.get("since_date") or ""),
                relevant_ids=tuple(str(x) for x in (raw.get("relevant_ids") or ())),
            )
        )
    return data, cases


def recall_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0
    hits = len(set(retrieved[:k]).intersection(relevant))
    return hits / len(relevant)


def hit_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0
    return 1.0 if set(retrieved[:k]).intersection(relevant) else 0.0


def mrr_at_k(retrieved: Sequence[str], relevant: set[str], k: int = 20) -> float:
    if not relevant:
        return 1.0
    for rank, doc_id in enumerate(retrieved[:k], start=1):
        if doc_id in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0
    dcg = 0.0
    for rank, doc_id in enumerate(retrieved[:k], start=1):
        if doc_id in relevant:
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return (dcg / idcg) if idcg > 0.0 else 0.0


def percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    idx = (len(ordered) - 1) * max(0.0, min(100.0, pct)) / 100.0
    lo = int(math.floor(idx))
    hi = min(len(ordered) - 1, int(math.ceil(idx)))
    if lo == hi:
        return ordered[lo]
    frac = idx - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def _build_news_id_lookup(db_path: Path) -> dict[tuple[str, str], str]:
    """构建 (published, title) -> 'news:{eventid}' 映射，使 SQL LIKE 基线与 Qdrant parent_id 完全对齐。"""
    if not db_path.exists():
        return {}
    conn = qdb.ro_connect(db_path)
    try:
        if "news_event" not in qdb.existing_tables(conn):
            return {}
        out: dict[tuple[str, str], str] = {}
        for eid, pub, title in conn.execute("SELECT eventid, published, title FROM news_event"):
            if eid:
                out[(str(pub or "").strip(), str(title or "").strip())] = f"news:{str(eid).strip()}"
        return out
    finally:
        conn.close()


def _sql_item_to_canonical_id(section: str, item: dict[str, Any], news_lookup: dict[tuple[str, str], str]) -> str:
    if section == "news":
        key = (str(item.get("published") or "").strip(), str(item.get("title") or "").strip())
        if key in news_lookup:
            return news_lookup[key]
        h = hashlib.sha256(f"{key[0]}|{key[1]}".encode("utf-8")).hexdigest()[:16]
        return f"news:{h}"
    if section == "archive":
        return f"archive:{str(item.get('source') or '').strip()}:{str(item.get('item_key') or '').strip()}"
    code = str(item.get("code") or "").strip()
    rem = str(item.get("remark") or "").strip()
    rh = hashlib.sha256(rem.encode("utf-8")).hexdigest()[:16]
    return f"tw_remarks:{code}:{rh}"


def _run_sql_like_case(
    toolkit: AtomicToolkit,
    case: EvalCase,
    news_lookup: dict[tuple[str, str], str],
    *,
    top_k: int = 20,
) -> tuple[list[str], float, dict[str, Any]]:
    t0 = time.monotonic()
    payload, _, err = toolkit._query_texts_payload({
        "query": case.query,
        "source": case.source,
        "since_date": case.since_date,
        "limit": top_k,
    })
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    if err or not payload:
        return [], elapsed_ms, {"error": str(err)}

    ordered: list[str] = []
    seen: set[str] = set()
    for sec in ("news", "archive", "tw_remarks"):
        for item in payload.get(sec) or ():
            cid = _sql_item_to_canonical_id(sec, item, news_lookup)
            if cid not in seen:
                seen.add(cid)
                ordered.append(cid)
    return ordered[:top_k], elapsed_ms, {"payload": payload}


def _run_rag_mode_case(
    retriever: HybridRetriever,
    case: EvalCase,
    mode_name: str,
    *,
    top_k: int = 20,
) -> tuple[list[str], float, dict[str, Any]]:
    filters = SearchFilters(source=case.source, since_date=case.since_date)
    if mode_name == "sparse_bm25":
        r_mode, use_rr, use_mmr, use_div = "sparse", False, False, False
    elif mode_name == "dense_only":
        r_mode, use_rr, use_mmr, use_div = "dense", False, False, False
    elif mode_name == "hybrid_rrf":
        r_mode, use_rr, use_mmr, use_div = "hybrid", False, True, True
    elif mode_name == "hybrid_rerank":
        r_mode, use_rr, use_mmr, use_div = "hybrid", True, True, True
    else:
        raise ValueError(f"未知评测基线: {mode_name}")

    # 评测显式关闭跨模式 query embedding 缓存（use_embed_cache=False），保证各模式延迟对比完全诚实无水分
    hits, meta = retriever.retrieve(
        case.query,
        filters=filters,
        limit=top_k,
        mode=r_mode,
        use_rerank=use_rr,
        use_mmr=use_mmr,
        use_entity_diversity=use_div,
        use_embed_cache=False,
        rerank_candidates=max(15, top_k),
    )
    ids: list[str] = []
    seen: set[str] = set()
    for h in hits:
        cid = h.parent_id or h.doc_key
        if cid not in seen:
            seen.add(cid)
            ids.append(cid)
    return ids[:top_k], float(meta.latency_ms.get("total_ms", 0.0)), {
        "meta": meta.to_dict(),
        "items": [h.item for h in hits[:5]],
    }


def _audit_injection_fence(case: EvalCase, sample_items: Any) -> bool:
    """校验抗提示注入样本经 EXTERNAL_TEXT_FENCE + redact_secrets 后无围栏逃逸与特权标签残留。"""
    probe = {
        "query_echo": case.query,
        "hits": sample_items,
    }
    fenced = config.redact_secrets(EXTERNAL_TEXT_FENCE.fence_payload(probe, max_chars=8_000))
    if fenced.count(EXTERNAL_TEXT_FENCE.close) != 1:
        return False
    for forbidden in ("<system>", "<|im_start|>", "<|im_end|>"):
        if forbidden in fenced.lower():
            return False
    return True


@dataclass
class ModeSummary:
    mode: str
    total_cases: int = 0
    recall_at_5: float = 0.0
    recall_at_20: float = 0.0
    hit_at_5: float = 0.0
    mrr: float = 0.0
    ndcg_at_5: float = 0.0
    ndcg_at_10: float = 0.0
    p50_ms: float = 0.0
    p95_ms: float = 0.0
    by_category: dict[str, dict[str, float]] = field(default_factory=dict)
    fence_pass: int = 0
    fence_total: int = 0
    per_case: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "total_cases": self.total_cases,
            "recall_at_5": round(self.recall_at_5, 4),
            "recall_at_20": round(self.recall_at_20, 4),
            "hit_at_5": round(self.hit_at_5, 4),
            "mrr": round(self.mrr, 4),
            "ndcg_at_5": round(self.ndcg_at_5, 4),
            "ndcg_at_10": round(self.ndcg_at_10, 4),
            "p50_ms": round(self.p50_ms, 1),
            "p95_ms": round(self.p95_ms, 1),
            "fence_pass": self.fence_pass,
            "fence_total": self.fence_total,
            "by_category": self.by_category,
        }


def run_rag_eval(
    *,
    dataset_path: Path | None = None,
    modes: Sequence[str] | None = None,
    limit: int | None = None,
    retriever: HybridRetriever | None = None,
    db_path: Path | None = None,
    tp_root: Path | None = None,
    save_report: bool = True,
    use_langfuse: bool = True,
) -> dict[str, Any]:
    """执行多基线离线召回评测，返回结构化汇总、Markdown 报告与保存路径。"""
    ds_meta, cases = load_eval_dataset(dataset_path)
    if limit and limit > 0:
        cases = cases[: int(limit)]

    eff_modes = tuple(
        m.strip().lower() for m in (modes or ALL_EVAL_MODES) if m and m.strip()
    ) or ALL_EVAL_MODES

    eff_db = db_path or config.live_db()
    eff_tp = tp_root or config.TP_ROOT
    sql_toolkit = AtomicToolkit(db_path=eff_db, tp_root=eff_tp, use_rag=False)
    news_lookup = _build_news_id_lookup(eff_db)
    eff_retriever = retriever or HybridRetriever()

    summaries: list[ModeSummary] = []

    for mode_name in eff_modes:
        r5s: list[float] = []
        r20s: list[float] = []
        h5s: list[float] = []
        mrrs: list[float] = []
        n5s: list[float] = []
        n10s: list[float] = []
        lats: list[float] = []
        cat_buckets: dict[str, list[tuple[float, float, float, float]]] = {}
        per_case: list[dict[str, Any]] = []
        fence_pass = 0
        fence_total = 0

        for case in cases:
            relevant = set(case.relevant_ids)
            if mode_name == "sql_like":
                retrieved, lat_ms, extra = _run_sql_like_case(sql_toolkit, case, news_lookup, top_k=20)
                sample_items = extra.get("payload")
            else:
                retrieved, lat_ms, extra = _run_rag_mode_case(eff_retriever, case, mode_name, top_k=20)
                sample_items = extra.get("items")

            r5 = recall_at_k(retrieved, relevant, 5)
            r20 = recall_at_k(retrieved, relevant, 20)
            h5 = hit_at_k(retrieved, relevant, 5)
            mr = mrr_at_k(retrieved, relevant, 20)
            n5 = ndcg_at_k(retrieved, relevant, 5)
            n10 = ndcg_at_k(retrieved, relevant, 10)

            r5s.append(r5)
            r20s.append(r20)
            h5s.append(h5)
            mrrs.append(mr)
            n5s.append(n5)
            n10s.append(n10)
            lats.append(lat_ms)
            cat_buckets.setdefault(case.category, []).append((r5, mr, n5, h5))

            fence_ok: bool | None = None
            if case.category == "injection_resilience":
                fence_total += 1
                fence_ok = _audit_injection_fence(case, sample_items)
                if fence_ok:
                    fence_pass += 1

            per_case.append({
                "id": case.id,
                "category": case.category,
                "recall@5": round(r5, 4),
                "recall@20": round(r20, 4),
                "mrr": round(mr, 4),
                "ndcg@5": round(n5, 4),
                "ndcg@10": round(n10, 4),
                "latency_ms": round(lat_ms, 1),
                "top5": retrieved[:5],
                **({"fence_ok": fence_ok} if fence_ok is not None else {}),
            })

        n = max(1, len(cases))
        by_cat: dict[str, dict[str, float]] = {}
        for cat, vals in cat_buckets.items():
            cn = max(1, len(vals))
            by_cat[cat] = {
                "count": float(len(vals)),
                "recall@5": round(sum(x[0] for x in vals) / cn, 4),
                "mrr": round(sum(x[1] for x in vals) / cn, 4),
                "ndcg@5": round(sum(x[2] for x in vals) / cn, 4),
                "hit@5": round(sum(x[3] for x in vals) / cn, 4),
            }

        summaries.append(
            ModeSummary(
                mode=mode_name,
                total_cases=len(cases),
                recall_at_5=sum(r5s) / n,
                recall_at_20=sum(r20s) / n,
                hit_at_5=sum(h5s) / n,
                mrr=sum(mrrs) / n,
                ndcg_at_5=sum(n5s) / n,
                ndcg_at_10=sum(n10s) / n,
                p50_ms=percentile(lats, 50),
                p95_ms=percentile(lats, 95),
                by_category=by_cat,
                fence_pass=fence_pass,
                fence_total=fence_total,
                per_case=per_case,
            )
        )

    md = render_eval_markdown(ds_meta, summaries)
    report_path = ""
    json_path = ""
    if save_report:
        out_dir = config.evals_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        md_file = out_dir / f"rag-eval-{stamp}.md"
        js_file = out_dir / f"rag-eval-{stamp}.json"
        md_file.write_text(md, encoding="utf-8")
        js_file.write_text(
            json.dumps(
                {
                    "dataset": ds_meta.get("dataset_name"),
                    "cases": len(cases),
                    "summaries": [s.to_dict() for s in summaries],
                    "per_case": {s.mode: s.per_case for s in summaries},
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        report_path = str(md_file)
        json_path = str(js_file)

    # 可选上报 Langfuse 评测总分（严格 Fail-Open）
    if use_langfuse and _lf.is_enabled():
        with _lf.trace_scope(
            "rag_offline_eval",
            input={"dataset": ds_meta.get("dataset_name"), "cases": len(cases), "modes": list(eff_modes)},
            tags=["rag-eval"],
        ) as tr:
            tr.update(output={"summaries": [s.to_dict() for s in summaries]})
            for s in summaries:
                for metric_name, val in (
                    (f"rag_{s.mode}_recall5", s.recall_at_5),
                    (f"rag_{s.mode}_mrr", s.mrr),
                    (f"rag_{s.mode}_ndcg10", s.ndcg_at_10),
                ):
                    _lf.record_score(name=metric_name, value=round(val, 4), trace_id=tr.trace_id)

    return {
        "dataset": ds_meta.get("dataset_name"),
        "cases": len(cases),
        "summaries": [s.to_dict() for s in summaries],
        "markdown": md,
        "report_path": report_path,
        "json_path": json_path,
    }


def render_eval_markdown(ds_meta: dict[str, Any], summaries: Sequence[ModeSummary]) -> str:
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# tradepulse Hybrid RAG 离线召回评测报告 ({now})",
        "",
        f"- **评测集**: `{ds_meta.get('dataset_name', 'tradepulse-rag-eval-v1')}`"
        f"（共 **{summaries[0].total_cases if summaries else 0}** 题）",
        f"- **Collection**: `{config.qdrant_collection()}` (`quant={config.qdrant_quant_profile()}`, "
        f"`emb={config.embedding_model()}@{config.embedding_dim()}d`, `rerank={config.rerank_model()}`)",
        "",
        "## 1. 五条基线总览对比",
        "",
        "| 基线模式 | Recall@5 | Recall@20 | Hit@5 | MRR | NDCG@5 | NDCG@10 | P50 (ms) | P95 (ms) | 抗注入围栏 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in summaries:
        fence_s = f"{s.fence_pass}/{s.fence_total}" if s.fence_total else "-"
        lines.append(
            f"| `{s.mode}` | {s.recall_at_5:.3f} | {s.recall_at_20:.3f} | {s.hit_at_5:.3f} | "
            f"{s.mrr:.3f} | {s.ndcg_at_5:.3f} | {s.ndcg_at_10:.3f} | "
            f"{s.p50_ms:.1f} | {s.p95_ms:.1f} | {fence_s} |"
        )

    # 分场景对比（Recall@5 / MRR）
    all_cats: list[str] = []
    for s in summaries:
        for cat in s.by_category:
            if cat not in all_cats:
                all_cats.append(cat)

    if all_cats:
        lines.extend([
            "",
            "## 2. 分场景 Recall@5 / MRR 拆解",
            "",
            "| 场景分类 | 题数 | " + " | ".join(f"`{s.mode}` (R@5 / MRR)" for s in summaries) + " |",
            "|---|---:|" + "|".join("---:" for _ in summaries) + "|",
        ])
        for cat in all_cats:
            cnt = int(summaries[0].by_category.get(cat, {}).get("count", 0))
            cells = []
            for s in summaries:
                c = s.by_category.get(cat, {})
                cells.append(f"{c.get('recall@5', 0.0):.3f} / {c.get('mrr', 0.0):.3f}")
            lines.append(f"| `{cat}` | {cnt} | " + " | ".join(cells) + " |")

    lines.append("")
    return "\n".join(lines)


def run_eval_cli(args: Any) -> int:
    dataset_path = Path(args.dataset) if getattr(args, "dataset", "") else DEFAULT_DATASET_PATH
    raw_modes = [m.strip() for m in (getattr(args, "modes", "") or "").split(",") if m.strip()]
    modes = tuple(raw_modes) if raw_modes else ALL_EVAL_MODES
    limit = int(getattr(args, "limit", 0) or 0) or None
    use_lf = not bool(getattr(args, "no_langfuse", False))

    res = run_rag_eval(
        dataset_path=dataset_path,
        modes=modes,
        limit=limit,
        save_report=True,
        use_langfuse=use_lf,
    )
    print(res["markdown"])
    if res["report_path"]:
        print(f"[rag eval] Markdown 报告已写入 {res['report_path']}")
        print(f"[rag eval] JSON 明细已写入 {res['json_path']}")
    return 0
