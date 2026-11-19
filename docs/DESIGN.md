# tp-agent 设计决策记录

每条 = 决策 + 理由 + 代价。改设计先改这里。

## §1 诊断-only 起步(渐进自主)

**决策**:v1 的 LLM 只做两个决策(分级/提案),一切修复由人执行。
**理由**:排障场景里错误修复的爆炸半径大(改错 collector = 污染生产库);
而诊断的价值密度已经足够高(报告省掉人工定位半小时)。自主性按风险等级
逐级释放,每一级都有评测护栏,比"一步到位全自动"可信得多。
**代价**:演示时"agent 自己修好了一个 bug"的爽感没有——那是 v1.5 的事。

## §2 窄 LLM 接口,不引 langchain 模型层

**决策**:`decide(node, payload) -> dict` 一个方法;DeepSeek 用 httpx 直调。
**理由**:图框架(langgraph)管编排,模型 I/O 自己收口——换模型=换两个
环境变量;httpx 直调让 Mock/真实实现的行为完全可对照。
**代价**:流式/多轮对话等能力没有(也不需要:单决策点、单轮)。

## §3 Mock 与 Journal 都是一等公民,不是临时脚手架

**决策**:三个实现同接口可互换——MockLLM(规则剧本)、JournalLLM(GLM-5.3
决策日志回放,2026-11-08 用户裁决"开发期零 API 成本,直接用会话内模型")、
DeepSeekLLM(待 key)。评测报告标注模型名。
**理由**:①开发期无 key 也能走真实链路(journal 的 payload 构造→校验→
veto→图流转全部真实,仅缺 HTTP 传输);②编排回归锚点(图改结构后
mock 全绿=拓扑没坏);③GLM 决策日志是金标准——key 到位后 DeepSeek 在同一
批 fixture 上与它对照,差距就是回归信号。
**代价**:journal 需人工/会话模型填写(录制-回放环,每案例两轮);
journal 决策是快照,模型升级后需评估是否重录。

## §3b 关键词 veto 的否定式陷阱

护栏 veto 是子串匹配,不识别语义——"不要绕反爬"会因包含"绕反爬"被否决。
**两层处置**:第一道宁可误伤(后果仅一次重写);第二道是 §6 的打回循环——
否决理由回流重写,误杀自愈(2026-11-08 判例 009 实证:首稿否定句被拒,
第二稿正面表述通过,实质方案未变)。写 journal/提示词仍应自觉用正面表述,
循环是保险不是借口。

## §4 快照库复现,主线库只读挂载

**决策**:采集器永远在 `scratch/` 的库拷贝上跑,子进程隔离。
**理由**:复现是排障的必经步骤,但不能让"诊断行为本身"成为新的故障源。
子进程还保证采集器的任何异常不波及 agent 运行时。幂等写入(INSERT OR
REPLACE)使快照跑出的结果与生产行为一致。
**代价**:快照拷贝约百 MB/次(ports_daily 百万行);复现结果可能与生产库
差最近一次采集。

## §5 上下文工程:按需取最小片段

**决策**:classify 只喂三样——错误行、复现输出尾 600 字、该源的速查表行
+docstring 判例(1200 字封顶);不喂全库/全剧本。
**理由**:修复阶梯的知识粒度本来就是"每源一行判例";塞全剧本既贵又稀释
注意力。SKILL.md 全文只在 needs_human 时进报告给人看。
**代价**:分级器看不到跨源全局(如"多个源同时 429 = 上游限流风暴"),
这类聚合判断留给 v1.5 的多事件视图。

