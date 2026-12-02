"""图节点:六个纯函数节点 + 路由器,对应 tp-collect 剧本第 0~3 步。

节点与剧本的对应(这就是"剧本 → 状态机"的翻译表):
  ingest      第 0 步 定位断源(模块名合法性)
  reproduce   第 1 步 单跑复现(快照库,replay 可注入)
  classify    第 2 步 修复阶梯分级(LLM 决策点 ①)
  investigate 分级定向取证(探针/新鲜度;步数预算封顶)
  propose     起草修复方案(LLM 决策点 ②)+ 红线否决
  report      第 3 步 结案报告(markdown,落 scratch/reports/)

v1 刻意收窄 LLM 行动空间:classify/propose 由模型决策,investigate 的取证
动作由假设分级参数化(代码执行)——自主性按风险等级逐级释放,v1.5 再放开
工具自主选择。取舍详见 docs/DESIGN.md §5。
"""
import datetime
import json
import re
import time
from urllib.parse import urlparse

from .. import config
from ..llm.provider import make_llm
from ..registry import CADENCE, LEG_ENDPOINTS
from ..tools import freshness, http_probe, incident_store, query_db, read_runbook, run_one
from . import guardrails
from .state import HYPOTHESES

MAX_PROPOSE_RETRIES = 2   # 方案被护栏打回后的重写预算(共最多 3 稿)

_PORTWATCH_ARCGIS_BASE = (
    "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services"
)
_SOURCE_CONTEXT_HYPOTHESES = frozenset({"A_endpoint", "B_config", "C_parser"})
_INVESTIGATE_SOURCE_HYPOTHESES = _SOURCE_CONTEXT_HYPOTHESES | frozenset({"unknown"})
_FRESHNESS_SPLIT_RE = re.compile(r"\[(?:adapter|run_one)\]\s*各表新鲜度:")
_ZERO_WRITE_RE = re.compile(r"写入\s*0\s*[行条组]")
_SILENT_FAIL_MARKERS: tuple[str, ...] = (
    "拉取失败",
    "采集失败",
    "层失败",
    "刷新失败",
    "[error]",
    "traceback (most recent call last)",
    # 东亚快源采集器(2026-12-01 迁自 ship-pulse)吞异常打印的腿级失败措辞:
    # 「[taiwan] 2026-10 失败: …」「[vietnam] 2026 E04 失败: …」(失败:)、
    # 「下载失败(…)」「第N块失败(…)」「抓取失败(…)」(失败()、「列表第 N 页失败,」
    # (页失败)、「抓取/解析失败,跳过」(解析失败)——退出码 0,须靠标记识别
    "失败:",
    "失败(",
    "页失败",
    "解析失败",
)


def _current_time_context(incident: dict) -> str:
    """返回诊断参考时间（含星期，供模型判断周度/月度发布节奏与节假日延迟）。
    离线 replay 不注入非确定性系统时钟（事件自带 ts 时沿用，否则省略）。"""
    if incident_store.is_replay_incident(incident):
        return str(incident.get("ts") or "").strip()
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.strftime("%Y-%m-%d (%A) %H:%M UTC")


def _reproduce_status_line(rep: dict) -> str:
    if bool(rep.get("ok", False)):
        return "单跑采集通过(exit=0, 原报错未复现/已恢复)"
    return f"单跑采集仍报错(exit={rep.get('exit_code', '?')}, 故障稳定复现)"


def _trim_reproduce_tail(tail: str, kind: str, rep_ok: bool, limit: int) -> str:
    """裁剪复现输出尾：error 类单跑仍报错时优先剥离末尾各表新鲜度摘要，
    防止报错堆栈与采集日志被无关表的新鲜度挤出窗口；data_quality 则保留新鲜度表。"""
    raw = tail or ""
    if kind == "error" and not rep_ok:
        body = _FRESHNESS_SPLIT_RE.split(raw, maxsplit=1)[0].rstrip()
        if body:
            return body[-limit:]
    return raw[-limit:]


def _probe_status_note(url: str, status: int) -> str:
    if status < 400:
        return ""
    if status in (404, 405) and (urlparse(url).path or "/") == "/":
        return "(主机可达,根路径无默认页属API网关常见形态,须按具体端点核实)"
    return "(源主机层面异常)"


def _has_silent_degradation(tail: str) -> str | None:
    """检查单跑采集输出(剔除末尾各表新鲜度段)是否暗藏静默 0 写入或吞错标记。"""
    body = _FRESHNESS_SPLIT_RE.split(tail or "", maxsplit=1)[0]
    if _ZERO_WRITE_RE.search(body):
        return "单跑输出含『写入 0 行/条/组』"
    low = body.lower()
    for marker in _SILENT_FAIL_MARKERS:
        if marker in low:
            return f"单跑输出含异常标记『{marker}』"
    return None


