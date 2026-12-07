# tradepulse 观测台（`patient/`）说明文档

`patient/` 是贸易流的物理现实观测系统（粮食·海运·东亚伙伴侧外贸快源），零第三方依赖（纯 Python 3.10+ 标准库），定时采集 15 个公开数据源写入 SQLite（27 张表：24 张业务/验证表 + `cross_verify`、`text_archive`、`llm_extract_log`），并生成静态 HTML 观测台 `reality_console/index.html`（含 9 个分析章节、SVG 趋势图、10 张 CSV 数据导出与 `summary.json` 结构化摘要）。上游各接口的手工验证命令见 [接口复现手册.md](接口复现手册.md)。

---

## 一、系统结构与运行方式

### 目录组成

```text
patient/
├── main.py                  # 采集 CLI（backfill / collect / run / backup / status），按源主机分组并行采集
├── tp/__init__.py           # 懒加载装载器（skills/ 内代码映射为 tp.<装载名>）
├── config.json              # 监控海峡、中国港口、品种、国别、WASDE 日历、哨兵规则与东亚快源配置
├── skills/
│   ├── src-*/               # 8 个数据源域技能目录（承载 15 个采集器）：粮食/海运 8 个 + 东亚外贸快源 7 个
│   ├── kernel/              # db / biffread / net / parse / llmc：数据层、HTTP/ODS/BIFF8 解析与 SSE 流式 JSON 客户端公共内核
│   ├── tp-extract/          # 通用公告文本语义提取（HTML→MD 缩减 + 零锚定 LLM 盲提 + 三道硬守门 + 审计导出）
│   ├── tp-verify/           # 跨模块确定性守门（表内不变式与跨表对账，刷新 cross_verify / 控制台徽章）
│   ├── tp-console/          # 控制台生成器（reality_console / sections / summary / charts / indicators / krzh）
│   └── tp-collect/          # 断源排障指南、采集器速查表与单源复现脚本
├── tools/daily.sh           # 每日采集编排脚本（独立运行时含控制台生成与库快照）
├── data/                    # 运行时 SQLite 库、每日快照与日志（不入库）
└── reality_console/         # 生成的静态 HTML、SVG 图表与 CSV 数据（不入库）
```

### 常用命令

```bash
python3 main.py backfill                       # 首次全量历史回填（结构化源直接落表，公告文本源留档 text_archive）
python3 main.py collect                        # 每日增量采集（单源异常自动隔离）
python3 skills/tp-extract/runner.py            # 通用公告文本语义提取（需配置 TPA_LLM_*；无密钥自动跳过）
python3 skills/tp-verify/verifier.py           # 跨模块确定性守门与徽章刷新
python3 main.py status                         # 查看各表数据新鲜度
python3 skills/tp-console/reality_console.py   # 生成 reality_console/index.html 与 summary.json
python3 -m http.server 8642 --bind 127.0.0.1 --directory reality_console   # 本地预览 → http://127.0.0.1:8642/
```

监控海峡、港口、品种与哨兵查询词均由 `config.json` 驱动，无需修改代码。

---

## 二、分析框架与公共口径

### 四层观测方法论

| 层次 | 核心问题 | 对应模块 |
|---|---|---|
| **验证层（物理实时）** | 贸易流预期是否兑现？发生在哪里？ | 海峡通行（§一）、中国港口（§二）、美国对华装船（§五） |
| **伙伴侧快源层（官方先行读数）** | 中国外贸当月表现如何？芯片转口链是否异动？ | 东亚外贸晴雨表（§九） |
| **存档层（官方定论）** | 国家级跨境物量实际变化了多少？ | TradeNow 国别月度吨位（§三） |
| **预测层与政策哨兵** | 未来供需缓冲如何？政策或地缘预期是否异动？ | USDA PSD 库存时钟（§六）、出口政策哨兵与乌主权债（§七） |

