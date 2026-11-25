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

**扩展(2026-11-24,用户裁决)**:已知瞬时形态(签名表:PortWatch 499
Token Required / ArcGIS 429 request-units 配额 / DNS name resolution)且
该模块全部在册表在容忍窗内 → ingest 同位规则短路为 T_transient/diagnosed
(零模型零复现);结案仍入 incident_store,复发升级(7 日 ≥3)与哨兵超窗
两条既有安全网兜底。**理由**:这类形态次日自愈是采集层设计保证的(尾形
缺口+重叠窗),且实测本侧无动作可取(11-24 配额为他人占满,直连/代理双
出口同拒);放任走模型只会产出 unknown/needs_human 误报进 ATTENTION——
与哨兵"误报狼来了不可忍"同款原则。**边界**:新鲜度不可知 / 模块无在册表
(空真)/ data_quality / replay 事件一律放行完整诊断(失败方向倒向多诊断);
签名取自日志行,错误形态次日改变即自然回完整链(错关窗口 ≤1 天)。
**代价**:签名表需随新判例维护(与速查表同责);ESR/Yahoo 的
"HTTP Error 429" 文案刻意不匹配——自查可解的配额该报就报。

**剧集去重(同日二裁,用户"取一个报错即可")**:同一(模块,同错误)的
瞬时形态在容忍窗内只报一次——扫描层(`cli._filter_scan_incidents` 第三道
过滤)对「签名命中+表在窗内+窗内上一条结论为规则瞬时结案」的重复事件
整例跳过(不进图、不再产报告/记录);窗长=该模块最大表容忍天数×24
(portwatch 336h / tradenow 2160h,`incident_store.latest_for` 查上一条结论)。
这类形态的升级边界由此完全落在容忍窗上(表超窗→哨兵 data_quality→完整
诊断→ATTENTION),复发计数不再介入(结案文案同步改为"哨兵另行报警");
错误文本改变即新剧集,自然回完整链;手工 incident 不经此滤(显式触发=
显式诊断)。**理由**:修复档节奏不固定(隔数天到一周乃至更长,2026-11-24
用户澄清"2-3 天只是举例")、部分源容忍窗以旬/月计,同一错误连日报到只会
把"设计内的等待"刷成噪音——边界就是容忍窗本身;去重窗与升级判据均
锚定容忍窗而非运行节奏,故与诊断频率解耦。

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

**修订(2026-11-24 晚,用户裁决"修复层也通过 Actions 做")**:修复层以
**提案型**上 CI——`.github/workflows/repair.yml`(手动触发,定时待测)以
fixture 场景驱动 诊断→方案→code agent 沙箱改码→快照库验证→patch,patch
经 Artifact(留 90 天)交付,人审后由人应用(应用前判例回放三模式全绿)。
当日晨间"v1.5/v2 不再规划"的口径据此收窄:**v1.5 的 interrupt 交互人审门
与 v2 RSI 仍不规划**,修复执行本身经提案型恢复——红线"应用主线是人"
(AGENTS)全程不变,runner 不改代码、不推分支、不写 Release。密钥:
repo secrets `TPA_CODE_API_KEY`(code agent 真模型)+`DEEPSEEK_API_KEY`
(诊断决策;有 journal 的 fixture 走金标准零 token)。
**事件选择器(同日晚,用户裁决"要加上")**:`cli apply --latest`(repair.yml
的 fixture=latest 默认)从恢复的 incidents.db 挑最近一条 needs_human 真事件
重构 incident 入图(source=apply-latest,活事件形态:瞬时形态可被规则短路、
复现为真实单跑)——修复档由此消化当日 ATTENTION 而非只重演判例题库;
`incident_store.latest_needs_human` 为其查询层,单测 tests/test_apply_latest.py。
**四闸全自动(同日深夜,用户裁决)**:修复档升级为自动应用——闸①verify
沙箱跑通;闸②重叠窗对拍(codeagent/canary.py:验证快照库=生产库副本+
补丁采集器回写,同键值与生产库全量比对,可比行<3=证据不足、不一致率
>20%=不过——刻意改值的正确修复同样被拦,失败方向倒向人审;用户原议
"Google 检索抽查对值"因数值不可搜+反爬红线改由此闸承接);闸③补丁后
make test 三模式全绿(workflow 内 git apply 到代码树实跑);闸④每日限
1 个 [auto-repair] 提交。全过自动 commit 推送(GITHUB_TOKEN 推送不触发
workflow,无递归),任一不过降级提案 Artifact;人保留终审与回滚。
**注:code_edit 在 CI 300s 仍 ReadTimeout(z.ai/bigmodel 双端点同现,
模型 5.3/flash、重试 3次/1次两变量已排除)——自动应用链路尚未端到端
跑通,排查续 2026-11-25;本机复现判例:取消前台 Bash 杀不死 compose
容器,漏网容器持续计费,须 docker stop 收尾**。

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