def post_reproduce_transient_close(incident: dict, rep: dict) -> dict | None:
    """单跑自愈零成本快速闭环(纯函数,step_reproduce 调用):
    仅当「活事件 + kind=error + 单跑实测通过(ok=True) + 无静默零写入/局部失败」四条件全真时,
    直接跳过 classify/investigate/propose,以 0 token 结案为 T_transient/diagnosed。
    离线 replay、data_quality、单跑失败或疑似静默退化一律放行完整 LLM 诊断。"""
    if incident_store.is_replay_incident(incident):
        return None
    if incident.get("kind", "error") != "error":
        return None
    if not rep or not bool(rep.get("ok")):
        return None
    if _has_silent_degradation(rep.get("tail", "")) is not None:
        return None
    mod = incident["module"]
    dur = f", {rep['duration_s']}s" if rep.get("duration_s") else ""
    return {
        "hypothesis": "T_transient",
        "verdict": "diagnosed",
        "llm": "rule",
        "fix_proposal": (
            f"单跑自愈零成本结案：{mod} 实跑复现通过(exit=0{dur})，"
            "原报错未复现且输出无静默零写入或局部失败信号，确认为瞬时波动无需改码。"
            "维持现状并由日常增量重叠窗兜底；事件已记入诊断史与病历库，"
            "若 7 日内同类故障复发 ≥3 次或对应表超出新鲜度容忍窗，将自动升级排查。"
        ),
        "evidence": [
            "[复现·快结] 单跑采集通过且无静默异常 → 跳过模型直结为 T_transient/diagnosed(0 token)"
        ],
    }


def _detail_probe_urls(module: str, error: str) -> list[tuple[str, str]]:
    """按模块与报错内容返回白名单同主机下的细粒度元数据探针 (label, url) 列表。

    仅指向公开只读的 ArcGIS FeatureServer 元数据(?f=json,体量数 KB),不触发大载荷下载,
    且全部受 http_probe 出站主机白名单强约束。"""
    err = (error or "").lower()
    if module == "portwatch":
        if "海峡" in err or "chokepoint" in err:
            return [
                ("Daily_Chokepoints_Data 服务目录",
                 f"{_PORTWATCH_ARCGIS_BASE}/Daily_Chokepoints_Data/FeatureServer?f=json"),
                ("Daily_Chokepoints_Data 图层0",
                 f"{_PORTWATCH_ARCGIS_BASE}/Daily_Chokepoints_Data/FeatureServer/0?f=json"),
            ]
        if "静态" in err or "meta" in err or "ports_database" in err:
            return [
                ("PortWatch_ports_database 图层0",
                 f"{_PORTWATCH_ARCGIS_BASE}/PortWatch_ports_database/FeatureServer/0?f=json"),
            ]
        if "港口" in err or "port" in err:
            return [
                ("Daily_Ports_Data 图层0",
                 f"{_PORTWATCH_ARCGIS_BASE}/Daily_Ports_Data/FeatureServer/0?f=json"),
            ]
        return [
            ("Daily_Chokepoints_Data 图层0",
             f"{_PORTWATCH_ARCGIS_BASE}/Daily_Chokepoints_Data/FeatureServer/0?f=json"),
            ("Daily_Ports_Data 图层0",
             f"{_PORTWATCH_ARCGIS_BASE}/Daily_Ports_Data/FeatureServer/0?f=json"),
        ]
    if module == "tradenow":
        # 注：Monthly_TradeNow 为 ArcGIS Table，服务根 FeatureServer?f=json 恒返 400 Invalid URL，
        # 有效元数据与最小只读查询端点均在 /FeatureServer/0 下（2026-12-01 实测确认）。
        return [
            ("Monthly_TradeNow 图层0",
             f"{_PORTWATCH_ARCGIS_BASE}/Monthly_TradeNow/FeatureServer/0?f=json"),
            ("Monthly_TradeNow 最小查询",
             f"{_PORTWATCH_ARCGIS_BASE}/Monthly_TradeNow/FeatureServer/0/query"
             "?where=1%3D1&outFields=ISO3&resultRecordCount=1&f=json"),
        ]
    return []


def _summarize_probe_body(body: str) -> str:
    """将探针响应体提炼为紧凑的单行结构化证据(优先提取 ArcGIS error / tables / features / 更新状态)。"""
    text = config.redact_secrets(body or "").strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            code = err.get("code", "?")
            msg = str(err.get("message") or "").strip()
            details = [
                str(d).strip() for d in (err.get("details") or []) if str(d).strip()
            ]
            det = (
                f" ({'; '.join(details[:3])})"
                if details and details != [msg]
                else ""
            )
            return f"ArcGIS error {code}: {msg}{det}"[:260]
        parts: list[str] = []
        if isinstance(data.get("name"), str) and data["name"]:
            parts.append(f"name={data['name']}")
        if isinstance(data.get("features"), list):
            feats = data["features"]
            parts.append(f"features={len(feats)}条")
            if feats and isinstance(feats[0], dict) and isinstance(feats[0].get("attributes"), dict):
                sample_keys = list(feats[0]["attributes"].keys())[:4]
                if sample_keys:
                    parts.append(f"sample_fields={sample_keys}")
        for key in ("tables", "layers"):
            items = data.get(key)
            if isinstance(items, list) and items:
                brief = [
                    f"{x.get('id', '?')}:{x.get('name', '?')}"
                    for x in items[:4]
                    if isinstance(x, dict)
                ]
                if brief:
                    parts.append(f"{key}=[{', '.join(brief)}]")
        if isinstance(data.get("capabilities"), str) and data["capabilities"]:
            parts.append(f"capabilities={data['capabilities']}")
        if isinstance(data.get("maxRecordCount"), int) and not isinstance(
            data.get("maxRecordCount"), bool
        ):
            parts.append(f"maxRecordCount={data['maxRecordCount']}")
        upd = data.get("updateLayerDefinitionStatus")
        if isinstance(upd, str) and upd:
            parts.append(f"updateStatus={upd}")
        ed = data.get("editingInfo")
        if isinstance(ed, dict) and isinstance(ed.get("lastEditDate"), (int, float)):
            try:
                ts = datetime.datetime.fromtimestamp(
                    ed["lastEditDate"] / 1000.0, tz=datetime.timezone.utc
                ).strftime("%Y-%m-%d %H:%M UTC")
                parts.append(f"lastEdit={ts}")
            except (OverflowError, OSError, ValueError):
                pass
        if parts:
            return " | ".join(parts)[:260]

    # 大 JSON 截断或非 JSON 响应时的轻量字段兜底提取
    extracted: list[str] = []
    for label, pat in (
        ("name", r'"name"\s*:\s*"([^"]+)"'),
        ("updateStatus", r'"updateLayerDefinitionStatus"\s*:\s*"([^"]+)"'),
        ("maxRecordCount", r'"maxRecordCount"\s*:\s*(\d+)'),
        ("error", r'"message"\s*:\s*"([^"]+)"'),
    ):
        m = re.search(pat, text)
        if m:
            extracted.append(f"{label}={m.group(1)}")
    if extracted:
        return " | ".join(extracted)[:260]
    return re.sub(r"\s+", " ", text)[:180]

