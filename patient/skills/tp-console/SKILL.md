---
name: tp-console
description: trade-pulse 控制台(reality_console/index.html,八节)生成与验收。当需要重生成唯一产物、页面某节缺数或显示错误、改动本技能内 reality_console.py/charts.py 或 config 后回归、大扫除后验证零错删时使用。含章节↔数据表↔采集器映射表(排障索引:页面哪块坏了→去修哪个文件)与逐字节 diff 验收协议(与基线对比,时间戳归零后应为空;一键脚本 accept.sh)。页面数据陈旧→采集层问题→转 tp-collect/对应 src-* 技能。
---

# tp-console:控制台生成与验收

**唯一产物** = `reality_console/index.html`(八节;目录在 .gitignore,本地查看)。
生成器 = 本技能内 `reality_console.py`(2026-11-07 代码随技能存放;内部自带 `charts.generate` 刷新乌债图;直查全库各表;公共件 charts/indicators/report 也随本技能存放,数据底件在 skills/kernel/db.py)。
`main.py` 只有 backfill/collect/status 三个采集入口。

## 第 1 步:生成

```bash
python3 skills/tp-console/reality_console.py
# 预期:[reality-console] index.html + 144 张图(随 config 监控清单增减) + 10 个 CSV → .../reality_console
```

本地查看:`python3 -m http.server 8642 --bind 127.0.0.1`(项目根目录起)
→ http://127.0.0.1:8642/reality_console/index.html(2026-11-12 产物归一:乌债图与控制台图同目录,从 reality_console/ 子目录起服亦可)。

## 第 2 步:验收(改动生成器/charts/config 后必做)

**一键脚本**(固化下述全协议,含图表孤儿与 CSV 稳定性检查):

```bash
bash skills/tp-console/scripts/accept.sh
# 输出:PASS(归零 diff 空)/ REVIEW(列出全部变化块,逐段核对)
#      + 图表零孤儿零缺失 + CSV 连跑哈希稳定
```

手动等价(脚本失效时):

```bash
cp reality_console/index.html /tmp/base.html      # 改动【前】存基线
python3 skills/tp-console/reality_console.py     # 重生成
diff <(sed 's/[0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\} [0-9:]*//g' /tmp/base.html) \
     <(sed 's/[0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\} [0-9:]*//g' reality_console/index.html)
```

- 数据未变时:**期望 diff 为空**(时间戳已归零;§八的生成时间也被归零)。
- 有 diff 输出:逐行核对,每一段都必须能解释为本次意图改动——**任何解释不了的差异=错改**。
- 统计 diff 块数用 `grep -E "^[0-9]"`(旧判例:`^[0-9]+[acd]` 不匹配 `117,119c` 多行区间)。
- 判例:2026-11-02 大扫除(删 ~1000 行代码后 218KB 逐字节一致)= 零错删。
- 采集器刚更新过数据则 diff 含预期数据变化——此时对"变化行"逐行核对数值方向。
- CSV 导出必须带主键 ORDER BY(无序 SELECT 行序跨连接不稳定,会破坏 diff 前提)。

## 第 3 步:章节↔数据↔采集器映射(排障索引)

读法:**页面数据旧/空 → 此表找采集器 → 转 tp-collect 技能;显示/排版 bug → 改 reality_console.py → 必跑第 2 步验收。**

| 节 | 内容 | 读表 | 采集器(断源找它) |
|---|---|---|---|
| 〇(已撤 2026-11-12) | 仅顶部红线警示行;接口表迁 docs/接口复现手册.md | — | — |
| 一 | 海峡日度通行(三船型灯:干散/油轮/集装箱)+航贸运价参考子区(2026-11-22 判定层撤销,与 AIS 并读鉴别真伪) | chokepoints_daily;freight_daily(BCI/BSI/BDI/BCTI/BDTI 五指数全史+近6月图) | portwatch / freight |
| 二 | 中国港口地域观察(仅采中国 72 港,五区域聚合+覆盖率行+区域挂靠画像) | ports_daily(中国)+ ports_meta(静态,空表自愈) | portwatch |
| 三 | 国别月度物量 | wto_monthly(TN_ 前缀) | tradenow |
| 四 | 异常聚焦 | 一/三节注册的异常序列 | portwatch / tradenow |
| 五 | 对华装船:ESR 签约+FGIS 检验+日度大单 | esr_weekly + fgis_weekly + esr_daily | exportsales / context |
| 六 | PSD 库存时钟(6 品种) | psd_annual + psd_vintage(营销年时钟) | usda |
| 七 | 哨兵+乌主权债 | news_event(滚动 5 日窗)+ bond_daily 日频(MI 交易日)+ 图两张 ukr_bond_{full,6m}.svg | newswatch(**必须代理**)/ ukrbonds(run_mi,**必须代理**)/ charts.generate |
| 八 | 生成时钟+数据源发布状态表(12 源×节奏/数据至/三态) | 各表 MAX(date)+节奏预期(内建) | 全体采集器 |
| — | 公共件 | — | skills/kernel/db.py、skills/tp-console/{indicators,report,charts}.py(tp/ 为装载器) |

## 维护判例(改页面时先读)

- **数据时钟**(2026-11-03 裁决,2026-11-10 §四 并入后改号):一/二/四(异常聚焦,随注册节)=自然最新;三=物量月度;五/六/七各自时钟;八=元层时钟表。**新增章节必须决定时钟归属**;§八数据源状态表与 docs/接口复现手册.md 同样须登记新数据源(漏登记=仪表盘不完整)。
- **列序**:`config psd` 数组顺序 = 世界表/矩阵的全部列序(谷物前、棕榈油垫底)。
- **小字约定**:吨数列小字=同比%、月数列小字=较上年 Δ月——三表一种语言。
- **图表**:全部落 `reality_console/charts/`(自生成,2026-11-12 产物归一——乌债图 `ukr_bond_{full,6m}.svg` 同目录,reports/ 退役,无跨目录引用);**命名规范 `{节区码}_{主体}[_变体].svg`**:cp/cn/tn/esr/fgis/ukr,zoom=近 6 月放大、full=全史、6m=近 6 月。乌债图头部两行(主标题/源注+图例),单行会重叠(判例)。
- **自动化**:本地 crontab 每日 10:30 调 `tools/daily.sh`(collect→代理补跑→控制台重生成→数据库快照;@reboot `tools/catchup.sh` 开机补跑)。
