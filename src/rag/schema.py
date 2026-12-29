"""Hybrid RAG 核心数据契约（Scale-Invariant Scale Data Contracts）。

定义文档归一化模型、前置过滤条件、检索命中对象与四级漏斗追踪元信息，
确保离线摄取、Qdrant 存储、在线四级检索、MCP `search_texts` 适配与离线评测共用单一契约。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any
import uuid

# 固定业务命名空间 UUID，保证跨进程/跨主机相同 doc_key 生成完全一致的 Qdrant Point UUIDv5
RAG_NAMESPACE = uuid.UUID("7f3c8e40-2b11-4d5a-9b83-1029384756ab")

ACTIVE_ARCHIVE_SOURCES: tuple[str, ...] = ("korea_flash", "vnfast")
VALID_SECTIONS: tuple[str, ...] = ("news", "archive", "tw_remarks")
VALID_QUANT_PROFILES: tuple[str, ...] = ("fp32", "sq8", "bq")

_DATE_YMD_RE = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")
_DATE_YM_RE = re.compile(r"(\d{4})[-/](\d{1,2})\b")
_DATE_COMPACT_YMD_RE = re.compile(r"\b(\d{4})(\d{2})(\d{2})\b")
_DATE_COMPACT_YM_RE = re.compile(r"\b(\d{4})(\d{2})\b")


def make_point_id(doc_key: str) -> str:
    """基于稳定业务键生成确定性 UUIDv5 主键（幂等 upsert，杜绝重复写入）。"""
    return str(uuid.uuid5(RAG_NAMESPACE, str(doc_key)))


def normalize_date_int(date_str: str | None, *, end_of_month: bool = False) -> int:
    """将常见日期/月份字符串规范为 YYYYMMDD 整数，供 Qdrant IntegerIndex Range 前置过滤。

    规则：
      - '2025-11-20' / '2025-11-20T08:00' -> 20251120
      - '2025-11' -> 20251101（end_of_month=True 时为 20251131，便于 until_date 闭区间过滤）
      - 空串或不可解析 -> 0
    """
    s = (date_str or "").strip()
    if not s:
        return 0
    m = _DATE_YMD_RE.search(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1900 <= y <= 2199 and 1 <= mo <= 12 and 1 <= d <= 31:
            return y * 10000 + mo * 100 + d
    m = _DATE_YM_RE.search(s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1900 <= y <= 2199 and 1 <= mo <= 12:
            return y * 10000 + mo * 100 + (31 if end_of_month else 1)
    m = _DATE_COMPACT_YMD_RE.search(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1900 <= y <= 2199 and 1 <= mo <= 12 and 1 <= d <= 31:
            return y * 10000 + mo * 100 + d
    m = _DATE_COMPACT_YM_RE.search(s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1900 <= y <= 2199 and 1 <= mo <= 12:
            return y * 10000 + mo * 100 + (31 if end_of_month else 1)
    return 0


def compute_content_hash(embed_text: str, payload: dict[str, Any] | None = None) -> str:
    """计算文档文本与结构化载荷的 SHA-256 前 24 位指纹（驱动幂等增量更新）。"""
    h = hashlib.sha256()
    h.update((embed_text or "").encode("utf-8"))
    if payload is not None:
        h.update(b"\x00")
        h.update(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
    return h.hexdigest()[:24]


@dataclass(frozen=True)
class RagDocument:
    """归一化待索引文档（覆盖 news_event / text_archive 切块 / tw_revenue_monthly 聚合备注）。"""

    doc_key: str
    point_id: str
    section: str  # news | archive | tw_remarks
    source: str  # news | korea_flash | vnfast | tw_remarks
    parent_id: str
    chunk_index: int
    date_str: str
    date_int: int
    embed_text: str
    rerank_text: str
    content_hash: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_qdrant_payload(self) -> dict[str, Any]:
        """导出供 Qdrant 存储的扁平 Payload（保留可索引元数据与原始 search_texts 条目）。"""
        meta = dict(self.payload)
        meta.setdefault("doc_key", self.doc_key)
        meta.setdefault("section", self.section)
        meta.setdefault("source", self.source)
        meta.setdefault("parent_id", self.parent_id)
        meta.setdefault("chunk_index", self.chunk_index)
        meta.setdefault("date_str", self.date_str)
        meta.setdefault("date_int", self.date_int)
        meta.setdefault("rerank_text", self.rerank_text)
        meta.setdefault("content_hash", self.content_hash)
        return meta


@dataclass(frozen=True)
class SearchFilters:
    """前置元数据过滤契约（直译为 Qdrant Filtered HNSW Filter，杜绝后过滤空集）。"""

    source: str = "all"  # all | news | archive | korea_flash | vnfast | tw_remarks
    corpus: str = ""  # 可选粗粒度数据库/知识库域过滤（如 trade_pulse）
    source_type: str = ""  # 可选通用文档大类过滤（如 news / official_bulletin / company_disclosure）
    since_date: str = ""
    until_date: str = ""
    code: str = ""
    industry: str = ""
    price_type: str = ""
    china_sentiment: str = ""
    lang: str = ""

    def normalized_source(self) -> str:
        s = (self.source or "all").strip().lower()
        return s or "all"

    def since_date_int(self) -> int | None:
        val = normalize_date_int(self.since_date, end_of_month=False)
        return val if val > 0 else None

    def until_date_int(self) -> int | None:
        val = normalize_date_int(self.until_date, end_of_month=True)
        return val if val > 0 else None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"source": self.normalized_source()}
        for k in (
            "corpus",
            "source_type",
            "since_date",
            "until_date",
            "code",
            "industry",
            "price_type",
            "china_sentiment",
            "lang",
        ):
            v = getattr(self, k, "")
            if v:
                out[k] = v
        return out


@dataclass
class RagHit:
    """单条检索命中结果（与 search_texts 单条 item 结构 100% 兼容）。"""

    doc_key: str
    section: str
    source: str
    score: float
    rrf_score: float
    rerank_score: float | None = None
    parent_id: str = ""
    chunk_index: int = 0
    date_str: str = ""
    rerank_text: str = ""
    dedup_key: str = ""
    item: dict[str, Any] = field(default_factory=dict)
    dense_vector: list[float] | None = None


@dataclass
class RetrievalMeta:
    """单次检索全链路可观测摘要（供 CLI 诊断、Langfuse Retriever Span 与离线评测共用）。"""

    mode: str  # hybrid_rerank | hybrid_rrf | sparse_only | dense_only | sql_like_fallback
    degraded: bool = False
    degrade_reason: str = ""
    dense_hits: int = 0
    sparse_hits: int = 0
    fused_hits: int = 0
    returned_hits: int = 0
    rerank_skipped: bool = False
    subqueries_count: int = 1
    latency_ms: dict[str, float] = field(
        default_factory=lambda: {"embed_ms": 0.0, "qdrant_ms": 0.0, "rerank_ms": 0.0, "total_ms": 0.0}
    )
    top_scores: list[float] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "degraded": self.degraded,
            "degrade_reason": self.degrade_reason,
            "dense_hits": self.dense_hits,
            "sparse_hits": self.sparse_hits,
            "fused_hits": self.fused_hits,
            "returned_hits": self.returned_hits,
            "rerank_skipped": self.rerank_skipped,
            "subqueries_count": self.subqueries_count,
            "latency_ms": {k: round(float(v), 2) for k, v in self.latency_ms.items()},
            "top_scores": [round(float(s), 6) for s in self.top_scores],
        }
