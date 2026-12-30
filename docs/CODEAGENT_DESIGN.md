# CodeAgent 独立模块设计规范

> 关联文档：[系统架构](ARCHITECTURE.md) ｜ [研究图生命周期](RESEARCH_GRAPH_LIFECYCLE.md) ｜ [AGENTS.md](../AGENTS.md)

## 1. 模块定位与架构

`src/codeagent/` 为独立私有 5 节点 `StateGraph(checkpointer=False)`，承载全部"现写代码并执行"计算任务；单向依赖（调用方 → `codeagent`），不 import `research.graph`，无查库/联网/文件工具，试错历史仅落私有 trace、不污染调用方 `State`。

```mermaid
flowchart LR
    CALL["调用方 (组装 CodeTask)"] --> API["run_code_task(task, deps) -> CodeResult"]
    subgraph CA["src/codeagent/ (私有 State · checkpointer=False)"]
        P["prepare\n0-Token 画像 + deadline"] --> GEN["generate (LLM)\nexec_python / abort_task"]
        P -->|"含 seed_code"| EX["execute\nSandboxBackend"]
        GEN -->|"exec_python"| EX
        GEN -->|"abort_task 通过反作弊 / 预算耗尽"| FIN["finalize"]
        EX -->|"成功"| VAL["validate\n确定性契约校验"]
        EX -->|"报错未触顶"| GEN
        EX -->|"触顶"| FIN
        VAL -->|"通过 / 触顶"| FIN
        VAL -->|"未通过未触顶"| GEN
    end
    EX --> SB["DockerSandboxBackend → code-sandbox (断网容器)"]
    FIN --> OUT["调用方 (处理 CodeResult)"]
```

## 2. 对外契约（`src/codeagent/contract.py`）

- **入口**：`run_code_task(task: CodeTask, deps: CodeAgentDeps) -> CodeResult`
- **`CodeTask`**：`goal`、`mode`（`"compute" | "transform"`，预留 `"verify"`）、`inputs: dict[str, DatasetRef]`、`expected: OutputSpec`（字段 `name/type/unit/required/min/max`）、`notes`、`seed_code`、`output_name`、`budget`、`task_id`。
- **`CodeAgentDeps`**：`llm_fn`（`make_default_llm_fn` 封装 `call_openai_tools` 并映射 `timeout_s`）、`backend`（默认 `DockerSandboxBackend`，fail-closed 不降级）、`on_event`、`trace_dir`。
- **`CodeResult`**：`status`（`ok | missing_data | validation_failed | execution_failed | budget_exceeded | llm_error | invalid_input`）、`result`（仅 `ok`）、`output_rows`（仅 `ok` 且 `transform`）、`final_code`（仅最终通过版）、`method_note`、`missing_fields`、`failure_reason`、`attempts`、`elapsed_s`、`usage`、`trace_path`。**绝不含失败中间脚本、堆栈与思考链**。

## 3. 核心技术机制

- **后端抽象（`backend.py` / `docker_backend.py` / `sandbox_server.py`）**：图节点仅依赖 `SandboxBackend` 协议与强类型 `ExecOutcome`；唯一生产后端为断网容器 `code-sandbox`（预装 `numpy`/`pandas`/`scipy`/`sklearn`/`statsmodels` 与贸易统计算子），能力清单动态渲染进 Prompt 且受单测强校验防漂移。
- **严格结果通道（`strict_result=True`）**：脚本必须给 `result` 变量赋值，`print` 仅进调试 `stdout` 永不参与校验；未赋值或赋 `None` 直接报错；自动转换 `numpy`/`pandas`/`Decimal`/`date` 并拒绝 `NaN`/`Inf`；报错附 `<calc>` 精确行号与近似名建议。
- **确定性校验（`validate.py`）**：只读 `ExecOutcome.result`，校验 dict 结构、`required` 字段、类型、有限数值、`min`/`max` 范围；`transform` 校验 `result["rows"]` 非空字典列表且行数封顶 `MAX_TRANSFORM_ROWS=200`。
- **`abort_task` 0-Token 反作弊（`abort_guard.py`）**：`missing_fields` 不得为空，且经大小写/下划线归一化后不得命中任一输入数据集已有列名，否则驳回并回灌具体所在数据集名。
- **预算、墙钟联动与错误指纹（`fingerprint.py`）**：
  - 默认预算：最大尝试 `5` 次、同指纹连续熔断 `3` 次、单次沙盒超时 `25s`（上限 `45s`）、单次 LLM 超时 `60s`（`max_tokens=4096`、`reasoning_effort="low"`）、Token 封顶 `20,000`、总墙钟 `150s`。
  - 全链路 `deadline = monotonic() + wall_s`：每次调用取 `min(单步上限, deadline - now)`，LLM 剩余 `<10s` 或沙盒剩余 `<1s` 直接 `budget_exceeded`。
  - 错误指纹 `(stage, error_type, normalized_key)`：去行号/数字/地址，保留标识符与键名（`KeyError('revenue') != KeyError('cost')`）；同代码哈希重复提交不执行并记 `repeat_code`。
  - 私有 `messages` 仅留最近 2 次失败全文（更早压为单行摘要），循环内自适应透传 `reasoning_content`，出图销毁。
- **状态隔离与通用接入（`tool.py`、`src/research/code_tasks.py`）**：
  - 编译强制 `checkpointer=False`、`recursion_limit=40`、无模块级可变全局。
  - 包内提供 `calc_tool_schema(capabilities)` 与 `handle_calc_tool_call(args, resolver, deps)`，支持挂工具（研究图 `run_calc_task`）、确定性直调或路由薄节点三种接法。
  - 研究图适配层（`code_tasks.py`）：成功生成 1 条 `E#`（`transform` 写入 `evidence_datasets`）；失败不生成 `E#`，按 `sha(mode, sorted(inputs), expected)` 记入现有 `tool_fingerprints` 实施防死磕拦截与跨节点冷却（`ResearchState` 增量为 0，`max_calc_tasks=4`）。

## 4. 安全边界与可观测

- **容器与进程隔离**：`code-sandbox` 仅接 `internal: true` 断网 `sandbox-net`、零卷挂载、`read_only: true`、`cap_drop: ALL`、`pids_limit=64`、`mem_limit=768m`、`cpus=2.0`；fail-closed Bearer 鉴权；短命 `python3 -I` worker 物理剥离全环境变量并设 `RLIMIT_CPU/FSIZE(8MB)`；结果 JSON 封顶 `64,000` 字符。
- **输入围栏与出口脱敏**：`goal`/`notes` 及数据集样例经 `EXTERNAL_TEXT_FENCE` 消毒；所有返回值与 `scratch/llm-traces/codeagent-*.md` 经 `config.redact_secrets()` 与 `profile.sanitize_untrusted_value()` 处理。
- **可观测**：5 节点均发 `on_event` 并自动挂载为 Langfuse SDK v5 嵌套 Span（`codeagent.run_code_task`）。

## 5. 目录速查

```text
src/codeagent/
  __init__.py / contract.py / tool.py            # 公共入口、数据契约与通用挂载助手
  backend.py / docker_backend.py / sandbox_server.py  # 后端协议、HTTP RPC 客户端与断网容器服务端
  graph.py / prompts.py / llm.py                 # 私有 5 节点 StateGraph、能力渲染与 LLM 适配
  profile.py / validate.py / fingerprint.py / abort_guard.py / errors.py / trace.py
src/research/code_tasks.py                       # 研究图 run_calc_task 适配层
tests/test_codeagent.py                          # 0-Token 路由/指纹/通道/墙钟/隔离回归单测
```
