---
name: src-fgis
description: USDA FGIS 出口检验采集技能(CY{年}.csv 周度)→ fgis_weekly,供§五 检验腿(采购-装船-到货链的物理起点)。当§五 检验数据停滞、FGIS 采集失败或 CSV 表头/文件结构变更时使用。装载名 context(历史名)。代码即技能,修码=自升级。
---

# src-fgis:USDA FGIS 出口检验(周度)

**源与端点**:USDA FGIS `https://fgisonline.ams.usda.gov/ExportGrainReport/CY{年}.csv`(免 key;按日历年一份全量 CSV,当年文件每周滚动追加,历史周会被回头修订)。
**落表**:`fgis_weekly`(week_end+grain+destination 主键,磅→吨换算)。
**频率与滞后**:周度(周四截止),周一覆盖更新,滞后约 4 天;2019 起(config `fgis_start_year`);拉取策略=当年必拉、1-3 月连带上一年、历史年仅库中缺失才补。
**config 键**:`fgis_start_year`。
**消费节区**:§五 L1 矩阵检验腿/L2 十二周对齐表/传导诊断;§八 源表 FGIS 行。

## 运行与自升级闭环

```bash
python3 skills/tp-collect/scripts/run_one.py context
```

1. 单跑复现(观察"FGIS CY2026 聚合写入 N 组(N 周)")→ 2. 读 `collector.py` docstring → 3. 改 `collector.py` → 4. 复跑至周数恢复 → 5. `bash skills/tp-console/scripts/accept.sh`。

## 判例速查

- **表头列位守卫**:0/8/14 列必须为 Thursday/Grain/Destination,变了拒绝入库——错列比报错危险;
- **完整周数守卫**:历史年 <45 周、当年 <已过周数-4 拒绝,防滴流截断文件静默污染分位;
- USDA 端点对云机房时通时断:失败先重跑一次再判死;
- 品种映射 FGIS_CN(新增品种自动出现);分目的地×品种的最新周差异可能是真实停买(如对华小麦停检),非数据缺口。
