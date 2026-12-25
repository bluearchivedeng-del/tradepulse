# 阶段五准备：本地 Langfuse v4 自托管环境配置与安装指引

本指南面向**本地高配电脑（及本地 AI Agent 自动部署）**，用于独立拉起最新 **Langfuse v4** 开源自托管可观测看板（Observations-first ClickHouse 宽表模型 + 原生 OTLP/HTTP v4 实时上报），与主业务编排 [compose.yaml](../compose.yaml) 物理分离，不影响 GitHub Actions 与 Codespace 日常开发。

---

## 1. 三环境协同分工

| 环境 | 推荐模式 | 说明 |
|---|---|---|
| **本地高配电脑**（建议 ≥ 4 vCPU / 16 GiB RAM / 20 GiB 可用磁盘） | **自托管完整 Langfuse v4**（本指引） | 独立运行 `compose.langfuse.yaml`（`langfuse-web:4`、`langfuse-worker:4`、`postgres:17`、`clickhouse:26.4`、`redis:7`、`minio` 6 容器），完整体验最新 v4 架构与原生 OTLP 瀑布流；用完随时 `make langfuse-down` 释放内存。 |
| **GitHub Codespace**（2 vCPU / 7.8 GiB） | **默认关闭**（或直连 Langfuse Cloud 免费档） | 不在 Codespace 内拉起 6 容器；日常改代码跑 `make test` 零开销，若需在 Codespace 实时看 Trace 可在 `.env` 填写 Cloud 免费档 URL 与 Key。 |
| **GitHub Actions**（每日定时采集） | **默认关闭** | 未配置 `LANGFUSE_HOST`/`KEY` 时自动跳过，零网络与耗时开销。 |

---

## 2. 仓库已就绪的配置文件

| 文件 | 用途 | Git 状态 |
|---|---|---|
| [compose.langfuse.yaml](../compose.langfuse.yaml) | 独立 Langfuse v4 6 容器编排（全部端口强制仅绑 `127.0.0.1`、ClickHouse 26.4、带 4 存储健康检查与首次冷启动 Headless Init） | 已入库 |
| [.env.langfuse.example](../.env.langfuse.example) | Langfuse 服务端环境变量模板（零真实密钥） | 已入库 |
| [scripts/init_langfuse_env.py](../scripts/init_langfuse_env.py) | 强随机密钥生成器（自动生成 64 位十六进制 `ENCRYPTION_KEY`、各组件独立密码及 `pk-lf-`/`sk-lf-` 初始项目 Key，权限 `600`，不回显明文） | 已入库 |
| [.env.example](../.env.example) | 已预留客户端上报项 `LANGFUSE_HOST` / `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | 已入库 |
| [compose.langfuse-bridge.yaml](../compose.langfuse-bridge.yaml) | 可选私网桥接覆写：检测到本地 `tradepulse-langfuse_default` 网络时由 `Makefile` 自动仅将 `orchestrator` 接入，容器内统一用 `http://langfuse-web:3000` 直连（兼容原生 Linux，无需暴露 `0.0.0.0`） | 已入库 |
| [Makefile](../Makefile) | 新增 `make langfuse-init` / `make langfuse-up` / `make langfuse-down` / `make langfuse-status` | 已入库 |

---

## 3. 本地安装与验收步骤

### 第 1 步：前置自检
在本地仓库根目录确认 Docker 与硬件余量：
```bash
git pull origin main
docker version
docker compose version
```
- 确保本地可用内存充足（建议 Docker Desktop / 宿主机分配 ≥ 8–12 GiB 内存，整机 ≥ 16 GiB）。
- 确认本地 `3000`、`3030`、`9090` 端口未被占用（如占用，可在生成 `.env.langfuse` 后修改 `LANGFUSE_PORT` / `LANGFUSE_WORKER_PORT` / `LANGFUSE_MINIO_PORT`）。

### 第 2 步：生成强随机服务端密钥 `.env.langfuse`
```bash
make langfuse-init
```
说明：
- 该命令调用 `scripts/init_langfuse_env.py`，幂等生成仓库根目录 `.env.langfuse`（权限 `600`，已被 `.gitignore` 忽略）。
- 若 `.env.langfuse` 已存在则不会覆盖。
- 首次冷启动会按文件内 `LANGFUSE_INIT_*` 自动创建组织 `TradePulse Local`、项目 `TradePulse Research Agent`、本地管理员账号 `admin@tradepulse.local` 以及一对初始项目密钥（`pk-lf-*` / `sk-lf-*`）。

