# tradepulse

面向贸易流观测系统（`patient/`：粮食·海运·东亚伙伴侧外贸快源）的 **AI 断源诊断与自愈 Agent**。系统将日常数据采集、异常检测、多 Agent 根因诊断、历史病历沉淀与沙箱代码修复整合为一条全容器化闭环流水线。

## 核心功能

- **贸易现实观测与采集（`patient/`）**：零第三方依赖（纯 Python 标准库），并行采集 15 个公开数据源（IMF PortWatch 海峡/港口/月度物量、USDA PSD/WASDE 供需与版本快照、FGIS 出口检验、FAS ESR 周度签约、航贸运价指数、乌克兰主权债、出口政策新闻哨兵，以及韩国关税厅/MOTIE/KCS、台湾 MOF、越南 NSO 的东亚外贸快源），写入 SQLite 并自动生成静态 HTML 观测控制台（`patient/reality_console/index.html`）。
- **双通道故障感知**：结合采集日志错误扫描（`daily.log`）与表级新鲜度哨兵（覆盖更新节奏与采集链存活检查），同时捕获显性报错与无声数据停滞。
- **多 Agent 根因诊断（`src/graph/`）**：基于 LangGraph 的双层编排——Supervisor 并行分发单事件六节点诊断图，并在汇聚阶段执行确定性跨事件关联（识别同上游限流风暴、多源瞬时波动与共同根因）。
- **历史病历库与分层自愈（Casebook + Code Agent）**：按 `(module, error_signature)` 沉淀结构化病历（`incidents.db` / `casebook.md`）。对疑似瞬时波动先观察、次日恢复后自动归档为规则短路；仅对确认的确定性接口/配置/解析故障启动 Docker 沙箱改码，经静态安全审计与四道自动闸门校验后自动提交 Draft PR（或降级输出补丁 Artifact）供人工审核合入。

## 技术路线与架构

```text
每日采集 (collector 容器, 按源主机分组并行 + 串行日志)
  │  产出 SQLite 生产库 + HTML 控制台 + daily.log
  ▼
故障感知 (日志扫描 + 新鲜度哨兵 + 当日/剧集去重)
  │
  ▼
Supervisor 多 Agent 并行诊断 (LangGraph Send Fan-out)
  ├─ 规则快速通道: 停采噪音 / 已知瞬时签名 / 历史已证实瞬时病历 → 零成本结案
  └─ 单事件六节点图:
       ingest → step_reproduce (快照库隔离复现) → classify (LLM 阶梯分级 T/A/B/C/D/E)
       → investigate (白名单 GET 探针 / 只读 SQL 取证)
       → propose (LLM 方案起草 + 代码级红线否决与重写循环) → step_report
  │
  ▼
汇聚关联 & 病历沉淀 (incidents.db + casebook.md)
  │  疑似波动 → observing 观察 (次日健康自动升级 transient_no_fix)
  │  确定性强 Bug (A/B/C 级且复现失败) ↓
  ▼
沙箱 Code Agent + 静态安全审计 + 四闸自动审合
  ① 沙箱采集验证 (最小环境变量隔离 + 数据快照)
  ② 重叠窗回写对拍 (挖除探针行校验真实回写 + 历史同键比对)
  ③ 补丁后全量回归校验
  ④ 每日最多 1 份自动修复 Draft PR (永不直推 main，人审合入)
  └─ 任一闸门未通过 → 自动降级为 .patch 产物供人工审核
```

| 层次 | 技术选型与路线 |
|---|---|
| 状态机与多 Agent 编排 | LangGraph（六节点条件状态机、Supervisor `Send` 并行） |
| 模型接入层 | 极窄抽象接口（`httpx` 直连任意 OpenAI 兼容 API），支持结构化 JSON 校验自愈重试与脱敏调用留档；未配置 API Key 时自动回退确定性规则引擎 |
| 上下文工程 | 诊断阶段按需注入最小片段（速查行 + 模块 docstring + 历史病历）；改码阶段注入对应源 `SKILL.md` 业务约束，采用 XML 分节渲染与防闭合标签注入转义 |
| 技能化采集目标 | `patient/skills/` 自包含结构，每个数据源由 `SKILL.md` 业务规格与 `collector.py` 组成，通过 `tp/` 懒加载器统一接入 |
| 安全隔离模型 | 五层防御：Docker 最小权限容器 → `./patient` 与 `./src` 只读挂载（`collector` 仅读采样子集 `patient/.env`，`agent` 读根目录 `.env` 但通过最小白名单子进程环境变量彻底剥离全部密钥） → 日志/LLM 留档纵深脱敏 + AST 静态安全审计 → 数据快照库与工作区覆盖层 → 白名单工具 + 代码级红线否决 + PR 人工审合 |
| 运行与持久化 | Docker Compose 统一编排；支持 GitHub Actions 无服务器每日运行，通过滚动 Release `snapshots` 持久化数据库快照、病历库与控制台归档 |

