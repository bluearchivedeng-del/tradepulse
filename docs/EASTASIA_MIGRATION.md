# 东亚外贸快源（`ship-pulse`）迁移说明

本文档记录将独立项目 `ship-pulse`（韩国·台湾·越南官方月度/旬度进出口）并入 `tradepulse`（`patient/` + 控制台 §九）后的密钥清单、代理约定、历史数据迁移与 CI 接入事项。迁移日期：2026-12-01；后续复查、退役精简与统一 DB 对齐见 §6–§9。

---

## 1. 密钥（Key）清单与安全规范

> **安全红线**：所有密钥均不得硬编码进 `patient/config.json` 或提交到 Git；统一写入根目录 `.env`（全部密钥的唯一真源，受 `.gitignore` 保护）；采集容器读取由 `make env-split` 从它生成的 `patient/.env`，并在 `src/config.py` 中纳入脱敏清单与子进程环境剥离范围。

| 环境变量名 | 所属采集器 | 用途 | 传递方式 | 配置位置 | 是否必填 |
|---|---|---|---|---|---|
| `COMTRADE_KEY`（已退役） | `src-koreahs`（2026-12-02 退役，见 §7） | 原 UN Comtrade v1 订阅 API；现已下线，仅在 `src/config.py` 与 `run_one.py` 保留防泄漏脱敏与剥离 | — | 不再接入现役环境 | 无需配置 |
| `KOREA_AI_*`（已下线） | `src-koreacustoms`（2026-12-02 精简，见 §9） | 原韩国旬报 AI 双轨互验（控制台零消费）；已移除运行时接线，仅在 `src/config.py` 与 `run_one.py` 保留对遗留 `KOREA_AI_API_KEY` 的脱敏与剥离 | — | 不再接入现役环境 | 无需配置 |
| `FAS_API_KEY`（原有） | `src-esr` | USDA FAS 周度出口销售 API | HTTP 请求头 `X-Api-Key` | 根目录 `.env`（经 `patient/.env` 注入采集容器） | 原有（缺省回退 `DEMO_KEY`） |

原 `ship-pulse/config.json` 的 `korea_ai` 节（`base_url`/`api_key`/`model`）**未迁入** `patient/config.json`——`read_runbook` 会把 config 节区暴露给 LLM，凭据一律走环境变量。

---

## 2. 代理约定（与 `patient/` 既有约定对齐）

`patient/` 的约定是：`main.py collect` 默认直连；受限网络下由 `tools/daily.sh` 通过 `TPA_DAILY_PROXY` 对 `NEED_PROXY` 模块做代理补跑，采集器一律通过环境变量 `http(s)_proxy` 识别代理。原 `ship-pulse` 在 `config.json` 里硬编码的 `koreaten.proxy` / `taiwan.proxy = http://127.0.0.1:7897` 已清空为 `""`（留空 = 跟随环境变量；仍可显式填写代理 URL 覆盖），代码内的 `127.0.0.1:7897` 默认值一并移除。

| 采集器 | 主机 | 代理 | 说明 |
|---|---|---|---|
| `koreacustoms` | `www.customs.go.kr` | 直连 | 外部交叉验证走 `news.google.com`，直连失败后按环境代理重试 |
| `koreaten`（已退役） | `www.customs.go.kr` / `web.archive.org` | — | 已于 2026-12-02 移入 `RETIRED`（控制台零消费 `korea_tenraw`），见 §9 |
| `koreamotie` | `www.motir.go.kr` | 直连 | |
| `koreahs`（已退役） | `comtradeapi.un.org` | — | 已于 2026-12-02 移入 `RETIRED`，见 §7 |
| `koreakcs` | `tradedata.go.kr` | 显式直连 | 代码内 `ProxyHandler({})`，不受代理影响 |
| `taiwan` / `taiwanitem` | `www.mof.gov.tw` / `service.mof.gov.tw` | 需代理 | `NEED_PROXY=True`（ship-pulse 手册写作 `moffinance.gov.tw`，采集器代码实访的是 `mof.gov.tw` 两个子域） |
| `vietnam` / `vnfast` | `www.nso.gov.vn` | 直连 | |

