"""工具层 v1(诊断-only):agent 可用的全部动作 = 本包五个模块。

白名单即物理边界——刻意不存在的能力:
  purge/清库、git 操作、任意文件写、SQL 写语句、POST 请求。
每个工具返回 dict(结构化输出),错误也走返回值而非异常,便于 agent 消费。
"""
from . import http_probe, query_db, read_log, read_runbook, run_one  # noqa: F401

TOOLS = {
    "read_log": read_log,
    "run_one": run_one,
    "query_db": query_db,
    "read_runbook": read_runbook,
    "http_probe": http_probe,
}
