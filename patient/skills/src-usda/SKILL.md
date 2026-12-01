---
name: src-usda
description: USDA PSD 全球粮食供需平衡采集技能（PSDOnlineApi，6 品种 × 12 国别）与 FAS 官方报告发布日追踪（circular HEAD 检测），写入 psd_annual、psd_vintage 与 circular_issue，供控制台 §六 与 §五 消费。psd_vintage 为不可中断的历史快照红线。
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
