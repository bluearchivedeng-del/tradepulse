# 东亚外贸快源（`ship-pulse`）迁移说明

本文档记录将独立项目 `ship-pulse`（韩国·台湾·越南官方月度/旬度进出口）并入 `tradepulse`（`patient/` + 控制台 §九）后的密钥清单、代理约定、历史数据迁移与 CI 接入事项。迁移日期：2026-12-01；复查修订：同日（见 §6）。

---

## 1. 密钥（Key）清单与安全规范

> **安全红线**：所有密钥均不得硬编码进 `patient/config.json` 或提交到 Git；统一写入根目录 `.env`（全部密钥的唯一真源，受 `.gitignore` 保护）；采集容器读取由 `make env-split` 从它生成的 `patient/.env`，并在 `src/config.py` 中纳入脱敏清单与子进程环境剥离范围。

| 环境变量名 | 所属采集器 | 用途 | 传递方式 | 配置位置 | 是否必填 |
|---|---|---|---|---|---|
| `COMTRADE_KEY` | `src-koreahs` | UN Comtrade v1 订阅 API（韩国 HS 月度分解裁判腿） | HTTP 请求头 `Ocp-Apim-Subscription-Key`（严禁拼入 URL） | 根目录 `.env`（已从 `ship-pulse/.env` 静默迁入）→ `make env-split` 生成 `patient/.env` → `compose.yaml` 的 `env_file` 注入采集容器（采集器取值环境变量优先） | `koreahs` 必填；缺省时打印「缺 COMTRADE_KEY,跳过」不报错 |
| `KOREA_AI_BASE_URL` | `src-koreacustoms` | 韩国旬报 AI 双轨互验 OpenAI 兼容端点 | HTTPS POST `/chat/completions` | 根目录 `.env`（可选） | 可选（三项均非空才启用，默认关闭） |
| `KOREA_AI_API_KEY` | `src-koreacustoms` | 韩国旬报 AI 双轨互验 API Key | HTTP 请求头 `Authorization: Bearer ...` | 环境变量 | 可选 |
| `KOREA_AI_MODEL` | `src-koreacustoms` | 韩国旬报 AI 双轨互验模型名 | 请求体 `model` 字段 | 环境变量 | 可选 |
| `FAS_API_KEY`（原有） | `src-esr` | USDA FAS 周度出口销售 API | HTTP 请求头 `X-Api-Key` | 根目录 `.env`（经 `patient/.env` 注入采集容器） | 原有（缺省回退 `DEMO_KEY`） |

原 `ship-pulse/config.json` 的 `korea_ai` 节（`base_url`/`api_key`/`model`）**未迁入** `patient/config.json`——`read_runbook` 会把 config 节区暴露给 LLM，凭据一律走环境变量。

---

## 2. 代理约定（与 `patient/` 既有约定对齐）

`patient/` 的约定是：`main.py collect` 默认直连；受限网络下由 `tools/daily.sh` 通过 `TPA_DAILY_PROXY` 对 `NEED_PROXY` 模块做代理补跑，采集器一律通过环境变量 `http(s)_proxy` 识别代理。原 `ship-pulse` 在 `config.json` 里硬编码的 `koreaten.proxy` / `taiwan.proxy = http://127.0.0.1:7897` 已清空为 `""`（留空 = 跟随环境变量；仍可显式填写代理 URL 覆盖），代码内的 `127.0.0.1:7897` 默认值一并移除。

| 采集器 | 主机 | 代理 | 说明 |
|---|---|---|---|
| `koreacustoms` | `www.customs.go.kr` | 直连 | 外部交叉验证走 `news.google.com`，直连失败后按环境代理重试 |
| `koreaten` | `www.customs.go.kr`（附件）/ `web.archive.org`（回填） | 附件直连；Wayback 需代理 | `NEED_PROXY=False`（`run` 只跑附件通道） |
| `koreamotie` | `www.motir.go.kr` | 直连 | |
| `koreahs` | `comtradeapi.un.org` | 需代理 | `NEED_PROXY=True` |
| `koreakcs` | `tradedata.go.kr` | 显式直连 | 代码内 `ProxyHandler({})`，不受代理影响 |
| `taiwan` / `taiwanitem` | `www.mof.gov.tw` / `service.mof.gov.tw` | 需代理 | `NEED_PROXY=True`（ship-pulse 手册写作 `moffinance.gov.tw`，采集器代码实访的是 `mof.gov.tw` 两个子域） |
| `vietnam` / `vnfast` | `www.nso.gov.vn` | 直连 | |

