# tp-agent 进度档案(每会话结束前更新)

## 2026-11-16(二) · 项目定位升级 + 改名 tp-doctor→tp-agent + 独立可运行落地

**用户裁决(定位)**:本项目是 trade-pulse 的 **agent 化升级(继任)**,不是
从属工具——"把 trade-pulse 完全删除,本项目也应能单独运行"。名字弃 doctor
(暗示外部医生)改 **tp-agent**。

**已落地**
- **改名(全量)**:目录 tp-doctor→tp-agent;compose 服务 doctor→agent、
  镜像 tp-agent:latest;环境变量前缀 TPD_→TPA_(.env 同步,值原样);
  CLI/Makefile/cron 命令 doctor-day→agent-day;日志 doctor-cron.log→
  agent-cron.log;README/AGENTS/DEVELOPMENT/STRUCTURE/DESIGN 定位文案改
  "升级继任+独立可运行";文档单测计数 55→59。旧路径留过渡软链
  tp-doctor→tp-agent(确认无引用后可删);旧 compose 容器/镜像已清
  (langfuse 栈 4 容器属旧项目名,trace 数据在旧 named volume,未动);
  **crontab 两行已改**(11:30 agent-day → scratch/logs/agent-cron.log,
  备份 /tmp/crontab.bak);
- **独立可运行(本次真正的工程收获)**:/tmp 隔离副本(无 trade-pulse
  兄弟目录)暴露了回放链的隐藏挂载依赖——ingest 经 read_runbook
  `import tp` 读 _SOURCES、解析 collectors.md 停采档案。收口方案:
  registry 新增 `skill` 路径视图(SKILL_FILE,不规则目录 src-fgis/
  src-esr/src-bdry 显式声明)+ `RETIRED` 停采快照(烘焙自 collectors.md
  2026-11-06 清库档案);read_runbook 的 known/retired/collector_path 全部
  改 registry 派生,collectors_row/docstring 挂载缺失时优雅降级空串;
  workspace/runner 的 _SOURCES 查询换 SKILL_FILE;_tp() 仅剩
  freshness.collect() live 路径使用;
- **sync 防漂移**:test_registry 新增 4 例——known/skill/retired 独立派生
  (零挂载,CI 可跑)+ 挂载在场时 registry 快照 ↔ collectors.md 档案 ↔
  tp._SOURCES 三方逐值同步(不在场自动 skip);

**回归(实际运行)**:主仓 unit 59 例全过(含 2 例 sync)+ 回放 10/10;
**独立副本(无挂载)回放 10/10**——"删除 trade-pulse 仍可单独运行"验证成立。

**判例(本项目自己的)**:①"回放不依赖挂载"此前只是断言——/tmp 隔离副本
一跑就打回原形(ingest import tp 当场崩);独立可运行必须是**跑出来的**,
不是文档写的;②compose 项目名随目录走,改名后 proxy-relay(image 无 build
段)会去 registry 拉 tp-agent:latest——先 `make build` 再 run;③agent 会话
中途 mv 项目目录会把 shell 的 cwd 锚点搞丢(ENOENT),Write 一个占位目录
再软链恢复。

## 2026-11-16 · 交接维护(scratch 大扫除 + 全文件核查)

**已落地**
- scratch 快照清理:删 6×108MB `snap-*.db`(644MB→264K);incidents.db/
  reports/patches/checkpoints 按 STRUCTURE 运行时生命周期表保留;
  清理后 `make test` 全绿(unit 55 + 回放 10/10);
- 全 81 在册文件交叉核查:无死代码、无孤儿模块(proxy_relay 由 compose
  sidecar 启动、freshness 被哨兵消费、evals 23 个 JSON 全部在回放器在册);
  结论=仓库无进一步可删项(fa98f44 已做过死代码清理);
- 上会话(2026-11-13 晚)39 文件改动以 `620d478` 落库,工作区干净。

