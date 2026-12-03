"""LangGraph 多业务图容器。

按业务域分包存放独立状态机，共享 src/llm/ 底座与 src/tools/ 只读工具：
  - diagnosis: 断源自动诊断图（单事件状态机 + Supervisor 并行编排）
  - 后续扩展（如 analyst AI 分析报告图）直接平级新增子包即可。
"""
