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
- 请求头统一带 `X-Api-Key: <EIA_API_KEY>` 与 `User-Agent: <net.TP_UA>`，绝不把 Key 放进 URL。

### 4.2 核心采集序列清单（写入 `runtime/config.json` 的 `"eia"` 段）

| 逻辑分类 | 序列 ID | EIA API v2 路由 | Facet 键 | 含义与预期单位 | 业务用途 |
|---|---|---|---|---|---|
| 商业原油库存 | `WCESTUS1` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国商业原油期末库存（**剔除 SPR**），千桶 | 核心库存时钟主线（类比 Ex-China） |
| 库欣原油库存 | `W_EPC0_SAX_YCUOK_MBBL` | `/v2/petroleum/stoc/wstk/data/` *(探针确认是否亦在 `sum/sndw`)* | `series` | WTI 交割地库欣原油库存，千桶 | 交割逼仓/现货贴水前瞻 |
| 车用汽油库存 | `WGTSTUS1` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国车用汽油总库存，千桶 | 成品油出行消费库存 |
| 馏分油库存 | `WDISTUS1` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国馏分油（柴油/取暖油）库存，千桶 | 工业与货运真实景气锚 |
| 炼厂开工率 | `WPULEUS3` | `/v2/petroleum/pnp/wiup/data/` *(或 `sum/sndw`)* | `series` | 美国炼厂可运转产能利用率，% | 判断“炼厂抢不抢货” |
| 炼厂原油投入 | `WCRRIUS2` | `/v2/petroleum/pnp/wiup/data/` *(或 `sum/sndw`)* | `series` | 炼厂净原油投入量（Crude Runs），千桶/日 | 计算商业原油**可用天数**分母 |
| 美国原油产量 | `WCRFPUS2` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国原油田间产量，千桶/日 | 监测页岩油供给压制 |
| 美国原油出口 | `WCREXUS2` | `/v2/petroleum/sum/sndw/data/` | `series` | 美国原油出口量，千桶/日 | 联动 §一 BDTI / VLCC 吨海里 |
| 汽油表观消费 | `WGFUPUS2` | `/v2/petroleum/sum/sndw/data/` | `series` | 汽油隐含消费，千桶/日 | 计算汽油可用天数与需求同比 |
| 馏分油表观消费 | `WDIUPUS2` | `/v2/petroleum/sum/sndw/data/` | `series` | 馏分油（柴油）隐含消费，千桶/日 | 计算柴油可用天数与工业需求同比 |
| 地下储气库 | `NW2_EPG0_SWO_R48_BCF` | `/v2/natural-gas/stor/wkly/data/` | `series` | Lower 48 地下工作天然气库存，Bcf | 天然气 5 年季节性分位 |
| 全球液态产量 | `PAPR_WORLD` | `/v2/steo/data/` | `seriesId` | 全球石油与液态燃料总产量，百万桶/日 | STEO 全球供需平衡供给侧 |
| 全球液态消费 | `PATC_WORLD` | `/v2/steo/data/` | `seriesId` | 全球石油与液态燃料总消费，百万桶/日 | STEO 全球供需平衡需求侧 |
| OECD 商业库存 | `PASC_OECD_T3` *(探针核实实际 STEO ID，如 `PASC_OECD` / `PASC_OECD_T3`)* | `/v2/steo/data/` | `seriesId` | OECD 商业石油库存（百万桶或可用天数） | 全球可贸易缓冲厚度 |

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
