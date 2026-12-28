# AGENTS.md

AI 编程助手与自动化 Agent 的仓库边界、安全红线与验证入口。

## 模块边界

- **`src/`（LangGraph 技能编排、动态 Skill/MCP 底座与统一 LLM 层）**：含 `orchestrator/`（技能菜单自选并行调度、双容器 RPC 客户端、跨 Skill `PostHook`、原始错误留档与超期提醒、`--only` 定向模式）、`skills/`（动态 Skill 检索与按需加载）、`mcp/`（固定 6 个只读原子工具与标准 MCP `stdio` 服务端）、`research/`（只读研究 Agent 与 10 个方法论 Skill）、`tools/`（确定性只读观测与轻量失败记忆：`query_db.py`、`freshness.py`、`failure_store.py`）、`llm/`（统一 OpenAI 调用、全进程 Token 累加、`fencing.py` 外部文本围栏与脱敏留档）、`registry.py`（16 个采集器单一事实源）、`config.py`、`cli.py`。
- **`runtime/`（贸易观测与隔离执行面）**：`skills/` 含 10 个数据源域目录（16 个采集器）+ `kernel/`、`tp-extract/`、`tp-verify/`、`tp-collect/`、`tp-console/`（十节控制台；目录索引见 `runtime/skills/README.md`）；`tp/__init__.py` 懒加载桥接；`config.json` 配置；`tools/skill_runner.py` 隔离执行沙箱内网 RPC。
- **`tests/`**：单元测试、编排端到端回归与安全加固回归。

## 工程约束与安全红线

1. **`runtime/` 零第三方依赖**：`runtime/` 下 Python 代码仅允许使用 Python 标准库。
2. **密钥与敏感文件隔离**：
   - 严禁读取、输出、硬编码或提交 `.env`、`runtime/.env`、`*.key`、`*.pem`。
   - 仅允许以只读方式核验 `*.db` / `*.sqlite*`，严禁提交数据库到 Git 或改写/清空生产库。
   - `FAS_API_KEY` 与 `EIA_API_KEY` 仅通过 HTTP `X-Api-Key` 请求头传递，禁止拼入 URL 查询参数；`EIA_API_KEY` 只注入 `eia` 采集子进程（`orchestrator` / `verifier` 显式置空，未配置时 `eia` 以中性措辞跳过而非报错）；日志与留档不得绕过 `src/config.py` 脱敏逻辑。
3. **安全防线不可削弱**：
   - 保留 `runtime/tools/skill_runner.py` 子进程最小白名单环境变量清洗与 Bearer Token 鉴权（fail-closed）、`src/tools/query_db.py` 只读 SQL、`src/llm/fencing.py` / `src/llm/provider.py` 与 `tp-extract/engine.py` / `tp-extract/twse_labels.py` 围栏消毒防注入。
   - 保留 `runtime/skills/tp-console/` 全字段 HTML 转义、`http/https` 外链校验与禁脚本 CSP 头。
   - 禁止删除、弱化或跳过 `tests/test_security_hardening.py` 等安全回归测试。
4. **同步约定**：新增/调整采集器须同步更新 `src/registry.py`、`runtime/skills/tp-collect/collectors.md`（保留 `(装载名)` 与 `## 停采档案` 供单测同步校验）、`runtime/config.json` 及对应 `SKILL.md`。
5. **本地预览边界**：伺服静态控制台须限定 `--directory runtime/reality_console`，切勿伺服仓库根目录。

## 验证命令

```bash
make test        # Docker 全量验证（单元测试与安全回归）
make check       # 容器、挂载、数据库、权限与模型环境自检
make only ONLY=eia            # 定向只跑指定采集器及其关联提取，随后 verify
make orchestrate-dry          # 编排菜单预演（不触网、不写库）
make verify                   # 断网守门、控制台生成与库备份
bash runtime/skills/tp-console/scripts/accept.sh   # 控制台零孤儿 SVG、CSV 幂等与 summary.json 校验
```

已安装 `docker/requirements.txt` 依赖的环境中等价执行：`python3 -m pytest tests -q`。改动安全边界或提示词渲染须完整通过 `tests/test_security_hardening.py` 与 `tests/test_prompt_render.py`。

## 代码阅读纪律

- 阅读超过 600 行的文件须按行号范围分段读完，禁止仅凭前几百行推测后半段逻辑。
