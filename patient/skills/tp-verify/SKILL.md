---
name: tp-verify
description: 跨模块数据真实性外部交叉验证技能（Google News RSS）。在控制台生成后从多数据源随机抽样（韩国旬/月报、台湾月报、越南月报、波罗的海运价 BDI）与外部权威新闻核对，写入 cross_verify / korea_verify / tw_verify 并输出 reality_console/verify_report.json。
---

# tp-verify：跨模块随机抽样外部交叉验证

本技能将原本散落在采集器内的 Google News RSS 交叉验证彻底解耦出来，使全部 `src-*` 技能保持纯粹的爬虫/采集职责。控制台生成后执行本技能，从当前库中跨模块随机抽取近期数据并核对外部新闻标题。

## 运行方式

```bash
python3 skills/tp-verify/verifier.py --sample 5                # 跨模块随机抽检 5 条（默认）
python3 skills/tp-verify/verifier.py --sample 8 --seed 42      # 指定随机种子复现抽样
python3 skills/tp-verify/verifier.py --modules korea,taiwan    # 仅抽检指定模块
python3 skills/tp-verify/verifier.py --mode pending            # 全量补验窗口内未 verified 的韩/台期次
```

## 支持的核验模块（声明式注册，便于扩展）

| 模块键 | 来源表 | 检索语言 | 核验指标与容差 | 落表 |
|---|---|---|---|---|
| `korea` | `korea_flash` | 韩文 (`KR:ko`) | 出口亿美元（±2 亿）、同比（±0.3%）、半导体 | `cross_verify` + `korea_verify` |
| `taiwan` | `partner_monthly` (`TW`) | 繁体 (`TW:zh-Hant`) | 出口亿美元（±2 亿）、同比（±0.3%） | `cross_verify` + `tw_verify` |
| `vietnam` | `partner_monthly` (`VN`) | 英文 (`US:en`) | 出口十亿美元（±0.5B）、同比（±0.5%） | `cross_verify` |
| `freight` | `freight_daily` (`BDI`) | 英文 (`US:en`) | BDI 指数点数（±3%） | `cross_verify` |

## 输出产物

- SQLite 统一抽检表 `cross_verify`（以及向后兼容控制台 §9 的 `korea_verify` / `tw_verify`）。
- 结构化抽检报告 `reality_console/verify_report.json`（含抽检统计、命中证据与 `mismatch` 告警），可供后续 AI 分析报告直接消费。
