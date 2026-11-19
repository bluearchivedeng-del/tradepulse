---
name: browser-to-curl
description: 把"curl 打不开 / 要浏览器才能看"的数据网站转成可编程的 curl 接口。当 curl 返回空壳 HTML、403,当某个数据源被描述为"无 API、要浏览器、被墙、要登录",或要给 trade-pulse 接入任何新数据源时,必须使用本技能。流程:无头渲染 → 抓 performance 资源清单定位 XHR 端点 → 交互触发目标数据 → curl 复放并分级(开放/需请求头/会话绑定/反爬墙)→ 转入 tp-add-source 技能接线。浏览器只用于发现,绝不进生产。本技能通用,可脱离 trade-pulse 单独分发。
---

# browser-to-curl:SPA 数据源端点发现 → curl 化

多次实战验证(欧盟 agdata REST、FAO GIEWS FPMA、印度 DGFT、FAS ESRQS),是本项目接入新数据源的标准攻坚剧本。本技能只负责**把端点找出来并验证 curl 可复放**;找到后的采集器落地与接线见 tp-add-source 技能。

## 三条原则(先读,决定后面所有分支)

1. **浏览器只用于发现,绝不用于生产。** trade-pulse 运行时是纯标准库(`tp/` 下禁止 playwright/selenium 依赖)。无头浏览器是调研期显微镜,终点必须是 **curl 可复放的 URL + 纯 urllib 采集器**。发现用脚本放本技能 `scripts/` 目录,不放 `tp/`。
2. **不要绕过认证或反爬。** 登录墙、JS challenge、验证码是站点边界,不绕。这类源改找**官方镜像或替代源**(判例:印度消费者事务部直连 403 → 发现 FAO GIEWS 正是其数据镜像,直接接镜像)。
3. **先分类,再动手。** 很多"听说要浏览器"的站点其实 curl 直连可用(判例:DGFT 通知页、FAS newsroom 完整浏览器头三件套即 200)。浏览器攻坚是倒数第二步,不是第一步——先花 1 分钟 curl,可能整条流程都不需要。

## 第 0 步:curl 分类(1 分钟)

```bash
curl -sL -A "Mozilla/5.0" -o /tmp/probe.html -w "%{http_code} %{size_download}\n" "目标URL"
grep -c "<script" /tmp/probe.html   # 脚本标签多而正文少 = SPA 壳
grep -oE "https?://[^\"']*(api|json|rest)[^\"']*" /tmp/probe.html | sort -u
```

按结果分四类,只有 A 类走浏览器流程:

| 类 | 特征 | 处置 |
|---|---|---|
| **A. SPA 壳** | 200,HTML 里只有 JS bundle,数据不在源码里 | → 第 1 步浏览器攻坚 |
| **B. 直接可用** | 数据就在 HTML/CSV/JSON 里(可能藏在注释或隐藏表格) | curl + 正则直接写采集器(判例:IGC 首页隐藏表) |
| **C. 403/反爬** | Akamai/Cloudflare challenge、UA-TLS 指纹检测 | 换端点试探(判例:CFTC 主 API 403 但官方 zip 直链 200;FAS 官网裸 curl 403 但完整浏览器头三件套 200=合法 B 类);仍不通 → 声明盲区,不绕 |
| **D. 要登录** | 跳登录页/需会话 | 找官方镜像或二手源;没有就声明盲区 |

## 第 1 步:无头渲染(二选一)

**宿主代理环境有浏览器自动化能力**(浏览器技能/DevTools/人工开页):直接用,在第 2/3 步的页面上下文里执行给出的 JS。

**裸环境**:`scripts/discover_xhr.py`(playwright,仅调研用):

```bash
pip install playwright && playwright install chromium   # 一次性
python3 skills/browser-to-curl/scripts/discover_xhr.py "目标URL" \
    --click "CSS选择器1" --click "CSS选择器2" --wait 4 --out /tmp/requests.json
```

## 第 2 步:抓 performance 资源清单,定位候选端点

页面加载完成后执行(浏览器控制台或 evaluate):

```js
performance.getEntriesByType("resource")
  .map(e => e.initiatorType + "\t" + e.name).join("\n")
```