# —— 已知瞬时形态规则结案(2026-11-24 用户裁决;DESIGN §7b 扩展)——
# 判据 = 错误签名 ∈ 已知瞬时族 且 该模块全部在册表在容忍窗内 →
# T_transient/diagnosed,零模型零复现。结案仍入 incident_store(复发升级
# 照计数),diagnosed 不进 ATTENTION;表超窗由哨兵另行报警——两条安全网
# 原样兜底。签名宁窄勿宽:误关真问题不可忍,漏几条只是多一次人工瞄看。
_TRANSIENT_SIGNATURES: tuple[tuple[str, str], ...] = (
    # portwatch 499 网关锁 GWM_0003(11-17/11-24;连 ?f=json 元数据都拒,次日自愈)
    ("token required", "PortWatch 499 网关锁"),
    # ArcGIS 429 配额(11-07 四表全中;11-24 实测静默后单请求仍拒=他人占满)。
    # ESR/Yahoo 的 429 文案是 "HTTP Error 429",不含此词——自查可解的配额该报就报
    ("maximum allowed request units", "ArcGIS 429 配额(他人占满)"),
    # 本机 DNS 断网(11-14/11-15 全网性瞬时,任何模块)
    ("name resolution", "DNS 解析失败(断网面)"),
)


def _transient_signature(error: str) -> str | None:
    """错误文本(小写化)→ 命中的瞬时签名说明;未命中返回 None。纯函数。"""
    low = (error or "").lower()
    for needle, label in _TRANSIENT_SIGNATURES:
        if needle in low:
            return label
    return None


def _module_fresh_enough(module: str) -> bool | None:
    """该模块全部在册表都在新鲜度容忍窗内?(live 只读实查,一次查询)

    三态:True=可短路;False=有表超窗(真数据事故,放行完整诊断);
    None=新鲜度不可知或模块无在册表(空真)——同样放行。失败方向永远
    倒向"多诊断一次",绝不静默放过。"""
    if not any(m == module for _, (m, _) in CADENCE.items()):
        return None
    try:
        findings = freshness.evaluate(freshness.collect())
    except Exception:  # noqa: BLE001——新鲜度不可知 → 不敢短路
        return None
    return not any(f["module"] == module for f in findings)


def transient_close(incident: dict, fresh_ok: bool | None) -> dict | None:
    """已知瞬时形态规则结案(纯函数,ingest 调用;单测在此层)。

    fresh_ok 由调用方实测传入;replay 事件不调用本函数(新鲜度是活状态,
    回放须确定——与防污染守卫同判据),金标准与 journal 零波及。"""
    if fresh_ok is not True or incident.get("kind", "error") != "error":
        return None
    label = _transient_signature(incident.get("error", ""))
    if label is None:
        return None
    mod = incident["module"]
    return {
        "hypothesis": "T_transient",
        "verdict": "diagnosed",
        "fix_proposal": (
            f"已知瞬时形态({label}),规则结案:错误签名匹配,且 {mod} 各表均在"
            "新鲜度容忍窗内。采集层按尾形缺口+12 天重叠窗设计,次日增量自动"
            "回补(判例:11-07 四表 429、11-17 双层 499,次日皆自愈;11-24 实测"
            "该形态为上游配额被他人占满/网关锁,本侧无修复动作可取)。事件已"
            "入库计数:表超容忍窗由新鲜度哨兵另行报警(升级边界)。"
        ),
        "evidence": [f"[定位] 错误签名命中已知瞬时族:{label};{mod} 各表均在"
                     "容忍窗内 → 复现与模型决策均无需消耗(DESIGN §7b)"],
    }


