#!/usr/bin/env python3
"""tradepulse Hybrid RAG 单变量受控消融实验台（Controlled Ablation Study）。

一次运行两组严格控制变量的实证实验，用真实数据区分「真有效优化」与「负优化/伪收益」：
  Part A — Qdrant 传输协议微基准：HTTP JSON (:6333) vs gRPC Protobuf (:6334)（100 次真实混合查询，消除公网噪声）
  Part B — 7 组单变量 RAG 消融实验（35 题真实生产库，全部对照同一 `baseline`）：
    0. `baseline`         当前主力四级漏斗（RRF + SQ8 + MMR + Qwen3-Reranker + L3.5 实体防刷屏）
    1. `+dbsf`            将 RRF 替换为 Qdrant 原生分布归一化融合 `Fusion.DBSF`
    2. `+time_decay`      叠加 Qdrant 原生 `FormulaQuery(ExpDecayExpression)` 时效软衰减加权
    3. `+server_group`    将实体分组下推至 Qdrant 原生 `query_points_groups(group_by="code", group_size=2)`
    4. `+adaptive_rerank` 开启自适应精排短路（高置信度/精确代码跳过远程 Reranker，测提速与精度折损）
    5. `+multi_query`     开启 0-LLM 复合查询拆解 + 单次批量 Embedding + 跨查询 RRF 融合
    6. `+hyde_llm`        开启 LLM HyDE 假设文档生成 + 跨查询 RRF（仅在配置 LLM Key 且未传 --no-hyde 时运行）

输出 Markdown 消融报告与 JSON 明细至 `scratch/evals/rag-ablation-*.md`。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
from pathlib import Path
import sys
import time
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src import config
from src.rag import EmbeddingClient, HybridRetriever, QdrantVectorStore, RerankerClient, SearchFilters, SparseTokenizer
from src.rag.eval_rag import (
    DEFAULT_DATASET_PATH,
    hit_at_k,
    load_eval_dataset,
    mrr_at_k,
    ndcg_at_k,
    percentile,
    recall_at_k,
)


def run_transport_benchmark(
    *,
    queries: list[str],
    rounds: int = 3,
) -> dict[str, Any]:
    """Part A：预先算好真实 Query 向量，在本地 Qdrant 上纯测 HTTP JSON vs gRPC Protobuf 混合查询耗时。"""
    tok = SparseTokenizer()
    emb = EmbeddingClient()
    sample_qs = queries[: min(20, len(queries))]
    print(f"[ablation-A] 预计算 {len(sample_qs)} 条真实查询的 1024d Dense + Sparse 向量...", flush=True)
    d_vecs = emb.embed_documents([emb.format_query(q) for q in sample_qs], batch_size=len(sample_qs), concurrency=1)
    s_vecs = [tok.encode_query(q) for q in sample_qs]
    emb.close()

    results: dict[str, dict[str, Any]] = {}
    for label, prefer_grpc in (("http_json_6333", False), ("grpc_protobuf_6334", True)):
        store = QdrantVectorStore(prefer_grpc=prefer_grpc)
        # 预热 5 次建好长连接
        for i in range(min(5, len(sample_qs))):
            store.search_hybrid(
                dense_vector=d_vecs[i],
                sparse_indices=s_vecs[i].indices,
                sparse_values=s_vecs[i].values,
                limit=20,
                prefetch_limit=60,
                mode="hybrid",
            )
        lats: list[float] = []
        t_start = time.monotonic()
        for _ in range(max(1, rounds)):
            for dvec, svec in zip(d_vecs, s_vecs):
                tq = time.monotonic()
                store.search_hybrid(
                    dense_vector=dvec,
                    sparse_indices=svec.indices,
                    sparse_values=svec.values,
                    limit=20,
                    prefetch_limit=60,
                    mode="hybrid",
                )
                lats.append((time.monotonic() - tq) * 1000.0)
        elapsed_s = time.monotonic() - t_start
        store.close()
        results[label] = {
            "n_calls": len(lats),
            "p50_ms": round(percentile(lats, 50), 2),
            "p95_ms": round(percentile(lats, 95), 2),
            "p99_ms": round(percentile(lats, 99), 2),
            "mean_ms": round(sum(lats) / max(1, len(lats)), 2),
            "qps": round(len(lats) / max(1e-6, elapsed_s), 1),
        }
        print(
            f"[ablation-A]   ✓ {label}: P50={results[label]['p50_ms']:.2f}ms | "
            f"P95={results[label]['p95_ms']:.2f}ms | P99={results[label]['p99_ms']:.2f}ms | "
            f"QPS={results[label]['qps']:.1f}",
            flush=True,
        )
    return results


def run_ablation(
    *,
    dataset_path: Path = DEFAULT_DATASET_PATH,
    limit: int | None = None,
    include_hyde: bool = True,
    combo_only: bool = False,
    prefer_grpc: bool = True,
    save_report: bool = True,
) -> dict[str, Any]:
    ds_meta, cases = load_eval_dataset(dataset_path)
    if limit and limit > 0:
        cases = cases[: int(limit)]

    # Part A: HTTP vs gRPC 传输微基准（combo_only 时跳过以聚焦组合验证）
    transport = {} if combo_only else run_transport_benchmark(queries=[c.query for c in cases], rounds=5)

    # Part B: 受控消融或胜出组合验证（显式锚定控制基线 fusion="rrf", multi_query=False，防止受 retrieve() 生产默认值污染）
    base_kwargs: dict[str, Any] = {"fusion": "rrf", "multi_query": False}
    today_int = int(_dt.date.today().strftime("%Y%m%d"))
    if combo_only:
        arms: list[tuple[str, str, dict[str, Any]]] = [
            ("baseline_rrf", "原主力基线 (RRF, 单查询)", {**base_kwargs}),
            ("dbsf", "单开 Qdrant Fusion.DBSF", {**base_kwargs, "fusion": "dbsf"}),
            ("dbsf+mq", "当前生产主力: DBSF + 0-LLM MultiQuery", {**base_kwargs, "fusion": "dbsf", "multi_query": True}),
            ("dbsf+decay", "组合: DBSF + Qdrant ExpDecay(w=0.08)", {**base_kwargs, "fusion": "dbsf", "time_decay_weight": 0.08, "time_decay_target": today_int, "time_decay_scale": 10000.0}),
            ("dbsf+decay+mq", "组合: DBSF + ExpDecay + 0-LLM MultiQuery", {**base_kwargs, "fusion": "dbsf", "time_decay_weight": 0.08, "time_decay_target": today_int, "time_decay_scale": 10000.0, "multi_query": True}),
            ("dbsf+decay+adaptive", "组合: DBSF + ExpDecay + AdaptiveRerank(1.25)", {**base_kwargs, "fusion": "dbsf", "time_decay_weight": 0.08, "time_decay_target": today_int, "time_decay_scale": 10000.0, "adaptive_rerank": True, "adaptive_margin_ratio": 1.25}),
        ]
        if include_hyde and config.API_KEY:
            arms.append(("+hyde_llm_real", "真 LLM HyDE 假设文档 + RRF", {**base_kwargs, "use_hyde": True}))
    else:
        arms = [
            ("baseline", "控制基线 (RRF + 单查询 + SQ8 + MMR + Rerank + L3.5)", {**base_kwargs}),
            ("+dbsf", "替换融合算法: RRF → Qdrant Fusion.DBSF", {**base_kwargs, "fusion": "dbsf"}),
            ("+time_decay", "叠加 Qdrant FormulaQuery ExpDecay (w=0.05)", {**base_kwargs, "time_decay_weight": 0.05, "time_decay_target": today_int, "time_decay_scale": 10000.0}),
            ("+server_group", "下推实体分组: Qdrant query_points_groups(code, 2)", {**base_kwargs, "server_group_by": "code", "server_group_size": 2}),
            ("+adaptive_rerank", "开启自适应精排短路 (margin=1.20 / exact ticker)", {**base_kwargs, "adaptive_rerank": True, "adaptive_margin_ratio": 1.20}),
            ("+multi_query", "开启 0-LLM 复合查询拆解 + 批量 Embedding + RRF", {**base_kwargs, "multi_query": True}),
        ]
        if include_hyde and config.API_KEY:
            arms.append(("+hyde_llm", "开启 LLM HyDE 假设文档 + 原查询批量 RRF", {**base_kwargs, "use_hyde": True}))

    # 共享同一个 Keep-Alive Qdrant/Embedding/Reranker 客户端，同时在每臂内禁 cache（公平测冷查询）
    store = QdrantVectorStore(prefer_grpc=prefer_grpc)
    emb = EmbeddingClient(cache_max_size=0)
    rr = RerankerClient()
    retriever = HybridRetriever(store=store, embedder=emb, reranker=rr)

    arm_rows: list[dict[str, Any]] = []
    per_arm_cases: dict[str, list[dict[str, Any]]] = {}

    try:
        for arm_name, desc, kwargs in arms:
            print(f"[ablation-B] 运行实验臂 `{arm_name}` ({desc})...", flush=True)
            r5s: list[float] = []
            r20s: list[float] = []
            h5s: list[float] = []
            mrrs: list[float] = []
            n5s: list[float] = []
            n10s: list[float] = []
            lats: list[float] = []
            qdr_lats: list[float] = []
            rerank_skips = 0
            fail_opens = 0
            subq_total = 0
            cat_mrr: dict[str, list[float]] = {}
            cat_r5: dict[str, list[float]] = {}
            case_rows: list[dict[str, Any]] = []

            for c in cases:
                filters = SearchFilters(source=c.source, since_date=c.since_date)
                hits, meta = retriever.retrieve(
                    c.query,
                    filters=filters,
                    limit=20,
                    mode="hybrid",
                    use_rerank=True,
                    use_mmr=True,
                    use_entity_diversity=True,
                    use_embed_cache=False,
                    rerank_candidates=20,
                    **kwargs,
                )
                retrieved: list[str] = []
                seen: set[str] = set()
                for h in hits:
                    cid = h.parent_id or h.doc_key
                    if cid not in seen:
                        seen.add(cid)
                        retrieved.append(cid)

                rel = set(c.relevant_ids)
                r5 = recall_at_k(retrieved, rel, 5)
                r20 = recall_at_k(retrieved, rel, 20)
                h5 = hit_at_k(retrieved, rel, 5)
                mr = mrr_at_k(retrieved, rel, 20)
                n5 = ndcg_at_k(retrieved, rel, 5)
                n10 = ndcg_at_k(retrieved, rel, 10)
                lat = float(meta.latency_ms.get("total_ms", 0.0))
                qlat = float(meta.latency_ms.get("qdrant_ms", 0.0))

                r5s.append(r5)
                r20s.append(r20)
                h5s.append(h5)
                mrrs.append(mr)
                n5s.append(n5)
                n10s.append(n10)
                lats.append(lat)
                qdr_lats.append(qlat)
                if meta.rerank_skipped:
                    rerank_skips += 1
                if meta.degraded:
                    fail_opens += 1
                subq_total += int(meta.subqueries_count or 1)
                cat_mrr.setdefault(c.category, []).append(mr)
                cat_r5.setdefault(c.category, []).append(r5)
                case_rows.append({
                    "id": c.id,
                    "category": c.category,
                    "recall@5": round(r5, 4),
                    "recall@20": round(r20, 4),
                    "mrr": round(mr, 4),
                    "ndcg@5": round(n5, 4),
                    "latency_ms": round(lat, 1),
                    "qdrant_ms": round(qlat, 2),
                    "rerank_skipped": meta.rerank_skipped,
                    "subqueries": meta.subqueries_count,
                })

            n = max(1, len(cases))
            row = {
                "arm": arm_name,
                "desc": desc,
                "recall_at_5": round(sum(r5s) / n, 4),
                "recall_at_20": round(sum(r20s) / n, 4),
                "hit_at_5": round(sum(h5s) / n, 4),
                "mrr": round(sum(mrrs) / n, 4),
                "ndcg_at_5": round(sum(n5s) / n, 4),
                "ndcg_at_10": round(sum(n10s) / n, 4),
                "p50_ms": round(percentile(lats, 50), 1),
                "p95_ms": round(percentile(lats, 95), 1),
                "qdr_p50_ms": round(percentile(qdr_lats, 50), 2),
                "rerank_skip_rate": round(rerank_skips / n, 3),
                "fail_open_cnt": fail_opens,
                "avg_subqueries": round(subq_total / n, 2),
                "semantic_r5": round(sum(cat_r5.get("semantic_paraphrase", [0.0])) / max(1, len(cat_r5.get("semantic_paraphrase", []))), 4),
                "semantic_mrr": round(sum(cat_mrr.get("semantic_paraphrase", [0.0])) / max(1, len(cat_mrr.get("semantic_paraphrase", []))), 4),
            }
            arm_rows.append(row)
            per_arm_cases[arm_name] = case_rows
            print(
                f"[ablation-B]   ✓ {arm_name}: R@5={row['recall_at_5']:.3f} R@20={row['recall_at_20']:.3f} "
                f"MRR={row['mrr']:.3f} NDCG@5={row['ndcg_at_5']:.3f} NDCG@10={row['ndcg_at_10']:.3f} | "
                f"P50={row['p50_ms']:.0f}ms (qdr={row['qdr_p50_ms']:.2f}ms) | "
                f"skip_rr={row['rerank_skip_rate']*100:.0f}% fail_open={fail_opens} subq={row['avg_subqueries']:.2f}",
                flush=True,
            )
    finally:
        emb.close()
        rr.close()
        store.close()

    # 渲染 Markdown 对比报表（含相对 baseline 的 Δ 变化）
    base = arm_rows[0]
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"# tradepulse Hybrid RAG 单变量受控消融实验报告 ({now})",
        "",
        f"- **评测集**: `{ds_meta.get('dataset_name')}`（共 **{len(cases)}** 题，全臂关闭查询缓存以保证延迟公平）",
        f"- **集合与底层传输**: `{config.qdrant_collection()}` (`quant={config.qdrant_quant_profile()}`, `prefer_grpc={prefer_grpc}`)",
        "",
        "## 1. Part A：Qdrant 传输协议微基准（HTTP JSON :6333 vs gRPC Protobuf :6334）",
        "",
        "| 传输通道 | 查询次数 | P50 (ms) | P95 (ms) | P99 (ms) | Mean (ms) | QPS |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for k, v in transport.items():
        lines.append(
            f"| `{k}` | {v['n_calls']} | {v['p50_ms']:.2f} | {v['p95_ms']:.2f} | "
            f"{v['p99_ms']:.2f} | {v['mean_ms']:.2f} | {v['qps']:.1f} |"
        )

    lines.extend([
        "",
        "## 2. Part B：单变量受控消融总表（相对 `baseline` 的真实 Δ 增益/折损）",
        "",
        "| 实验臂 | Recall@5 (Δ) | Recall@20 | Hit@5 | MRR (Δ) | NDCG@5 (Δ) | NDCG@10 | 同义题 R@5/MRR | P50 (ms) | Qdrant P50 | 备注 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ])

    def _fmt_delta(val: float, ref: float) -> str:
        d = val - ref
        if abs(d) < 0.0005:
            return f"{val:.3f} (0.000)"
        sign = "+" if d > 0 else ""
        return f"{val:.3f} ({sign}{d:.3f})"

    for r in arm_rows:
        notes: list[str] = []
        if r["rerank_skip_rate"] > 0:
            notes.append(f"跳过精排 {r['rerank_skip_rate']*100:.1f}%")
        if r["avg_subqueries"] > 1.01:
            notes.append(f"均子查询 {r['avg_subqueries']:.2f}")
        if r["fail_open_cnt"] > 0:
            notes.append(f"FailOpen {r['fail_open_cnt']}次")
        note = ", ".join(notes)
        lines.append(
            f"| `{r['arm']}` | {_fmt_delta(r['recall_at_5'], base['recall_at_5'])} | "
            f"{r['recall_at_20']:.3f} | {r['hit_at_5']:.3f} | "
            f"{_fmt_delta(r['mrr'], base['mrr'])} | "
            f"{_fmt_delta(r['ndcg_at_5'], base['ndcg_at_5'])} | "
            f"{r['ndcg_at_10']:.3f} | {r['semantic_r5']:.3f}/{r['semantic_mrr']:.3f} | "
            f"{r['p50_ms']:.0f} | {r['qdr_p50_ms']:.2f}ms | {note} |"
        )
    lines.append("")
    md = "\n".join(lines)

    report_path = ""
    json_path = ""
    if save_report:
        out_dir = config.evals_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        md_p = out_dir / f"rag-ablation-{stamp}.md"
        js_p = out_dir / f"rag-ablation-{stamp}.json"
        md_p.write_text(md, encoding="utf-8")
        js_p.write_text(
            json.dumps({"transport": transport, "arms": arm_rows, "per_case": per_arm_cases}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        report_path = str(md_p)
        json_path = str(js_p)

    print("\n" + md)
    if report_path:
        print(f"[ablation] 报告已写入 {report_path}")
        print(f"[ablation] 明细已写入 {json_path}")
    return {"transport": transport, "arms": arm_rows, "markdown": md, "report_path": report_path}


def main() -> int:
    ap = argparse.ArgumentParser(description="tradepulse Hybrid RAG 单变量受控消融实验台")
    ap.add_argument("--dataset", default="", help="评测集 JSON 路径")
    ap.add_argument("--limit", type=int, default=0, help="仅测前 N 题（默认 0 全量 35 题）")
    ap.add_argument("--no-hyde", action="store_true", help="跳过 LLM HyDE 实验臂")
    ap.add_argument("--combo", action="store_true", help="运行胜出优化组合验证（含真实 LLM HyDE）")
    ap.add_argument("--http", action="store_true", help="Part B 强制走 HTTP 而非 gRPC")
    args = ap.parse_args()

    run_ablation(
        dataset_path=Path(args.dataset) if args.dataset else DEFAULT_DATASET_PATH,
        limit=args.limit or None,
        include_hyde=not bool(args.no_hyde),
        combo_only=bool(args.combo),
        prefer_grpc=not bool(args.http),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
