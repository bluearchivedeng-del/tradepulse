# tradepulse 系统架构与运行全过程详解

本文档面向开发者与维护者，完整说明 **tradepulse** 的四容器物理隔离架构、每日自动化流水线、LangGraph 技能菜单编排与双容器执行细节、公告两阶段语义提取、下游确定性守门与 AI 只读断源诊断，以及**每个核心模块在什么地方被使用、由谁调用**。

---

## 1. 架构全景与核心设计原则

tradepulse 由**两大业务面**（贸易流观测执行面 `patient/` 与 AI 编排/诊断控制面 `src/`）组成，通过 **4 个最小权限 Docker 容器**实现代码执行、密钥权限、数据库写权与网络访问的物理隔离：

1. **控制面与执行面物理隔离（零 `docker.sock`）**：持模型密钥（`DEEPSEEK_API_KEY`）的容器绝不直接执行采集脚本、绝不写生产库；执行采集脚本和写库的容器绝不接触模型密钥与 GitHub Token，也不暴露宿主机端口。
2. **菜单驱动的智能节律调度 + 确定性护栏兜底**：不再每天盲跑全部 14 个采集器，而是由 LangGraph 先读取实时表新鲜度与发布节律构造菜单，让模型跳过刚更新完的月频/周频政府源；同时叠加不可绕过的确定性护栏与无 Key 自动降级。
3. **两阶段物理隔离语义提取 + 统一外部文本围栏**：公告原文缩减与三道硬守门落库留在无密钥沙箱内，LLM 盲提收敛到主控容器统一经 `src/llm/fencing.py` + `src/llm/provider.py` 调用，防止公告网页脏文本劫持提示词或套取密钥。
4. **局部完成早触发 + 内存缓冲固定序串行落盘**：跨 Skill 联动（`PostHook`）不等 `vietnam` / `koreakcs` 等慢源，所需子集一齐即并发启动；所有并行日志先写入线程安全内存缓存，收口按固定顺序一次性串行渲染完整留档，彻底杜绝日志交替乱序。
5. **`patient/` 零第三方依赖 + 下游断网守门与只读诊断**：`patient/` 严格仅用 Python 标准库；守门与静态控制台生成在完全断网无密钥容器中完成；断源诊断 Agent 只读不改码、不自动修代码。

### 1.1 四容器物理隔离边界（`compose.yaml`）

四个容器共享同一镜像 `tradepulse:latest`，均强制以非 root 用户 `1000:1000`、`cap_drop: ALL`、`no-new-privileges:true`、`tmpfs: /tmp` 运行，且**全部不挂载 `docker.sock`**。

| 容器服务 | 角色定位 | 持有的密钥 / 敏感环境 | 挂载与写权限 | 网络边界 | 入口命令 |
|---|---|---|---|---|---|
| **`orchestrator`** | LangGraph 主控编排与统一 LLM 调用面 | `DEEPSEEK_API_KEY`（来自 `.env`）、一次性 `TPA_RUNNER_TOKEN`；**显式清空 `FAS_API_KEY: ""`** | `./src:ro`、`./patient:ro`（**全程只读**）、`./scratch:rw`（写摘要/运行留档/LLM Trace） | 容器私网调 `http://skill-runner:8765` + 外网调 LLM API | `python3 -m src.cli orchestrate` |
| **`skill-runner`** | 隔离技能执行沙箱与 DB 唯一采集写口 | `FAS_API_KEY`（仅注入 `exportsales` 子进程）、`TPA_DAILY_PROXY`、一次性 `TPA_RUNNER_TOKEN`；**零模型密钥、零 `GH_TOKEN`** | `./patient:ro`、`./patient/data:rw`（写 SQLite）、`./src/llm/fencing.py:ro`（单文件只读，**不挂 `src/`**） | 仅监听容器私网 `8765`，**不暴露宿主机 `ports:`**；出网访问官方数据源 | `python3 tools/skill_runner.py --host 0.0.0.0 --port 8765` |
| **`verifier`** | 确定性守门、静态控制台生成与库备份 | **零密钥**（无 `env_file`） | `./patient:ro`、`./patient/data:rw`、`./patient/reality_console:rw` | **`network_mode: none`（物理断网）** | `verifier.py && reality_console.py && main.py backup` |
| **`agent`** | 只读断源诊断与测试/回放容器 | `DEEPSEEK_API_KEY`（来自 `.env`，可选） | `./src:ro`、`./tests:ro`、`./patient:ro`（**全程只读**）、`./scratch:rw` | 出网做白名单 HTTP 探针与 LLM 诊断调用 | `python3 -m src.cli agent-day` / `pytest` / `replay` |

### 1.2 系统全景架构图

