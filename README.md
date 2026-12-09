# tradepulse

面向全球粮食、海运与东亚外贸快源的**贸易流观测平台与 AI 断源诊断 Agent**。

- **在线控制台**（GitHub Pages，每日 UTC 02:33 自动更新）：<https://bluearchivedeng-del.github.io/tradepulse/>

## 核心功能

- **贸易数据采集与控制台（`patient/`）**：零第三方依赖（纯 Python 标准库），定时采集 14 个公开数据源（IMF PortWatch/TradeNow、USDA PSD/FGIS/ESR、航贸运价、乌克兰主权债、政策新闻哨兵，以及韩/台/越东亚外贸快源），写入 SQLite 并生成 9 节静态 HTML 观测台（`patient/reality_console/index.html`）与 `summary.json`。
- **通用公告语义提取（`tp-extract`）**：对 2 条非结构化公告源（韩关税厅旬/月报、越 NSO 快报）执行 HTML→Markdown 表格缩减、零锚定 LLM 盲提与三道硬守门落库，并留痕 `llm_extract_log`。
- **跨模块确定性守门（`tp-verify`）**：无网络、无密钥执行表内不变式与跨表对账，刷新控制台徽章并收口生成最终控制台与快照。
- **AI 断源诊断（`src/`）**：结合采集日志与表新鲜度哨兵感知故障，由 LangGraph 多 Agent 并行执行隔离快照复现、阶梯分级与只读取证，产出 `daily-YYYYMMDD.md` / `ATTENTION-YYYYMMDD.md`（纯诊断，不自动改码）。

## 项目结构

```text
.
├── src/                        # 只读 AI 断源诊断 Agent
│   ├── diagnosis/              # LangGraph 五节点诊断图、Supervisor 并行编排与规则短路
│   ├── tools/                  # 只读诊断工具（日志扫描、快照复现、只读 SQL、白名单 GET、哨兵、诊断史）
│   ├── llm/                    # OpenAI 兼容流式调用与脱敏留档
│   ├── evals/                  # 离线判例夹具与回放评测
│   ├── registry.py             # 14 个现役采集器元数据单一事实源
│   ├── daily_ops.py & cli.py   # 日常诊断编排与命令行入口（check / agent-day / replay / incident）
├── patient/                    # 贸易流观测与采集系统（纯标准库）
│   ├── skills/                 # 8 个数据源域技能 + 5 个支撑技能（总览见 patient/skills/README.md）
│   ├── tp/__init__.py          # 技能懒加载装载器（tp.<模块名>）
│   ├── main.py                 # 采集 CLI（backfill / collect / run / backup / status）
│   ├── config.json             # 监控海峡、港口、品种、国别与哨兵配置
│   └── tools/daily.sh          # 每日采集编排脚本
├── scripts/snapshot.sh         # GitHub Release 双层持久化（snapshots 展最新 1 期 / snapshots-archive 草稿留 14 天）
├── .github/workflows/          # CI 校验（ci.yml）与每日自动流水线（daily.yml，UTC 02:33）
├── compose.yaml                # 四容器最小权限与密钥隔离（agent / collector / extractor / verifier）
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
make daily                      # 每日采集 + 公告语义提取 + 控制台与备份
make verify                     # 跨模块确定性守门 + 控制台徽章刷新与备份
make agent-day                  # 故障扫描、新鲜度哨兵与 LangGraph 并行诊断
make test                       # 全量单测 + 离线判例回放
```

预览静态控制台（仅伺服产物子目录）：

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory patient/reality_console
```

## 安全与隔离边界

- **四容器最小权限**：均以非 root（`1000:1000`）、`cap_drop: ALL` 运行；`collector` 仅持 `FAS_API_KEY` 与代理，`extractor` 仅持 `TPA_LLM_*`，`verifier` 无密钥，`agent` 对 `./patient` 与 `./src` 只读挂载。
- **只读诊断与 XSS 防护**：`src/` 仅含只读 SQL、白名单 GET 与 XML 防注入转义；控制台全字段 HTML 转义并附加禁脚本 CSP 头。

## 开源许可

[MIT License](LICENSE)
