# tradepulse 系统架构与运行全过程详解

本文档面向开发者与维护者，完整说明 **tradepulse** 的三容器物理隔离架构、每日自动化流水线、LangGraph 技能菜单编排与双容器执行细节、公告两阶段语义提取、原始错误记录与表龄期提醒、下游断网确定性守门，以及**每个核心模块在什么地方被使用、由谁调用**。

---

## 1. 架构全景与核心设计原则

tradepulse 由**两大业务面**（贸易流观测执行面 `runtime/` 与 AI 编排控制面 `src/`）组成，通过 **3 个最小权限 Docker 容器**实现代码执行、密钥权限、数据库写权与网络访问的物理隔离：

1. **控制面与执行面物理隔离（零 `docker.sock`）**：持模型密钥（`DEEPSEEK_API_KEY`）的容器绝不直接执行采集脚本、绝不写生产库；执行采集脚本和写库的容器绝不接触模型密钥与 GitHub Token，也不暴露宿主机端口。
2. **菜单驱动的智能节律调度 + 确定性护栏兜底**：不再每天盲跑全部 18 个采集器，而是由 LangGraph 先读取实时表新鲜度与发布节律构造菜单，让模型跳过刚更新完的月频/周频政府源；同时叠加不可绕过的确定性护栏与无 Key 自动降级。
3. **两阶段物理隔离语义提取 + 统一外部文本围栏**：公告原文缩减与三道硬守门落库留在无密钥沙箱内，LLM 盲提收敛到主控容器统一经 `src/llm/fencing.py` + `src/llm/provider.py` 调用，防止公告网页脏文本劫持提示词或套取密钥。
4. **局部完成早触发 + 内存缓冲固定序串行落盘 + 如实错误记录**：跨 Skill 联动（`PostHook`）不等 `vietnam` / `koreakcs` 等慢源，所需子集一齐即并发启动；所有并行日志先写入线程安全内存缓存，收口按固定顺序一次性串行落盘完整留档；失败时直接落盘脱敏原始输出至 `ERRORS-YYYYMMDD.md` 供直接排查。
5. **`runtime/` 零第三方依赖 + 下游断网守门**：`runtime/` 严格仅用 Python 标准库；跨模块对账守门与静态控制台生成在完全断网无密钥容器中完成。

### 1.1 三容器物理隔离边界（`compose.yaml`）

三个容器共享同一镜像 `tradepulse:latest`，均强制以非 root 用户 `1000:1000`、`cap_drop: ALL`、`no-new-privileges:true`、`tmpfs: /tmp` 运行，且**全部不挂载 `docker.sock`**。

| 容器服务 | 角色定位 | 持有的密钥 / 敏感环境 | 挂载与写权限 | 网络边界 | 入口命令 |
|---|---|---|---|---|---|
| **`orchestrator`** | LangGraph 主控编排、统一 LLM 调用与自检/单测容器 | `DEEPSEEK_API_KEY`（来自 `.env`）、一次性 `TPA_RUNNER_TOKEN`；**显式清空 `FAS_API_KEY: ""` / `EIA_API_KEY: ""`** | `./src:ro`、`./tests:ro`、`./scripts:ro`、`./runtime:ro`（**全程只读**）、`./scratch:rw`（写摘要/AI 速读/错误详情/运行留档/LLM Trace/失败记忆） | 容器私网调 `http://skill-runner:8765` + 外网调 LLM API | `python3 -m src.cli orchestrate`（及 `--only` 定向模式 / `check` / `pytest`） |
| **`skill-runner`** | 隔离技能执行沙箱与 DB 唯一采集写口 | `FAS_API_KEY`（仅注入 `exportsales` 子进程）、`EIA_API_KEY`（仅注入 `eia` 子进程）、`TPA_DAILY_PROXY`、一次性 `TPA_RUNNER_TOKEN`；**零模型密钥、零 `GH_TOKEN`** | `./runtime:ro`、`./runtime/data:rw`（写 SQLite）、`./src/llm/fencing.py:ro`（单文件只读，**不挂 `src/`**） | 仅监听容器私网 `8765`，**不暴露宿主机 `ports:`**；出网访问官方数据源 | `python3 tools/skill_runner.py --host 0.0.0.0 --port 8765` |
| **`verifier`** | 确定性守门、静态控制台生成与库备份 | **零密钥**（无 `env_file`） | `./runtime:ro`、`./runtime/data:rw`、`./runtime/reality_console:rw`、`./scratch/reports:ro`（仅只读 `run-usage.json` 与 `daily-brief.json`） | **`network_mode: none`（物理断网）** | `verifier.py && reality_console.py && main.py backup` |

### 1.2 系统全景架构图

```mermaid
flowchart TD
    subgraph Trigger["触发与调度层"]
        GHA["GitHub Actions daily.yml (UTC 00:23)"]
        MK["本地运维 Makefile (make daily / verify / check / test)"]
    end

    subgraph ControlPlane["控制面容器 (持模型密钥 · runtime 全程只读 :ro)"]
        ORCH["orchestrator 容器\nsrc/orchestrator/* + src/llm/* + src/tools/*\n(清空 FAS_API_KEY / EIA_API_KEY)"]
    end

    subgraph ExecPlane["隔离执行与断网收口容器 (零模型密钥)"]
        RUNNER["skill-runner 容器\nruntime/tools/skill_runner.py\n(内网 :8765 · Bearer 鉴权 · 最小子进程环境)"]
        VER["verifier 容器 (network_mode: none)\ntp-verify + tp-console + main.py backup"]
    end

    subgraph Storage["宿主机持久化卷"]
        DB[("runtime/data/trade_pulse.db\n(SQLite DELETE 模式)")]
        DLOG["runtime/data/logs/daily.log"]
        CONSOLE["runtime/reality_console/\nindex.html + summary.json + verify_report.json"]
        SCRATCH["scratch/\nreports/ + llm-traces/ + recent_failures.json"]
    end

    subgraph External["外部网络与发布目标"]
        LLMAPI["OpenAI 兼容 LLM API\n(DeepSeek 等)"]
        SOURCES["18 个公开贸易/海运/公告/能源官方源"]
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
    ORCH -->|"摘要/ERRORS/完整留档/LLM Trace/失败记忆"| SCRATCH
    ORCH -->|"运行输出 tee"| DLOG

    MK --> VER
    VER <-->|"守门校验 & 备份"| DB
    VER -->|"静态页 & 摘要"| CONSOLE

    DB -->|"scripts/snapshot.sh"| GHREL
    CONSOLE -->|"deploy-pages"| GHREL
```

