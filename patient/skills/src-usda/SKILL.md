---
name: src-usda
description: USDA 粮食供需与对华装船全系采集技能（psd.py PSD/WASDE、fgis.py 出口检验、esr.py 周度签约），供控制台 §五~§六 消费。
---

# src-usda：USDA PSD 供需平衡与官方报告追踪

- **上游接口**：
  1. **PSD 查询接口**：`POST https://apps.fas.usda.gov/PSDOnlineApi/api/query/RunQuery`（免 Key 直连，需携带完整 JSON 查询体，逐属性请求规避空字段）。
  2. **FAS 官方报告（Circular）**：`HEAD https://apps.fas.usda.gov/psdonline/circulars/{series}.pdf`（`grain`、`oilseeds`、`sugar` 三系列），仅读取 `Last-Modified` 判定发布日并登记外链，不下载本地 PDF。
- **目标表**：
  - `psd_annual`：现役 6 品种（小麦、玉米、稻米、食糖、大豆、棕榈油）年度供需数据，每次运行全量覆盖。
  - `psd_vintage`：双触发版本快照表（每月首采基线 + 检测到数值变更追加当日快照），支撑 WASDE 修订考古与滚动修订。
  - `circular_issue`：FAS 官方报告挂网发布日登记表（月刊随 WASDE 日出品，食糖为 5/11 月半年刊）。
- **属性口径**：采集产量（28）、出口（88）、期末库存（176）、进口（57）、总供给（86）与官方国内消费（125）；食糖无官方消费属性，改采期初库存（20）由生成器按恒等式计算消费。
- **更新节奏**：日跑幂等，实质变动集中于每月 WASDE 发布日（10–12 日）及间期 PSD 批次修订；每次采集同步刷新 `data/backup/psd_*.csv`。
- **配置键**：`config.json` 中的 `psd`（数组顺序决定 §六 矩阵列序）、`psd_countries`、`psd_start_year`、`wasde_release_dates`（每年 12 月补充次年官方日程）、`circulars`。
- **消费节区**：控制台 §六（库存时钟矩阵、WASDE 修订考古、PSD 滚动修订、趋势图与官方报告表）及 §五 年度进度分母。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py usda
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring → 修改 `collector.py` → 复跑核对各品种写入行数与库一致 → 必要时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与不变式

- **历史快照红线**：`psd_vintage` 与 `data/backup/` 不可中断、清空或覆写旧快照，历史修订轨迹无法从源站回补。
- **品种代码核验**：新增或变更品种代码时，必须回读接口返回的 `commodity` 实名字段以防代码错位。
- **参数形状与重试**：`RunQuery` 偶发对窄年份参数返回 404，须保持完整年份窗查询并在必要时重试；请求体尾部布尔字段不可删减。
- **无变更快照展示边界**：当接口属性结构调整触发过渡快照但核心数值未变时，快照仍正常归档，展示层自动静默零变更批次行。

---

# src-fgis：USDA FGIS 出口检验（周度）

- **上游接口**：`https://fgisonline.ams.usda.gov/ExportGrainReport/CY{年}.csv`（免 Key 直连；按日历年提供全量 CSV，当年文件每周滚动追加，历史周可能回头修订）。
- **目标表**：`fgis_weekly`（主键 `week_end + grain + destination`，采集时将磅换算为公吨）。
- **更新节奏**：周度（周四截止），次周一覆盖更新，自然滞后约 4 天（哨兵容忍窗 14 天，覆盖周度周期与联邦假期顺延）；拉取策略为当年必拉、1–3 月连带拉取上一年、更早历史年仅在库中缺失时回补。
- **配置键**：`config.json` 中的 `fgis_start_year`。
- **装载名**：`context`。
- **消费节区**：控制台 §五（L1 检验腿、L2 十二周对齐表、传导诊断）及 §八 数据源状态表。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py context
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring → 修改 `collector.py` → 复跑确认周数与 `main.py status` 恢复 → 必要时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与不变式

- **表头列位守卫**：CSV 第 0、8、14 列必须分别为 `Thursday`、`Grain`、`Destination`，列位变化时必须拒绝入库，防止错列静默写入。
- **完整周数守卫**：历史年份少于 45 周或当年少于“已过周数 − 4”时拒绝入库，防止上游截断传输污染统计分位。
- **网络抖动重试**：上游偶发连接超时或 `IncompleteRead` 传输截断，内置退避重试；单次失败优先复现确认而非直接判定断源。
- **真实停买语义**：特定目的地与品种的最新检验周停滞可能是真实贸易停买，而非数据缺口。

---

# src-esr：USDA FAS 出口销售（周度签约）

- **上游接口**：`GET https://api.fas.usda.gov/api/esr/exports/commodityCode/{cc}/countryCode/{pc}/marketYear/{my}`（`api.data.gov` 体系，通过 `X-Api-Key` 请求头传参，不拼入 URL）。Key 解析优先级：环境变量 `FAS_API_KEY` → 仓库根 `.env` → `config.json` → 公共 `DEMO_KEY`（限速约 20–30 次/小时，仅适用于小流量增量，全史回填需配置个人免费 Key）。
- **目标表**：`esr_weekly`：周度毛/净签约（负净签约代表洗船/解约）、装船、在手未装与新季预售；`country_code` 5700 为中国、9990 为未知目的地。
- **更新节奏**：周报于每周四 08:30 ET 发布（当日可得），按营销年（以结束年标注）返回全周记录。
- **配置键**：`config.json` 中的 `exportsales`。
- **消费节区**：控制台 §五（L0 判定横幅、L1 双腿矩阵、L2 十二周对齐表）及 §八 数据源状态表。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py exportsales            # 周报增量
python3 skills/tp-collect/scripts/run_one.py exportsales --backfill # 全史回填
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring → 修改 `collector.py` → 复跑验证落库与 `main.py status` → 涉及页面展示时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与不变式

- **限速与续跑边界**：个人 Key 遇到 429 执行递增退避（公共 `DEMO_KEY` 遇 429 立即快断防挂死）；按作物年跳过已入库记录的断点续跑守卫**仅限 `backfill` 模式**，日常 `collect` 必须无条件刷新近期作物年。
- **零活动语义**：某周 API 无记录表示真实零签约而非采集缺口；所有写入保持幂等 `upsert`，不删旧行。
