# tp-doctor 进度档案(每会话结束前更新)

## 2026-11-08(夜 V) · 全量整理:审计出两个真实缺陷 + 330MB 清理

**审计发现并修复**
- **报告噪音缺陷**:report 节点写文件无 fixture 过滤(事件入库有)——评测一天
  刷 200+ 报告;修复=同款防污染守卫(replay 源不落盘),清 260 个噪音,
  留 12(incidents.db 引用的 10 个审计链 + ATTENTION/daily);
- **检查点虚耗**:评测一次性回放竟写 langgraph checkpoint;修复=run_fixture
  checkpointer=False(单事件路径保留,人审门要用);
- 删死代码 read_runbook.skill(HITL 挂起无调用方;DESIGN §5 留档注释)。

**清理成果**:scratch 330MB→112KB(快照/工作区/adapter/检查点全再生件);
docker prune 无悬空层。回归:43 单测 + 10/10×2 + **回放零残留验证**。

**判例**:防污染守卫要做两处(入库+落盘)——只堵一处,另一处照样刷噪音。

## 2026-11-08(夜 IV) · tradenow 裁决 + 两大件挂起

- **tradenow 停滞=误报**(用户裁决"比较延迟",2026-11-08):wto_monthly 容忍
  窗 45→90 天;哨兵复巡全绿;今日误报条目留在 incidents.db 作历史
  (诚实记录,不删);
- **挂起(用户裁决)**:v1.5 人审门基建、LLM 工具自主选择——待令再启。

## 2026-11-08(夜 III) · 哨兵+对照 harness+拒绝改码第 4 例

**已落地**
- **新鲜度哨兵**(src/tools/freshness.py):表级节奏(CADENCE 10 表,阈值宁宽
  勿严)+ 链标记(mtime+「本地日常采集开始」);doctor-day 集成 + `make
  watchdog` 单巡;**首巡即真发现:tradenow wto_monthly 停在 2026-09
  (68 天>45 容忍)——已走通 哨兵→图→needs_human→ATTENTION 全程**(待人工
  核实:源滞后 vs 真停滞);
- **当日去重**(seen_recent 24h):同模块同错误一天只诊断一次——修复
  daily.log 旧错误行不轮转导致的重复诊断/复发统计污染;跨日持续由
  recurrence 第 3 天接住;
- **对照 harness**:`replay -p deepseek`(无 key 明确拒绝)+ `src/evals/
  compare.py`(金标准 vs DeepSeek 逐例并排:一致率/通过率/重写次数/token
  实账,报告落盘)+ `make compare`——key 到位后一条命令出对赛表;
- **code journal 第 4 例**(portwatch-inner-hole 拒绝改码):数据手术≠
  代码手术——拒绝三形态齐(环境类/数据类/正常修复类);
- 单测 36→43(哨兵×6 + seen_recent×1);三模式 10/10。

**注意**:今日 recurrence 计数被开发期多跑污染(同日 3-4 次),去重上线后
明起自然收敛;tradenow 停滞待人工核实。

**待办(需用户输入/下会话)**
- [ ] **人工核实 tradenow**:wto_monthly 是否真停滞(查 10 月 daily.log 有无
      tradenow 成功行/失败行;若源滞后则放宽 CADENCE 至 60 天)
- [ ] v1.5 人审门(门的基建不依赖裁决,可先建;apply 边界等裁决)
- [ ] LLM 工具自主选择(6~10h 专场)
- [ ] 浏览器工具 D 级(排工具自主选择之后)
- [ ] DeepSeek key → `make compare` 出对赛报告

## 2026-11-08(夜 II) · 快赢三连:C_parser 判例/复发升级/关联规则③

**已落地**
- 判例 010 ukrbonds-kerning(C_parser 解析级,kerning 散空格判例)——
  **分级学全覆盖**(T/A/B/C/E/unknown/规则短路/打回循环/数据质量 全有 fixture);
  journal 金标准 ×2 决策(取证含 query_db 对真实库实查);