```mermaid
flowchart TD
    subgraph Trigger["触发与调度层"]
        GHA["GitHub Actions daily.yml (UTC 02:33)"]
        MK["本地运维 Makefile (make daily / verify / agent-day)"]
    end

    subgraph ControlPlane["控制面容器 (持模型密钥 · patient 全程只读 :ro)"]
        ORCH["orchestrator 容器\nsrc/orchestrator/* + src/llm/*\n(清空 FAS_API_KEY)"]
        AGENT["agent 容器\nsrc/diagnosis/* + src/tools/*\n(只读取证 · 绝不改码)"]
    end

    subgraph ExecPlane["隔离执行与断网收口容器 (零模型密钥)"]
        RUNNER["skill-runner 容器\npatient/tools/skill_runner.py\n(内网 :8765 · Bearer 鉴权 · 最小子进程环境)"]
        VER["verifier 容器 (network_mode: none)\ntp-verify + tp-console + main.py backup"]
    end

    subgraph Storage["宿主机持久化卷"]
        DB[("patient/data/trade_pulse.db\n(SQLite DELETE 模式)")]
        DLOG["patient/data/logs/daily.log"]
        CONSOLE["patient/reality_console/\nindex.html + summary.json + verify_report.json"]
        SCRATCH["scratch/\nreports/ + llm-traces/ + incidents.db"]
    end

    subgraph External["外部网络与发布目标"]
        LLMAPI["OpenAI 兼容 LLM API\n(DeepSeek 等)"]
        SOURCES["14 个公开贸易/海运/公告官方源"]
        GHREL["GitHub Release (snapshots) & Pages"]
    end

    GHA --> MK
    MK -->|"随机 TPA_RUNNER_TOKEN"| ORCH
    MK -->|"随机 TPA_RUNNER_TOKEN"| RUNNER
    ORCH <-->|"容器私网 HTTP RPC\n/run · /extract/prepare · /extract/commit"| RUNNER
    ORCH -->|"规划菜单 + 公告盲提\n(fencing.py 消毒)"| LLMAPI
    RUNNER -->|"最小白名单子进程抓取"| SOURCES
    RUNNER -->|"采集落库 + 硬守门写入"| DB
    ORCH -.->|"只读查新鲜度/待提数"| DB
    ORCH -->|"摘要/完整留档/LLM Trace"| SCRATCH
    ORCH -->|"标准错误行 tee"| DLOG

    MK --> VER
    VER <-->|"守门校验 & 备份"| DB
    VER -->|"静态页 & 摘要"| CONSOLE

    MK --> AGENT
    AGENT -.->|"只读扫日志/查表/快照复现"| DLOG
    AGENT -.->|"只读 SQL"| DB
    AGENT -->|"只读白名单探针"| SOURCES
    AGENT -->|"诊断推理"| LLMAPI
    AGENT -->|"日报/ATTENTION/incidents.db"| SCRATCH

    DB -->|"scripts/snapshot.sh"| GHREL
    CONSOLE -->|"deploy-pages"| GHREL
```

> **为什么 SQLite 保持默认 `DELETE` 日志模式而不开 WAL？**
> `orchestrator` 和 `agent` 都以只读（`:ro`）挂载 `./patient`。SQLite 在 WAL 模式下要求只读连接也能创建/写入 `-shm` 共享内存文件，在 `:ro` 挂载下会直接报错。因此 `patient/skills/kernel/db.py` 刻意保持默认 `DELETE` 回滚日志模式，并配合 `timeout=30.0` 与 `PRAGMA busy_timeout = 30000` 处理并发读写。

---

## 2. 每日自动化全生命周期（UTC 02:33 → 控制台上线）

每天 UTC `02:33`（北京时间 `10:33`），`.github/workflows/daily.yml` 执行以下完整流水线；本地运维使用 `Makefile` 可逐段复现同一流程：

```mermaid
flowchart LR
    S1["1. 快照恢复\nsnapshot.sh restore\n(拉取库 + incidents.db)"] --> S2["2. 冷启动回填\nsnapshot.sh backfill-changelog\n(仅首跑空表)"]
    S2 --> S3["3. 双容器智能采集与提取\nmake daily\n(orchestrator + skill-runner)"]
    S3 --> S4["4. 断网守门与生成\nmake verify\n(verifier: network_mode=none)"]
    S4 --> S5["5. 断源感知与 AI 诊断\nmake agent-day\n(agent 只读诊断)"]
    S5 --> S6["6. 发布快照与页面\nsnapshot.sh publish\n+ deploy-pages"]
```

### 阶段间的数据与日志衔接契约

1. **恢复 → 采集（`snapshot.sh restore` → `make daily`）**：从 GitHub Release `snapshots` 恢复最新的 `trade_pulse.db` 与 `scratch/incidents.db`；随后 `Makefile` 写入 `===== YYYY-MM-DD HH:MM:SS 本地日常采集开始 =====` 到 `patient/data/logs/daily.log`（作为 `chain_alive()` 采集链存活锚点）。
2. **采集 → 守门（`make daily` → `make verify`）**：`skill-runner` 将新采集数据、公告原文 `text_archive`、提取写入值与 `llm_extract_log` 全部提交到 `trade_pulse.db`；随后 `verifier` 在**零网络、零密钥**环境下对该库做全表不变式核验、渲染静态控制台并生成数据库备份。
3. **采集 → 诊断（`make daily` → `make agent-day`）**：`src/cli.py:cmd_orchestrate` 在编排结束后，把每个失败采集器按标准格式 `[ERROR] <module> 采集失败,跳过: <摘要>` 输出到 stdout，由 `Makefile` 的 `tee -a patient/data/logs/daily.log` 同步落入 `daily.log`。`make agent-day` 启动后，通过 `read_log.scan` 扫出当日失败模块，再叠加 `freshness.watchdog_incidents()` 的表龄期哨兵，统一送入 LangGraph 诊断 Supervisor。
4. **产物分流（公开 vs 短期私密留档）**：
   - **公开 Release `snapshots` & GitHub Pages**：仅发布数据库快照、控制台静态产物与脱敏诊断史（`incidents.db`）。
   - **短期 Actions Artifact（不进公开 Release）**：`scratch/reports/`（30 天，含 `orchestrate-*.md`、`orchestrate-trace-*.md`、`daily-*.md`、`ATTENTION-*.md`）与 `scratch/llm-traces/`（30 天，已脱敏的每次真实 LLM 调用完整 Prompt/Response）。

---

## 3. LangGraph 双容器编排全过程详解（`make daily`）

执行 `make daily`（或别名 `make orchestrate`）时，系统严格按以下 7 个阶段流转：

### 3.1 LangGraph 状态图拓扑（`src/orchestrator/graph.py`）

