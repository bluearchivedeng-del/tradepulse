# Security Policy

## 密钥与敏感信息边界

- `.env` 与 `patient/.env` 均已加入 `.gitignore`，不得提交真实 API Key（`DEEPSEEK_API_KEY`、`TPA_CODE_API_KEY`、`FAS_API_KEY`、`LANGFUSE_*` 等）。
- 运行时数据库与产物（`patient/data/`、`scratch/`）默认不入库；GitHub Actions 的 AI 调用输入输出留档（`llm-*-YYYYMMDD.md`）不包含 API Key 与请求头，但包含完整 prompt 与模型回复——若不希望在公开仓库的 Release 中暴露调试记录，可将 `TPA_LLM_TRACE=0` 关闭。

## 运行时安全边界

本项目对被诊目标（`patient/`）实施四层隔离（详见 [docs/DESIGN.md](docs/DESIGN.md)）：

1. **Docker 沙箱**：诊断与改码执行均在容器内运行，Code Agent 强制校验 `TPA_SANDBOX=1`。
2. **只读挂载**：诊断容器内 `./patient` 与 `./src` 均为 `:ro` 只读挂载。
3. **快照隔离**：采集复现与补丁验证均在 `scratch/` 下的数据库/工作区副本上运行。
4. **工具白名单与红线否决**：仅允许只读 SQL（`SELECT`/`WITH`）与白名单 `GET` 探针，输出方案与 diff 经过代码级红线检查（[src/graph/guardrails.py](src/graph/guardrails.py)）。

## 报告安全漏洞

如发现密钥泄漏、沙箱绕过或护栏缺陷，请勿直接提交公开 Issue，请通过 GitHub 仓库的 **Security → Advisories → Report a vulnerability** 私下报告。
