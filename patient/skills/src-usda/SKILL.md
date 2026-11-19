---
name: src-usda
description: USDA PSD 供需平衡采集技能(PSDOnlineApi,6 品种×12 国别)→ psd_annual + psd_vintage 修订档案,供§六(预测层·库存时钟)与§五 进度列;+ FAS circular 官方报告存档(circular_issue+本地 PDF,§六 近 7 日表)。当§六 数据停滞、WASDE 后月度例行、usda 采集失败或 PSD 接口变更时使用。psd_vintage 为勿断勿删红线(历史不可回补)。代码即技能,修码=自升级。
---

# src-usda:USDA PSD 供需平衡(WASDE)

**源与端点**:USDA PSD Online 网页自用查询接口 `POST https://apps.fas.usda.gov/PSDOnlineApi/api/query/RunQuery`(开放访问免 key,与官方 OpenData API 同数据;逐属性请求规避空字段)。
**落表**:`psd_annual`(每次运行全量覆盖,现役 6 品种)+ **`psd_vintage`(双触发归档:每月首采基线+检测到数值变更追加当日快照——勿断勿删,历史不可回补)**;每次采集后 `data/backup/psd_*.csv` 全量重写。**+ `circular_issue`(FAS 官方报告发布日登记,2026-11-19 接入§六;当日三轮改版定形=外链制不下载)**:`collect_circulars` 对 config `circulars` 系列(grain/oilseeds/sugar)HEAD `psdonline/circulars/{系列}.pdf` 读 Last-Modified(挂网日)判新,只登记 (series, published);页面链接直达源站当前期——同名 URL 每次发布整份覆盖(历史期源头即逝),该取舍用户已裁决知悉;节奏=月刊族随 WASDE 日/糖报 5·11 月半年刊;家族 cotton/dairy/coffee/citrus 探针 200、用户裁决不加。
**频率**:日跑幂等;实质变化每月一次(WASDE 10-12 日发布,当天 collect 变更即快照、修订表当晚可见)。
**config 键**:`psd`(6 品种+代码,数组顺序=§六矩阵列序)/ `psd_countries`(12 国别码)/ `psd_start_year`(2010)/ `wasde_release_dates`(修订考古窗口锚点,每年 12 月补次年)。
**属性集**:产量 28/出口 88/期末库存 176/进口 57/总供给 86/**官方国内消费 125(2026-11-19 用户裁决顶替期初库存 20,请求数不变;切换前实测官方≡自算 1,003 格零偏差)**;食糖例外仍采 20(PSD 无糖消费属性,探针实测)——生成器对旧快照/食糖回退自算,两路径恒等。
**消费节区**:§六 库存时钟(L0 横幅/L1 矩阵/WASDE 修订考古)/ §五 承诺进度分母。

## 运行与自升级闭环

```bash
python3 skills/tp-collect/scripts/run_one.py usda
```

1. 单跑复现(观察逐品种写入条数,应各 ~1020-1224)→ 2. 读 `collector.py` docstring → 3. 改 `collector.py` → 4. 复跑核对品种行数与库一致 → 5. `bash skills/tp-console/scripts/accept.sh`。

## 判例速查

- **接新品种必须回读响应的 commodity 名字段实值**(判例:豆油 4235000 实为橄榄油,错挂一个月才考古实锤);AI 给的品种代码必先探针验证;
- RunQuery 单年参数形状偶发 404,须完整年份窗重试;
- PSD 无豆粕/棉花/高粱分项(探针 500 判例);
- 数值变更快照=换码重采/上游静默修订都会触发——修订考古表出现大变时先查是否管线事件(发布日锚定窗口已结构性排除自家换码,判例见 docs 模块七);**管线过渡快照判例(2026-11-19)**:属性切换 20→125 当日触发整表快照(+7,242 行)照常归档,但滚动修订批次行**不渲染零变更快照**(同日用户裁决「仅展示有数值变动的」)——展示层静默≠档案缺失;
- **红线**:psd_vintage 与 data/backup/ 勿断勿删;删数据测试只允许内存库。