- **复发升级落地**:incident_store.recurrence(7 日 ≥3 次)→ doctor-day
  把惯犯写进 ATTENTION("勿再按瞬时自愈关闭")——T 判例从文案变代码;
- **关联规则③**:≥2 例同假设 needs_human → 共同根因面提示
  (B_config → "环境共同根因,先核代理/网络");
- 单测 33→36(规则③×2 + 复发×1);三模式 10/10。

**待办(需用户输入/下会话)**
- [ ] v1.5 人审门:interrupt 审批流(门的基建不依赖裁决,可先建;
      "批准后做什么"等用户裁决:自动应用 vs 永远人工)
- [ ] LLM 工具自主选择(第 6 项,6~10h,独立设计专场)
- [ ] 浏览器工具 D 级(playwright 入 doctor 镜像+导航域名白名单+反爬行为闸)
- [ ] DeepSeek key 到位后:金标准对照评测(10 例 + code journal 3 例)

## 2026-11-08(研究支线) · MCP/Skills 学习手册(docs/MCP-SKILLS-GUIDE.md)

**背景**:用户系统学习 MCP/skill 概念与生态(问答十余轮),要求成果随项目版本化。

**已落地(纯文档,零运行时改动)**
- 手册九章:三层概念(说法/事实判据+快递员)/获取地图(MCP 目录+Skills
  来源+商店式映射)/安装三轨道/爬虫选型/tp-doctor 采用原则/安全/网络/
  **热门榜单 TOP50×2 逐行注释版**/学习路径;
- 关键沉淀:§1d 协议角色与报文时序(发起方/接收方、模型不直接说协议、
  自述对称 tools/list↔frontmatter)、§1b 远程发现(URL=厂商文档,
  Inspector 验菜单)、§2b skills 无 server/key/价格;
- 生态数据入档:Registry 47,879 / SDK 月下载 9700 万 / 49% 公司采用 /
  82% 路径漏洞警示;头部装机四件=Filesystem/GitHub/Playwright/Context7。

**结论(对 tp-doctor 的影响)**:概念问答验证了现有设计的正确性——技能层
(read_runbook)与工具层(进程内)已按正确分层存在;MCP 化维持"三触发条件"
原则(§5);浏览器工具是唯一值得排期的平台型能力(D 级工作负载)。

## 2026-11-08(午夜) · 无人工干预五连:自动化闭环/健壮性/记忆/测试/code journal ×2

**已落地**
- **doctor-day + cron**:唯一日常入口(扫描→批→daily 汇总→ATTENTION 文件),
  crontab 11:30 已装(trade-pulse 10:30 后);实测全链路 ✓;
- **worker 故障隔离**(单事件崩溃→error 结果不炸整批)+ **快照保留 10 份**;
- **经验记忆**:classify payload 携带同模块最近 3 次真实诊断(评测不入库,
  replay 时记忆为空——可复现性优先);
- **单测层 33 例 + Makefile + GH Actions**(unit 纯逻辑 CI 可跑;eval 需
  trade-pulse 数据留本地);tests/ 已挂载容器并入镜像;
- **code journal ×2**:FAS=看码后刷新 UA 指纹(头三件套已在位,不做无效加头)、
  BDRY=refuse 拒绝改码(环境类;refuse 成为编辑规格的合法形态);
- 回归:unit 33 通过 0.4s + 三模式 replay 9/9。

**判例(本项目自己的)**
- pytest 在容器里收集 0 例:tests/ 未挂载未 COPY——两处都要;
- `*[gen] or [x]` 语法非法,starred 表达式不能参与 or——先算列表再展开。

**明天待验(部署≠跑了判例)**:11:30 后查 scratch/logs/doctor-cron.log
有无「日常档开始」行 + daily-YYYYMMDD.md 生成。

**待办(需用户输入/下会话)**
- [ ] v1.5 人审门:interrupt 审批流——**等用户裁决 apply 边界**
      (批准后自动应用主线分支 vs 永远人工执行)
- [ ] LLM 工具自主选择(第 6 项,工作量大,独立设计专场)
- [ ] DeepSeek key 到位后:金标准对照评测(9 例 + code journal 3 例)

