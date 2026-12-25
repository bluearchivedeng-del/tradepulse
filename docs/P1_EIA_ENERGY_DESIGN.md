# P1 完整工程设计方案与实施步骤：全球能源供需与库存时钟（EIA）

> **定位**：把 TradePulse 在 `§六 全球粮食供需与库存时钟` 验证成功的纯物理范式（**可用时间 + 剔除政策储备池 + 历史季节分位 + `vintage` 修订考古**）复制到全球统一物理定价的**能源板块（原油 / 成品油 / 天然气）**，并与现有 `chokepoints_daily`（霍尔木兹/红海/黑海油轮）、`freight_daily`（BDTI/BCTI）和 `ports_daily`（中国油气港）形成闭环，服务 **A 股油气开采、油运、煤化工与天然气中线（T+20+）研究**。

---

## 零、开工前人工准备清单（给项目维护者先看）

在把本文档交给本地 Agent 动手之前，请先完成以下 3 项准备：

1. **申请免费的 `EIA_API_KEY`**：
   - 打开美国能源信息署开放数据注册页：`https://www.eia.gov/opendata/`，填写邮箱即可免费秒领个人 API Key（无需信用卡，限额非常宽裕）。
   - 将领到的 Key 分别填入：
     - 本地仓库根目录 `.env` 中：`EIA_API_KEY=<你的Key>`（注意 `.env` 已被 `.gitignore` 忽略，**切勿提交 Git**）；
     - GitHub 仓库 `Settings → Secrets and variables → Actions` 中新增同名 Secret：`EIA_API_KEY`（供线上 `daily.yml` 定时任务使用）。
   - 安全说明：本文档已强制规定 `EIA_API_KEY` 仅通过 HTTP `X-Api-Key` 请求头传递、绝不拼入 URL，并照搬 `FAS_API_KEY` 执行三容器物理隔离与日志全量脱敏。
2. **确认本地测试环境就绪**：
   - 本地 `git pull` 到最新 `main` 后，确保 Docker 已启动且 `make test` 能正常跑通。
3. **给本地 Agent 的执行指令约束**：
   - 要求本地 Agent **严格按「阶段 0 → 阶段 7」逐段推进**，每完成一个阶段就跑通该阶段的验收命令后再进入下一阶段，不要一次性跨阶段大改；
   - **特别要求**：在进入「阶段 2」编写 `src-eia` 采集代码之前，必须先用已配置的 `EIA_API_KEY` 对 `https://api.eia.gov/v2/` 跑一遍只读序列探针，逐一核实每条 `series` / `seriesId`、路由路径与返回单位准确无误后再落库。
   - 本地 Agent 做到阶段 7 全部测试通过后，可以交回统一做一轮安全边界、数据口径与页面渲染的最终复审。

---

## 一、不可逾越的工程约束与安全红线（源自 `AGENTS.md`）

1. **`runtime/` 严格零第三方依赖**：`runtime/` 下全部 Python 代码仅允许使用 Python 标准库（`urllib.request`、`urllib.parse`、`json`、`sqlite3`、`html`、`datetime` 等）。
2. **`EIA_API_KEY` 全链路物理隔离（完全照搬 `FAS_API_KEY`）**：
   - 仅通过 HTTP 请求头 **`X-Api-Key`** 传递给 `api.eia.gov`，**严禁**把 Key 拼入 URL 查询参数 `?api_key=...`；
   - `compose.yaml`：仅向 `skill-runner` 透传 `EIA_API_KEY`，`orchestrator` 中显式设置 `EIA_API_KEY: ""`，`verifier` 保持 `network_mode: none` 与零密钥；
   - `runtime/tools/skill_runner.py`：仅在 `module == "eia"` 时注入子进程环境，并加入 `_redact()` 脱敏列表；
   - `src/config.py`：将 `EIA_API_KEY` 加入 `redact_secrets()`；
   - 严禁读取、打印或提交真实 `.env`。
3. **静默失败标记避坑**：`skill_runner.py` 的 `_SILENT_FAIL_MARKERS` 会把输出中的 `拉取失败`、`采集失败`、`[error]`、`失败:`、`失败(`、`解析失败` 判为运行失败。**当未配置 `EIA_API_KEY` 需要优雅跳过时，日志措辞须保持中性**（例如 `[eia] 未配置 EIA_API_KEY，本次跳过采集`），不得包含上述失败标记。
4. **控制台 XSS 与 CSP 红线**：
   - 全部动态字段（含数据库读取的文本/日期/单位）必须经过 `html.escape(..., quote=True)`；
   - 严禁 `<script>`、内联事件处理器及非 `http/https` 外链；
   - 图表若输出到 `runtime/reality_console/charts/*.svg`，必须做到 **零孤儿图、零缺失图**（否则 `accept.sh` 和 `test_console_integrity_and_skills_eval.py` 会报错）。
5. **SQLite 保持默认 `DELETE` 模式**：严禁开启 WAL（`orchestrator` 以 `:ro` 挂载 `./runtime`）。
6. **四处同步约定**：新增第 16 个采集器 `eia` 时必须同步更新 `src/registry.py`、`runtime/tp/__init__.py`、`runtime/main.py`、`runtime/skills/tp-collect/collectors.md`（保留 `(装载名)` 与 `## 停采档案`）、`runtime/config.json` 与 `runtime/skills/src-eia/SKILL.md`。
7. **不得删改或弱化现有安全回归**：必须完整通过 `tests/test_security_hardening.py`、`tests/test_prompt_render.py` 及全量 `make test`。

---

## 二、整体架构与模块边界