> **为什么 SQLite 保持默认 `DELETE` 日志模式而不开 WAL？**
> `orchestrator` 以只读（`:ro`）挂载 `./runtime`。SQLite 在 WAL 模式下要求只读连接也能创建/写入 `-shm` 共享内存文件，在 `:ro` 挂载下会直接报错。因此 `runtime/skills/kernel/db.py` 刻意保持默认 `DELETE` 回滚日志模式，并配合 `timeout=30.0` 与 `PRAGMA busy_timeout = 30000` 处理并发读写。

---

## 2. 每日自动化全生命周期（UTC 00:23 → 控制台上线）

每天 UTC `00:23`（北京时间 `08:23`），`.github/workflows/daily.yml` 执行以下完整流水线；本地运维使用 `Makefile` 可逐段复现同一流程：

```mermaid
flowchart LR
    S1["1. 快照恢复\nsnapshot.sh restore\n(拉取库 + recent_failures.json)"] --> S2["2. 冷启动回填\nsnapshot.sh backfill-changelog\n(仅首跑空表)"]
    S2 --> S3["3. 双容器智能采集与提取\nmake daily\n(orchestrator + skill-runner)"]
    S3 --> S4["4. 断网守门与生成\nmake verify\n(verifier: network_mode=none)"]
    S4 --> S5["5. 发布快照与页面\nsnapshot.sh publish\n+ deploy-pages"]
```

### 阶段间的数据与产物衔接契约

1. **恢复 → 采集（`snapshot.sh restore` → `make daily`）**：从 GitHub Release `snapshots` 恢复最新的 `trade_pulse.db` 与未恢复失败记忆 `scratch/recent_failures.json`；随后 `Makefile` 写入 `===== YYYY-MM-DD HH:MM:SS 本地日常采集开始 =====` 到 `runtime/data/logs/daily.log`。
2. **采集 → 错误留档与守门（`make daily` → `make verify`）**：
   - `skill-runner` 将新采集数据、公告原文 `text_archive`、提取写入值与 `llm_extract_log` 全部提交到 `trade_pulse.db`；
   - `orchestrator` 收口时更新 `scratch/recent_failures.json`（失败写入/递增，跑通自动清除），按固定序生成 `orchestrate-YYYYMMDD.md` 与完整留档 `orchestrate-trace-YYYYMMDD-HHMMSS.md`，并在存在运行失败或确定性表龄期超期时落盘 `ERRORS-YYYYMMDD.md`；
   - `verifier` 在**零网络、零密钥**环境下对该库做全表不变式核验、渲染静态控制台并生成数据库备份。
3. **产物分流（公开 vs 短期私密留档）**：
   - **公开 Release `snapshots` & GitHub Pages**：发布数据库快照、控制台静态产物与脱敏未恢复失败记忆（`recent_failures.json`）。
   - **短期 Actions Artifact（不进公开 Release）**：`scratch/reports/`（30 天，含 `orchestrate-*.md`、`ERRORS-*.md`、`orchestrate-trace-*.md`）与 `scratch/llm-traces/`（30 天，已脱敏的每次真实 LLM 调用完整 Prompt/Response）。

---

## 3. LangGraph 双容器编排全过程详解（`make daily`）

执行 `make daily`（或别名 `make orchestrate`）时，系统严格按以下阶段（阶段 0–7）流转：

### 3.1 LangGraph 状态图拓扑（`src/orchestrator/graph.py`）

```mermaid
flowchart TD
    START(("START")) --> OBS["1. observe_context\n只读查库新鲜度/分片/待提数/未恢复失败\n读 SKILL.md 与 WASDE/STEO 日历\n构造 18 项 SkillMenuItem"]
    OBS --> SEL["2. select_skills\nLLM 菜单自选 (fencing.py 消毒)\n+ JSON 校验重试\n+ 确定性安全护栏 apply_guardrails\n(无 Key/故障自动降级 deterministic_plan)"]

    SEL -->|"--dry-run 或空选集"| SUM["6. step_summarize\n更新 recent_failures.json + 检查表龄期超期\n内存缓存按固定序串行落盘\norchestrate-YYYYMMDD.md / ERRORS-YYYYMMDD.md\norchestrate-trace-YYYYMMDD-HHMMSS.md"]
    SEL -->|"LangGraph Send 按主机组并发扇出\n(最多 15 采集通道 + N 个存量补提通道)"| LANE["3. run_lane (并发多实例)\n· 同主机组内串行调 skill-runner /run\n· 公告源成功即触发两阶段 tp-extract\n· 每完成 1 个模块立即 notify 协调器"]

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
    participant Orch as orchestrator 容器 (持 LLM Key · runtime:ro)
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
    Orch->>Orch: 回收全部 PostHook + 更新 recent_failures.json + 确定性超期检测 + 固定序落盘
    Orch-->>Make: 输出摘要 + [ERROR] 失败行 (tee 至 daily.log)
    Make->>Run: trap EXIT 自动 stop & rm skill-runner
```

### 3.3 阶段 0–7 关键实现细节

#### 阶段 0：一次性令牌启动与自动退场（`Makefile`）
- 每次 `make daily` 用 `python3 -c 'import secrets; print(secrets.token_hex(32))'` 生成临时 256-bit 随机令牌 `TPA_RUNNER_TOKEN`，仅在该次命令的环境变量中同时传给 `skill-runner` 和 `orchestrator`。
- `skill-runner` 采用 **fail-closed** 策略：未设非空 `TPA_RUNNER_TOKEN` 直接退出码 2 拒启动；每次写/执行请求均用 `hmac.compare_digest` 恒定时间比对 `Authorization: Bearer <token>`，失败返回 `401`，响应一律显式 `Connection: close` 防 HTTP/1.1 Keep-Alive 管道错位。
- `Makefile` 设置 `trap 'docker compose stop skill-runner ...; docker compose rm -f skill-runner ...' EXIT`，配合 `skill_runner.py` 的 `SIGTERM` 优雅关闭处理器，运行结束或中断后沙箱容器秒级销毁。