核心读法：**定论看存档层、计时看预测层、定位看验证层**；不同章节自然发布滞后不同，跨节对比前先核对 §八 时钟表。

### 统计与视觉规范

- **滚动均值与同月分位**（`skills/tp-console/indicators.py`）：日度取 7 天均、周度取 4 周均、月度取 3 月均；默认采用**同月季节分位**以剔除农产品南北半球季节波动；样本不足 30 期标注「样本积累中」不出分位。
- **状态灯**：🔴 极端（分位 `<5%` 或 `>95%`）/ 🟠 偏离（`<20%` 或 `>80%`）/ 🟢 正常 / ⚠️ 数据不足。
- **方向色系**：采用红涨绿跌（如签约净买入向上为红、洗船向下为绿；库存变薄为绿、变厚为红）。
- **图表与导出**（`skills/tp-console/charts.py` / `summary.py`）：所有 SVG 统一输出至 `reality_console/charts/`；原始全量数据按主键 `ORDER BY` 导出 10 张 CSV 至 `reality_console/data/`（`chokepoints_daily`、`ports_daily`、`tradenow_monthly`、`fgis_weekly`、`esr_weekly`、`psd_annual`、`psd_vintage`、`circular_issue`、`news_events`、`freight_daily`；东亚快源各表暂未导出），并同步输出机器可读摘要 `reality_console/summary.json`。

---

## 三、九大模块说明

### §一、海峡日度通行与航贸运价参考

- **功能**：监测全球 8 大海峡分船型日度通行量（油轮、干散货、集装箱），并列展示波罗的海五大航贸运价指数（`BDTI`、`BCTI`、`BCI`、`BSI`、`BDI`）全史与近 6 月走势。
- **数据源与落表**：IMF PortWatch `Daily_Chokepoints_Data`（`src-portwatch` → `chokepoints_daily`，日度滞后 8–10 天）；新浪财经宏观库（`src-freight` → `freight_daily`，工作日更新）。
- **读法**：
  - 苏伊士散货下降配合好望角散货上升指示红海绕行信号。
  - 将海峡油轮 AIS 通行与油运指数（`BDTI`/`BCTI`）并读可鉴别遥测失真：通行骤降而运价平稳多为 AIS 遥测失真，通行骤降且运价极端冲高则指向真实航运受阻。
  - 粮食海运运价优先关注 `BSI`（超灵便型），`BDI` 受铁矿石好望角型主导。
- **维护**：增删海峡调整 `config.json` 中 `chokepoints`；运价指数映射在 `freight.indices`。

### §二、中国港口地域观察

- **功能**：聚焦中国 72 个主要海港，按五大沿海区域（环渤海、长三角、东南沿海、珠三角、西南沿海）聚合展示干散货吞吐、集装箱与总挂靠状态灯、近 12 月船型挂靠构成画像、区域覆盖率与分港三分位明细。
- **数据源与落表**：IMF PortWatch `Daily_Ports_Data`（`src-portwatch` → `ports_daily`）与 `PortWatch_ports_database`（`ports_meta`）。
- **读法与内建守卫**：
  - 港口吞吐包含国内沿海转运且为进出口合计，不能替代 §三 的国家级跨境贸易量。
  - 分港表中 🌾 标注核心粮油接卸港并置顶展示，区分于铁矿/煤炭主导的区域干散货总量。
  - 内建微流量港噪声提示、断供港剔除、无业务列静音、间歇性到船标识与内部分化提示。
- **维护**：`config.json` 中 `ports`（含 `id`、`region`、`grain`、`role`）。

### §三、国别月度物量（TradeNow）