```text
EIA API v2 (https://api.eia.gov/v2/, X-Api-Key 请求头)
   │
   ▼  skill-runner 容器（仅 eia 子进程注入 EIA_API_KEY）
runtime/skills/src-eia/collector.py  (第 16 个采集器: tp.eia · 第 13 个主机组: eia)
   ├── eia_weekly        ← 周度石油库存/炼厂/产销 + Lower 48 地下储气库（周三/周四）
   ├── eia_steo          ← STEO 全球液体燃料产需与 OECD 库存最新期（月度 7-12 日）
   └── eia_steo_vintage  ← STEO 不可回补历史快照（双触发：首月/值变更即落快照）
   │
   ▼  verifier 容器（network_mode: none · 零密钥）
runtime/skills/tp-verify/verifier.py           → _det_eia(conn) 表内物理不变式守门
runtime/skills/tp-console/sections/energy.py   → §九「全球能源供需与库存时钟」(#energy) + 5年季节带 SVG
runtime/skills/tp-console/sections/signals.py  → §十「生成时钟与数据源发布状态」(#s10)
runtime/skills/tp-console/summary.py           → summary.json 新增 energy 机器可读摘要
   │
   ▼  orchestrator / research / MCP（固定 6 个原子工具不变）
src/orchestrator/planner.py                    → 16 个采集器菜单与 EIA 周三/周四 + STEO 月度节律
src/research/skills/energy-stocks-steo-chain/  → 第 10 个只读研究 Skill（联动海峡油轮/BDTI/中国油气港）
```

---

## 三、数据库表结构设计（`runtime/skills/kernel/db.py`）

在 `SCHEMA` 末尾追加 3 张表（`CREATE TABLE IF NOT EXISTS`，对旧库 100% 幂等无害）：

```sql
-- ===== 全球能源供需与库存时钟（EIA API v2，src-eia/eia）=====
-- 1. 周度石油与天然气实盘序列（商业原油剔SPR/库欣/汽柴油库存、炼厂开工与投入、原油产销出口、Lower48储气库）
CREATE TABLE IF NOT EXISTS eia_weekly(
  series_id  TEXT NOT NULL,
  week_end   TEXT NOT NULL,     -- YYYY-MM-DD（每周五截止）
  value      REAL,
  unit       TEXT,              -- 如 MBBL / MBBL/D / PCT / BCF
  fetched_at TEXT,
  PRIMARY KEY(series_id, week_end));
CREATE INDEX IF NOT EXISTS idx_eia_weekly_week ON eia_weekly(week_end);

-- 2. STEO 月度全球液体燃料供需与 OECD 库存最新状态
CREATE TABLE IF NOT EXISTS eia_steo(
  series_id TEXT NOT NULL,
  period    TEXT NOT NULL,      -- YYYY-MM（含历史实绩与未来 12-24 个月预测）
  value     REAL,
  unit      TEXT,
  PRIMARY KEY(series_id, period));

-- 3. STEO 不可回补月度版本快照（镜像 psd_vintage，用于「STEO 修订考古」）
CREATE TABLE IF NOT EXISTS eia_steo_vintage(
  snapshot_date TEXT NOT NULL,  -- YYYY-MM-DD（采到变更或月首快照的 UTC 日期）
  series_id     TEXT NOT NULL,
  period        TEXT NOT NULL,  -- YYYY-MM
  value         REAL,
  unit          TEXT,
  PRIMARY KEY(snapshot_date, series_id, period));
CREATE INDEX IF NOT EXISTS idx_eia_steo_v_snap ON eia_steo_vintage(snapshot_date);
```

同步在 `FRESHNESS_TABLES` 追加：
```python
("eia_weekly", "week_end"),
("eia_steo_vintage", "snapshot_date"),
```

---

## 四、EIA API v2 采集规格（`runtime/skills/src-eia/collector.py`）

### 4.1 开工前实测探针（阶段 2 首步必做）
动手写正式采集器前，**必须先用单条只读探针核验下表所有路由与 `series` / `seriesId` 在 live API 返回非空数据与精确单位**（注意两类路由的 facet 参数名不同！）：
- 石油与天然气周报路由：`facets[series][]=<CODE>`
- STEO 月度路由：`facets[seriesId][]=<CODE>`（注意驼峰 `seriesId`）
- 请求头统一带 `X-Api-Key: <EIA_API_KEY>`，绝不把 Key 放进 URL；`User-Agent` **必须**为 `Python-urllib/<主.次> trade-pulse/0.1 (personal research)`（**不能**复用 `net.TP_UA`：实盘探针证实 EIA 边缘风控对非标准 HTTP 库前缀的 UA 一律返回 403 Access Denied，详见「八、实施核对记录」）。

### 4.2 核心采集序列清单（写入 `runtime/config.json` 的 `"eia"` 段）

| 逻辑分类 | 序列 ID | EIA API v2 路由 | Facet 键 | 含义与预期单位 | 业务用途 |
|---|---|---|---|---|---|
| 商业原油库存 | `WCESTUS1` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国商业原油期末库存（**剔除 SPR**），千桶 | 核心库存时钟主线（类比 Ex-China） |
| 库欣原油库存 | `W_EPC0_SAX_YCUOK_MBBL` | `/v2/petroleum/sum/sndw/data/`（探针确认同在 `sum/sndw`） | `series` | WTI 交割地库欣原油库存，千桶 | 交割逼仓/现货贴水前瞻 |
| 车用汽油库存 | `WGTSTUS1` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国车用汽油总库存，千桶 | 成品油出行消费库存 |
| 馏分油库存 | `WDISTUS1` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国馏分油（柴油/取暖油）库存，千桶 | 工业与货运真实景气锚 |
| 炼厂开工率 | `WPULEUS3` | `/v2/petroleum/pnp/wiup/data/`（探针确认 `sum/sndw` 亦有） | `series` | 美国炼厂可运转产能利用率，% | 判断“炼厂抢不抢货” |
| 炼厂原油投入 | `WCRRIUS2` | `/v2/petroleum/pnp/wiup/data/`（探针确认 `sum/sndw` 亦有） | `series` | 炼厂净原油投入量（Crude Runs），千桶/日 | 计算商业原油**可用天数**分母 |
| 美国原油产量 | `WCRFPUS2` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国原油田间产量，千桶/日 | 监测页岩油供给压制 |
| 美国原油出口 | `WCREXUS2` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国原油出口量，千桶/日 | 联动 §一 BDTI / VLCC 吨海里 |
| 汽油表观消费 | `WGFUPUS2` | `/v2/petroleum/sum/sndw/data/` | `series` | 汽油隐含消费，千桶/日 | 计算汽油可用天数与需求同比 |
| 馏分油表观消费 | `WDIUPUS2` | `/v2/petroleum/sum/sndw/data/` | `series` | 馏分油（柴油）隐含消费，千桶/日 | 计算柴油可用天数与工业需求同比 |
| 地下储气库 | `NW2_EPG0_SWO_R48_BCF` | `/v2/natural-gas/stor/wkly/data/` | `series` | Lower 48 地下工作天然气库存，Bcf | 天然气 5 年季节性分位 |
| 全球液态产量 | `PAPR_WORLD` | `/v2/steo/data/` | `seriesId` | 全球石油与液态燃料总产量，百万桶/日 | STEO 全球供需平衡供给侧 |
| 全球液态消费 | `PATC_WORLD` | `/v2/steo/data/` | `seriesId` | 全球石油与液态燃料总消费，百万桶/日 | STEO 全球供需平衡需求侧 |
| OECD 商业库存 | `PASC_OECD_T3`（探针确认：`PASC_OECD` 不存在） | `/v2/steo/data/` | `seriesId` | OECD 商业石油库存（百万桶或可用天数） | 全球可贸易缓冲厚度 |

