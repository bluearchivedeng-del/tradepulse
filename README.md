# tradepulse

面向全球粮食、海运与东亚外贸快源的**贸易流观测平台与 AI 断源诊断 Agent**。

- **在线控制台**（GitHub Pages，每日 UTC 02:33 自动更新）：<https://bluearchivedeng-del.github.io/tradepulse/>
- **完整架构与运行全过程文档**：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（四容器隔离边界、LangGraph 编排与双容器执行时序、两阶段语义提取、早触发 Hook、下游守门/诊断及模块调用地图）

## 核心功能

- **贸易数据采集与控制台（`patient/`）**：零第三方依赖（纯 Python 标准库），定时采集 14 个公开数据源（IMF PortWatch/TradeNow、USDA PSD/FGIS/ESR、航贸运价、乌克兰主权债、政策新闻哨兵，以及韩/台/越东亚外贸快源），写入 SQLite 并生成 9 节静态 HTML 观测台（`patient/reality_console/index.html`）与 `summary.json`。
- **通用公告语义提取（`tp-extract`）**：对 2 条非结构化公告源（韩关税厅旬/月报、越 NSO 快报）执行 HTML→Markdown 表格缩减、零锚定 LLM 盲提与三道硬守门落库，并留痕 `llm_extract_log`。
- **跨模块确定性守门（`tp-verify`）**：无网络、无密钥执行表内不变式与跨表对账，刷新控制台徽章并收口生成最终控制台与快照。
- **AI 断源诊断（`src/`）**：结合采集日志与表新鲜度哨兵感知故障，由 LangGraph 多 Agent 并行执行隔离快照复现、阶梯分级与只读取证，产出 `daily-YYYYMMDD.md` / `ATTENTION-YYYYMMDD.md`（纯诊断，不自动改码）。

## 项目结构

```text
.
├── src/                        # LangGraph 编排、统一 LLM 与只读断源诊断 Agent
│   ├── orchestrator/           # LangGraph 技能菜单自选并行调度、即时提取与跨 Skill PostHook
│   ├── diagnosis/              # LangGraph 五节点诊断图、Supervisor 并行编排与规则短路
│   ├── tools/                  # 只读诊断工具（日志扫描、快照复现、只读 SQL、白名单 GET、哨兵、诊断史）
│   ├── llm/                    # 统一 OpenAI 兼容流式调用、外部文本围栏（fencing.py）与脱敏留档
│   ├── evals/                  # 离线判例夹具与回放评测
│   ├── registry.py             # 14 个现役采集器元数据、节律与主机组单一事实源
│   ├── daily_ops.py & cli.py   # 日常编排、诊断与命令行入口（check / orchestrate / agent-day / replay / incident）
├── patient/                    # 贸易流观测与采集执行面（纯标准库）
│   ├── skills/                 # 8 个数据源域技能 + 5 个支撑技能（总览见 patient/skills/README.md）
│   ├── tp/__init__.py          # 技能懒加载装载器（tp.<模块名>）
│   ├── main.py                 # 运维 CLI（backfill / collect / run / backup / status）
│   ├── config.json             # 监控海峡、港口、品种、国别与哨兵配置
│   └── tools/skill_runner.py   # 隔离执行沙箱内网 RPC（零模型密钥、白名单采集与硬守门落库）
├── scripts/snapshot.sh         # GitHub Release 双层持久化（snapshots 展最新 1 期 / snapshots-archive 草稿留 14 天）
├── docs/ARCHITECTURE.md        # 系统架构全景、每日全链路运行过程与模块使用速查地图
├── .github/workflows/          # CI 校验（ci.yml）与每日自动流水线（daily.yml，UTC 02:33）
├── compose.yaml                # 四容器最小权限与物理密钥隔离（agent / orchestrator / skill-runner / verifier）
├── Makefile                    # 核心运维入口
└── tests/                      # 单元测试与安全加固回归
```

## 快速开始

前置：Docker 与 Docker Compose（配置项见 [.env.example](.env.example)）。

```bash
cp .env.example .env            # 按需填写 DEEPSEEK_API_KEY（诊断与提取共用，留空自动降级）与 FAS_API_KEY
make build                      # 构建镜像
make check                      # 环境自检
make restore-db                 # 拉取最新快照（历史按日恢复：make restore-db FORCE=1 DATE=YYYYMMDD）
make daily                      # 双容器 LangGraph 菜单自选采集与即时公告提取（预演：make orchestrate-dry）
make verify                     # 跨模块确定性守门、控制台生成与本地库备份（无网络、无密钥）
make agent-day                  # 故障扫描、新鲜度哨兵与 LangGraph 并行诊断
make test                       # 全量单测 + 离线判例回放
```

预览静态控制台（仅伺服产物子目录）：

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory patient/reality_console
```

## 安全与隔离边界

- **四容器物理隔离与最小权限**：均以非 root（`1000:1000`）、`cap_drop: ALL` 运行且不挂载 `docker.sock`；`orchestrator` 持模型密钥且对 `./patient` 只读并剥离 `FAS_API_KEY`，`skill-runner` 零模型密钥且仅对内网开放白名单 RPC 负责采集与硬守门写库，`verifier` 断网无密钥，`agent` 全程只读诊断。
- **围栏消毒、只读诊断与 XSS 防护**：`src/llm/fencing.py` 统一消毒外部不可信输入（零宽/控制符、同形字、特权标签与伪造轮次）；`src/` 仅含只读 SQL、白名单 GET；控制台全字段 HTML 转义并附加禁脚本 CSP 头。

## 开源许可

[MIT License](LICENSE)
