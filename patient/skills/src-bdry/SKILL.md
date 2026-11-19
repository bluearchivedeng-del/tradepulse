---
name: src-bdry
description: 油轮运价代理采集技能(Yahoo v8,FRO=Frontline 原油轮船东股价,现役独腿)→ grain_daily.FRO,供§一 各海峡油轮序列的 AIS 可能失真判定。本机必须代理(Clash)。当 FRO 序列停滞(>7 天§一 失真判定暂停⚠️)或 Yahoo 接口变更时使用。装载名 market(历史名);技能文件夹名 src-bdry 沿用历史(BDRY 干散腿 2026-11-10 退役,git 可考)。代码即技能,修码=自升级。
---

# src-bdry:油轮运价代理 FRO(Yahoo 腿)

**源与端点**:Yahoo v8 图表接口 `query1.finance.yahoo.com/v8/finance/chart/FRO?interval=1d&range=10y`。**本机必须代理** `https_proxy=http://127.0.0.1:7897`(直连为区域同意墙 403;daily.sh ②b 代理补跑)。
**落表**:`grain_daily` 仅 `FRO` 序列(约 2,500 行;其余序列已清库——BDRY 干散腿 2026-11-12 清出,快照 db-purge-20261112-152841.gz,判例见 docs 附录 B)。
**频率**:日度(交易日)。
**config 键**:`market.quotes`(现仅 FRO 一条;复活退役 quote=加条目+页面块+CSV 判例)。
**消费节区**:§一 AIS 可能失真判定的运价腿(`tp.report._tanker_proxy_pct`,**2019-01-01 起与海峡序列同窗**分位,2026-11-10 用户裁决"时间窗口和 IMF 对上");距令 >7 天=运价腿不可用、失真判定暂停⚠️(2026-11-12 撤销冻结回退,freight_daily 已清库)。

## 运行与自升级闭环

```bash
python3 skills/tp-collect/scripts/run_one.py market --proxy
```

1. 单跑复现(观察"FRO 写入 N 行")→ 2. 读 `collector.py` docstring(量纲防呆 `_normalize`/重试退避)→ 3. 改 `collector.py` → 4. 复跑至 FRO 恢复最新交易日 → 5. `bash skills/tp-console/scripts/accept.sh`(grain_daily.csv 行数注释随之变化)。

## 判例速查

- Yahoo 直连 403(同意墙)、代理下偶发 429,重试即过;
- **量纲防呆**:美元/蒲 与 美分/蒲 相差 100 倍——`_normalize` 按 unit 限定修正(新 quote 复活时留意);
- **FRO 代理口径**(2026-11-10 裁决):VLCC 现货直接驱动船东盈利,分位高≈原油轮运价偏热;股价含市场 β/派息噪声,只作悖论腿——通行分位 <10 × FRO 分位 >90 挂"可能失真"旗,旗文案直给猜测(货仍在流动+读数失真为主/真断航抢运力为次);**BWET 弃用判例**:小盘 ETF 的 Yahoo 行情须先验数据形态(bar 级 ±20% 跳变/不复权/月度采样自相矛盾),详 docs 附录 C;
- BDRY 干散腿 2026-11-10 随"失真判定仅油轮"裁决退役,序列已于 2026-11-12 清出 grain_daily(快照 db-purge-20261112-152841.gz;复活=加回 quote+report 恢复 _dry_proxy_pct+重回填)。
