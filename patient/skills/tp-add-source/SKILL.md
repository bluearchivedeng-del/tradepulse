---
name: tp-add-source
description: trade-pulse 新数据源接入剧本(用户裁决放行后使用)。从零把一个新数据源接到控制台:裁决与选型(免费/免key/可编程/红线)→ 端点攻坚(browser-to-curl)→ 采集器规范(纯标准库/幂等/退避/增量重叠窗)→ 接线六件套(模块/main.py/config/db SCHEMA/生成器+§八源表登记+CSV/文档)→ 验证闭环(单跑→status→backfill→accept.sh 基线 diff)。含历史接线判例(列位守卫/量纲防呆/探针验码/AI 给的 URL 必实测)。项目运行期默认勿主动新增数据源。
---

# tp-add-source:新数据源接入

**前置裁决**:项目处于运行期,**勿主动新增数据源或控制台章节**(AGENTS 约定)——本技能在**用户明确放行**后使用。接到需求先回一句确认范围(源/品种/频率),再动工。

## 第 0 步:选型核查(动工前,5 分钟)

- **盲区先查**:`docs/README.md` 附录 D(已证伪/付费/无免费源清单)——已攻坚失败的源不重复攻坚(判例:乌债日频十端点、密西西比水位 USGS 证伪)。
- **三条硬门槛**:免费(或免费层 key);免登录墙;可编程(curl 可复放或经 browser-to-curl 攻坚到 A/B 级)。
- **红线**:东财全线禁用;不绕反爬(签名头/验证码/登录墙=站点边界)。
- **频率与滞后评估**:日度/周度/月更?滞后几天?→ 决定它进哪一节、§八 数据源状态表用哪个预期模型(`_lag_stat/_weekly_stat/_fgis_stat/_monthly_stat/_psd_stat`,新节奏须新增模型)。
- PSD 类"按代码查询"的 API:**接新品种必须回读响应的 commodity/名称字段实值**,不能只看 200 有数据(判例:豆油 4235000 实为橄榄油,2026-11-06 考古实锤)。AI/外部给的端点 URL 一律先 curl 实测(判例:Gemini 给的 FAS 静态页全 404)。

## 第 1 步:端点攻坚

按 **browser-to-curl 技能**执行(第 0 步 curl 分类 → 必要时渲染抓 XHR → 差集定位 → curl 复放分级)。终点 = curl 可复放的 URL + 响应结构 dump 到 /tmp 确认解析方案。

## 第 2 步:采集器规范(skills/src-<name>/collector.py 硬约束)

- **纯标准库**(urllib/json/zlib/csv/re;禁止 requests/playwright);
- **幂等写入**:`db.upsert_many` / `INSERT OR REPLACE`(重跑安全,collect 每日重叠拉取的前提);
- **重试退避**:线性或指数(portwatch 判例:8 次指数退避跨坏节点窗);429 递增退避(exportsales 判例);
- **增量 + 重叠窗**:增量起点 = 全表 MAX(date) 回退 N 天(港口 N=12;**自愈不变式=缺口只能尾形**:升序拉+遇错即停 ⇒ MAX 不虚高);回填/新序列全史用小块防深分页(ArcGIS offset>1 万 400 判例);增量与回填**分道**(portwatch 2026-11-05 判例);
- **守卫**:表头列位守卫(FGIS 0/8/14 判例——错列比报错危险)、完整期数守卫(防滴流截断文件污染分位)、量纲防呆(`_normalize`:美元/蒲 vs 美分/蒲 差 100 倍判例);
- **单源故障隔离**是 main.py `_safe` 的职责,采集器内勿吞异常;
- **docstring 写判例**:端点结构/解析坑/回退链——这是 tp-collect 技能"判例在 docstring"原则的落点;
- 探测上游用 config 真实 id(portNNNN),LOCODE 会得到 200 合法恒 0 行的假读数(判例)。

## 第 3 步:接线六件套(缺一=断链;每件都有既有模式可抄)

1. **新建源技能 `skills/src-<name>/`**:`SKILL.md`(参照既有 src-* 技能:源端点/落表/频率/config 键/运行与自升级闭环/判例速查)+ `collector.py`(第 2 步规范);
2. **`tp/__init__.py` 装载器注册**:`_SOURCES` 加一行(装载名 → 技能内文件;主程序与生成器经 `tp.<名>` import);
3. **`main.py`** backfill 与 collect 双接线(`_safe` 包装)+ **`config.json`** 监控清单键(**只用编辑器改,禁 checkout/reset**);
4. **`skills/kernel/db.py`** 新表 SCHEMA + freshness 登记——**改 SCHEMA 后必须内存库 `executescript` + 表清单核对**(py_compile 不查 SCHEMA 字符串;2026-11-06 判例:误删 news_event 建表头成孤儿行);
5. **`skills/tp-console/reality_console.py`**:页面块(时钟归属先裁决)+ **§八源状态表登记**(漏登记=仪表盘不完整)+ docs/接口复现手册.md 登记(端点真源与复现命令同步,2026-11-12 起§〇 已迁手册)+ CSV 导出(**必须带主键 ORDER BY**,行数注释会进 index.html);
6. **文档** `docs/README.md`:模块节(功能/接口/读法/维护)+ 附录 A 总表 + 附录 C 判例 + 附录 E 记档;`skills/tp-collect/collectors.md` 速查表加行。

## 第 4 步:验证闭环

```bash
python3 skills/tp-collect/scripts/run_one.py <name>       # 单跑,行数 ≥1
python3 main.py status                                      # 该表新鲜度达标
python3 main.py backfill                                    # 全史回填(新序列越早回填越好:<30 期显示"⏳样本积累中")
bash skills/tp-console/scripts/accept.sh                   # 基线 diff:新增块的每一段都必须能归因
```

回填后抽查 3-5 个数值与源站人工对值(判例:SECEX 回填后与 API 直查逐位一致才算过)。

## 历史接线判例速查

- 两源 join 的键必须核取值域,大小写是隐雷(FGIS 大写 vs FAS 小写,`=` 恒空和判例);
- WordPress 站的 `wp-json` 媒体 API 是 PDF 报告的 URL 发现通道(ukrbonds);
- ArcGIS 系源复用 portwatch 的分页/分块工具;服务端每请求 3-5s 时延与行数无关,合并请求是唯一提速路径;
- api.data.gov 体系公共 DEMO_KEY 免注册但限速 ~20-30 次/时,须断点续跑;个人免费 key 走 `.env`(已 gitignore);
- 新增国别/品种优先纯 config(零代码):psd_countries/ports/tradenow 均为 config 驱动。
