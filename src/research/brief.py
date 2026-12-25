"""每日 AI 跨源盘面速读生成器（复用动态 Skill 检索 + 固定 6 个只读原子工具）。

安全与成本边界：
  1. 只读访问生产库（URI mode=ro），结果仅落盘至 scratch/reports/daily-brief.json；
  2. 步数硬上限 max_steps=5、输出硬上限 max_tokens=1024，控制单日成本在几分钱级；
  3. 输出强制结构化 JSON + 锚点白名单校验 + 密钥脱敏，供 verifier 在断网环境下安全转义渲染至 §〇；
  4. 无模型 Key、空库或任何异常均优雅跳过，绝不阻塞每日采集与控制台生成。
"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path
import re
import time
from typing import Any, Callable

from .. import config
from ..mcp.tools import AtomicToolkit
from .agent import ResearchSession

_ALLOWED_ANCHORS = frozenset({
    "s1", "s2", "s3", "anomaly", "s5", "s6", "s7", "eastasia", "ea-kr", "ea-tw", "ea-tw-rev", "ea-vn",
    "energy", "s10", "s9",  # s9 保留兼容:发布状态已顺延为 s10
})
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.S | re.I)

_DAILY_BRIEF_PROMPT = """请基于当前 tradepulse 生产库，为今日（{today}）生成一份面向宏观/大宗贸易读者的「AI 跨源盘面速读」。
今日刚完成采集更新的模块：{updated_modules}。

执行要求：
1. 先调用 `get_console_snapshot` 与 `get_data_catalog` 掌握最新极端信号、跨表告警与各表截止日期；
2. 针对最有跨源联动价值的 1~2 个主题，用 `search_skills` → `load_skill` → `query_db` / `search_texts` 核实关键数字（最多控制在 4~5 次工具调用内，勿过度发散）；
3. 严禁编造未经工具查证的数值；跨源对比须标明各源有效日期。

最终回复严格只输出一个 JSON 对象（不要输出任何 JSON 之外的解释文字）：
{{
  "headline": "一句话总结今日全球贸易流核心脉络（不超过 45 字）",
  "bullets": [
    {{
      "topic": "简短主题（2~6字，如 海运与运价 / 对华大豆 / 东亚半导体 / 能源库存 / 政策风险）",
      "anchor": "最相关章节锚点（仅限 s1/s2/s3/anomaly/s5/s6/s7/eastasia/ea-kr/ea-tw/ea-tw-rev/ea-vn/energy/s10 之一；能源库存与 STEO 供需平衡用 energy）",
      "text": "跨源实证要点（不超过 90 字，包含具体数据口径与截止日期）"
    }}
  ],
  "caveats": "若存在 cross_verify 告警或关键表滞后，用一句话提示（无则留空串）"
}}
bullets 给出 3~4 条最具信息增量的跨源观察即可。"""


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    m = _CODE_FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        pass
    lo, hi = text.find("{"), text.rfind("}")
    if lo != -1 and hi > lo:
        try:
            obj = json.loads(text[lo : hi + 1])
            return obj if isinstance(obj, dict) else None
        except ValueError:
            return None
    return None


def normalize_brief_payload(
    raw: dict[str, Any] | None,
    *,
    run_date: str,
    model: str = "",
    loaded_skills: list[str] | None = None,
    usage: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """校验、清洗并标准化每日 AI 盘面速读载荷；无有效条目返回 None。"""
    if not isinstance(raw, dict):
        return None
    headline = config.redact_secrets(str(raw.get("headline") or "")).replace("\n", " ").strip()[:100]
    raw_bullets = raw.get("bullets")
    bullets: list[dict[str, str]] = []
    if isinstance(raw_bullets, list):
        for item in raw_bullets[:5]:
            if not isinstance(item, dict):
                continue
            text = config.redact_secrets(str(item.get("text") or "")).replace("\n", " ").strip()[:200]
            if not text:
                continue
            topic = config.redact_secrets(str(item.get("topic") or "跨源观察")).replace("\n", " ").strip()[:24]
            anchor = str(item.get("anchor") or "anomaly").strip()
            if anchor not in _ALLOWED_ANCHORS:
                anchor = "anomaly"
            bullets.append({"topic": topic, "anchor": anchor, "text": text})
    if not headline and not bullets:
        return None
    caveats = config.redact_secrets(str(raw.get("caveats") or "")).replace("\n", " ").strip()[:180]
    return {
        "schema_version": 1,
        "run_date": run_date,
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model": str(model or ""),
        "headline": headline or (bullets[0]["text"][:45] if bullets else ""),
        "bullets": bullets,
        "caveats": caveats,
        "loaded_skills": list(loaded_skills or ()),
        "usage": dict(usage or {}),
    }


def generate_daily_brief(
    *,
    today: str = "",
    updated_modules: list[str] | None = None,
    toolkit: AtomicToolkit | None = None,
    db_path: Path | None = None,
    max_steps: int = 5,
    max_tokens: int = 1024,
    llm_fn: Callable[[list[dict], list[dict], dict[str, int]], dict] | None = None,
    write_file: bool = True,
    output_path: Path | None = None,
) -> dict[str, Any] | None:
    """生成并可选落盘每日 AI 跨源盘面速读；无 Key/空库/失败时安全返回 None。"""
    run_date = (today or "").strip()[:10] or _dt.date.today().isoformat()
    tk = toolkit or AtomicToolkit(db_path=db_path)
    if llm_fn is None and config.mode() != "deepseek":
        return None
    if not tk.db_path.exists():
        return None

    mods_s = ", ".join(updated_modules) if updated_modules else "(未指定，请依据库内最新期号判断)"
    prompt = _DAILY_BRIEF_PROMPT.format(today=run_date, updated_modules=mods_s)
    sess = ResearchSession(
        toolkit=tk,
        max_steps=max_steps,
        max_tokens=max_tokens,
        llm_fn=llm_fn,
    )
    res = sess.ask(prompt, save_report=False)
    if not res.ok:
        return None

    parsed = _extract_json_object(res.answer)
    brief = normalize_brief_payload(
        parsed,
        run_date=run_date,
        model=sess.model,
        loaded_skills=res.loaded_skills,
        usage=res.usage,
    )
    if brief is None:
        return None

    if write_file:
        target = output_path or config.daily_brief_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return brief