> **关键实现要求**：
> - **分页与限速**：单次请求 `length=5000`，读 `response.total` 自动翻页；每请求间隔 `0.4s`，遇 `429`/`5xx` 退避重试 3 次，报错日志必须先经 `_redact_key()` 清洗。
> - **增量 vs 回填**：
>   - `backfill=True`：周报从 `2016-01-01` 起拉全史（保证任意年份都有完整 5 年同周季节性基线），STEO 从 `2021-01` 起；
>   - `backfill=False`（日常增量）：周报仅拉最近 **16 周**（幂等吸收 EIA 回溯修订），STEO 拉最近 **36 个月（含未来预测期）**。
> - **`eia_steo_vintage` 双触发快照逻辑（完全复刻 `src-usda/psd.py`）**：
>   - 写入最新 `eia_steo` 后，对比 `eia_steo_vintage` 最近一份 `snapshot_date`：
>   - 若无任何快照、或当月尚无快照、或任一 `(series_id, period)` 数值相对最近快照变化 `> 1e-4`，则以当日 UTC 日期追加一份完整快照到 `eia_steo_vintage`；若完全未变则不重复写，保持快照表精简。

---

## 五、控制台独立章节设计（`§九 全球能源供需与库存时钟`）

### 5.1 章节编号与锚点兼容性（**关键避坑点**）
为避免破坏现有 `§一 ~ §八` 的编号与历史 `console_changelog` 链接，采用最小变更落位：
- **新增 `§九`**：`<h2 id='energy'>九、全球能源供需与库存时钟</h2>`，插在 `§八 东亚外贸晴雨表` 之后、`发布状态` 之前；
- **原 `§九` 顺延为 `§十`**：`<h2 id='s10'>十、生成时钟与数据源发布状态</h2>`（顶部 `<nav class='topnav'>` 新增 `<a href='#energy'>九、能源库存</a>` 并改 `<a href='#s10'>十、发布状态</a>`）；
- **向后兼容旧锚点**：`changelog.py` 与 `src/research/brief.py` 的 `_ALLOWED_ANCHORS` **同时保留 `"s9"` 并新增 `"energy"` 与 `"s10"`**；
- **需同步更新的 1 个单测文件**：`tests/test_eastasia_migration.py` 中写死 `"id='s9'"` 与 `"九、生成时钟与数据源发布状态"` 的 4 行断言，同步更新为 `"id='energy'"` / `"id='s10'"` 与 `"十、生成时钟与数据源发布状态"`。
- **空库/缺表与异常隔离**：`reality_console.py` 中用独立 `try/except` 包裹 `_render_energy(...)`；当 `eia_weekly` 与 `eia_steo` 均为空时渲染紧凑的待采集提示行，绝不拖垮其余九节，且绝不生成无引用的孤儿 SVG。

### 5.2 章节内 3 个可视化模块（`runtime/skills/tp-console/sections/energy.py`）

1. **① 能源周度库存时钟（核心矩阵，样式复刻 `§六` `table.s6`）**
   - 列：`品种` ｜ `最新库存` ｜ `可用天数` ｜ `5 年同周分位%` ｜ `本周 Δ` ｜ `近 4 周累计 Δ` ｜ `状态`
   - **可用天数口径**（渲染时现算不落库；注意单位同为千桶 ÷ 千桶/日 = 天）：
     - 商业原油可用天数 = `WCESTUS1 / mean4w(WCRRIUS2)`
     - 车用汽油可用天数 = `WGTSTUS1 / mean4w(WGFUPUS2)`
     - 馏分油可用天数 = `WDISTUS1 / mean4w(WDIUPUS2)`
   - **5 年同周季节性分位**：取过去 5 个完整日历年、ISO 周号相差 `<= 1` 周的历史值集合计算 `indicators.percentile_of(cur, hist)`；
     - 告警规则：`pct <= 15%` 红格告警（低库存/紧平衡）、`pct <= 35%` 橙格偏紧、`pct >= 80%` 浅绿（高库存宽松）；
     - 去库/累库微柱：去库（负 Δ）左绿（利多）、累库（正 Δ）右红（利空），与 `§六` 颜色语义完全统一。
   - **纯标准库 SVG 季节性带图（写入 `charts/`，复用 `charts.py` 风格）**：
     - 产出 3 张核心图（仅在数据 ≥ 52 周时生成，确保与 `<img>` 1:1 匹配零孤儿）：
       - `eia_crude_5y.svg`（美国商业原油库存 ex-SPR：5 年区间灰带 + 5 年中位虚线 + 今年实线 + 去年细线）
       - `eia_distillate_5y.svg`（美国馏分油/柴油库存 5 年季节带）
       - `eia_natgas_5y.svg`（Lower 48 天然气地下储库 5 年季节带）
     - 仅输出到 `charts/` 并立即被 `<figure><img src='charts/...svg' loading='lazy'></figure>` 引用。