#### 阶段 1：`observe_context` —— 构造实时 Skill 菜单（`src/orchestrator/menu.py`）
读取 4 类纯只读上下文，为 `src/registry.py` 中声明的 **18 个现役采集器**逐一构造 `SkillMenuItem`：
1. **表新鲜度与分片龄期**：调用 `freshness.collect()`，并按 `TABLE_PARTITIONS` / `TABLE_PARTITION_COLS` 解析共用物理表（`partner_monthly:TW` 归属 `taiwan`、`partner_monthly:VN` 归属 `vietnam`；`oil_balance_snapshot:iea_omr` / `oil_balance_snapshot:opec_momr` 各归本机构），避免同表多源互遮，计算每模块 `age_days` 与是否 `overdue`。
2. **存量待提/待标数**：以各公告源规约的 `list_keys`（提取条目的单一事实源，经只读加载 `tp-extract/specs.py`）逐条对照 `llm_extract_log`，统计未提取、或上次为 `needs_review` 且尚未在当前提示词/规约指纹（`llm_extract_log.spec_fp`）下重提的条数——留档键与审计键可以不同（月报留档 `2026-12`，审计按年份拆为 `2026-12|2026` / `2026-12|2027`），故不能按 `item_key` 等值关联；规约装载失败时退回按留档行口径（与 `/extract/prepare` 同口径：指纹变更才自动重提一次，指纹未变留待人工/强模型复核），以及扫描近 `twse_label.window_months` 期 `tw_revenue_monthly` 与 `tw_remark_labels` 统计尚未缓存的唯一台股月营收新备注条数（`pending_extract`）。
3. **近期未恢复失败**：读取近 3 天 `scratch/recent_failures.json` 中尚未跑通的模块（`failed_recently`）。
4. **技能元信息与官方日历**：读取各目录 `SKILL.md` frontmatter 的 `description` 及 `runtime/config.json` 中的 `wasde_release_dates` 与 `steo_release_dates`。

#### 阶段 2：`select_skills` —— 菜单自选、确定性护栏与零 Key 降级（`src/orchestrator/planner.py`）
调度决策采用**「LLM 灵活规划 + 确定性铁律兜底」**双保险：
- **LLM 规划路径**：把紧凑菜单交给 `src/llm/provider.py:call_openai_json`（走 `FAST_MODEL` / `FAST_REASONING_EFFORT`），输入自动经 `render_sections()` + `fencing.py` 消毒；输出经 `validate_plan_output` 校验（要求 18 个模块**不重不漏**全部归入 `selected` 或 `skipped`，且不可编造未知模块），校验失败自动携带错误反馈重试。
- **确定性安全护栏（`apply_guardrails`）**：即便模型误跳过以下任一模块，护栏会强制拉回并记录覆写原因：
  - 所有 `cadence == "daily"` 的日频核心源（`portwatch`、`ukrbonds`、`freight`、`newswatch`）；
  - `overdue == True`（空表或超新鲜度上限）的源；
  - `failed_recently == True`（近期存在未恢复失败需重跑核验）的源；
  - `usda` 命中 WASDE 发布窗（美东发布日次日 UTC 起 0–2 天内且尚未入库，与控制台 `_wasde_rel_avail` 口径对齐）；
  - `koreakcs` 在每年 2–3 月逢周一或 15 日的年度修订回刷窗；
  - `eia` 命中 STEO 发布窗（`steo_release_dates` 次日 UTC 起 0–2 天内且 `eia_steo_vintage` 最新快照早于可见日）。
- **定向模式（`--only`，`make only ONLY=<模块,…>`）**：跳过 LLM 规划与护栏（`only_plan`），仅执行经 `resolve_only_modules` 白名单校验后的指定模块（未知名称在 CLI 层直接报错退出 2），关联的两阶段提取照常即时触发，收口后自动 `make verify`。
- **无 Key / 异常自动降级（`deterministic_plan`）**：`--no-llm-plan`、未配置 `DEEPSEEK_API_KEY` 或 LLM 请求失败时，无缝切换 0-token 确定性节律规则（按日/周/旬/月发布窗跳过刚更新完的源；`eia` 以「最新一个周五截止周 + 6 天 ≤ 今日」为应到周，周四/周五发布窗内未到或龄期 ≥14 天才选；`iea_omr` / `opec_momr` 期号=发布月，当月期已留档或未到 10 日发布日即跳过），绝不阻塞采集。
- **存量待提补跑（`extract_only`）**：若某语义提取/标注源（`koreacustoms`、`vnfast`、`iea_omr`、`opec_momr` 或 `twse`）当期被跳过采集，但库里仍有未提取公告或近 6 期未标注台股新备注（`pending_extract > 0`），自动生成独立的 `extract:<source>` 通道仅补跑增量提取/标注。

#### 阶段 3：`Send("run_lane")` —— 15 个主机组并发调度（`src/registry.py`）
为防止同站点并发触发限流（如 ArcGIS 429、台/越政府站封禁），18 个采集器按源站归并为 **15 个主机组**——**组间全并发，组内严格串行**（且 `skill-runner` 服务端也按主机组加 `threading.Lock` 二次兜底）：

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
| `twse` | `twse` | 月频 | 台湾证交所 `mopsov.twse.com.tw`（直连，超时 600s，次月 11 日起可得）；落库后即触发 `tp-extract(twse_remarks)` 增量备注标注 |
| `eia` | `eia` | 周频 / 月频 | EIA Open Data API v2 `api.eia.gov`；**唯一在沙箱子进程注入 `EIA_API_KEY` 的模块**（仅经 `X-Api-Key` 请求头，绝不入 URL；`User-Agent` 须为 `Python-urllib/` 前缀否则被边缘风控 403）；未配置 Key 时中性措辞跳过（不触发静默失败标记）；周报 11 序列 + STEO 3 序列 |
| `iea_omr` | `iea_omr` | 月频 | IEA《Oil Market Report》月报公开摘要留档（期号=发布月，约每月 10–15 日发布）。**源站在 Cloudflare 人机验证后，不得绕过**：首选投喂箱 `runtime/data/inbox/oil/iea_omr-YYYY-MM.txt`（按原文 sha256 去重留档）；到了发布日且该期未留档时逢周一/周四以如实 UA 单次请求，被拦截即中性措辞跳过（不计故障），不设 `need_proxy`、不伪装浏览器；成功即触发 `tp-extract(iea_omr)` → `oil_balance_snapshot`；注册表标 `manual_feed`（从未出数前空表不触发告警 Issue） |
| `opec_momr` | `opec_momr` | 月频 | OPEC《Monthly Oil Market Report》月报公开摘要留档，与 `iea_omr` 共用 `src-oil/reports.py` 的另一入口 `run_opec_momr`；取数通道、投喂箱命名与降级口径同 `iea_omr`（独立主机组，互不影响） |