`tools/daily.sh` 代理补跑段：`taiwan run`、`taiwanitem run`，以及仅重跑验证段的 `koreacustoms verify_pending`。

---

## 3. 历史数据与运行产物迁移清单

初始于 2026-12-01 从 `../ship-pulse/data/` 无损迁入 `patient/data/`（均为运行期产物，不入库）；2026-12-02 退役 `src-koreahs` 与 `src-koreaten` 后已统一收敛为 **SQLite 单库 12 张现役东亚表**（不再依赖本地附件/缓存目录）：

1. **现役 SQLite 12 张业务表**（已并入 `patient/data/trade_pulse.db` 并随 Release `snapshots` 的 `db-YYYYMMDD.gz` 跨次持久传递）：
   - 韩国：`korea_flash`、`korea_verify`、`korea_motie`、`korea_kcs_monthly`、`korea_kcs_item`、`korea_kcs_partner`
   - 台湾/越南共用：`partner_monthly`
   - 台湾：`tw_verify`、`tw_item`、`tw_item_partner`
   - 越南：`vn_item_monthly`、`vn_fast_monthly`
2. **已随退役清理的初期迁移产物（2026-12-02）**：
   - `korea_hs_monthly`（原 `src-koreahs`）与 `korea_tenraw`（原 `src-koreaten`）两张表已连同更早期退役表（`esr_daily`、`grain_daily`）从本地生产库与 Release `snapshots`（`db-20261202.gz` 起）彻底移除并 `VACUUM`。
   - 原 `src-koreaten` 对应的 `patient/data/korea/attach/`（544 份附件）与 `patient/data/cache/wayback_cdx.json`（CDX 缓存）已从本地磁盘清理，现役采集器不再往 SQLite 之外写入数据文件。

---

## 4. 新增 Skill 与控制台入口

- **现役采集器 Skill（7 个）**：`patient/skills/src-{koreacustoms,koreamotie,koreakcs,taiwan,taiwanitem,vietnam,vnfast}/`（各含 `collector.py` + `SKILL.md`；初期一同迁入的 `src-koreahs` 与 `src-koreaten` 已于 2026-12-02 退役移除，见 §7、§9）。
- **公共支撑**：`patient/skills/kernel/biffread.py`（纯标准库 BIFF8 `.xls` 解析器）、`patient/skills/tp-console/krzh.py`（韩→中翻译层，确保控制台零韩文）。
- **控制台章节**：`patient/skills/tp-console/eastasia_section.py`（图表件 `ea_charts.py`）渲染为 `reality_console/index.html` 最后一节 **§九、东亚外贸晴雨表（韩国·台湾·越南）**，6 张 SVG 图表输出至 `reality_console/charts/ea_*.svg`；§八 发布状态表与「〇、本次运行动态」已纳入东亚各表。

---

## 5. CI（`.github/workflows/daily.yml`）接入事项

1. **仓库 Secret**：东亚 7 个现役公开数据源均**免 API Key**，无需新增 CI Secret（`src-koreahs` / `COMTRADE_KEY` 与 `src-koreaten` / `KOREA_AI_*` 已于 2026-12-02 退役精简，见 §7、§9）。
2. **历史数据统一由 SQLite 快照承载**：CI 的数据库来自 Release「snapshots」的 `db-YYYYMMDD.gz`（`db-20261201.gz` 起已含全部 12 张现役东亚表完整历史）。日常 `daily.yml` 恢复快照后，全部东亚采集器均按 SQLite 已有历史执行**增量更新 / 局部缺失回补**，不再触发全量重采。
3. **回归测试**：`tests/test_eastasia_migration.py`（东亚板块 XSS 转义 / 半份数据 / 故障隔离 / 增量逻辑 / Agent 侧约定）与 `tests/test_registry.py::test_collector_outbound_hosts_registered`（采集器出站主机必须登记在白名单）随 `ci.yml` 的 `pytest tests -q` 执行。

