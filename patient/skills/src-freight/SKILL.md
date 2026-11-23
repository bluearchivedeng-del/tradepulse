---
name: src-freight
description: 新浪财经宏观库·航贸运价指数采集技能(BCI/BSI/BDI/BCTI/BDTI 五指数日度,§一 运价参考)
---

# src-freight:航贸运价指数(新浪宏观库)

**源与端点**:①`GET http://quotes.sina.cn/mac/view/vMacExcle.php?cate=industry&event=22&from=0&num=5000&condition=`(免 key 免登录直连,GBK 编码 CSV 文本;真实拼写 `vMacExcle`——新浪少拼一个 e;**勿用同门 jsonp 接口 getMacDATA,有 Referer 防盗链**;AKShare 的 BDTI 接口走东财 datacenter,本项目禁源勿参考)。数据倒序(最新在前),首行标题、次空行、第 3 行列头,`, ` 分隔。
**落表**:`freight_daily(index_id, date, value)`——五指数:BDTI 原油轮/BCTI 成品油轮(油运双指数,§一 与海峡油轮 AIS 并读)/BCI 好望角/BSI 超灵便/BDI 干散综合(粮食海运主力船型,接替 11-10 退役的 BDRY 维度)。2006-09-28 起;BHMI(1 点)与 HRCI(2011 断)死列不取;BCTI 约 400 点缺段属源方缺口。
**频率与滞后**:工作日发布,当日可得;全量拉取幂等 upsert(单次约 5000 行,不做增量)。
**config 键**:`freight.indices`(index_id/col/name;col=源表头列名精确匹配,源方改列名会显式报错不静默)。
**沿革**:旧 freight_daily(东财 BDI 族)2026-11-12 东财禁源清库;2026-11-22 用户裁决新浪源复活(撤 AIS 失真自动判定改直接成图并读,FRO 股价代理同日退役)。

## 修复闭环(排障速查)

- 症状"File not found":端点拼写错(`vMaxExcel`/`vMacExcel` 均错;正确=`vMacExcle`)或 cate 拼错(正确=`industry`)。
- 症状"列名未命中":源方调表头,对照响应第 3 行更新 config `freight.indices` 的 col。
- 症状返回空/跳转脚本:确认没误用 jsonp 接口(getMacDATA 需 Referer 且易变);本 Excel 端点实测无防盗链(2026-11-22 判例)。