- **功能**：追踪 13 个主要贸易国干散货与集装箱月度进出口吨位（34 条序列），作为国家级贸易量变化的硬基准（全港覆盖、跨境口径、免受汇率与价格波动干扰）。
- **数据源与落表**：IMF PortWatch `Monthly_TradeNow`（`src-portwatch/tradenow.py` → `wto_monthly`，`TN_` 前缀，月度发布滞后 3–4 周）。
- **读法**：状态灯与分位基于近 3 月均值的同月历史分位。对中、巴、澳、俄、日、韩、印等矿煤占干散货主导的国家，干散货异常更多反映黑色系周期，注册至 §四 时自动降级排序；纯粮食流与集装箱流保持高优先级。
- **维护**：`config.json` 中 `tradenow`。

### §四、异常聚焦

- **功能**：汇总 §一（海峡通行）与 §三（国别物量）触发 🔴 极端状态的序列，并按「趋势性质」（⚡ 同比变动 `≥10%` 优先于平台期趋势延续）与信号优先级排序，支持展开对应趋势图。
- **数据源**：生成期实时汇总，无独立外部接口。

### §五、对华粮食装船（ESR 签约 × FGIS 检验）

- **功能**：追踪美国对华大豆采购与装运全链——ESR 周度签约（合同口径，领先装船 4–8 周）与 FGIS 周度出口检验（物理装船起点）。
- **页面结构**：
  - **L0 判定横幅**：自动合成当前三品种双腿状态结论。
  - **L1 双腿矩阵**：展示周净签约（含近 8 周微柱与近 4 周同季中秩分位及量级门槛）、在手未装进度条、FGIS 装船微折线与双腿传导诊断。
  - **L2 折叠抽屉**：近 12 周全链对齐表、指标计算口径说明与完整序列图。
- **数据源与落表**：USDA FAS ESR 周度 API（`src-usda/esr.py` / 装载名 `exportsales` → `esr_weekly`）；USDA FGIS 周度 CSV（`src-usda/fgis.py` / 装载名 `context` → `fgis_weekly`）。
- **读法**：签约看意图、检验看兑现；负净签约代表洗船/解约；「未知目的地（9990）」在手未装激增常领先于对华买盘披露；出口承诺进度持续落后 5 年均值往往预示下期 WASDE 下调美国出口预估。

### §六、全球粮食供需与库存时钟（PSD / WASDE）

- **功能**：基于 USDA 官方年度供需数据，测算 6 大核心品种（小麦、玉米、稻米、食糖、大豆、棕榈油）在全球及 12 个核心国家的**季末结转可撑月数**，并追踪每月 WASDE 与间期 PSD 修订轨迹。
- **页面结构**：
  1. **统一库存时钟矩阵**：锚定最近一次 WASDE 定稿快照，分世界与可贸易合计（全球除中国、主出口国）、主要粮仓 7 国、政策与战略缓冲池（印度、中国）、棕榈油主产国（印尼、马来）四组；主数为结转可撑月数，角标为自身历史分位，底部为较上年增减月数。正常格静默，仅紧缺格以红/橙高亮。
  2. **WASDE 修订考古**：按官方发布日历锚定「发布前基线 → 发布同步快照」，对比产量、期末库存与可撑月数变化（库存 `|Δ|≥3%` 或产量 `|Δ|≥1%` 标记 ⚠️）。
  3. **PSD 滚动修订**：逐批次列出自最近 WASDE 同步之后的间期 PSD 实质变动，并附同构现值预览矩阵，提前观测下期 WASDE 候选修订。
  4. **趋势图抽屉与 USDA 官方报告表**：展示 2019/20 起年度定稿与当季逐月修订曲线，以及 FAS `grain`/`oilseeds`/`sugar` 官方报告最新挂网日期与外链。
- **数据源与落表**：USDA PSD Online API 与 FAS circular `HEAD` 检测（`src-usda` → `psd_annual`、`psd_vintage`、`circular_issue`）。`psd_vintage` 实行双触发快照归档（每月首采 + 数值变动追加），不可中断。
- **维护**：`config.json` 中 `psd`、`psd_countries`、`wasde_release_dates`（每年 12 月补充次年官方日程）与 `circulars`。

### §七、事件守望哨兵与乌克兰主权债