## 2026-11-08(深夜 II) · 生成-校验-打回循环(用户问询:节点输出检查/打回)

**审计结论**:检查-路由已有(ingest/investigate 两处条件边),但"打回上游
重做"缺失——veto 命中是一票降级 needs_human,不重试。

**已落地**
- propose→veto→打回循环:否决理由经 veto_feedback 随 payload 回流重写,
  预算 2 次(MAX_PROPOSE_RETRIES),耗尽才降级;route_after_propose 路由;
- JournalLLM 列表型条目=多稿决策队列(打回场景逐稿弹出,文件保持完整队列);
- DeepSeek 提示词加"收到 veto_feedback 换正面表述重写"指令;
- 判例 009 veto-retry-negation:首稿否定式踩双红线(绕反爬+伪造签名)→
  打回 → 第二稿含法兰克福判例正面表述通过;mock 的 E 级方案同步补判例措辞;
- 回归:三模式 9/9;journal 17 次调用 vs mock 16(多出即重写稿)。

**叙事价值**:§3b 否定式误杀从"人工兜底"变"自愈循环"——这是
Evaluator-Optimizer 模式(生成-校验-打回)在护栏场景的最小实现。

## 2026-11-08(深夜) · Langfuse 可观测性(用户需求:看 agent 工作进度)

**已落地**
- 自托管 Langfuse v2(compose profile=tracing):web+postgres+clickhouse
  (25.3-alpine)+redis;不启用零开销;`docker compose --profile tracing up -d`;
- 埋点层 src/tracing.py:三层降级(无 key no-op/服务不可达静默/单点吞掉),
  节点=span、LLM 决策=generation(token 差值)、批=session 归组
  (supervisor worker 共享 batch:* session);
- 覆盖面:诊断图(经 build_graph tracer 参数+节点观察器包装)、评测回放、
  supervisor 批、code agent(TracedLLM 代理);`.env` 预留 LANGFUSE_*;
- 回归:mock/auto 8/8(no-op 模式),镜像带 langfuse 2.x SDK。

**启动攻坚判例(值得留档)**
- docker hub 直连被墙:daocloud 有 langfuse(2 与 latest)但 minio 403 →
  **锁 v2 免对象存储**(v3+/v4 需 S3);
- v2.9x 反移植了 v3 的 CLICKHOUSE_MIGRATION_URL:不设 = "no scheme" 报错;
  且必须原生协议 DSN `clickhouse://default:pwd@host:9000`(http:// 会报
  unknown driver,坑两跳);
- CLICKHOUSE_PASSWORD 是给 default 用户设密,不存在 clickhouse 用户;
- v2 镜像无独立 worker(/app/web/server.js 单进程),compose 勿配 worker;
- 容器内 wget localhost 走 IPv6 而 CH 只听 IPv4 → 假"拒连",测试用容器名;
- compose 锚点 environment 在 web/worker 间共享可用(&langfuse-env)。

**待用户一步**:浏览器 localhost:3000 注册 → org/project → 拷 key 填 .env
(之后任意运行即上图)。

## 2026-11-08(夜) · code agent(用户裁决:必须全程 Docker,开发期 GLM 模拟)

**已落地**
- `src/codeagent/`:runner/workspace/provider 三件;
- 六层安全:沙箱门(TPD_SANDBOX)→ 工作区覆盖层 → 受限编辑词汇
  (查找-替换对,find 恰好一次)→ 目标白名单 → 快照库验证 → patch 待人审;
- `.env` 预留 TPD_CODE_AGENT/TPD_CODE_API_KEY/TPD_CODE_BASE_URL/TPD_CODE_MODEL;
- GLM 编辑规格金标准 ×1(journals/code/portwatch-deep-paging:海峡回填块
  3→2,对着真实源码写,数值注明待人审复核);
- 实测闭环:apply 全链路(诊断→改码→diff veto→live 验证 12.1s→patch 落盘),
  主线零接触;沙箱门验证(清 TPD_SANDBOX 即拒绝);三模式回归 8/8。