---

## 6. 迁移复查修订记录（2026-12-01）

| # | 发现 | 处置 |
|---|---|---|
| 1 | 注册表台湾端点按 ship-pulse 手册登记为 `www.moffinance.gov.tw`，采集器代码实访 `www.mof.gov.tw` / `service.mof.gov.tw`，探针与补丁白名单均会拒绝真实主机 | 端点改为 `www.mof.gov.tw`，`service.mof.gov.tw` 与 `web.archive.org` 登记为次级官方主机；新增主机白名单回归测试 |
| 2 | 月度键（`YYYY-MM`）的新鲜度按月首日起算，原容忍 45 天会让按期发布的月度表当天即误报 | 月度表容忍改为 90/100/120 天，并补哨兵阈值回归测试 |
| 3 | `config.json` 硬编码本机代理、代码内置 `127.0.0.1:7897` 默认值，与 `TPA_DAILY_PROXY` 约定不一致，CI 直连形态下会误连 | 清空为跟随环境变量；补跑段接入东亚代理腿 |
| 4 | CI 的 `patient/.env` 只写 `FAS_API_KEY` | `daily.yml` 增写 `COMTRADE_KEY`（Secret 存在时） |
| 5 | 附件登记路径为旧仓库绝对路径，迁移/容器下判不出已归档 | `_local_attach` 按文件名解析；`run` 增量窗；只读沙箱下落盘失败不中断 |
| 6 | 原 `console.py` 对外部字段零转义，且半份数据会在 KCS 未到时抛异常拖垮整页 | DB 边界统一转义（JSON 列逐叶子）、部分数据守卫、§九 故障隔离、全字段 XSS 探针回归 |
| 7 | 东亚采集器吞异常后以退出码 0 结束，失败措辞不在 Agent 静默失败标记内 | `src/graph/nodes.py` 标记表补充 `失败:`/`失败(`/`页失败`/`解析失败` |
| 8 | 文档计数（8 个技能/12 张表/八节）与标题层级（台越子块为 h2）未同步 | 同步 AGENTS/README/SECURITY/SKILL；台越子块降为 h3、小节为 h4 |
| 9 | Agent 单跑复现默认 300s 超时；实测增量 `koreakcs` ≈232s、`vietnam` ≈194s，网络稍慢即被误判为「超时=故障复现」 | `CollectorSpec.replay_timeout` + `registry.REPLAY_TIMEOUT`（koreakcs 900s、vietnam 600s），`run_one.run_collector` 缺省取登记值 |
| 10 | 附件盘不随数据库快照走，CI 冷档案下 `koreaten.run` 每轮会重下全史 544 份附件 | `run` 只追 `attach_recent_days`（180 天）窗内缺档，全史补档走 `backfill` |

实跑记录（2026-12-01，本机增量模式，退出码均为 0）：koreacustoms 34s · koreaten 0s（544 份附件全部识别为已归档）· koreamotie 8s · koreakcs 232s · vietnam 194s · vnfast 76s · taiwan 21s · taiwanitem 53s · koreahs 15s（经代理；见下）。

**已知遗留（非迁移所致）**：`korea_hs_monthly` 停在 2025-12。探测结果：`COMTRADE_KEY` 有效（2025-12 返回 HTTP 200 / 52 行），但 2026-06、2026-10 返回 HTTP 200 / 0 行——上游在该 Key/该查询形态下无韩国 2026 年月度数据，采集器如实写入 0 行，新鲜度哨兵会持续报告该表滞后，需到 UN Comtrade 侧核实订阅档位或韩国 2026 年申报情况。