```mermaid
flowchart TD
    START(("START")) --> OBS["1. observe_context\n只读查库新鲜度/分片/待提数/近期报错\n读 SKILL.md 与 WASDE 日历\n构造 14 项 SkillMenuItem"]
    OBS --> SEL["2. select_skills\nLLM 菜单自选 (fencing.py 消毒)\n+ JSON 校验重试\n+ 确定性安全护栏 apply_guardrails\n(无 Key/故障自动降级 deterministic_plan)"]

    SEL -->|"--dry-run 或空选集"| SUM["6. step_summarize\n内存缓存按固定序串行落盘\norchestrate-YYYYMMDD.md\norchestrate-trace-YYYYMMDD-HHMMSS.md"]
    SEL -->|"LangGraph Send 按主机组并发扇出\n(最多 11 采集通道 + N 个存量补提通道)"| LANE["3. run_lane (并发多实例)\n· 同主机组内串行调 skill-runner /run\n· 公告源成功即触发两阶段 tp-extract\n· 每完成 1 个模块立即 notify 协调器"]

    LANE -.->|"子集一齐即后台并发启动\n⚡ 不等待慢源 (vietnam/koreakcs)"| EARLY["4. 局部早触发 PostHook\n(_ReactiveHookCoordinator)\n用 SKILL_OUTPUT_FENCE 隔离输出"]
    LANE --> HOOKS["5. run_post_hooks\n等待全部已早触发 Hook 完成\n未满足依赖者记 SKIP"]
    EARLY -.-> HOOKS
    HOOKS --> SUM
    SUM --> END(("END"))
```

### 3.2 双容器 RPC、两阶段提取与早触发时序图

```mermaid
sequenceDiagram
    autonumber
    participant Make as Makefile (宿主机)
    participant Orch as orchestrator 容器 (持 LLM Key · patient:ro)
    participant Run as skill-runner 容器 (零 LLM Key · data:rw)
    participant LLM as OpenAI 兼容 LLM API
    participant Src as 官方外部数据源

    Make->>Make: 生成随机 64 位 TPA_RUNNER_TOKEN
    Make->>Run: 启动 skill-runner (等待 /health 200)
    Make->>Orch: 启动 orchestrator (注入同一 Token)

    Note over Orch: Stage 1 & 2: observe_context → select_skills
    Orch->>LLM: 传入脱敏围栏化 <skill_menu> + 日期 + WASDE 日历
    LLM-->>Orch: 返回 JSON {selected, skipped, summary}
    Orch->>Orch: validate_plan_output + apply_guardrails 确定性护栏

    Note over Orch,Run: Stage 3: LangGraph Send 按主机组并发扇出
    par 公告快源通道 (例: koreacustoms)
        Orch->>Run: POST /run {module: "koreacustoms"} (Bearer Token)
        Run->>Src: 最小白名单子进程抓取公告原文
        Src-->>Run: HTML 公告写入 text_archive
        Run-->>Orch: 返回 {ok: true, tail, duration_s}
        Note over Orch,Run: 采集成功即刻原地触发两阶段 tp-extract
        Orch->>Run: POST /extract/prepare {source: "korea_flash"}
        Run-->>Orch: 仅返纯数据 [{item_key, content_hash, meta, reduced_md}] (无 system_prompt)
        Orch->>Orch: 用本地可信 specs.SPECS + fencing.py 编译围栏 Prompt
        Orch->>LLM: src/llm/provider.py 零锚定盲提 JSON
        LLM-->>Orch: 返回 {fields: {value, unit, sign, quote}}
        Orch->>Run: POST /extract/commit {item_key, content_hash, raw_out, ...}
        Run->>Run: 重算 content_hash 防 TOCTOU + 三道硬守门 + 写业务表/审计表
        Run-->>Orch: 返回 {verdict, updates, rejected, evidence}
    and 常规通道 (例: portwatch / freight)
        Orch->>Run: POST /run {module: "portwatch"}
        Run->>Src: 抓取并写入 SQLite
        Run-->>Orch: 返回结果 → notify(_ReactiveHookCoordinator)
        Note over Orch: 若某 PostHook 所需子集已齐，⚡立即后台并发执行，不等慢源
    and 慢源通道 (例: vietnam / koreakcs)
        Orch->>Run: POST /run {module: "vietnam"} (同主机锁内串行)
        Run->>Src: 抓取重表 (约 3-4 分钟)
        Run-->>Orch: 返回结果
    end

    Note over Orch: Stage 5 & 6: run_post_hooks → step_summarize
    Orch->>Orch: 回收全部 PostHook + RunRecorder 按固定主机组序一次性串行写盘
    Orch-->>Make: 输出摘要 + [ERROR] 失败行 (tee 至 daily.log)
    Make->>Run: trap EXIT 自动 stop & rm skill-runner
```

### 3.3 七个阶段关键实现细节

#### 阶段 0：一次性令牌启动与自动退场（`Makefile`）
- 每次 `make daily` 用 `python3 -c 'import secrets; print(secrets.token_hex(32))'` 生成临时 256-bit 随机令牌 `TPA_RUNNER_TOKEN`，仅在该次命令的环境变量中同时传给 `skill-runner` 和 `orchestrator`。
- `skill-runner` 采用 **fail-closed** 策略：未设非空 `TPA_RUNNER_TOKEN` 直接退出码 2 拒启动；每次写/执行请求均用 `hmac.compare_digest` 恒定时间比对 `Authorization: Bearer <token>`，失败返回 `401`，响应一律显式 `Connection: close` 防 HTTP/1.1 Keep-Alive 管道错位。
- `Makefile` 设置 `trap 'docker compose stop skill-runner ...; docker compose rm -f skill-runner ...' EXIT`，配合 `skill_runner.py` 的 `SIGTERM` 优雅关闭处理器，运行结束或中断后沙箱容器秒级销毁。

#### 阶段 1：`observe_context` —— 构造实时 Skill 菜单（`src/orchestrator/menu.py`）
读取 4 类纯只读上下文，为 `src/registry.py` 中声明的 **14 个现役采集器**逐一构造 `SkillMenuItem`：
1. **表新鲜度与分片龄期**：调用 `freshness.collect()`，并按 `TABLE_PARTITIONS` 解析共用物理表（`partner_monthly:TW` 归属 `taiwan`、`partner_monthly:VN` 归属 `vietnam`），避免台/越互遮，计算每模块 `age_days` 与是否 `overdue`。
2. **存量待提公告数**：只读查询 `text_archive LEFT JOIN llm_extract_log`，统计未提取或上次为 `needs_review` 的条数（`pending_extract`）。
3. **近期未恢复故障**：汇总今日 `daily.log` 报错与近 2 天 `incidents.db` 中 `needs_human`/`error` 记录（`failed_recently`）。
4. **技能元信息与官方日历**：读取各目录 `SKILL.md` frontmatter 的 `description` 及 `patient/config.json` 中的 `wasde_release_dates`。