### 第 3 步：拉起 Langfuse v4 6 容器栈
```bash
make langfuse-up
```
首次运行会拉取 6 个官方镜像（`langfuse/langfuse:4`、`langfuse/langfuse-worker:4`、`postgres:17`、`clickhouse/clickhouse-server:26.4`、`redis:7`、`cgr.dev/chainguard/minio`）并自动执行 Postgres 与 ClickHouse v4 建表迁移，约需 1–3 分钟。

### 第 4 步：等待健康检查全部就绪并验收
```bash
make langfuse-status
curl -fsS http://127.0.0.1:3000/api/public/health
```
预期结果：
- `make langfuse-status` 显示 6 个容器均为 `Up`（4 个底层存储均为 `healthy`）；
- `/api/public/health` 返回 `{"status":"OK",...}`；
- 浏览器打开 `http://127.0.0.1:3000`，使用 `.env.langfuse` 中的 `LANGFUSE_INIT_USER_EMAIL`（默认 `admin@tradepulse.local`）和 `LANGFUSE_INIT_USER_PASSWORD` 登录，即可看到自动创建的 `TradePulse Research Agent` 项目。

### 第 5 步：将客户端连接写入主 `.env`（供后续阶段五上报代码使用）
在本地仓库根目录 `.env` 中补充以下 3 项（把 `.env.langfuse` 中对应的 `LANGFUSE_INIT_PROJECT_PUBLIC_KEY` 和 `LANGFUSE_INIT_PROJECT_SECRET_KEY` 填入，严禁输出或提交）：

```dotenv
LANGFUSE_HOST=http://langfuse-web:3000
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
```
> 提示：在 `make research` / `make eval` / `make check`（Docker `orchestrator` 容器内）运行时，`Makefile` 会自动检测本地 Langfuse 网络并叠加 `compose.langfuse-bridge.yaml`，使用 `http://langfuse-web:3000` 即可在原生 Linux / macOS / WSL2 上稳定私网直连（且宿主机仍仅监听 `127.0.0.1:3000`）；若在宿主机直接跑 Python 脚本则设为 `http://127.0.0.1:3000`。

### 第 6 步：日常启停与彻底重置
- **日常用完关闭（保留历史数据卷）**：`make langfuse-down`
- **下次重新打开**：`make langfuse-up`
- **如需彻底清空重建（谨慎，会删光本地 Trace/Dataset）**：
  ```bash
  docker compose -f compose.langfuse.yaml --env-file .env.langfuse down -v
  ```

---

## 4. 安全边界提醒（遵循仓库 `AGENTS.md`）

1. **禁止提交或打印密钥**：`.env` 与 `.env.langfuse` 均由 `.gitignore` 隔离，任何 Agent/脚本不得将明文密码或 `sk-lf-*` 打印到日志、控制台或 Git 历史。
2. **仅本地回环暴露**：`compose.langfuse.yaml` 所有暴露端口强制绑定 `127.0.0.1`，禁止改为 `0.0.0.0` 暴露到局域网/公网。
3. **脱敏守门已前置**：`src/config.py:redact_secrets()` 已将 `LANGFUSE_SECRET_KEY` 与 `Authorization: Basic` 请求头纳入自动脱敏规则。

---

## 5. 可直接发给本地 Agent 的执行指令

回到本地高配电脑后，可直接把下面这段指令贴给本地 Agent 执行安装与验收：

```text
请阅读本仓库的 docs/LANGFUSE_SETUP_GUIDE.md 并按步骤完成本地 Langfuse v4 自托管环境安装与验收：
1. 检查 Docker 与 Docker Compose 可用性及 3000/3030/9090 端口占用情况；
2. 执行 `make langfuse-init` 生成本地强随机 `.env.langfuse`（严禁在回复或日志中打印 `.env.langfuse` 或 `.env` 里的任何明文密码与密钥）；
3. 执行 `make langfuse-up` 拉起 6 容器栈，等待 4 个存储容器 healthy 后检查 `make langfuse-status` 与 `curl -fsS http://127.0.0.1:3000/api/public/health`；
4. 用 Python 脚本静默把 `.env.langfuse` 里的 `LANGFUSE_INIT_PROJECT_PUBLIC_KEY` / `LANGFUSE_INIT_PROJECT_SECRET_KEY` 与 `LANGFUSE_HOST=http://host.docker.internal:3000` 同步写入本地 `.env`（若 `.env` 尚未存在可先从 `.env.example` 复制，不打印密钥明文）；
5. 用只读 curl 校验 `GET http://127.0.0.1:3000/api/public/projects`（Basic Auth 读取自 `.env.langfuse`，不回显密钥）确认 `TradePulse Research Agent` 项目初始化成功，并汇报各容器状态与访问地址 `http://127.0.0.1:3000`。
```