- **功能**：结合两类领先风险信号——全球主粮与棕榈油出口禁令/关税政策新闻哨兵（政策先于贸易流变动）与乌克兰重组后主权债日频收盘价（市场对黑海局势与停火预期的金融定价）。
- **数据源与落表**：
  - 政策哨兵：Google News RSS + 开放标题翻译（`src-newswatch` → `news_event`，域名白名单 + 品种词 + 5 日滚动窗三道去噪，仅作提醒，定论以官方公报为准）。
  - 乌克兰主权债：Markets Insider 图表接口（`src-ukrbonds` → `bond_daily`，展示 2029/2035 等日频收盘价、近 4 周涨跌幅与双线图 `ukr_bond_{full,6m}.svg`）。

### §八、生成时钟与数据源发布状态

- **功能**：在生成期实时查询全部现役表 `MAX(date)` 并与各源发布节奏对比，输出三态状态仪表盘：
  - ✅ **已更新**：最新数据落在预期发布节奏内；
  - ⏳ **等待发布**：处于正常发布窗口或稀疏事件等待期；
  - ⚠️ **滞后**：超出预期容忍窗口，提示采集异常或上游断流。

### §九、东亚外贸晴雨表（韩国·台湾·越南）

- **功能**：以伙伴侧官方快源观察中国外贸——韩国关税厅旬报（当月内最快，滞后 1–2 天）、韩国 MOTIE 月报与 KCS 关税统计门户的 HS/品目/国别分解、台湾 MOF 与越南 NSO 的月度进出口；三国规格同构：总量表与暂/确月度图 → 环比增量矩阵（谁在推动/拖累，行门槛 |Δ|≥3 亿$）→ 本月贡献第一 → 品类自同比榜。
- **定位**：中国海关月度快讯次月 7 日才发布，韩（旬报 T+1~2 天）、越（月末当天 + 快报 M+6 天）、台（每月 7–8 号）构成当月先行代理，并覆盖「韩→中→美 + 台→中」芯片转口链的伙伴侧读数。只陈述事实与分位，不做外推。
- **数据源与落表**：
  - 韩国：关税厅旬报（`src-korea/customs.py` 归档原文至 `text_archive` → `tp-extract` 提取写 `korea_flash` 与 `korea_verify` 徽章，`tp-verify` 守门保徽章）；MOTIE 月报（`src-korea/motie.py` 归档原文至 `text_archive` → `tp-extract` 提取写 `korea_motie`）；KCS 门户快月腿（`src-korea/kcs.py` → `korea_kcs_monthly`、`korea_kcs_item`、`korea_kcs_partner`，T+6 周）。
  - 台湾：MOF 月度总量与品目级（`src-taiwan/{monthly,items}.py` → `partner_monthly`、`tw_item`、`tw_item_partner`；`tw_verify` 徽章由 `tp-verify` 跨表对账写入）。
  - 越南：NSO 月度表与快报（`src-vietnam/monthly.py` → `partner_monthly`、`vn_item_monthly`；`src-vietnam/fast.py` 归档原文至 `text_archive` → `tp-extract` 提取写 `vn_fast_monthly` 并以 `extra.basis='fast'` 补位 `partner_monthly`，终值到达即覆盖）。
- **读法与内建约束**：
  - 控制台零韩文：库内保留韩文原名，渲染时经 `skills/tp-console/krzh.py` 译中文。
  - 暂/确并存仅展确报；台湾最新月恒为初步值；越南快报补位行口径列标「初」。
  - KCS 采集自带的三个对数锚（年值、半导体行、HS 覆盖比）见采集日志。
- **维护**：`config.json` 中 `koreacustoms`、`koreamotie`、`koreakcs`、`taiwan`、`vietnam`；东亚快源均免 API Key，密钥与代理约定见仓库根 `.env.example`。

### 附：通用公告语义提取（`tp-extract`）与确定性守门（`tp-verify`）

