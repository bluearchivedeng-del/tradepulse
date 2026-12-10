# AGENTS.md

AI 编程助手与自动化 Agent 的仓库边界、安全红线与验证入口。

## 模块边界

- **`src/`（LangGraph 编排、统一 LLM 与只读断源诊断 Agent）**：含 `orchestrator/`（技能菜单自选并行调度、双容器 RPC 客户端与跨 Skill `PostHook`）、`diagnosis/`（只读断源五节点图与并行 Supervisor，不起草修复方案、不改码/不改配置）、`tools/`（白名单只读工具）、`llm/`（统一 OpenAI 调用、`fencing.py` 外部文本围栏与脱敏留档）、`registry.py`（14 个采集器单一事实源）、`evals/`、`daily_ops.py`、`cli.py`。
- **`patient/`（贸易观测与隔离执行面）**：`skills/` 含 8 个数据源域目录（14 个采集器）+ `kernel/`、`tp-extract/`、`tp-verify/`、`tp-collect/`、`tp-console/`（目录索引见 `patient/skills/README.md`）；`tp/__init__.py` 懒加载桥接；`config.json` 配置；`tools/skill_runner.py` 隔离执行沙箱内网 RPC。
- **`tests/`**：单元测试、判例回放与安全加固回归。

## 工程约束与安全红线

1. **`patient/` 零第三方依赖**：`patient/` 下 Python 代码仅允许使用 Python 标准库。
2. **密钥与敏感文件隔离**：
   - 严禁读取、输出、硬编码或提交 `.env`、`patient/.env`、`*.key`、`*.pem`。
   - 仅允许以只读方式核验 `*.db` / `*.sqlite*`，严禁提交数据库到 Git 或改写/清空生产库。
   - `FAS_API_KEY` 仅通过 HTTP `X-Api-Key` 请求头传递，禁止拼入 URL 查询参数；日志与留档不得绕过 `src/config.py` 脱敏逻辑。
3. **安全防线不可削弱**：
   - 保留 `src/tools/run_one.py` 与 `patient/tools/skill_runner.py` 子进程最小白名单环境变量清洗、Bearer Token 鉴权（fail-closed）、`query_db.py` 只读 SQL、`http_probe.py` 白名单域名与禁重定向、`src/llm/fencing.py` / `src/llm/provider.py` 与 `tp-extract/engine.py` 围栏消毒防注入。
   - 保留 `patient/skills/tp-console/` 全字段 HTML 转义、`http/https` 外链校验与禁脚本 CSP 头。
   - 禁止删除、弱化或跳过 `tests/test_security_hardening.py` 等安全回归测试。
4. **同步约定**：新增/调整采集器须同步更新 `src/registry.py`、`patient/skills/tp-collect/collectors.md`（保留 `(装载名)` 与 `## 停采档案` 供运行期与单测解析）、`patient/config.json` 及对应 `SKILL.md`。
5. **本地预览边界**：伺服静态控制台须限定 `--directory patient/reality_console`，切勿伺服仓库根目录。

## 验证命令

```bash
make test        # Docker 全量验证（单元测试 + 离线判例回放）
make check       # 容器、挂载、数据库、权限与模型环境自检
```

已安装 `docker/requirements.txt` 依赖的环境中等价执行：`python3 -m pytest tests -q && python3 -m src.cli replay`。改动安全边界或提示词渲染须完整通过 `tests/test_security_hardening.py` 与 `tests/test_prompt_render.py`。

## 代码阅读纪律

- 阅读超过 600 行的文件须按行号范围分段读完，禁止仅凭前几百行推测后半段逻辑。
