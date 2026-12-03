# tradepulse

面向贸易流观测系统（`patient/`：粮食·海运·东亚伙伴侧外贸快源）的 **AI 断源诊断 Agent**。系统将日常增量采集、静态控制台生成、异常感知与 LangGraph 多 Agent 根因诊断整合为一条全容器化流水线，产出结构化根因报告与定位建议供人工调试修复。

## 核心功能

- **贸易现实观测与采集（`patient/`）**：零第三方依赖（纯 Python 标准库），并行采集 15 个公开数据源（IMF PortWatch 海峡/港口/月度物量、USDA PSD/WASDE 供需与版本快照、FGIS 出口检验、FAS ESR 周度签约、航贸运价指数、乌克兰主权债、出口政策新闻哨兵，以及韩国关税厅/MOTIE/KCS、台湾 MOF、越南 NSO 的东亚外贸快源），写入 SQLite 并自动生成静态 HTML 观测控制台（`patient/reality_console/index.html`）。
- **双通道故障感知**：结合采集日志错误扫描（`daily.log`）与表级新鲜度哨兵（覆盖更新节奏与采集链存活检查），同时捕获显性报错与无声数据停滞。
- **LangGraph 多 Agent 根因诊断（`src/diagnosis/`）**：Supervisor 并行分发单事件五节点诊断图（快照复现 → 阶梯分级与确定性结案 → 受限只读 ReAct 取证），并在汇聚阶段执行跨事件关联，输出 `daily-YYYYMMDD.md`、`ATTENTION-YYYYMMDD.md` 与单事件根因定性报告。纯诊断形态：不起草修复方案，改码/改配置一律留给人。

## 架构概览

```text
每日增量采集 (collector 容器, 按源主机分组并行 + 串行日志)
  │  产出 SQLite 生产库 + HTML 控制台 + daily.log
  ▼
故障感知 (当日日志扫描 + 新鲜度哨兵 + 24h/瞬时剧集去重)
  │
  ▼
Supervisor 多 Agent 并行诊断 (LangGraph Send Fan-out)
  ├─ 规则快速通道: 停采噪音 / 已知瞬时签名 / 单跑自愈 → 0 token 结案
  └─ 单事件五节点图:
       ingest → step_reproduce (隔离快照库复现) → classify (LLM 阶梯分级 T/A/B/C/D/E + 确定性结案)
       → investigate (白名单 GET 探针 / 只读 SQL / 只读配置)
       → step_report (根因定性 + 证据链 + 结案说明)
  │
  ▼
汇聚关联 & 诊断史记账 (incidents.db + daily/ATTENTION 报告)
```

## 目录结构

```text
.
├── src/
│   ├── diagnosis/      # 断源诊断图（schema / prompts / rules / nodes / models / graph）
│   ├── tools/          # 只读诊断工具集（日志扫描、快照复现、只读 SQL、GET 探针、哨兵、诊断史）
│   ├── llm/            # 纯公共 LLM 底座（provider.py 流式调用 + trace.py 脱敏留档）
│   ├── evals/          # 离线判例夹具（fixtures/）与回放评测
│   ├── registry.py     # 采集器元数据单一事实源（端点、代理、表节奏、技能路径）
│   ├── daily_ops.py    # 日常扫描、哨兵、诊断汇总与 ATTENTION 编排
│   └── cli.py          # 命令行入口（check / agent-day / replay / incident）
├── patient/
│   ├── skills/         # 15 个数据源技能 + kernel 纯标准库内核 + tp-collect 排障 + tp-console 控制台
│   ├── tools/daily.sh  # 每日采集、控制台生成与库快照编排脚本
│   ├── config.json     # 监控海峡、港口、品种、国别与哨兵规则配置
│   └── docs/           # 控制台口径说明与上游接口参考手册
├── scripts/            # GitHub Release 快照存取脚本（snapshot.sh）
├── .github/workflows/  # CI 校验（ci.yml）与每日采集诊断流水线（daily.yml）
├── compose.yaml        # agent（只读诊断）与 collector（采集）服务编排
└── Makefile            # 6 个核心运行入口
```