全库只有 **3 条腿**需要从官方公告**自由文本**提取数值；其余源均为结构化取数（台湾 MOF ODS / 越南 NSO XLS 按表格位置读数，portwatch/freight/usda/koreakcs 等走 JSON API / CSV）：

| 公告文本源 | 原文形态 | 采集器职责（`collector`，无密钥） | 语义提取与落表（`tp-extract`，`extractor` 容器） |
|---|---|---|---|
| 韩关税厅旬/月报（`src-korea/customs.py` / `koreacustoms`） | 韩语公告正文 + 百万美元汇总表 | 列表发现、标题/发布日定界、去脚本原文落 `text_archive` | HTML→MD 表格缩减 → LLM 盲提 + 三道守门 → `korea_flash` + `korea_verify` |
| 韩 MOTIE 月报（`src-korea/motie.py` / `koreamotie`） | 韩语月报（2025 散文 / 2026 20 品目表） | 列表过滤、月份定界、去脚本原文落 `text_archive` | 裁剪 `【 품목 】` 章节 → LLM 盲提 + 白名单/缩写映射 → `korea_motie` |
| 越 NSO 月报帖（`src-vietnam/fast.py` / `vnfast`） | 越语综合月报散文 | 列表翻页、slug/目录定界、去脚本原文落 `text_archive`（含老帖 URL 补档） | 裁剪货物贸易章节 → LLM 盲提 + 守门 → `vn_fast_monthly` + 补位 `partner_monthly` |

两层职责彻底解耦，后续接入新公告文本源无需写提数正则（只需在 `tp-extract/reduce.py` 与 `tp-extract/specs.py` 声明配置）：

1. **采集 + 语义提取（`make daily`：`collector` → `extractor`）**：
   - `collector`（零模型密钥）把去脚本后的完整原文存入 `text_archive.raw_content`；
   - `extractor`（仅持 `TPA_LLM_*`）运行 `skills/tp-extract/runner.py`：先将原文转为紧凑 Markdown（保留 `<table>` 管道表）写回 `text_archive.content`，再以零锚定盲提 Prompt 调 OpenAI 兼容接口（SSE 流式保活），经「单位线索/量级、逐字引文+词边界数字与正负号锚定、源级不变式」三道硬守门后直接写入业务表，并将完整原文、缩减文、Prompt 输入、LLM 原始输出与守门结果留痕至 `llm_extract_log`（支持 `--export-audit` 一键导出给更强模型定期复查）。无密钥时自动跳过，原文留在 `text_archive` 不丢失。
2. **跨模块确定性守门与产物收口（`make verify`：`tp-verify`）**：
   - 无网络、无密钥，专注表内不变式与跨表对账（`korea_flash` `balance`/单调/暂确漂移、TW ↔ `tw_item`、VN `vn_fast` ↔ E01/E02、MOTIE 覆盖率、`korea_cross`、BDI 跳变），刷新 `cross_verify` / 控制台徽章（保留 `tp-extract` 写入的 `corrected` / `needs_review` 徽章）与 `verify_report.json`，并统一生成最终 HTML 控制台与当日数据库备份。

---

## 四、已知数据盲区

受限于公开免费可编程数据源边界，以下维度暂不在本系统直接采集范围内：

- 港口排船表与船舶压载/满载吃水状态、航运战争险费率；
- 中国国储拍卖逐笔明细、非公开机构付费基差（美巴 FOB 升贴水、俄罗斯小麦 FOB/出口税阶梯）；
- 付费墙或强反爬保护源（如 Baltic 官方付费指数、BMD 期货、MOEX/受限债券终端、GAIN 报告页面）；
- 不可回补的档案类历史：全新数据库从零回填时，§六 `psd_vintage` 修订轨迹与 §七 政策哨兵历史均自首次运行日起逐步累积。
- §九 东亚快源的边界：中国海关自身月度数据不直接采集（滞后 M+7，由伙伴侧数据作先行代理）。
