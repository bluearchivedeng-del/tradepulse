---
name: full-audit
description: >-
  Performs a mathematically verified, zero-truncation full-repository
  line-by-line code audit using deterministic file discovery (including
  non-ASCII and untracked non-ignored files), dual line+byte chunking with
  physical code injection into isolated reviewer agents, checkpointed resumable
  parallel execution, cross-file contract synthesis, and an automated coverage
  proof report. Use this skill whenever the user asks to review, audit, or scan
  every file and every line of the repository (or a directory subset) without
  missing anything.
---

# Full-Repository Line-by-Line Audit (`full-audit`)

本技能通过**确定性脚本 + 分片物理投喂 + 跨文件复核 + 覆盖率数学验真**四层机制，最大限度消除全仓审计中的机械漏扫与跨模块盲区。

## 核心保障与安全边界

1. **零静默遗漏发现（含中文路径与未 `git add` 新文件）**：
   - 使用 [plan_chunks.py](./scripts/plan_chunks.py) 以 NUL 分隔执行 `git ls-files --cached --others --exclude-standard -z`（如需仅扫已追踪文件可传 `tracked_only=True`），正确处理非 ASCII 路径；所有被跳过的文件（敏感文件、空文件、二进制文件、范围外文件、越界软链）全部显式记录原因，保证 `已纳入 + 已跳过 == 发现总数`。
2. **双上限切片 + 物理投喂（杜绝 46KB 字节截断与模型偷懒漏读）**：
   - 同时按**行数（≤ 450 行）**和 **UTF-8 字节数（≤ 28KB）**切分并保留 20 行重叠窗；对单行超 28KB 的极端文件自动按字符分段（零字节丢失）。
   - 由脚本将带精确行号（`L00001 | ...`）的源码直接注入独立审查 Agent 的 Prompt，并用每片随机 nonce 标签隔离防止 Prompt Injection——不再依赖模型自报 `read_complete`。
3. **断点续扫与单批容错**：
   - 每完成一个并发波次立即落盘至 `checkpoint_dir/results.jsonl`；若某批并发失败，自动降级为该批逐片重试并记录失败项；重新运行同一 `checkpoint_dir` 自动跳过已完成且 `sha256` 一致的分片。
4. **严格只读与敏感隔离**：
   - 在打开文件前即拦截 `.env`、`.env.*`（保留 `.example`/`.sample`/`.template`）、`*.key`、`*.pem`、`*.db`、`*.sqlite*` 等敏感/二进制文件；审计阶段禁止修改代码、禁止原样回显疑似密钥。

---

## 标准执行流程

### Phase 0：确定性基线优先（强烈建议）

AI 审计不应替代确定性工具。若用户执行的是全面体检且环境允许，先运行项目既有检查/测试（如 `make unit` / `make eval-mock` 或静态 linter），把规则内问题 100% 确定性筛出，让本技能聚焦于**业务逻辑、安全边界、边界条件与跨模块契约**。

### Phase 1：确定范围与单主题聚焦（Focused Pass）

为了避免单次审查塞入过多维度导致注意力稀释，**推荐按主题专审**：
- **安全专审**：`focus="密钥隔离、注入攻击（SQL/命令/XML/XSS/Prompt Injection）、权限与沙箱绕过、路径遍历与不安全反序列化"`
- **逻辑正确性专审**：`focus="业务逻辑错误、边界条件、并发/竞态、异常吞没、资源泄漏与数据一致性"`
- **配置与契约一致性专审**：`focus="跨模块接口契约、配置项与代码引用一致性、CI/Docker/脚本边界与错误处理"`
- 若用户要求一次性全维度扫描，再使用默认综合焦点。

确定一个位于**当前对话 scratch 目录**的持久化 `checkpoint_dir`（绝不写入仓库工作目录，避免污染 Git），例如：`<artifact-dir>/scratch/full-audit-<YYYYMMDD-HHMM>`。

### Phase 2–4：调用 `run_workflow` 执行全量审计

调用 `run_workflow`，直接指向 [audit_workflow.py](./scripts/audit_workflow.py) 的绝对路径：

```json
{
  "ScriptPath": "<repo-abs-path>/.agents/skills/full-audit/scripts/audit_workflow.py",
  "Description": "Full-repository line-by-line audit with coverage verification",
  "Args": {
    "prefixes": [],
    "focus": "代码正确性、安全边界、异常处理、资源泄漏、边界条件与配置一致性",
    "model": "inherit",
    "cross_file_model": "inherit",
    "batch_size": 6,
    "checkpoint_dir": "<conversation-scratch-dir>/full-audit-run1",
    "run_cross_file": true,
    "tracked_only": false
  }
}
```

参数说明：
- `prefixes`：留空 `[]` 扫全仓；指定目录如 `["src/", "patient/"]` 仅扫子集。
- `model`：深度审计保持 `"inherit"`（或 `"pro"`）；仅在用户明确要求低成本初筛时设 `"flash"`。
- `checkpoint_dir`：用于落盘 `manifest.json`、`chunks.jsonl`、`results.jsonl`、`cross_file_results.json`、`audit_report.json`、`audit_report.md`；如中途失败，传入**相同的 `checkpoint_dir`** 即可零重复成本断点续扫。

### 读取最终产物与交付报告

工作流完成后，stdout 仅输出精简摘要以防截断。你必须读取 `checkpoint_dir/audit_report.md`（必要时分段读完或结合 `audit_report.json`），并向用户交付包含以下内容的最终报告：

1. **数学验真覆盖率对账表**（直接取自 `plan_chunks.py verify`）：
   - 明确标明 `verified_100_percent` 状态；若为 `false`，必须**置顶标红**列出全部缺失/失败/哈希失配分片，绝不可宣称已完成全量审核。
   - 展示 `已审文件/计划文件`、`已审行数/计划行数`、`已审字节/计划字节`、`已审分片/计划分片` 以及按原因分类的跳过文件汇总。
2. **按严重级别排序的去重问题清单**（`CRITICAL` → `HIGH` → `MEDIUM` → `LOW`）：每条附精确文件与行号、代码证据、根因分析与最小修复建议。
3. **跨文件与架构契约发现**（Phase 3 结果）。
4. **残余风险声明**：如实说明静态代码审计无法替代动态运行测试（上游接口实返回、生产环境变量、真实数据库并发锁等），并建议对应的验证命令。

---

## 无 `run_workflow` 工具时的降级路径（跨工具兼容）

在不支持 `run_workflow` 的其他 AI 编程工具中，仍可直接复用 [plan_chunks.py](./scripts/plan_chunks.py) 保证确定性覆盖：

1. 运行 `python3 .agents/skills/full-audit/scripts/plan_chunks.py plan --out-dir /tmp/full-audit` 生成权威 `manifest.json` 与 `chunks.jsonl`。
2. 逐片审核 `chunks.jsonl` 并将每片结果追加写入 `/tmp/full-audit/results.jsonl`。
3. 结束前运行 `python3 .agents/skills/full-audit/scripts/plan_chunks.py verify --out-dir /tmp/full-audit --strict` 校验 100% 覆盖并生成报告。
