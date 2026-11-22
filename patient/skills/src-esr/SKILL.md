---
name: src-esr
description: USDA FAS 出口销售采集技能(ESR 周度签约 keyed API + newsroom 日度大单公告)→ esr_weekly + esr_daily,供§五 签约腿(政治大单/洗船/隐蔽买盘第一现场)。当§五 签约数据停滞、ESR 采集失败、429 限速或 FAS 页面/接口变更时使用。代码即技能,修码=自升级。
---

# src-esr:USDA FAS 出口销售(周度签约 + 日度大单)

**源与端点**:①ESR keyed API `GET https://api.fas.usda.gov/api/esr/exports/...`(api.data.gov 体系;key 优先级 `.env` FAS_API_KEY → config → DEMO_KEY 免注册回退;个人 key 于 api.data.gov 免费注册,`patient/.env` 为 gitignore 密钥位——**新机器部署须手动申请或搬运**,DEMO_KEY 约 30 次/时从零回填必 429,判例 2026-11-20);②FAS 官网 newsroom 日度大单公告(`www.fas.usda.gov/newsroom/...`,完整浏览器头三件套直连过 Akamai=合法 B 类)。
**落表**:`esr_weekly`(周度签约/装船/在手,负净签约=洗船)+ `esr_daily`(≥10 万吨公告,slug+品种+目的地主键)。
**频率与滞后**:周度周四 08:30 ET 当日可得 + 日度次日;按营销年返回全周记录(标签=结束年);country 5700=中国 9990=未知目的地。
**config 键**:`exportsales`(品种码/国别/回填页数等)。
**消费节区**:§五 L0 判定横幅/L1 签约腿/L2 十二周对齐;§八 ESR+大单两行源状态。

## 运行与自升级闭环

```bash
python3 skills/tp-collect/scripts/run_one.py exportsales            # 周报(增量)
python3 skills/tp-collect/scripts/run_one.py exportsales --daily    # 日度大单
python3 skills/tp-collect/scripts/run_one.py exportsales --backfill # 全史回填
```

1. 单跑复现 → 2. 读 `collector.py` docstring(端点/解析四版迭代/断点判例)→ 3. 改 `collector.py` → 4. 复跑至新周入库 → 5. `bash skills/tp-console/scripts/accept.sh`。

## 判例速查

- **429 递增退避 + 按作物年断点续跑**(DEMO_KEY ~20-30 次/时);key 来源由 `_resolve_key` 返回并打进日志;
- **断点续跑守卫仅限 backfill 模式**——日常 collect 无条件重拉(判例:曾因守卫误伤致增量停摆两周);
- 日度公告解析:meta description 被截断须进逐条页 ul 锚定;相关公告卡片含别人家全文勿取"最长段";日期以条页 datePublished 优先;"during MY 2026/2027" 两变体/连字符拆分/期权接收豆变体均已容错;
- 增量=整页已知即止,回填模式深翻——断点逻辑必须区分两模式;
- 零活动周 API 无行=真零(停买),非缺口;upsert 永不删行。
