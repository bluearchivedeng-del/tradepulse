---
name: src-ukrbonds
description: 乌主权债日频采集技能:Markets Insider 交易所收盘(Chart_GetChartData 端点,需代理)→ bond_daily(D 后缀序列),供§七 停火预期市场定价腿。当乌债表停滞(每交易日应更新)、采集失败或端点变更时使用。代码即技能,修码=自升级。
---

# src-ukrbonds:乌主权债日频(Markets Insider)

**run_mi(现役独腿)**:Markets Insider 图表端点 `https://markets.businessinsider.com/Ajax/Chart_GetChartData?instrumentType=Bond&tkData=1,<ChartValor>,16,333&from=19700201&to=YYYYMMDD` 返回交易所日收盘 OHLC 全史(2024-09 新券上市起,一次全量覆盖幂等);**仅价格无 YTM**;**本机必须代理**(直连网络层慢超时 120s,故 run_mi 短超时+首错即停,生产路径=daily.sh ②c 代理段)。
**落表**:`bond_daily`——日频 UKRBOND_*D 四只(2029/2034/2035/2036,2030B 页待查;date=交易日;price=美分/美元面值)。
**频率与滞后**:交易日收盘当日;config `ukrbonds.mi_ids`(ChartValor 映射)。
**消费节区**:§七 乌债表+ 图两张 ukr_bond_{full,6m}.svg(生成时经 charts.generate 刷新,落 `reality_console/charts/` 与控制台自有图同目录——2026-11-12 产物归一,reports/ 退役)+§八 源表 MI 行。

**EAVEX 周频腿(run)已于 2026-11-11 停采删除**——同日三轮裁决:先"仅保留日频展示、采集保留为 YTM 档案",后用户令大扫除"以当前控制台 HTML 为标准,不参与生成的内容不再需要"→周频零消费,采集随之退役。历史数据已于 2026-11-12 清库(无 D 后缀序列,清前快照 db-purge-20261112-152841.gz);周频沿革与攻坚判例(WordPress 媒体 API 发现 PDF→纯标准库 zlib 解析、kerning _squash 判例)见 docs/README.md 附录 C/E 与 git 历史;**复活=git 恢复 run() 一族 + main.py 接线 + config ukrbonds.start 键**。

## 运行与自升级闭环

```bash
https_proxy=http://127.0.0.1:7897 python3 skills/tp-collect/scripts/run_one.py ukrbonds  # 需代理
```

1. 单跑复现("日频 4 只写入 N 行 → 数据至 X",无新数据 0 行属正常)→ 2. 读 `collector.py` docstring → 3. 改 `collector.py` → 4. 复跑至 bond_daily 恢复最近交易日 → 5. `bash skills/tp-console/scripts/accept.sh`(§七 表与图随之更新)。

## 判例速查

- **MI 日频端点(2026-11-10 攻坚)**:browser-to-curl 全流程发现——债券页 HTML 无内嵌序列(finando 图表运行时拉取)→ 浏览器抓 performance 定位 XHR → curl 复放 A 级(仅 UA 即 200);**ChartValor 在债券页 HTML `model={"ChartValor":…}` 内嵌**,按 ISIN 构造 slug(`…/bonds/ukrainedl-notes_2024{YY}_regs-bond-{年}-xs{ISIN}`)抓页即得;端点无鉴权无 cookie 需求,但本机直连网络层慢超时(120s)——判"代理腿"而非"源死";全判例在 docs 附录 C MI 条目;
- 日频周末/美债假日跳空属正常;
- 周频时代判例(kerning/_squash/一致性防线)随 run() 删除入 git 历史,复活时再考。