---

## 7. 后续退役记录（2026-12-02）

- **`src-koreahs`（UN Comtrade 韩国 HS 月度分解）下线退役**：核查 `patient/skills/tp-console/eastasia_section.py` 后确认 §九 控制台主页面已完全不再消费 `korea_hs_monthly`（全部商品/品目/去向矩阵均由 `src-koreakcs` 的 `korea_kcs_*` 三表驱动），且 UN Comtrade 上游自 2026 年起返回 0 行导致每日产生无效滞后告警。
- **处置**：
  1. `src-koreakcs/collector.py` 内联原借用自 `koreahs.CODES` 的 9 个 6 位核心码（`_LEGACY_HS6`），彻底解耦依赖；
  2. 删除 `patient/skills/src-koreahs/`，将 `koreahs` 移入 `src/registry.py::RETIRED` 与 `patient/skills/tp-collect/collectors.md` 停采档案；
  3. 从 `patient/main.py`、`patient/tools/daily.sh`、`patient/config.json`、`patient/tp/__init__.py`、`patient/skills/kernel/db.py`、`patient/skills/tp-console/reality_console.py`、`.github/workflows/daily.yml`、`.devcontainer/bootstrap.sh`、`scripts/split-env.sh`、`scripts/sync-secrets.sh`、`.env.example` 中移除 `koreahs` / `korea_hs_monthly` / `COMTRADE_KEY` 现役接入；
  4. `src/config.py::redact_secrets` 与 `src/tools/run_one.py` 子进程白名单继续保留对遗留 `COMTRADE_KEY` 的脱敏与剥离防线；既有生产库中的历史 `korea_hs_monthly` 表不主动删表，仅不再采集与展示。
- 退役后东亚现役技能为 **8 个**（全仓 16 个），现役东亚表为 **13 张**（全仓 25 张）。

---

## 8. 深度梳理与统一 DB 持久化优化（2026-12-02）

1. **统一 SQLite 历史档案**：`src-koreaten` 增量判定以 `korea_tenraw(channel='kcs_attach')` 为准（不再依赖 CI 缺失的本地附件目录，并直接内存提取文本、容忍 `:ro` 挂载）；`src-vnfast` 接入 `backfill=False` 增量模式（以 `vn_fast_monthly` 历史为基线，只拉缺月+近 2 月）并修复 12 月跨年（`/2027/01/` → `2026-12`）与 `"iv"` 季末 slug；`src-vietnam` 增加年度帖动态发现、1–3 月 404 静默跳过与 4–12 月已定稿上年跳过；`src-koreamotie` 修复分页死代码；`src-koreacustoms` 跳过已入库的 `attachonly` 帖。
2. **控制台 §九 与导航完善**：`eastasia_section.py` 修复 HTML 边界转义后含 `&` 品名（如 `Computers, Electronical products & parts`）中文词典失配、`korea_kcs_monthly` 按需月过滤、总计同比着色与韩国进口半数守卫；`reality_console.py` 补全 §一–§九 顶部章节目录、`sec_order["九"]` 与 §八 `tw_item` / `vn_fast_monthly` 状态行。
3. **Agent 侧对齐**：`src/registry.py` 收口 `extra_hosts` 与 `TABLE_PARTITIONS`（`partner_monthly:TW`/`VN` 分国别新鲜度哨兵），`http_probe.py`/`security.py`/`nodes.py` 共享次级主机白名单与代理路由；`run_one.py` 统一静默失败检测；`read_runbook.collector_source` 折叠大静态词表防止 `run()` 被截断、`workspace.read_target` 上限提至 60K；`canary.py` 补齐 `period`/`month` 时间列与共享表行级隔离。

---

## 9. 以控制台为基准的东亚代码深度精简（2026-12-02）

以当前 `reality_console/index.html` §九 实际后台计算与页面展示为唯一消费基准，清理所有未消费的采集腿、渲染死代码与重复逻辑：

