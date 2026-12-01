---
name: src-ukrbonds
description: 乌克兰主权债日频收盘价采集技能（Markets Insider 图表接口），写入 bond_daily（UKRBOND_*D 序列），供控制台 §七 消费。受限网络环境下需经代理访问。当乌债数据停滞或端点变更时使用。
---

# src-ukrbonds：乌克兰主权债日频收盘（Markets Insider）

- **上游接口**：`GET https://markets.businessinsider.com/Ajax/Chart_GetChartData?instrumentType=Bond&tkData=1,<ChartValor>,16,333&from=19700201&to=YYYYMMDD`。仅需常规 `User-Agent` 即可返回交易所日收盘 OHLC JSON 全史（2024-09 新券上市起），仅含价格不含到期收益率（YTM）。
- **入口函数**：`run_mi`（全量覆盖幂等写入）；受限网络环境下直连易超时，需配置代理运行，因此直连探测采用短超时并遇首错即停。
- **目标表**：`bond_daily`，写入四只日频序列（`UKRBOND_2029D`、`UKRBOND_2034D`、`UKRBOND_2035D`、`UKRBOND_2036D`，单位为美分/美元面值）。
- **更新节奏**：交易日收盘当日更新；周末与美债市场假日无新行属正常现象。
- **配置键**：`config.json` 中的 `ukrbonds.mi_ids`（债券代码至 `ChartValor` 映射）。
- **消费节区**：控制台 §七 乌主权债汇总表及双线趋势图（`reality_console/charts/ukr_bond_{full,6m}.svg`）、§八 数据源状态表。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py ukrbonds          # 直连环境
python3 skills/tp-collect/scripts/run_one.py ukrbonds --proxy  # 代理环境
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring → 修改 `collector.py` → 复跑确认 `bond_daily` 更新至最近交易日 → 必要时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与排障要点

- **`ChartValor` 来源**：债券详情页 HTML 中内嵌 `model={"ChartValor": ...}`，按 ISIN 构造债券页 URL 可核对或补充仪器 ID。
- **合规边界**：该图表 JSON 接口无需 cookie 或客户端签名；若候选替代接口存在签名头或验证墙，须止步并遵守不绕反爬原则。
- **假日与零新行语义**：非交易日运行写入 0 行属正常现象，不应误判为断源。
