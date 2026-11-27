---
name: full-audit
description: >-
  Performs a mathematically verified, zero-truncation full-repository
  line-by-line code audit using deterministic file discovery (including
  non-ASCII and untracked non-ignored files), dual line+byte chunking with
  physical code injection, token-efficient packing of chunks into a small
  number of strong-model reviewer agents run serially with checkpoints,
  cross-file contract synthesis, and an automated coverage proof report.
  Always starts with a zero-cost size/token estimate and user confirmation.
  Use this skill whenever the user asks to review, audit, or scan every file
  and every line of the repository (or a directory subset) without missing
  anything.
---

# Full-Repository Line-by-Line Audit (`full-audit`)

本技能通过**确定性脚本 + 分片物理投喂 + 打包串行审查 + 跨文件复核 + 覆盖率数学验真**机制，消除全仓审计中的机械漏扫，同时把 token 成本控制在可预估、可分批、可中止的范围内。

## 成本模型（先读这一节）

```
总 token ≈ Σ(每个 agent) Σ(每一轮) [agent 固定开销(系统提示词+工具定义) + 任务 prompt + 已累积的工具输出]
```

全量审计通常用于安全测试，**模型档位不降级**（默认 `inherit`）。省 token 靠压缩其余几项：

| 手段 | 作用 | 默认值 |
| --- | --- | --- |
| 打包 (packing) | 多个分片合给一个 agent 审，减少固定开销次数（本仓 135 片 → 约 30 包） | `pack_bytes=56000`, `pack_max_chunks=12` |
| 单轮审查 | 审查 agent 默认禁止调工具，跨文件疑点留给 Phase 3，避免多轮对话反复重发上下文 | `reviewer_read_budget=0` |
| 轻量审查者 | 用短系统提示词的自定义 agent 类型，而不是继承完整主 agent 配置的 `self` | `reviewer_type` 见 Step 2 |
| 串行执行 | 默认一次只跑一个包，耗时长但平稳，出错影响面小 | `concurrency=1` |
| 零浪费容错 | 单包失败隔离（不整批重跑）；遇额度/限流/上下文超限或连续失败立即中止 | `max_consecutive_failures=2` |
| 分批预算 | 单次调用最多跑 N 个包，用同一 `checkpoint_dir` 续扫 | `max_packs=0`（不限） |

> [!IMPORTANT]
> 未经 Step 1 预估与用户确认，**禁止**直接调用 `run_workflow` 启动审查 agent。

## 核心保障与安全边界

1. **零静默遗漏发现**：[plan_chunks.py](./scripts/plan_chunks.py) 以 NUL 分隔执行 `git ls-files --cached --others --exclude-standard -z`（`tracked_only=True` 仅扫已追踪文件），正确处理非 ASCII 路径；被跳过的文件（敏感、空、二进制、范围外、`exclude` 命中、越界软链）全部记录原因，保证 `已纳入 + 已跳过 == 发现总数`。
2. **双上限切片 + 物理投喂**：按**行数（≤ 450）**与 **UTF-8 字节（≤ 28KB）**切分并保留 20 行重叠窗；单行超长自动按字符分段。带精确行号（`L00001 | ...`）的源码由脚本直接注入 prompt，每包使用随机 nonce 标签隔离以防 Prompt Injection。打包只改变“谁来审”，不改变分片本身；`verify` 仍逐分片、逐行对账。
3. **断点续扫**：每个包完成即按分片写入 `checkpoint_dir/results.jsonl`；重跑同一 `checkpoint_dir` 自动跳过已完成且 `sha256` 一致的分片，漏报的分片下次自动重审。Phase 3 只在全部分片审完后执行一次（按计划指纹去重，不会每次续扫都重跑）。
4. **严格只读与敏感隔离**：打开文件前即拦截 `.env`、`.env.*`（保留 `.example`/`.sample`/`.template`）、`*.key`、`*.pem`、`*.db`、`*.sqlite*` 等；审计阶段禁止改代码、禁止原样回显疑似密钥。

---

## 标准执行流程

### Step 0：确定性基线（建议）

先运行项目既有检查（如 `make unit` / `make eval-mock` / linter），让本技能聚焦于**业务逻辑、安全边界、边界条件与跨模块契约**。

### Step 1：零成本预估 + 用户确认（必须）

1. 确定 `checkpoint_dir`，放在**当前对话 scratch 目录**下（绝不写入仓库），例如 `<artifact-dir>/scratch/full-audit-<YYYYMMDD-HHMM>`。
2. 只运行确定性规划（不启动任何 agent）：

   ```bash
   python3 .agents/skills/full-audit/scripts/plan_chunks.py plan --out-dir <checkpoint_dir> [--prefixes src/ patient/] [--exclude 'src/evals/fixtures/*']
   ```

3. 向用户报告：纳入文件/行数、分片数、**包数（= 审查 agent 数）**、`estimate.est_input_tokens_packed`（单轮输入估算，不含思考/输出 token，实际会更高），以及跳过原因汇总。
4. 用 `ask_question` 让用户选择：全量串行跑完 / 先跑前 N 个包（`max_packs`）试水 / 缩小范围（`prefixes`、`exclude`，或按主题专审）。

