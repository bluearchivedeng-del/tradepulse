"""Langfuse 追踪层:agent 工作进度的可视化(自托管,compose profile=tracing)。

降级策略(三层):
  1. 未配 LANGFUSE_* key → 全程 no-op,零依赖零开销(评测/CI 形态);
  2. 配了 key 但服务不可达 → 告警一次后本次进程内静默 no-op
     (观测是旁路,失败不拖垮诊断本体);
  3. 单点埋点异常 → 吞掉,不影响业务返回值。

埋点面:每事件一条 trace(runner/cli/worker 创建),节点=span,
LLM 决策=generation(带 token 差值),批=同 session_id 归组——
Langfuse UI 的 session 视图即"这一批断源的完整工作进度"。
"""
import functools
import json
import os


@functools.lru_cache(maxsize=1)
def _client():
    """进程级懒加载单例(线程安全,消除多态全局变量)。"""
    pk = os.environ.get("LANGFUSE_PUBLIC_KEY", "").strip()
    sk = os.environ.get("LANGFUSE_SECRET_KEY", "").strip()
    host = os.environ.get("LANGFUSE_HOST", "").strip()
    if pk and sk and host:
        try:
            from langfuse import Langfuse
            return Langfuse(public_key=pk, secret_key=sk, host=host, timeout=5)
        except Exception as e:  # noqa: BLE001
            print(f"[trace] langfuse 客户端初始化失败({e}),降级 no-op")
            return None
    print("[trace] langfuse 未配置(LANGFUSE_* key),追踪 no-op")
    return None


class _NoSpan:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def update(self, *a, **k):
        pass


class Tracer:
    """一次运行(事件诊断/评测例/批)一条顶层 trace。"""

    def __init__(self, name: str, session_id: str | None = None, **metadata):
        self.lf = _client()
        self.trace = None
        if self.lf:
            try:
                kw = {"name": name, "session_id": session_id} if session_id else {"name": name}
                if metadata:
                    kw["metadata"] = metadata
                self.trace = self.lf.trace(**kw)
            except Exception:  # noqa: BLE001
                self.trace = None

    def span(self, name: str, input=None):
        if not self.trace:
            return _NoSpan()
        try:
            return self.trace.span(name=name, input=input)
        except Exception:  # noqa: BLE001
            return _NoSpan()

    def generation(self, name: str, model: str | None = None,
                   usage: dict | None = None, input=None, output=None):
        if not self.trace:
            return
        try:
            kw = {"name": name, "input": input, "output": output}
            if model:
                kw["model"] = model
            if usage:
                # v2 SDK 的 usage 字段名(camelCase;服务端同为 v2)
                kw["usage"] = {"promptTokens": usage.get("prompt_tokens", 0),
                               "completionTokens": usage.get("completion_tokens", 0),
                               "totalTokens": usage.get("total_tokens", 0)}
            self.trace.generation(**kw)
        except Exception:  # noqa: BLE001
            pass

    def flush(self):
        if self.lf:
            try:
                self.lf.flush(timeout=3)
            except Exception:  # noqa: BLE001
                pass


class TracedLLM:
    """LLM 代理:decide() 自动记 generation(输入/输出/token 差值,含异常重试消耗)。"""

    def __init__(self, inner, tracer: Tracer):
        self._inner, self._tr = inner, tracer

    @property
    def name(self):
        return self._inner.name

    @property
    def usage(self):
        return self._inner.usage

    def decide(self, node: str, payload: dict) -> dict:
        before = dict(self._inner.usage)
        out = None
        err_msg = None
        try:
            out = self._inner.decide(node, payload)
            return out
        except Exception as e:
            err_msg = f"{type(e).__name__}: {e}"
            raise
        finally:
            after = self._inner.usage
            delta = {k: after.get(k, 0) - before.get(k, 0) for k in
                     ("prompt_tokens", "completion_tokens", "total_tokens", "calls")}
            try:
                self._tr.generation(
                    name=f"{self._inner.name} · {node}",
                    model=self._inner.name,
                    usage=delta,
                    input=_trunc(payload),
                    output=_trunc(out if out is not None else {"error": err_msg}),
                )
            except Exception:  # noqa: BLE001
                pass


def _trunc(x, n=2400) -> str:
    try:
        return json.dumps(x, ensure_ascii=False, default=str)[:n]
    except Exception:  # noqa: BLE001
        return str(x)[:n]


def digest_state(state: dict) -> str:
    """节点的输入/输出摘要:状态大字段截断,只留进度可读的关键面。"""
    keys = ("incident", "hypothesis", "verdict", "steps", "fix_proposal", "usage")
    d = {k: state[k] for k in keys if k in state and k != "evidence"}
    if "evidence" in state:
        d["evidence_tail"] = state["evidence"][-2:]
    return _trunc(d)
