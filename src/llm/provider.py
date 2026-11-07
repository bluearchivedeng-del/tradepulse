"""模型工厂:按 .env 有无 key 选择实现,二者完全可互换。

接口刻意窄到只有一个方法 decide(node, payload) -> dict:
  - node     决策点名("classify" / "propose"),决定用哪段系统提示
  - payload  该决策点的全部上下文(错误/复现尾/判例行/证据…)
  - 返回     该决策点的结构化结果(dict)

图(langgraph)负责编排,模型 I/O 在此收口——不引 langchain 的模型层,
换模型 = 换 base_url + model 两个环境变量,图代码零改动。
"""
from .. import config


def make_llm():
    if config.mode() == "deepseek":
        from .deepseek import DeepSeekLLM
        return DeepSeekLLM()
    from .mock_llm import MockLLM
    return MockLLM()
