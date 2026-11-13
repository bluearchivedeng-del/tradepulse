"""工具层 v1(诊断-only):agent 可用的全部动作 = 六个诊断工具模块。

白名单即物理边界——刻意不存在的能力:
  purge/清库、git 操作、任意文件写、SQL 写语句、POST 请求。
incident_store 例外说明:仅对 agent 自有的 scratch/incidents.db 做
固定 schema 的 INSERT(诊断历史),不可触达 trade-pulse 任何库表。
每个工具返回 dict(结构化输出),错误也走返回值而非异常,便于 agent 消费。
(proxy_relay.py 是容器基础设施而非诊断动作,不进 TOOLS 白名单。)
"""
from . import http_probe, incident_store, query_db, read_log, read_runbook, run_one  # noqa: F401

TOOLS = {
    "read_log": read_log,
    "run_one": run_one,
    "query_db": query_db,
    "read_runbook": read_runbook,
    "http_probe": http_probe,
    "incident_store": incident_store,
}