- run_one.run_collector 参数化 tp_root(工作区验证复用同一 adapter)。

**限制(诚实声明,README/DESIGN 已记)**
- 沙箱验证=无回归,≠修复确认(需触发原失败场景,如 backfill 腿);
- cmd_apply 诊断段用 auto provider(独立跑 build_graph 未过 journal 映射,
  proposal 文案与金标准略异——不影响方向,待 v1.5 统一)。

**待办(下次会话按序)**
- [ ] code journal 扩:fas-akamai(加浏览器头三件套的编辑规格)、
      bdry-403(config.json 环境段?属环境类不动码,适合做"拒绝改码"用例)
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照(8 例+code journal)
- [ ] v1.5:interrupt 人审门接 apply(patch 批准后由人类执行 → 批准后自动
      应用到主线分支?需用户裁决应用边界)
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)

## 2026-11-08(晚) · 审计补齐:token 计量/多agent并行/结果交互/egress

**背景**:用户对照 agent 工程清单审计(模型配置/护栏/token/并行/交互),
确认缺口后按优先级补齐。

**已落地**
- **token 计量三层**:LLM 实例累计(DeepSeek 逐响应 usage,重试轮也记账;
  mock/journal 记 0 只计调用)→ state 快照 → 报告头/评测合计/批量汇总;
  TPD_PRICE_*_MTOK 可选货币换算;
- **supervisor 多 agent 图**(src/graph/supervisor.py):Send fan-out 并行
  worker(async+ainvoke 真并行)+ 确定性汇聚(同上游风暴/多源瞬时关联,
  判例驱动);live 实测 3 事件 14.2s(含 2× ArcGIS 真复现+快照拷贝);
- **事件存储**(incident_store):诊断历史落 scratch/incidents.db 可查询
  (`cli incidents`);防污染守卫两轮加固(fixture 前缀 → replay_stdout 特征);
- **egress 白名单**:探针仅 ENDPOINTS∪TPD_PROBE_EXTRA_HOSTS,不跳重定向
  (301 上抛=端点迁移证据);
- mock 补 429 规则(持续限流→A_endpoint,引 ESR 退避判例);
- 回归:三模式 8/8、离线批不落库、运维史干净(3 例 live)。

**新判例(本项目自己的)**
- langgraph 节点名≠state 键:supervisor 的 aggregate 又撞一次(§8 判例应验)
- async 节点必须 ainvoke——sync invoke 报 "No synchronous function provided"
- 事件防污染看 source 前缀不够(batch-replay 绕过),按"带 replay 数据
  即离线"判定才封死
- supervisor worker 并发写同一 checkpoint sqlite 会锁库 → worker 关
  checkpointer,记录职责归 incident_store(DESIGN §11 取舍)

**待办(下次会话按序)**
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照评测(8 例全套+token 实账)
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)
- [ ] (小)mock 的 reproduce_ok 分支文案对非 USDA/FGIS 源不贴切(低优先)
- [ ] (小)aggregate 的第三条关联规则(批量 needs_human 共同环境根因)留了头未写

## 2026-11-08(下午) · 判例扩充 ×5 + live 链路验证

**已落地**
- 新判例 fixture ×5(共 8):fas-akamai-403(头三件套=合法 B 类)、
  portwatch-inner-hole(kind=data_quality,阶梯正交→unknown 转人工)、
  comexstat-retired-noise(停采误报,ingest 规则短路 diagnosed)、
  bdry-429-retry(T)、bdry-403-proxy-missing(B_config 代理腿);
- 事件分型(kind: error|data_quality)贯穿 incident/classify/mock/CLI;
- 停采档案解析(read_runbook.retired_modules)——ingest 识别历史误报直接结案;
- 断言升级:proposal_must_contain(质量断言,原只有 must_not 护栏断言);
- **eval 发现并修复设计缺陷**:unknown 分支预算循环空转 6 轮刷重复证据、
  挤掉有效上下文 → investigate_done 收敛标记(DESIGN §7 判例);