**定时权移交 GitHub Actions(2026-11-23 用户裁决)**:开发阶段手动档结束,
但定时不走本地 crontab(四行继续挂起,作回退),改由 Actions 每日档接管。
**定时触发暂缓**(同日晚二次裁决:用户仍在测试,过几天再配 secret 与定时——
`daily.yml` 的 `schedule` 段注释着、仅手动触发;移交本身不变,恢复 =
取消注释并推送 main)。
**理由**:①"用户每日开关机、cron 不可靠"这个问题在云端 runner 上不存在;
②用户计划开源,开源后的终态本就是"Actions 定时 + Pages 发布",先行试点让
开源当天只剩切换。**方案取舍**:定时、即抛、对外发布三件事只有 Actions
能全占;Codespace 是交互机(无调度器、闲置 30 分钟休眠),定位为随身开发
环境——同一套 compose 栈原样跑在两处。**形态**:`.github/workflows/daily.yml`
单 job 顺序跑采集档→诊断档(诊断档读当日 daily.log 与生产库,拆成两个
workflow 反而要再恢复一遍状态);状态外置到滚动 Release「snapshots」
(`scripts/snapshot.sh`:库快照保留 30 天、诊断史、控制台归档)——runner 用完
即焚,这是持久层唯一的免费去处(不 commit 进 git:27MB×365 的压缩二进制
blob 永不收缩)。**云端与开发机的三点差异**:①runner 用户 uid 1001 ≠
容器用户 1000:1000 → workflow 先 chown(与上文清单第 0 条"目录须以 clone
用户属主存在"是同一判例的云端形态),且须覆盖 restore 出来的 incidents.db
(诊断档要读写它);`patient/data/logs` 除外,`make daily` 的 tee 在宿主侧
写日志。②免代理形态:CI 的 `.env` 置 `TPA_PROXY=` 空(空值代理变量 urllib
视同未设,复现与探针均直连,见 DEVELOPMENT §3.6),proxy-relay 照常起但上游
无 Clash,两段代理补跑预期连接被拒即跳过。③容器内时钟 UTC:cron 定在 UTC
02:33(北京 10:33),两地同一天,仅日志时间戳差 8 小时。**Codespace**:
`.devcontainer/` 加 docker-in-docker 特性,compose 栈不变;默认用户 uid
1000 天生匹配,无需 chown;Codespaces secrets 由 bootstrap.sh 落成文件
(采集器读 patient/.env 不读环境变量——2026-11-21 判例就此收口)。
**私有试点期边界**(用户裁决"先跑通再开源"):免费档 Pages 只给公开仓 →
控制台经 Artifact 下载(Pages 部署留到开源当天);镜像不推 GHCR(私有镜像
与 Actions 产物共用 500MB 存储额度)→ 构建缓存走 Actions cache(每仓
10GB);诊断档无 DeepSeek key 即 mock 模式,与开发机一致。额度:私有仓
2,000 分钟/月,两档每日约 20–30 分钟(诊断档时长待首轮实测)。**数据血缘**:
本机与 CI 各跑 `make daily` 是两条独立血缘;以本机为准时 `make publish-db`
覆盖当日快照把 CI 拉回。**开源当天切换项**:Pages 部署步骤 / 镜像改推
GHCR(公开仓免费)/ 定时任务加 keepalive(60 天无仓库活动自动停用的规则
仅针对公开仓)。**首轮待验**:各采集腿从美国机房的可达性(新浪 freight、
Google News 对数据中心 IP 是否 429)——单腿失败由 `_safe` 隔离,不炸整体。

## §18 进口平价判定腿:价格数据的第二种合法形态(2026-11-20,用户裁决)

**决策**:为 §六 六个 PSD 商品接入「进口平价判定腿」——价差=国内现货
−配额外到岸成本(国际价+运费)×(1+关税)×(1+VAT)×汇率+加工常数,
**价差转正=配额外进口窗口打开(真实买盘启动条件)**。三条数据腿:src-spot
(生意社现期表,国内侧日度,直连 HW_CHECK 明文握手)+ market.quotes 扩容
(CBOT/ICE/汇率,Yahoo 日度)+ src-pink(世界银行 Pink Sheet 月度:棕榈油/
稻米国际侧与全品种交叉校验)。

**与 2026-11-06 裁决的关系(关键边界)**:「价格类信息不适于预测,
判断基准=§六 PSD」曾整节撤销「市场坐标」并清库旧 CORN/WHEAT/SOYBEAN
序列。本腿不推翻该裁决,而是沿用 **FRO(2026-11-10)确立的判定腿框架**:
价格作为**贸易流触发条件的读数**入库展示,不做方向预测、不进断源诊断
以外的判断链——新序列名(*_CBOT/SUGAR_ICE/SPOT_*/USDCNY/*_WB)与旧清库
序列名显式区分,防考古混读。

**裁决链**:用户从食糖 circular 出发推导出该框架(世界库存降+国内库存
增≠利好,要等国内价跌到关税内到岸平价),并令先做全商品可行性调研再
实施。调研结论定形覆盖面:白糖/玉米/大豆双侧齐备;棕榈油国际侧降级
月度(BMD 期货无免费可编程源,Yahoo 仅有指数点位);小麦/稻米国内价源
未接入(**声明盲区**,候选 pfsc.agri.cn 攻坚属后续单独裁决;郑商所官网
412 反爬墙+麦稻期货零成交,期货路线弃用)。

**合规判例**:100ppi/sunsirs 双脸华为云 WAF 的 HW_CHECK 挑战值以明文
内嵌于响应,设 cookie 重取即得真页——判 **B 类修复**(与 ESR 过 Akamai
浏览器头同类:标准 HTTP 机制,站点对每个访客都发同一握手;非签名伪造/
验证码/登录墙)。若站点升级计算型挑战/验证码,即刻止步声明盲区(乌债
判例边界)。Pink Sheet=CC-BY 开放许可,xlsx 直链 URL 月月变须页面现挖。

**架构落点**:原始序列落 grain_daily EAV(FRO 同表先例),平价计算在
生成期(report._parity_snapshot,分位先例),常数在 config parity 键
(关税/VAT=公开税则;运费/加工=常数近似,面板行注披露"精确套利以货代
报价为准");registry 两腿 tables={} 置空(grain_daily 表级哨兵已归
market,避免 CADENCE 表→模块一对一冲突),系列级停滞由 §八 src_rows
兜底——与 circular_issue 的"先建数后登记"判例同族。

**二轮裁决(同日"判定优先"重构)**:用户指出首版 8 列矩阵冗余过多,
且本意是出口方向——世界库存报警时立即回答"**国际是否会买中国的货
(利好?)**"。重构为:**出口平价=国际基准 FOB−中国 FOB** 的 FOB 对
FOB 比较(中国 FOB=现货−集港常数;CBOT 系加美湾基差、糖加白糖升水,
泰米/马棕即 FOB)。方法论判例:**目的国关税对所有来源一视同仁时,在
"买谁的"比较中自动抵消**——破抵消的只有特惠安排(欧盟 EBA 类)/
目的国配额(美国食糖 TRQ 类)/品质升贴水,在判定文案中定性标注。
进口方向(中国买世界)压缩为"进口窗口"一格;面板=每商品一行
(国际价/出口平价/进口窗口/一句话判定)+ 出口价差时序图(4 商品,
图 156→152)。结构性事实入文案:糖/玉米/大豆/棕榈油=净进口(报警
传导=进口替代通道),稻米=唯一真出口品种但国内价盲区,小麦双盲区。

**三轮裁决(同日撤下面板)**:用户据库内数据得出"中期看不到中国农业
大规模出海"(中国 FOB 制度性高于国际+库存在墙内不可贸易——中国对
世界粮价永远是**需求侧变量而非供给侧变量**),裁决删除§六 出口平价
面板;渲染块与 report._parity_snapshot 零消费删除,图回落 145 张。
**采集腿(src-spot/src-pink/market 5 符号)与 grain_daily 序列保留,
去留待用户单独裁决**;§六 尾新增「中国出口流量」块(PSD 年度品种级
出口表+TradeNow 中国干散月度物量,稻米 115→206→220 万吨为唯一真出口
通道的量的证据)。

**四轮裁决(同日整体退役,"不留僵尸采集")**:用户确认不留无消费方
的采集。执行:src-spot/src-pink 技能文件夹停采删除、market quotes 回
FRO 独腿、tp/_SOURCES 与 main.py 卸线、registry 撤 2 spec、§八 撤 3
行、grain_daily 15 条价格序列 13,833 行清库。**复活保险**:清库前
快照 db-purge-20261120-115019.gz(BDRY 判例同款)+ 采集器代码与 config
三键/quotes 片段归档 retire-pricelegs-20261120-115019.tar.gz(该批代码
当日未及入 git,归档即其唯一存本,内含复活公式 README)。"中国出口
流量"块(PSD+TradeNow)不在退役范围——数据另有消费方。

**五轮裁决(同日):「中国出口流量」块一并撤下**(§六 回到库存时钟→
修订考古→官方报告,图 144)——纯展示层删除,PSD/TradeNow 各有其他
消费方(§六 主矩阵/§三 物量序列)故无采集退役;稻米出口结论与月度源
调研已记档 PROGRESS 当日条,复原=渲染块从记档重写。


## §19 运价数据源正名:新浪航贸指数接任,FRO 股价代理与失真判定层退役(2026-11-22,用户裁决)

**决策链**:用户先质疑 FRO("不希望使用股价")→ 全源调研(Baltic/Platts/Clarksons 付费;
investing/Barchart 反爬或免费层不足;DHT 船东披露停周报;FRED 无此序列)→ 用户线索命中
新浪手机版宏观库 Excel 导出端点(真实拼写 `vMacExcle.php`,新浪少拼一个 e;`cate=industry`
正确拼写)→ 实测免 key 直连零防盗链,五指数 2006 起日度全量。

**边界(用户问答确认)**:BDTI/BCTI 为点数指数非 TCE 钱数(分位判定等价);CTFI 弃
(官方历史要订购,分位基线缺)——新浪端点 20 年历史恰好补齐唯一硬伤。AKShare 的
`macro_china_bdti_index` 走东财 datacenter(**禁源**,勿参考);新浪同门 jsonp 接口
getMacDATA 有 Referer 防盗链(勿用)。

**§一 形态转向(同日裁决)**:AIS 失真自动判定层撤销(通行分位×运价分位挂旗的规则层,
假阳性/假阴性/分位饱和三噪声源记档于会话)——真伪鉴别交读者:通行塌而运价平≈遥测
失真,通行塌而运价极端高≈真实断流(§一 节首一句文案)。运价从判定零件变为直接展示:
「航贸运价参考」子区=五指数 ×(全史+近6月)10 图;油轮双指数与海峡 AIS 并读,干散
三兄弟(BCI/BSI/BDI)接替 11-10 退役的 BDRY 补粮食船型维度。

**fleet 变更**:src-freight 上线(freight_daily 表新浪源复活,旧东财版 11-12 禁源清库
记档 collectors.md 停采档案);market/FRO 退役(src-bdry 文件夹删除,归档
backup/retire-fro-*.tar.gz 含复活公式;grain_daily.FRO 2,521 行清出,清前快照
db-purge-20261122-*.gz;grain_daily 现空表留壳);判例 bdry-429/bdry-403 转
retired-noise 形态(同 comexstat 先例,journal 随删)。

## §20 AI 调用完整输入输出 Markdown 留档(2026-11-25,用户裁决)

**决策**:在公共真模型调用引擎 `provider.call_openai_json()` 收口,每次真实 API
调用(诊断 AI 的 `classify`/`propose` 与修复 AI 的 `code_edit`,含校验重试、
HTTP 错误与 `ReadTimeout` 失败)在 `finally` 中把完整 `system_prompt`、XML 渲染
后的 `user_content`、逐次尝试的模型输出(含推理模型 `reasoning_content`)、耗时与
token 落盘为人类可读的 Markdown(`scratch/llm-traces/llm-<tag>-YYYYMMDD.md`,
默认开启,`TPA_LLM_TRACE=0` 可关)。`daily` 与 `repair` 按标签分文件
(`llm-daily-YYYYMMDD.md` / `llm-repair-YYYYMMDD.md`),经 `scripts/snapshot.sh`
上传至滚动 Release「snapshots」(同日重跑 `--clobber` 覆盖,30 天滚动清理)。
**理由**:①开发期需要核对实际发给模型的 prompt 全文与回复(Langfuse 在 CI 上
不启用且默认 2400 字截断);②在 `call_openai_json` 一处收口即可覆盖双 AI 与
所有异常/超时路径(尤其方便排查 `code_edit` 300s 超时的载荷规模),mock/journal
离线回放不触及此路径,零污染;③按 `daily`/`repair` 分开存放避免同日互踩,
Markdown 代码围栏按正文反引号最大长度动态升级(防 `SKILL.md` 内嵌 ```` ``` ````
破坏排版)。
**边界**:①绝不落盘 API key 与 `Authorization` 请求头;②落盘异常吞掉,观测失败
绝不拖垮主链路;③无 AI 调用的轮次不生成空文件、跳过上传;④开源转公开仓前须
复核 Release 内是否保留开发期 trace 资产。
**退役联动(同日收口)**:随项目定型与 Markdown 留档落地,自托管 Langfuse v2 栈
(`compose.yaml` 四服务、`src/tracing.py`、`langfuse` 依赖、`Makefile` trace 目标)、
本地开发机专属 `proxy-relay` sidecar(`src/tools/proxy_relay.py`,标准 `TPA_PROXY`/
`TPA_DAILY_PROXY` 直填机制保留)、个人本地 `crontab @reboot` 脚本(`patient/tools/catchup.sh`)、
过时重复文档 `docs/STRUCTURE.md` 以及 `kernel/db.py` 中已零消费的 `grain_daily` 空表定义一并清理。

## §21 历史病历库(Casebook)与诊断后强 Bug 直修闭环(2026-11-25,用户裁决)

**决策**:
1. **诊断与修复归一进 `daily.yml`**:删除独立 `.github/workflows/repair.yml`,不再单独手动触发修复 Action。每日档跑完采集与诊断后,内存中直接复用刚产出的修复方案(`fix_proposal`),对确认的「强 bug」当场启动沙箱改码与闸①②(verify + 重叠窗对拍),通过后写 `scratch/patches/READY-AUTO-APPLY.json` 交给同 job 的闸③(补丁后 `make test && make eval-mock` 三模式全绿)+闸④(每日限 1 个 `[auto-repair]` 提交)自动合入主线;任一闸不过降级 Artifact 人审,绝不拖垮日报与快照发布。
2. **强 Bug 分层准入门槛(`codeagent/runner.classify_strong_bug`)**:仅对 `needs_human + error + 复现确认失败 + A/B/C 可改码分级` 考虑自动修复,并叠加三道防误修闸:
   - **分层观察**:确定性接口/解析破损(400/404/301/解析 0 行等)当场直修;429/超时/5xx/连接断开等疑似波动首次仅记入 `observing` 观察、不改代码,仅当跨 ≥2 个自然日持续复现或表超新鲜度容忍窗才升级为强 bug;
   - **修复冷却(72h)**:同一病历近期尝试修复/被拒绝/失败后进入冷却期,防止修不好的 bug 每日反复烧 token;
   - **历史瞬时病历短路**:已证实自愈的 `transient_no_fix` 病历在表新鲜时由 `ingest` 零成本规则结案,表超窗自动打破短路。
3. **结构化历史病历库(`incidents.db` 新增 `casebook`/`repairs` 表 + 导出 `casebook.md` 传 Release)**:
   - 按 `(module, error_signature)` 归并每一类 bug 的完整生命周期(出现次数/活跃天数/自愈次数/定性/修复方案/补丁 diff/commit SHA);
   - **自愈沉淀飞轮**:`agent-day` 每日检查前日 `observing` 的疑似波动——若今日该模块无报错且各表数据新鲜,自动将其升级为 `transient_no_fix`(无需改码);
   - **病历反哺 AI**:诊断(`classify`/`propose`)与修复(`code_edit`)均注入该模块的历史病历摘要(离线回放保持空列表,零波及 10 例回放门槛)。

**理由**:随着运行时间推移,429/网络波动等临时异常不断自动沉淀为「无需改码病历」并零成本短路,需要修复的 bug 越来越少;而真正修过的强 bug 方案与 diff 持续累积进 `casebook.md` 与数据库并反哺后续 AI 决策,实现运维经验复利。
**边界**:离线回放(`is_replay_incident`)绝不读写 `casebook`,保证 10 例判例回放 100% 确定性;四闸与人审回滚(`git revert`)安全网不变。
