"""通用可扩展文档上下文信封（Generalized Contextual Retrieval Layer）。

设计原则（面向未来持续接入多类型异构数据源）：
  1. 粗粒度通用槽位，禁止过细：所有数据源（无论结构化表备注、官方公告、新闻、研报 PDF、
     能源周报、上市公司财报或长期记忆）统一映射到 6 个跨源通用语义槽：
       - `corpus`       所属知识库/数据库域（如 `trade_pulse` → `贸易观测库`）
       - `source_type`  通用文档大类（如 `news` / `official_bulletin` / `company_disclosure` / `research_report`）
       - `publisher`    人类可读发布机构/来源（避免把 `korea_flash` / `vnfast` 等内部代号裸塞给模型）
       - `domain`       粗粒度主题/地区域（1~3 个高概括词，如 `东亚贸易·进出口`、`台湾产业链·電子零組件業`）
       - `period`       规范时间锚点（`YYYY-MM-DD` 或 `YYYY-MM`）
       - `subject`      核心主体或标题（可选，单行紧凑，附切块位置 `(i/n)`）
  2. 防稀释预算控制（Anti-Dilution Budget）：
     - 上下文头部严格控制在紧凑单行（默认 <= 140 字符），避免冗长样板元数据淹没短正文语义；
     - 内部枚举码（如 `supply_tight`）转译为自然语言信号，且仅在非空/非默认时附加，零噪音；
     - 跨源共享字段（如 `库:贸易观测库`）在单库阶段由 Qdrant `Modifier.IDF` 自动降权不干扰词法排序，
       一旦未来接入第 2/3 个数据库（如 `能源观测库`、`公司研报库`），IDF 与 Payload 过滤自动激活区分能力。
  3. 声明式扩展注册表：接入新数据源只需新增一条 `SourceContextSpec`（或调用 `register_source_context`），
     无需改动 `schema.py` / `qdrant_store.py` / `retriever.py` 核心代码。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

# 跨源通用文档大类枚举 → 人类可读标签（供所有未来数据源复用，保持粗粒度不膨胀）
SOURCE_TYPE_LABELS: dict[str, str] = {
    "news": "行业政策新闻",
    "official_bulletin": "官方统计快报",
    "company_disclosure": "企业经营披露",
    "research_report": "行业研究报告",
    "market_note": "市场观察笔记",
    "memory_note": "长期研究记忆",
}

# 粗粒度经济/供需通用信号转译（仅在非 none 时渲染，自然语言 + 原始标签双轨兼顾语义与精确查询）
PRICE_SIGNAL_LABELS: dict[str, str] = {
    "supply_tight": "供需紧缺涨价(supply_tight)",
    "cost_pass": "原料成本传导涨价(cost_pass)",
    "mix_shift": "高阶产品组合升级(mix_shift)",
    "hurt": "上游涨价或需求承压(hurt)",
}

CHINA_SIGNAL_LABELS: dict[str, str] = {
    "pos": "中国大陆需求正向",
    "neg": "中国大陆需求承压",
    "neu": "提及中国大陆业务",
}

DEFAULT_HEADER_MAX_CHARS = 140


@dataclass(frozen=True)
class SourceContextSpec:
    """单个数据源的声明式粗粒度上下文描述（未来新增数据源只需注册一条本配置）。"""

    source_id: str
    corpus: str  # 机器可读库标识（落 Qdrant KeywordIndex，如 "trade_pulse"）
    corpus_label: str  # 人类可读库名（入上下文头，如 "贸易观测库"）
    source_type: str  # 通用文档大类键（落 Qdrant KeywordIndex，如 "official_bulletin"）
    default_publisher: str  # 人类可读默认发布机构
    default_domain: str  # 粗粒度默认领域标签
    default_subject: str = ""  # 原文缺标题时的兜底主题描述


# 内置数据源上下文注册表（按需通过 register_source_context 动态扩展）
SOURCE_CONTEXT_REGISTRY: dict[str, SourceContextSpec] = {
    "news": SourceContextSpec(
        source_id="news",
        corpus="trade_pulse",
        corpus_label="贸易观测库",
        source_type="news",
        default_publisher="全球贸易新闻哨兵",
        default_domain="全球贸易·粮食与航运",
    ),
    "korea_flash": SourceContextSpec(
        source_id="korea_flash",
        corpus="trade_pulse",
        corpus_label="贸易观测库",
        source_type="official_bulletin",
        default_publisher="韩国海关(KCS)",
        default_domain="东亚贸易·进出口",
        default_subject="韩国海关进出口快报",
    ),
    "vnfast": SourceContextSpec(
        source_id="vnfast",
        corpus="trade_pulse",
        corpus_label="贸易观测库",
        source_type="official_bulletin",
        default_publisher="越南统计局(GSO)",
        default_domain="东南亚宏观·外贸",
        default_subject="越南月度经济社会与外贸报告",
    ),
    "tw_remarks": SourceContextSpec(
        source_id="tw_remarks",
        corpus="trade_pulse",
        corpus_label="贸易观测库",
        source_type="company_disclosure",
        default_publisher="台股月营收公告",
        default_domain="台湾产业链",
    ),
}


def register_source_context(spec: SourceContextSpec) -> None:
    """注册或更新一个数据源的粗粒度上下文定义（供未来扩展新数据源使用）。"""
    if not spec.source_id or not spec.corpus or not spec.source_type:
        raise ValueError("SourceContextSpec 必须包含非空 source_id / corpus / source_type")
    SOURCE_CONTEXT_REGISTRY[spec.source_id.strip().lower()] = spec


def get_source_context_spec(source_id: str) -> SourceContextSpec:
    """按数据源标识查询上下文规格，未注册源回退到安全通用默认模板。"""
    key = (source_id or "").strip().lower()
    if key in SOURCE_CONTEXT_REGISTRY:
        return SOURCE_CONTEXT_REGISTRY[key]
    return SourceContextSpec(
        source_id=key or "unknown",
        corpus="trade_pulse",
        corpus_label="贸易观测库",
        source_type="market_note",
        default_publisher=source_id or "外部数据源",
        default_domain="全球贸易与产业链",
    )


@dataclass(frozen=True)
class DocumentContext:
    """单篇文档（或切片）的统一粗粒度上下文信封（跨所有数据源结构一致）。"""

    corpus: str
    corpus_label: str
    source_type: str
    publisher: str
    domain: str
    period: str = ""
    subject: str = ""
    signals: tuple[str, ...] = field(default_factory=tuple)
    summary: str = ""  # 可选精炼摘要（或未来 LLM Contextual Retrieval 1 句语境补全）

    @property
    def source_type_label(self) -> str:
        return SOURCE_TYPE_LABELS.get(self.source_type, self.source_type)

    def render_header(self, *, max_chars: int = DEFAULT_HEADER_MAX_CHARS) -> str:
        """渲染紧凑单行上下文头（受 max_chars 防稀释上限保护）。"""
        parts: list[str] = []
        if self.corpus_label:
            parts.append(f"库:{self.corpus_label}")
        if self.source_type_label:
            parts.append(f"类型:{self.source_type_label}")
        if self.publisher:
            parts.append(f"来源:{self.publisher}")
        if self.domain:
            parts.append(f"领域:{self.domain}")
        if self.period:
            parts.append(f"时间:{self.period}")
        if self.subject:
            parts.append(f"主体:{self.subject}")

        header = "[上下文] " + " | ".join(parts)
        lim = max(48, int(max_chars))
        if len(header) > lim:
            header = header[: lim - 1].rstrip(" |:") + "…"
        return header

    def to_metadata(self) -> dict[str, str]:
        """导出可供 Qdrant Payload 前置过滤索引的粗粒度字段。"""
        return {
            "corpus": self.corpus,
            "source_type": self.source_type,
            "context_publisher": self.publisher,
            "context_domain": self.domain,
        }


def build_document_context(
    source_id: str,
    *,
    publisher: str = "",
    domain_tags: tuple[str, ...] = (),
    period: str = "",
    subject: str = "",
    signals: tuple[str, ...] = (),
    summary: str = "",
    chunk_pos: tuple[int, int] | None = None,
) -> DocumentContext:
    """基于声明式注册表构建统一粗粒度 DocumentContext（自动去重领域词并补齐缺省值）。"""
    spec = get_source_context_spec(source_id)

    # 合并默认粗领域与最多 2 个细分子领域（去重防膨胀）
    dom_parts: list[str] = []
    for raw in (spec.default_domain, *domain_tags):
        clean = (raw or "").strip()
        if clean and clean not in dom_parts:
            dom_parts.append(clean)
        if len(dom_parts) >= 3:
            break
    domain_s = "·".join(dom_parts)

    subj = (subject or "").strip() or spec.default_subject
    if chunk_pos is not None:
        idx, total = chunk_pos
        if total > 1:
            subj = f"{subj} ({idx + 1}/{total})" if subj else f"片段 ({idx + 1}/{total})"

    eff_pub = (publisher or "").strip() or spec.default_publisher
    clean_signals = tuple(dict.fromkeys(s.strip() for s in signals if s and s.strip()))

    return DocumentContext(
        corpus=spec.corpus,
        corpus_label=spec.corpus_label,
        source_type=spec.source_type,
        publisher=eff_pub,
        domain=domain_s,
        period=(period or "").strip(),
        subject=subj,
        signals=clean_signals,
        summary=(summary or "").strip(),
    )


def render_contextual_text(
    ctx: DocumentContext,
    body: str,
    *,
    header_max_chars: int = DEFAULT_HEADER_MAX_CHARS,
    llm_context_fn: Callable[[DocumentContext, str], str] | None = None,
) -> str:
    """将统一上下文信封与正文拼接为供 Dense Embedding + Sparse BM25 + Reranker 共用的规范文本。

    结构保持两段式清晰边界：
      第 1 行：`[上下文] 库:... | 类型:... | 来源:... | 领域:... | 时间:... | 主体:...`
      第 2 行：正文（仅在存在高信号语义标签/摘要时于末尾紧凑附注，避免头部冗长稀释短文本向量）
    """
    header = ctx.render_header(max_chars=header_max_chars)
    clean_body = (body or "").strip()
    extra_notes: list[str] = []
    if llm_context_fn is not None:
        try:
            note = (llm_context_fn(ctx, clean_body) or "").strip()
            if note:
                extra_notes.append(note[:160])
        except Exception:  # noqa: BLE001 Fail-Open
            pass
    if ctx.signals:
        extra_notes.append("信号:" + "、".join(ctx.signals[:2]))
    if ctx.summary and ctx.summary not in clean_body:
        extra_notes.append("摘要:" + ctx.summary[:120])

    body_line = clean_body
    if extra_notes:
        suffix = " | ".join(extra_notes)
        body_line = f"{clean_body} | {suffix}" if clean_body else suffix

    return f"{header}\n{body_line}" if body_line else header