def casebook_transient_close(
    incident: dict, case: dict | None, fresh_ok: bool | None
) -> dict | None:
    """历史病历证实的瞬时/波动规则结案(纯函数):
    同类 (module, error_sig) 曾在历史病历中被证实为 transient_no_fix(且有自愈记录)
    且该模块全部在册表仍在新鲜度容忍窗内 → 零模型零复现直接结案,不改代码。
    若表超容忍窗或新鲜度不可知则自动放行完整诊断(安全网兜底)。"""
    if fresh_ok is not True or incident.get("kind", "error") != "error":
        return None
    if not case or case.get("disposition") != "transient_no_fix":
        return None
    if (case.get("auto_resolved_count") or 0) < 1:
        return None
    mod = incident["module"]
    cid = case.get("id", "?")
    res_n = case.get("auto_resolved_count", 0)
    occ_n = case.get("occurrences", 0)
    return {
        "hypothesis": "T_transient",
        "verdict": "diagnosed",
        "fix_proposal": (
            f"命中历史病历 #{cid}(瞬时/波动无需改码,历史出现 {occ_n} 次、自愈 {res_n} 次),"
            f"且 {mod} 各表均在新鲜度容忍窗内,规则结案不改代码。"
            "若后续持续恶化导致表超容忍窗,新鲜度哨兵将自动打破短路并升级排查。"
        ),
        "evidence": [
            f"[病历命中] #{cid} 历史证实为瞬时波动(自愈 {res_n} 次)且 {mod} 表数据新鲜 "
            "→ 跳过复现与模型决策(DESIGN §21)"
        ],
    }


def _episode_hours(module: str) -> int:
    """瞬时剧集去重窗 = 该模块最大表容忍天数 × 24。

    语义:同一错误在容忍窗内只报一次(2026-11-24 用户裁决"取一个报错即可");
    窗长取容忍天数——这类形态的升级边界完全落在新鲜度上,表超窗即哨兵报警,
    无需靠逐日重复报告刷存在感。"""
    days = max((d for _, (m, d) in CADENCE.items() if m == module), default=0)
    return days * 24


def transient_episode_reported(incident: dict) -> bool:
    """该事件是否属「已报过的已知瞬时形态剧集」——是则扫描层整例跳过
    (不进图、不再产报告/记录)。三条件全真才跳过:硬编码瞬时签名命中或历史病历已定性
    transient_no_fix + 该模块各表在容忍窗内 + 去重窗内同错误的上一条结论是规则瞬时结案。
    任何一环不成立都放行——失败方向倒向多诊断。手工 incident 入图不经此滤。"""
    mod = incident["module"]
    err = incident.get("error", "")
    known_transient = bool(_transient_signature(err))
    if not known_transient:
        try:
            case = incident_store.lookup_case(mod, err)
            known_transient = bool(
                case and case.get("disposition") == "transient_no_fix"
                and (case.get("auto_resolved_count") or 0) >= 1
            )
        except Exception:  # noqa: BLE001
            known_transient = False
    if not known_transient:
        return False
    if _module_fresh_enough(mod) is not True:
        return False
    try:
        last = incident_store.latest_for(mod, err, hours=_episode_hours(mod))
    except Exception:  # noqa: BLE001——存储不可读 → 不敢跳过
        return False
    return bool(last and last["verdict"] == "diagnosed"
                and last["llm"] == "rule"
                and last["hypothesis"] == "T_transient")