2. **② 炼厂抢货与实体流动晴雨表**
   - 紧凑 4 指标横排卡片/简表：
     - **炼厂开工率 (`WPULEUS3`)**：最新值 %、较上周 Δ、5 年同周分位；
     - **美国原油产量 (`WCRFPUS2`)**：百万桶/日、YoY%；
     - **美国原油出口 (`WCREXUS2`)**：百万桶/日、4 周均值 YoY%（附注：直连 §一 BDTI/VLCC 吨海里）；
     - **成品油 4 周表观消费 (`WGFUPUS2` + `WDIUPUS2`)**：汽油/柴油分别列 4 周均量与 YoY%。

3. **③ EIA STEO 全球液体燃料供需平衡与修订考古（镜像 `§六` WASDE）**
   - **全球平衡表**：按当年与次年（及最近 4 个季度）聚合 `PAPR_WORLD`（产量）、`PATC_WORLD`（消费）、**隐含供需差 `产量 − 消费`（百万桶/日，负值=全球去库利多，正值=全球累库利空）** 以及 OECD 库存指标。
   - **STEO 修订考古表**：读取 `eia_steo_vintage` 最近两期不同月份的快照，列出当年与次年全球产量修订 Δ、消费修订 Δ、隐含供需差修订 Δ（标记 `⚠️ 缺口收紧` / `⚠️ 过剩扩大` / `基本持平`）；首份快照时展示待命说明（与 `§六` 一致）。

4. **机器可读摘要与周边联动**
   - `summary.py`：`build_summary(...)` 新增可选参数 `energy: dict | None = None`，输出 `summary["energy"]`（含 `weekly_as_of`、`crude_ex_spr_days`、`crude_pct_5y`、`distillate_pct_5y`、`natgas_pct_5y`、`refinery_util_pct`、`steo_latest_snapshot`、`steo_global_balance_mmbd`）；
   - `changelog.py`：`_WATCH_SPECS` 新增 `("eia_weekly", "eia_weekly", "week_end", "", "weekly", "九", "energy", "EIA 能源周报")` 与 `("eia_steo", "eia_steo_vintage", "snapshot_date", "", "monthly", "九", "energy", "EIA STEO 能源平衡")`；
   - `signals.py`：`§十` 状态表新增 `EIA · 石油与天然气周报`（周三/周四发布）与 `EIA STEO · 全球能源平衡`（月度 7–12 日发布）。

---

## 六、分阶段实施步骤（给本地 Agent 逐步执行）

> **执行纪律**：严格按阶段顺序推进；**每个阶段完成后运行该阶段的验收命令**，全绿后再进入下一阶段。

### 阶段 0（前置运维推荐，可独立先做）：给 `daily.yml` 补手动触发定向模式
避免后续开发调试期同日重跑 Action 误打其他 15 个接口：
- **改动文件**：`.github/workflows/daily.yml`、`src/cli.py`、`src/orchestrator/graph.py`、`Makefile`
- **实现要点**：
  1. `daily.yml` 的 `workflow_dispatch` 增加 `inputs`：
     - `mode`: choice `["full", "verify_only", "only_modules"]`，默认 `"full"`；
     - `modules`: string，默认 `""`（仅 `mode == "only_modules"` 时生效，逗号分隔白名单模块名，如 `"eia"`）；
  2. `schedule` 定时触发完全不受影响，始终走 `full`；
  3. `mode == "verify_only"`：跳过 `make daily`（零外部 API 请求、零 LLM Token），直接 `restore → make verify → publish/deploy-pages`；
  4. `mode == "only_modules"`：`src/cli.py orchestrate` 增加 `--only <mod1,mod2>` 参数（白名单校验 `COLLECTOR_BY_MODULE`，仅在 `only_modules` 非空时跳过规划器与护栏，只执行指定模块 + 其关联提取，再走 `make verify`）。
- **验收**：补单测覆盖 `--only` 参数校验与单模块扇出，跑 `make test` 全绿。

### 阶段 1：数据库 Schema、配置模板与密钥隔离底座
- **改动文件**：
  - `runtime/skills/kernel/db.py`（新增 3 张表 + `FRESHNESS_TABLES` 2 项）
  - `.env.example`（补充 `EIA_API_KEY=` 说明）
  - `compose.yaml`（`skill-runner` 透传 `EIA_API_KEY`，`orchestrator` 显式 `EIA_API_KEY: ""`）
  - `.github/workflows/daily.yml`（`.env` 写入步同步注入 `secrets.EIA_API_KEY`）
  - `runtime/tools/skill_runner.py`（`_NEED_EIA_KEY = frozenset({"eia"})`、`build_collector_env` 隔离注入、`_redact()` 补充 `EIA_API_KEY`）
  - `src/config.py`（`redact_secrets()` 补充 `EIA_API_KEY`）
  - `runtime/config.json`（新增 `"eia"` 配置块：起止日期、周报/STEO 序列清单与 2026–2027 STEO 发布日历）
- **验收**：在 `tests/test_security_hardening.py` 新增断言验证 `build_collector_env("portwatch")` 剥离 `EIA_API_KEY`、`build_collector_env("eia")` 仅对 `eia` 注入、`redact_secrets` 擦除 `EIA_API_KEY`；跑 `make test` 全绿。

### 阶段 2：实现第 16 个采集器 `src-eia` 并完成四处同步
- **新增/改动文件**：
  - `runtime/skills/src-eia/SKILL.md` *(新增)*
  - `runtime/skills/src-eia/collector.py` *(新增，纯标准库)*
  - `runtime/tp/__init__.py`（`_COLLECTORS` 新增 `"eia": "src-eia/collector.py"`）
  - `runtime/main.py`（`_GROUPS` 新增 `("eia", (("eia", "eia", "run"),))`）
  - `src/registry.py`（新增 `need_eia_key: bool = False`、`NEED_EIA_KEY` 及 `eia` 的 `CollectorSpec`）
  - `runtime/skills/tp-collect/collectors.md`（现役表增至 16 个、10 个域，保留 `## 停采档案`）
