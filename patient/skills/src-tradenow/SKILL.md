---
name: src-tradenow
description: IMF PortWatch Monthly_TradeNow 国别月度物量采集技能 → wto_monthly(TN_ 前缀 34 序列),供§三(存档层·量的裁判)与§四。当§三 数据停滞、tradenow 采集失败或 TradeNow 端点变更时使用:单跑复现 → 读 collector.py docstring → 修本文件夹代码 → 复跑验证。代码即技能,修码=自升级。
---

# src-tradenow:IMF TradeNow 国别月度物量

**源与端点**:IMF PortWatch `Monthly_TradeNow` FeatureServer(与 src-portwatch 同组织,复用其 ArcGIS 分页/分块工具——跨技能 `import tp.portwatch`)。
**落表**:`wto_monthly`,只写 **TN_ 前缀** 34 序列(全量覆盖式;表内历史遗留序列已清库)。
**频率与滞后**:月度,M 月数据约 M+1 月下旬发布(实测滞后 3-4 周)。
**config 键**:`tradenow`(iso3 × metric:imp_dry/exp_dry/imp_box/exp_box)。
**消费节区**:§三 国别物量(国家级贸易变化的判断基准)/ §四 异常注册(矿煤混杂国降级 pri=1 排序置后)。

## 运行与自升级闭环

```bash
python3 skills/tp-collect/scripts/run_one.py tradenow
```

1. 单跑复现 → 2. 读 `collector.py` docstring → 3. 改 `collector.py` → 4. 复跑至"写入 3162 行(34 序列)"量级、status 的 wto_monthly 恢复 TN_ 真值 → 5. `bash skills/tp-console/scripts/accept.sh`(§三/§四/§八 时钟随新月份变化)。

## 判例速查

- 全量覆盖式写入(非增量),重跑安全;数据月更,日跑多数时候是幂等刷新;
- `status` 的 wto_monthly"最新"以 TN_ 前缀为准(遗留序列已清,但若上游出现新非 TN_ 序列仍须警惕顶高读数);
- 新序列历史 <30 期时§三 显"⏳样本积累中"——扩国/扩指标后分位需数月积累。