#### 阶段 2：`select_skills` —— 菜单自选、确定性护栏与零 Key 降级（`src/orchestrator/planner.py`）
调度决策采用**「LLM 灵活规划 + 确定性铁律兜底」**双保险：
- **LLM 规划路径**：把紧凑菜单交给 `src/llm/provider.py:call_openai_json`（走 `FAST_MODEL` / `FAST_REASONING_EFFORT`），输入自动经 `render_sections()` + `fencing.py` 消毒；输出经 `validate_plan_output` 校验（要求 14 个模块**不重不漏**全部归入 `selected` 或 `skipped`，且不可编造未知模块），校验失败自动携带错误反馈重试。
- **确定性安全护栏（`apply_guardrails`）**：即便模型误跳过以下任一模块，护栏会强制拉回并记录覆写原因：
  - 所有 `cadence == "daily"` 的日频核心源（`portwatch`、`ukrbonds`、`freight`、`newswatch`）；
  - `overdue == True`（空表或超新鲜度上限）的源；
  - `failed_recently == True`（近期存在故障需重跑核验）的源；
  - `usda` 命中 WASDE 发布窗（发布后 0–2 天内且尚未入库）；
  - `koreakcs` 在每年 2–3 月逢周一或 15 日的年度修订回刷窗。
- **无 Key / 异常自动降级（`deterministic_plan`）**：`--no-llm-plan`、未配置 `DEEPSEEK_API_KEY` 或 LLM 请求失败时，无缝切换 0-token 确定性节律规则（按日/周/旬/月发布窗跳过刚更新完的源），绝不阻塞采集。
- **存量待提补跑（`extract_only`）**：若某公告源（`koreacustoms` 或 `vnfast`）当期被跳过采集，但库里仍有未提取公告（`pending_extract > 0`），自动生成独立的 `extract:<source>` 通道仅补跑语义提取。

#### 阶段 3：`Send("run_lane")` —— 11 个主机组并发调度（`src/registry.py`）
为防止同站点并发触发限流（如 ArcGIS 429、台/越政府站封禁），14 个采集器按源站归并为 **11 个主机组**——**组间全并发，组内严格串行**（且 `skill-runner` 服务端也按主机组加 `threading.Lock` 二次兜底）：

| 主机组 (`host_group`) | 包含模块（组内串行） | 节律 | 特殊能力 / 隔离策略 |
|---|---|---|---|
| `portwatch+tradenow` | `portwatch` → `tradenow` | 日频 / 月频 | 共享 `services9.arcgis.com` |
| `usda` | `usda` | 月频 | 遵循 `wasde_release_dates` 发布窗 |
| `context` | `context` | 周频 | USDA FGIS 周一发布 |
| `exportsales` | `exportsales` | 周频 | **唯一在沙箱子进程注入 `FAS_API_KEY` 的模块**（仅经 `X-Api-Key` 请求头传递） |
| `ukrbonds` | `ukrbonds` | 日频 | 入口硬编码为 `run_onvista`；直连失败自动走代理补跑 |
| `freight` | `freight` | 日频 | 新浪财经五指数 |
| `newswatch` | `newswatch` | 日频 | Google News RSS；直连失败自动走代理补跑 |
| `koreacustoms` | `koreacustoms` | 旬频 | 采集成功即触发 `tp-extract(korea_flash)` |
| `koreakcs` | `koreakcs` | 月频 | 重采集器（超时 900s）；2–3 月逢周一/15 日修订回刷 |
| `taiwan` | `taiwan` → `taiwanitem` | 月频 / 月频 | 共享 `mof.gov.tw`；直连失败自动走代理补跑 |
| `vietnam` | `vietnam` → `vnfast` | 月频 / 月频 | 共享 `nso.gov.vn`（重采集器超时 600s）；`vnfast` 成功即触发 `tp-extract(vnfast)` |

#### 阶段 4：沙箱执行 `/run`（`patient/tools/skill_runner.py`）
- 仅放行 `tp._COLLECTORS` 白名单中的模块名；入口函数名由服务端 `_ENTRIES` 硬编码，绝不接受客户端传入任意函数或命令。
- 子进程环境经 `build_collector_env()` 清洗为最小白名单（`HOME=/tmp`、`PATH`、`TZ` 等基础项），**绝不传入 `TPA_RUNNER_TOKEN` 或任何 LLM 密钥**；仅 `exportsales` 注入 `FAS_API_KEY`；仅直连失败且命中 `_NEED_PROXY` 且配了 `TPA_DAILY_PROXY` 时，才带代理环境变量补跑一次。
- 退出码为 0 但日志出现 `拉取失败` / `解析失败` / `[error]` / `traceback` 等静默异常标记时，也会判定为 `ok=False` 并上报 `silent_failure`。