- **实现要点**：
  1. **先跑实盘探针**：用本地 `.env` 的 `EIA_API_KEY` 对 `api.eia.gov/v2/` 逐一校验第四节全部序列的路由、`series`/`seriesId` 与单位；
  2. 实现 `run(conn, cfg, backfill=False)`：无 Key 时打印中性跳过日志返回 0；支持 `X-Api-Key` 请求头、自动分页、429/5xx 退避、增量 16 周 / 全量回填、STEO 双触发落 `eia_steo_vintage`；
  3. 确认单源命令 `docker compose run --rm --no-deps skill-runner python3 main.py run eia --backfill` 可完整拉通近 10 年周报与 STEO 历史。
- **验收**：新增 `tests/test_eia_collector.py`（mock HTTP 响应，覆盖 `X-Api-Key` 请求头、禁止 URL 拼 Key、无 Key 优雅跳过不触发静默失败标记、分页合并、STEO 双触发快照不重复写），跑 `make test` 含 `tests/test_registry.py` 全绿。

### 阶段 3：接入 LangGraph 编排菜单与节律规划器
- **改动文件**：
  - `src/orchestrator/planner.py`（提示词 15→16 个采集器；`deterministic_plan` 新增 `eia` 节律：每周三/周四发布窗或 `age >= 10` 时运行，以及命中 `steo_release_dates` 次日 0–2 天窗且未落快照时强制选中）
  - `src/orchestrator/menu.py`（若需传递 `steo_release_dates`，或复用与 `wasde_release_dates` 同源加载方式）
  - `tests/test_orchestrator.py`、`tests/test_prompt_render.py`（同步更新测试夹具中的 `eia_weekly` / `eia_steo_vintage` 键与提示词渲染单测）
- **验收**：跑 `make orchestrate-dry` 观察 `eia` 在周三/周四 vs 周末的选中/跳过行为符合预期；跑 `make test` 全绿（重点核验 `tests/test_prompt_render.py`）。

### 阶段 4：实现控制台独立章节 `§九` 与 5 年季节性带图
- **新增/改动文件**：
  - `runtime/skills/tp-console/sections/energy.py` *(新增)*
  - `runtime/skills/tp-console/charts.py`（新增纯标准库 `seasonal_band_chart(...)`：5 年 min-max 灰带 + 中位虚线 + 今年实线 + 去年细线，供 `energy.py` 调用）
  - `runtime/skills/tp-console/reality_console.py`（挂载 `§九` `#energy` 隔离渲染与 `summary.json` 传参，顶栏导航同步）
  - `runtime/skills/tp-console/sections/signals.py`（顺延为 `§十` `#s10` 并在发布状态表补充 EIA 两行）
  - `runtime/skills/tp-console/summary.py`、`changelog.py`、`console_ui.py`（可选 CSV 导出、`summary["energy"]`、`_ALLOWED_ANCHORS` 加 `"energy"` / `"s10"` 保留 `"s9"`、`_WATCH_SPECS` 登记）
  - `src/research/brief.py`（`_ALLOWED_ANCHORS` 同步）
  - `tests/test_eastasia_migration.py`（更新原 `§九` 标题/锚点的 4 处断言）
- **验收**：
  - 跑 `make verify`，确认生成 `runtime/reality_console/index.html` 与 `charts/eia_*.svg`，且 `bash runtime/skills/tp-console/scripts/accept.sh` 全部 PASS（零孤儿图、零缺失图、CSV 哈希连跑幂等、`summary.json` 无 HTML 泄漏）；
  - 本地 `python3 -m http.server 8642 --bind 127.0.0.1 --directory runtime/reality_console` 浏览器验收桌面与移动端布局。

### 阶段 5：确定性守门 `tp-verify` 接入
- **改动文件**：`runtime/skills/tp-verify/verifier.py`
- **实现要点**：新增 `_det_eia(conn)` 并注册进 `run()`：
  1. 物理不变式：`WCESTUS1 > 0` 且同周 `W_EPC0_SAX_YCUOK_MBBL < WCESTUS1`；`0 < WPULEUS3 <= 105`；`WCRFPUS2 > 0`；`NW2_EPG0_SWO_R48_BCF > 0`；
  2. STEO 量级带：`PAPR_WORLD` 与 `PATC_WORLD` 位于 `[50, 150]` 百万桶/日；
  3. 异常跳变守卫：商业原油库存单周环比 `|>15%|` 标 `needs_review` 留痕 `cross_verify`。
- **验收**：在 `tests/test_cross_verify.py` 补 EIA 正常与异常用例，跑 `make test` + `make verify`。

### 阶段 6：新增只读研究 Skill 与 MCP 检索联动
- **新增/改动文件**：
  - `src/research/skills/energy-stocks-steo-chain/SKILL.md` *(新增，第 10 个研究 Skill)*：
    - 写明表结构、单位换算红线（千桶 vs 千桶/日 vs Bcf vs 百万桶/日）、发布滞后；
    - 内置 3 条只读 SQL 模板（① 最新能源周度库存与近 4 周去库/累库 + 炼厂开工；② `eia_steo_vintage` 最近两期全球产需差修订对比；③ 能源周报联动 `chokepoints_daily` 霍尔木兹/黑海油轮与 `freight_daily` BDTI/BCTI）；
  - `src/skills/loader.py`（补充能源/原油/天然气/炼厂/开工率/库欣/柴油/EIA/STEO 同义词）；
  - **注意**：保持固定 6 个原子 MCP 工具数量绝对不变！
- **验收**：在 `tests/test_console_integrity_and_skills_eval.py` 的 `_seed_full_db` 补充 EIA 种子数据，新增 3 组中英文检索 Top-1 基准用例，验证全部 10 个研究 Skill 的 SQL 模板在真实 Schema 下执行通过且均返回 `>= 1` 行。

### 阶段 7：全量测试、文档同步与交接复审清单
- **同步文档**：`README.md`、`AGENTS.md`、`docs/ARCHITECTURE.md`、`runtime/skills/README.md`、`runtime/skills/tp-console/SKILL.md`（同步 15→16 采集器、9→10 域、12→13 主机组、9→10 节、9→10 研究 Skill）。
- **必须全部通过的验证命令**：
  ```bash
  make test                                              # 全量单测、安全回归、提示词渲染与 Skill 基准
  make check                                             # 环境与权限自检
  make orchestrate-dry                                   # 编排菜单预演
  make verify                                            # 断网守门、控制台生成与库备份
  bash runtime/skills/tp-console/scripts/accept.sh       # 零孤儿 SVG、CSV 幂等与 summary.json 校验
  ```

