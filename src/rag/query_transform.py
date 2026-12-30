"""查询变换与增强模块（Multi-Query 复合拆解 + 可选 HyDE 假设文档生成）。

用于消融实验与进阶检索：
  1. `expand_multi_query`（0-LLM 确定性）：识别包含多个并列子主题的复合查询（如
     “镍锡铜原材料涨价推动不锈钢与焊料厂商提价”），拆分为 `[原查询, 子句1, 子句2]`，
     配合批量一次 Embedding + 跨查询 RRF 融合，避免单向量把多主题“求平均”稀释掉；
  2. `generate_hyde_passage`（可选 LLM HyDE，严格 Fail-Open）：对抽象/隐含因果问题生成一段
     1~2 句的假想贸易/财报语料片段，用于与文档向量做同分布语义召回。
"""
from __future__ import annotations

import re
from typing import Callable

from .. import config

# 复合查询连接词/分隔符（仅对较长查询触发，避免切碎短词或专有词组）
_COMPOUND_SPLIT_RE = re.compile(
    r"\s*(?:[|｜;；]|以及|叠加|同时|并且|并|及|与|和|\band\b)\s*",
    re.IGNORECASE,
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def expand_multi_query(query: str, *, max_subqueries: int = 3, min_query_chars: int = 14) -> list[str]:
    """零 LLM 复合查询拆解：短查询原样返回，长复合查询返回 [原查询, 子查询1, 子查询2...]。"""
    q = (query or "").strip()
    if not q:
        return []
    cap = max(1, int(max_subqueries))
    if cap == 1 or len(q) < min_query_chars:
        return [q]

    raw_parts = [p.strip(" ，,、。:：") for p in _COMPOUND_SPLIT_RE.split(q)]
    useful: list[str] = []
    seen: set[str] = {q.lower()}
    for part in raw_parts:
        if not part:
            continue
        # 子句须具备独立信息量（至少 4 个汉字或 6 个字符）
        cjk_len = len(_CJK_RE.findall(part))
        if cjk_len < 4 and len(part) < 8:
            continue
        low = part.lower()
        if low not in seen:
            seen.add(low)
            useful.append(part)

    # 仅在确实拆出至少 2 个有效子句时才启用 Multi-Query，防止单句误拆噪声
    if len(useful) < 2:
        return [q]

    out = [q]
    for sub in useful:
        if len(out) >= cap:
            break
        out.append(sub)
    return out


_HYDE_SYSTEM_PROMPT = (
    "你是国际贸易、大宗商品能源与东亚产业链研究助手。"
    "根据用户检索问题，用中文或中英混合写一段 1~2 句话（不超过 90 字）的“假想目标文档正文”，"
    "模仿真实台股月营收备注、官方贸易快报或路透/彭博新闻的客观陈述风格，用于语义检索对齐。"
    "不要编造具体公司股票代码或虚构精确统计数字，直接输出 JSON: {\"passage\": \"...\"}。"
)


def generate_hyde_passage(
    query: str,
    *,
    llm_fn: Callable[[str], str] | None = None,
    timeout_s: float = 8.0,
) -> str:
    """生成 HyDE 假设文档片段（严格 Fail-Open：无 Key/超时/异常时返回空串，绝不中断主检索）。"""
    q = (query or "").strip()
    if not q:
        return ""
    if llm_fn is not None:
        try:
            return (llm_fn(q) or "").strip()[:240]
        except Exception:  # noqa: BLE001
            return ""
    if not config.API_KEY:
        return ""

    try:
        from ..llm import provider

        model = config.FAST_MODEL or config.MODEL
        usage: dict[str, int] = {}
        res = provider.call_openai_json(
            base_url=config.BASE_URL,
            api_key=config.API_KEY,
            model=model,
            system_prompt=_HYDE_SYSTEM_PROMPT,
            user_content=f"检索问题：{q}",
            validator=lambda d: "" if isinstance(d.get("passage"), str) and d["passage"].strip() else "missing passage",
            usage=usage,
            label="rag_hyde",
            timeout=timeout_s,
            max_retries=1,
            max_tokens=180,
            extra_body={"reasoning_effort": "low"},
        )
        if isinstance(res, dict):
            passage = str(res.get("passage") or "").strip()
            return passage[:240]
    except Exception:  # noqa: BLE001
        return ""
    return ""
