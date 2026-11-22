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
import time

from .. import config
from ..llm.provider import make_llm
from ..tools import http_probe, incident_store, query_db, read_runbook, run_one
from . import guardrails
from .state import HYPOTHESES

MAX_PROPOSE_RETRIES = 2   # 方案被护栏打回后的重写预算(共最多 3 稿)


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
        return {"incident": inc, "steps": 0, "max_steps": config.MAX_STEPS,
                "llm": llm.name}

    def reproduce(state):
        inc = state["incident"]
        r = run_one.run_collector(inc["module"],
                                  replay_stdout=inc.get("replay_stdout"))
        ev = [f"[复现·{'replay' if r['replayed'] else 'live'}] "
              f"{'成功' if r['ok'] else '失败'}(exit={r['exit_code']}"
              + (f", {r['duration_s']}s" if r.get("duration_s") else "") + ")"]
        if not r["ok"]:
            ev.append("[复现·输出尾]\n" + r["tail"][-800:])
        return {"reproduce": r, "evidence": ev}

    def classify(state):
        inc, rep = state["incident"], state.get("reproduce", {})
        past = []
        try:
            past = incident_store.similar(inc["module"])
        except Exception:  # noqa: BLE001——经验记忆是增益不是依赖
            pass
        payload = {
            "kind": inc.get("kind", "error"),   # error=运行失败 | data_quality=数据缺口类
            "module": inc["module"],
            "error": inc.get("error", ""),
            "reproduce_ok": rep.get("ok", False),
            "reproduce_tail": rep.get("tail", "")[-600:],
            "runbook_row": read_runbook.collectors_row(inc["module"]),
            "docstring": read_runbook.docstring(inc["module"], max_chars=1200),
            "past_incidents": past,   # 经验记忆:同模块历史结论(有则参考复发形态)
        }
        d = llm.decide("classify", payload)
        hyp = d.get("hypothesis", "unknown")
        if hyp not in HYPOTHESES:
            hyp = "unknown"
        return {"hypothesis": hyp,
                "evidence": [f"[分级] {hyp} —— {d.get('rationale', '')}"],
                "usage": dict(llm.usage)}

    def investigate(state):
        inc = state["incident"]
        hyp = state.get("hypothesis", "unknown")
        mod = inc["module"]
        probes = inc.get("replay_probes", {})
        url = http_probe.ENDPOINTS.get(mod)
        ev: list[str] = []

        if hyp in ("A_endpoint", "E_dead", "D_spa") and url:
            r = http_probe.probe(url, replay=probes.get(url))
            if r.get("status") is not None:
                ev.append(f"[探针] {url} → HTTP {r['status']}"
                          + ("" if r["status"] < 400 else "(源主机层面异常)"))
                if hyp == "A_endpoint" and r["status"] < 400:
                    ev.append("[探针] 主机存活 → 排除端点整体迁移,"
                              "指向请求形态越界(对照 docstring 判例,如深分页 400)")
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
        else:
            ev.append("[取证] 未知形态:证据已收拢,转人工")
            # v1 单步取证说明:unknown 分支当前无额外确定性探针可跑,故直接设
            # investigate_done=True 提前收敛(防止空转 6 轮刷重复证据行,见 DESIGN §7);
            # route_after_investigate 的多步循环边为 v1.5 LLM 自主多轮选工具预留。
            return {"evidence": ev, "steps": state.get("steps", 0) + 1,
                    "investigate_done": True}

        return {"evidence": ev, "steps": state.get("steps", 0) + 1}

    def propose(state):
        inc = state["incident"]
        attempts = state.get("propose_attempts", 0)
        payload = {
            "module": inc["module"],
            "error": inc.get("error", ""),
            "hypothesis": state.get("hypothesis", "unknown"),
            "evidence": state.get("evidence", [])[-6:],
            "runbook_row": read_runbook.collectors_row(inc["module"]),
            "veto_feedback": state.get("veto_feedback", []),  # 上稿否决理由(若有)
        }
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
            rep_line = "成功(瞬时故障自愈)" if rep_state.get("ok") else "失败"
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
        text = "\n".join(lines)
        report_path = None
        # 与 incident_store 共用 is_replay_incident 单一防污染守卫:
        # 离线回放不落报告文件——判例:评测一天刷 200+ 报告文件,真实运维史被噪音淹没
        if not incident_store.is_replay_incident(inc):
            try:
                config.ensure_dirs()
                path = config.reports_dir() / f"{time.strftime('%Y%m%d-%H%M%S', now)}-{inc.get('module')}.md"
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


def route_after_investigate(state) -> str:
    """取证循环的预算闸:unknown 且还有步数 → 再取证;否则进提案。

    investigate_done=True 表示本轮无新证可取(如 v1 的 unknown 分支直接置 True),
    继续循环只会空转刷证据——立即收敛。该循环条件边为 v1.5 多步自主取证预留。"""
    if (state.get("hypothesis") == "unknown"
            and not state.get("investigate_done")
            and state.get("steps", 0) < state.get("max_steps", 6)):
        return "investigate"
    return "propose"


def route_after_propose(state) -> str:
    """生成-校验-打回循环:方案命中红线且重写预算未尽 → 回 propose 重写
    (否决理由在 veto_feedback 里随 payload 回流);否则结案。"""
    return "propose" if state.get("propose_regen") else "step_report"
