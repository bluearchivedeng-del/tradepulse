# AGENTS.md

本文件为 AI 编程助手与自动化 Agent 提供 `tradepulse` 仓库的架构导览、工程规范、安全红线与验证入口。

## 1. 项目定位与模块边界

`tradepulse` 是面向贸易流观测系统（`patient/`：粮食·海运·东亚伙伴侧外贸快源）的 **AI 断源诊断 Agent**。仓库严格划分两层职责：

- **`src/`（只读断源诊断 Agent，纯诊断：不起草修复方案、不执行改码/改配置）**：
  - `src/diagnosis/`：LangGraph 单事件五节点诊断图、Supervisor 并行编排、确定性结案（分级→verdict/结案说明）与规则瞬时短路（`rules.py`）。
  - `src/tools/`：白名单诊断工具集（日志扫描、快照复现、只读 SQL、白名单 GET 探针、新鲜度哨兵、SQLite 诊断史）。
  - `src/llm/`：OpenAI 兼容模型调用层、结构化 JSON 校验、脱敏留档（`trace.py`）；规则引擎回退（MockLLM）在 `diagnosis/models.py`。
  - `src/registry.py`：全部采集器的**单一事实源**（端点、代理、表更新节奏、对应技能路径）。
  - `src/evals/`：离线判例回归夹具（`fixtures/`）与回放评测入口。
  - `src/daily_ops.py` & `src/cli.py`：日常诊断编排与命令行入口（`check` / `agent-day` / `replay` / `incident`）。
- **`patient/`（被观测与采集的目标系统）**：
  - `patient/skills/`：8 个数据源域技能目录（`src-*`，承载 15 个公开数据源采集器：原 8 个粮食/海运源 + 2026-12-01 迁自 ship-pulse 的 7 个现役东亚外贸快源，`src-koreahs` 与 `src-koreaten` 已于 2026-12-02 退役）、`kernel/` 纯标准库公共内核（含 `llmc.py`）、`tp-extract/` 通用公告文本语义提取技能（HTML→MD 缩减 + 零锚定 LLM 盲提 + 三道硬守门 + 全链路审计留痕 `llm_extract_log`，独立 `extractor` 容器运行）、`tp-collect/` 排障脚本、`tp-console/` 静态 HTML 控制台生成器、`tp-verify/` 跨模块确定性数据守门技能（表内不变式与跨表对账，刷新 `cross_verify` / 控制台徽章并在流水线收口生成最终控制台与库备份）。
  - `patient/tp/__init__.py`：采集器与核心模块的懒加载桥接层。
  - `patient/config.json`：监控海峡、港口、品种、国别与哨兵配置。
  - `patient/tools/daily.sh`：每日采集编排脚本（支持 `TPA_SKIP_POST=1` 在多容器串联流水线中跳过重复的控制台生成与库备份）。
- **`tests/`**：单元测试与安全加固回归测试。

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
   - 修改 `src/tools/query_db.py`、`src/tools/http_probe.py` 时，不得放宽只读 SQL 限制或白名单域名探针约束。
   - 修改 `src/llm/provider.py` 时，必须保留 XML 分节防闭合标签注入转义。
   - 修改 `patient/skills/tp-console/` 时，必须保留对全部外部字段的 HTML 转义、`http/https` 外链校验以及禁止脚本执行的 CSP 头。
   - 禁止通过删除、弱化或跳过 `tests/test_security_hardening.py` 等安全回归测试来让 CI 通过。
4. **采集器变更同步**：新增、重命名或调整数据源采集器时，必须同步更新 `src/registry.py`、`patient/config.json`（如涉及）及对应 `patient/skills/src-*/SKILL.md`。
5. **本地预览边界**：预览静态控制台时必须限制目录为 `patient/reality_console`（如 `--directory patient/reality_console`），切勿直接伺服仓库根目录。

## 3. 验证与测试命令

宿主机默认无需安装 Python 依赖，优先使用 Docker Compose（`Makefile`）运行验证：

```bash
make test        # 全量验证（单元测试 + auto/mock 双模式判例回放）
make check       # 容器、挂载、数据库、权限与模型环境自检
```

若当前环境已安装 `docker/requirements.txt` 中的 Python 依赖（如 CI 环境，Python 3.14），等价命令为：

```bash
python3 -m pytest tests -q
python3 -m src.cli replay
```

改动代码后，至少应运行受影响范围的单元测试与判例回放；涉及安全边界或提示词渲染的修改，必须完整通过 `tests/test_security_hardening.py` 与 `tests/test_prompt_render.py`。

## 4. 代码阅读纪律

- **避免大文件截断**：工具单次读取文件存在行数/字节上限；阅读超过 600 行的文件时，必须显式按行号范围分段读完，禁止仅凭前几百行推测后半段逻辑。