## 目录结构

```text
.
├── src/
│   ├── graph/          # LangGraph 单事件状态机、Supervisor 并行编排、红线护栏
│   ├── tools/          # 白名单工具集（日志扫描、快照复现、只读 SQL、GET 探针、哨兵、病历库）
│   ├── llm/            # OpenAI 兼容调用引擎、校验器、规则引擎与调用留档
│   ├── codeagent/      # 沙箱工作区、AST 静态安全审计、受限编辑应用器、重叠窗对拍、强 Bug 准入
│   ├── evals/          # 离线判例夹具（fixtures/）与回放日志（journals/）
│   ├── registry.py     # 采集器元数据单一事实源（端点、代理、表节奏、技能路径）
│   └── cli.py          # 命令行统一入口
├── patient/
│   ├── skills/         # 15 个数据源技能 + kernel 数据层 + tp-collect 排障 + tp-console 控制台
│   ├── tools/daily.sh  # 每日采集与控制台生成编排脚本
│   ├── config.json     # 监控海峡、港口、品种、国别与哨兵规则配置
│   └── docs/           # 控制台口径说明与上游接口参考手册
├── scripts/            # Release 快照（snapshot.sh）、密钥拆分（split-env.sh）与远端同步（sync-secrets.sh）
├── .github/workflows/  # CI 校验（ci.yml）与每日采集自愈流水线（daily.yml）
├── compose.yaml        # agent（只读沙箱）与 collector（采集）服务编排
└── Makefile            # 常用运行入口封装
```

## 快速开始

### 1. 本地 Docker 运行

前置要求：Docker 与 Docker Compose（宿主机无需安装 Python 依赖）。

```bash
cp .env.example .env
```

按需编辑 `.env`——它是全部密钥与运行配置的唯一真源：

