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
from ..tools import http_probe, query_db, read_runbook, run_one
from . import guardrails
from .state import HYPOTHESES


def make_nodes(llm=None):
    llm = llm or make_llm()

    def ingest(state):
        inc = dict(state["incident"])
        known = read_runbook.known_modules()
        if inc.get("module") not in known:
            return {"verdict": "needs_human",
                    "report": (f"未知采集器 {inc.get('module')!r}。"
                               f"可跑模块: {' '.join(known)}")}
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
        payload = {
            "module": inc["module"],
            "error": inc.get("error", ""),
            "reproduce_ok": rep.get("ok", False),
            "reproduce_tail": rep.get("tail", "")[-600:],
            "runbook_row": read_runbook.collectors_row(inc["module"]),
            "docstring": read_runbook.docstring(inc["module"], max_chars=1200),
        }
        d = llm.decide("classify", payload)
        hyp = d.get("hypothesis", "unknown")
        if hyp not in HYPOTHESES:
            hyp = "unknown"
        return {"hypothesis": hyp,
                "evidence": [f"[分级] {hyp} —— {d.get('rationale', '')}"]}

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
        elif hyp == "T_transient":
            ev.append("[取证] 瞬时故障无需深查:单跑已恢复即闭环")
        elif hyp == "C_parser":
            q = query_db.query(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")
            if q.get("ok"):
                ev.append("[取证] 库内表现符合解析级形态(请求可达但落表异常):"
                          f"现役表 {', '.join(r[0] for r in q['rows'][:12])}")
        elif hyp == "B_config":
            ev.append("[取证] 配置级:对照 config.json 对应节与 docstring 声明的"
                      " id/行号/列名(只读比对,修改需人审)")
        else:
            ev.append("[取证] 未知形态:证据已收拢,转人工")

        return {"evidence": ev, "steps": state.get("steps", 0) + 1}

    def propose(state):
        inc = state["incident"]
        payload = {
            "module": inc["module"],
            "error": inc.get("error", ""),
            "hypothesis": state.get("hypothesis", "unknown"),
            "evidence": state.get("evidence", [])[-6:],
            "runbook_row": read_runbook.collectors_row(inc["module"]),
        }
        d = llm.decide("propose", payload)
        proposal = d.get("proposal", "")
        verdict = d.get("verdict", "needs_human")
        hit, why = guardrails.veto(proposal)
        if hit:
            proposal = proposal + "\n\n[护栏否决] " + "; ".join(why)
            verdict = "needs_human"
        return {"fix_proposal": proposal, "verdict": verdict,
                "evidence": [f"[方案] {proposal[:500]}"]}

    def report(state):
        inc = state["incident"]
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        rep_ok = state.get("reproduce", {}).get("ok")
        lines = [
            f"# 断源诊断报告 · {inc.get('module')}",
            f"- 生成: {ts} | 模型: {state.get('llm')} | 模式: {config.mode()}",
            f"- 事件来源: {inc.get('source')} | 错误: {inc.get('error', '')}",
            "",
            f"## 结论: {state.get('verdict', '?')} "
            f"(假设分级: {state.get('hypothesis', '?')})",
            "",
            f"- 复现: {'成功(瞬时故障自愈)' if rep_ok else '失败'}",
            "",
            "## 证据链",
            *[f"{i+1}. {e}" for i, e in enumerate(state.get("evidence", []))],
            "",
            "## 修复方案",
            state.get("fix_proposal", "(无)"),
        ]
        text = "\n".join(lines)
        try:
            config.ensure_dirs()
            path = config.REPORTS / f"{time.strftime('%Y%m%d-%H%M%S')}-{inc.get('module')}.md"
            path.write_text(text, encoding="utf-8")
        except OSError:
            path = None
        return {"report": text, "evidence": [f"[报告] 已生成 {path or '(仅 stdout)'}"]}

    return {"ingest": ingest, "step_reproduce": reproduce, "classify": classify,
            "investigate": investigate, "propose": propose, "step_report": report}
    # 注:节点名不得与 IncidentState 键同名(langgraph 限制),
    # 故 reproduce/report 两个节点冠 step_ 前缀,状态键维持剧本术语。


# —— 路由器(条件边)——

def route_after_ingest(state) -> str:
    return "step_report" if state.get("verdict") else "step_reproduce"


def route_after_investigate(state) -> str:
    """取证循环的预算闸:unknown 且还有步数 → 再取证;否则进提案。"""
    if (state.get("hypothesis") == "unknown"
            and state.get("steps", 0) < state.get("max_steps", 6)):
        return "investigate"
    return "propose"