#### 阶段 5：两阶段物理隔离语义提取（`executor.py` ↔ `skill_runner.py` ↔ `tp-extract`）
当 `koreacustoms`（对应 `korea_flash`）或 `vnfast`（对应 `vnfast`）采集成功（或命中 `extract_only` 通道）时，**不等其他采集器**，在当前通道内立即执行三步闭环：
1. **阶段 A — `POST /extract/prepare`（沙箱）**：`skill-runner` 读取 `text_archive`，调用 `tp-extract/reduce.py` 将冗长 HTML 公告缩减为紧凑 Markdown 表格并计算 `content_hash`，筛出未提取或哈希已变的条目，**仅返回不可信纯数据**（`item_key`, `content_hash`, `meta`, `reduced_md`），**绝不下发 `system_prompt`**（防止沙箱被攻破后反向篡改主控 Prompt）。
2. **阶段 B — 主控盲提（`orchestrator`）**：主控加载本地只读挂载的 `specs.SPECS[source]` 和 `engine.build_prompt()`，通过 `META_FENCE` 和 `ANNOUNCEMENT_FENCE`（来自 `src/llm/fencing.py`）对公告文本与元信息执行兼容归一、隐形字符剥除、特权标签与伪造轮次中和，再经统一 `src/llm/provider.py:call_openai_json` 流式调用模型盲提（禁止模型心算换算或拼负号，强制返回原生值 + 单位枚举 + 方向枚举 + 逐字引文）。
3. **阶段 C — `POST /extract/commit`（沙箱）**：`skill-runner` 先从 DB 重读原文并**重算 `content_hash` 比对防 TOCTOU 竞态**（不一致返回 `409 Conflict`），随后执行 `tp-extract/engine.py` 的**三道确定性硬守门**：
   - ① Schema / 数值量级 / 单位线索校验（防 100 倍单位错乱与越界幻觉）；
   - ② 逐字引文锚定 + 词边界无符号原值匹配 + 正负号一致性校验；
   - ③ 源级业务不变式校验（不通过则拒写并标 `needs_review`）。
   全部通过后写入业务表、`llm_extract_log` 审计表及控制台徽章镜像表。

#### 阶段 6：局部完成早触发跨 Skill `PostHook`（`_ReactiveHookCoordinator`）
- 任何业务方可通过 `src/orchestrator/graph.py:register_post_hook(PostHook(name, requires, description, handler))` 注册跨 Skill 联动分析（例如「某两个源一完成就喂给 LLM 做交叉研判」）。
- 每当任意一个 `run_lane` 完成某个模块，立即调用 `coordinator.notify(result, loop)`；只要某个 `PostHook` 声明的 `requires` 全部完成（默认要求全成功），**即使此刻还有慢源在运行**，也立即在后台线程并发启动该 Hook，并标记 `early_triggered=True`。
- 传给 Hook 的 `context["fenced_tails"]` 已自动经 `SKILL_OUTPUT_FENCE`（`src/llm/fencing.py`）围栏消毒，Hook 内部如需调 LLM 可安全使用。

#### 阶段 7：内存缓冲与固定序串行完整留档（`src/orchestrator/runlog.py`）
为解决「并发采集 + 早触发 Hook」导致日志交错难以阅读的问题：
- **并发期间只写内存**：`RunRecorder` 用线程锁同步收集每一阶段的输入、输出、相对时间偏移（`+t_start → +t_end`）、字符吞吐、Token 吞吐、逐篇提取结果与 Hook 明细，**并发期间不向留档文件写任何一行**。
- **收口一次性固定序串行落盘**：在 `step_summarize` 节点，按固定顺序（`HOST_GROUPS` 定义序 → `extract_only` 字典序 → `PostHook` 注册序）一次性渲染并写入两份脱敏文档：
  1. **简洁摘要** `scratch/reports/orchestrate-YYYYMMDD.md`（同步输出到终端）；
  2. **完整运行留档** `scratch/reports/orchestrate-trace-YYYYMMDD-HHMMSS.md`，含 7 节完整可复盘信息：
     - `§0` 运行总览与吞吐统计（总墙钟、累计耗时、并发加速比、字符吞吐、提取统计、规划/提取分项 Token）
     - `§1` 主 Agent 输入（14 项菜单表 + 喂给规划模型的原始 JSON）
     - `§2` 主 Agent 决策输出（护栏前模型原始 JSON + 最终跳过清单 + 护栏拉回记录）
     - `§3` 并发执行时间线总览（按真实启动时间排序，一眼看清并行重叠与 ⚡早触发）
     - `§4` 各采集通道完整记录（按固定主机组序串行展开，含采集输出与逐篇 `tp-extract` 裁决表）
     - `§5` 跨 Skill `PostHook` 完整记录（按注册序串行展开）
     - `§6` 待诊断故障汇总

---

## 4. 下游闭环：断网守门、控制台生成与 AI 只读断源诊断

### 4.1 断网确定性守门与静态控制台（`make verify` → `verifier` 容器）

`verifier` 容器运行在 `network_mode: none` 且无任何密钥，串行完成三步收口：

1. **跨模块确定性守门（`patient/skills/tp-verify/verifier.py`）**：
   - `korea_flash`：校验 `balance ≈ exp − imp`（±150M）、同月 `P1 ≤ P2 ≤ M` 单调性、`M` 段初值↔终值漂移 >10%；
   - `taiwan`：对账 `partner_monthly` 与 `tw_item` Total（±1%），同步镜像到 `tw_verify`；
   - `vietnam`：校验 `vn_fast_monthly` 表内 `exp != imp` 与单月量级带，并对账 `vn_fast` ↔ E01/E02 双边终值（±3%）；
   - `korea_cross`：对账 `korea_flash(M, final)` ↔ `Σkcs_item lvl3` 比率中位带（±2pp）及半导体 ↔ `44300`（±5%）；
   - `freight`：标记 BDI 单日环比 `|>15%|` 异常跳变。
   - 产物写入 `cross_verify` 表（含 `korea_verify` / `tw_verify` 徽章镜像）及 `patient/reality_console/verify_report.json`。
2. **静态控制台生成（`patient/skills/tp-console/reality_console.py`）**：
   - 渲染 9 节静态观测台 `patient/reality_console/index.html`、SVG 趋势图、导出 CSV 与结构化摘要 `summary.json`。
   - 全字段强制 HTML 转义、外链仅放行 `http/https`、内置禁脚本 CSP 响应头 meta。
3. **本地库备份（`patient/main.py backup`）**：执行 SQLite 在线备份 API 到 `patient/data/backup/`。

### 4.2 AI 只读断源诊断（`make agent-day` → `agent` 容器）

