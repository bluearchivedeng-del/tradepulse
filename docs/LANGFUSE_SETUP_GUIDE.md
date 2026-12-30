# Langfuse v4 本地可观测部署

基于自托管 Langfuse v4（ClickHouse 26.4 Observations-first）+ 官方 `langfuse` Python SDK v5（OTel 原生）薄适配层，与主编排 [compose.yaml](../compose.yaml) 物理分离；未配置环境变量时默认关闭、零开销、Fail-Open。

## 1. 相关文件

| 文件 | 作用 |
|---|---|
| [compose.langfuse.yaml](../compose.langfuse.yaml) | 6 容器栈（`langfuse-web:4` / `worker:4` / `postgres:17` / `clickhouse:26.4` / `redis:7` / `minio`），仅绑 `127.0.0.1` + Headless Init |
| [compose.langfuse-bridge.yaml](../compose.langfuse-bridge.yaml) | `Makefile` 检测到 `tradepulse-langfuse_default` 网络时自动叠加，仅桥接 `orchestrator` 至 `http://langfuse-web:3000` |
| [scripts/init_langfuse_env.py](../scripts/init_langfuse_env.py) | 幂等生成权限 `600` 的 `.env.langfuse`（64 位 `ENCRYPTION_KEY`、独立组件密码、`pk-lf-`/`sk-lf-` 初始项目 Key，不回显明文） |
| [.env.langfuse.example](../.env.langfuse.example) / [.env.example](../.env.example) | 服务端与客户端环境变量模板 |

## 2. 快速部署与启停

前置：Docker Compose，建议可用内存 ≥ 8–12 GiB，确保本机 `3000` / `3030` / `9090` 端口空闲。

```bash
# 1. 生成强随机服务端密钥（不覆盖已有文件）
make langfuse-init

# 2. 拉起 6 容器栈并等待就绪（首次迁移约 1–3 分钟）
make langfuse-up
make langfuse-status
curl -fsS http://127.0.0.1:3000/api/public/health
```

在仓库根目录 `.env` 填入 `.env.langfuse` 中生成的初始项目密钥（容器内统一用私网地址 `http://langfuse-web:3000`，宿主机直跑脚本用 `http://127.0.0.1:3000`）：

```dotenv
LANGFUSE_HOST=http://langfuse-web:3000
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
```

验收与启停：

```bash
make check                                      # 验证 Langfuse 连通
make research Q="曼德海峡近期通行量与BDI走势"     # 上报主图/CodeAgent/工具/Retriever/cached_tokens
make eval SUITE=seed IDS=Q01                    # 同步 Dataset / Experiment / Scores（关闭加 NO_LANGFUSE=1）
make rag-eval                                   # 上报 RAG 5 基线评测 Scores（关闭加 NO_LANGFUSE=1）
make langfuse-down                              # 停止释放内存（保留数据卷）
# 彻底清空重建（删除本地 Trace/Dataset 卷）：
docker compose -f compose.langfuse.yaml --env-file .env.langfuse down -v
```

Web 控制台：`http://127.0.0.1:3000`（默认初始账号 `admin@tradepulse.local`，密码见 `.env.langfuse`）。

## 3. 安全边界

- `.env` 与 `.env.langfuse` 均在 `.gitignore` 中，严禁提交或回显明文密码/`sk-lf-*`。
- `compose.langfuse.yaml` 全部端口强制仅监听 `127.0.0.1`，禁止暴露 `0.0.0.0`。
- `src/config.py:redact_secrets()` 与 `src/observability/langfuse.py` 注册序列化前 `mask` + OTel 导出期 `mask_otel_spans` 双重脱敏钩子。