---

## 七、交回复审时重点核查的 6 件事

本地 Agent 完成后，交回统一 Review 时会重点核对以下 6 项：
1. `EIA_API_KEY` 是否 100% 仅走 `X-Api-Key` 请求头、未拼入任何 URL、且在 `orchestrator` / 日志 / 报告中彻底脱敏；
2. `runtime/` 下是否零第三方依赖导入；
3. 5 年同周季节性分位与可用天数公式是否准确（千桶 ÷ 千桶/日 = 天，严防量级错 1000 倍）；
4. `eia_steo_vintage` 双触发是否幂等（连续重跑不产生冗余重复快照）；
5. `§九` 全字段 HTML 转义、零 `<script>`、空库降级与 SVG 零孤儿；
6. 现有全部 194+ 单测无弱化且新增测试全绿。

---

## 八、实施核对记录（2026-12-21 实盘探针与阶段 0–7 落地结果）

> 本节为本地 Agent 按「零 → 七」逐阶段落地后的核对留痕，供最终复审对照；所有结论均来自对 `api.eia.gov` 的只读实盘探针（Key 仅经 `X-Api-Key` 请求头）。

### 8.1 传输层结论（修正本设计的两处预设）

1. **`X-Api-Key` 请求头可用**（尽管 EIA 官方文档只写了 `?api_key=` 查询参数）：应用层接受请求头鉴权，Key 全程不进 URL、不进日志（`_redact_key()` + `src/config.py:redact_secrets` 双重脱敏）。
2. **真正的 403 根因是 `User-Agent`，不是鉴权方式**：EIA 前置的 Akamai 边缘对「携带有效 Key 但 UA 不以已知 HTTP 库开头」的请求统一回 `403 Access Denied`（非 JSON）。`net.TP_UA` 必被拦；受控实验证实 `Python-urllib/`、`curl/`、`python-requests/` 前缀均放行。采集器固定使用 `Python-urllib/<主.次> trade-pulse/0.1 (personal research)`，并在 403 非 JSON 时给出「疑边缘风控拦截：UA 须为 `Python-urllib/` 前缀」的提示。首次探针曾误判为「请求头鉴权被拦」，已更正。
3. 因此本设计「红线 2（仅 `X-Api-Key`）」原样保留，未改用查询参数。

### 8.2 探针核实的数据口径（已固化到 `runtime/config.json` 与 `src-eia/collector.py`）

- **必须显式传 `data[]=value`**，否则响应没有 `value` / `units` 列；**必须显式 `sort[0][column]=period&sort[0][direction]=asc`**，默认顺序并非时间升序。
- 分页：`length` 上限 5000，`offset` 翻页在显式排序下确定；读 `response.total` 判定是否还有页。全史响应约 1 MB、慢链路单次约 45 s；增量（约 17 行）很快。
- `start` 为包含式下界：周报传 `YYYY-MM-DD`，STEO 传 `YYYY-MM`（含该月）。
- 周报路由：库存/产量/出口/表观消费在 `petroleum/sum/sndw/data/`；炼厂开工率与炼厂原油投入在 `petroleum/pnp/wiup/data/`（`sum/sndw` 亦有）；天然气储库 `NW2_EPG0_SWO_R48_BCF` 在 `natural-gas/stor/wkly/data/`（`BCF`）。周报行键为 `period`（周五）/ `value`（字符串）/ `units`（复数）。
- STEO 路由 `steo/data/`，唯一有效 facet 为 `facets[seriesId][]`：`PAPR_WORLD` / `PATC_WORLD`（`million barrels per day`）、`PASC_OECD_T3`（`million barrels, end-of-period`）；`PASC_OECD` 不存在。STEO 行键为 `period`（`YYYY-MM`）/ `value` / `unit`（单数）。单位与预期不符时采集器拒写（`parse_rows` 抛错），守住「严防量级错 1000 倍」。
- STEO 发布日历（12:00–12:15 ET，UTC 次日晨跑起可见）共 24 期写入 `config.json:steo_release_dates`（2026-01-13 … 2027-12-07）。

### 8.3 落地与验收结果

| 阶段 | 结果 |
|---|---|
| 0 定向模式 | `--only` / `make only ONLY=` / `workflow_dispatch(mode, modules)`；未知采集器在 CLI 层报错退出 2 |
| 1 Schema 与密钥隔离 | `eia_weekly` / `eia_steo` / `eia_steo_vintage` 三表 + FRESHNESS；`EIA_API_KEY` 仅注入 `eia` 子进程，`orchestrator` 显式置空、`verifier` 零密钥断网 |
| 2 采集器 | `src-eia/collector.py` 纯标准库；实盘增量 187 周报行 + 144 STEO 行，首份快照 `2026-12-21`；回填 11 序列 × 572 周（2016-01-01 → 2026-12-11）+ STEO 84 期（2021-01 → 2027-12）；库保持 `DELETE` 日志模式 |
| 3 编排接入 | 16 采集器菜单；`eia` 周四/五发布窗 + ≥14 天兜底；STEO 发布窗护栏 |
| 4 控制台 | `§九 #energy`（库存矩阵 / 炼厂流动 / STEO 平衡与修订考古 / 3 张季节带图），`§九 发布状态` 顺延为 `§十 #s10`；`make verify` + `accept.sh` 全 PASS（163 图零孤儿零缺失、11 CSV 幂等） |
| 5 守门 | `_det_eia`：量级带、库欣 < 同周商业原油、开工率 `(0,105]`（`<40%` 记 `needs_review`）、STEO `[50,150]`、原油库存单周 `\|>15%\|` 跳变留痕；真实 11 年数据零告警 |
| 6 研究 Skill | 第 10 个研究 Skill `energy-stocks-steo-chain`（3 条只读 SQL 模板实库执行 ≥1 行）；检索 Top-1 基准 27 → 30 组全绿；MCP 固定 6 工具不变 |
| 7 全量验证 | 见交回复审清单 |

