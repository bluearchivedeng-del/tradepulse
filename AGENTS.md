# AGENTS.md

本文件为 AI 编程助手与自动化 Agent 提供 `tradepulse` 仓库的架构导览、工程规范、安全红线与验证入口。

## 1. 项目定位与模块边界

`tradepulse` 是面向贸易流观测系统（`patient/`：粮食·海运·东亚伙伴侧外贸快源）的 **AI 断源诊断与沙箱自愈 Agent**。仓库严格划分两层职责：

- **`src/`（诊断与自愈 Agent）**：
  - `src/graph/`：LangGraph 单事件六节点诊断图、Supervisor 并行编排与代码级红线护栏（`guardrails.py`）。
  - `src/tools/`：白名单诊断工具集（日志扫描、快照复现、只读 SQL、白名单 GET 探针、新鲜度哨兵、SQLite 病历库）。
  - `src/llm/`：OpenAI 兼容模型调用层、结构化 JSON 校验与规则引擎回退（`mock_llm.py`）。
  - `src/codeagent/`：沙箱工作区、受限补丁应用、AST 静态安全审计（`security.py`）、重叠窗回写对拍（`canary.py`）。
  - `src/registry.py`：全部采集器的**单一事实源**（端点、代理、表更新节奏、对应技能路径）。
  - `src/evals/`：离线判例回归夹具（`fixtures/`）与回放日志（`journals/`）。
  - `src/cli.py`：统一命令行入口。
- **`patient/`（被观测与采集的目标系统）**：
  - `patient/skills/`：15 个公开数据源采集技能（`src-*`：原 8 个粮食/海运源 + 2026-12-01 迁自 ship-pulse 的 7 个现役东亚外贸快源 `src-korea*`/`src-taiwan*`/`src-vietnam`/`src-vnfast`，`src-koreahs` 与 `src-koreaten` 已于 2026-12-02 退役，迁移与变更记录见 `docs/EASTASIA_MIGRATION.md`）、`kernel/` 数据层、`tp-collect/` 排障脚本、`tp-console/` 静态 HTML 控制台生成器。
  - `patient/tp/__init__.py`：采集器与核心模块的懒加载桥接层。
  - `patient/config.json`：监控海峡、港口、品种、国别与哨兵配置。
  - `patient/tools/daily.sh`：每日采集与控制台构建脚本。
- **`tests/`**：单元测试与安全加固回归测试。
- **`.agents/skills/`**：面向开发期 AI Agent 的辅助技能（注意与 `patient/skills/` 中的业务采集技能区分）。

## 2. 工程约束与安全红线

修改代码或文档时必须严格遵守以下约束（完整安全模型见 `SECURITY.md` 与 `docs/DESIGN.md`）：

1. **`patient/` 零第三方依赖**：`patient/` 下的 Python 代码必须仅使用 Python 标准库，不得引入第三方包依赖。
2. **密钥与敏感文件隔离**：
   - 严禁读取、输出、硬编码或提交 `.env`、`patient/.env`、`*.key`、`*.pem` 等密钥与敏感文件。
   - 允许以只读方式读取与核验 `*.db`、`*.sqlite*`（如 `mode=ro` 查询、`main.py status`、`watchdog` 等），但严禁将数据库文件提交到 Git，亦不得直接改写或清空生产库。
   - `FAS_API_KEY` 仅允许通过 HTTP `X-Api-Key` 请求头传递，禁止拼入 URL 查询参数。
   - 任何日志或 LLM 调用留档不得绕过 `src/config.py` 中的密钥脱敏逻辑。
3. **纵深安全防线不可削弱**：
   - 修改 `src/tools/run_one.py` 时，必须保留子进程最小白名单环境变量清洗，禁止泄露 Agent 密钥。
   - 修改 `src/codeagent/security.py`、`src/graph/guardrails.py`、`src/tools/query_db.py`、`src/tools/http_probe.py` 时，不得放宽 AST 高危调用拦截、只读 SQL 限制或白名单域名探针约束。
   - 修改 `src/llm/provider.py` 时，必须保留 XML 分节防闭合标签注入转义。
   - 修改 `patient/skills/tp-console/` 时，必须保留对全部外部字段的 HTML 转义、`http/https` 外链校验以及禁止脚本执行的 CSP 头。
   - 禁止通过删除、弱化或跳过 `tests/test_security_hardening.py` 等安全回归测试来让 CI 通过。
4. **采集器变更同步**：新增、重命名或调整数据源采集器时，必须同步更新 `src/registry.py`、`patient/config.json`（如涉及）及对应 `patient/skills/src-*/SKILL.md`。
5. **本地预览边界**：预览静态控制台时必须限制目录为 `patient/reality_console`（如 `--directory patient/reality_console`），切勿直接伺服仓库根目录。

## 3. 验证与测试命令

宿主机默认无需安装 Python 依赖，优先使用 Docker Compose（`Makefile`）运行验证：

```bash
make unit        # 运行 tests/ 单元测试（容器内 python3 -m pytest tests -q）
make eval        # 运行判例回放（auto 模式）
make eval-mock   # 运行判例回放（确定性规则引擎基线）
make test        # 全量测试 = unit + eval
make check       # 容器、挂载、数据库、权限与模型环境自检
```

若当前环境已安装 `docker/requirements.txt` 中的 Python 依赖（如 CI 环境，Python 3.14），等价命令为：

```bash
python3 -m pytest tests -q
python3 -m src.cli replay && python3 -m src.cli replay -p mock
```

改动代码后，至少应运行受影响范围的单元测试与判例回放；涉及安全边界、护栏或提示词渲染的修改，必须完整通过 `tests/test_security_hardening.py`、`tests/test_guardrails.py` 与 `tests/test_prompt_render.py`。

## 4. 代码阅读与全量审核纪律

- **避免大文件截断**：工具单次读取文件存在行数/字节上限；阅读超过 600 行的文件时，必须显式按行号范围分段读完，禁止仅凭前几百行推测后半段逻辑。
- **全仓无遗漏审核**：当任务要求对项目所有文件、所有行进行全面代码审核或安全扫描时，**不要在主对话中抽样阅读**，请激活并使用 `.agents/skills/full-audit/SKILL.md` 中的确定性分片审计工作流（打包串行、可断点续扫），启动审查 Agent 前必须先完成零成本规模/Token 预估并经用户确认，并在结果中输出可核验的覆盖率对账表。