#### 阶段 4：沙箱执行 `/run`（`runtime/tools/skill_runner.py`）
- 仅放行 `tp._COLLECTORS` 白名单中的模块名；入口函数名由服务端 `_ENTRIES` 硬编码，绝不接受客户端传入任意函数或命令。
- 子进程环境经 `build_collector_env()` 清洗为最小白名单（`HOME=/tmp`、`PATH`、`TZ` 等基础项），**绝不传入 `TPA_RUNNER_TOKEN` 或任何 LLM 密钥**；仅 `exportsales` 注入 `FAS_API_KEY`、仅 `eia` 注入 `EIA_API_KEY`；仅直连失败且命中 `_NEED_PROXY` 且配了 `TPA_DAILY_PROXY` 时，才带代理环境变量补跑一次（`iea_omr` / `opec_momr` 刻意不在 `_NEED_PROXY`：源站人机验证不得经代理绕过）。
- 退出码为 0 但日志出现 `拉取失败` / `解析失败` / `[error]` / `traceback` 等静默异常标记时，也会判定为 `ok=False` 并上报 `silent_failure`。

#### 阶段 5：两阶段物理隔离语义提取与台股备注增量标注（`executor.py` ↔ `skill_runner.py` ↔ `tp-extract`）
当 `koreacustoms`（`korea_flash`）、`vnfast`（`vnfast`）、`iea_omr` / `opec_momr`（同名源）或 `twse`（`twse_remarks`）采集成功（或命中 `extract_only` 通道）时，**不等其他采集器**，在当前通道内立即执行三步闭环：
1. **阶段 A — `POST /extract/prepare`（沙箱）**：`skill-runner` 对公告源读取 `text_archive` 缩减 Markdown 并计算 `content_hash`；对 `twse_remarks` 扫描近 6 期 `tw_revenue_monthly` 筛出未命中 `tw_remark_labels` 缓存的唯一 `(code, remark_hash)` 新增备注。两者均**仅返回不可信纯数据**，**绝不下发 `system_prompt`**（防止沙箱被攻破后反向篡改主控 Prompt）。
2. **阶段 B — 主控围栏调用（`orchestrator`）**：主控加载本地只读挂载的 `specs.SPECS[source]` / `engine.py` 或 `twse_labels.py`，经 `src/llm/fencing.py`（`META_FENCE`/`ANNOUNCEMENT_FENCE`/`REMARKS_FENCE`）对外部文本消毒后，走统一 `src/llm/provider.py:call_openai_json` 流式调用模型输出严格结构化 JSON（自动记入全进程 Token 汇总与脱敏留档）。
3. **阶段 C — `POST /extract/commit`（沙箱）**：`skill-runner` 回查生产库核验原文防 TOCTOU 竞态与伪造 ID（冲突返回 `409 Conflict`），随后执行确定性硬守门（公告源三道硬守门，另有可选的源级引文复核钩子 `check_quotes` 与原文摘录型字段 `text_fields`：月报源据此做串年防护、英文方向词与正负号一致性校验，并要求 `key_note` 必须是原文连续片段；`twse_remarks` 校验全字段枚举、跨字段不变式并强制 `segment=""`、由库内真实行业与代码重算 `is_elec`），全部通过后原子落库。

#### 阶段 6：局部完成早触发跨 Skill `PostHook`（`_ReactiveHookCoordinator`）
- 可通过 `src/orchestrator/graph.py:register_post_hook(PostHook(name, requires, description, handler))` 注册跨 Skill 联动与内容整合逻辑（例如「某几个源一完成就整合内容」）。
- 每当任意一个 `run_lane` 完成某个模块，立即调用 `coordinator.notify(result, loop)`；只要某个 `PostHook` 声明的 `requires` 全部完成（默认要求全成功），**即使此刻还有慢源在运行**，也立即在后台线程并发启动该 Hook，并标记 `early_triggered=True`。
- 传给 Hook 的 `context["fenced_tails"]` 已自动经 `SKILL_OUTPUT_FENCE`（`src/llm/fencing.py`）围栏消毒，Hook 内部如需调 LLM 可安全使用。

#### 阶段 7：内存缓冲、如实错误记录与固定序串行留档（`src/orchestrator/runlog.py` + `src/tools/failure_store.py`）
- **并发期间只写内存**：`RunRecorder` 用线程锁同步收集每一阶段的输入、输出、相对时间偏移（`+t_start → +t_end`）、字符吞吐、Token 吞吐、逐篇提取结果与 Hook 明细，**并发期间不向留档文件写任何一行**。
- **收口一次性固定序串行落盘**：在 `step_summarize` 节点，按固定顺序（`HOST_GROUPS` 定义序 → `extract_only` 字典序 → `PostHook` 注册序）完成 4 件事：
  1. **更新失败记忆** `scratch/recent_failures.json`：采集/提取失败写入或累加连续失败次数，本轮跑通的模块自动清除；
  2. **确定性新鲜度检查**：调用 `freshness.evaluate()` 识别超龄表（零 token）；
  3. **按需生成原始错误报告** `scratch/reports/ERRORS-YYYYMMDD.md`（仅在有运行失败或超期表时写入，修复重跑全通后自动清理）：如实保留脱敏原始输出/traceback、退出码、代理标志与超期表明细，直接用于 debug；
  4. **落盘简洁摘要与完整运行留档**：
     - `scratch/reports/orchestrate-YYYYMMDD.md`（同步输出到终端与 GitHub Step Summary）；
     - `scratch/reports/orchestrate-trace-YYYYMMDD-HHMMSS.md`（`§0` 总览吞吐 → `§1` 菜单输入 → `§2` 规划决策与护栏 → `§3` 并发时间线 → `§4` 固定序各通道完整记录 → `§5` `PostHook` → `§6` 运行失败与表龄期超期汇总）。

