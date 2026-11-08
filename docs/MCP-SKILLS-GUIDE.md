# MCP 与 Skills 获取指南(学习手册)

> 调研时点 2026-11。用途:快速找到/复用开源的 agent 能力;配套概念辨析。

## 0. 三层概念(先记这个,再看目录)

```
你的 agent(你调用的 API 模型——始终是你自己的)
 ├── 知识轴:技能(SKILL.md)——教模型"怎么做"(上下文注入)
 └── 能力轴:工具(函数)——让模型"能做什么"(模型发指令,代码执行)
              └── MCP = 工具的"插座协议":标准化暴露/发现/调用工具
```

- **MCP server 里没有别的模型**。playwright-mcp:你的模型说"调 browser_navigate"
  → 协议转给本地 server 进程 → server 驱动浏览器 → 结果回给你的模型。
- 一句话:**技能管"知道",工具管"做到",MCP 管"插座"**。
- 判断测试:把模型关在房间不许碰工具——能知道的是知识(写下来给它读);
  永远不可能知道的是事实(端点此刻通不通),必须用工具拿。
  **缺知识=说得蠢;缺工具=瞎编(幻觉)。** read_runbook 是"快递员"(工具),
  包裹里装的是知识(SKILL.md 文本)——分层切在内容上,不在有无函数调用。
- tp-doctor 落位:技能层=read_runbook(已有);工具层=进程内 6 件(封闭);
  MCP 按需再加(触发条件见 §5)。

## 1. MCP 服务器获取地图