找 `fetch`/`xmlhttprequest` 类型、URL 含 `api|rest|json|query|download` 的条目。**SPA 的数据几乎必经 XHR**,静态壳里看不到的数字一定在这里。

## 第 3 步:交互触发目标数据,二次抓取做差集

首屏清单往往只有框架请求。**点开你要的那个数据所在控件**(切标签页、勾国家、选商品),再抓一次清单——**新增的 URL 就是目标数据端点**。这是整个方法的核心动作。

已知坑:控件可能是隐藏元素(判例:FPMA 网格首列 checkbox 是 hidden),常规 click 超时——改用 JS 直接 `document.querySelector(sel)?.click()`,或按可见性过滤后再点。

## 第 4 步:curl 复放并分级

拿第 3 步的 URL 原样 curl(注意 URL 里的空格要 %20 编码):

```bash
curl -s -A "Mozilla/5.0" "端点URL" | head -c 500
# 不通再逐项补:Referer、Accept、Origin;先试无 cookie
```

| 级 | 复放结果 | 处置 |
|---|---|---|
| **A 全开放** | 裸 curl 即返回数据 | 直接写采集器(最佳,多数官方 API 是这级) |
| **B 需请求头** | 补 UA/Referer 后通 | 采集器带上这几个头即可,仍是零依赖 |
| **C 会话绑定** | 必须 cookie/token 且 token 难获取 | 降级为人工盯梢/镜像源/盲区声明(判例:AGMARKNET;ESRQS 匿名 OAuth token 铸造流程在 bundle 中不可寻=不可编程) |
| **D 反爬墙** | 复放被挑战页拦截 | 放弃该端点;不绕墙;回第 0 步换类 C 思路找镜像 |

## 第 5 步:转入接线

A/B 级端点即视为攻坚成功——采集器代码、接线清单与验证流程见 **tp-add-source 技能**(接线六件套)。

**样本积累期注意**:新序列历史 <30 期时指标系统自动标"⏳ 样本积累中",不显示分位——回填越早越好。

## 判例集(实战的差异化路径)

| 案例 | 入口误判 | 实际路径 | 关键动作 | 产物 |
|---|---|---|---|---|
| 欧盟谷物价(已停采,git 可考) | 以为要爬页面 | 第 0 步即发现官方 REST API | curl 直接验证 | tp/eucereals.py(git 历史) |
| FAO GIEWS FPMA(已停采,git 可考) | curl 只回 SPA 壳(A 类) | 第 1-3 步全流程 | performance 抓包 + 勾选隐藏 checkbox 触发数据调用 + 差集定位 `FpmaSeriePrice/{uuid}` | tp/giews.py(git 历史) |
| 印度 DGFT | 传闻"要浏览器" | 第 0 步 curl 直连即通(B 类) | 正则抽通告清单;PDF 是扫描件 → pdftoppm 转图读 | config india_policy 核校 SOP(键已删) |
| 印度 AGMARKNET(反面) | — | 403/需会话(C/D 级) | 不绕,找镜像(GIEWS) | 盲区转已解决 |
| 乌克兰主权债 EAVEX | 以为要金融终端数据 | 第 0 步 curl 分类即通(B 类) | **WordPress 站的 wp-json 媒体 API 是 PDF 报告的 URL 发现通道**;PDF 抽文本用 zlib 解压流+文本算子(纯 stdlib);kerning 散空格调正则规整化 | src-ukrbonds 技能(2026-11-11 停采删除,判例存档) |
| FAS ESRQS(反面) | 前端内部 API 可返全量 CSV | 需页面内匿名 OAuth Bearer,铸造流程 bundle 不可寻(C 级) | 放弃前端 API,改走官方 keyed API+公共 DEMO_KEY | src-esr 技能(现役) |

## 红线速查

- 运行链代码(skills/src-*/collector.py、skills/tp-console/、skills/kernel/)出现 playwright/selenium import = 违规(零依赖原则);
- 对反爬墙做绕过(打码/换指纹/重试风暴)= 违规,声明盲区;
- 发现型脚本只放本技能 `scripts/`,不进主程序;
- 每次攻坚的**坑**(隐藏控件、编码、DATE 语法、分隔符)必须写进 `docs/README.md` 附录 C,否则下次重踩。