---

## 4. 下游闭环：断网确定性守门与静态控制台（`make verify` → `verifier` 容器）

`verifier` 容器运行在 `network_mode: none` 且无任何密钥，串行完成三步收口：

1. **跨模块确定性守门（`runtime/skills/tp-verify/verifier.py`）**：
   - `korea_flash`：校验 `balance ≈ exp − imp`（±150M）、同月 `P1 ≤ P2 ≤ M` 单调性、`M` 段初值↔终值漂移 >10%；
   - `taiwan`：对账 `partner_monthly` 与 `tw_item` Total（±1%），同步镜像到 `tw_verify`；
   - `vietnam`：校验 `vn_fast_monthly` 表内 `exp != imp` 与单月量级带，并对账 `vn_fast` ↔ E01/E02 双边终值（±3%）；
   - `korea_cross`：对账 `korea_flash(M, final)` ↔ `Σkcs_item lvl3` 比率中位带（±2pp）及半导体 ↔ `44300`（±5%）；
   - `freight`：标记 BDI 单日环比 `|>15%|` 异常跳变；
   - `twse`：校验近 6 期月营收 4 分片完整度与行数下限（≥1000）及 `tw_remark_labels` 枚举与跨字段不变式；
   - `eia`：校验周报库存/产量正值与量级带（防量级错 1000 倍）、库欣 < 同周商业原油、炼厂开工率 `(0,105]`（`<40%` 记 `needs_review`）、STEO 全球产需 `[50,150]` 百万桶/日，并对商业原油库存单周环比 `|>15%|` 标 `needs_review` 留痕。
   - `oil_consensus`：校验 IEA OMR / OPEC MOMR 月报快照最新一期的供需 `[50,150]` 与同比 `[-15,15]` 量级带、`balance = supply − demand`、证据句与摘要句须在留档原文命中（空白折叠后字面）；同一报告期三机构（EIA STEO 年均须 12 个月齐全）隐含平衡方向相反或极差 > 1.5 百万桶/日 → `needs_review`（口径差异留痕，非故障）。
   - 产物写入 `cross_verify` 表（含 `korea_verify` / `tw_verify` 徽章镜像）及 `runtime/reality_console/verify_report.json`。
2. **静态控制台生成（`runtime/skills/tp-console/reality_console.py`）**：
   - 渲染移动端适配的 10 节静态观测台 `runtime/reality_console/index.html`、SVG 趋势图、导出 CSV 与结构化摘要 `summary.json`。
   - `§九 全球能源供需与库存时钟`（`sections/energy.py`，锚点 `#energy`）：EIA 周报库存矩阵（可用天数 = 库存 ÷ 近 4 周均流量、5 年同周季节分位红/橙/绿告警格、本周与近 4 周累计 Δ）、炼厂实体流动晴雨表、STEO 全球供需平衡与修订考古、**④ 三机构全球供需平衡对照**（EIA STEO 年均 / IEA OMR / OPEC MOMR 最新一期快照，平衡负=去库·利多·绿、正=累库·利空·红，仅 ≥2 家有平衡值的年份出均值与极差，并写入 `summary.energy.consensus_balance_mmbd`；无月报的机构显示「⏳ 月报待采集」）；§九 整节与 ④ 各自独立 `try/except` 隔离（失败即清 `eia_*.svg`），数据不足 52 周不产图；原 `§九 发布状态` 顺延为 `§十`（`#s10`，旧锚点 `s9` 保留兼容）。
   - `§〇 近期更新动态`（`changelog.py`）只读读取当次 Action 的 `run-usage.json` 与 `daily-brief.json`，按日期持久化至 `console_changelog.token_usage` / `daily_brief`，在每日条目下展示 AI 跨源盘面速读与独立换行的总输入/输出 Token，并在页首绘制近 14 日纯内联 SVG Token 堆叠趋势图（同步写入 `summary.json`）。
   - 全字段强制 HTML 转义、外链仅放行 `http/https`、锚点白名单校验、内置禁脚本 CSP 响应头 meta。
3. **本地库备份（`runtime/main.py backup`）**：执行 SQLite 在线备份 API 到 `runtime/data/backup/`。

---

## 5. 核心模块「在哪里使用 / 谁调用谁」速查地图

### 5.1 公共基础设施与安全防线（`src/` 核心）