**待人审(新接手者裁决)**
- [ ] `scratch/patches/` 两补丁对照 trade-pulse 主线仍未应用
      (portwatch 分页 3→2、esr UA 刷新 rv:140)——按规矩应用永远是人;
- [ ] `docs/MCP-SKILLS-GUIDE.md`(研究支线,零代码引用)去留裁决:
      保留可跳读,删除需同步 4 处文档引用。

## 2026-11-13(晚) · 全量算法/并发缺陷修复与新人上手工程化落地

**背景**:针对全仓逐文件代码走查发现的 6 处算法/并发缺陷、跨模块样板重复与新人上手摩擦点进行一次性落地修复。

**核心修复与优化(共涉及 24 个文件)**
- **修复 `incident_store.recurrence()` SQL 字典序 Bug(`src/tools/incident_store.py`)**:
  原 SQL 使用 `MAX(COALESCE(NULLIF(hypothesis,'-'),'?'))` 取模块假设分级,因 SQLite 字符串 `MAX` 按 ASCII 字典序排列(`'unknown' > 'T_transient' > 'A_endpoint'`),导致 7 日窗内只要有过一次 `unknown`,后续即使全部恢复为 `T_transient` 仍会在 `ATTENTION-YYYYMMDD.md` 错报为 `recurrence(unknown)`。现改为关联子查询按 `ORDER BY id DESC LIMIT 1` 取最新一次有效分级;同时将 `seen_recent()` 优化为 SQL `substr` O(1) 查询,并提炼 `is_replay_incident()` 作为 `incident_store` 与 `nodes.step_report` 共用的单一防污染守卫。
- **消除并行 Worker 快照与脚本竞态(`src/tools/run_one.py`)**:
  去掉每次落盘 `scratch/adapter-{module}.py` 临时脚本文件,改为 `python3 -c` 内存直传参执行;快照文件名追加 `uuid4().hex[:6]` 防同秒撞名;`_prune_snapshots()` 增加 120s 新文件保护窗,防止并行 worker 误删正在运行的快照库。
- **不轮转日志尾部定长读取与日期戳校验(`src/tools/read_log.py`, `src/tools/freshness.py`)**:
  新增 `read_tail_lines()` 从文件末尾按 512KB 窗口读取,避免 `daily.log` 长期运行膨胀后每次 `scan()`/`chain_alive()` 全量读入内存;`chain_alive()` 增加标记行内 `YYYY-MM-DD` 日期与今日比对,防昨日标记+今日文件被 touch 产生假阳性。
- **收口采集器元数据单一事实源(`src/registry.py`, `tests/test_registry.py`)**:
  新建 `src/registry.py` 集中声明 8 个现役采集器的 `entries`/`leg_aliases`/`endpoint`/`need_proxy`/`tables`,原分散在 `config.py`、`run_one.py`、`read_log.py`、`http_probe.py`、`freshness.py` 5 处的配置全部改为从注册表派生(保持原有导出名 100% 兼容),新人增删采集腿只需改一处。
- **LLM 自愈重试与 Code Agent 去重(`src/llm/*`, `src/codeagent/*`)**:
  在 `llm/provider.py` 定义 `LLMProvider(Protocol)` 与公共 `call_openai_json()` 引擎(支持 HTTP 异常指数退避重试 + 校验失败将错误原因追加回对话自愈),`DeepSeekLLM` 与 `CodeAPILLM` 共用;`CodeJournalLLM` 继承 `JournalLLM`(天然获得多稿队列支持);`validate_decision` 补齐未知 node 名拦截;`workspace.py` 增加 `_prune_workspaces(keep=10)` 并放宽源码读取窗口至 20,000 字;未通过沙箱验证的 patch 自动冠以 `FAILED-VERIFY-` 前缀。