主题专审焦点参考（一次只审一个主题，避免注意力稀释）：
- **安全专审**：`"密钥隔离、注入攻击（SQL/命令/XML/XSS/Prompt Injection）、权限与沙箱绕过、路径遍历与不安全反序列化"`
- **逻辑正确性专审**：`"业务逻辑错误、边界条件、并发/竞态、异常吞没、资源泄漏与数据一致性"`
- **配置与契约一致性专审**：`"跨模块接口契约、配置项与代码引用一致性、CI/Docker/脚本边界与错误处理"`

### Step 2：定义轻量审查者（推荐）

调用 `run_workflow` 前，先用 `define_subagent` 定义一个短系统提示词的只读审查类型，避免每个审查 agent 都背上完整的主 agent 系统提示词：

```json
{
  "Name": "full-audit-reviewer",
  "Description": "Read-only single-turn code auditor for full-audit packs; reviews injected code and returns findings via finish.",
  "SystemPrompt": "你是严谨的只读代码安全与正确性审计专家。只审计任务 prompt 中注入的代码，严格遵守其中的工具预算（默认除 finish 外不调用任何工具）。禁止修改文件，禁止读取 .env/*.db/*.key/*.pem 等敏感文件，禁止原样回显密钥。只报告有确凿代码证据的问题，最后调用一次 finish 返回符合 schema 的结果。",
  "EnableWriteTools": false,
  "EnableMCPTools": false,
  "EnableSubagentTools": false
}
```

然后传入 `"reviewer_type": "full-audit-reviewer"`。如果当前环境不支持自定义类型，就退回内置的 `"research"`（只读），最后才用 `"self"`（开销最大）。跨文件阶段需要用 `read_file` 核实，同样可传 `"cross_file_type": "full-audit-reviewer"`。

### Step 3：调用 `run_workflow`

```json
{
  "ScriptPath": "<repo-abs-path>/.agents/skills/full-audit/scripts/audit_workflow.py",
  "Description": "Full-repository line-by-line audit (packed, serial, checkpointed)",
  "Args": {
    "checkpoint_dir": "<conversation-scratch-dir>/full-audit-run1",
    "prefixes": [],
    "exclude": [],
    "focus": "代码正确性、安全边界、异常处理、资源泄漏、边界条件与配置一致性",
    "model": "inherit",
    "cross_file_model": "inherit",
    "reviewer_type": "full-audit-reviewer",
    "cross_file_type": "full-audit-reviewer",
    "concurrency": 1,
    "max_packs": 0,
    "pack_bytes": 56000,
    "pack_max_chunks": 12,
    "reviewer_read_budget": 0,
    "cross_file_read_budget": 30,
    "run_cross_file": true,
    "tracked_only": false
  }
}
```

参数说明：
- `model` / `cross_file_model`：默认 `inherit`，安全审计**不要降级**。
- `concurrency`：同时运行的包数，不影响总 token，只影响耗时和失败波及面。默认 1。
- `max_packs`：本次最多跑几个包，`0` 表示不限。适合分多次、分时段跑完。
- `pack_bytes` / `pack_max_chunks`：单包代码量上限。调大则 agent 更少、总开销更低，但单包注意力更分散；不建议超过约 80000。
- `reviewer_read_budget`：审查 agent 允许调用 `read_file` 的次数，默认 `0`（单轮）。每多一次调用都要重发整段上下文，非必要不要开。
- `dry_run: true`：只做规划和 `verify`，不启动 agent，可用来验证参数与续扫进度。
- `force_cross_file: true`：即使已有最新的跨文件结果也强制重跑。
- 中止或分批结束后，传入**相同的 `checkpoint_dir`** 再次调用即可续扫，已完成的分片不会重复计费。

### Step 4：读取产物并交付报告

工作流 stdout 只输出精简状态（`run_status`：`complete` / `partial` / `aborted` / `dry_run`）和 `verify` 摘要。若为 `aborted`，先向用户报告 `abort_reason`（如额度耗尽），**不得**自动重试。完成后读取 `checkpoint_dir/audit_report.md`（必要时结合 `audit_report.json`），交付：

1. **数学验真覆盖率对账表**（取自 `plan_chunks.py verify`）：标明 `verified_100_percent`；若为 `false`，必须**置顶标红**列出缺失/失败/哈希失配分片，绝不可宣称已完成全量审核。展示文件、行、字节、分片的已审/计划数，以及按原因分类的跳过汇总。
2. **按严重级别排序的去重问题清单**（`CRITICAL` → `LOW`）：每条附文件与行号、代码证据、根因与最小修复建议。
3. **跨文件与架构契约发现**（Phase 3）。
4. **残余风险声明**：静态审计无法替代动态测试（上游接口实际返回、生产环境变量、数据库并发锁等），并给出对应验证命令。

---

## 无 `run_workflow` 工具时的降级路径

1. `python3 .agents/skills/full-audit/scripts/plan_chunks.py plan --out-dir /tmp/full-audit` 生成 `manifest.json`、`chunks.jsonl`、`packs.json`。
2. 按 `packs.json` 逐包审核（每包内的分片取自 `chunks.jsonl`），每个分片结果按 `{"chunk_id","file","sha256","result":{...}}` 追加写入 `/tmp/full-audit/results.jsonl`。
3. 结束前运行 `python3 .agents/skills/full-audit/scripts/plan_chunks.py verify --out-dir /tmp/full-audit --strict` 校验 100% 覆盖并生成报告。