`src/daily_ops.py:run_agent_day` 汇聚两类故障源（`read_log.scan` 扫今日 `daily.log` + `freshness.watchdog_incidents` 表新鲜度哨兵），去重后送入两级 LangGraph 诊断图（`src/diagnosis/graph.py`）：

```mermaid
flowchart TD
    IN["故障事件列表\n(daily.log 报错 + 新鲜度哨兵)"] --> SUP["外层 Supervisor (build_supervisor)\nLangGraph Send 并发扇出"]

    subgraph Worker["内层五节点单事件诊断图 (build_graph · 只读)"]
        W1["1. ingest\n读 Runbook / 历史\n停采或规则命中直接短路"] -->|"正常入图"| W2["2. step_reproduce\n快照隔离复现 (run_one)\n瞬时自愈 → 0-token 结案"]
        W1 -->|"规则短路"| W5
        W2 -->|"复现仍失败"| W3["3. classify\nLLM 阶梯分级\nT_transient / A_endpoint / B_config\nC_parser / D_data / E_dead"]
        W2 -->|"瞬时自愈"| W5
        W3 --> W4["4. investigate (循环取证)\n调用白名单只读工具\nquery_db / http_probe / read_runbook"]
        W4 -->|"继续取证"| W4
        W4 -->|"证据充足/步数上限"| W5["5. step_report\n写 incidents.db 诊断史\n生成单事件结论"]
    end

    SUP --> W1
    W5 --> AGG["step_aggregate\n_correlate 跨事件关联\n(同上游限流 / 多源瞬时抖动 / 同假设共因)"]
    AGG --> OUT["产出 scratch/reports/\ndaily-YYYYMMDD.md\nATTENTION-YYYYMMDD.md"]
```

> **只读边界承诺**：诊断 Agent 绝不起草补丁、绝不改代码或配置；当检测到 `daily.log` 断链（`chain_alive() == False`）、`needs_human` / `blind_spot` / `error` 或 7 日内复发超阈值时，统一升级写入 `ATTENTION-YYYYMMDD.md` 提醒人工介入。

---

## 5. 核心模块「在哪里使用 / 谁调用谁」速查地图

本节回答「每个文件究竟在系统哪里被用到」。

### 5.1 公共基础设施与安全防线（`src/` 核心）

| 模块 | 核心职责 | 在哪里使用（全部调用方） |
|---|---|---|
| `src/llm/fencing.py` | 外部不可信文本围栏与消毒（纯标准库、占有量词线性正则、保留脚注数字如 `457¹` 防 NFKC 串改、剥除零宽/双向/标签字符、不动点防嵌套标签逃逸、中和伪造轮次） | **共 3 处生产入口共用**：<br>1. `src/llm/provider.py:render_sections()` —— 保护所有经过统一引擎的 Prompt（含编排规划 `<skill_menu>` 与断源诊断日志/SQL/HTTP 证据）；<br>2. `patient/skills/tp-extract/engine.py`（通过单文件 `:ro` 挂载加载）—— `META_FENCE` / `ANNOUNCEMENT_FENCE` 围栏化韩/越官方公告原文，并在引文核验中做统一字符归一；<br>3. `src/orchestrator/graph.py` —— `SKILL_OUTPUT_FENCE` 围栏化传给跨 Skill `PostHook` 的采集器尾部输出。 |
| `src/llm/provider.py` | 统一 OpenAI 兼容 JSON 调用引擎（SSE 流式保活、Schema 校验自愈重试、Token 记账、自动脱敏留档） | **共 3 处全部真实 LLM 调用均收口于此**：<br>1. `src/orchestrator/planner.py`（`select_skills` 技能菜单规划）；<br>2. `src/orchestrator/executor.py`（`tp-extract` 公告两阶段提取盲提）；<br>3. `src/diagnosis/models.py`（`DeepSeekLLM` 驱动断源诊断 `classify` / `investigate`）。 |
| `src/llm/trace.py` | 线程安全追加脱敏的每次 LLM 调用完整 Prompt/Response 到 `scratch/llm-traces/llm-<tag>-YYYYMMDD.md` | 由 `src/llm/provider.py:call_openai_json()` 自动调用（当 `TPA_LLM_TRACE=1` 时生效）；标签由 `src/daily_ops.py:default_trace_tag()` 设定（`daily` / `orchestrate`）。 |
| `src/config.py` | 路径、模型/代理配置、统一密钥脱敏 `redact_secrets()`（覆盖 API Key / FAS Key / Runner Token / GH Token / 代理口令 / Bearer / `sk-*`）、Markdown 动态围栏 `md_fence()` | 全仓库 `src/` 共用（`cli.py`、`daily_ops.py`、`orchestrator/*`、`diagnosis/*`、`llm/*`、`tools/*`）。 |
| `src/registry.py` | **14 个现役采集器与 17 个停采档案的单一事实源**（端点、代理需求、表新鲜度、主机组、节律、发布提示、提取源、FAS Key 需求） | 被 7 大模块消费：`orchestrator/menu.py`、`orchestrator/executor.py`、`orchestrator/graph.py`、`orchestrator/runlog.py`、`tools/freshness.py`、`tools/http_probe.py`、`tools/run_one.py`、`tools/read_log.py`、`diagnosis/graph.py`；并由 `tests/test_registry.py` 校验与 `patient/` 侧完全同步。 |

### 5.2 LangGraph 编排层（`src/orchestrator/`）