- **图编排与护栏加固(`src/graph/*`, `src/cli.py`)**:
  `guardrails.veto()` 支持英文红线词大小写不敏感匹配并对短词 `BDI` 加 `\b` 词边界保护;修复 `nodes.ingest` 未知模块提示被 `step_report` 覆盖丢失的问题;`build.py` 按路径缓存 `SqliteSaver` 防连接泄漏并过滤 `allowed_objects` 弃用告警;`supervisor.py` 移除全局可变字典 `_SESSION`,改为在 `_fan_out` 中按批次生成 `session_id`;`cli.py` 新增 `check` 环境自检子命令(`make check`),并统一 `scan --run` / `batch --from-scan` / `agent-day` 的停采过滤与 24h 去重。

**落地方式与审查裁决(本会话,ZCode)**
- 上述修改由外部模型(Gemini)走查产出、打包为 34 文件;本会话逐文件 diff 审查后应用。
- **拒绝 1 处**:http_probe 探针头改为"完整浏览器三件套"(含 Accept-Language)
  ——设计翻转:现行设计刻意让探针发最小头(UA+Accept),补全三件套是
  FAS 判例的 **B 类修复动作**(方案提出→人审→进采集器),探针不应替修复
  方案提前做实验;且该改动未同步 DESIGN.md,违反"改设计先改这里"约定。
  已回退为最小头(保留 `PROBE_HEADERS` 常量名),docstring 写明设计理由。
- **微调 2 处**:ci.yml 恢复被误删的 `cache: pip`、修正提及不存在桩回放的注释;
  agent-day 复发升级加"今日仍有该模块断源或最近事件在今日"门槛(健康日
  不重复炒旧惯犯——行为变化,接受理由:ATTENTION 是"今天要看什么"而非
  惯犯总榜)。
- **核实过的数值迁移**:registry.py 五项元数据与原 5 处常量逐值比对一致
  (含 wto_monthly 90/esr_weekly 21 裁决值)。

**回归(实际运行,非声明)**:unit 55 例全过(49→55:registry×2/
guardrails×2/incident_store×1/validate×1);回放 auto 10/10 + mock 10/10;
`make check` 五项全绿;watchdog/scan 真数据走通(scan 结果与改前一致);
batch --replay 双事件 fan-out 正常(session_id 经 Send 传递);
incident --replay-fixture 单事件路径正常。文档数字同步(49→55、81→83 文件、
AGENTS/README/STRUCTURE/DEVELOPMENT 增 check 命令与 registry 条目)。

**判例(本项目自己的)**:①SQLite `MAX(字符串列)` 是字典序聚合不是"取
最新"——聚合语义与时间语义混用时,关联子查询 `ORDER BY id DESC LIMIT 1`
才是对的;②外部模型的批量改动要按 hunk 裁决而非整文件二进制接受——
本次 34 文件里 31 原样接受、2 修改后接受、1 处设计翻转被拒,整文件接受
会把未经 DESIGN.md 的设计变更悄悄带进来;③"取证工具带上了修复动作"
(probe 发三件套)这类改动回放测不出来——fixtures 注入探针响应,只有
live 行为会变,审查时对"诊断工具与修复动作的边界"要单独过一遍。

## 2026-11-13 · 全量巡检+开发文档(逐文件导览)

**背景**:用户要求①逐文件检查清理遗留内容 ②写新人可凭代码掌握每个文件的开发文档。

**全量巡检(81 文件逐个读)+ 清理 10 处**
- **真缺陷**:`evals/runner.py` main 用 `config.mode()` 但从未 import——
  `replay -p deepseek` 无 key 时 NameError 崩溃(而非设计的"明确拒绝");
  修复后验证:输出拒绝文案 + 退出码 2;
- 死代码:tracing.py 未使用的 `from . import config`;cli.py cmd_apply 与
  supervisor._session 的函数内重复 import(模块顶已有);
