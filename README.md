# tradepulse

面向全球粮食、海运、能源库存与东亚外贸快源的**贸易流观测平台与 Agent 驱动编排流水线**。

- **在线控制台**（GitHub Pages，每日 UTC 00:23 / 北京时间 08:23 自动更新）：<https://bluearchivedeng-del.github.io/tradepulse/>
- **完整架构与运行全过程文档**：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（三容器隔离边界、LangGraph 编排与双容器执行时序、两阶段语义提取、早触发 Hook、原始错误留档与模块调用地图）

## 核心功能

- **Agent 驱动的智能编排与分发（`src/orchestrator/`）**：基于 LangGraph 先只读观测 21 个采集器的表新鲜度、分片龄期、待提/待标数与近期失败记忆，由 LLM 菜单自选当日需要运行的采集模块（叠加确定性安全护栏与无 Key 自动降级），按 18 个主机组并行派发至隔离沙箱执行，并预留跨 Skill 局部早触发 `PostHook` 供内容整合扩展；支持 `make only ONLY=<采集器>` 定向模式（跳过规划器与护栏，仅跑指定模块及其关联提取）。
- **如实错误留档与自动告警**：采集/提取/Hook 任意环节失败时，全量脱敏落盘原始输出与 traceback 至 `scratch/reports/ERRORS-YYYYMMDD.md`（并写入固定序串行留档 `orchestrate-trace-*.md` 与未恢复失败记忆 `recent_failures.json`），附带零 token 确定性表龄期超期提醒；在 Actions 中由 `scripts/alert_issue.py` 对连续失败 ≥ 3 次、表超期或关键步骤异常自动维护唯一置顶告警 Issue，恢复后自动关闭。
- **贸易数据采集与控制台（`runtime/`）**：零第三方依赖（纯 Python 标准库），采集 18 个公开数据源（IMF PortWatch/TradeNow、USDA PSD/FGIS/ESR、航贸运价、乌克兰主权债、政策新闻哨兵，韩/台/越东亚外贸快源，台股 TWSE 月营收，美国 EIA 石油/天然气周度库存与 STEO 全球供需，以及 IEA OMR / OPEC MOMR 月度石油市场报告），写入 SQLite 并生成移动端适配的 10 节静态 HTML 观测台（`runtime/reality_console/index.html`，`§〇 近期更新动态` 按日持久化展示 AI 跨源盘面速读、Action 汇总 Token 消耗及近 14 日纯 SVG 趋势图）与 `summary.json`。
- **通用公告语义提取与台股备注增量标注（`tp-extract`）**：对 4 条非结构化公告源（韩关税厅旬/月报、越 NSO 快报、IEA OMR 与 OPEC MOMR 月报 → `oil_balance_snapshot` 三机构供需快照）及台股月营收备注（`twse_remarks` → `tw_remark_labels`）执行双容器两阶段物理隔离提取/标注（沙箱缩减或去重筛新 → 主控围栏调用统一 LLM → 沙箱确定性硬守门落库），公告源留痕 `llm_extract_log`、台股按 `(code, remark_hash)` 去重缓存。
- **动态 Skill 检索与只读原子 MCP 底座（`src/skills/`、`src/mcp/`、`src/research/`）**：采用「动态按需加载 Skill（`search_skills` / `load_skill`，内置 10 个跨源研究专题 Skill）+ 固定 6 个粗粒度只读原子 MCP 工具」架构，初始化工具 Schema 保持常数 `O(1)`；支持通过标准 MCP `stdio` 接入外部客户端（Cursor / Claude Desktop）或 `make research` 开展交互式跨源研究，并可选在每日编排收口按需开启 `--with-brief` 生成 `daily-brief.json` 供控制台 `§〇` 展示（默认关闭以节省每日 Token）。
- **跨模块确定性守门（`tp-verify`）**：无网络、无密钥执行表内不变式与跨表对账（含 EIA 库存量级带、库欣 < 商业原油、炼厂开工率、STEO 产需带与原油库存单周 |>15%| 跳变留痕，以及 IEA/OPEC 月报快照量级带、平衡恒等式、证据句命中与三机构平衡分歧度），刷新控制台徽章并收口生成最终控制台与快照。

## 项目结构