| 模块 | 核心职责 | 在哪里使用（全部调用方） |
|---|---|---|
| `src/llm/fencing.py` | 外部不可信文本围栏与消毒（纯标准库、占有量词线性正则、保留脚注数字如 `457¹` 防 NFKC 串改、剥除零宽/双向/标签字符、不动点防嵌套标签逃逸、中和伪造轮次） | **共 5 处生产入口共用**：<br>1. `src/llm/provider.py:render_sections()` —— 保护编排规划 `<skill_menu>` 等全部 Prompt；<br>2. `runtime/skills/tp-extract/engine.py`（单文件 `:ro` 挂载）—— `META_FENCE` / `ANNOUNCEMENT_FENCE` 围栏化韩/越官方公告与 IEA/OPEC 月报原文；<br>3. `runtime/skills/tp-extract/twse_labels.py`（懒加载）—— `<twse_remarks>` 围栏化台股月营收备注原文；<br>4. `src/orchestrator/graph.py` —— `SKILL_OUTPUT_FENCE` 围栏化传给跨 Skill `PostHook` 的采集器输出；<br>5. `src/mcp/tools.py` —— `EXTERNAL_TEXT_FENCE` 围栏化只读 MCP 工具返回的新闻/公告/台股备注与数据库文本列。 |
| `src/llm/provider.py` | 统一 OpenAI 兼容 JSON / Tool Calling 调用引擎（SSE 流式保活、Schema 校验自愈重试、Token 记账、自动脱敏留档） | **全部真实 LLM 调用均收口于此**：<br>1. `src/orchestrator/planner.py`（`call_openai_json`：`select_skills` 技能菜单规划）；<br>2. `src/orchestrator/executor.py`（`call_openai_json`：`tp-extract` 公告提取盲提与 `twse_remarks` 台股备注增量标注）；<br>3. `src/research/agent.py`（`call_openai_tools`：交互式只读贸易研究与 `brief.py` 每日跨源盘面速读）。 |
| `src/llm/trace.py` | 线程安全追加脱敏的每次 LLM 调用完整 Prompt/Response 到 `scratch/llm-traces/llm-<tag>-YYYYMMDD.md` | 由 `src/llm/provider.py:call_openai_json()` 自动调用（`TPA_LLM_TRACE=1` 时生效）；默认标签由 `src/config.py:default_trace_tag()` 设定。 |
| `src/config.py` | 路径、模型/代理配置、统一密钥脱敏 `redact_secrets()`、Markdown 动态围栏 `md_fence()` | 全仓库 `src/` 共用（`cli.py`、`orchestrator/*`、`llm/*`、`tools/*`）。 |
| `src/registry.py` | **18 个现役采集器与 17 个停采档案的单一事实源**（端点、代理需求、表新鲜度、共用表分片 `TABLE_PARTITIONS` / `TABLE_PARTITION_COLS`、主机组、节律、发布提示、提取源、FAS/EIA Key 需求） | 被 `orchestrator/*`、`tools/freshness.py`、`tools/failure_store.py` 消费；并由 `tests/test_registry.py` 校验与 `runtime/` 侧完全同步。 |

### 5.2 LangGraph 编排层（`src/orchestrator/`）

| 模块 | 核心职责 | 在哪里使用（调用关系） |
|---|---|---|
| `src/orchestrator/schema.py` | `SkillMenuItem`、`PlanDecision`、`SkillRunResult`、`PostHook`、`OrchestratorState` 数据契约与 `validate_plan_output` | `orchestrator/` 内其余 5 个模块共用。 |
| `src/orchestrator/menu.py` | 只读采集 18 项菜单上下文（新鲜度、分片表、待提公告、近期未恢复失败、`SKILL.md`、WASDE/STEO 日历） | 由 `graph.py:node_observe` 调用；`format_menu_for_llm` 由 `planner.py` 调用。 |
| `src/orchestrator/planner.py` | LLM 菜单规划 + `apply_guardrails` 确定性护栏 + `deterministic_plan` 降级 | 由 `graph.py:node_select` 调用。 |
| `src/orchestrator/executor.py` | `RemoteSkillRunner` 内网 RPC 客户端（`/run`、两阶段 `extract_source`） | 由 `graph.py:_resolve_backend` 自动实例化并在 `run_lane` 中调用。 |
| `src/orchestrator/runlog.py` | `RunRecorder` 内存缓冲器、固定序排序 `canonical_lane_order`、摘要/错误报告与完整留档渲染器 | 由 `graph.py` 在所有节点及 `_ReactiveHookCoordinator` 中写入，收口 `step_summarize` 一次性落盘。 |
| `src/orchestrator/graph.py` | 组装 LangGraph 编排图、`_ReactiveHookCoordinator` 局部早触发协调器、`register_post_hook` 插槽、`run_orchestrator` 同步入口（含 `--only` 定向模式 `only_plan` 与 `resolve_only_modules` 白名单校验） | 由 `src/cli.py:cmd_orchestrate`（即 `make daily` / `make orchestrate-dry`）调用。 |

### 5.3 隔离执行面与贸易观测（`runtime/`）

| 模块 / 目录 | 核心职责 | 在哪里使用（调用关系） |
|---|---|---|
| `runtime/tools/skill_runner.py` | 隔离沙箱 HTTP RPC 服务端（纯标准库、fail-closed Bearer 鉴权、白名单最小子进程采集、同主机锁、两阶段提取 prepare/commit） | 运行在 `skill-runner` 容器中，仅接受 `orchestrator` 容器的 `RemoteSkillRunner` 内网调用。 |
| `runtime/tp/__init__.py` | 懒加载桥接层，把 11 个 `src-*` 目录下的 18 个采集器统一暴露为 `tp.<装载名>` 及 `tp._COLLECTORS` 白名单 | 被 `skill_runner.py`、`runtime/main.py`、`tp-collect/scripts/run_one.py` 统一加载。 |
| `runtime/skills/kernel/` | `db.py`（SQLite 建表/连接）、`net.py`（纯标准库 HTTP）、`parse.py` & `biffread.py`（HTML/ODS/BIFF8 解析） | 所有 `src-*` 采集器、`skill_runner.py`、`tp-extract`、`tp-verify`、`tp-console` 共用。 |
| `runtime/skills/src-*`（11 目录 / 18 采集器） | 具体官方数据源拉取与增量落库，每目录含 `SKILL.md` | 由 `skill-runner` 的 `_COLLECT_ADAPTER` 子进程按需调用；人工 debug 时可用 `runtime/skills/tp-collect/scripts/run_one.py` 单跑。 |
| `runtime/skills/tp-extract/` | `reduce.py`（HTML→MD 缩减）、`specs.py`（声明式 `SourceSpec`）、`engine.py`（围栏 Prompt 编译 + 三道硬守门 + 可选 `check_quotes` 引文复核钩子 + `text_fields` 原文摘录型字段）、`runner.py`（写审计/徽章镜像与离线导出 `--export-audit`）；现役公告源 4 个：`korea_flash` / `vnfast` / `iea_omr` / `opec_momr`、`twse_labels.py`（台股月营收备注增量去重标注与硬守门落库） | 在双容器模式下协同工作：`skill-runner` 调 `reduce.py` / `specs.py` / `engine.py`（守门） / `runner.py`（留痕） / `twse_labels.py`（prepare & commit）；`orchestrator` 只读加载 `specs.py` / `engine.py` / `twse_labels.py`（仅编译 Prompt 与校验）；`verifier` 与 `mcp/tools.py` 只读调用 `twse_labels.label_coverage` 统计标注覆盖。 |
| `runtime/skills/tp-verify/verifier.py` | 跨模块表内/跨表确定性不变式守门（8 项：`korea_flash` / `taiwan` / `vietnam` / `korea_cross` / `freight` / `twse` / `eia` / `oil_consensus`） | 在 `verifier` 容器内由 `make verify` 调用。 |
| `runtime/skills/tp-console/` | 10 节静态观测台 HTML（含 `sections/energy.py` §九 能源时钟与 `charts.seasonal_band_chart`）、SVG 图表、CSV、`summary.json` 生成器与中韩字典 | 在 `verifier` 容器内由 `make verify` 调用；产物由 `scripts/snapshot.sh` 暂存并部署到 GitHub Pages。 |
| `runtime/main.py` | 手工维护 CLI（`backfill` / `collect` / `run` / `backup` / `status`） | `backup` 子命令在 `make verify` 收口阶段调用；其余供人工回填与排查。 |

