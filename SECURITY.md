# Security Policy

## 密钥与敏感信息边界

- 根目录 `.env`（全部密钥的唯一真源）与历史遗留路径 `patient/.env` 均已加入 `.gitignore` 与 `.dockerignore`，不得提交真实 API Key（`DEEPSEEK_API_KEY`、`FAS_API_KEY` 等）。
- `FAS_API_KEY` 仅通过 HTTP `X-Api-Key` 请求头传递（不拼入 URL 查询参数、不写入 `patient/config.json`）；`FAS_API_KEY` 以及已退役源遗留的 `COMTRADE_KEY`、`KOREA_AI_API_KEY` 均保留在 `src/config.py` 的脱敏候选与子进程环境剥离范围内。
- **各容器的密钥边界**：全部密钥统一维护在根目录 `.env`；`collector` 容器仅经 `compose.yaml` 显式透传 `FAS_API_KEY` 与代理环境变量，模型密钥不会进入采集容器；`extractor` 容器仅持 `TPA_LLM_*`（用于 `tp-extract` 读取 `text_archive` 提取公告语义数据），不持 `FAS_API_KEY`；`verifier` 容器无任何密钥；`agent` 容器经 `env_file` 读取根目录 `.env`，但其通过 `run_one.py` 启动采集器子进程时只透传最小白名单环境变量，日志与 LLM 留档对全部密钥值一律脱敏。
- 运行时数据库与产物（`patient/data/`、`scratch/`）默认不入库；AI 调用输入输出留档（`llm-*-YYYYMMDD.md`）经过纵深脱敏，在 Actions 中默认上传至短期 Artifact（`llm-traces-*`）而不发布到公开 Release；如仍需关闭落盘，可设 `TPA_LLM_TRACE=0`。

## 运行时安全边界

本项目对被诊目标（`patient/`）与只读诊断代理（`src/`）实施多层纵深隔离：

1. **Docker 最小权限容器**：`cap_drop: ALL`、`no-new-privileges:true`、非 root（uid `1000`）运行。
2. **只读挂载与密钥隔离**：诊断容器内 `./patient` 与 `./src` 均为 `:ro` 只读挂载（Agent 仅输出只读诊断报告，不修改代码也不写入生产库）；`run_one.py` 启动采集器子进程时仅传入最小白名单环境变量，彻底剥离 `DEEPSEEK_API_KEY`、`GH_TOKEN` 等私有密钥。
3. **工具白名单**：仅允许只读 SQL（`SELECT`/`WITH`）与白名单 `GET` 探针（禁重定向），Prompt 采用 XML 分节防闭合标签注入转义；Agent 纯诊断运行，不存在修复方案起草与执行环节，亦无清库、`git` 写操作或代码/文件修改工具。
4. **控制台 XSS 防护与本地预览隔离**：`reality_console/index.html` 对全部外部字段做 HTML 转义、校验 `http/https` 外链并附加严格禁止脚本执行的 CSP 头；本地/Codespaces 预览时请始终加 `--directory patient/reality_console`，切勿伺服仓库根目录。

## GitHub Codespaces 使用注意事项

- 切勿在已绑定私有 Codespaces Secrets 的账户下，直接使用 Codespaces 打开外部不可信 Fork 的 Pull Request 分支（容器启动会自动运行分支内的 `.devcontainer/bootstrap.sh`）。
- Codespaces 转发的控制台预览端口 `8642` 请保持默认的 `Private` 可见性，勿切换为 `Public`。

## 报告安全漏洞

如发现密钥泄漏、沙箱绕过、Prompt Injection 或护栏缺陷，请勿直接提交公开 Issue，请通过 GitHub 仓库的 **Security → Advisories → Report a vulnerability** 私下报告。
