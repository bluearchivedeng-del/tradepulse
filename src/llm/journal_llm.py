"""JournalLLM:决策日志回放——"key 前开发模式"(2026-11-08 用户裁决)。

用户不想在开发期引入 API 成本,指定由会话内模型(GLM-5.3)直接充当
分级器/提案人。实现为录制-回放环:

  1. journal 缺决策 → decide() 把完整 payload 落到
     scratch/journal-pending/<case>-<node>.json 并抛 PendingDecision;
  2. 模型(本会话的 GLM-5.3)读 pending,按同样 JSON 契约手写决策到
     src/evals/journals/<case>.json(提交进 git,是回归金标准);
  3. 重跑 → journal 供数,走真实链路:payload 构造→validate_decision
     →红线 veto→图流转。与 DeepSeek 模式的差异只剩 HTTP 传输层。

key 到位后:journal 不删——同一 fixture 上 DeepSeek 的表现与 GLM 决策
金标准对照,差距即回归信号(见 docs/DESIGN.md §3)。
"""
import json
from pathlib import Path
from typing import Callable

from .. import config
from .provider import new_usage
from .validate import validate_decision

JOURNAL_DIR = Path(__file__).resolve().parent.parent / "evals" / "journals"


class PendingDecision(RuntimeError):
    """journal 缺该决策点——payload 已落盘,等模型填决策。"""


def journal_path(case_id: str, base_dir: Path | None = None) -> Path:
    return (base_dir or JOURNAL_DIR) / f"{case_id}.json"


def journal_exists(case_id: str, base_dir: Path | None = None) -> bool:
    return journal_path(case_id, base_dir).exists()


class JournalLLM:
    name = "glm5.3-journal"

    def __init__(
        self,
        case_id: str,
        *,
        journal_dir: Path | None = None,
        pending_subdir: str = "journal-pending",
        validator: Callable[[str, dict], str] = validate_decision,
        case_prefix: str = "",
    ):
        self.case_id = case_id
        self._journal_dir = journal_dir
        self._pending_subdir = pending_subdir
        self._validator = validator
        self._case_prefix = case_prefix
        self.usage = new_usage()   # 回放不耗 token,只计决策数
        self._queues: dict[str, list] = {}   # 列表型条目 = 决策队列(打回循环逐稿弹出)
        self._cached_journal: dict | None = None

    def _load_journal(self) -> tuple[Path, dict]:
        p = journal_path(self.case_id, self._journal_dir)
        if self._cached_journal is None:
            self._cached_journal = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return p, self._cached_journal

    def decide(self, node: str, payload: dict) -> dict:
        self.usage["calls"] += 1
        p, journal = self._load_journal()
        tag = f"{self._case_prefix}{self.case_id}"
        if node not in journal:
            self._dump_pending(node, payload)
            raise PendingDecision(
                f"[{tag}] journal 缺决策点 {node}:payload 已写入 "
                f"{config.SCRATCH}/{self._pending_subdir}/{self.case_id}-{node}.json;"
                f"把决策填入 {p} 的 \"{node}\" 键后重跑"
            )
        entry = journal[node]
        if isinstance(entry, list):   # 多稿队列:同节点被再次调用(打回重写)时逐稿弹出
            if node not in self._queues:
                self._queues[node] = list(entry)
            q = self._queues[node]
            if not q:
                raise ValueError(f"[{tag}] journal 决策队列已空({node})")
            entry = q.pop(0)
        out = entry
        err = self._validator(node, out)
        if err:
            raise ValueError(f"[{tag}] journal 决策不合法({node}):{err}")
        return out

    def _dump_pending(self, node: str, payload: dict) -> None:
        d = config.SCRATCH / self._pending_subdir
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{self.case_id}-{node}.json"
        f.write_text(
            json.dumps({"case": self.case_id, "node": node, "payload": payload},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