`tools/daily.sh` 代理补跑段：`koreahs run`、`taiwan run`、`taiwanitem run`，以及仅重跑验证段的 `koreacustoms verify_pending`。

---

## 3. 历史数据与运行产物迁移清单

已从 `../ship-pulse/data/` 无损迁入 `patient/data/`（均为运行期产物，不入库）：

1. **SQLite 14 张业务表**（`ATTACH DATABASE` + `INSERT OR REPLACE` 并入 `patient/data/trade_pulse.db`，合计约 30.9 万行）：
   - 韩国：`korea_flash`、`korea_tenraw`、`korea_verify`、`korea_motie`、`korea_hs_monthly`、`korea_kcs_monthly`、`korea_kcs_item`、`korea_kcs_partner`
   - 台湾/越南共用：`partner_monthly`
   - 台湾：`tw_verify`、`tw_item`、`tw_item_partner`
   - 越南：`vn_item_monthly`、`vn_fast_monthly`
2. **附件与缓存**：
   - `patient/data/korea/attach/`：韩国关税厅旬报官方历史附件 544 份（`.hwp`/`.hwpx`/`.pdf`/图片）。
   - `patient/data/cache/wayback_cdx.json`：Wayback Machine CDX 缓存。
3. **路径位置无关化**：`korea_tenraw.extra.files[].path` 登记的是旧仓库的绝对路径，`src-koreaten` 现按文件名解析到当前 `ATTACH_DIR`（`_local_attach`），迁移/容器挂载后均能识别已归档附件。

---

## 4. 新增 Skill 与控制台入口

- **采集器 Skill**：`patient/skills/src-{koreacustoms,koreaten,koreamotie,koreahs,koreakcs,taiwan,taiwanitem,vietnam,vnfast}/`（各含 `collector.py` + `SKILL.md`）。
- **公共支撑**：`patient/skills/kernel/biffread.py`（纯标准库 BIFF8 `.xls` 解析器）、`patient/skills/tp-console/krzh.py`（韩→中翻译层，确保控制台零韩文）。
- **控制台章节**：`patient/skills/tp-console/eastasia_section.py`（图表件 `ea_charts.py`）渲染为 `reality_console/index.html` 最后一节 **§九、东亚外贸晴雨表（韩国·台湾·越南）**，6 张 SVG 图表输出至 `reality_console/charts/ea_*.svg`；§八 发布状态表与「〇、本次运行动态」已纳入东亚各表。

---

## 5. CI（`.github/workflows/daily.yml`）接入事项

1. **仓库 Secret**：`COMTRADE_KEY` 需在 GitHub 仓库 *Settings → Secrets and variables → Actions* 中添加；`daily.yml` 会把它与 `FAS_API_KEY` 一并写入根目录 `.env`，再拆出 `patient/.env`，经 `compose.yaml` 的 `env_file` 注入 `collector` 容器。未配置时 `koreahs` 腿自动跳过，`korea_hs_monthly` 由新鲜度哨兵按真实滞后报告。
2. **历史数据播种**：CI 的数据库来自 Release「snapshots」的 `db-YYYYMMDD.gz`。本地迁入的东亚历史需随一次迁移后的快照发布才会进入 CI：本地 `make daily`（生成 `patient/data/backup/db-YYYYMMDD.gz`）→ `make publish-db`。在此之前 CI 库内东亚各表为空，`collect` 只会增量取最近数月。
3. **附件盘不随快照走**：`patient/data/korea/attach/` 不在 Release 快照内，CI 每日 runner 为冷档案；`koreaten.run` 只追 `attach_recent_days`（默认 180 天）窗口内的缺档附件，全史补档由 `main.py backfill` 完成。
4. **回归测试**：`tests/test_eastasia_migration.py`（东亚板块 XSS 转义 / 半份数据 / 故障隔离 / Agent 侧约定）与 `tests/test_registry.py::test_collector_outbound_hosts_registered`（采集器出站主机必须登记在白名单）随 `ci.yml` 的 `pytest tests -q` 执行。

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