### 8.4 实施中额外加固的两点（超出原设计）

- 控制台 §九 对库内日期做**严格 10 位 ISO 校验且不截断**：截断会让 `2026-12-11'><script>` 伪装成合法日期混入序列并成为「最新值」，单测已覆盖。
- 变更日志 `_WATCH_SPECS` 对 `eia_weekly` 仅在**新一周落地**时上报，纯历史回填不计入「月报更新」，避免刷屏。

### 8.5 生成验证包时发现并修复的缺陷

- **STEO 季度列取错月份**：`_steo_periods` 曾把季度月份写成 `q + 1 + i`（应为 `q * 3 + 1 + i`），导致「2026Q4」实际取 2–4 月、仅 Q1 正确。原单测用全年同值的月度夹具，各季度均值恰好相等而未暴露。已修复并新增回归用例 `test_steo_quarters_use_real_calendar_months`（逐月递增夹具 + 跨年/年中/年末三种日期），同时在验证包生成脚本里加入不变量自检「四个季度均值再平均 = 年度均值」。
- 算法与输出的独立验证包见 `docs/EIA_ENERGY_VERIFY_PACKET_<YYYYMMDD>.md`（由 `scratch/build_eia_verify_packet.py` 只读生成）。
- **复核反馈（2026-12-22，规则层 §0–§2.12）修复的 3 处边界**：
  1. 5 年同周分位的历史池改按 **ISO 年**筛选（与季节带图同口径）并做 **周号跨年环绕**（第 1 周 ↔ 第 52/53 周）。旧规则按日历年且不环绕：在 2027-01-01 这类跨年周历史池只剩 5 个样本（低于下限 8），还会把上周自己的观测混入"历史"。
  2. 流量表同比配色改为**按价格含义**（需求侧增长=利多·绿、供给侧增长=利空·红），不再照搬库存的"负绿正红"符号配色；表下写明规则。
  3. 护栏：可用天数的分母（流量）未覆盖到库存周时，格内明示「分母滞后 n 周」并把分母截止日写入 `summary.json`；STEO 期号须为严格 `YYYY-MM`；季度/年度均值与修订考古的年度均值须月份齐全，缺月留空。

## 九、扩展落地记录：IEA OMR / OPEC MOMR 月报与三机构供需平衡对照（2026-12-22）

§九 ④「三机构全球供需平衡对照」把 EIA STEO 与 IEA《Oil Market Report》、OPEC《Monthly Oil Market Report》的全球供需隐含平衡并排。本节记录落地结果、与原扩展方案的差异以及仍待维护者决定的事项。

### 9.1 开工前探针结论（决定了取数通道）

- `www.iea.org` 与 `www.opec.org` 均在 **Cloudflare 托管挑战**（`cf-mitigated: challenge`，「Just a moment…」）之后：容器内 `net.fetch`（如实 UA）、curl、OPEC 静态 PDF 路径一律 403；本机代理未监听；archive.org 不可达。纯标准库 HTTP 客户端无法通过 JS 挑战。
- 真实浏览器可读到 IEA 12 月月报公开摘要页（Highlights + Pressure points，含 2027 年供需水平与两年同比变化）；OPEC 月报页停在验证页。**未做**任何绕过：不伪装 UA、不点击验证控件、不经第三方代理。
- 因此取数以**投喂箱**为首选通道：`runtime/data/inbox/oil/<source>-<YYYY-MM>.txt`（人工把浏览器里读到的页面正文存成文件），下次运行自动留档并触发提取；HTTP 仅作巡检日（周一/周四）单次尝试，被拦即中性降级。

### 9.2 与原扩展方案的差异（及理由）

| 原方案 | 实际落地 | 理由 |
|---|---|---|
| 新表 `oil_balance_doc`（原文、sha256、extract_status） | **复用** `text_archive`（`source=iea_omr\|opec_momr`，`item_key=报告期号`）+ `llm_extract_log` | 现有「留档 + 按缩减后 `content_hash` 去重 + 审计」机制已完整覆盖其职责，避免第二套防重复提取逻辑；原文 sha256 去重落在采集器层 |
| 新表 `oil_balance_snapshot`，PK `(source, report_month, period)` | 照建；另带 `release_date` / `source_url` / `fetched_at` | 期号=发布月；`period` 为日历年；`balance = supply − demand` 由代码现算 |
| `source ∈ {'iea','opec'}` | `iea_omr` / `opec_momr` | 与装载名、`text_archive.source`、`llm_extract_log.source`、`extract_source` 同一命名空间 |
| LLM 产出当年与下一年共 8 个数值 + 单条 `evidence_quote` | 一份月报按「报告期\|目标年份」拆成**两个提取条目**，每个条目 4 个数值字段**各自带逐字引文**；`evidence_quote` 由代码从原文定位 | 沿用引擎「字段级引文锚定」这一更强的证据链；一次只提一个年份可显著降低串年概率 |
| `evidence_quote` 须在原文命中否则 `needs_review` | 证据句**构造即原文子串**（含目标年份且命中最多所提数值的句子）；若引文靠省略号跨句拼接、没有任何一句同时含年份与数值 → 拒写 | 守门由「事后校验」升级为「构造保证 + 定位失败即拒」 |
| `key_note` ≤80 字 | ≤**160 字符**，且必须是**原文连续片段**（`text_fields` 新能力） | 英文摘要句普遍 80–150 字符（真实样本首句即 86）；要求逐字命中杜绝模型自由撰写 |
| 量级守门 supply/demand ∈ [50,150]、同比 ∈ [−15,15] | 照办（`FieldSpec` 上下界） | 另加：引文须含目标年份（串年防护）、英文方向词与正负号一致、同报告相邻两年「水平差 ≈ 同比变化」（容差 0.15） |
| 采集器直接 HTTP 抓取 | 投喂箱留档 + 巡检日如实 UA 单次请求，被拦中性降级 | 见 9.1；不设 `need_proxy` |
| `_det_oil_consensus` | `oil_consensus`：量级带、平衡恒等式、证据句/摘要句命中、三机构方向相反或极差 > 1.5 → `needs_review` | 另校验 `key_note` 命中与长度 |
| （未提及）空表对线上告警的影响 | 注册表新增 `manual_feed` 标记；`alert_issue.py` 对「人工投喂源 + 从未出数」的 `(空/缺表)` 行只在正文「待投喂源」留痕，不触发告警 | 告警脚本只要有一行超期表就会挂置顶 Issue；线上没有投喂通道，不处理就会从上线第一天起永久挂一条告警、淹没真实故障。规则刻意收窄：曾出数后断更照常告警，非人工投喂源的空表（如未配 Key 的 `eia_*`）照常告警，注册表加载失败退回全部告警 |