- 配置遗留:Makefile .PHONY 含幽灵目标 trace/clean 且漏 agent-day;
  compose 声明的 `langfuse-ch` 卷从未挂载——clickhouse 无卷,trace 数据
  重启即失,与 trace-down 注释"数据不丢"矛盾(已挂 `/var/lib/clickhouse`);
  .env.example TPA_PROXY 仍写旧端口 7897(架构已 7898 经 proxy-relay);
- 文档失真:cli.py docstring 只列 4 子命令(实 10);README"auto 模式 9 例"
  (实 10)、evals 表"可挂 CI"(实留本地);STRUCTURE journals 8 件(实 9)、
  总数 78(工作树 81)。
- 非遗留的疑点核实后不动:DESIGN 缺 §10/§14 编号(git 全历史从未存在,
  系编号跳跃非删除残留);state.py 的 VERDICTS re-export(成对 API 面约定)。

**新增 `docs/DEVELOPMENT.md`(约 400 行)**
- §0 全局观(数据流/六节点图/supervisor/三模式/安全四层/目录树)→
  §1 逐文件精讲(全部 81 文件:关键符号/依赖关系/坑,含 10 fixture 与
  13 journal 逐个一句话)→ §2 机制深潜×5(journal 录制环/打回循环/
  防污染两处/worker 并发/三处预算)→ §3 实操(加判例四步/"我想改 X
  去哪"速查表/scratch 布局/收尾门槛);
- README 配套文档、STRUCTURE(docs 5 件+阅读路径)、AGENTS 必读序均已挂链。

**回归**:unit 49 + 回放 auto 10/10 + mock 10/10;deepseek 无 key 拒绝路径
文案与退出码验证;scratch 零残留。

**判例**:①声明的 named volume 不挂载=降级承诺悬空——"数据不丢"注释对
无卷服务是空话,巡检要看 volumes 是否真被引用;②例数/端口号类文档失真
最易积累(本次 9→10、8→9、78→81、7897→7898 同批抓出四处)——写文档时
带具体数字,就要接受数字过期时它是第一批撒谎的;③函数内重复 import 模块
级名字是无感的死代码,静态扫描(定义零引用/import 后零出现)比人眼可靠。

## 2026-11-12(午后) · esr 裁决落地/容器代理打通/日常档噪音根治

**esr_weekly 停滞=源停发非断链(用户裁决"数据在库")**
- 核实(直接拿 trade-pulse 数据):daily.log 连续两日"[exportsales] 写入 343 行"
  + live 复现同形——API/key/采集全健康,但最新周停在第 43 周(2026-10-29),
  esr_daily 公告照发 → USDA 源侧没发新周报;
- 处置:watchdog 事件先入库留档(#17 needs_human,诚实记录),再容忍 10→21 天
  (漏三期才报,tradenow 90 天裁决同款先例;源恢复可回调)。

**容器用宿主机代理:proxy-relay sidecar(通)**
- 根因:`ss` 证实 Clash 只监听 127.0.0.1:7897,bridge 容器经 host-gateway
  必 Connection refused;docker.io 又拉不了 socat 镜像(minio 判例同款环境);
- 方案:`src/tools/proxy_relay.py`(纯标准库 TCP 直通,0.0.0.0:7898→127.0.0.1:7897)
  以 `network_mode: host` sidecar 跑在本镜像里;doctor depends_on 它;
  `.env` TPA_PROXY 固化了旧 7897 端口是最后一环(实测 urllib 经 7898 → 200);
- 端到端验证:ukrbonds live 复现 10.1s 真拉 4 只债(ok=True 是真成功)。

**日常档噪音根治(两处)**
- **旧行重扫**:daily.log 不轮转,11-07 的 429 旧行每天被重扫重录,
  portwatch/tradenow 连记 5 天"惯犯"而每日单跑其实已恢复——修=read_log
  行日期标注(`=====` 段标记)+ agent-day `today_only=True`;
- **停采模块复发榜**:comexstat 7 日计 4 次进 ATTENTION,与 ingest 短路的
  "无需修复"结论自相矛盾——修=agent-day 诊断批滤停采模块+复发榜兜底过滤
  (图内短路规则保留,是直接 incident 调用的安全网)。

**cron 断链真相**:不是 crontab 坏——机器上午不在运行(11-09 全天无、
10~12 日 14:00 才开机,trade-pulse 自己的 10:30 档同样错过、@reboot
catchup 在补)。沿袭该先例给 tp-agent 加了 @reboot 补跑行(sleep 120)。

**清档**:AGENTS/README/STRUCTURE 例数同步(49 例/79 文件/15 红线/
tools 9 件)、DESIGN §4 快照体积改实数、tools 包 docstring 澄清
proxy_relay 不在白名单、README 补 proxy-relay 说明。

**回归**:unit 49 + 三模式 10/10×3;agent-day 复跑安静(仅剩修复前
已入库的冻结复发计数,7 日窗自然滚出);scratch 零残留。

**判例**:①"复现成功"契约要认采集器的吞异常形态(退出码+『拉取失败』
标记双认);②不轮转日志的"复发"必须带行日期,否则一次历史失败会被
计数成惯犯;③主机代理只听 127.0.0.1 时,host 网络 sidecar 转发是不动
用户代理配置的最小侵入解。

## 2026-11-12 · 对齐 trade-pulse 重构收尾(EAVEX/BDRY 退役、freight 清库)

**背景**:trade-pulse「代码随技能存放」重构后连发三次退役裁决——EAVEX 周频腿
2026-11-11 停采删除(ukrbonds 现役独腿=run_mi/Markets Insider,需代理)、
BDRY 干散腿 2026-11-10 退役+11-12 序列清出(market 现役=Yahoo FRO 独腿)、
freight_daily 2026-11-12 整表清库(东财禁源族)。本次把 tp-agent 全链对齐。

**代码对齐(硬破坏三处 + 语义若干)**
- **run_one 多腿入口**:ukrbonds 无 run() 只有 run_mi()(adapter 原先必崩
  AttributeError)——ENTRIES 按模块分腿(ukrbonds→run_mi、exportsales→
  run+run_daily,与 main.py collect _safe 等价);**『拉取失败』标记判定**:
  run_mi 首错即停是"打印失败返回 0"的吞异常形态,只认退出码会把腿失败
  误报成复现成功→错走 T_transient(实测抓到);
- **read_log 腿名归一化**:main.py _safe 现役腿名 ukrbonds-mi/esrdaily
  连字符/无分隔两种形态旧正则都漏——归一化到装载名;新增 daily.sh
  ②②b②c 代理补跑失败行识别(Clash 未开=代理腿断源信号);
- **探针对齐**:ENDPOINTS ukrbonds eavex.com.ua→markets.businessinsider.com;
  代理从"news.google.com 特判"改为 NEED_PROXY 主机集(market/ukrbonds 同环境,
  直连探它们只会拿到同意墙/慢超时的误导证据);NEED_PROXY + ukrbonds;
- guardrails +BDI/HARPEX/freight_daily 三词(东财禁源清库族,2026-11-12
  用户裁决代码化);mock/nodes/freshness 的 BDRY 措辞全部换 market FRO 语境。

**journal 重录 ×4**(003/007/009/010:payload 里的 docstring/速查行已换新,
旧决策全引 EAVEX/BDRY 时代语境)——按录制-回放环走:删→replay 落 pending→
对着新 payload 写。010 kerning 判例**留作历史锚点**(腿已停采,决策明示
"优先怀疑已退役路径误接线");007 复现输出换真实库数字(2514 行 FRO)。
fixtures 探针 key 随 ENDPOINTS 同步换主机(不同步=回放真触网)。

**live 验证时抓到两个环境事实(→ 均已在本日午后档处置,见上)**
- **esr_weekly 停滞**:最新 2026-10-29(14 天>容忍 10,ESR 周四发布已漏两期,
  esr_daily 却新鲜)——哨兵真发现,建议触发一次 exportsales 诊断核实;
- **容器内代理不可达**:主机 Clash(127.0.0.1:7897)curl 200,容器到
  host.docker.internal:7897 与 172.17.0.1:7897 均 Connection refused
  (疑 Clash 只听 127.0.0.1)——market/ukrbonds 的沙箱内复现/探针必失败。
  修法=Clash 开允许局域网(0.0.0.0)即可,TPA_PROXY 已指向 host.docker.internal。

**回归**:单测 43→48(read_log×4+guardrails 东财清库族×1);回放三模式
10/10×3;scan/watchdog 真数据走通;ukrbonds live 复现 ok=False(诚实判定)。

**判例**:trade-pulse 的采集器吞异常形态(打印失败返回 0)会穿透 tp-agent
的"退出码=成败"契约——复现判定要退出码+失败标记双认。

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
  勿严)+ 链标记(mtime+「本地日常采集开始」);agent-day 集成 + `make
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
- **复发升级落地**:incident_store.recurrence(7 日 ≥3 次)→ agent-day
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
  来源+商店式映射)/安装三轨道/爬虫选型/tp-agent 采用原则/安全/网络/
  **热门榜单 TOP50×2 逐行注释版**/学习路径;
- 关键沉淀:§1d 协议角色与报文时序(发起方/接收方、模型不直接说协议、
  自述对称 tools/list↔frontmatter)、§1b 远程发现(URL=厂商文档,
  Inspector 验菜单)、§2b skills 无 server/key/价格;
- 生态数据入档:Registry 47,879 / SDK 月下载 9700 万 / 49% 公司采用 /
  82% 路径漏洞警示;头部装机四件=Filesystem/GitHub/Playwright/Context7。

**结论(对 tp-agent 的影响)**:概念问答验证了现有设计的正确性——技能层
(read_runbook)与工具层(进程内)已按正确分层存在;MCP 化维持"三触发条件"
原则(§5);浏览器工具是唯一值得排期的平台型能力(D 级工作负载)。

## 2026-11-08(午夜) · 无人工干预五连:自动化闭环/健壮性/记忆/测试/code journal ×2

**已落地**
- **agent-day + cron**:唯一日常入口(扫描→批→daily 汇总→ATTENTION 文件),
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

**明天待验(部署≠跑了判例)**:11:30 后查 scratch/logs/agent-cron.log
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
- 六层安全:沙箱门(TPA_SANDBOX)→ 工作区覆盖层 → 受限编辑词汇
  (查找-替换对,find 恰好一次)→ 目标白名单 → 快照库验证 → patch 待人审;
- `.env` 预留 TPA_CODE_AGENT/TPA_CODE_API_KEY/TPA_CODE_BASE_URL/TPA_CODE_MODEL;
- GLM 编辑规格金标准 ×1(journals/code/portwatch-deep-paging:海峡回填块
  3→2,对着真实源码写,数值注明待人审复核);
- 实测闭环:apply 全链路(诊断→改码→diff veto→live 验证 12.1s→patch 落盘),
  主线零接触;沙箱门验证(清 TPA_SANDBOX 即拒绝);三模式回归 8/8。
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
  TPA_PRICE_*_MTOK 可选货币换算;
- **supervisor 多 agent 图**(src/graph/supervisor.py):Send fan-out 并行
  worker(async+ainvoke 真并行)+ 确定性汇聚(同上游风暴/多源瞬时关联,
  判例驱动);live 实测 3 事件 14.2s(含 2× ArcGIS 真复现+快照拷贝);
- **事件存储**(incident_store):诊断历史落 scratch/incidents.db 可查询
  (`cli incidents`);防污染守卫两轮加固(fixture 前缀 → replay_stdout 特征);
- **egress 白名单**:探针仅 ENDPOINTS∪TPA_PROBE_EXTRA_HOSTS,不跳重定向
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