- **诊断模型**：`DEEPSEEK_API_KEY`（任意 OpenAI 兼容模型 Key；留空则以确定性规则模式运行）、`TPA_BASE_URL`、`TPA_MODEL`；如需开启自动改码，配置 `TPA_CODE_AGENT=api` 与 `TPA_CODE_API_KEY`；受限网络环境可配置 `TPA_PROXY`。
- **采集密钥**：`FAS_API_KEY`（于 [api.data.gov](https://api.data.gov/) 免费申请；未配置时回退公共 `DEMO_KEY`，仅适用于小流量增量）。东亚 7 个现役公开数据源均免 API Key。

采集容器读的 `patient/.env` 是**生成物**：`scripts/split-env.sh` 从根目录 `.env` 挑出采集密钥生成它（`make daily` 会自动先执行；也可手动 `make env-split`），不要手工编辑。若根目录 `.env` 缺了 `patient/.env` 里已有的键，脚本会拒绝覆盖，避免误清空。

常用命令：

```bash
make build          # 构建容器镜像
make check          # 环境自检（挂载、数据库、权限、代理、模型模式）
make daily          # 执行每日采集、生成 HTML 控制台与本地库备份（先按根目录 .env 刷新 patient/.env）
make env-split      # 仅重新生成 patient/.env（改完根目录 .env 的采集密钥后可手动执行）
make agent-day      # 执行故障扫描、哨兵巡检、批诊断与病历沉淀（AUTO_REPAIR=1 开启强 Bug 直修）
make watchdog       # 单独运行表级新鲜度与采集链哨兵检查
make casebook       # 查看结构化历史病历并导出 scratch/casebook.md
make secrets-check  # 只读对照根目录 .env 的密钥与 GitHub 两处密钥库（仅名称）
make secrets-sync   # 密钥轮换：把根目录 .env 的密钥一键同步到 GitHub 两处密钥库
```

控制台生成于 `patient/reality_console/index.html`，预览时请**仅伺服产物子目录**（切勿伺服项目根目录，以免暴露 `.env`）：

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory patient/reality_console
# 访问 http://127.0.0.1:8642/
```

### 2. GitHub Actions 自动化运行

仓库内置 `.github/workflows/daily.yml`，支持在 GitHub Actions 上零服务器运行完整闭环：

1. 在仓库 **Settings → Secrets and variables → Actions** 配置密钥：
   - `FAS_API_KEY`（建议）：USDA FAS 个人免费 Key（通过 `X-Api-Key` 请求头传递）。
   - `DEEPSEEK_API_KEY`（可选）：诊断模型 API Key；未配置则使用确定性规则模式。
   - `TPA_CODE_API_KEY`（可选）：Code Agent 模型 Key；配置后在诊断发现强 Bug 时自动触发沙箱修复与四闸校验，通过后自动创建 Draft PR 供人工审核（需在 **Settings → Actions → General → Workflow permissions** 勾选 *Allow GitHub Actions to create and approve pull requests*；未勾选时自动降级为 `.patch` Artifact）。
2. 建议在仓库 **Settings → Branches** 开启 `main` 分支保护，确保一切代码合入均经人工复核。
3. 首次运行可通过 Actions 页面手动触发 `daily` 工作流（或用 `make publish-db` 上传已有库快照至 Release `snapshots`）；如需每日定时自动运行，取消 `.github/workflows/daily.yml` 中 `schedule` 段的注释并推送至默认分支。
4. 运行产物自动归档至：
   - **Actions Artifacts**：HTML 控制台（`console-*`）、诊断报告（`reports-*`）、已脱敏 AI 调用留档（`llm-traces-*`）、待人审补丁（`patches-*`）。
   - **GitHub Release `snapshots`**：每日数据库快照（滚动保留 30 天）、诊断与病历库（`incidents.db`）、可读病历本（`casebook.md`）与控制台归档。

### 3. GitHub Codespaces

在 Codespace 内运行同一套 `make` 命令时，compose 栈照旧（`.devcontainer/` 以 docker-in-docker 补齐 Docker，容器用户 uid 1000 与 compose 一致）。两点与本地不同：

- **密钥库相互独立**：Codespaces 使用的密钥配置在仓库 **Settings → Secrets and variables → Codespaces**，与 Actions 密钥库不共享，需按同样的三个名称再配一遍（`DEEPSEEK_API_KEY`、`TPA_CODE_API_KEY`、`FAS_API_KEY`）。
- **启动自举**：`.devcontainer/bootstrap.sh` 在每次启动时把上述密钥统一同步进根目录 `.env`，再用 `scripts/split-env.sh` 生成 `patient/.env`，随后首建镜像、拉取最新数据库快照并自检；新增或轮换密钥后重启 Codespace 即生效。

### 4. 密钥轮换（以根目录 `.env` 为唯一真源）

GitHub 的 Secret 只写不读，Actions 与 Codespaces 两处密钥库又相互独立，所以密钥只在根目录 `.env` 里维护，GitHub 侧用一条命令镜像过去：

```bash
# 1) 在各提供方作废旧 Key、签发新 Key
# 2) 只改根目录 .env（DEEPSEEK_API_KEY / TPA_CODE_API_KEY / FAS_API_KEY）
make secrets-check   # 可选：只读对照 .env 与 GitHub 两处密钥库（仅名称）
make secrets-sync    # 逐个写入 Actions 与 Codespaces 仓库级密钥库；全程不打印密钥值
# 3) 本地 patient/.env 会在下次 make daily 时自动刷新；已有 Codespace 重启一次；Actions 自下一次运行起使用新值
```

`make secrets-sync` 需要 `gh` 已登录且对仓库有管理密钥的权限；仓库缺省取 `git remote origin`，可用 `SYNC_SECRETS_REPO=OWNER/REPO` 覆盖。

## 文档导航

- [docs/DESIGN.md](docs/DESIGN.md) — 架构设计、安全模型、病历自愈与四闸机制
- [docs/EASTASIA_MIGRATION.md](docs/EASTASIA_MIGRATION.md) — 东亚外贸快源迁移、统一 SQLite 历史档案与 CI 接入说明
- [SECURITY.md](SECURITY.md) — 密钥边界、运行时隔离与漏洞报告
- [patient/docs/README.md](patient/docs/README.md) — 贸易现实控制台功能模块与指标口径
- [patient/docs/接口复现手册.md](patient/docs/接口复现手册.md) — 上游数据源接口参考与手工验证指南

## 开源许可

本项目基于 [MIT License](LICENSE) 开源。