### 9.3 落地与验收

- **采集层**：`runtime/skills/src-oil/reports.py`（第 17、18 个采集器，入口 `run_iea_omr` / `run_opec_momr`）；注册表 18 个采集器 / 15 个主机组；`oil_balance_snapshot` 新鲜度按机构分片（`TABLE_PARTITION_COLS`，IEA/OPEC 互不遮蔽）；规划器按发布月判节律（当月期已留档或未到 10 日跳过，空表/超期由护栏强制运行）。
- **提取层**：`engine.py` 新增两个**默认关闭**的可选扩展（`SourceSpec.check_quotes` 引文复核钩子、`SourceSpec.text_fields` 原文摘录型字段），既有两源的提示词与行为逐字节不变；`specs.py` 新增 `iea_omr` / `opec_momr` 两源。反例句式取自各机构公开摘要的真实写法，但**数值刻意改写**——不得把任何一期的答案写进常驻提示词。
- **控制台**：§九 ④ 三机构对照（EIA 取 STEO 当年 12 个月齐全的年均；IEA/OPEC 取最新一期；平衡负=去库·利多·绿、正=累库·利空·红；均值/极差仅 ≥2 家出数；缺失留空、无月报显示「⏳ 月报待采集」），写入 `summary.energy.consensus_balance_mmbd`，④ 独立 `try/except`；§十 新增 IEA/OPEC 月报两行与公告腿状态；CSV 新增 `oil_balance_snapshot`；变更日志按机构分 watch。
- **实盘**（本地库，真实模型 `glm-5.3`）：IEA 2026-12 期两年份一次提对、零待复核——2027 年供给 106.9 / 需求 104.4 / 隐含平衡 **+2.5**、同比 +5.6 / +2.2；2026 年原文只给同比（需求 −2.7、供给 −5.0），水平**如实留空**（未倒推出 102.2）。`oil_consensus`：EIA STEO 2027 平衡 +3.80 vs IEA +2.50，极差 1.30 ≤ 1.5 → 通过。
- **验证**：全量 271 项通过（带 `.github` / `Makefile` / `compose.yaml` 挂载时 271 通过；`make test` 不带挂载时 268 通过 + 3 项挂载依赖用例按设计跳过）；新增 `tests/test_oil_balance.py` 26 项（证据句未命中 / 量级越界 / 仅 EIA 时 ①–③ 对改造前基线逐字节零回归 / 三家齐备的均值极差配色 summary / 串年·方向词·心算·伪造摘要拦截 / 跨年算术不变式与修订链 / 注入围栏 / skill-runner 两阶段契约 / 渲染隔离与 XSS / 守门 / 规划器与分片新鲜度 / 告警 Issue 留痕口径），四个守门的变异检查均按预期变红；`make verify` 511 项（告警数与改动前持平）、`accept.sh` 全 PASS（163 图零孤儿、12 CSV 幂等）、`make orchestrate-dry` 正确判 `iea_omr` 为「当月期已留档」。

### 9.4 落地过程中修掉的三个真实缺陷

- **菜单待提统计关联错位**：待提数原按 `text_archive.item_key = llm_extract_log.item_key` 等值关联，而月报留档键（`2026-12`）与审计键（`2026-12|2026` / `2026-12|2027`）不同，导致留档行永远关联不到审计记录——菜单恒显「待提 1」并每日排一个空提取通道。已改为以规约 `list_keys`（提取条目的单一事实源）逐条对照审计日志，与 `/extract/prepare` 真正同口径。
- **浮点尾巴落库**：平衡与修订量曾存成 `2.799999999999997` / `-0.29999999999999716`，已统一取整 4 位（与引擎 `round(db_val, 4)` 一致）。
- **空表会永久挂起线上告警**：告警脚本把 `ERRORS-*.md` 里任何一行超期表都算作告警条件，而两源在线上没有任何取数通道，等于上线即永久告警。已按 9.2 末行收窄，并补回归（仅留痕 / 叠加真实超期时的留痕与告警拆分 / 注册表不可达时退回全部告警）。

### 9.5 仍待维护者决定的事项

1. **线上（GitHub Actions）取数通道**：投喂箱 `runtime/data/inbox/oil/` 属于 `runtime/data/*`（不入 Git），只对本地库生效；在线库目前只有 `opec_momr`/`iea_omr` 两个采集器的巡检请求（会被源站拦截并中性跳过）。要让线上控制台也出现 IEA/OPEC 行，需要另定通道（例如把月报正文以文件形式纳入仓库、或给 Action 增加一个人工投喂入口）——未替维护者做此决定。
2. **OPEC 一侧没有真实样本**：源站月报页在真实浏览器里也停在验证页，`opec_momr` 的规约只用**合成样本**做过回归；拿到第一期真实正文投喂后，应先看 `llm_extract_log` 的裁决与 `oil_consensus` 结果，再决定是否微调口径规则。
3. **空表期的超期留痕**：某机构尚无任何月报时，`oil_balance_snapshot:<source>` 会每天出现在 `ERRORS-*.md` 的表龄期超期清单里（`(空/缺表)`，如实状态）；自 9.4 的修复起它**不再**单独挂起置顶告警 Issue（仅当 Issue 因其它原因存在时在正文「待投喂源」留痕），投喂第一期后清单里即消失。若维护者希望空表也告警，去掉两源注册表项上的 `manual_feed=True` 即可。
4. **GitHub Secret `EIA_API_KEY`** 仍需维护者自行添加（见 §零）；本地 `tp-agent-proxy-relay-1` 旧容器未动。