- mock 规则细化:market-403→B_config、exportsales-403→A_endpoint
  (判例特异度先于通用 4xx 形态)、B 级提案分支、unknown 提案补回补先例;
- **live 链路验证**:incident -m ukrbonds 真采集器快照复现 57.6s 成功,
  生产库零接触,三模式 8/8 全绿。

**待办(下次会话按序)**
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照评测(8 例全套)
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)
- [ ] (小)mock 的 reproduce_ok 分支文案是 USDA/FGS 通用判例,对其他源
      不贴切(ukrbonds live 验证时可见)——journal 模式无此问题,低优先

**判例(本项目自己的)**
- langgraph 节点名不得与 state 键同名(reproduce/report 撞过,已冠 step_)
- invoke 命中已完成 thread_id → 直接返回旧终态不重跑(极具迷惑性,已修)
- compose env_file 必须存在:仓库根放了占位 .env(gitignore)
- 容器 root 写挂载卷 → 主机 rm 不掉;compose 已固定 user: 1000:1000
- 手工编辑 journal JSON 丢 classify 收尾括号(JSONDecodeError 于 classify)——
  journal 是契约文件,改后必须过一遍 replay 再提交

## 2026-11-08(上午) · journal 模式会话("零 API 成本真模型")

**已落地**
- JournalLLM 决策日志回放:录制-回放环(`replay -p journal` 落 pending →
  GLM-5.3 填 `src/evals/journals/*.json` → 走真实校验链入图);
- GLM-5.3 真实决策 ×6(三案例 classify+propose,基于真实 payload:
  速查行+判例 docstring),journal/auto/mock 三模式回放全绿;
- 修复:invoke 复用已完成 thread_id 返回旧终态(评测改唯一 id,
  DESIGN §8 判例);compose `user: 1000:1000` 治 root 属主产物;
- validate_decision 抽公共件(三 provider 共用),枚举单一事实源
  (llm/graph_state_enums.py)。

**关键认知(面试素材)**
- veto 关键词不识别否定式——方案文本必须正面表述(§3b);
- journal 决策要"看着 payload 写",这是它与 mock 规则的本质区别。

**待办(下次会话按序)**
- [ ] 新判例 fixture:FAS Akamai 403(完整浏览器头三件套=合法 B 类)、
      ports_daily 增量盲区、comexstat 停采误报(scan 实测发现的 ingest
      拒绝路径)、BDRY 429(代理腿)——每个都走一遍 journal 录制环
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照评测
- [ ] live 复现实测(容器直连 USDA/FGIS;newswatch/market 走 host 网关代理)
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)

**判例(本项目自己的)**
- langgraph 节点名不得与 state 键同名(reproduce/report 撞过,已冠 step_)
- invoke 命中已完成 thread_id → 直接返回旧终态不重跑(极具迷惑性,已修)
- compose env_file 必须存在:仓库根放了占位 .env(gitignore)
- 容器 root 写挂载卷 → 主机 rm 不掉;compose 已固定 user: 1000:1000

## 2026-11-07 · v1 骨架会话(项目创建)

**已落地**
- Docker 沙箱(python:3.12-slim 本机镜像,零下载):trade-pulse/src 双只读挂载
- 模型层:MockLLM(规则剧本)+ DeepSeekLLM(httpx 直调,JSON 校验×3 重试),key 预留 .env
- 工具层 5 件:read_log / run_one(快照库复现)/ query_db(只读 SQL)/
  read_runbook(速查表行+判例 docstring)/ http_probe(GET-only)
- LangGraph 图六节点两条件边 + SQLite checkpointer;红线 veto 12 条
- 判例回放 3/3 全绿(fgis 云机房抖动 T / portwatch 深分页 400 A / 乌债 403 墙 E)
- scan 实测:从真实 daily.log 挖出 3 个历史断源(portwatch/tradenow 429、comexstat 429)

**待办(已并入 2026-11-08 会话清单)**
- [x] DeepSeek key 到位前:journal 模式替代(2026-11-08 用户裁决落地)

**判例(已并入上方判例清单)**