| 目录 | 规模 | 特点 |
|---|---|---|
| [MCP 官方 Registry](https://github.com/modelcontextprotocol)(GitHub) | ~40k | 官方运行,publisher 需验证名字所有权——**可信度最高,首选** |
| [PulseMCP](https://pulsemcp.com) | ~22k | 每日更新;区分"官方 provider / 社区"标签;带 newsletter |
| [Smithery](https://smithery.ai) | ~7.3k | 最大开放市场;**一键安装连接服务**,新手最友好 |
| [mcp.so](https://mcp.so) | ~20k | 老牌社区聚合 |
| [Glama](https://glama.ai) | 数万级 | 索引量最大的聚合器之一 |
| Docker MCP Catalog | 百级 | 服务器带**签名验证**;国内可走 daocloud 镜像拉取 |
| cursor.directory | — | Cursor 专属市场,OAuth 一键添加 |

找法共识:**官方文档 → 官方 Registry → 一个社区市场 → 装前核对维护状态**
(社区目录审查力度参差;跨目录去重后 ~9.4k 个真实 server,数量水分存在)。

### §1b 远程(URL 形态)server 的发现与菜单验收

- **商店式体验的映射**:货架=Smithery/PulseMCP/Claude Connectors Directory;
  商品页=server 详情(工具清单预览+传输类型+厂商链接);**价格页在厂商官网**
  ("发现在店、成交在厂"——计费属底层服务,MCP 皮不代管);本地 stdio 开源
  server 无价格概念(代码免费,算力自付);
- **URL 第一来源 = 厂商官方文档**(远程 server 是托管服务,地址必在官网);
  聚合目录里用 PulseMCP 的 remote 过滤;勿抄二手转贴 URL(过期/钓鱼);
- 已验证可用:GitHub `https://api.githubcopilot.com/mcp/`(PAT 鉴权)、
  Context7 `https://mcp.context7.com/mcp`(免费,查开源库文档);
- **菜单肉眼验收**:`npx @modelcontextprotocol/inspector` 起本地 Web UI,
  填 URL(或 stdio 命令)→ 它替你跑 initialize + tools/list → 活菜单直接看,
  还能手动试调工具;写自己的 server 也用它验收 description 质量;
- 远程形态对照 stdio:URL+鉴权 vs command+args;常驻机房 vs 即孵即焚;
  写工具混在菜单里 → 最小权限凭证 + 按需禁用。

### §1c 四步上线流程(最短路径)

```
① 找货:PulseMCP/Smithery 搜关键词 → 详情页看 工具清单预览/传输类型/厂商链接
② 成交:点厂商官网 → 价格页/免费档 → 注册拿 API key(本地 stdio 开源 server 无此步)
③ 验菜:npx @modelcontextprotocol/inspector 填 URL → 肉眼看 tools/list 菜单,可试调
④ 登记:配置写 URL+凭证(或 stdio 命令)→ 宿主握手 → 菜单自动进模型
```

### §1d 协议角色与时序(发起方/接收运行方)

```
┌─────────── 宿主 Host(装模型的应用:ZCode/Claude/未来的 tp-doctor)──┐
│  模型 ←→ MCP Client(发起方,每 server 一条连接)                    │
└──────────────┬─────────────────────────────────────────┘
               │ JSON-RPC 2.0(stdio 管道 | Streamable HTTP)
               ▼
        MCP Server(接收运行方):本地子进程(即孵即焚)或机房常驻
```

- **模型不直接说 MCP 协议**:模型只发"工具调用意图",harness 替它接线——
  所以进程内函数 ↔ MCP 工具在模型眼里无差别(可互换,v1.5 迁移零改动的原因);
- 线上报文实录(远程 GitHub server 为例):
  `{"method":"initialize",...}` → `{"method":"tools/list"}` →
  server 回菜单(name+description+schema) →
  `{"method":"tools/call","params":{"name":"list_issues","arguments":{...}}}`;
- **自述对称**:server 的 tools/list 三元组 ↔ skill 的 frontmatter
  (name+description)——同一个设计哲学:**描述常驻上下文、内容懒加载**;
  消费侧零 description 要写,作者侧必须写好(它是模型"何时点这道菜"的唯一依据);
- 菜单膨胀:每个工具描述都占上下文,挂太多 server 选择准确率会掉——少而准。

## 2. Skills 获取地图

Skills = 文件夹 + SKILL.md,无协议层,拷贝即用:

| 来源 | 内容 |
|---|---|
| [anthropics/skills](https://github.com/anthropics/skills)(官方,~184k star) | 文档创建(docx/pptx/xlsx/pdf)、创意与工程示例——本机 document-skills 插件即源自此 |
| [VoltAgent/awesome-agent-skills](https://github.com/VoltAgent/awesome-agent-skills) | **1,000+ 技能**,跨 Claude Code/Codex/Gemini CLI/Cursor 兼容 |
| [ComposioHQ/awesome-claude-skills](https://github.com/ComposioHQ/awesome-claude-skills) | 精选清单;"技能=可复用指令包"的定义出处之一 |
| AgentSkillsHub | 开放目录:skills + MCP + 工具,10 项信号评分,8 小时刷新 |
| **ZCode 插件市场** | 第三条供给线:本机 `~/.zcode/cli/plugins/cache/zcode-plugins-official/`(browser-use/document-skills/zcode-guide 由此来) |

官方文档:[Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview)。

### §2b Skills 的"厂商"与获取(对比 MCP 的差异)

- **无 server、无 URL、无 key、无价格**——skill 就是"文件夹 + SKILL.md",
  拷进客户端 skills 目录即用,没有申请/鉴权/计费任何环节;
- "厂商"= GitHub 上的作者/组织:Anthropic 官方(anthropics/skills)、
  社区作者(awesome 清单收录)、**自己写**(项目内 skills/ 目录,最高频来源);
- 获取动作 = clone/下载文件夹 → 放对目录 → 完毕;
- 技能的"自述"= frontmatter(name+description),harness 据此判断何时把
  正文装进上下文(描述常驻、正文懒加载——与 §1d 的 tools/list 对称);
- 阅读技巧:想学写技能,读 anthropics/skills 里 1-2 个 SKILL.md 的
  frontmatter 写法与正文结构。

## 3. 安装三轨道

1. **ZCode**:插件市场直接装(已验证路径);
2. **MCP 客户端**:Claude Desktop 改 `claude_desktop_config.json`;VS Code 内置画廊或项目根 `.mcp.json`;Cursor/Smithery 一键;
3. **Skills**:文件夹拷进客户端 skills 目录(无构建无依赖)。

## 4. 爬虫/浏览器场景(2026 共识)

| 工具 | 适用 |
|---|---|
| **Playwright MCP**(微软开源) | SPA 全控制、复杂交互——tp-doctor D 级攻坚需要的能力形态 |
| **Firecrawl MCP** | 输出干净 markdown、批量爬取,有免费额度 |
| Browserbase / Skyvern | 云浏览器 / 视觉自动化 |

⚠️ **避坑**:Bright Data/Oxylabs 类"anti-bot bypass"服务与 trade-pulse
"不绕反爬"红线直接冲突,本项目语境禁用。
对比评测:[unbrowse 榜单](https://unbrowse.ai/blog/best-mcp-servers-web-scraping-2026) /
[import.io 三方对比](https://www.import.io/post/import-io-mcp-vs-firecrawl-vs-playwright)。

## 5. tp-doctor 的采用原则(与 DESIGN §6 一致)

- 新知识 → 加 skill(零成本:SKILL.md + read_runbook 映射);
- 新能力 → **进程内函数优先**;MCP 化仅在:①复用生态(挂 playwright-mcp 做 D 级)
  ②复用自己(同一套工具服务 tp-doctor 与 ZCode 会话)③v1.5 需要标准注册表;
- v1.5 工具自主选择:先自有注册表(评测在进程内最干净),MCP 是之后加的适配层;
- 外部能力属**宿主层**(ZCode 会话直接用);进 tp-doctor 消费层必须走
  白名单评审(AGENTS.md"新工具=新权限")。

## 6. 安全三条(装任何第三方 MCP 前)

1. 查 publisher + 最后更新时间 + **完整工具清单**(一个"天气 server"理论上可带任意工具);
2. 警惕**经工具输出注入的 prompt injection**(网页内容→模型上下文);
3. MCP server = 第三方代码进入信任边界——与本项目 egress 白名单同源哲学。

## 7. 国内网络注意

GitHub/npm 直连不稳走代理(7897);Docker MCP Catalog 可走 daocloud;
Smithery/PulseMCP 为 Web 站,一般可直连。

## 8. 热门榜单 TOP50×2(逐行注释版;调研 2026-11;头部=多源公认,18 行后=分类代表)

**生态数据**:官方 Registry 47,879 server;SDK 月下载 9700 万;~49% 软件公司
已用;装机四件=Filesystem/GitHub/Playwright/Context7;Playwright 流量第一
(周访 ~550 万);82% 实现有路径类漏洞(装前过 §6)。

### MCP 50
浏览器/网页:1.playwright(驱动真实浏览器,SPA 攻坚) 2.chrome-devtools
(性能trace/网络/控制台) 3.firecrawl(爬取转markdown) 4.puppeteer(无头
Chrome) 5.browser-use(LLM 浏览器层) 6.fetch(URL转文本)
官方参考系:7.filesystem(受控文件读写) 8.github(仓库/issue/PR) 9.context7
(注入最新库文档) 10.git(本地git) 11.sqlite 12.postgres 13.slack
14.google-drive 15.google-maps 16.memory(知识图谱记忆) 17.sequential-
thinking(分步推理草稿纸) 18.time(治"不知今天几号")
代码/DevOps:19.serena(语义代码检索,LSP) 20.desktop-commander(进程/终端
控制) 21.vercel(部署/日志) 22.sentry(报错归因) 23.docker 24.kubernetes
25.shadcn-ui(组件生成) 26.gitlab
数据库/云:27.supabase 28.neon(Postgres分支) 29.prisma(ORM查库) 30.mongodb
31.redis 32.cloudflare(Workers/KV/R2)
搜索/知识:33.tavily(LLM搜索) 34.exa(语义搜索) 35.brave-search
36.duckduckgo(免key) 37.perplexity-ask 38.deepwiki(仓库转wiki)
SaaS:39.notion 40.linear(项目) 41.stripe(支付) 42.zapier(7000+应用)
43.atlassian(Jira+Confluence) 44.figma(设计稿转代码) 45.gmail 46.airtable
47.salesforce
AI平台:48.vectara(RAG检索) 49.pinecone(向量库) 50.langchain-mcp(生态桥)

### Skills 50
公认头部:1.superpowers(工作流合集,#1装机) 2.docx 3.pptx 4.xlsx 5.pdf
(表单抽取口碑王) 6.mcp-builder(教模型写MCP server) 7.skill-creator(教
模型写技能) 8.webapp-testing(GUI黑盒测试) 9.GSD(交付纪律流) 10.GStack
(全栈流程)
官方其余:11.artifacts-builder 12.brand-guidelines 13.canvas-design
14.algorithmic-art 15.slack-gif-creator 16.internal-comms 17.theme-factory
工作流/研究:18.wayfinder 19.research(多源交叉验证) 20.implement
21.code-review 22.commit-message 23.git-workflow 24.debugging(假设-验证
循环) 25.prompt-writing
编码规范:26.frontend-design 27.tailwind 28.react 29.nextjs
30.typescript-style 31.python-style 32.api-design 33.sql-optimizer
34.regex 35.refactoring 36.performance 37.security-audit
测试/运维:38.pytest 39.playwright-测试 40.docker-compose 41.k8s-debug
42.aws-cli 43.sentry 44.supabase 45.webhook 46.mermaid 47.文档生成
数据/研究:48.xlsx-formula 49.pdf-form-filling 50.web-research
两派分裂:大工作流技能(Superpowers/GSD,操控行为) vs 工具型技能(PDF/XLSX,
单点能力)。本地免费样本:ZCode 已装的 browser-use/document-skills/
skill-creator/extract-json/zcode-guide。

## 9. 建议学习路径

1. 在 ZCode 里多用几个 skills(体感"知识注入");
2. 给某个客户端配一个 MCP server(推荐 playwright-mcp,体感"能力插座");
3. 读 anthropics/skills 里 1-2 个 SKILL.md 的写法(学技能怎么写);
4. 回到 tp-doctor v1.5:把自有工具注册表做出来(对照 MCP 的 tool schema 概念);
5. 届时把 run_one/query_db 包成 MCP server 给 ZCode 挂上——完成"一份工具两端用"。
