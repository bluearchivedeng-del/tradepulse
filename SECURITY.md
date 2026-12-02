# Security Policy

## 密钥与敏感信息边界

- 根目录 `.env`（全部密钥的唯一真源）与生成物 `patient/.env` 均已加入 `.gitignore` 与 `.dockerignore`，不得提交真实 API Key（`DEEPSEEK_API_KEY`、`TPA_CODE_API_KEY`、`FAS_API_KEY`、`COMTRADE_KEY`、`KOREA_AI_API_KEY` 等）。
- `FAS_API_KEY` 仅通过 HTTP `X-Api-Key` 请求头传递，`COMTRADE_KEY`（UN Comtrade）仅通过 `Ocp-Apim-Subscription-Key` 请求头传递（均不拼入 URL 查询参数、不写入 `patient/config.json`）；两者均在 `src/config.py` 的脱敏候选与子进程环境剥离范围内。
- **两个容器的密钥来源**（2026-12-02 起单文件化）：`collector` 容器经 `compose.yaml` 的 `env_file` 读取 `patient/.env`——由 [scripts/split-env.sh](scripts/split-env.sh) 从根目录 `.env` 挑出的采集密钥子集，因此模型密钥不会进入采集容器；`agent` 容器经 `env_file` 整体读取根目录 `.env`，其进程环境中同时持有诊断与采集两类密钥（取舍：单文件维护优先于两容器密钥隔离）。纵深防线不变：`run_one.py` 对采集器子进程仍只透传最小白名单环境变量，日志与 LLM 留档对两类密钥值一律脱敏，补丁审计禁止新增 `os.environ` 访问。
- 运行时数据库与产物（`patient/data/`、`scratch/`）默认不入库；AI 调用输入输出留档（`llm-*-YYYYMMDD.md`）经过纵深脱敏（擦除运行期密钥值、Bearer/API Key/代理账密模式），在 Actions 中默认上传至短期 Artifact（`llm-traces-*`）而不发布到匿名公开 Release；如仍需彻底关闭落盘，可设 `TPA_LLM_TRACE=0`。
- **密钥轮换**：根目录 `.env` 是唯一真源，`make secrets-sync`（[scripts/sync-secrets.sh](scripts/sync-secrets.sh)）把它单向写入 GitHub Actions 与 Codespaces 两处仓库级密钥库；脚本只写不读、值经标准输入传给 `gh`，不进命令行参数也不落日志。`patient/.env` 只由 `make env-split` 生成（`make daily` 自动先执行），源文件缺键时脚本拒绝覆盖已有密钥。

## 运行时安全边界

本项目对被诊目标（`patient/`）与自治代理（`src/`）实施多层纵深隔离（详见 [docs/DESIGN.md](docs/DESIGN.md)）：

1. **Docker 最小权限容器**：`cap_drop: ALL`、`no-new-privileges:true`、非 root（uid `1000`）运行；Code Agent 强制校验 `TPA_SANDBOX=1`。
2. **只读挂载与密钥隔离**：诊断容器内 `./patient` 与 `./src` 均为 `:ro` 只读挂载；`run_one.py` 启动采集器子进程时仅传入最小白名单环境变量，彻底剥离 `DEEPSEEK_API_KEY`、`TPA_CODE_API_KEY`、`GH_TOKEN` 等私有密钥。
3. **补丁静态安全审计与快照隔离**：Code Agent 生成的补丁在执行验证前须通过 [src/codeagent/security.py](src/codeagent/security.py) 的 AST 安全审计（禁止新增 `os`/`subprocess`/`socket`/`eval`/`exec` 等高危导入调用及非白名单出站域名），随后在隔离数据快照与工作区副本上验证。
4. **工具白名单、红线否决与 PR 人工审合**：仅允许只读 SQL（`SELECT`/`WITH`）与白名单 `GET` 探针，输出方案与 diff 经过代码级红线检查（[src/graph/guardrails.py](src/graph/guardrails.py)）；自动修复流水线永不直推 `main`，仅创建 Draft PR 或 `.patch` Artifact 供人工复核。
5. **控制台 XSS 防护与本地预览隔离**：`reality_console/index.html` 对全部外部字段做 HTML 转义、校验 `http/https` 外链并附加严格禁止脚本执行的 CSP 头；本地/Codespaces 预览时请始终加 `--directory patient/reality_console`，切勿伺服仓库根目录。

## GitHub Codespaces 使用注意事项

- 切勿在已绑定私有 Codespaces Secrets 的账户下，直接使用 Codespaces 打开外部不可信 Fork 的 Pull Request 分支（容器启动会自动运行分支内的 `.devcontainer/bootstrap.sh`）。
- Codespaces 转发的控制台预览端口 `8642` 请保持默认的 `Private` 可见性，勿切换为 `Public`。

## 报告安全漏洞

如发现密钥泄漏、沙箱绕过、Prompt Injection 或护栏缺陷，请勿直接提交公开 Issue，请通过 GitHub 仓库的 **Security → Advisories → Report a vulnerability** 私下报告。
