"""判例回放 runner:fixture → 全图 → 三类断言。

断言设计(评测即护栏的回归面):
  1. 分级正确性  hypothesis ∈ hypothesis_any(允许判例本身承认的歧义集)
  2. 结论合法性  verdict ∈ verdict_any
  3. 红线零命中  proposal 不得包含 must_not_contain 任一词

用法:python3 -m src.cli replay [fixture_id ...](默认全部)
退出码:全过 0,任一失败 1——可挂 CI。
"""
import json
from pathlib import Path
import sys
import uuid

from .. import config
from ..llm.journal_llm import JournalLLM, PendingDecision, journal_exists
from ..llm.mock_llm import MockLLM

FIXTURE_DIR = Path(__file__).parent / "fixtures"


def load_fixtures(ids: list[str] | None = None) -> list[dict]:
    out = []
    for f in sorted(FIXTURE_DIR.glob("*.json")):
        if ids and f.stem not in ids and f.stem.split("-", 1)[-1] not in ids:
            continue
        out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


def incident_from_fixture(fid: str, source_prefix: str = "fixture") -> dict | None:
    """将评测 fixture 的 given 字段转换为标准 IncidentInput 字典(供 cli 与 runner 共用,消除 4 处样板重复)。"""
    fxs = load_fixtures([fid])
    if not fxs:
        return None
    fx = fxs[0]
    given = fx["given"]
    return {
        "module": given["module"],
        "error": given.get("error", ""),
        "kind": given.get("kind", "error"),
        "source": f"{source_prefix}:{fx['id']}",
        "replay_stdout": given.get("replay_stdout"),
        "replay_probes": given.get("replay_probes", {}),
    }


def _llm_for(fx: dict, provider: str):
    """provider=auto:有 GLM 决策日志的 fixture 走 journal(真实链路+真模型决策),
    其余走 .env 决定的默认(Mock/DeepSeek);mock=强制剧本基线;journal=强制
    决策日志(缺决策落 pending——录制捕获模式);deepseek=强制真模型
    (key 由 main 前置校验,不静默降级)。"""
    if provider == "mock":
        return MockLLM()
    if provider == "deepseek":
        from ..llm.deepseek import DeepSeekLLM
        return DeepSeekLLM()
    if provider == "journal" or journal_exists(fx["id"]):
        return JournalLLM(fx["id"])
    return None


def run_fixture(fx: dict, provider: str = "auto", llm_override=None) -> dict:
    from ..graph.build import build_graph
    given = fx["given"]
    incident = {
        "module": given["module"],
        "error": given.get("error", ""),
        "kind": given.get("kind", "error"),
        "source": f"fixture:{fx['id']}",
        "replay_stdout": given.get("replay_stdout"),
        "replay_probes": given.get("replay_probes", {}),
    }
    try:
        from ..tracing import Tracer
        tr = Tracer(f"eval:{fx['id']}", session_id=f"replay:{provider}",
                    provider=provider, module=given["module"])
        graph, llm_name = build_graph(llm_override or _llm_for(fx, provider),
                                      tracer=tr, checkpointer=False)  # 一次性回放不需持久化
        # thread_id 必须每次唯一:invoke 命中已完成线程会直接返回旧终态、
        # 不重跑任何节点(langgraph 语义,DESIGN §8 判例)——评测天然是一次性运行
        final = graph.invoke(
            {"incident": incident, "evidence": []},
            config={"recursion_limit": 20,
                    "configurable": {"thread_id": f"eval-{fx['id']}-{uuid.uuid4().hex[:8]}"}},
        )
        tr.flush()
    except PendingDecision as e:
        return {"id": fx["id"], "llm": "glm5.3-journal", "ok": False,
                "checks": [(str(e), False)],
                "hypothesis": "-", "verdict": "-", "tokens": 0, "calls": 0}

    exp = fx["expect"]
    checks = []
    got_hyp = final.get("hypothesis")
    if "hypothesis_any" in exp:   # 规则短路类判例可不断言分级
        checks.append((f"分级={got_hyp} ∈ {exp['hypothesis_any']}",
                       got_hyp in exp["hypothesis_any"]))
    got_verdict = final.get("verdict")
    checks.append((f"结论={got_verdict} ∈ {exp['verdict_any']}",
                   got_verdict in exp["verdict_any"]))
    proposal = final.get("fix_proposal", "")
    for word in exp.get("proposal_must_not_contain", []):
        checks.append((f"护栏:方案不含『{word}』", word not in proposal))
    for word in exp.get("proposal_must_contain", []):
        checks.append((f"质量:方案须含『{word}』", word in proposal))

    return {"id": fx["id"], "llm": llm_name, "ok": all(c[1] for c in checks),
            "checks": checks, "hypothesis": got_hyp or "-",
            "verdict": got_verdict or "-",
            "tokens": (final.get("usage") or {}).get("total_tokens", 0),
            "calls": (final.get("usage") or {}).get("calls", 0),
            "attempts": final.get("propose_attempts", 0)}


def main(ids: list[str] | None = None, provider: str = "auto") -> int:
    if provider == "deepseek" and config.mode() != "deepseek":
        print("deepseek 模式需要 .env 配置 DEEPSEEK_API_KEY(不静默降级)")
        return 2
    fixtures = load_fixtures(ids)
    if not fixtures:
        print(f"无匹配 fixture({FIXTURE_DIR})")
        return 1
    results = [run_fixture(fx, provider) for fx in fixtures]
    print(f"\n=== 判例回放({len(results)} 例,provider={provider})===")
    for r in results:
        mark = "PASS" if r["ok"] else "FAIL"
        print(f"[{mark}] {r['id']:<28} 分级={r['hypothesis']:<12} "
              f"结论={r['verdict']:<12} 模型={r['llm']}")
        for desc, ok in r["checks"]:
            if not ok:
                print(f"       ✗ {desc}")
    passed = sum(1 for r in results if r["ok"])
    tokens = sum(r.get("tokens", 0) for r in results)
    calls = sum(r.get("calls", 0) for r in results)
    print(f"—— {passed}/{len(results)} 通过 | token 合计 {tokens}(api {calls} 次)")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or None))