1. **退役 `src-koreaten` 与下线 `KOREA_AI_*` 运行时接线**：
   - §九 全文零消费 `korea_tenraw` 及 `korea_verify.ai`，删除 `patient/skills/src-koreaten/`，移入 `src/registry.py::RETIRED` 与 `collectors.md` 停采档案（同时将 `web.archive.org` 移出 `registry.EXTRA_HOSTS` 白名单，进一步收敛安全面）；`db.py::SCHEMA` 与 `table_freshness()` 移除 `korea_tenraw`（生产库历史表保留不删）。
   - 移除 `.env.example`、`scripts/split-env.sh`、`scripts/sync-secrets.sh`、`.devcontainer/bootstrap.sh` 中的 `KOREA_AI_*` 接线；`src/config.py` 与 `src/tools/run_one.py` 继续保留遗留 `KOREA_AI_API_KEY` 与 `COMTRADE_KEY` 的脱敏和剥离防线。
2. **控制台渲染与翻译模块重构**：
   - `eastasia_section.py`：合并重复的韩/台/越环比矩阵构建器（`_render_mom_matrix`）与台越国家段渲染（消除 `tw_item`/`vn_item_monthly` 双倍全表查询），复用 `krzh.CAT_CN` 删除重复词典与死样式；将内部子导航类由 `.topnav` 更名为 `.ea-nav`，消除与顶层 `reality_console.py` 粘性目录栏的 CSS 冲突。
   - `ea_charts.py`：删除零调用的 `line_chart()`、`_ma()`、`_gap_segments()` 及未用参数。
   - `krzh.py`：删除零消费的媒体词典 `_WORDS`、`_RE_NUM` 与旧树 `lvl=2` 词条，保留全量 `CAT_CN` 与零韩文译名兜底。
3. **现役采集器按需收缩（向后兼容既有生产库）**：
   - `src-koreacustoms`：移除 `korea_tenraw` 落库、AI 双轨互验、`items_yoy_from_content` 死解析与 `/tmp/krsnap` 调试落盘；将 `_verify_titles` 泛化供 `src-taiwan` 复用。
   - `src-koreamotie`：仅解析并写入控制台消费的 20 品目表（`kind='item'`），剔除 7 类未消费 `kind`。
   - `src-koreakcs`：Leg 2 仅抓取 `level=3`（每次少发 2 个无效 POST），删除死表 `HIDDEN_ITEMS` / `SUNGJIL_CN` / `_LEGACY_HS6` / `PARTNER_EXTRA`。
   - `src-taiwan` / `src-taiwanitem`：`taiwan` 复用 `koreacustoms._verify_titles`；`taiwanitem` 仅入库控制台消费的 `CHN`/`USA` 两方伙伴（写入量减 75%）。
   - `src-vietnam`：跳过未消费的 `E03` 表下载并仅入库 `WORLD` / `China, PR` / `United States` 三目标（写入量减约 80%），合并重复月列扫描逻辑。
   - `src/codeagent/canary.py`：在 `_TABLE_FILTERS` 同步登记上述四张表的行级过滤条件，确保重跑对拍与既有生产库历史全量行完全兼容。
4. **最终口径与生产库对齐**：全仓现役采集器 **15 个**（原 8 + 东亚 7），现役技能目录 **18 个**，现役 SQLite 表 **24 张**（原 12 + 东亚 12；23 张纳入 `table_freshness` + 静态 `ports_meta`），停采档案 **16 个**。同日已在备份留档后对生产库与 Release `snapshots`（`db-20261202.gz` 起）执行 `DROP TABLE` + `VACUUM`，彻底清除 `esr_daily`、`grain_daily`、`korea_hs_monthly`、`korea_tenraw` 四张已退役旧表，使本地与云端持久层严格对齐至 24 张现役表。