| 模块 | 核心职责 | 在哪里使用（调用关系） |
|---|---|---|
| `src/orchestrator/schema.py` | `SkillMenuItem`、`PlanDecision`、`SkillRunResult`、`PostHook`、`OrchestratorState` 数据契约与 `validate_plan_output` | `orchestrator/` 内其余 5 个模块共用。 |
| `src/orchestrator/menu.py` | 只读采集 14 项菜单上下文（新鲜度、分片表、待提公告、近期报错、`SKILL.md`、WASDE 日历） | 由 `graph.py:node_observe` 调用；`format_menu_for_llm` 由 `planner.py` 调用。 |
| `src/orchestrator/planner.py` | LLM 菜单规划 + `apply_guardrails` 确定性护栏 + `deterministic_plan` 降级 | 由 `graph.py:node_select` 调用。 |
| `src/orchestrator/executor.py` | `RemoteSkillRunner` 内网 RPC 客户端（`/health`、`/run`、两阶段 `extract_source`） | 由 `graph.py:_resolve_backend` 自动实例化并在 `run_lane` 中调用。 |
| `src/orchestrator/runlog.py` | `RunRecorder` 内存缓冲器、固定序排序 `canonical_lane_order`、摘要与完整留档渲染器 | 由 `graph.py` 在所有节点及 `_ReactiveHookCoordinator` 中写入，收口 `step_summarize` 一次性落盘。 |
| `src/orchestrator/graph.py` | 组装 LangGraph 编排图、`_ReactiveHookCoordinator` 局部早触发协调器、`register_post_hook` 插槽、`run_orchestrator` 同步入口 | 由 `src/cli.py:cmd_orchestrate`（即 `make daily` / `make orchestrate-dry`）调用。 |

### 5.3 隔离执行面与贸易观测（`patient/`）

| 模块 / 目录 | 核心职责 | 在哪里使用（调用关系） |
|---|---|---|
| `patient/tools/skill_runner.py` | 隔离沙箱 HTTP RPC 服务端（纯标准库、fail-closed Bearer 鉴权、白名单最小子进程采集、同主机锁、两阶段提取 prepare/commit） | 运行在 `skill-runner` 容器中，仅接受 `orchestrator` 容器的 `RemoteSkillRunner` 内网调用。 |
| `patient/tp/__init__.py` | 懒加载桥接层，把 8 个 `src-*` 目录下的 14 个采集器统一暴露为 `tp.<装载名>` 及 `tp._COLLECTORS` 白名单 | 被 `skill_runner.py`、`patient/main.py`、`src/tools/run_one.py`、`tp-collect/scripts/run_one.py` 统一加载。 |
| `patient/skills/kernel/` | `db.py`（SQLite 建表/连接）、`net.py`（纯标准库 HTTP）、`parse.py` & `biffread.py`（HTML/ODS/BIFF8 解析） | 所有 `src-*` 采集器、`skill_runner.py`、`tp-extract`、`tp-verify`、`tp-console` 共用。 |
| `patient/skills/src-*`（8 目录 / 14 采集器） | 具体官方数据源拉取与增量落库，每目录含 `SKILL.md` | 由 `skill-runner` 的 `_COLLECT_ADAPTER` 子进程按需调用；诊断复现时由 `src/tools/run_one.py` 在隔离快照库上单跑。 |
| `patient/skills/tp-extract/` | `reduce.py`（HTML→MD 缩减）、`specs.py`（声明式 `SourceSpec`）、`engine.py`（围栏 Prompt 编译 + 三道硬守门）、`runner.py`（写审计/徽章镜像与离线导出 `--export-audit`） | 在双容器模式下协同工作：`skill-runner` 调 `reduce.py` / `specs.py` / `engine.py`（守门） / `runner.py`（留痕）；`orchestrator` 只读加载 `specs.py` / `engine.py`（仅编译 Prompt）。 |
| `patient/skills/tp-verify/verifier.py` | 跨模块表内/跨表确定性不变式守门 | 在 `verifier` 容器内由 `make verify` 调用。 |
| `patient/skills/tp-console/` | 9 节静态观测台 HTML、SVG 图表、CSV、`summary.json` 生成器与中韩字典 | 在 `verifier` 容器内由 `make verify` 调用；产物由 `scripts/snapshot.sh` 暂存并部署到 GitHub Pages。 |
| `patient/main.py` | 手工维护 CLI（`backfill` / `collect` / `run` / `backup` / `status`） | `backup` 子命令在 `make verify` 收口阶段调用；其余供人工回填与排查。 |

### 5.4 断源诊断、只读工具与评测（`src/diagnosis/`、`src/tools/`、`src/evals/`）

| 模块 | 核心职责 | 在哪里使用（调用关系） |
|---|---|---|
| `src/cli.py` | 统一命令行入口（`check` / `orchestrate` / `agent-day` / `replay` / `incident`） | `Makefile`、`compose.yaml` 各容器默认 `command` 及人工运维调用。 |
| `src/daily_ops.py` | 日常诊断流水线（日志扫描 + 哨兵 → 并行 Supervisor → 断链与 7 日复发检测 → 日报/ATTENTION） | 由 `src/cli.py` 的 `agent-day` 子命令调用（即 `make agent-day`）。 |
| `src/diagnosis/*` | `graph.py`（单事件五节点图 + 并行 Supervisor）、`nodes.py`、`rules.py`（规则短路）、`prompts.py`、`models.py`（Mock/DeepSeek）、`schema.py` | 由 `src/daily_ops.py`、`src/cli.py:cmd_incident` 及 `src/evals/runner.py`（判例回放）调用。 |
| `src/tools/*` | 7 个只读工具：`freshness.py`（表新鲜度与断链哨兵）、`read_log.py`（扫 `daily.log`）、`run_one.py`（快照隔离单跑复现）、`query_db.py`（只读 SQLite）、`http_probe.py`（白名单域名禁重定向探针）、`read_runbook.py`（读 `collectors.md`/`SKILL.md`）、`incident_store.py`（读写 `scratch/incidents.db` 诊断史） | 供 `diagnosis/nodes.py` 取证、`daily_ops.py` 感知故障，以及 `orchestrator/menu.py` 只读观测新鲜度与待提数。 |
| `src/evals/*` | 7 个离线真实历史故障判例夹具与回放评分器 | 由 `python3 -m src.cli replay`（含在 `make test` 中）执行回归校验。 |
| `scripts/snapshot.sh` | GitHub Release 双层持久化（`snapshots` 仅保留最新 1 期 / `snapshots-archive` 草稿留 14 天）、控制台暂存与冷启动日志回填 | 由 `.github/workflows/daily.yml` 与 `make restore-db` 调用。 |

