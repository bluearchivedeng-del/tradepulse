"""Code Agent:改码执行人(v1 = 沙箱工作区改码 + 快照库验证 + patch 待人审)。

安全模型(用户裁决 2026-11-08:必须全程 Docker 内运行):
  1. 沙箱强制:非容器环境(TPD_SANDBOX≠1)直接拒绝启动;
  2. 工作区覆盖层:代码版的快照库——trade-pulse 只读挂载,改码发生在
     scratch 工作区副本(skills/ + tp 装载器 + config.json 整体拷贝,
     tp 装载器按自身路径解析,工作区内自洽);
  3. 受限编辑词汇:LLM 只能产出"精确查找-替换"对(find 必须在文件中恰好
     出现一次),确定性应用——不给任意代码执行/任意写;
  4. 目标白名单:仅现役采集器 collector.py 与 config.json;
  5. 验证在快照库:改过的采集器对数据快照跑通(无回归验证),主线数据零接触;
  6. 产物是 patch 文件:人审后由人类应用于主线,agent 不碰主线。
"""
from .runner import run_code_agent  # noqa: F401