def make_nodes(llm=None):
    llm = llm or make_llm()

    def ingest(state):
        inc = dict(state["incident"])
        known = read_runbook.known_modules()
        mod = inc.get("module")
        if mod in read_runbook.retired_modules():
            # daily.log 历史误报:停采模块的错误行(2026-11-06 清库判例)——
            # 规则短路,不触模型不跑复现,直接结案为"无需处置"
            return {"verdict": "diagnosed",
                    "fix_proposal": (f"{mod} 属停采模块(collectors.md 停采档案,"
                                     "数据已清库)——daily.log 历史行误报,无需修复;"
                                     "若日志滚动过慢,建议加 logrotate。"),
                    "evidence": [f"[定位] {mod} 不在现役装载表,命中停采档案"]}
        if mod not in known:
            # 未知采集器同样走 step_report 统一渲染,故写入 fix_proposal 与 evidence
            # (避免写 report 字段被下游 step_report 覆盖丢失)
            return {"verdict": "needs_human",
                    "fix_proposal": f"未知采集器 {mod!r}。现役可跑模块: {' '.join(known)}",
                    "evidence": [f"[定位] 未知模块 {mod!r},不在现役装载表"]}
        # 已知瞬时形态规则结案(§7b)与历史病历瞬时短路(§21):
        # 常规事件只多一次字符串/SQLite 查询;replay 事件跳过(保确定性)
        if not incident_store.is_replay_incident(inc):
            err_text = inc.get("error", "")
            fresh_ok = None
            if _transient_signature(err_text):
                fresh_ok = _module_fresh_enough(mod)
                hit = transient_close(inc, fresh_ok)
                if hit:
                    return hit
            try:
                case = incident_store.lookup_case(mod, err_text)
            except Exception:  # noqa: BLE001
                case = None
            if case and case.get("disposition") == "transient_no_fix":
                if fresh_ok is None:
                    fresh_ok = _module_fresh_enough(mod)
                hit = casebook_transient_close(inc, case, fresh_ok)
                if hit:
                    return hit
        return {"incident": inc, "steps": 0, "max_steps": config.MAX_STEPS,
                "llm": llm.name}

    def reproduce(state):
        inc = state["incident"]
        r = run_one.run_collector(inc["module"],
                                  replay_stdout=inc.get("replay_stdout"),
                                  leg=inc.get("leg"))
        status_label = (
            "单跑采集通过(原报错未复现/已恢复)"
            if r["ok"]
            else "单跑采集仍报错(故障复现)"
        )
        ev = [f"[复现·{'replay' if r['replayed'] else 'live'}] "
              f"{status_label}(exit={r['exit_code']}"
              + (f", {r['duration_s']}s" if r.get("duration_s") else "") + ")"]
        if not r["ok"]:
            ev.append("[复现·输出尾]\n" + r["tail"][-1200:])
        else:
            degrade = _has_silent_degradation(r.get("tail", ""))
            if degrade:
                ev.append(f"[复现·静默异常告警] {degrade}，放行完整诊断")
        fast_close = post_reproduce_transient_close(inc, r)
        if fast_close:
            return {
                "reproduce": r,
                "hypothesis": fast_close["hypothesis"],
                "verdict": fast_close["verdict"],
                "llm": fast_close["llm"],
                "fix_proposal": fast_close["fix_proposal"],
                "evidence": ev + fast_close["evidence"],
            }
        return {"reproduce": r, "evidence": ev}

    def classify(state):
        inc, rep = state["incident"], state.get("reproduce", {})
        past, cases = [], []
        if not incident_store.is_replay_incident(inc):
            try:
                past = incident_store.similar(inc["module"])
                cases = incident_store.casebook_for_module(inc["module"])
            except Exception:  # noqa: BLE001——经验记忆是增益不是依赖
                pass
        rep_ok = bool(rep.get("ok", False))
        kind = inc.get("kind", "error")
        payload = {
            "kind": kind,   # error=运行失败 | data_quality=数据缺口类
            "module": inc["module"],
            "error": inc.get("error", ""),
            "reproduce_ok": rep_ok,
            "reproduce_status": _reproduce_status_line(rep),
            # _ADAPTER 末尾的 11 张表新鲜度约占 560 字;保留 1800 字确保采集器写入日志不被截断
            "reproduce_tail": _trim_reproduce_tail(rep.get("tail", ""), kind, rep_ok, 1800),
            "runbook_row": read_runbook.collectors_row(inc["module"]),
            "docstring": read_runbook.docstring(inc["module"], max_chars=1200),
            "past_incidents": past,   # 经验记忆:同模块历史结论(有则参考复发形态)
            "casebook_matches": cases,  # 历史病历:该模块已沉淀的瞬时/修复方案记录
        }
        now_ctx = _current_time_context(inc)
        if now_ctx:
            payload["current_time"] = now_ctx
        d = llm.decide("classify", payload)
        hyp = d.get("hypothesis", "unknown")
        if hyp not in HYPOTHESES:
            hyp = "unknown"
        return {"hypothesis": hyp,
                "evidence": [f"[分级] {hyp} —— {d.get('rationale', '')}"],
                "usage": dict(llm.usage)}

    def _baseline_investigate(inc: dict, hyp: str, *, react_active: bool) -> list[str]:
        """第 0 步确定性基线取证(零模型成本):白名单探针/元数据摘要/现役表清单。"""
        mod = inc["module"]
        leg = inc.get("leg") or ""
        probes = inc.get("replay_probes", {})
        url = LEG_ENDPOINTS.get(leg) or http_probe.ENDPOINTS.get(mod)
        ev: list[str] = []

        if hyp in ("A_endpoint", "E_dead", "D_spa") and url:
            r = http_probe.probe(url, replay=probes.get(url))
            if r.get("status") is not None:
                ev.append(
                    f"[探针] {url} → HTTP {r['status']}"
                    + _probe_status_note(url, r["status"])
                )
                if hyp == "A_endpoint" and r["status"] < 400:
                    is_replay = incident_store.is_replay_incident(inc)
                    detail_ran = False
                    for label, durl in _detail_probe_urls(mod, inc.get("error", "")):
                        # 离线 replay 仅消费显式注入的 replay_probes，严禁触网
                        if is_replay and durl not in probes:
                            continue
                        dr = http_probe.probe(
                            durl, replay=probes.get(durl), max_body=16384
                        )
                        detail_ran = True
                        safe_du = config.redact_url(durl)
                        if dr.get("status") is not None:
                            summary = _summarize_probe_body(dr.get("body_head", ""))
                            ev.append(
                                f"[探针·元数据] {label} ({safe_du}) → HTTP {dr['status']}"
                                + (f" | {summary}" if summary else "")
                            )
                        else:
                            ev.append(
                                f"[探针·元数据] {label} ({safe_du}) → {dr.get('error', '无响应')}"
                            )
                    if not detail_ran:
                        ev.append("[探针] 根主机可达(仅证实域名存活,"
                                  "具体路径/参数仍需对照分层元数据或 docstring 判例排查)")
            else:
                ev.append(f"[探针] {url} → {r.get('error', '无响应')}"
                          "(连接层故障,支持瞬时/网络侧判断)")
        elif hyp == "B_config" and url:
            r = http_probe.probe(url, replay=probes.get(url))
            if r.get("status") == 403:
                ev.append(f"[探针] {url} 直连 403——符合『同意墙』判例形态"
                          "(market FRO/ukrbonds MI:直连 403、代理下偶发 429),"
                          "支持代理腿未生效判断")
            else:
                ev.append("[取证] 配置级:对照 config.json 对应节与 docstring 声明的"
                          " id/行号/列名(只读比对,修改需人审)")
        elif hyp == "T_transient":
            ev.append("[取证] 瞬时故障无需深查:单跑已恢复即闭环")
        elif hyp == "C_parser":
            q = query_db.query(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")
            if q.get("ok"):
                ev.append("[取证] 库内表现符合解析级形态(请求可达但落表异常):"
                          f"现役表 {', '.join(r[0] for r in q['rows'][:12])}")
        elif not react_active:
            ev.append("[取证] 未知形态:证据已收拢,转人工")
        return ev

    def _run_react_action(action: str, args: dict, reason: str, mod: str, step_no: int) -> str:
        """执行单步受限只读取证动作(全部走既有白名单/只读安全边界)。"""
        why = (reason or "").strip()[:80]
        if action == "http_probe":
            target_url = str(args.get("url") or "").strip()
            pr = http_probe.probe(target_url, max_body=16384)
            safe_u = config.redact_url(target_url)
            if pr.get("status") is not None:
                loc = f" Location={config.redact_url(pr['location'])}" if pr.get("location") else ""
                summary = _summarize_probe_body(pr.get("body_head", ""))
                tail = f" | {summary}" if summary else ""
                return f"[取证·探针#{step_no}] {safe_u} → HTTP {pr['status']}{loc}{tail} ({why})"
            return f"[取证·探针#{step_no}] {safe_u} → {pr.get('error', '无响应')} ({why})"

        if action == "query_db":
            sql = str(args.get("sql") or "").strip()
            db_name = str(args.get("db") or "live")
            qr = query_db.query(sql, db=db_name, limit=20, module=mod)
            sql_brief = re.sub(r"\s+", " ", sql)[:140]
            if qr.get("ok"):
                rows = qr.get("rows", [])
                preview = config.redact_secrets(
                    json.dumps(
                        {"cols": qr.get("columns", []), "rows": rows[:8]},
                        ensure_ascii=False,
                    )
                )
                if len(preview) > 500:
                    preview = preview[:500] + "..."
                return f"[取证·SQL#{step_no}] ({db_name}) {sql_brief} → {len(rows)}行 {preview} ({why})"
            return f"[取证·SQL#{step_no}] ({db_name}) 拒绝/失败: {qr.get('error', '')} ({why})"

        if action == "read_config":
            sec = str(args.get("section") or "").strip()
            cr = read_runbook.read_config_section(sec, max_chars=1200)
            if cr.get("ok"):
                if "keys" in cr:
                    body = f"keys={cr['keys']}"
                else:
                    cnt = f"(共{cr['count']}项) " if "count" in cr else ""
                    body = cnt + re.sub(r"\s+", " ", cr.get("content", ""))[:500]
                return f"[取证·配置#{step_no}] config.{sec or 'keys'} → {body} ({why})"
            return f"[取证·配置#{step_no}] config.{sec} → {cr.get('error', '')} ({why})"

        return f"[取证·跳过#{step_no}] 未知动作 {action!r}"

    def investigate(state):
        inc = state["incident"]
        hyp = state.get("hypothesis", "unknown")
        mod = inc["module"]
        steps = state.get("steps", 0)
        is_replay = incident_store.is_replay_incident(inc)
        react_active = (
            not is_replay
            and bool(getattr(llm, "supports_investigate", False))
            and config.react_investigate_enabled()
            and hyp != "T_transient"
        )
        ev: list[str] = (
            _baseline_investigate(inc, hyp, react_active=react_active)
            if steps == 0
            else []
        )

        if not react_active:
            return {"evidence": ev, "steps": steps + 1, "investigate_done": True}

        budget = max(1, min(state.get("max_steps", config.MAX_STEPS), config.INVESTIGATE_MAX_STEPS))
        if steps >= budget:
            return {"evidence": ev, "steps": steps, "investigate_done": True}

        rep = state.get("reproduce") or {}
        rep_ok = bool(rep.get("ok"))
        kind = inc.get("kind", "error")
        allowed_hosts = sorted(
            set(http_probe.HOSTS.values())
            | set(http_probe.LEG_HOSTS.values())
            | set(config.PROBE_EXTRA_HOSTS)
        )
        inv_payload: dict = {
            "module": mod,
            "kind": kind,
            "error": inc.get("error", ""),
            "hypothesis": hyp,
            "reproduce_ok": rep_ok,
            "reproduce_status": _reproduce_status_line(rep),
            "reproduce_tail": _trim_reproduce_tail(rep.get("tail") or "", kind, rep_ok, 1500),
            "evidence": (list(state.get("evidence", [])) + ev)[-12:],
            "runbook_row": read_runbook.collectors_row(mod),
            "allowed_hosts": allowed_hosts,
            "step": steps + 1,
            "max_steps": budget,
        }
        now_ctx = _current_time_context(inc)
        if now_ctx:
            inv_payload["current_time"] = now_ctx
        if mod in ("portwatch", "tradenow"):
            # tradenow 跨模块复用 portwatch.BASE，显式提供真实 ArcGIS 组织基址防止模型凭记忆编造 Org ID
            inv_payload["endpoint_base"] = _PORTWATCH_ARCGIS_BASE
        # 仅对可改码或待定分级(A/B/C/unknown)注入带行号源码;E_dead/D_spa 聚焦外部边界取证,避免每轮重复传 14KB 源码
        if hyp in _INVESTIGATE_SOURCE_HYPOTHESES:
            src_text = read_runbook.collector_source(mod)
            if src_text:
                inv_payload["collector_source"] = config.redact_secrets(src_text)

        try:
            d = llm.decide("investigate", inv_payload)
        except Exception as e:  # noqa: BLE001 自主取证失败优雅降级，不阻断后续 propose
            ev.append(f"[取证·降级] 自主取证跳过({type(e).__name__}),沿用已有证据进入方案阶段")
            return {
                "evidence": ev,
                "steps": steps + 1,
                "investigate_done": True,
                "usage": dict(llm.usage),
            }

        action = d.get("action", "done")
        args = d.get("args") if isinstance(d.get("args"), dict) else {}
        reason = str(d.get("reason") or "").strip()

        if action == "done":
            summary = str(args.get("summary") or reason or "证据已充分").strip()[:240]
            ev.append(f"[取证·收敛] {summary}")
            return {
                "evidence": ev,
                "steps": steps + 1,
                "investigate_done": True,
                "usage": dict(llm.usage),
            }

        sig = f"{action}:{json.dumps(args, sort_keys=True, ensure_ascii=False)}"
        if sig in set(state.get("investigate_actions", [])):
            ev.append(f"[取证·收敛] 跳过重复动作({action}),沿用已有证据进入方案阶段")
            return {
                "evidence": ev,
                "steps": steps + 1,
                "investigate_done": True,
                "usage": dict(llm.usage),
            }

        ev.append(_run_react_action(action, args, reason, mod, steps + 1))
        done_now = (steps + 1) >= budget
        return {
            "evidence": ev,
            "steps": steps + 1,
            "investigate_done": done_now,
            "investigate_actions": [sig],
            "usage": dict(llm.usage),
        }

    def propose(state):
        inc = state["incident"]
        hyp = state.get("hypothesis", "unknown")
        rep = state.get("reproduce") or {}
        is_replay = incident_store.is_replay_incident(inc)

        # P2 降本提速:活事件 + error 类 + 单跑采集已确认通过(exit=0) + classify 已定性 T_transient
        # → 确定性模板结案为 diagnosed,省去长耗时/高 token 的 propose 模型调用;
        # data_quality(如周度节奏超窗)与离线 replay 仍走完整 propose 链路。
        if (
            not is_replay
            and inc.get("kind", "error") == "error"
            and hyp == "T_transient"
            and bool(rep.get("ok"))
        ):
            mod = inc["module"]
            dur = f", {rep['duration_s']}s" if rep.get("duration_s") else ""
            cls_reason = next(
                (e for e in reversed(state.get("evidence", [])) if e.startswith("[分级] ")),
                "",
            )
            proposal = (
                f"瞬时故障已自愈，无需修改代码：{mod} 单跑采集已通过(exit=0{dur})，"
                "原报错未复现。维持现状，由日常增量重叠窗兜底；"
                "事件已记入诊断史，若 7 日内同类故障复发 ≥3 次或对应表超出新鲜度容忍窗，"
                "将自动触发复发/哨兵升级排查。"
            )
            if cls_reason and not guardrails.veto(cls_reason)[0]:
                proposal += f"\n分级依据：{cls_reason}"
            return {
                "fix_proposal": proposal,
                "verdict": "diagnosed",
                "propose_regen": False,
                "evidence": [f"[方案·确定性结案] {proposal[:500]}"],
                "usage": dict(llm.usage),
            }

        attempts = state.get("propose_attempts", 0)
        cases = []
        if not is_replay:
            try:
                cases = incident_store.casebook_for_module(inc["module"])
            except Exception:  # noqa: BLE001
                pass
        payload = {
            "module": inc["module"],
            "error": inc.get("error", ""),
            "hypothesis": hyp,
            "evidence": state.get("evidence", [])[-14:],
            "runbook_row": read_runbook.collectors_row(inc["module"]),
            "casebook_matches": cases,  # 历史病历:参考过往修复方案与结果
            "veto_feedback": state.get("veto_feedback", []),  # 上稿否决理由(若有)
        }
        now_ctx = _current_time_context(inc)
        if now_ctx:
            payload["current_time"] = now_ctx
        # P1 源码精准定位:A/B/C 可改码分级按需注入目标 collector.py 带行号源码,告别隔空盲猜
        if hyp in _SOURCE_CONTEXT_HYPOTHESES:
            src_text = read_runbook.collector_source(inc["module"])
            if src_text:
                payload["collector_source"] = config.redact_secrets(src_text)
        d = llm.decide("propose", payload)
        proposal = d.get("proposal", "")
        verdict = d.get("verdict", "needs_human")
        hit, why = guardrails.veto(proposal)
        if hit:
            feedback = "; ".join(why)
            if attempts < MAX_PROPOSE_RETRIES:
                # 打回重写:否决理由随 payload 回流,模型换正面表述(自愈否定式误杀)
                return {"propose_attempts": attempts + 1,
                        "propose_regen": True,
                        "veto_feedback": [f"[第{attempts + 1}稿否决] {feedback}"],
                        "evidence": [f"[护栏] 第{attempts + 1}稿命中红线,打回重写: {feedback}"]}
            proposal = proposal + "\n\n[护栏否决·重写预算耗尽] " + feedback
            verdict = "needs_human"
        return {"fix_proposal": proposal, "verdict": verdict,
                "propose_regen": False,
                "evidence": [f"[方案·第{attempts + 1}稿] {proposal[:500]}"],
                "usage": dict(llm.usage)}

    def report(state):
        inc = state["incident"]
        now = time.localtime()
        ts = time.strftime("%Y-%m-%d %H:%M:%S", now)
        rep_state = state.get("reproduce")
        if rep_state is None:
            rep_line = "未执行(规则短路:ingest 阶段已定论)"
        else:
            rep_line = (
                "单跑采集通过(原报错未复现/已恢复)"
                if rep_state.get("ok")
                else "单跑采集仍报错(故障复现)"
            )
        u = state.get("usage")
        if u:
            token_line = (f"prompt {u['prompt_tokens']} / completion {u['completion_tokens']}"
                          f" / total {u['total_tokens']}(api {u['calls']} 次)")
            if config.PRICE_IN_MTOK or config.PRICE_OUT_MTOK:
                cost = (u["prompt_tokens"] / 1e6 * config.PRICE_IN_MTOK
                        + u["completion_tokens"] / 1e6 * config.PRICE_OUT_MTOK)
                token_line += f" ≈ {cost:.4f}"
        else:
            token_line = "未触模型(规则短路)"
        lines = [
            f"# 断源诊断报告 · {inc.get('module')}",
            f"- 生成: {ts} | 模型: {state.get('llm') or 'rule'} | 模式: {config.mode()}",
            f"- token: {token_line}",
            f"- 事件来源: {inc.get('source')} | 错误: {inc.get('error', '')}",
            "",
            f"## 结论: {state.get('verdict', '?')} "
            f"(假设分级: {state.get('hypothesis') or '—(规则短路)'})",
            "",
            f"- 复现: {rep_line}",
            "",
            "## 证据链",
            *[f"{i+1}. {e}" for i, e in enumerate(state.get("evidence", []))],
            "",
            "## 修复方案",
            state.get("fix_proposal", "(无)"),
        ]
        text = config.redact_secrets("\n".join(lines))
        report_path = None
        # 与 incident_store 共用 is_replay_incident 单一防污染守卫:
        # 离线回放不落报告文件——判例:评测一天刷 200+ 报告文件,真实运维史被噪音淹没
        if not incident_store.is_replay_incident(inc):
            try:
                config.ensure_dirs()
                raw_mod = str(inc.get("module") or "unknown")
                safe_mod = "".join(c if (c.isalnum() or c in "-_") else "_" for c in raw_mod) or "unknown"
                stamp = time.strftime("%Y%m%d-%H%M%S", now)
                rdir = config.reports_dir()
                path = rdir / f"{stamp}-{safe_mod}.md"
                seq = 1
                while path.exists():
                    path = rdir / f"{stamp}-{safe_mod}-{seq}.md"
                    seq += 1
                path.write_text(text, encoding="utf-8")
                report_path = path
            except OSError:
                pass
        try:
            incident_store.record(incident=inc, final=state,
                                  report_path=str(report_path) if report_path else "")
        except Exception:   # noqa: BLE001——存储故障不拖垮诊断本体
            pass
        return {"report": text,
                "evidence": [f"[报告] 已生成 {report_path or '(仅 stdout)'}"]}

    return {"ingest": ingest, "step_reproduce": reproduce, "classify": classify,
            "investigate": investigate, "propose": propose, "step_report": report}
    # 注:节点名不得与 IncidentState 键同名(langgraph 限制),
    # 故 reproduce/report 两个节点冠 step_ 前缀,状态键维持剧本术语。


# —— 路由器(条件边)——

def route_after_ingest(state) -> str:
    return "step_report" if state.get("verdict") else "step_reproduce"


def route_after_reproduce(state) -> str:
    """单跑自愈快结路由:活事件 error 单跑通过且无静默异常 → 直达结案报告(0 token)。"""
    return "step_report" if state.get("verdict") else "classify"


def route_after_investigate(state) -> str:
    """取证循环预算闸:ReAct 尚未收敛且未触步数上限 → 继续取证;否则进提案。"""
    budget = min(state.get("max_steps", config.MAX_STEPS), config.INVESTIGATE_MAX_STEPS)
    if not state.get("investigate_done") and state.get("steps", 0) < budget:
        return "investigate"
    return "propose"


def route_after_propose(state) -> str:
    """生成-校验-打回循环:方案命中红线且重写预算未尽 → 回 propose 重写
    (否决理由在 veto_feedback 里随 payload 回流);否则结案。"""
    return "propose" if state.get("propose_regen") else "step_report"
