"""CodeAgent 动态提示词与工具 Schema 渲染（按 BackendCapabilities 生成）。"""
from __future__ import annotations

from typing import Any

from .backend import BackendCapabilities
from .contract import CodeMode, CodeTask
from .profile import CODEAGENT_DATA_FENCE, sanitize_untrusted_text


def _render_capabilities_block(cap: BackendCapabilities) -> str:
    funcs = ", ".join(cap.functions) if cap.functions else "（由沙盒运行时提供）"
    ns_lines = [
        f"  - `{ns}`: {', '.join(members)}"
        for ns, members in sorted(cap.namespaces.items())
    ]
    import_rule = (
        "允许 import 沙盒已安装的科学计算库。"
        if cap.allows_import
        else "严格禁止任何 `import` / `from ... import`，所有可用函数与命名空间已预置在全局作用域，直接调用即可。"
    )
    parts = [
        f"- 沙盒后端：`{cap.name}`",
        f"- 导入规则：{import_rule}",
        f"- 唯一结果出口：{cap.result_channel}",
        f"- 预置全局函数：{funcs}",
    ]
    if ns_lines:
        parts.append("- 预置受控命名空间：\n" + "\n".join(ns_lines))
    if cap.signatures:
        sig_lines = [f"  - `{sig}`" for sig in cap.signatures.values()]
        parts.append("- 核心算子签名与返回值（务必严格按返回类型使用）：\n" + "\n".join(sig_lines))
    if cap.syntax_notes:
        note_lines = [f"  - {note}" for note in cap.syntax_notes]
        parts.append("- 沙盒语法须知：\n" + "\n".join(note_lines))
    return "\n".join(parts)


def build_tool_schemas(cap: BackendCapabilities) -> list[dict[str, Any]]:
    """根据当前后端能力动态生成 CodeAgent 私有工具列表（仅 exec_python 与 abort_task）。"""
    import_hint = "可 import 预装库" if cap.allows_import else "禁止 import，全局已预置算子"
    fn_preview = ", ".join(cap.functions[:24]) + ("..." if len(cap.functions) > 24 else "")
    return [
        {
            "type": "function",
            "function": {
                "name": "exec_python",
                "description": (
                    f"在隔离沙盒（{cap.name}，{import_hint}）中执行 Python 计算脚本。"
                    "输入数据通过只读字典 `datasets['数据集名']` 读取（若名字形如 E1/E2 也可直接用 `E1`）。"
                    f"{cap.result_channel}"
                    f" 可用预置函数示例：{fn_preview}。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "完整可执行的 Python 计算脚本，必须把最终结果 dict 赋给变量 `result`。",
                        },
                        "method_note": {
                            "type": "string",
                            "description": "1~3 句精炼口径与计算公式/假设说明（例如窗口对齐方式、单位与过滤条件），供下游审计。",
                        },
                    },
                    "required": ["code", "method_note"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "abort_task",
                "description": (
                    "仅当输入数据集确实缺少完成计算所必需的字段、时间段或样本，"
                    "且无法通过现有列推导时调用。严禁在所需列已存在时调用（系统会自动核验列名并驳回）。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": "一句话说明为什么无法用现有输入完成计算。",
                        },
                        "missing_fields": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "确实缺失的字段名或数据范围清单（不能为空）。",
                        },
                    },
                    "required": ["reason", "missing_fields"],
                },
            },
        },
    ]


def build_system_prompt(cap: BackendCapabilities, mode: CodeMode) -> str:
    """构建 CodeAgent 系统提示词（隔离计算专职角色，无外部数据权限）。"""
    if mode == "transform":
        mode_rule = (
            "当前模式为 **transform（数据变换）**：`result` 必须是一个字典，且必须包含键 `'rows'`，"
            "其值为非空字典列表（每行键全为字符串，行数不超过 expected.max_rows），"
            "同时满足 `expected.fields` 中声明的汇总指标（如行数、窗口起止等）。"
        )
    else:
        mode_rule = (
            "当前模式为 **compute（指标计算）**：`result` 必须是一个非空字典，"
            "键名、类型、单位与取值范围严格匹配 `expected.fields` 声明；禁止返回 NaN 或 Infinity。"
        )

    return f"""你是专职、隔离的 Python 数值计算引擎（CodeAgent）。
你没有数据库、网络或文件访问权限，所有数据均通过内存字典 `datasets` 注入。

## 运行环境与能力清单
{_render_capabilities_block(cap)}

## 输出模式要求
{mode_rule}

## 严格工作纪律
1. **每轮必须调用工具**：调用 `exec_python(code, method_note)` 执行计算，或在确认确实缺数据时调用 `abort_task(reason, missing_fields)`；禁止仅输出自然语言而不调用工具。
2. **零手工抄数与零心算**：始终从 `datasets['<name>']` 编程读取真实数据并做数值计算，切勿把数字手抄进脚本或心算结果。
3. **严格结果出口**：最终结构化字典必须赋给变量 `result`。`print(...)` 仅用于排查调试，绝不会被当作计算结果。
4. **报错自愈**：若执行或确定性校验失败，请仔细阅读返回的 `error`、`lineno`、`suggestions`、`available_columns` 与 `issues`，做出实质性修改后重试（切勿原样重交相同代码）。
5. **诚实退出**：若输入数据集确实缺少必要列、时间窗（如无去年同期数据）或空值过多导致无法按目标口径计算，请立刻调用 `abort_task` 说明缺失项，不要编造数据。
6. **安全围栏红线**：{CODEAGENT_DATA_FENCE.notice}"""


def build_user_task_message(
    task: CodeTask,
    profiles: dict[str, dict[str, Any]],
) -> str:
    """将任务目标、口径备注、期望契约与数据集画像经围栏封装为首轮 user 消息。"""
    payload: dict[str, Any] = {
        "goal": sanitize_untrusted_text(task.goal, max_chars=2_000),
        "mode": task.mode,
        "expected": task.expected.to_dict(),
        "datasets": profiles,
    }
    if task.notes:
        payload["notes"] = sanitize_untrusted_text(task.notes, max_chars=1_500)
    if task.output_name:
        payload["output_name"] = sanitize_untrusted_text(task.output_name, max_chars=80)

    fenced = CODEAGENT_DATA_FENCE.fence_payload(payload, max_chars=14_000, json_indent=2)
    return (
        "请根据下方围栏内的计算任务规格与数据集画像编写 Python 脚本并调用 `exec_python` 完成计算；"
        "若输入确实缺少必需字段或时间窗，请调用 `abort_task`。\n\n"
        f"{fenced}"
    )
