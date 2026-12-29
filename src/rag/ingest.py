"""只读生产库 → Qdrant 增量 Contextual 摄取管道（幂等 + 断点续传 + 孤儿墓碑清理）。

严守仓库红线：
  1. 仅经 `src/tools/query_db.py:ro_connect` 以 URI mode=ro 读取 `trade_pulse.db`，绝不写入主库；
  2. 同步状态持久化在 `scratch/rag_sync_state.json`（每批次原子替换落盘，支持 Ctrl-C 断点续传）；
  3. 仅索引现役公告源 `korea_flash` / `vnfast`（排除已停采 `motie`）；
  4. `tw_revenue_monthly` 按 `(code, TRIM(remark))` 聚合代表行并关联 `tw_remark_labels` 与
     `dim_twse_segments` / `company_segment_map.json`，拼装零 Token 确定性 Contextual Header。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import datetime as _dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Callable, Sequence

from .. import config
from ..tools import query_db as qdb
from .context import (
    CHINA_SIGNAL_LABELS,
    PRICE_SIGNAL_LABELS,
    build_document_context,
    render_contextual_text,
)
from .providers import EmbeddingClient
from .qdrant_store import QdrantVectorStore, VectorStore
from .schema import (
    ACTIVE_ARCHIVE_SOURCES,
    RagDocument,
    compute_content_hash,
    make_point_id,
    normalize_date_int,
)
from .tokenizer import SparseTokenizer, detect_lang

_DEFAULT_TW_PLACEHOLDERS: tuple[str, ...] = (
    "", "-", "—", "無", "无", "不適用", "N/A", "n/a", "NA", "0",
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？.!?;；\n])\s*")
# 清洗韩国政府官网公告头部导航栏固定噪声，提升首块向量信噪比
_KR_EGOV_BOILERPLATE_RE = re.compile(
    r"^(?:본문으로\s*바로가기|메인메뉴\s*바로가기).*?(?:보도자료\s*###\s*|보도자료\s+)",
    re.S,
)


def clean_archive_content(text: str) -> str:
    """剥离官方快报抓取正文前端的网页导航模板噪声，保留完整公告数据内容。"""
    s = (text or "").strip()
    if not s:
        return ""
    cleaned = _KR_EGOV_BOILERPLATE_RE.sub("", s, count=1).strip()
    return cleaned if len(cleaned) >= 40 else s

ALL_INGEST_SOURCES: tuple[str, ...] = ("news", "archive", "tw_remarks")


def default_sync_state_path() -> Path:
    """动态解析增量同步状态文件路径（随 config.SCRATCH 隔离，便于单测）。"""
    return config.SCRATCH / "rag_sync_state.json"


def _item_dedup_key(section: str, item: dict[str, Any]) -> str:
    """与 src/mcp/tools.py:text_item_dedup_key 保持完全一致的条目级去重键。"""
    if section == "news":
        return f"news:{str(item.get('published') or '').strip()}|{str(item.get('title') or '').strip()}"
    if section == "archive":
        return f"archive:{str(item.get('source') or '').strip()}|{str(item.get('item_key') or '').strip()}"
    return (
        f"tw_remarks:{str(item.get('year_month') or '').strip()}|"
        f"{str(item.get('code') or '').strip()}|{str(item.get('remark') or '').strip()[:80]}"
    )


def _load_segment_map(tp_root: Path) -> dict[str, str]:
    """从 runtime/skills/tp-console/company_segment_map.json 读取核验台股电子细分映射。"""
    candidates = [tp_root / "skills" / "tp-console" / "company_segment_map.json"]
    fallback = config.TP_ROOT / "skills" / "tp-console" / "company_segment_map.json"
    if fallback not in candidates:
        candidates.append(fallback)
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        segs = data.get("segments", data) if isinstance(data, dict) else {}
        if not isinstance(segs, dict):
            continue
        out: dict[str, str] = {}
        for code, val in segs.items():
            code_s = str(code).strip()
            if not code_s or code_s.startswith("_"):
                continue
            if isinstance(val, dict):
                seg_s = str(val.get("segment") or "").strip()
            else:
                seg_s = str(val or "").strip()
            if seg_s:
                out[code_s] = seg_s
        return out
    return {}


def chunk_text(text: str, *, chunk_chars: int = 600, overlap: int = 100) -> list[str]:
    """结构感知滑动切块（优先按段落与句边界切分，长句回退硬切并保持 overlap 上下文衔接）。"""
    cleaned = re.sub(r"\r\n?", "\n", (text or "").strip())
    if not cleaned:
        return []
    max_c = max(120, int(chunk_chars))
    ov = max(0, min(int(overlap), max_c // 2))
    if len(cleaned) <= max_c:
        return [cleaned]

    # 先按段落拆，再把过长段落按句边界拆
    units: list[str] = []
    for para in re.split(r"\n{2,}", cleaned):
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_c:
            units.append(para)
            continue
        sents = [s.strip() for s in _SENTENCE_SPLIT_RE.split(para) if s.strip()]
        for sent in sents:
            if len(sent) <= max_c:
                units.append(sent)
            else:
                # 极端无标点长段：带重叠硬切
                step = max(1, max_c - ov)
                for start in range(0, len(sent), step):
                    piece = sent[start : start + max_c].strip()
                    if piece:
                        units.append(piece)
                    if start + max_c >= len(sent):
                        break

    chunks: list[str] = []
    cur = ""
    for u in units:
        if not cur:
            cur = u
            continue
        sep = "\n" if len(cur) + len(u) + 1 <= max_c else ""
        if sep and len(cur) + 1 + len(u) <= max_c:
            cur = f"{cur}\n{u}"
        else:
            chunks.append(cur)
            tail = cur[-ov:].strip() if ov > 0 else ""
            if tail and len(tail) + 1 + len(u) <= max_c:
                cur = f"{tail}\n{u}"
            else:
                cur = u
    if cur:
        chunks.append(cur)
    return chunks


def _extract_news_docs(conn: sqlite3.Connection) -> list[RagDocument]:
    rows = conn.execute(
        "SELECT eventid, published, title, title_cn, publisher, group_id, group_label, link "
        "FROM news_event ORDER BY published DESC, eventid ASC"
    ).fetchall()
    docs: list[RagDocument] = []
    for r in rows:
        eventid = str(r[0] or "").strip()
        published = str(r[1] or "").strip()
        title = str(r[2] or "").strip()
        title_cn = str(r[3] or "").strip()
        publisher = str(r[4] or "").strip()
        group_id = str(r[5] or "").strip()
        group_label = str(r[6] or "").strip()
        link = str(r[7] or "").strip()
        if not title and not title_cn:
            continue

        if eventid:
            doc_key = f"news:{eventid}"
        else:
            fallback_h = hashlib.sha256(f"{published}|{title}".encode("utf-8")).hexdigest()[:16]
            doc_key = f"news:{fallback_h}"

        title_part = f"{title_cn} / {title}" if (title_cn and title and title_cn != title) else (title_cn or title)
        date_str = published[:10] or published
        ctx = build_document_context(
            "news",
            publisher=publisher,
            domain_tags=(group_label or group_id,),
            period=date_str,
        )
        embed_text = render_contextual_text(ctx, title_part)
        item = {
            "published": published,
            "title": title,
            "title_cn": title_cn,
            "publisher": publisher,
            "group": group_label,
            "link": link,
        }
        date_int = normalize_date_int(published)
        lang = detect_lang(f"{title} {title_cn}")
        payload = {
            "doc_key": doc_key,
            "section": "news",
            "source": "news",
            "parent_id": doc_key,
            "chunk_index": 0,
            "date_str": date_str,
            "date_int": date_int,
            "lang": lang,
            "dedup_key": _item_dedup_key("news", item),
            "item": item,
            **ctx.to_metadata(),
        }
        docs.append(
            RagDocument(
                doc_key=doc_key,
                point_id=make_point_id(doc_key),
                section="news",
                source="news",
                parent_id=doc_key,
                chunk_index=0,
                date_str=published[:10] or published,
                date_int=date_int,
                embed_text=embed_text,
                rerank_text=embed_text,
                content_hash=compute_content_hash(embed_text, item),
                payload=payload,
            )
        )
    return docs


def _extract_archive_docs(
    conn: sqlite3.Connection,
    *,
    chunk_chars: int = 600,
    overlap: int = 100,
) -> list[RagDocument]:
    ph = ",".join("?" * len(ACTIVE_ARCHIVE_SOURCES))
    rows = conn.execute(
        f"SELECT source, item_key, title, content, url, fetched_at "
        f"FROM text_archive WHERE source IN ({ph}) "
        "ORDER BY item_key DESC, source ASC",
        list(ACTIVE_ARCHIVE_SOURCES),
    ).fetchall()
    docs: list[RagDocument] = []
    for r in rows:
        src = str(r[0] or "").strip()
        item_key = str(r[1] or "").strip()
        title = str(r[2] or "").strip()
        content = str(r[3] or "").strip()
        url = str(r[4] or "").strip()
        fetched_at = str(r[5] or "").strip()
        if not src or not item_key or (not content and not title):
            continue

        parent_id = f"archive:{src}:{item_key}"
        date_str = item_key if normalize_date_int(item_key) > 0 else fetched_at[:10]
        date_int = normalize_date_int(item_key) or normalize_date_int(fetched_at)
        body = clean_archive_content(content) if content else ""
        chunks = chunk_text(body or title, chunk_chars=chunk_chars, overlap=overlap)
        total_chunks = len(chunks)

        for idx, chunk in enumerate(chunks):
            doc_key = f"{parent_id}#c{idx}"
            ctx = build_document_context(
                src,
                period=date_str,
                subject=title,
                chunk_pos=(idx, total_chunks),
            )
            embed_text = render_contextual_text(ctx, chunk)
            item = {
                "source": src,
                "item_key": item_key,
                "title": title or None,
                "excerpt": chunk[:900],
                "url": url,
                "fetched_at": fetched_at,
            }
            lang = detect_lang(chunk)
            payload = {
                "doc_key": doc_key,
                "section": "archive",
                "source": src,
                "parent_id": parent_id,
                "chunk_index": idx,
                "total_chunks": total_chunks,
                "date_str": date_str,
                "date_int": date_int,
                "lang": lang,
                "dedup_key": _item_dedup_key("archive", item),
                "item": item,
                **ctx.to_metadata(),
            }
            docs.append(
                RagDocument(
                    doc_key=doc_key,
                    point_id=make_point_id(doc_key),
                    section="archive",
                    source=src,
                    parent_id=parent_id,
                    chunk_index=idx,
                    date_str=date_str,
                    date_int=date_int,
                    embed_text=embed_text,
                    rerank_text=embed_text,
                    content_hash=compute_content_hash(embed_text, item),
                    payload=payload,
                )
            )
    return docs


def _extract_tw_remark_docs(
    conn: sqlite3.Connection,
    existing_tables: set[str],
    *,
    tp_root: Path,
) -> list[RagDocument]:
    has_lbl = "tw_remark_labels" in existing_tables
    has_seg = "dim_twse_segments" in existing_tables

    helper = config.load_twse_labels_module(tp_root)
    tw_placeholders = (
        tuple(sorted(helper.PLACEHOLDERS))
        if helper is not None and hasattr(helper, "PLACEHOLDERS")
        else _DEFAULT_TW_PLACEHOLDERS
    )
    ph = ",".join("?" * len(tw_placeholders))

    seg_fallback = _load_segment_map(tp_root)

    lbl_cols = (
        "l.is_noise, l.price_type, l.china_related, l.china_sentiment, l.reason_summary"
        if has_lbl
        else "NULL, NULL, NULL, NULL, NULL"
    )
    seg_col = "s.segment" if has_seg else "NULL"
    lbl_join = (
        "LEFT JOIN tw_remark_labels l ON l.code = r.code AND l.remark = TRIM(r.remark) "
        if has_lbl
        else ""
    )
    seg_join = "LEFT JOIN dim_twse_segments s ON s.code = r.code " if has_seg else ""

    sql = (
        f"SELECT r.year_month, r.code, r.name, r.industry, r.rev_current, r.rev_prev_year_month, "
        f"r.yoy_pct, TRIM(r.remark) AS rem, {lbl_cols}, {seg_col} "
        f"FROM tw_revenue_monthly r {lbl_join}{seg_join}"
        f"WHERE r.remark IS NOT NULL AND TRIM(r.remark) NOT IN ({ph}) "
        "ORDER BY r.year_month DESC, ABS(COALESCE(r.rev_current, 0) - COALESCE(r.rev_prev_year_month, 0)) DESC"
    )

    # 按 (code, TRIM(remark)) 聚合并保留最新代表期 + 统计覆盖月份数
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []

    for row in conn.execute(sql, list(tw_placeholders)):
        ym = str(row[0] or "").strip()
        code = str(row[1] or "").strip()
        rem = str(row[7] or "").strip()
        if not code or not rem:
            continue
        key = (code, rem)
        entry = grouped.get(key)
        if entry is None:
            entry = {
                "year_month": ym,
                "code": code,
                "name": str(row[2] or "").strip(),
                "industry": str(row[3] or "").strip(),
                "rev_current": row[4],
                "yoy_pct": row[6],
                "remark": rem,
                "is_noise": row[8],
                "price_type": row[9],
                "china_related": row[10],
                "china_sentiment": row[11],
                "reason_summary": str(row[12] or "").strip() if row[12] is not None else "",
                "segment": str(row[13] or "").strip() or seg_fallback.get(code, ""),
                "months": {ym} if ym else set(),
            }
            grouped[key] = entry
            order.append(key)
        else:
            if ym:
                entry["months"].add(ym)
            # 若代表行未带标注而同备注其它行有标注，则补齐
            if entry["price_type"] is None and row[9] is not None:
                entry["is_noise"] = row[8]
                entry["price_type"] = row[9]
                entry["china_related"] = row[10]
                entry["china_sentiment"] = row[11]
                entry["reason_summary"] = str(row[12] or "").strip() if row[12] is not None else ""

    docs: list[RagDocument] = []
    for key in order:
        e = grouped[key]
        code = e["code"]
        rem = e["remark"]
        ym = e["year_month"]
        months_count = len(e["months"]) or 1
        rem_hash = hashlib.sha256(rem.encode("utf-8")).hexdigest()[:16]
        doc_key = f"tw_remarks:{code}:{rem_hash}"

        signals: list[str] = []
        pt_s = str(e["price_type"] or "").strip()
        if pt_s and pt_s != "none":
            signals.append(PRICE_SIGNAL_LABELS.get(pt_s, pt_s))
        cs_s = str(e["china_sentiment"] or "").strip()
        if cs_s and cs_s != "none":
            signals.append(CHINA_SIGNAL_LABELS.get(cs_s, cs_s))

        ctx = build_document_context(
            "tw_remarks",
            domain_tags=(e["industry"], e["segment"]),
            period=ym,
            subject=f"{code} {e['name']}".strip(),
            signals=tuple(signals),
            summary=e["reason_summary"],
        )
        embed_text = render_contextual_text(ctx, rem)

        item: dict[str, Any] = {
            "year_month": ym,
            "code": code,
            "name": e["name"],
            "industry": e["industry"],
            "rev_yi_twd": round((e["rev_current"] or 0) / 1e5, 2),
            "yoy_pct": e["yoy_pct"],
            "remark": rem,
        }
        if e["price_type"] is not None:
            item["is_noise"] = e["is_noise"]
            item["price_type"] = e["price_type"]
            item["china_related"] = e["china_related"]
            item["china_sentiment"] = e["china_sentiment"]
            item["reason_summary"] = e["reason_summary"]
        if e["segment"]:
            item["verified_segment"] = e["segment"]

        date_int = normalize_date_int(ym)
        lang = detect_lang(rem)
        payload: dict[str, Any] = {
            "doc_key": doc_key,
            "section": "tw_remarks",
            "source": "tw_remarks",
            "parent_id": doc_key,
            "chunk_index": 0,
            "date_str": ym,
            "date_int": date_int,
            "code": code,
            "industry": e["industry"],
            "price_type": str(e["price_type"] or ""),
            "china_sentiment": str(e["china_sentiment"] or ""),
            "lang": lang,
            "months_count": months_count,
            "dedup_key": _item_dedup_key("tw_remarks", item),
            "item": item,
            **ctx.to_metadata(),
        }
        docs.append(
            RagDocument(
                doc_key=doc_key,
                point_id=make_point_id(doc_key),
                section="tw_remarks",
                source="tw_remarks",
                parent_id=doc_key,
                chunk_index=0,
                date_str=ym,
                date_int=date_int,
                embed_text=embed_text,
                rerank_text=embed_text,
                content_hash=compute_content_hash(embed_text, item),
                payload=payload,
            )
        )
    return docs


def extract_documents(
    *,
    db_path: Path | None = None,
    tp_root: Path | None = None,
    sources: Sequence[str] | None = None,
    limit: int | None = None,
    chunk_chars: int = 600,
    overlap: int = 100,
) -> list[RagDocument]:
    """从只读生产库提取归一化三源 RagDocument 列表（顺序：news -> archive -> tw_remarks）。"""
    live = db_path or config.live_db()
    if not live.exists():
        raise FileNotFoundError(f"只读生产库不存在: {live}")

    req_sources = tuple(
        s.strip().lower() for s in (sources or ALL_INGEST_SOURCES) if s and s.strip()
    )
    if not req_sources or "all" in req_sources:
        req_sources = ALL_INGEST_SOURCES

    eff_tp_root = tp_root or config.TP_ROOT
    conn = qdb.ro_connect(live)
    try:
        existing = qdb.existing_tables(conn)
        docs: list[RagDocument] = []
        if "news" in req_sources and "news_event" in existing:
            docs.extend(_extract_news_docs(conn))
        if any(s in req_sources for s in ("archive", "korea_flash", "vnfast")) and "text_archive" in existing:
            arc_docs = _extract_archive_docs(conn, chunk_chars=chunk_chars, overlap=overlap)
            if "archive" not in req_sources:
                wanted = {s for s in req_sources if s in ACTIVE_ARCHIVE_SOURCES}
                arc_docs = [d for d in arc_docs if d.source in wanted]
            docs.extend(arc_docs)
        if "tw_remarks" in req_sources and "tw_revenue_monthly" in existing:
            docs.extend(_extract_tw_remark_docs(conn, existing, tp_root=eff_tp_root))
    finally:
        conn.close()

    if limit is not None and limit > 0:
        docs = docs[: int(limit)]
    return docs


def load_sync_state(path: Path | None = None) -> dict[str, Any]:
    """加载持久化同步状态（损坏或缺失时安全回退空状态）。"""
    p = path or default_sync_state_path()
    if not p.is_file():
        return {"version": 1, "docs": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("docs"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "docs": {}}


def save_sync_state(state: dict[str, Any], path: Path | None = None) -> Path:
    """原子落盘同步状态（tmp + os.replace，杜绝中断写坏状态文件）。"""
    p = path or default_sync_state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    tmp = p.with_suffix(p.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)
    return p


@dataclass
class SyncReport:
    """增量同步执行结果摘要。"""

    collection: str
    quant_profile: str
    sparse_only: bool
    total_extracted: int = 0
    upserted: int = 0
    skipped_unchanged: int = 0
    deleted_orphans: int = 0
    batches: int = 0
    elapsed_s: float = 0.0
    embed_usage: dict[str, int] = field(default_factory=dict)
    source_counts: dict[str, int] = field(default_factory=dict)
    state_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "collection": self.collection,
            "quant_profile": self.quant_profile,
            "sparse_only": self.sparse_only,
            "total_extracted": self.total_extracted,
            "upserted": self.upserted,
            "skipped_unchanged": self.skipped_unchanged,
            "deleted_orphans": self.deleted_orphans,
            "batches": self.batches,
            "elapsed_s": round(self.elapsed_s, 2),
            "embed_usage": dict(self.embed_usage),
            "source_counts": dict(self.source_counts),
            "state_path": self.state_path,
        }


def sync_corpus(
    *,
    store: VectorStore | None = None,
    embedder: EmbeddingClient | None = None,
    tokenizer: SparseTokenizer | None = None,
    db_path: Path | None = None,
    tp_root: Path | None = None,
    state_path: Path | None = None,
    sources: Sequence[str] | None = None,
    limit: int | None = None,
    quant_profile: str | None = None,
    sparse_only: bool = False,
    full_rebuild: bool = False,
    batch_size: int = 64,
    embed_batch_size: int = 32,
    concurrency: int = 4,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> SyncReport:
    """执行幂等增量同步（支持断点续传、仅稀疏索引模式、按源局部同步与墓碑清理）。"""
    t0 = time.monotonic()
    eff_store = store or QdrantVectorStore(quant_profile=quant_profile)
    eff_tok = tokenizer or SparseTokenizer()
    eff_embedder = None if sparse_only else (embedder or EmbeddingClient(batch_size=embed_batch_size))
    if not sparse_only and (eff_embedder is None or not eff_embedder.is_configured):
        raise RuntimeError(
            "Embedding API Key 未配置，无法执行 Dense 向量同步（可设置 DEEPINFRA_API_KEY / TPA_EMBEDDING_API_KEY 或传 --sparse-only）"
        )

    eff_quant = (quant_profile or getattr(eff_store, "quant_profile", config.qdrant_quant_profile())).lower()
    col_info = eff_store.ensure_collection(quant_profile=eff_quant, recreate=full_rebuild)
    col_name = str(col_info.get("collection") or getattr(eff_store, "collection", config.qdrant_collection()))
    eff_dim = int(col_info.get("dim") or (eff_embedder.dim if eff_embedder else config.embedding_dim()))
    eff_model = eff_embedder.model if eff_embedder else "sparse_only"

    eff_state_path = state_path or default_sync_state_path()
    prev_state = {} if full_rebuild else load_sync_state(eff_state_path)
    state_compatible = (
        not full_rebuild
        and prev_state.get("collection") == col_name
        and int(prev_state.get("embed_dim") or 0) == eff_dim
        and (
            bool(prev_state.get("sparse_only")) == bool(sparse_only)
            and (sparse_only or prev_state.get("embed_model") == eff_model)
        )
    )
    known_docs: dict[str, dict[str, Any]] = (
        dict(prev_state.get("docs") or {}) if state_compatible else {}
    )

    state: dict[str, Any] = {
        "version": 1,
        "collection": col_name,
        "embed_model": eff_model,
        "embed_dim": eff_dim,
        "quant_profile": eff_quant,
        "sparse_only": bool(sparse_only),
        "docs": known_docs,
    }

    req_sources = tuple(
        s.strip().lower() for s in (sources or ALL_INGEST_SOURCES) if s and s.strip()
    )
    if not req_sources or "all" in req_sources:
        req_sources = ALL_INGEST_SOURCES

    docs = extract_documents(
        db_path=db_path,
        tp_root=tp_root,
        sources=req_sources,
        limit=limit,
    )

    report = SyncReport(
        collection=col_name,
        quant_profile=eff_quant,
        sparse_only=bool(sparse_only),
        total_extracted=len(docs),
        state_path=str(eff_state_path),
    )

    to_upsert: list[RagDocument] = []
    live_keys: set[str] = set()
    for d in docs:
        report.source_counts[d.source] = report.source_counts.get(d.source, 0) + 1
        live_keys.add(d.doc_key)
        prev = known_docs.get(d.doc_key)
        if prev and prev.get("content_hash") == d.content_hash and prev.get("point_id") == d.point_id:
            report.skipped_unchanged += 1
        else:
            to_upsert.append(d)

    # 分批编码 + 写入 + 每批原子刷新断点状态
    bs = max(1, int(batch_size))
    for offset in range(0, len(to_upsert), bs):
        batch_docs = to_upsert[offset : offset + bs]
        dense_vecs: list[list[float] | None]
        if eff_embedder is not None:
            dense_vecs = list(
                eff_embedder.embed_documents(
                    [d.embed_text for d in batch_docs],
                    batch_size=embed_batch_size,
                    concurrency=concurrency,
                )
            )
        else:
            dense_vecs = [None] * len(batch_docs)

        points: list[dict[str, Any]] = []
        for doc, dvec in zip(batch_docs, dense_vecs):
            sp = eff_tok.encode_document(doc.embed_text)
            points.append(
                {
                    "id": doc.point_id,
                    "dense": dvec,
                    "sparse": {"indices": sp.indices, "values": sp.values},
                    "payload": doc.to_qdrant_payload(),
                }
            )

        eff_store.upsert_points(points, batch_size=len(points))
        for doc in batch_docs:
            known_docs[doc.doc_key] = {
                "point_id": doc.point_id,
                "content_hash": doc.content_hash,
                "source": doc.source,
                "section": doc.section,
            }
        save_sync_state(state, eff_state_path)
        report.upserted += len(batch_docs)
        report.batches += 1

        if progress_cb is not None:
            progress_cb({
                "done": report.upserted,
                "pending_total": len(to_upsert),
                "batch": report.batches,
                "elapsed_s": round(time.monotonic() - t0, 2),
                "embed_tokens": eff_embedder.usage.get("total_tokens", 0) if eff_embedder else 0,
            })

    # 墓碑清理：仅在非 --limit 截断模式下，删除本次同步覆盖源内已消失的旧 doc_key
    if limit is None:
        synced_sections: set[str] = set()
        synced_sources: set[str] = set()
        for s in req_sources:
            if s == "archive":
                synced_sections.add("archive")
                synced_sources.update(ACTIVE_ARCHIVE_SOURCES)
            elif s in ("korea_flash", "vnfast"):
                synced_sources.add(s)
            elif s in ("news", "tw_remarks"):
                synced_sections.add(s)
                synced_sources.add(s)

        orphan_keys: list[str] = []
        orphan_pids: list[str] = []
        for k, meta in list(known_docs.items()):
            if k in live_keys:
                continue
            m_src = str(meta.get("source") or "")
            m_sec = str(meta.get("section") or "")
            if m_src in synced_sources or m_sec in synced_sections:
                orphan_keys.append(k)
                if meta.get("point_id"):
                    orphan_pids.append(str(meta["point_id"]))
        if orphan_pids:
            eff_store.delete_points(orphan_pids)
            for k in orphan_keys:
                known_docs.pop(k, None)
            report.deleted_orphans = len(orphan_pids)
            save_sync_state(state, eff_state_path)
    elif not eff_state_path.exists() or report.upserted == 0:
        save_sync_state(state, eff_state_path)

    report.elapsed_s = time.monotonic() - t0
    if eff_embedder is not None:
        report.embed_usage = dict(eff_embedder.usage)
    return report