## 快速开始

### 1. 本地 Docker 运行

前置要求：Docker 与 Docker Compose（宿主机无需安装 Python 依赖）。

```bash
cp .env.example .env
```

按需编辑根目录 `.env`（全部密钥与配置的唯一真源）：
- **诊断模型**：`DEEPSEEK_API_KEY`（任意 OpenAI 兼容模型 Key；留空则以确定性规则模式运行）、`TPA_BASE_URL`、`TPA_MODEL`；受限网络环境可配置 `TPA_PROXY`。
- **采集密钥**：`FAS_API_KEY`（于 [api.data.gov](https://api.data.gov/) 免费申请；未配置回退公共 `DEMO_KEY`）。`compose.yaml` 仅向 `collector` 显式透传 `FAS_API_KEY` 与代理，模型密钥不会进入采集容器。

常用命令（`Makefile` 仅保留 6 个核心目标）：

```bash
make build          # 构建容器镜像
make check          # 环境自检（挂载、数据库、权限、代理、模型模式）
make restore-db     # 从 Release「snapshots」拉取最新数据库快照
make daily          # 执行每日增量采集、生成 HTML 控制台与本地库备份
make agent-day      # 执行故障扫描、哨兵巡检、LangGraph 并行诊断与日报汇总
make test           # 全量验证（单元测试 + 离线判例回放）
```

控制台生成于 `patient/reality_console/index.html`，预览时请**仅伺服产物子目录**（切勿伺服项目根目录）：

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory patient/reality_console
# 访问 http://127.0.0.1:8642/
```

### 2. GitHub Actions 自动化运行

仓库内置 `.github/workflows/daily.yml`，基于 Release `snapshots` 的持久化快照每日增量采集并输出诊断报告：

1. 在仓库 **Settings → Secrets and variables → Actions** 配置：
   - `FAS_API_KEY`（建议）：USDA FAS 个人免费 Key。
   - `DEEPSEEK_API_KEY`（可选）：诊断模型 API Key——**实为 z.ai 的 GLM Key**（变量名沿用历史命名；Actions 中固定接入 `api.z.ai` 的 `glm-5.3-flash`，换模型需同步编辑 `daily.yml` 中的 `TPA_BASE_URL` / `TPA_MODEL`）；未配置则以确定性规则模式运行。
2. `daily` 工作流已启用每日定时（`cron: "33 2 * * *"`，即 UTC 02:33 / 北京时间 10:33，此时美欧数据源当日发布已闭圈）；也可随时在 Actions 页面手动触发，或用 `bash scripts/snapshot.sh publish-db` 播种已有库快照。
3. 运行产物自动归档至：
   - **Actions Artifacts**：HTML 控制台（`console-*`）、诊断报告（`reports-*`）、已脱敏 AI 调用留档（`llm-traces-*`）。
   - **GitHub Release `snapshots`**：每日数据库快照（滚动保留 14 天）、诊断史（`incidents.db`）与控制台归档。

### 3. GitHub Codespaces

在仓库 **Settings → Secrets and variables → Codespaces** 配置 `DEEPSEEK_API_KEY` 与 `FAS_API_KEY`，`.devcontainer/bootstrap.sh` 会在启动时自动同步至 `.env`、构建镜像、拉取最新快照并自检。

## 文档导航

- [docs/DESIGN.md](docs/DESIGN.md) — 架构设计与安全隔离说明
- [docs/EASTASIA_MIGRATION.md](docs/EASTASIA_MIGRATION.md) — 东亚外贸快源现役规格与退役清单
- [SECURITY.md](SECURITY.md) — 密钥边界、运行时隔离与漏洞报告
- [patient/docs/README.md](patient/docs/README.md) — 贸易现实控制台功能模块与指标口径
- [patient/docs/接口复现手册.md](patient/docs/接口复现手册.md) — 上游数据源接口参考与手工验证指南

## 开源许可

本项目基于 [MIT License](LICENSE) 开源。
