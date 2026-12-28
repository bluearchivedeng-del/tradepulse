"""动态 Skill 注册表、轻量检索（search_skills）与按需加载（load_skill）。

设计原则：
  1. 零额外依赖：纯标准库解析 SKILL.md YAML-like frontmatter 与中英文混合词元匹配。
  2. 渐进式披露：索引阶段仅加载 name/description/category/tags/tables/tools 元数据；
     只有调用 load_skill(name) 时才按需读取正文内容。
  3. 自动扩展：默认扫描 src/research/skills/*/SKILL.md（研究分析域）与
     runtime/skills/*/SKILL.md（数据采集与支撑域）；新增任意 Skill 目录自动发现。
  4. 安全约束：严格校验 Skill 名称并仅从索引内已登记路径加载，杜绝路径穿越；
     加载正文可按需截断与脱敏。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Iterable

from .. import config

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
_VALID_SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ASCII_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{1,}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

# 常见查询同义词/域词映射，提升零向量依赖下的中文自然语言召回率
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "半导体": ("semis", "8542", "korea", "taiwan", "东亚", "韩国", "台湾"),
    "芯片": ("semis", "8542", "半导体", "korea", "taiwan"),
    "转口": ("东亚", "越南", "台湾", "韩国", "vietnam", "taiwan", "korea", "eastasia"),
    "抢出口": ("东亚", "越南", "台湾", "韩国", "eastasia"),
    "东亚": ("korea", "taiwan", "vietnam", "韩国", "台湾", "越南", "eastasia"),
    "韩国": ("korea", "koreacustoms", "koreakcs", "korea_flash", "korea_kcs_monthly"),
    "台湾": ("taiwan", "taiwanitem", "twse", "tw_item", "tw_revenue_monthly", "partner_monthly"),
    "台股": ("twse", "twse-revenue-signals", "tw_revenue_monthly", "tw_remark_labels", "月营收"),
    "月营收": ("twse", "twse-revenue-signals", "tw_revenue_monthly", "tw_remark_labels", "台股"),
    "营收备注": ("twse-revenue-signals", "tw_remark_labels", "tw_revenue_monthly", "涨价", "紧缺"),
    "涨价": ("twse-revenue-signals", "tw_remark_labels", "supply_tight", "cost_pass", "紧缺"),
    "紧缺": ("twse-revenue-signals", "tw_remark_labels", "supply_tight", "缺料", "涨价"),
    "twse": ("twse-revenue-signals", "src-twse", "tw_revenue_monthly", "tw_remark_labels"),
    "越南": ("vietnam", "vnfast", "vn_fast_monthly", "vn_item_monthly"),
    "大豆": ("soybean", "usda", "wasde", "psd", "esr", "fgis", "粮食", "grain"),
    "玉米": ("corn", "usda", "wasde", "psd", "esr", "fgis", "粮食", "grain"),
    "小麦": ("wheat", "usda", "wasde", "psd", "esr", "fgis", "粮食", "grain"),
    "大米": ("rice", "newswatch", "usda", "粮食", "grain"),
    "粮食": ("grain", "usda", "wasde", "psd", "esr", "fgis", "psd_vintage"),
    "洗船": ("esr", "esr_weekly", "exportsales", "usda", "签约"),
    "签约": ("esr", "esr_weekly", "exportsales", "usda"),
    "装船": ("fgis", "fgis_weekly", "context", "usda"),
    "wasde": ("usda", "psd", "psd_vintage", "psd_annual", "grain"),
    "海峡": ("chokepoint", "chokepoints_daily", "portwatch", "红海", "霍尔木兹", "苏伊士", "巴拿马", "maritime"),
    "红海": ("chokepoint", "portwatch", "bab", "suez", "maritime"),
    "霍尔木兹": ("chokepoint", "hormuz", "portwatch", "maritime"),
    "苏伊士": ("chokepoint", "suez", "portwatch", "maritime"),
    "巴拿马": ("chokepoint", "panama", "portwatch", "maritime"),
    "港口": ("ports_daily", "ports_meta", "portwatch", "maritime"),
    "运价": ("freight", "freight_daily", "bdi", "bdti", "bcti", "bci", "bsi", "maritime"),
    "bdi": ("freight", "freight_daily", "运价", "maritime"),
    "航运": ("maritime", "portwatch", "freight", "chokepoints_daily", "ports_daily"),
    "海运": ("maritime", "portwatch", "freight", "chokepoints_daily", "ports_daily"),
    "乌债": ("ukrbonds", "bond_daily", "ukraine", "主权债"),
    "乌克兰": ("ukrbonds", "bond_daily", "ukraine", "主权债"),
    "新闻": ("newswatch", "news_event", "policy", "政策"),
    "政策": ("newswatch", "news_event", "policy", "出口禁令"),
    "公告": ("text_archive", "tp-extract", "koreacustoms", "vnfast"),
    "校验": ("tp-verify", "cross_verify", "verifier", "对账", "health-audit", "数据质量"),
    "库消比": ("global-grain-stocks-clock", "库存时钟", "可用月数", "psd_annual", "除中国外"),
    "库存时钟": ("global-grain-stocks-clock", "库消比", "可用月数", "psd_annual", "psd_vintage"),
    "可用月数": ("global-grain-stocks-clock", "库消比", "库存时钟", "psd_annual"),
    "除中国外": ("global-grain-stocks-clock", "库存时钟", "库消比", "psd_annual"),
    "棕榈油": ("palmoil", "global-grain-stocks-clock", "newswatch", "psd_annual"),
    "食糖": ("sugar", "global-grain-stocks-clock", "psd_annual"),
    "环渤海": ("china-ports-structure", "ports_daily", "ports_meta", "中国港口"),
    "长三角": ("china-ports-structure", "ports_daily", "ports_meta", "中国港口"),
    "珠三角": ("china-ports-structure", "ports_daily", "ports_meta", "中国港口"),
    "中国港口": ("china-ports-structure", "ports_daily", "ports_meta", "环渤海", "长三角", "珠三角"),
    "滚装": ("china-ports-structure", "ports_daily", "exports_roro"),
    "去向崩塌": ("eastasia-destination-collapse", "korea_kcs_partner", "目的国", "挤压"),
    "目的国": ("eastasia-destination-collapse", "korea_kcs_partner", "去向崩塌", "tw_item_partner"),
    "对冲腿": ("eastasia-destination-collapse", "korea_kcs_partner", "去向崩塌"),
    "体检": ("data-quality-health-audit", "cross_verify", "llm_extract_log", "数据质量", "新鲜度"),
    "数据质量": ("data-quality-health-audit", "cross_verify", "llm_extract_log", "体检"),
    "token": ("data-quality-health-audit", "console_changelog", "token_usage", "开销"),
    "开销": ("data-quality-health-audit", "console_changelog", "token_usage"),
    # 能源/原油库存 × STEO 供需 × 期限结构 × 东亚炼化联动链(通用词「库存」不作键,避免把粮食库存类查询拉偏)
    "能源": ("energy-stocks-steo-chain", "eia", "eia_weekly", "原油", "energy"),
    "原油": ("energy-stocks-steo-chain", "eia", "eia_weekly", "crude", "石油"),
    "石油": ("energy-stocks-steo-chain", "eia", "eia_weekly", "crude", "oil"),
    "炼厂": ("energy-stocks-steo-chain", "eia", "开工率", "refinery", "台塑化"),
    "炼化": ("energy-stocks-steo-chain", "eia", "paj", "台塑化", "tw_item", "成品油"),
    "裂解价差": ("energy-stocks-steo-chain", "eia", "crack", "RWTC", "炼油利润"),
    "crack": ("energy-stocks-steo-chain", "eia", "裂解价差", "RWTC"),
    "开工率": ("energy-stocks-steo-chain", "eia", "WPULEUS3", "炼厂", "refinery"),
    "库欣": ("energy-stocks-steo-chain", "eia", "cushing", "原油"),
    "柴油": ("energy-stocks-steo-chain", "eia", "馏分油", "distillate", "Diesel Fuel"),
    "馏分油": ("energy-stocks-steo-chain", "eia", "柴油", "distillate", "WDISTUS1"),
    "汽油": ("energy-stocks-steo-chain", "eia", "gasoline"),
    "成品油": ("energy-stocks-steo-chain", "tw_item", "台塑化", "柴油", "汽油"),
    "石脑油": ("energy-stocks-steo-chain", "tw_item", "Naphtha", "炼化", "塑化"),
    "lng": ("energy-stocks-steo-chain", "tw_item", "Liquefied Natural Gas", "液化天然气"),
    "液化天然气": ("energy-stocks-steo-chain", "tw_item", "Liquefied Natural Gas", "lng"),
    "台塑化": ("energy-stocks-steo-chain", "tw_revenue_monthly", "6505", "油電燃氣業", "炼化"),
    "spr": ("energy-stocks-steo-chain", "eia", "WCSSTUS1", "战略储备"),
    "eia": ("energy-stocks-steo-chain", "eia_weekly", "eia_steo", "eia_steo_vintage", "能源"),
    "steo": ("energy-stocks-steo-chain", "eia_steo", "eia_steo_vintage", "供需", "能源"),
    "供需差": ("energy-stocks-steo-chain", "eia_steo", "steo", "供需平衡"),
    "opec": ("energy-stocks-steo-chain", "eia_steo", "COPR_OPEC", "COPS_OPEC", "剩余产能"),
    "剩余产能": ("energy-stocks-steo-chain", "eia_steo", "COPS_OPEC", "OPEC"),
    "paj": ("energy-stocks-steo-chain", "paj", "paj_weekly", "日本库存", "石連週報"),
    "日本库存": ("energy-stocks-steo-chain", "paj", "paj_weekly", "PAJ", "原油"),
    "月差": ("energy-stocks-steo-chain", "oilcurve", "oil_curve_daily", "期限结构", "Backwardation"),
    "期限结构": ("energy-stocks-steo-chain", "oilcurve", "oil_curve_daily", "月差", "Contango"),
    "backwardation": ("energy-stocks-steo-chain", "oilcurve", "oil_curve_daily", "升贴水", "近月升水"),
    "contango": ("energy-stocks-steo-chain", "oilcurve", "oil_curve_daily", "近月贴水", "过剩"),
}


def _parse_list_value(raw: str) -> tuple[str, ...]:
    """解析 YAML 行内列表（如 [a, b, c] 或逗号分隔）。"""
    s = raw.strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    parts = [p.strip().strip("\"'") for p in s.split(",")]
    return tuple(p for p in parts if p)


def _parse_frontmatter(raw: str) -> tuple[dict[str, str | tuple[str, ...]], str]:
    """解析 SKILL.md frontmatter（支持标量、行内列表与多行 `- item` 列表）并返回 (meta, body)。"""
    m = _FRONTMATTER_RE.match(raw)
    if not m:
        return {}, raw.strip()
    fm_text = m.group(1)
    body = raw[m.end():].strip()

    meta: dict[str, str | tuple[str, ...]] = {}
    cur_list_key: str | None = None
    cur_list_vals: list[str] = []

    def _flush_list() -> None:
        nonlocal cur_list_key, cur_list_vals
        if cur_list_key is not None:
            meta[cur_list_key] = tuple(cur_list_vals)
            cur_list_key = None
            cur_list_vals = []

    for line in fm_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if cur_list_key is not None and stripped.startswith("- "):
            item = stripped[2:].strip().strip("\"'")
            if item:
                cur_list_vals.append(item)
            continue
        _flush_list()
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip().lower()
        v = val.strip()
        if not v:
            cur_list_key = k
            cur_list_vals = []
        elif v.startswith("[") and v.endswith("]"):
            meta[k] = _parse_list_value(v)
        else:
            meta[k] = v.strip("\"'")
    _flush_list()
    return meta, body


def _infer_category(skill_name: str, default_category: str) -> str:
    if default_category:
        return default_category
    if skill_name.startswith("src-"):
        return "collector"
    if skill_name.startswith("tp-") or skill_name == "kernel":
        return "platform"
    return "research"


def _as_tuple(val: str | tuple[str, ...] | None) -> tuple[str, ...]:
    if val is None:
        return ()
    if isinstance(val, tuple):
        return val
    return _parse_list_value(val)


@dataclass(frozen=True)
class SkillEntry:
    """单个 Skill 的轻量索引元数据（初始化阶段不持正文，按需从 path 加载）。"""

    name: str
    description: str
    category: str
    path: Path
    tags: tuple[str, ...] = ()
    tables: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    _search_blob: str = field(default="", repr=False, compare=False)

    def to_summary(self, *, score: float | None = None) -> dict:
        out: dict = {
            "name": self.name,
            "category": self.category,
            "description": self.description,
        }
        if self.tags:
            out["tags"] = list(self.tags)
        if self.tables:
            out["tables"] = list(self.tables)
        if self.tools:
            out["tools"] = list(self.tools)
        if score is not None:
            out["score"] = round(score, 2)
        return out


def parse_skill_file(path: Path, *, default_category: str = "") -> SkillEntry | None:
    """读取单个 SKILL.md 并抽取轻量元数据索引。"""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    meta, body = _parse_frontmatter(raw)
    name = str(meta.get("name") or path.parent.name).strip()
    if not _VALID_SKILL_NAME_RE.match(name):
        return None
    desc = str(meta.get("description") or "").strip()
    if not desc:
        for ln in body.splitlines():
            s = ln.strip().lstrip("#").strip()
            if s:
                desc = s[:120]
                break
    category = str(meta.get("category") or "").strip().lower() or _infer_category(name, default_category)
    tags = _as_tuple(meta.get("tags"))
    tables = _as_tuple(meta.get("tables"))
    tools = _as_tuple(meta.get("tools"))
    # 搜索索引仅基于 frontmatter 与前 400 字标题/导语，保持检索快且精准
    head_excerpt = body[:400]
    blob = " ".join([name, category, desc, " ".join(tags), " ".join(tables), head_excerpt]).lower()
    return SkillEntry(
        name=name,
        description=desc,
        category=category,
        path=path.resolve(),
        tags=tags,
        tables=tables,
        tools=tools,
        _search_blob=blob,
    )


def _tokenize_query(query: str) -> tuple[list[str], set[str]]:
    """切分查询词：抽取 ASCII 词元、中文 2-gram 与中文完整片段，并附带同义词扩展。"""
    q = (query or "").strip().lower()
    if not q:
        return [], set()

    primary: list[str] = []
    seen: set[str] = set()

    def _add_primary(tok: str) -> None:
        t = tok.strip().lower()
        if t and t not in seen:
            seen.add(t)
            primary.append(t)

    for m in _ASCII_TOKEN_RE.findall(q):
        _add_primary(m)
    for run in _CJK_RUN_RE.findall(q):
        if len(run) <= 4:
            _add_primary(run)
        for i in range(len(run) - 1):
            _add_primary(run[i : i + 2])

    expanded: set[str] = set()
    for key, syns in _SYNONYMS.items():
        if key in q or key in seen:
            for s in syns:
                sl = s.lower()
                if sl not in seen:
                    expanded.add(sl)
    return primary, expanded


def default_skill_roots(*, tp_root: Path | None = None, project_root: Path | None = None) -> list[tuple[Path, str]]:
    """默认扫描的 Skill 根目录列表：(目录路径, 默认分类)。研究域优先于运行采集域。"""
    proj = project_root or config.PROJECT_ROOT
    tp = tp_root or config.TP_ROOT
    return [
        (proj / "src" / "research" / "skills", "research"),
        (tp / "skills", ""),
    ]


class SkillIndex:
    """动态 Skill 索引：自动发现 SKILL.md、关键词检索与按需加载。"""

    def __init__(self, roots: Iterable[tuple[Path, str]] | None = None) -> None:
        self._roots: list[tuple[Path, str]] = list(roots) if roots is not None else default_skill_roots()
        self._entries: dict[str, SkillEntry] = {}
        self.refresh()

    def refresh(self) -> int:
        """重新扫描所有根目录并构建轻量索引（同名 Skill 先扫描者优先）。"""
        entries: dict[str, SkillEntry] = {}
        for root, default_cat in self._roots:
            if not root.exists() or not root.is_dir():
                continue
            for skill_md in sorted(root.glob("*/SKILL.md")):
                entry = parse_skill_file(skill_md, default_category=default_cat)
                if entry and entry.name not in entries:
                    entries[entry.name] = entry
        self._entries = entries
        return len(entries)

    def list_entries(self, *, category: str = "") -> list[SkillEntry]:
        cat = (category or "").strip().lower()
        items = list(self._entries.values())
        if cat:
            items = [e for e in items if e.category == cat]
        order = {"research": 0, "collector": 1, "platform": 2}
        return sorted(items, key=lambda e: (order.get(e.category, 9), e.name))

    def search(
        self,
        query: str = "",
        *,
        category: str = "",
        limit: int = 5,
    ) -> list[dict]:
        """按主题/关键词/表名检索 Skill，仅返回轻量摘要（不含正文）。"""
        eff_limit = max(1, min(int(limit), 30))
        candidates = self.list_entries(category=category)
        if not (query or "").strip():
            return [e.to_summary() for e in candidates[:eff_limit]]

        primary, expanded = _tokenize_query(query)
        scored: list[tuple[float, SkillEntry]] = []
        q_lower = query.strip().lower()

        for entry in candidates:
            score = 0.0
            name_l = entry.name.lower()
            desc_l = entry.description.lower()
            tags_l = " ".join(entry.tags).lower()
            tables_l = " ".join(entry.tables).lower()

            if q_lower == name_l:
                score += 12.0
            elif q_lower in name_l or name_l in q_lower:
                score += 6.0

            for tok in primary:
                if tok == name_l:
                    score += 6.0
                elif tok in name_l:
                    score += 3.5
                if tok in tags_l:
                    score += 3.0
                if tok in tables_l:
                    score += 3.0
                if tok in desc_l:
                    score += 2.0
                elif tok in entry._search_blob:
                    score += 0.8

            for syn in expanded:
                if syn in name_l or syn in tags_l or syn in tables_l:
                    score += 1.8
                elif syn in desc_l:
                    score += 1.0
                elif syn in entry._search_blob:
                    score += 0.4

            # 开放式研究问题轻微偏好研究方法论 Skill，便于优先命中分析 SOP
            if score > 0 and entry.category == "research":
                score += 0.5

            if score > 0:
                scored.append((score, entry))

        scored.sort(key=lambda pair: (-pair[0], pair[1].name))
        return [entry.to_summary(score=sc) for sc, entry in scored[:eff_limit]]

    def load(self, name: str, *, max_chars: int = 12_000) -> dict:
        """按需加载已登记 Skill 的完整 SKILL.md 正文（白名单校验，杜绝路径穿越）。"""
        key = (name or "").strip()
        if not key or not _VALID_SKILL_NAME_RE.match(key):
            return {"ok": False, "error": f"非法 Skill 名称: {name!r}"}
        entry = self._entries.get(key)
        if entry is None:
            return {
                "ok": False,
                "error": f"未找到 Skill: {key}",
                "available_categories": sorted({e.category for e in self._entries.values()}),
            }
        try:
            raw = entry.path.read_text(encoding="utf-8")
        except OSError as e:
            return {"ok": False, "error": f"读取 Skill 失败: {e}"}
        _, body = _parse_frontmatter(raw)
        truncated = False
        if max_chars > 0 and len(body) > max_chars:
            body = body[: max_chars - 16] + "\n...[truncated]"
            truncated = True
        return {
            "ok": True,
            "name": entry.name,
            "category": entry.category,
            "description": entry.description,
            "tags": list(entry.tags),
            "tables": list(entry.tables),
            "recommended_tools": list(entry.tools),
            "content": config.redact_secrets(body),
            "truncated": truncated,
        }