### 5.4 CLI、确定性观测工具与持久化脚本

| 模块 | 核心职责 | 在哪里使用（调用关系） |
|---|---|---|
| `src/cli.py` | 统一命令行入口（`check` / `orchestrate`（含 `--only`）/ `mcp` / `research`） | `Makefile`、`compose.yaml` 及人工运维调用。 |
| `src/skills/loader.py` | 动态 Skill 自动发现、关键词/同义词检索（`search_skills`）与白名单按需加载（`load_skill`） | 被 `src/mcp/tools.py`、`src/research/agent.py` 及 `cli.py:cmd_research` 复用。 |
| `src/mcp/` | `tools.py`（固定 6 个只读原子工具集 + 双格式 Schema 导出）与 `server.py`（纯标准库 MCP JSON-RPC 2.0 stdio 服务端） | 由 `cli.py:cmd_mcp` 对外暴露，并被 `src/research/agent.py` 直接复用。 |
| `src/research/` | `agent.py`（多轮 Tool-Calling 只读贸易研究会话）、`brief.py`（每日 AI 跨源盘面速读，落盘 `daily-brief.json`）与 `skills/*/SKILL.md`（10 个领域研究方法论 Skill，含台股月营收 `twse-revenue-signals` 与能源库存 `energy-stocks-steo-chain`） | 由 `orchestrator/graph.py`（每日收口默认关闭，显式传 `--with-brief` 开启）与 `cli.py:cmd_research`（`make research`）调用。 |
| `src/tools/*` | 3 个确定性工具：`freshness.py`（表新鲜度与超期评估）、`query_db.py`（只读 SQLite 连接、查询超时中断与截断）、`failure_store.py`（读写 `scratch/recent_failures.json` 未恢复失败记忆） | 供 `orchestrator/*`、`mcp/tools.py` 与 `cli.py:cmd_check` 使用。 |
| `scripts/snapshot.sh` | GitHub Release 双层持久化（`snapshots` 仅保留最新 1 期 / `snapshots-archive` 草稿留 14 天）、控制台暂存与冷启动日志回填 | 由 `.github/workflows/daily.yml` 与 `make restore-db` 调用。 |
| `scripts/alert_issue.py` | 无人值守自动告警同步器（纯标准库 + `gh` CLI）：连续失败 ≥ 3 次、表超期或关键步骤异常时维护唯一告警 Issue，恢复后自动关闭。例外：注册表 `manual_feed`（`iea_omr` / `opec_momr`，按脚本自身位置只读加载 `src/registry.py`，加载失败即退回全部告警）且「从未出数」的 `(空/缺表)` 行只在正文「待投喂源」留痕、不触发告警；曾出数后断更照常告警 | 由 `.github/workflows/daily.yml` 在每日收口时调用（仅主仓 `main` 非 fork）。 |

---

## 6. 数据、日志与留档产物速查

| 产物路径 | 写入容器 / 模块 | 主要消费者 | 持久化去向 |
|---|---|---|---|
| `runtime/data/trade_pulse.db` | `skill-runner`（采集/提取）与 `verifier`（守门） | `orchestrator`（只读）、`verifier` | 发布至 Release `snapshots`（**绝不提交 Git**） |
| `runtime/data/logs/daily.log`（同步 `scratch/logs/orchestrate.log`、`runtime/data/logs/verify.log`） | `Makefile` `make daily` / `make verify`（重定向容器输出） | 人工查阅本地运行日志 | 本地运行日志（忽略进 Git） |
| `runtime/reality_console/*` | `verifier` 容器（`tp-verify` + `tp-console`） | GitHub Pages 静态站点 & 本地预览 | 上传 Pages Artifact 并部署在线站点 |
| `scratch/reports/orchestrate-YYYYMMDD.md` | `orchestrator` 容器 `runlog.py` | 运维快览当日选单、执行与跳过结果 | Actions `reports-*` Artifact（30 天）& Step Summary |
| `scratch/reports/run-usage.json` | `orchestrator` 容器 `graph.py` | `verifier` 容器只读写入 `console_changelog.token_usage` 与 `summary.json` | Actions `reports-*` Artifact（30 天）& 随库持久化进 `console_changelog` |
| `scratch/reports/daily-brief.json` | `orchestrator` 容器 `research/brief.py` | `verifier` 容器只读校验转义渲染至控制台 `§〇`、写入 `console_changelog.daily_brief` 与 `summary.json` | Actions `reports-*` Artifact（30 天）& 随库持久化进 `console_changelog` |
| `scratch/reports/ERRORS-YYYYMMDD.md` | `orchestrator` 容器 `runlog.py`（有错/超期才生成） | 人工直接 debug 原始报错现场与超期表 | Actions `reports-*` Artifact（30 天）& Step Summary |
| `scratch/reports/orchestrate-trace-YYYYMMDD-HHMMSS.md` | `orchestrator` 容器 `runlog.py`（固定序串行） | 完整复盘主 Agent 输入/决策/吞吐/时间线/逐篇提取/Hook | Actions `reports-*` Artifact（30 天） |
| `scratch/llm-traces/llm-<tag>-YYYYMMDD.md` | `orchestrator` 容器 `src/llm/trace.py` | 核查每次真实 LLM 调用的完整 Prompt 与原始回复（已脱敏） | Actions `llm-traces-*` Artifact（30 天，不公开） |
| `scratch/recent_failures.json` | `orchestrator` 容器 `failure_store.py` | 编排菜单 `failed_recently`（跑通即清除） | 随快照上传至 Release `snapshots` |