**修订(2026-11-18 用户裁决)**:
1. **code_edit 阶段开放 SKILL.md 全文**(payload 新增 business_rules 字段,
   read_runbook.skill_md() 取该源技能剧本;实测每份 1.7-3KB、修复低频单调,
   成本可忽略)——改码需业务规则约束("纯标准库/单港单查/浏览器绝不进
   生产"这类约束只在剧本里);classify/propose **维持最小上下文不变**
   (docstring 已蒸馏判例,剧本大半是人的操作流程,高频节点不稀释注意力)。
   诊断侧全剧本取用仍待 HITL 门(原 skill() 判例注记继续有效)。
2. **用户消息由 json.dumps 改为 XML 分节渲染**(provider.render_sections):
   键名即标签名,长文本(源码/docstring/SKILL.md)保留原始换行,不再被
   JSON 字符串转义压扁成一行;mock/journal 不渲染 prompt,回放门槛零波及。
3. **§3b 回声防护**:SKILL.md 满是"不要 XX"式否定句,为防 why/note 照抄
   原句命中 veto,code_edit 系统提示明确"红线作背景知识、输出用正面表述转述"。

## §6 护栏是代码,不是提示词

**决策**:红线分两层——能力层(工具白名单里根本不存在 purge/git/写操作)
+ 表达层(方案文本 veto,命中进入**打回循环**:否决理由随 payload 回流
propose 重写,预算 2 次;耗尽才降级 needs_human)。
**理由**:提示词约束是概率的,物理边界是确定的。打回循环(2026-11-08 补)
让 §3b 的否定式误杀从"人工兜底"变"自愈"——第一道仍是子串匹配
(宁可误伤),误伤后模型换正面表述即可,实质方案不变。
**代价**:打回重写消耗额外 LLM 调用(journal 多稿队列记录逐稿决策)。

## §7 预算与终止

**决策**:investigate 循环 steps 封顶(默认 6,`.env` 可调);分级 unknown
不阻止结案(以 needs_human + 证据链收尾)。
**理由**:agent 的合法终止形态包括"我停下来,把证据交给人"——这比
硬凑一个诊断重要。递归上限 20(langgraph)兜底。
**eval 实案(2026-11-08)**:unknown 分支无证可取时预算循环空转 6 轮,
重复证据行把复现/分级记录挤出 propose 上下文——加 investigate_done
收敛标记:无新证可取即收敛。教训:预算上限只是保险,不是策略;
循环必须有"本轮有增量"的语义条件。

## §7b 事件分型与规则短路

**决策**:incident 携带 kind(error=运行失败 | data_quality=数据缺口);
停采模块误报由 ingest 依据 collectors.md 停采档案规则短路,verdict 直接
diagnosed,不触模型不跑复现。
**理由**:①数据质量事件与错误形态阶梯正交——"采集器此刻能跑通"≠"数据
完整",复现成功不能关闭此类事件(ports_daily 内洞判例);②停采误报
(daily.log 残留历史行)是可完全判定的事件,LLM 无增量价值,规则即判——
**能用确定性规则关闭的事件不应消耗模型决策**。

## §8 已知坑(langgraph)

- 节点名不得与 state 键同名(`reproduce`/`report` 已撞,节点冠 `step_`);
- **invoke 命中已完成的 thread_id 会直接返回旧终态、不重跑任何节点**——
  2026-11-08 实案:第二次回放复用 mock 跑过的线程,显示新模型名却返回旧
  结果,极具迷惑性;一次性运行(评测)必须每次唯一 thread_id;
- checkpoint 的 thread_id 要放 `config["configurable"]`;
- SqliteSaver 直接用构造器 `SqliteSaver(sqlite3.connect(...))`,
  `from_conn_string` 返回的是上下文管理器;
- 容器默认 root 写挂载卷 → 主机删不掉:compose 固定 `user: "1000:1000"`
  (2026-11-08 判例:root 属主的 pending 文件 rm Permission denied)。

## §9 v1.5/v2 预留

- v1.5:interrupt 人审门(checkpointer 已就位,thread_id 续跑即审批流);
  A 级修复批准后自动 apply + 复跑验证(工具层需加"受审写"工具);
- v2:判例回放即回归门——agent 提议修改 SKILL.md/docstring 前,
  全部 fixture 必须仍然全绿(自我进化带回归门禁,可审计 RSI)。

## §11 supervisor:多 agent = fan-out worker + 确定性汇聚(2026-11-08)

**决策**:批量诊断用 LangGraph Send fan-out,每事件一张完整诊断子图
(worker=async 节点+ainvoke,同步节点进线程池 → live 复现真并行);
汇聚层(跨事件关联)用**确定性代码**而非 LLM。
**理由**:①工作负载真实存在——scan 一次挖出多断源,逐例串行浪费;
②跨事件关联的"智能"在规则本身(同上游主机=ArcGIS 限流判例、多源瞬时=
网络抖动面),引用判例比生成叙述更可审计;③汇聚层出错不应烧 token。
**取舍**:worker 不带 checkpointer(并发写同一 sqlite 会锁库;批量路径的
记录职责由 incident_store 承担)——单事件路径保留 checkpointer,
因人审门续跑(v1.5)只发生在单事件路径。
**实测**:3 事件 live 批(2× ArcGIS 真复现+快照拷贝,1 规则短路)14.2s。

## §12 token 计量:账记全,重试也算钱(2026-11-08)

**决策**:usage 记在 LLM 实例上(DeepSeek 逐响应累计,含校验失败重试轮),
节点把累计快照写进 state,报告头/评测合计/批量汇总三处渲染;
mock/journal 如实记 0、只计调用数。价格换算走 env(可配可不配)。
**理由**:重试同样消耗 token,漏记会低估成本;mock 记 0 而非编造数字,
是"读数≠编数"原则。

## §13 出站白名单:探针的边界(2026-11-08)

**决策**:http_probe 目标主机必须在 ENDPOINTS ∪ TPA_PROBE_EXTRA_HOSTS;
不跟随重定向(301/302 原样上抛,既是"端点迁移"证据也堵住重定向绕白名单)。
**理由**:v1 探针由代码调用,v1.5 将由 LLM 选目标——白名单必须先行,
否则"agent 可以 GET 任意 URL"含内网面。env 扩展位服务 E 级找镜像的
正当需求。
**代理形态演进(2026-11-16 用户裁决)**:现状 proxy-relay 的 host 网络
转发(0.0.0.0:7898→本机 Clash)是开发机形态,部署换两形态——Codespace
免代理(TPA_PROXY 置空 + registry need_proxy 置 False)或容器化代理
(代理进 compose 同网络,服务名即 DNS,host 暴露消失)。`TPA_PROXY`
置空统一为"直连"语义(探针 `or None`、复现空串注入被 urllib 跳过、
check 显示直连形态)。三消费点与切换步骤详见 DEVELOPMENT §3.6;
不变式不变:探针与采集同环境。待办:need_proxy 做成 env 可覆盖
(TPA_NEED_PROXY),免代理环境一处切换免改 registry。

## §15 code agent:能力与边界(2026-11-08,用户裁决"必须全程 Docker")

**决策**:改码能力六层约束——①沙箱门(TPA_SANDBOX≠1 拒绝,宿主机
不存在改码路径);②工作区覆盖层(代码版快照库:skills+tp 装载器+config
整体拷贝,装载器按自身路径解析故工作区自洽);③受限编辑词汇(只许
"精确查找-替换",find 恰好一次,确定性应用——不给任意代码执行);
④目标白名单(仅本模块 collector.py / config.json);⑤验证走数据快照;
⑥产物是 patch,应用动作永远是人。
**理由**:与"数据用快照库"同构的哲学——能力存在的地方必须可丢弃。
受限编辑词汇是关键取舍:LLM 产任意代码需要重沙箱,产"查找-替换对"
只需要确定性 applier,审计面从一个程序缩小到 N 行 diff。
**限制**:沙箱验证=无回归验证,不是修复确认(需人审后触发原失败场景);
编辑数值的正确性由人审把关(journal note 中明示"数值待人审复核")。

## §16 自动化闭环与经验记忆(2026-11-08)

**决策**:①agent-day 作为唯一 cron 入口(扫描→批→汇总→ATTENTION 文件),
通知 = 文件系统而非聊天机器人——运维面已有 daily.log/报告目录习惯,新增
通道反而增加检查负担;②worker 异常降级为 error 结果不炸整批(隔离边界与
trade-pulse `_safe` 同构);③快照保留 10 份自动清理;④经验记忆 = classify
payload 携带同模块最近 3 次真实诊断(incident_store),不用向量库。
**理由**:①"自愈 agent 靠人手动触发"是自相矛盾——触发闭环是系统与演示的
分界线;②批次的部分结果有价值,整体失败违背批处理初衷;④关键词/模块级
检索对这个规模(每模块个位数历史)已够用,向量库是杀鸡用牛刀;
**边界**:评测回放不入 incident_store,因此 replay 时记忆为空——
金标准的可复现性优先于记忆的参与度(取舍显式化)。

## §17 完全继任落地:patient 子树吸收 + 采集容器化(2026-11-16,用户裁决)

**决策**:trade-pulse 仓库将删除,其"被诊目标"整体吸收为本仓 `patient/`
子树(采集器 skills 全树 + tp 装载器 + config.json + main.py + tools/daily.sh
+ docs 判例档案);每日采集职责由 tp-agent 接管,收进 Docker(compose
`collector` 服务,`make daily` = cron 行为);HTML 控制台(tp-console)
随迁保留。**agent 与被诊目标的边界不因同居而消失**:patient 仍以 ro 挂载
进 agent 容器(容器路径沿用 `/srv/trade-pulse`,故容器内代码零改动),
安全模型四层不变;采集容器只在 `data/` 与 `reality_console/` 两处叠挂 rw。
**理由**:①"继任"的终态是自含——依赖兄弟仓库的独立是假独立(2026-11-16
/tmp 隔离副本判例:独立必须是跑出来的);②采集与诊断同仓部署,一条
docker compose 栈自洽,"部署 = 克隆 + 数据迁移 + crontab 四行";③路径
机关:compose 挂载源 `../trade-pulse` → `./patient`,容器内路径不变,
消费方代码零迁移;宿主机回退序 `TPA_TP_ROOT env → 仓内 patient →
报错`(2026-11-16 当日即删过渡分支:patient 进 git 后 clone 即有,
旧仓回退再无服务对象——依赖不留化石)。
**代价与边界**:①daily.sh 代理段改读 `TPA_DAILY_PROXY`(默认仍
127.0.0.1:7897,宿主机手动跑行为不变;容器注入 host.docker.internal:7898
走 proxy-relay)——这是采集链唯一的行为变更点;②patient/data(库 112MB+
备份 379MB)不进 git,独立部署靠切换清单里的 rsync 步骤;③patient/docs
与根 README/AGENTS 不拷(双 AGENTS.md 会混淆会话入口;历史在 trade-pulse
的 GitHub origin 可考)。
**运行模式(2026-11-16 当日二次裁决):开发阶段手动档**——用户每日
开关机,cron 不可靠,四行 crontab 全部注释挂起(备份
~/crontab.backup-20261116-manual;`crontab -e` 取消注释即恢复定时)。
手动流程 = `make daily`(采集档)→ `make agent-day`(诊断档)。
**⚠ 由此原"最后一次 rsync data"步骤作废**:数据权已交 patient(手动
make daily 持续产出),反向 rsync 会用 trade-pulse 侧的冻结旧数据覆盖
patient 新数据——仅当 patient 数据损坏需回滚时才考虑。

**删仓与恢复定时清单**:
0. fresh clone 注意:三个运行时目录(scratch/、patient/data/、
   patient/reality_console/)由 .gitkeep 带入(gitignore 用 `dir/*` +
   `!dir/.gitkeep` 例外)——**必须让目录以 clone 用户属主存在**,否则
   Docker bind mount 会以 root 建目录,容器 user 1000 写不进去
   (2026-11-16 独立部署演练实打出来的判例);密钥另需 `cp` patient/.env
   (FAS key 位),数据从旧机 rsync patient/data/;
1. **删除 trade-pulse 本地仓库:现在即可**(crontab 已是唯一活引用且已
   挂起;确认其 git 已推 origin 历史归档;删除模拟实验 2026-11-16 通过
   ——隐藏旧仓后 check 5/5 + unit 59 + 回放 10/10 + scan/watchdog 全绿);
2. 恢复定时(开发阶段结束):`crontab -e` 取消注释四行(collector
   采集档 10:30 + catchup @reboot + agent-day 诊断档 11:30 + @reboot);
3. 恢复后次日验证:patient/data/logs/daily.log 有新「本地日常采集开始」行;
   scratch/logs/agent-cron.log 有「日常档开始」行(部署≠跑了判例)。
