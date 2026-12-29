"""四级检索漏斗（HybridRetriever：L0 路由过滤 → L1 双路粗排 → L2 去重+MMR → L3 精排 Fail-Open → L4 元信息）。

具备完整三级优雅降级能力：
  - L3 Cross-Encoder Reranker 超时/异常 → Fail-Open 自动退回 L2 融合排序（`mode="hybrid_dbsf"` 或 `"hybrid_rrf"`）；
  - L0/L1 Embedding 缺失/异常 → 自动退回 Qdrant `Modifier.IDF` Sparse BM25（`mode="sparse_only"`）；
  - Qdrant 不可达或集合为空 → 抛出可捕获异常或返回降级信号，交由 `search_texts` 退回只读 SQL LIKE。
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Callable

from .. import config
from .providers import EmbeddingClient, RerankerClient
from .qdrant_store import QdrantVectorStore, RawSearchHit, VectorStore
from .query_transform import expand_multi_query, generate_hyde_passage
from .schema import RagHit, RetrievalMeta, SearchFilters, VALID_SECTIONS, normalize_date_int
from .tokenizer import SparseTokenizer, SparseVectorData, sparse_cosine

_TICKER_RE = re.compile(r"\b(\d{4})\b")


def _dense_cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


def _hit_from_raw(raw: RawSearchHit) -> RagHit:
    p = raw.payload or {}
    item = dict(p.get("item") or {})
    section = str(p.get("section") or "")
    source = str(p.get("source") or section)
    if not section:
        section = "archive" if source in ("korea_flash", "vnfast") else (source if source in VALID_SECTIONS else "news")
    doc_key = str(p.get("doc_key") or raw.point_id)
    parent_id = str(p.get("parent_id") or doc_key)
    dedup_key = str(p.get("dedup_key") or parent_id)
    return RagHit(
        doc_key=doc_key,
        section=section,
        source=source,
        score=float(raw.score),
        rrf_score=float(raw.score),
        rerank_score=None,
        parent_id=parent_id,
        chunk_index=int(p.get("chunk_index") or 0),
        date_str=str(p.get("date_str") or ""),
        rerank_text=str(p.get("rerank_text") or ""),
        dedup_key=dedup_key,
        item=item,
        dense_vector=raw.dense_vector,
    )


def deduplicate_hits(hits: list[RagHit]) -> list[RagHit]:
    """L2 去重：按 parent_id（合并同一长公告多切块）与 dedup_key 保留最高分代表条目。"""
    seen_parent: set[str] = set()
    seen_dedup: set[str] = set()
    out: list[RagHit] = []
    for h in hits:
        if h.parent_id and h.parent_id in seen_parent:
            continue
        if h.dedup_key and h.dedup_key in seen_dedup:
            continue
        if h.parent_id:
            seen_parent.add(h.parent_id)
        if h.dedup_key:
            seen_dedup.add(h.dedup_key)
        out.append(h)
    return out


def mmr_select(
    hits: list[RagHit],
    *,
    k: int,
    lambda_mult: float = 0.75,
    tokenizer: SparseTokenizer | None = None,
) -> list[RagHit]:
    """Maximal Marginal Relevance 多样性去重（有 dense_vector 用稠密余弦，否则零盘读用稀疏 TF 余弦）。"""
    if len(hits) <= 2 or k <= 1 or lambda_mult >= 0.999:
        return hits[:k]

    lam = max(0.0, min(1.0, float(lambda_mult)))
    scores = [h.score for h in hits]
    s_min, s_max = min(scores), max(scores)
    span = s_max - s_min
    rel = [(s - s_min) / span if span > 1e-12 else 1.0 for s in scores]

    tok = tokenizer or SparseTokenizer()
    sparse_cache: list[SparseVectorData | None] = [None] * len(hits)

    def _sim(i: int, j: int) -> float:
        va, vb = hits[i].dense_vector, hits[j].dense_vector
        if va is not None and vb is not None and len(va) == len(vb):
            return _dense_cosine(va, vb)
        if sparse_cache[i] is None:
            sparse_cache[i] = tok.encode(hits[i].rerank_text, expand_synonyms=False)
        if sparse_cache[j] is None:
            sparse_cache[j] = tok.encode(hits[j].rerank_text, expand_synonyms=False)
        return sparse_cosine(sparse_cache[i], sparse_cache[j])  # type: ignore[arg-type]

    selected_idx: list[int] = [0]
    remaining = list(range(1, len(hits)))
    target = min(k, len(hits))

    while remaining and len(selected_idx) < target:
        best_pos = 0
        best_mmr = -1e9
        for pos, cand_i in enumerate(remaining):
            max_sim = max(_sim(cand_i, sel_i) for sel_i in selected_idx)
            mmr_score = lam * rel[cand_i] - (1.0 - lam) * max_sim
            if mmr_score > best_mmr:
                best_mmr = mmr_score
                best_pos = pos
        selected_idx.append(remaining.pop(best_pos))

    return [hits[i] for i in selected_idx]


def diversify_entities(
    hits: list[RagHit],
    *,
    max_per_entity: int = 3,
    near_dup_cosine: float = 0.85,
    recency_tie_margin: float = 0.03,
    tokenizer: SparseTokenizer | None = None,
) -> list[RagHit]:
    """L3.5 实体级去重与近重复版本折叠（防同一台股公司多期雷同备注刷屏挤占 Top-K，并保留最新期号优先）。

    规则：
      1. 仅对带实体主键（如 `tw_remarks` 的 `code`）的命中生效，其它来源原样透传；
      2. 同公司若存在得分相近（差值 <= `recency_tie_margin`）的多条备注，优先按 `date_int` 倒序保留最新期；
      3. 同公司与已入选代表备注稀疏余弦 >= `near_dup_cosine` 的历史雷同版本，或超过 `max_per_entity` 的条目，
         均降权移入队尾 `overflow`（不丢弃，既保 Top-5 多样性又保 Recall@20）。
    """
    if len(hits) <= 2 or max_per_entity <= 0:
        return list(hits)

    tok = tokenizer or SparseTokenizer()
    working = list(hits)

    # 同实体得分近似平手时优先最新期号（如 2026-11 优先于 2025-04 雷同备注）
    by_entity_idx: dict[str, list[int]] = {}
    for idx, h in enumerate(working):
        if h.section == "tw_remarks":
            code = str((h.item or {}).get("code") or "").strip()
            if code:
                by_entity_idx.setdefault(code, []).append(idx)

    for idxs in by_entity_idx.values():
        if len(idxs) < 2:
            continue
        top_score = working[idxs[0]].score
        near_top = [i for i in idxs if (top_score - working[i].score) <= recency_tie_margin]
        if len(near_top) > 1:
            ordered_items = sorted(
                (working[i] for i in near_top),
                key=lambda h: (-normalize_date_int(h.date_str), -h.score),
            )
            for slot, h in zip(near_top, ordered_items):
                working[slot] = h

    primary: list[RagHit] = []
    overflow: list[RagHit] = []
    kept_vecs: dict[str, list[SparseVectorData]] = {}

    for h in working:
        if h.section != "tw_remarks":
            primary.append(h)
            continue
        code = str((h.item or {}).get("code") or "").strip()
        if not code:
            primary.append(h)
            continue

        prev_vecs = kept_vecs.setdefault(code, [])
        if len(prev_vecs) >= max_per_entity:
            overflow.append(h)
            continue

        cur_vec = tok.encode(str((h.item or {}).get("remark") or h.rerank_text), expand_synonyms=False)
        if prev_vecs and any(sparse_cosine(cur_vec, pv) >= near_dup_cosine for pv in prev_vecs):
            overflow.append(h)
            continue

        prev_vecs.append(cur_vec)
        primary.append(h)

    return primary + overflow


def _should_skip_rerank(
    query: str,
    candidates: list[RagHit],
    query_sparse: SparseVectorData,
    tokenizer: SparseTokenizer,
    *,
    margin_ratio: float = 1.20,
) -> bool:
    """自适应精排短路判定：仅在高置信度精确命中或 Top-1 显著断层领先时跳过远程 Reranker 省耗时。"""
    if len(candidates) <= 1:
        return True
    top1 = candidates[0]
    top2 = candidates[1]

    # 1. 查询显式包含 4 位台股代码且 Top-1 精确命中该公司
    tickers = _TICKER_RE.findall(query or "")
    top1_code = str((top1.item or {}).get("code") or "").strip()
    if tickers and top1_code and top1_code in tickers:
        return True

    # 2. Top-1 相对 Top-2 呈显著断层领先，且 Top-1 与查询稀疏词元重合度充足
    if top2.score > 1e-9 and (top1.score / top2.score) >= float(margin_ratio):
        q_idx = set(query_sparse.indices)
        if q_idx:
            d_idx = set(tokenizer.encode(top1.rerank_text or str(top1.item), expand_synonyms=False).indices)
            overlap = len(q_idx.intersection(d_idx)) / max(1, len(q_idx))
            if overlap >= 0.35:
                return True
    return False


class HybridRetriever:
    """十亿级同构四级漏斗检索器（线程安全，可被并发工具槽共用）。"""

    def __init__(
        self,
        *,
        store: VectorStore | None = None,
        embedder: EmbeddingClient | None = None,
        reranker: RerankerClient | None = None,
        tokenizer: SparseTokenizer | None = None,
        prefetch_limit: int = 60,
        rerank_candidates: int = 15,
        max_rerank_chars: int = 560,
        mmr_lambda: float = 0.80,
        max_per_entity: int = 3,
    ) -> None:
        self.store = store or QdrantVectorStore()
        self.embedder = embedder if embedder is not None else EmbeddingClient()
        self.reranker = reranker if reranker is not None else RerankerClient()
        self.tokenizer = tokenizer or SparseTokenizer()
        self.prefetch_limit = max(10, int(prefetch_limit))
        self.rerank_candidates = max(5, int(rerank_candidates))
        self.max_rerank_chars = max(200, int(max_rerank_chars))
        self.mmr_lambda = float(mmr_lambda)
        self.max_per_entity = max(0, int(max_per_entity))

    def close(self) -> None:
        """释放底层 Qdrant / Embedding / Reranker 连接池资源（幂等）。"""
        for comp in (self.embedder, self.reranker, self.store):
            close_fn = getattr(comp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:  # noqa: BLE001
                    pass

    def __enter__(self) -> HybridRetriever:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def retrieve(
        self,
        query: str,
        *,
        filters: SearchFilters | None = None,
        limit: int = 8,
        mode: str = "hybrid",
        fusion: str = "dbsf",
        use_rerank: bool = True,
        use_mmr: bool = True,
        use_entity_diversity: bool = True,
        use_embed_cache: bool = True,
        adaptive_rerank: bool = False,
        adaptive_margin_ratio: float = 1.25,
        multi_query: bool = True,
        use_hyde: bool = False,
        hyde_llm_fn: Callable[[str], str] | None = None,
        time_decay_weight: float = 0.0,
        time_decay_target: int = 0,
        time_decay_scale: float = 10000.0,
        server_group_by: str = "",
        server_group_size: int = 2,
        mmr_lambda: float | None = None,
        prefetch_limit: int | None = None,
        rerank_candidates: int | None = None,
        exact: bool = False,
        quant_profile: str | None = None,
    ) -> tuple[list[RagHit], RetrievalMeta]:
        """执行四级漏斗检索，返回 (命中列表, 追踪元信息)。"""
        t_total = time.monotonic()
        q = (query or "").strip()
        if not q:
            return [], RetrievalMeta(
                mode="sql_like_fallback",
                degraded=True,
                degrade_reason="empty_query",
            )

        req_mode = (mode or "hybrid").strip().lower()
        if req_mode not in ("hybrid", "dense", "sparse"):
            raise ValueError(f"不支持的检索模式: {mode!r}（仅支持 hybrid / dense / sparse）")

        eff_limit = max(1, int(limit))
        eff_prefetch = max(eff_limit * 2, int(prefetch_limit or self.prefetch_limit))
        eff_rerank_n = max(eff_limit, int(rerank_candidates or self.rerank_candidates))
        eff_lambda = self.mmr_lambda if mmr_lambda is None else float(mmr_lambda)

        degraded = False
        degrade_reasons: list[str] = []
        embed_ms = 0.0
        qdrant_ms = 0.0
        rerank_ms = 0.0
        rerank_skipped = False

        # L0: 查询变换（可选 Multi-Query 拆解 / HyDE 假设文档）+ Sparse/Dense 编码
        subqueries = expand_multi_query(q) if multi_query else [q]
        hyde_passage = generate_hyde_passage(q, llm_fn=hyde_llm_fn) if use_hyde else ""
        # 每条检索分支：(文本, 是否以文档样式编码(HyDE), 跨分支融合权重)
        branches: list[tuple[str, bool, float]] = [(subqueries[0], False, 1.0)]
        for sq in subqueries[1:]:
            branches.append((sq, False, 0.7))
        if hyde_passage:
            branches.append((hyde_passage, True, 0.75))

        sparse_vecs = [
            self.tokenizer.encode_query(txt)
            if req_mode in ("hybrid", "sparse")
            else SparseVectorData(indices=[], values=[])
            for txt, _, _ in branches
        ]
        primary_sparse = sparse_vecs[0]

        dense_vecs: list[list[float] | None] = [None] * len(branches)
        store_mode = "hybrid"

        if req_mode == "sparse":
            store_mode = "sparse_only"
        elif req_mode in ("hybrid", "dense"):
            t_emb = time.monotonic()
            if self.embedder is not None and self.embedder.is_configured:
                try:
                    if len(branches) == 1:
                        try:
                            dense_vecs[0] = self.embedder.embed_query(q, use_cache=use_embed_cache)
                        except TypeError:
                            dense_vecs[0] = self.embedder.embed_query(q)
                    else:
                        # 多分支一次批量 Embedding，避免增加网络往返次数
                        batch_inputs = [
                            txt if is_doc else self.embedder.format_query(txt)
                            for txt, is_doc, _ in branches
                        ]
                        vecs = self.embedder.embed_documents(batch_inputs, batch_size=len(batch_inputs), concurrency=1)
                        for idx, v in enumerate(vecs):
                            dense_vecs[idx] = v
                except Exception as exc:  # noqa: BLE001
                    err_s = config.redact_secrets(f"{type(exc).__name__}: {exc}")[:160]
                    if req_mode == "dense":
                        raise RuntimeError(f"Dense Embedding 失败: {err_s}") from exc
                    degraded = True
                    degrade_reasons.append(f"embed_fallback_sparse:{err_s}")
                    store_mode = "sparse_only"
            else:
                if req_mode == "dense":
                    raise RuntimeError("Embedding API Key 未配置，无法执行 dense 模式检索")
                degraded = True
                degrade_reasons.append("embed_unconfigured_fallback_sparse")
                store_mode = "sparse_only"
            embed_ms = (time.monotonic() - t_emb) * 1000.0

        if req_mode == "dense":
            store_mode = "dense_only"
        elif store_mode == "hybrid" and primary_sparse.is_empty and dense_vecs[0] is not None:
            store_mode = "dense_only"

        # 服务端原生分组：仅当字段对当前 source 有意义时启用（如 tw_remarks 按 code 分组，避免 news/archive 无 code 塌缩）
        eff_group_by = (server_group_by or "").strip()
        if eff_group_by == "code" and (filters is None or filters.normalized_source() != "tw_remarks"):
            eff_group_by = ""

        # L1: Qdrant 粗排召回（单分支单往返；多分支在内层为 DBSF 时直接按分支权重累加内层 DBSF 分保留置信度尖峰，其余回退加权 RRF）
        t_q = time.monotonic()
        eff_fusion = (fusion or "rrf").strip().lower()
        fusion_limit = max(eff_rerank_n * 2, eff_limit * 3, 40)

        def _query_one(dvec: list[float] | None, svec: SparseVectorData) -> list[RawSearchHit]:
            return self.store.search_hybrid(
                dense_vector=dvec,
                sparse_indices=svec.indices if not svec.is_empty else None,
                sparse_values=svec.values if not svec.is_empty else None,
                filters=filters,
                limit=fusion_limit,
                prefetch_limit=eff_prefetch,
                mode=store_mode,
                fusion=eff_fusion,
                exact=exact,
                quant_profile=quant_profile,
                time_decay_weight=time_decay_weight,
                time_decay_target=time_decay_target,
                time_decay_scale=time_decay_scale,
                group_by=eff_group_by,
                group_size=server_group_size,
            )

        if len(branches) == 1:
            raw_hits = _query_one(dense_vecs[0], sparse_vecs[0])
        else:
            use_weighted_dbsf_sum = (
                store_mode == "hybrid"
                and eff_fusion == "dbsf"
                and all(d is not None and not s.is_empty for d, s in zip(dense_vecs, sparse_vecs))
            )
            fused_scores: dict[str, float] = {}
            best_raw: dict[str, RawSearchHit] = {}
            for (_, _, weight), dvec, svec in zip(branches, dense_vecs, sparse_vecs):
                branch_hits = _query_one(dvec, svec)
                for rank_i, rh in enumerate(branch_hits, start=1):
                    delta = (weight * float(rh.score)) if use_weighted_dbsf_sum else (weight / (60.0 + rank_i))
                    fused_scores[rh.point_id] = fused_scores.get(rh.point_id, 0.0) + delta
                    if rh.point_id not in best_raw:
                        best_raw[rh.point_id] = rh
            ordered_pids = sorted(fused_scores.items(), key=lambda kv: (-kv[1], kv[0]))[:fusion_limit]
            raw_hits = [
                RawSearchHit(
                    point_id=pid,
                    score=sc,
                    payload=best_raw[pid].payload,
                    dense_vector=best_raw[pid].dense_vector,
                )
                for pid, sc in ordered_pids
            ]
        qdrant_ms = (time.monotonic() - t_q) * 1000.0

        hits = [_hit_from_raw(r) for r in raw_hits]
        fused_count = len(hits)

        # 轻量统计通道命中情况（零额外网络请求）
        if store_mode == "dense_only":
            dense_hits_count, sparse_hits_count = fused_count, 0
        elif store_mode == "sparse_only":
            dense_hits_count, sparse_hits_count = 0, fused_count
        else:
            q_idx_set = set(primary_sparse.indices)
            sparse_overlap = sum(
                1
                for h in hits
                if q_idx_set.intersection(self.tokenizer.encode(h.rerank_text, expand_synonyms=False).indices)
            )
            dense_hits_count = fused_count
            sparse_hits_count = sparse_overlap

        # L2: 去重 + 温和 MMR 多样性精选（不在精排前过早折叠同实体，让 Cross-Encoder 看到完整候选池）
        deduped = deduplicate_hits(hits)
        if use_mmr and len(deduped) > 2:
            candidates = mmr_select(
                deduped,
                k=eff_rerank_n,
                lambda_mult=eff_lambda,
                tokenizer=self.tokenizer,
            )
        else:
            candidates = deduped[:eff_rerank_n]

        # L3: Cross-Encoder Reranker 精排（可选自适应短路省耗时；严格 Fail-Open）
        reranked_ok = False
        if (
            use_rerank
            and self.reranker is not None
            and self.reranker.is_configured
            and len(candidates) > 1
        ):
            if adaptive_rerank and _should_skip_rerank(
                q,
                candidates,
                primary_sparse,
                self.tokenizer,
                margin_ratio=adaptive_margin_ratio,
            ):
                rerank_skipped = True
            else:
                t_rr = time.monotonic()
                rr_docs = [(c.rerank_text or str(c.item))[: self.max_rerank_chars] for c in candidates]
                ranked_pairs, err_reason = self.reranker.rerank_with_status(
                    q,
                    rr_docs,
                    top_n=len(candidates),
                )
                rerank_ms = (time.monotonic() - t_rr) * 1000.0
                if ranked_pairs:
                    reordered: list[RagHit] = []
                    for idx, sc in ranked_pairs:
                        if 0 <= idx < len(candidates):
                            h = candidates[idx]
                            h.rerank_score = sc
                            h.score = sc
                            reordered.append(h)
                    if reordered:
                        candidates = reordered
                        reranked_ok = True
                else:
                    degraded = True
                    degrade_reasons.append(f"rerank_fail_open:{err_reason or 'empty'}")

        if use_entity_diversity and self.max_per_entity > 0 and len(candidates) > 2:
            if reranked_ok:
                tie_margin = 0.03
            elif store_mode == "hybrid" and eff_fusion == "dbsf":
                tie_margin = 0.05
            else:
                tie_margin = 0.004
            candidates = diversify_entities(
                candidates,
                max_per_entity=self.max_per_entity,
                recency_tie_margin=tie_margin,
                tokenizer=self.tokenizer,
            )

        final_hits = candidates[:eff_limit]

        # L4: 归纳最终检索模式与延迟明细
        if store_mode == "hybrid":
            final_mode = (
                "hybrid_rerank"
                if reranked_ok
                else ("hybrid_dbsf" if eff_fusion == "dbsf" else "hybrid_rrf")
            )
        elif store_mode == "sparse_only":
            final_mode = "sparse_only"
        else:
            final_mode = "dense_only"

        total_ms = (time.monotonic() - t_total) * 1000.0
        meta = RetrievalMeta(
            mode=final_mode,
            degraded=degraded,
            degrade_reason="; ".join(degrade_reasons),
            dense_hits=dense_hits_count,
            sparse_hits=sparse_hits_count,
            fused_hits=fused_count,
            returned_hits=len(final_hits),
            rerank_skipped=rerank_skipped,
            subqueries_count=len(branches),
            latency_ms={
                "embed_ms": round(embed_ms, 2),
                "qdrant_ms": round(qdrant_ms, 2),
                "rerank_ms": round(rerank_ms, 2),
                "total_ms": round(total_ms, 2),
            },
            top_scores=[round(h.score, 6) for h in final_hits[:5]],
        )
        return final_hits, meta

    def retrieve_sections(
        self,
        query: str,
        *,
        source: str = "all",
        since_date: str = "",
        until_date: str = "",
        limit: int = 8,
        mode: str = "hybrid",
        use_rerank: bool = True,
        use_mmr: bool = True,
    ) -> tuple[dict[str, list[dict[str, Any]]], RetrievalMeta]:
        """按 search_texts 兼容的分 section 结构（news / archive / tw_remarks）返回命中条目。"""
        src = (source or "all").strip().lower()
        filters = SearchFilters(source=src, since_date=since_date, until_date=until_date)
        eff_limit = max(1, min(20, int(limit)))

        # source=all 时放宽精排输出上限，避免单一高基数源挤空其它分栏
        fetch_limit = max(eff_limit * 3, 24) if src == "all" else eff_limit
        rerank_cap = max(self.rerank_candidates, fetch_limit)

        hits, meta = self.retrieve(
            query,
            filters=filters,
            limit=fetch_limit,
            mode=mode,
            use_rerank=use_rerank,
            use_mmr=use_mmr,
            rerank_candidates=rerank_cap,
        )

        payload: dict[str, list[dict[str, Any]]] = {}
        if src == "news":
            payload["news"] = []
        elif src in ("archive", "korea_flash", "vnfast"):
            payload["archive"] = []
        elif src == "tw_remarks":
            payload["tw_remarks"] = []

        for h in hits:
            sec = h.section if h.section in VALID_SECTIONS else "news"
            bucket = payload.setdefault(sec, [])
            if len(bucket) < eff_limit:
                bucket.append(dict(h.item))

        meta.returned_hits = sum(len(v) for v in payload.values())
        return payload, meta