---

## 7. 常用运维命令与扩展指南

### 7.1 常用运维速查

```bash
make build                      # 构建 tradepulse:latest 镜像
make check                      # 检查挂载、只读库、写权限、代理与 LLM 模式
make orchestrate-dry            # 预演当日 LangGraph 菜单决策（不启沙箱、不触网、不写库）
make orchestrate-dry DATE=2026-12-08  # 指定日期预演菜单决策
make daily                      # 启动双容器执行智能采集 + 即时公告提取（别名 make orchestrate）
make only ONLY=eia              # 定向模式：仅跑指定采集器及其关联提取（跳过规划器/护栏），随后 verify
make only ONLY=iea_omr          # 投喂箱 runtime/data/inbox/oil/ 有新月报时：留档 → 模型提取 → 守门 → 控制台
make verify                     # 断网无密钥守门 + 静态控制台生成 + 本地库备份
make mcp                        # 启动只读 MCP stdio 服务端（动态 Skill + 6 个固定原子工具）
make research                   # 只读交互式贸易研究（可选 Q="问题" SAVE=1 LIST=1 SEARCH="关键词"）
make test                       # 容器内运行全部单元测试与安全回归
make restore-db                 # 从 Release 恢复最新库（指定日期：FORCE=1 DATE=YYYYMMDD）
```

### 7.2 扩展点 1：新增或调整采集器

新增/修改采集器时须保持 **4 处同步**（`tests/test_registry.py` 会自动核验）：
1. `runtime/skills/src-<域>/` 下实现采集器与对应 `SKILL.md`（纯标准库），并在 `runtime/tp/__init__.py` 注册装载名、在 `runtime/main.py` 的 `_GROUPS` 登记所属主机组；
2. `src/registry.py` 的 `COLLECTORS` 新增 `CollectorSpec`（声明 `cadence`、`release_hint`、`host_group`、`tables`、`extract_source`、`need_fas_key`、`need_eia_key`、`manual_feed`、`timeout` 等）；
3. `runtime/skills/tp-collect/collectors.md` 同步装载名表格（如为退役源则移入 `## 停采档案`）；
4. `runtime/config.json` 补充对应配置项（如需要）；若涉及新的主机组、代理需求或超时，同步更新 `runtime/tools/skill_runner.py` 的映射常量并运行 `make test`。

### 7.3 扩展点 2：新增公告语义提取源

只需 2 步即可接入完整的「沙箱缩减 → 围栏盲提 → 三道硬守门 → 审计留痕」流水线：
1. 在 `runtime/skills/tp-extract/specs.py` 声明一份 `SourceSpec`（指定 `ReduceSpec`、字段 `FieldSpec`、读写钩子与不变式校验）并注册到 `SPECS`；
2. 在 `src/registry.py` 对应采集器的 `CollectorSpec` 中填上 `extract_source="<source名>"`，编排器便会在该采集器完成后自动在通道内即时触发两阶段提取。

可选扩展（均默认关闭，不改变既有源的行为与提示词）：`SourceSpec.text_fields`（`TextFieldSpec`，值必须是缩减原文的连续片段且不超长，用于「摘要句」一类不可让模型自由撰写的文本）；`SourceSpec.check_quotes(item_key, extracted, quotes)`（数值守门表达不了的语义复核，返回的字段拒写并记 `needs_review`）。一份留档需要拆成多个提取条目时（如月报按年份各提一条），让 `list_keys` 返回带后缀的条目键即可——菜单待提统计同样以 `list_keys` 为准，不依赖留档键与审计键相等。源站有反爬/人机验证时的惯例见 `src-oil/reports.py`：投喂箱留档为首选通道，HTTP 只做如实 UA 的单次尝试，被拦即中性降级，绝不绕过。

### 7.4 扩展点 3：挂载跨 Skill 局部早触发 `PostHook`（内容整合预留）

当希望在**某几个特定 Skill 刚运行完就立即送给 LLM 做交叉整合分析**（不等其他慢源）时，可注册一个 `PostHook`：

```python
from src.orchestrator import PostHook, register_post_hook

def my_cross_analysis(results, ctx):
    # ctx["fenced_tails"] 已由 SKILL_OUTPUT_FENCE 消毒并围栏隔离，可直接安全拼入 LLM 输入
    pw_tail = ctx["fenced_tails"]["portwatch"]
    fr_tail = ctx["fenced_tails"]["freight"]
    # ... 调用 src.llm.provider.call_openai_json(...) 进行内容整合 ...
    return {
        "name": "portwatch_freight_brief",
        "requires": ["portwatch", "freight"],
        "ran": True,
        "ok": True,
        "summary": "海运通行量与运价交叉整合完成",
    }

register_post_hook(PostHook(
    name="portwatch_freight_brief",
    requires=("portwatch", "freight"),
    description="PortWatch 与 Freight 均完成后立即触发内容整合",
    handler=my_cross_analysis,
))
```

注册后，只要 `portwatch` 与 `freight` 一齐完成，`_ReactiveHookCoordinator` 会立即在后台并发拉起 `my_cross_analysis`（标记 `⚡早触发`），并将完整结果按注册顺序串行记入 `orchestrate-trace-*.md` 的 `§5`。

### 7.5 扩展点 4：新增动态加载的研究 Skill（零代码自动发现）

在 `src/research/skills/<新技能名>/SKILL.md` 新增一份带 YAML frontmatter 的 Markdown 文件即可，无需修改任何 Python 代码；`SkillIndex` 会自动纳入轻量检索索引，模型和 MCP 客户端仅在命中时按需加载正文，初始化工具 Schema 保持固定 6 个原子工具不变：

```markdown
---
name: my-trade-theme
category: research
description: 一句话概括该专题的研究范围与核心问题。
tags: [关键词1, 关键词2]
tables: [table_a, table_b]
tools: [get_data_catalog, query_db]
---

# 专题分析 SOP
...
```