---

## 6. 数据、日志与留档产物速查

| 产物路径 | 写入容器 / 模块 | 主要消费者 | 持久化去向 |
|---|---|---|---|
| `patient/data/trade_pulse.db` | `skill-runner`（采集/提取）与 `verifier`（守门） | `orchestrator`（只读）、`verifier`、`agent`（只读） | 发布至 Release `snapshots`（**绝不提交 Git**） |
| `patient/data/logs/daily.log` | `Makefile` `make daily`（重定向 `orchestrator` 输出） | `agent` 容器 `read_log.scan` 与 `freshness.chain_alive` | 本地运行日志（忽略进 Git） |
| `patient/reality_console/*` | `verifier` 容器（`tp-verify` + `tp-console`） | GitHub Pages 静态站点 & 本地预览 | 上传 Pages Artifact 并部署在线站点 |
| `scratch/reports/orchestrate-YYYYMMDD.md` | `orchestrator` 容器 `runlog.py` | 运维快览当日选单、执行与跳过结果 | Actions `reports-*` Artifact（30 天） |
| `scratch/reports/orchestrate-trace-YYYYMMDD-HHMMSS.md` | `orchestrator` 容器 `runlog.py`（固定序串行） | 完整复盘主 Agent 输入/决策/吞吐/时间线/逐篇提取/Hook | Actions `reports-*` Artifact（30 天） |
| `scratch/reports/daily-YYYYMMDD.md` & `ATTENTION-YYYYMMDD.md` | `agent` 容器 `daily_ops.py` | 每日故障汇总、人工告警、写入 GitHub Step Summary | Actions `reports-*` Artifact（30 天） |
| `scratch/llm-traces/llm-<tag>-YYYYMMDD.md` | `orchestrator` / `agent` 容器 `src/llm/trace.py` | 核查每次真实 LLM 调用的完整 Prompt 与原始回复（已脱敏） | Actions `llm-traces-*` Artifact（30 天，不公开） |
| `scratch/incidents.db` | `agent` 容器 `incident_store.py` | 24h 去重、7 日复发升级、编排菜单 `failed_recently` | 随快照打包至 Release `snapshots` |

---

## 7. 常用运维命令与扩展指南

### 7.1 常用运维速查

```bash
make build                      # 构建 tradepulse:latest 镜像
make check                      # 检查挂载、只读库、写权限、代理与 LLM 模式
make orchestrate-dry            # 预演当日 LangGraph 菜单决策（不启沙箱、不触网、不写库）
make orchestrate-dry DATE=2026-12-08  # 指定日期预演菜单决策
make daily                      # 启动双容器执行智能采集 + 即时公告提取（别名 make orchestrate）
make verify                     # 断网无密钥守门 + 静态控制台生成 + 本地库备份
make agent-day                  # 故障扫描 + 新鲜度哨兵 + LangGraph 并行断源诊断
make test                       # 容器内运行全部单元测试 + 7 例离线判例回放
make restore-db                 # 从 Release 恢复最新库（指定日期：FORCE=1 DATE=YYYYMMDD）
```

### 7.2 扩展点 1：新增或调整采集器

新增/修改采集器时须保持 **4 处同步**（`tests/test_registry.py` 会自动核验）：
1. `patient/skills/src-<域>/` 下实现采集器与对应 `SKILL.md`（纯标准库），并在 `patient/tp/__init__.py` 注册装载名；
2. `src/registry.py` 的 `COLLECTORS` 新增 `CollectorSpec`（声明 `cadence`、`release_hint`、`host_group`、`tables`、`extract_source`、`need_fas_key` 等）；
3. `patient/skills/tp-collect/collectors.md` 同步装载名表格（如为退役源则移入 `## 停采档案`）；
4. `patient/config.json` 补充对应配置项（如需要）；若涉及新的主机组、代理需求或超时，同步更新 `patient/tools/skill_runner.py` 的映射常量并运行 `make test`。

### 7.3 扩展点 2：新增公告语义提取源

只需 2 步即可接入完整的「沙箱缩减 → 围栏盲提 → 三道硬守门 → 审计留痕」流水线：
1. 在 `patient/skills/tp-extract/specs.py` 声明一份 `SourceSpec`（指定 `ReduceSpec`、字段 `FieldSpec`、读写钩子与不变式校验）并注册到 `SPECS`；
2. 在 `src/registry.py` 对应采集器的 `CollectorSpec` 中填上 `extract_source="<source名>"`，编排器便会在该采集器完成后自动在通道内即时触发两阶段提取。

### 7.4 扩展点 3：挂载跨 Skill 局部早触发 `PostHook`

当希望在**某几个特定 Skill 刚运行完就立即送给 LLM 做交叉分析**（不等其他慢源）时，可注册一个 `PostHook`：

```python
from src.orchestrator import PostHook, register_post_hook

def my_cross_analysis(results, ctx):
    # ctx["fenced_tails"] 已由 SKILL_OUTPUT_FENCE 消毒并围栏隔离，可直接安全拼入 LLM 输入
    pw_tail = ctx["fenced_tails"]["portwatch"]
    fr_tail = ctx["fenced_tails"]["freight"]
    # ... 调用 src.llm.provider.call_openai_json(...) 进行交叉研判 ...
    return {
        "name": "portwatch_freight_alert",
        "requires": ["portwatch", "freight"],
        "ran": True,
        "ok": True,
        "summary": "海运通行量与运价交叉研判完成",
    }

register_post_hook(PostHook(
    name="portwatch_freight_alert",
    requires=("portwatch", "freight"),
    description="PortWatch 与 Freight 均完成后立即触发海运运价交叉研判",
    handler=my_cross_analysis,
))
```

注册后，只要 `portwatch` 与 `freight` 一齐完成，`_ReactiveHookCoordinator` 会立即在后台并发拉起 `my_cross_analysis`（标记 `⚡早触发`），并将完整结果按注册顺序串行记入 `orchestrate-trace-*.md` 的 `§5`。