```text
.
├── src/                        # LangGraph 技能编排、动态 Skill/MCP 底座与统一 LLM 层
│   ├── orchestrator/           # LangGraph 技能菜单自选并行调度、即时提取、PostHook 与原始错误留档
│   ├── skills/                 # 动态 Skill 自动发现、关键词检索与按需加载引擎（渐进式披露）
│   ├── mcp/                    # 固定 6 个只读原子工具集与纯标准库 MCP JSON-RPC 2.0 stdio 服务端
│   ├── research/               # 只读贸易研究 Agent、每日 AI 盘面速读（brief.py）与 10 个专题研究 Skill
│   ├── tools/                  # 确定性只读观测与轻量失败记忆（freshness / query_db / failure_store）
│   ├── llm/                    # 统一 OpenAI 兼容调用（JSON / Tool Calling）、外部文本围栏（fencing.py）与脱敏留档
│   ├── registry.py             # 21 个现役采集器元数据、节律、主机组与共用表分片单一事实源
│   └── config.py & cli.py      # 配置脱敏与命令行入口（check / orchestrate / mcp / research）
├── runtime/                    # 贸易流观测与采集执行面（纯标准库，支持持续扩展新数据源与技能）
│   ├── skills/                 # 11 个数据源域技能 + 5 个支撑技能（总览见 runtime/skills/README.md）
│   ├── tp/__init__.py          # 技能懒加载装载器（tp.<模块名>）
│   ├── main.py                 # 运维 CLI（backfill / collect / run / backup / status）
│   ├── config.json             # 监控海峡、港口、品种、国别与新闻关键词配置
│   └── tools/skill_runner.py   # 隔离执行沙箱内网 RPC（零模型密钥、白名单采集与硬守门落库）
├── scripts/                    # snapshot.sh（双层 Release 持久化）与 alert_issue.py（连续故障自动 Issue 告警）
├── docs/ARCHITECTURE.md        # 系统架构全景、每日全链路运行过程与模块使用速查地图
├── .github/workflows/          # CI 校验（ci.yml）与每日自动流水线（daily.yml，UTC 00:23 / 北京 08:23）
├── compose.yaml                # 三容器最小权限与物理密钥隔离（orchestrator / skill-runner / verifier）
├── Makefile                    # 核心运维入口
└── tests/                      # 单元测试、编排回归与安全加固回归
```

## 快速开始

前置：Docker 与 Docker Compose（配置项见 [.env.example](.env.example)）。

```bash
cp .env.example .env            # 按需填写 DEEPSEEK_API_KEY（规划与提取共用，留空自动降级）、FAS_API_KEY 与 EIA_API_KEY（免费申请；留空则 eia 采集中性跳过）
make build                      # 构建镜像
make check                      # 环境自检
make restore-db                 # 拉取最新快照（历史按日恢复：make restore-db FORCE=1 DATE=YYYYMMDD）
make daily                      # 双容器 LangGraph 菜单自选采集与即时公告提取（预演：make orchestrate-dry；定向：make only ONLY=eia[,mod2]）
make verify                     # 跨模块确定性守门、控制台生成与本地库备份（无网络、无密钥）
make mcp                        # 启动只读 MCP stdio 服务端（动态 Skill + 6 个固定原子工具）
make research                   # 只读交互式贸易研究（单问：make research Q="问题" SAVE=1；免 Key 检索：make research SEARCH="半导体"）
make test                       # 全量单元测试与安全回归
```

预览静态控制台（仅伺服产物子目录）：

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory runtime/reality_console
```

## 安全与隔离边界

- **三容器物理隔离与最小权限**：均以非 root（`1000:1000`）、`cap_drop: ALL` 运行且不挂载 `docker.sock`；`orchestrator` 持模型密钥且对 `./runtime` 只读并剥离 `FAS_API_KEY` / `EIA_API_KEY`，`skill-runner` 零模型密钥且仅对内网开放白名单 RPC 负责采集与硬守门写库（`EIA_API_KEY` 仅注入 `eia` 子进程，且仅经 `X-Api-Key` 请求头出站），`verifier` 断网无密钥。
- **围栏消毒、只读查询与 XSS 防护**：`src/llm/fencing.py` 统一消毒外部不可信输入（零宽/控制符、同形字、特权标签与伪造轮次）；`src/tools/query_db.py` 仅允许单条只读 SQL；控制台全字段 HTML 转义并附加禁脚本 CSP 头。

## 开源许可

[MIT License](LICENSE)
