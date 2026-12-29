"""十亿级同构 Qdrant 向量存储抽象层与实现（含零依赖 InMemoryVectorStore 供 0-Token 单测）。

核心十亿级架构特性：
  - Dense 命名向量：1024d Cosine + `on_disk=True` + HNSW(`m=16, ef_construct=128`)；
  - 可切换量化策略：`fp32` / `sq8` (INT8, `quantile=0.99, always_ram=True`) / `bq` (1-bit, `always_ram=True`)；
  - 查询时按档位启用 `QuantizationSearchParams(rescore=True)`，BQ 档额外启用 `oversampling=4.0`；
  - Sparse 命名向量：`Modifier.IDF` 服务端全局动态 BM25 稀疏倒排；
  - 单 Collection 物理聚簇：`source` 启用 `KeywordIndexParams(is_tenant=True)`，`date_int` 启用 `range=True`；
  - 严格前置过滤（Filtered HNSW）与维度防混写校验（禁用 deprecated `recreate_collection`）。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass
import datetime as _dt
import math
from typing import Any, Sequence

from .. import config
from .schema import ACTIVE_ARCHIVE_SOURCES, SearchFilters, VALID_QUANT_PROFILES


@dataclass
class RawSearchHit:
    """底层向量存储返回的单条原始命中。"""

    point_id: str
    score: float
    payload: dict[str, Any]
    dense_vector: list[float] | None = None


class VectorStore(ABC):
    """向量存储抽象协议（解耦 Qdrant，便于 0-Token 单测与未来扩展其它后端）。"""

    @abstractmethod
    def ensure_collection(
        self,
        *,
        quant_profile: str | None = None,
        recreate: bool = False,
    ) -> dict[str, Any]:
        """幂等创建/校验目标 Collection、量化配置与全部 Payload 索引。"""

    @abstractmethod
    def upsert_points(
        self,
        points: Sequence[dict[str, Any]],
        *,
        batch_size: int = 128,
    ) -> int:
        """批量幂等写入向量点（每个点含 id、dense、sparse、payload）。"""

    @abstractmethod
    def delete_points(
        self,
        point_ids: Sequence[str],
        *,
        batch_size: int = 256,
    ) -> int:
        """批量删除指定 point_id 列表（墓碑清理）。"""

    @abstractmethod
    def search_hybrid(
        self,
        *,
        dense_vector: list[float] | None = None,
        sparse_indices: list[int] | None = None,
        sparse_values: list[float] | None = None,
        filters: SearchFilters | None = None,
        limit: int = 25,
        prefetch_limit: int = 60,
        mode: str = "hybrid",
        fusion: str = "rrf",
        exact: bool = False,
        quant_profile: str | None = None,
        hnsw_ef: int | None = None,
        time_decay_weight: float = 0.0,
        time_decay_target: int = 0,
        time_decay_scale: float = 10000.0,
        group_by: str = "",
        group_size: int = 2,
        with_vectors: bool = False,
    ) -> list[RawSearchHit]:
        """执行 hybrid / dense_only / sparse_only 前置过滤检索（支持时效衰减公式与服务端分组）。"""

    @abstractmethod
    def collection_stats(self) -> dict[str, Any]:
        """读取集合点数、索引向量数、段数、状态与维度。"""

    @abstractmethod
    def health_check(self) -> bool:
        """快速探活底层向量服务是否可达。"""


class QdrantVectorStore(VectorStore):
    """基于官方 qdrant-client 的十亿级同构存储实现。"""

    def __init__(
        self,
        *,
        url: str | None = None,
        api_key: str | None = None,
        collection: str | None = None,
        dim: int | None = None,
        quant_profile: str | None = None,
        hnsw_ef: int = 128,
        prefer_grpc: bool | None = None,
        timeout_s: float = 15.0,
        client: Any | None = None,
    ) -> None:
        self.url = (config.qdrant_url() if url is None else url).rstrip("/")
        self.api_key = config.qdrant_api_key() if api_key is None else api_key.strip()
        self.collection = (config.qdrant_collection() if collection is None else collection).strip()
        self.dim = config.embedding_dim() if dim is None else int(dim)
        raw_q = (config.qdrant_quant_profile() if quant_profile is None else quant_profile).strip().lower()
        self.quant_profile = raw_q if raw_q in VALID_QUANT_PROFILES else "sq8"
        self.hnsw_ef = max(16, int(hnsw_ef))
        self.prefer_grpc = config.qdrant_prefer_grpc() if prefer_grpc is None else bool(prefer_grpc)
        self.timeout_s = float(timeout_s)
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.url:
            raise RuntimeError("TPA_QDRANT_URL 未配置，无法连接 Qdrant")
        from qdrant_client import QdrantClient

        # 绝不向 QdrantClient 传空串 api_key
        eff_key = self.api_key if self.api_key else None
        self._client = QdrantClient(
            url=self.url,
            api_key=eff_key,
            timeout=self.timeout_s,
            prefer_grpc=self.prefer_grpc,
            check_compatibility=False,
        )
        return self._client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    @staticmethod
    def _build_quantization_config(profile: str) -> Any:
        from qdrant_client import models

        p = profile.strip().lower()
        if p == "fp32":
            return None
        if p == "bq":
            return models.BinaryQuantization(
                binary=models.BinaryQuantizationConfig(always_ram=True),
            )
        # 默认 sq8：INT8 标量量化常驻 RAM + 原向量 on_disk + 查询期 Rescore
        return models.ScalarQuantization(
            scalar=models.ScalarQuantizationConfig(
                type=models.ScalarType.INT8,
                quantile=0.99,
                always_ram=True,
            ),
        )

    @staticmethod
    def _extract_existing_dense_dim(info: Any) -> int | None:
        try:
            vectors = info.config.params.vectors
            if isinstance(vectors, dict) and "dense" in vectors:
                return int(vectors["dense"].size)
            if hasattr(vectors, "size"):
                return int(vectors.size)
        except Exception:  # noqa: BLE001
            return None
        return None

    def _ensure_payload_indexes(self, client: Any) -> None:
        from qdrant_client import models

        indexes: tuple[tuple[str, Any], ...] = (
            ("source", models.KeywordIndexParams(type="keyword", is_tenant=True)),
            ("date_int", models.IntegerIndexParams(type="integer", range=True)),
            ("corpus", models.KeywordIndexParams(type="keyword")),
            ("source_type", models.KeywordIndexParams(type="keyword")),
            ("section", models.KeywordIndexParams(type="keyword")),
            ("parent_id", models.KeywordIndexParams(type="keyword")),
            ("code", models.KeywordIndexParams(type="keyword")),
            ("industry", models.KeywordIndexParams(type="keyword")),
            ("price_type", models.KeywordIndexParams(type="keyword")),
            ("china_sentiment", models.KeywordIndexParams(type="keyword")),
            ("lang", models.KeywordIndexParams(type="keyword")),
        )
        for field_name, schema in indexes:
            client.create_payload_index(
                collection_name=self.collection,
                field_name=field_name,
                field_schema=schema,
                wait=True,
            )

    def ensure_collection(
        self,
        *,
        quant_profile: str | None = None,
        recreate: bool = False,
    ) -> dict[str, Any]:
        from qdrant_client import models

        profile = (quant_profile or self.quant_profile).strip().lower()
        if profile not in VALID_QUANT_PROFILES:
            raise ValueError(f"不支持的量化档位: {profile!r}（仅支持 {VALID_QUANT_PROFILES}）")
        self.quant_profile = profile

        client = self._get_client()
        exists = bool(client.collection_exists(self.collection))
        if exists and recreate:
            client.delete_collection(self.collection)
            exists = False

        created = False
        if exists:
            info = client.get_collection(self.collection)
            existing_dim = self._extract_existing_dense_dim(info)
            if existing_dim is not None and existing_dim != self.dim:
                raise ValueError(
                    f"Qdrant 集合 {self.collection!r} 的 dense 向量维度为 {existing_dim}，"
                    f"与当前配置的 TPA_EMBEDDING_DIM={self.dim} 不一致！禁止静默混写；"
                    f"请升级版本集合名（如 {self.collection}_v2）实现蓝绿切换，或显式 --full-rebuild 重建。"
                )
        else:
            client.create_collection(
                collection_name=self.collection,
                vectors_config={
                    "dense": models.VectorParams(
                        size=self.dim,
                        distance=models.Distance.COSINE,
                        on_disk=True,
                        hnsw_config=models.HnswConfigDiff(m=16, ef_construct=128),
                    ),
                },
                sparse_vectors_config={
                    "sparse": models.SparseVectorParams(modifier=models.Modifier.IDF),
                },
                quantization_config=self._build_quantization_config(profile),
                on_disk_payload=True,
            )
            created = True

        self._ensure_payload_indexes(client)
        return {
            "collection": self.collection,
            "created": created,
            "dim": self.dim,
            "quant_profile": profile,
        }

    def build_filter(self, filters: SearchFilters | None) -> Any:
        if filters is None:
            return None
        from qdrant_client import models

        must: list[Any] = []
        src = filters.normalized_source()
        if src == "archive":
            must.append(
                models.FieldCondition(
                    key="source",
                    match=models.MatchAny(any=list(ACTIVE_ARCHIVE_SOURCES)),
                )
            )
        elif src != "all":
            must.append(
                models.FieldCondition(
                    key="source",
                    match=models.MatchValue(value=src),
                )
            )

        since_int = filters.since_date_int()
        until_int = filters.until_date_int()
        if since_int is not None or until_int is not None:
            must.append(
                models.FieldCondition(
                    key="date_int",
                    range=models.Range(gte=since_int, lte=until_int),
                )
            )

        for key in ("corpus", "source_type", "code", "industry", "price_type", "china_sentiment", "lang"):
            val = (getattr(filters, key, "") or "").strip()
            if val:
                must.append(
                    models.FieldCondition(
                        key=key,
                        match=models.MatchValue(value=val),
                    )
                )

        return models.Filter(must=must) if must else None

    def _build_dense_search_params(
        self,
        *,
        exact: bool,
        quant_profile: str | None,
        hnsw_ef: int | None = None,
    ) -> Any:
        from qdrant_client import models

        if exact:
            return models.SearchParams(exact=True)
        eff_ef = max(16, int(hnsw_ef or self.hnsw_ef))
        p = (quant_profile or self.quant_profile).strip().lower()
        if p == "bq":
            return models.SearchParams(
                hnsw_ef=eff_ef,
                quantization=models.QuantizationSearchParams(rescore=True, oversampling=4.0),
            )
        if p == "sq8":
            return models.SearchParams(
                hnsw_ef=eff_ef,
                quantization=models.QuantizationSearchParams(rescore=True, oversampling=2.0),
            )
        return models.SearchParams(hnsw_ef=eff_ef)

    def upsert_points(
        self,
        points: Sequence[dict[str, Any]],
        *,
        batch_size: int = 128,
    ) -> int:
        if not points:
            return 0
        from qdrant_client import models

        client = self._get_client()
        bs = max(1, int(batch_size))
        total = 0
        for i in range(0, len(points), bs):
            chunk = points[i : i + bs]
            q_points: list[Any] = []
            for p in chunk:
                vec_map: dict[str, Any] = {}
                if p.get("dense") is not None:
                    vec_map["dense"] = p["dense"]
                sp = p.get("sparse")
                if isinstance(sp, dict) and sp.get("indices"):
                    vec_map["sparse"] = models.SparseVector(
                        indices=list(sp["indices"]),
                        values=list(sp["values"]),
                    )
                q_points.append(
                    models.PointStruct(
                        id=str(p["id"]),
                        vector=vec_map,
                        payload=dict(p.get("payload") or {}),
                    )
                )
            client.upsert(collection_name=self.collection, points=q_points, wait=True)
            total += len(q_points)
        return total

    def delete_points(
        self,
        point_ids: Sequence[str],
        *,
        batch_size: int = 256,
    ) -> int:
        if not point_ids:
            return 0
        from qdrant_client import models

        client = self._get_client()
        bs = max(1, int(batch_size))
        total = 0
        for i in range(0, len(point_ids), bs):
            batch = [str(pid) for pid in point_ids[i : i + bs]]
            client.delete(
                collection_name=self.collection,
                points_selector=models.PointIdsList(points=batch),
                wait=True,
            )
            total += len(batch)
        return total

    def search_hybrid(
        self,
        *,
        dense_vector: list[float] | None = None,
        sparse_indices: list[int] | None = None,
        sparse_values: list[float] | None = None,
        filters: SearchFilters | None = None,
        limit: int = 25,
        prefetch_limit: int = 60,
        mode: str = "hybrid",
        fusion: str = "rrf",
        exact: bool = False,
        quant_profile: str | None = None,
        hnsw_ef: int | None = None,
        time_decay_weight: float = 0.0,
        time_decay_target: int = 0,
        time_decay_scale: float = 10000.0,
        group_by: str = "",
        group_size: int = 2,
        with_vectors: bool = False,
    ) -> list[RawSearchHit]:
        from qdrant_client import models

        client = self._get_client()
        qfilter = self.build_filter(filters)
        dense_params = self._build_dense_search_params(
            exact=exact,
            quant_profile=quant_profile,
            hnsw_ef=hnsw_ef,
        )
        has_dense = dense_vector is not None and len(dense_vector) > 0
        has_sparse = bool(sparse_indices and sparse_values and len(sparse_indices) == len(sparse_values))
        eff_limit = max(1, int(limit))
        eff_prefetch = max(eff_limit, int(prefetch_limit))
        fusion_enum = (
            models.Fusion.DBSF
            if (fusion or "rrf").strip().lower() == "dbsf"
            else models.Fusion.RRF
        )
        decay_w = max(0.0, float(time_decay_weight or 0.0))
        eff_group_by = (group_by or "").strip()
        eff_group_size = max(1, int(group_size or 2))

        def _build_decay_formula() -> Any:
            target_int = int(time_decay_target) if time_decay_target else int(_dt.date.today().strftime("%Y%m%d"))
            scale_val = max(100.0, float(time_decay_scale or 10000.0))
            return models.FormulaQuery(
                formula=models.SumExpression(
                    sum=[
                        "$score",
                        models.MultExpression(
                            mult=[
                                decay_w,
                                models.ExpDecayExpression(
                                    exp_decay=models.DecayParamsExpression(
                                        x="date_int",
                                        target=target_int,
                                        scale=scale_val,
                                        midpoint=0.5,
                                    )
                                ),
                            ]
                        ),
                    ]
                )
            )

        def _exec_query(
            *,
            prefetch: Any = None,
            query: Any = None,
            using: str | None = None,
            query_filter: Any = None,
            search_params: Any = None,
        ) -> list[Any]:
            if eff_group_by:
                # Qdrant 服务端原生分组查询（如按 code 每公司最多返回 group_size 条）
                n_groups = max(1, math.ceil(eff_limit / eff_group_size))
                grp_resp = client.query_points_groups(
                    collection_name=self.collection,
                    group_by=eff_group_by,
                    group_size=eff_group_size,
                    limit=n_groups,
                    prefetch=prefetch,
                    query=query,
                    using=using,
                    query_filter=query_filter,
                    search_params=search_params,
                    with_payload=True,
                    with_vectors=with_vectors,
                )
                flat: list[Any] = []
                for g in getattr(grp_resp, "groups", ()) or ():
                    flat.extend(getattr(g, "hits", ()) or ())
                flat.sort(key=lambda pt: float(getattr(pt, "score", 0.0)), reverse=True)
                return flat[:eff_limit]

            resp = client.query_points(
                collection_name=self.collection,
                prefetch=prefetch,
                query=query,
                using=using,
                query_filter=query_filter,
                search_params=search_params,
                limit=eff_limit,
                with_payload=True,
                with_vectors=with_vectors,
            )
            return list(getattr(resp, "points", ()) or ())

        eff_mode = (mode or "hybrid").strip().lower()
        points_out: list[Any] = []
        if eff_mode == "hybrid":
            if has_dense and has_sparse:
                base_prefetches = [
                    models.Prefetch(
                        query=dense_vector,
                        using="dense",
                        filter=qfilter,
                        limit=eff_prefetch,
                        params=dense_params,
                    ),
                    models.Prefetch(
                        query=models.SparseVector(indices=sparse_indices, values=sparse_values),
                        using="sparse",
                        filter=qfilter,
                        limit=eff_prefetch,
                    ),
                ]
                if decay_w > 0.0:
                    points_out = _exec_query(
                        prefetch=models.Prefetch(
                            prefetch=base_prefetches,
                            query=models.FusionQuery(fusion=fusion_enum),
                            limit=eff_prefetch,
                        ),
                        query=_build_decay_formula(),
                    )
                else:
                    points_out = _exec_query(
                        prefetch=base_prefetches,
                        query=models.FusionQuery(fusion=fusion_enum),
                    )
            elif has_dense:
                if decay_w > 0.0:
                    points_out = _exec_query(
                        prefetch=models.Prefetch(
                            query=dense_vector,
                            using="dense",
                            filter=qfilter,
                            limit=eff_prefetch,
                            params=dense_params,
                        ),
                        query=_build_decay_formula(),
                    )
                else:
                    points_out = _exec_query(
                        query=dense_vector,
                        using="dense",
                        query_filter=qfilter,
                        search_params=dense_params,
                    )
            elif has_sparse:
                points_out = _exec_query(
                    query=models.SparseVector(indices=sparse_indices, values=sparse_values),
                    using="sparse",
                    query_filter=qfilter,
                )
            else:
                return []
        elif eff_mode == "dense_only":
            if not has_dense:
                return []
            if decay_w > 0.0:
                points_out = _exec_query(
                    prefetch=models.Prefetch(
                        query=dense_vector,
                        using="dense",
                        filter=qfilter,
                        limit=eff_prefetch,
                        params=dense_params,
                    ),
                    query=_build_decay_formula(),
                )
            else:
                points_out = _exec_query(
                    query=dense_vector,
                    using="dense",
                    query_filter=qfilter,
                    search_params=dense_params,
                )
        elif eff_mode == "sparse_only":
            if not has_sparse:
                return []
            points_out = _exec_query(
                query=models.SparseVector(indices=sparse_indices, values=sparse_values),
                using="sparse",
                query_filter=qfilter,
            )
        else:
            raise ValueError(f"不支持的检索模式: {mode!r}")

        hits: list[RawSearchHit] = []
        for pt in points_out:
            vec = None
            if with_vectors:
                raw_vec = getattr(pt, "vector", None)
                if isinstance(raw_vec, dict) and isinstance(raw_vec.get("dense"), list):
                    vec = [float(x) for x in raw_vec["dense"]]
                elif isinstance(raw_vec, list):
                    vec = [float(x) for x in raw_vec]
            hits.append(
                RawSearchHit(
                    point_id=str(pt.id),
                    score=float(pt.score),
                    payload=dict(pt.payload or {}),
                    dense_vector=vec,
                )
            )
        return hits

    def collection_stats(self) -> dict[str, Any]:
        client = self._get_client()
        exists = bool(client.collection_exists(self.collection))
        if not exists:
            return {
                "exists": False,
                "collection": self.collection,
                "points_count": 0,
                "indexed_vectors_count": 0,
                "segments_count": 0,
                "status": "missing",
                "dim": None,
                "quant_profile": self.quant_profile,
            }
        info = client.get_collection(self.collection)
        q_cfg = getattr(info.config, "quantization_config", None)
        detected_q = "fp32"
        if q_cfg is not None:
            if getattr(q_cfg, "binary", None) is not None:
                detected_q = "bq"
            elif getattr(q_cfg, "scalar", None) is not None:
                detected_q = "sq8"
        return {
            "exists": True,
            "collection": self.collection,
            "points_count": int(getattr(info, "points_count", 0) or 0),
            "indexed_vectors_count": int(getattr(info, "indexed_vectors_count", 0) or 0),
            "segments_count": int(getattr(info, "segments_count", 0) or 0),
            "status": str(getattr(info, "status", "unknown")),
            "dim": self._extract_existing_dense_dim(info),
            "quant_profile": detected_q,
        }

    def health_check(self) -> bool:
        if self._client is not None:
            try:
                self._client.get_collections()
                return True
            except Exception:  # noqa: BLE001
                return False
        if not self.url:
            return False
        try:
            import httpx

            headers = {"api-key": self.api_key} if self.api_key else {}
            resp = httpx.get(f"{self.url}/readyz", headers=headers, timeout=1.5, trust_env=False)
            return 200 <= resp.status_code < 300
        except Exception:  # noqa: BLE001
            return False


class InMemoryVectorStore(VectorStore):
    """纯标准库内存向量存储（完整模拟 Dense Cosine + IDF Sparse + RRF + 前置过滤，专供 0-Token 单测）。"""

    def __init__(
        self,
        *,
        collection: str = "test_collection",
        dim: int = 8,
        quant_profile: str = "sq8",
    ) -> None:
        self.collection = collection
        self.dim = int(dim)
        self.quant_profile = quant_profile
        self.created = False
        self.points: dict[str, dict[str, Any]] = {}
        self.payload_indexes: list[str] = []

    def ensure_collection(
        self,
        *,
        quant_profile: str | None = None,
        recreate: bool = False,
    ) -> dict[str, Any]:
        if recreate:
            self.points.clear()
            self.created = False
        if self.created and self.points:
            for p in self.points.values():
                if p.get("dense") is not None and len(p["dense"]) != self.dim:
                    raise ValueError(
                        f"集合 {self.collection!r} dense 维度不一致: {len(p['dense'])} != {self.dim}"
                    )
                break
        if quant_profile:
            self.quant_profile = quant_profile
        newly_created = not self.created
        self.created = True
        self.payload_indexes = [
            "source", "date_int", "corpus", "source_type", "section", "parent_id",
            "code", "industry", "price_type", "china_sentiment", "lang",
        ]
        return {
            "collection": self.collection,
            "created": newly_created,
            "dim": self.dim,
            "quant_profile": self.quant_profile,
        }

    def upsert_points(
        self,
        points: Sequence[dict[str, Any]],
        *,
        batch_size: int = 128,
    ) -> int:
        del batch_size
        self.created = True
        for p in points:
            dense = p.get("dense")
            if dense is not None and len(dense) != self.dim:
                raise ValueError(f"dense 维度不匹配: {len(dense)} != {self.dim}")
            self.points[str(p["id"])] = {
                "id": str(p["id"]),
                "dense": list(dense) if dense is not None else None,
                "sparse": dict(p["sparse"]) if isinstance(p.get("sparse"), dict) else None,
                "payload": dict(p.get("payload") or {}),
            }
        return len(points)

    def delete_points(
        self,
        point_ids: Sequence[str],
        *,
        batch_size: int = 256,
    ) -> int:
        del batch_size
        removed = 0
        for pid in point_ids:
            if self.points.pop(str(pid), None) is not None:
                removed += 1
        return removed

    @staticmethod
    def _matches_filter(payload: dict[str, Any], filters: SearchFilters | None) -> bool:
        if filters is None:
            return True
        src = filters.normalized_source()
        p_src = str(payload.get("source") or "")
        if src == "archive":
            if p_src not in ACTIVE_ARCHIVE_SOURCES:
                return False
        elif src != "all" and p_src != src:
            return False

        date_int = int(payload.get("date_int") or 0)
        since_int = filters.since_date_int()
        until_int = filters.until_date_int()
        if since_int is not None and date_int < since_int:
            return False
        if until_int is not None and date_int > until_int:
            return False

        for key in ("corpus", "source_type", "code", "industry", "price_type", "china_sentiment", "lang"):
            want = (getattr(filters, key, "") or "").strip()
            if want and str(payload.get(key) or "") != want:
                return False
        return True

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if (na > 0.0 and nb > 0.0) else 0.0

    def search_hybrid(
        self,
        *,
        dense_vector: list[float] | None = None,
        sparse_indices: list[int] | None = None,
        sparse_values: list[float] | None = None,
        filters: SearchFilters | None = None,
        limit: int = 25,
        prefetch_limit: int = 60,
        mode: str = "hybrid",
        fusion: str = "rrf",
        exact: bool = False,
        quant_profile: str | None = None,
        hnsw_ef: int | None = None,
        time_decay_weight: float = 0.0,
        time_decay_target: int = 0,
        time_decay_scale: float = 10000.0,
        group_by: str = "",
        group_size: int = 2,
        with_vectors: bool = False,
    ) -> list[RawSearchHit]:
        del exact, quant_profile, hnsw_ef
        eligible = [p for p in self.points.values() if self._matches_filter(p["payload"], filters)]
        if not eligible:
            return []

        eff_limit = max(1, int(limit))
        eff_prefetch = max(eff_limit, int(prefetch_limit))

        # 计算全局 DF/IDF（模拟 Qdrant Modifier.IDF）
        total_docs = max(1, len(self.points))
        df: Counter[int] = Counter()
        for p in self.points.values():
            sp = p.get("sparse")
            if isinstance(sp, dict) and sp.get("indices"):
                for idx in sp["indices"]:
                    df[int(idx)] += 1

        def _dense_rank() -> list[tuple[str, float]]:
            if not dense_vector:
                return []
            scored: list[tuple[str, float]] = []
            for p in eligible:
                if p.get("dense") is not None:
                    scored.append((p["id"], self._cosine(dense_vector, p["dense"])))
            scored.sort(key=lambda x: (-x[1], x[0]))
            return scored[:eff_prefetch]

        def _sparse_rank() -> list[tuple[str, float]]:
            if not sparse_indices or not sparse_values:
                return []
            q_map = {int(i): float(v) for i, v in zip(sparse_indices, sparse_values)}
            scored: list[tuple[str, float]] = []
            for p in eligible:
                sp = p.get("sparse")
                if not isinstance(sp, dict) or not sp.get("indices"):
                    continue
                score = 0.0
                for idx, val in zip(sp["indices"], sp["values"]):
                    q_w = q_map.get(int(idx))
                    if q_w is not None:
                        idf = math.log((total_docs - df[int(idx)] + 0.5) / (df[int(idx)] + 0.5) + 1.0)
                        score += q_w * float(val) * idf
                if score > 0.0:
                    scored.append((p["id"], score))
            scored.sort(key=lambda x: (-x[1], x[0]))
            return scored[:eff_prefetch]

        eff_mode = (mode or "hybrid").strip().lower()
        if eff_mode == "dense_only":
            ranked = _dense_rank()
        elif eff_mode == "sparse_only":
            ranked = _sparse_rank()
        elif eff_mode == "hybrid":
            d_rank = _dense_rank()
            s_rank = _sparse_rank()
            if d_rank and s_rank:
                if (fusion or "rrf").strip().lower() == "dbsf":
                    # 模拟 Distribution-Based Score Fusion (z-score 归一化)
                    def _z_norm(pairs: list[tuple[str, float]]) -> dict[str, float]:
                        vals = [s for _, s in pairs]
                        mu = sum(vals) / max(1, len(vals))
                        var = sum((x - mu) ** 2 for x in vals) / max(1, len(vals))
                        std = math.sqrt(var) or 1.0
                        return {pid: (sc - mu) / (3.0 * std) + 0.5 for pid, sc in pairs}

                    dn, sn = _z_norm(d_rank), _z_norm(s_rank)
                    merged = {pid: dn.get(pid, 0.0) + sn.get(pid, 0.0) for pid in set(dn) | set(sn)}
                    ranked = sorted(merged.items(), key=lambda x: (-x[1], x[0]))
                else:
                    rrf: dict[str, float] = {}
                    for rank_idx, (pid, _) in enumerate(d_rank, start=1):
                        rrf[pid] = rrf.get(pid, 0.0) + 1.0 / (60.0 + rank_idx)
                    for rank_idx, (pid, _) in enumerate(s_rank, start=1):
                        rrf[pid] = rrf.get(pid, 0.0) + 1.0 / (60.0 + rank_idx)
                    ranked = sorted(rrf.items(), key=lambda x: (-x[1], x[0]))
            else:
                ranked = d_rank or s_rank
        else:
            raise ValueError(f"不支持的检索模式: {mode!r}")

        # 模拟 Qdrant FormulaQuery ExpDecayExpression
        decay_w = max(0.0, float(time_decay_weight or 0.0))
        if decay_w > 0.0 and ranked:
            target_int = int(time_decay_target) if time_decay_target else int(_dt.date.today().strftime("%Y%m%d"))
            scale_val = max(100.0, float(time_decay_scale or 10000.0))
            boosted = []
            for pid, sc in ranked:
                d_int = int(self.points[pid]["payload"].get("date_int") or 0)
                decay = (0.5 ** (abs(d_int - target_int) / scale_val)) if d_int > 0 else 0.0
                boosted.append((pid, sc + decay_w * decay))
            boosted.sort(key=lambda x: (-x[1], x[0]))
            ranked = boosted

        # 模拟 Qdrant query_points_groups
        eff_gb = (group_by or "").strip()
        if eff_gb and ranked:
            gsize = max(1, int(group_size or 2))
            seen_g: Counter[str] = Counter()
            grouped_out: list[tuple[str, float]] = []
            for pid, sc in ranked:
                gval = str(self.points[pid]["payload"].get(eff_gb) or pid)
                if seen_g[gval] < gsize:
                    seen_g[gval] += 1
                    grouped_out.append((pid, sc))
            ranked = grouped_out

        ranked = ranked[:eff_limit]

        return [
            RawSearchHit(
                point_id=pid,
                score=sc,
                payload=dict(self.points[pid]["payload"]),
                dense_vector=list(self.points[pid]["dense"]) if (with_vectors and self.points[pid].get("dense")) else None,
            )
            for pid, sc in ranked
        ]

    def collection_stats(self) -> dict[str, Any]:
        return {
            "exists": self.created,
            "collection": self.collection,
            "points_count": len(self.points),
            "indexed_vectors_count": len(self.points),
            "segments_count": 1 if self.points else 0,
            "status": "green" if self.created else "missing",
            "dim": self.dim if self.created else None,
            "quant_profile": self.quant_profile,
        }

    def health_check(self) -> bool:
        return True
