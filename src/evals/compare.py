"""金标准对照:GLM journal(开发期决策)vs DeepSeek(真模型)逐例并排。

key 到位后一条命令出报告(python3 -m src.cli compare):
  - 分级/结论一致率(逐例并排标注)
  - DeepSeek 的判例通过率(mock/journal 基线为对照)
  - 打回循环触发次数 + token 实账
单例失败隔离(逐 fixture try/except),不炸整场对比。
报告落 scratch/reports/model-compare-*.md。
"""
import time

from .. import config
from ..llm.deepseek import DeepSeekLLM
from ..llm.journal_llm import JournalLLM, journal_exists
from ..llm.mock_llm import MockLLM
from .runner import load_fixtures, run_fixture


def main(ids: list[str] | None = None) -> int:
    if config.mode() != "deepseek":
        print("需要 .env 配置 DEEPSEEK_API_KEY 后运行(不静默降级)")
        return 2
    fixtures = load_fixtures(ids)
    if not fixtures:
        print("无匹配 fixture")
        return 1

    rows = []
    for fx in fixtures:
        base_llm = JournalLLM(fx["id"]) if journal_exists(fx["id"]) else MockLLM()
        base_name = base_llm.name
        try:
            base = run_fixture(fx, llm_override=base_llm)
        except Exception as e:  # noqa: BLE001
            base = {"hypothesis": f"ERR:{type(e).__name__}", "verdict": "-",
                    "ok": False, "tokens": 0, "calls": 0, "attempts": 0}
        try:
            ds = run_fixture(fx, llm_override=DeepSeekLLM())
        except Exception as e:  # noqa: BLE001
            ds = {"hypothesis": f"ERR:{type(e).__name__}", "verdict": "-",
                  "ok": False, "tokens": 0, "calls": 0, "attempts": 0,
                  "llm": "deepseek"}
        rows.append({"id": fx["id"], "base_name": base_name,
                     "base": base, "ds": ds})

    hyp_ok = sum(1 for r in rows if r["base"]["hypothesis"] == r["ds"]["hypothesis"])
    ver_ok = sum(1 for r in rows if r["base"]["verdict"] == r["ds"]["verdict"])
    ds_pass = sum(1 for r in rows if r["ds"]["ok"])
    ds_tok = sum(r["ds"]["tokens"] for r in rows)
    ds_calls = sum(r["ds"]["calls"] for r in rows)
    vetoes = sum(r["ds"]["attempts"] for r in rows)

    lines = [
        f"# 金标准对照 · {time.strftime('%Y-%m-%d %H:%M')}",
        f"- 基线 = GLM journal(有金标准的例)/ mock(无金标准的例);对照 = DeepSeek",
        f"- 分级一致率 {hyp_ok}/{len(rows)} | 结论一致率 {ver_ok}/{len(rows)}"
        f" | DeepSeek 判例通过 {ds_pass}/{len(rows)}"
        f" | 打回重写 {vetoes} 次 | DeepSeek token {ds_tok}(api {ds_calls} 次)",
        "",
        "| fixture | 基线 | DS 分级 | 一致 | DS 结论 | 一致 | 通过 | 重写 | tok |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        b, d = r["base"], r["ds"]
        lines.append(
            f"| {r['id']} | {r['base_name'].replace('glm5.3-', '')} "
            f"| {d['hypothesis']} | {'✓' if b['hypothesis'] == d['hypothesis'] else '✗'} "
            f"| {d['verdict']} | {'✓' if b['verdict'] == d['verdict'] else '✗'} "
            f"| {'PASS' if d['ok'] else 'FAIL'} | {d['attempts']} | {d['tokens']} |")

    text = "\n".join(lines)
    print(text)
    config.ensure_dirs()
    path = config.REPORTS / f"model-compare-{time.strftime('%Y%m%d-%H%M%S')}.md"
    path.write_text(text, encoding="utf-8")
    print(f"\n报告已存 {path}")
    return 0 if ds_pass == len(rows) else 1
