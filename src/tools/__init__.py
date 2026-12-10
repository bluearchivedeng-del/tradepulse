"""确定性只读观测与轻量失败记忆工具层（freshness / query_db / failure_store）。

物理边界：
  - query_db / freshness 仅以只读方式访问生产库，严禁 SQL 写语句；
  - failure_store 仅读写 scratch/recent_failures.json 记录未恢复运行失败，绝不触达生产库。
"""
