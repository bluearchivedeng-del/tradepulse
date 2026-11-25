# tp-agent 开发文档 —— 逐文件代码导览

> 文档分工:[README](../README.md)=是什么 / [DESIGN](DESIGN.md)=为什么这样设计 /
> [STRUCTURE](STRUCTURE.md)=每文件一行速查 / **本文=代码怎么读**:每个文件里
> 有哪些关键符号、谁调用它、坑在哪。新人路径:§0 建全局图(10 分钟)→
> §1 按依赖序逐文件精读 → §2 五个关键机制深潜 → §3 实操上手。
>
> 对齐时点 2026-11-13:83 个文件(81 + 新增 `src/registry.py` 采集器注册表、
> `tests/test_registry.py` 一致性单测)。标注 N 行为约数。

## 0. 全局观(先建地图,再读代码)

### 0.1 系统一句话

**输入**是 patient 子树(本仓自含的被诊目标,挂载 `./patient → /srv/trade-pulse:ro`)
的三类断源
信号:daily.log 的 `[ERROR]` 行(scan)、无声数据停滞(哨兵)、人工事件(incident);
**输出**是结构化诊断报告(根因假设 + 编号证据链 + 修复提案),落
`scratch/reports/` 并记入 `scratch/incidents.db`。v1 **诊断-only**:一切代码/
config 修复都以提案或 patch 形式产出,由人审执行——agent 对主线仓库零写入。

### 0.2 单事件六节点图(核心数据流)

```
daily.log [ERROR] / 哨兵 / 手工事件
  │ incident = {module, error, kind, source, replay_stdout?, replay_probes?}
  ▼ ingest        定位断源:停采档案/已知瞬时形态规则短路 / 未知模块 needs_human
  ▼ step_reproduce 快照库单跑复现(replay 注入则不触网)
  ▼ classify      修复阶梯分级 T/A/B/C/D/E/unknown —— ★LLM 决策点①
  ▼ investigate   分级定向取证(探针/SQL/规则文案;unknown 可循环,步数预算封顶)
  ▼ propose       起草修复方案 —— ★LLM 决策点② → 红线 veto
  │   └ 命中且预算未尽 → 否决理由回流,打回本节点重写(最多 3 稿)
  ▼ step_report   结案报告(markdown 落盘 + 事件入库)→ END
```

两个 LLM 决策点之外全是确定性代码;两个条件路由(ingest 合法性、investigate
预算闸)+ 一个打回循环(propose veto)。**节点名冠 `step_` 前缀而状态键不带**
是 langgraph"节点名不得与 state 键同名"的限制(DESIGN §8 第一坑)。

### 0.3 批量:supervisor 图

`START --Send×N--> diagnose_one(并行 worker,各跑一张完整六节点子图)
--barrier--> step_aggregate(确定性关联 + 汇总)→ END`。worker 是 async 节点
+子图 ainvoke,live 复现(网络阻塞)获得真并行;关联规则三条(同上游 429 风暴/
多源瞬时/同假设共同根因)是判例驱动的纯代码,不烧 token(DESIGN §11)。

### 0.4 模型三模式(接口只有一个)

所有 LLM 实现同一个窄接口 `decide(node, payload) -> dict`,`node ∈
{classify, propose}`(code agent 另有 `code_edit`):

| 模式 | name | 决策来源 | 用途 |
|---|---|---|---|
| mock | `mock` | 规则剧本(修复阶梯判例代码化) | 编排回归锚点、评测下限基线 |
| glm5.3-journal | `glm5.3-journal` | `src/evals/journals/*.json` 里 GLM 预写的决策 | 开发主力:真实链路、零 API 成本、金标准 |
| deepseek | `deepseek` | httpx 直调 API | 上线诊断(待 key) |

journal 的列表型条目=**多稿队列**(打回循环逐稿弹出,文件不消费)——
判例 009 是它的回归用例。录制-回放环见 §2.1。

### 0.5 安全模型四层(由外向内)

1. **容器隔离**:一切经 Docker(compose.yaml),主机只暴露 `scratch/`;
2. **只读挂载**:`./patient:ro`(被诊目标,2026-11-16 继任落地自含本仓;
   采集容器 collector 仅在 patient/data 与 patient/reality_console 叠挂 rw)、
   `./src:ro`——主线库、主线代码、agent
   自身代码三者物理不可写;`user: 1000:1000` 保证产物主机可管理;
3. **快照库复现**:采集器永远在 `scratch/snap-*.db` 拷贝上跑(保留最近 10 份);
4. **工具白名单 + 红线 veto**:SQL 只许 SELECT、探针只许 GET 且白名单出站;
   方案/diff 文本命中红线词(东财/绕反爬/checkout/purge…)→ 打回或强制 needs_human。

code agent 在此之上再加六层约束(见 §1.5),第一层就是沙箱门
`TPA_SANDBOX≠1 直接拒绝`——改码能力不存在于宿主机。

### 0.6 目录树(84 文件 + patient 子树,src 共 ~3150 行)

```
tp-agent/
├── README.md AGENTS.md Makefile compose.yaml          # 主文档/会话入口/命令封装/编排
├── .env(.example) .gitignore .dockerignore            # 密钥位/忽略规则
├── docker/{Dockerfile,requirements.txt}               # 镜像与依赖(刻意无 langchain)
├── .github/workflows/{ci.yml,daily.yml}                # CI:单测层 / Actions 每日档(采集+诊断,DESIGN §17)
├── scripts/snapshot.sh  .devcontainer/                 # 快照存取(Release 持久层)/ Codespace 开发环境
├── docs/            6 件                               # DESIGN/PROGRESS/STRUCTURE/GitHub 运行手册与待办/本文
├── src/            36 件 .py
│   ├── config.py registry.py cli.py tracing.py __init__.py  # 配置/采集器注册表(单一事实源)/CLI/Langfuse 埋点
│   ├── llm/        7 件  ~430 行                      # 模型接入层(工厂+公共重试引擎/mock/journal/deepseek/校验/枚举)
│   ├── tools/      9 件  ~700 行                      # 工具层(白名单 6 件+哨兵+代理转发)
│   ├── graph/      6 件  ~560 行                      # 编排层(状态/节点/护栏/建图/supervisor)
│   ├── codeagent/  4 件  ~300 行                      # 改码执行人(沙箱工作区)
│   └── evals/      3 件 py + fixtures 10 + journals 13 # 评测层(判例回放/对照 harness)
├── patient/         被诊目标(trade-pulse 随迁,2026-11-16 继任落地,DESIGN §17)
│   ├── main.py tp/__init__.py config.json tools/{daily.sh,catchup.sh}
│   ├── skills/     11 技能目录(8 采集器+kernel+剧本+控制台;~1150 行采集器)
│   ├── docs/       判例档案(附录 C 运维判例/接口复现手册)
│   └── data/ reality_console/ .env                    # gitignore 运行时态(库 112MB/备份/日志/控制台产物)
├── tests/          11 件 549 行 59 例                  # 单测层(纯逻辑,CI 可跑)
└── scratch/        gitignore                           # 运行时产物(见 §3.4)
```

---

## 1. 逐文件精讲(按依赖序:配置 → 入口 → 模型 → 工具 → 编排 → 改码 → 观测 → 评测 → 测试 → 顶层)

### 1.1 src/ 顶层(5 件)

#### `src/registry.py`(88 行)——采集器注册表(单一事实源)
8 个现役采集器的五项元数据集中在 `COLLECTORS` 元组:entries(单跑入口)/
leg_aliases(daily.log 腿名别名)/endpoint(源主机)/need_proxy(须代理)/
tables(表→最大容忍天数)。派生视图 `ENDPOINTS`/`HOSTS`/`NEED_PROXY`/`ENTRIES`/
`LEG_ALIASES`/`CADENCE` 被 config/run_one/read_log/http_probe/freshness/supervisor
六处 import(re-export 保持原导出名兼容;`HOSTS`=装载名→主机名,http_probe
白名单与 supervisor 同上游关联共用)。**新采集腿上线/退役只改这里**
(容忍天数等源侧裁决直接写在行内注释)。tests/test_registry.py 守一致性。

#### `src/config.py`(102 行)——配置中枢,全项目第一个被 import 的文件

- **职责**:.env 装载与路径解析。容器内外行为一致的前提。
- **关键符号**:
  - `_clean_env(key, default)`——读 env 并剥行内 `#` 注释与空白(防 .env
    手工编辑带注释导致解析崩溃);`_env_int/_env_float`(共用 `_env_num`)带默认值兜底。
  - `TP_ROOT`——被诊目标根:`TPA_TP_ROOT` env(容器 `/srv/trade-pulse`),
    不存在时回退仓内 `patient/`(继任落地,宿主机直跑默认)。
    一切主线数据的寻址起点。
  - `live_db()` / `daily_log()` / `collectors_md()`——被诊目标三处常用路径的
    单一构造点(**函数而非常量**:单测 monkeypatch TP_ROOT 时随之生效)。
  - `SCRATCH` / `REPORTS`——运行时产物根(`TPA_SCRATCH`,容器 `/work/scratch`);
    `reports_dir()` 动态解析报告目录(REPORTS 未被显式改写则跟 SCRATCH 走,
    单测 monkeypatch SCRATCH 时报告跟走;全部报告写盘方统一经它);
    `llm_traces_dir()` / `llm_trace_enabled()` / `llm_trace_tag()` 动态解析
    AI 调用输入输出 Markdown 目录与开关/分档标签(`TPA_LLM_TRACE`/`TPA_LLM_TRACE_TAG`)。
  - `API_KEY/BASE_URL/MODEL`——DeepSeek 三件套;`mode()` 有 key→deepseek 无→mock,
    这是"模型工厂"选择的唯一依据。
  - `PROXY` + `NEED_PROXY`——代理地址与需代理模块集 `{newswatch, market, ukrbonds}`
    (自 registry 派生;run_one 与 http_probe 共用,保证"探针与采集同环境")。
  - `MAX_STEPS`(investigate 预算,默认 6)、`PRICE_IN/OUT_MTOK`(token 折价,可选)、
    `PROBE_EXTRA_HOSTS`(探针白名单扩展,E 级找镜像用)。
  - `CODE_AGENT/CODE_API_KEY/…`——code agent 配置位(journal|api|off)。
  - `sandboxed()`——`TPA_SANDBOX==1`?code agent 沙箱门的判据。
  - `mtime_of(path)`——安全取文件 mtime(run_one/query_db/workspace 跨模块按时间排序/清理共用)。
  - `ensure_dirs()`——建 SCRATCH/REPORTS,所有写盘方先调它。
- **依赖**:被所有层 import;只依赖标准库 + python-dotenv。

#### `src/cli.py`(440 行)——全部 CLI 入口(argparse 单文件)

- **职责**:11 个子命令 → 对应 `cmd_*` 函数;是"人类驱动 agent"的唯一入口
  (cron 的 agent-day 也走这里)。模块 docstring 即速查表。
- **子命令→函数→动作**:

| 子命令 | 函数 | 做什么 |
|---|---|---|
| `check` | `cmd_check` | 环境自检:挂载/生产库 ro/scratch 写权限/代理 TCP 探活/模式与沙箱 |
| `scan` | `cmd_scan` | read_log.scan 列断源;`--run` 转批诊断(`--no-dedup` 跳过当日去重) |
| `incident` | `cmd_incident` | 单事件入图;`--replay-fixture` 借评测数据离线跑 |
| `replay` | `cmd_replay` | 判例回放评测(`-p auto/mock/journal/deepseek`) |
| `tools` | `cmd_tools` | 打印 TOOLS 白名单(护栏自证) |
| `batch` | `cmd_batch` | supervisor 并行批(`--from-scan` / `--replay id,id`) |
| `incidents` | `cmd_incidents` | 查事件存储(诊断历史 + 统计) |
| `agent-day` | `cmd_agent_day` | cron 日常档,见下 |
| `watchdog` | `cmd_watchdog` | 哨兵单独巡检(不动图,人看,断链退出码 1) |
| `compare` | `cmd_compare` | 金标准对照(转 evals/compare) |
| `apply` | `cmd_apply` | 诊断→code agent→patch 全链路(仅容器内) |

- **`cmd_agent_day` 值得细读**(自动化闭环的浓缩):today_only 扫描(旧行不
  轮转判例)→ 滤停采模块 → `seen_recent` 当日去重 → 哨兵补盲 → supervisor 批 →
  `attention` 筛选(needs_human/blind_spot/error)→ 采集链断链直判插队 →
  `recurrence` 复发升级(7 日 ≥3 惯犯,**且今日仍有该模块断源或最近事件在
  今日才上榜**——健康日不重复炒旧惯犯)→ 写 daily-YYYYMMDD.md + 按需
  ATTENTION-YYYYMMDD.md。首行打「日常档开始」标记——"部署≠跑了"判例。
- **内部约定**:`_run_supervisor()` 统一 asyncio.run;`_invoke_single_graph()`
  单事件入图公共执行器(incident/apply 共用);thread_id 带 `时间戳-uuid`
  ——langgraph 命中已完成线程会直接返回旧终态(DESIGN §8 判例,所有一次性
  运行必须唯一 thread_id)。`_filter_scan_incidents()` 统一 scan --run /
  batch --from-scan / agent-day 三处的停采过滤+当日去重+瞬时剧集去重
  (2026-11-24:同一错误容忍窗内只报一次,nodes.transient_episode_reported)。
- **依赖**:graph.build/supervisor、tools(read_log/incident_store/freshness)、
  evals.runner、codeagent、tracing。

#### `src/tracing.py`(140 行)——Langfuse 埋点(旁路,三层降级)

- **职责**:可观测性。无 `LANGFUSE_*` key 全程 no-op;服务不可达静默;单点
  异常吞掉——观测失败永远不拖垮诊断本体。
- **关键符号**:
  - `Tracer(name, session_id=, **metadata)`——一次运行一条顶层 trace;
    `.span()/.generation()/.flush()`。批共享 `batch:*` session_id → Langfuse
    Sessions 视图=整批工作进度。
  - `TracedLLM(inner, tracer)`——LLM 代理:包住 decide(),自动记 generation
    (input/output 截断 2400 字 + **token 差值**——重试轮也记账)。
  - `digest_state()`——节点输入/输出摘要(evidence 只留尾 2 条),span 里人能读。
  - `_client()`——进程级懒加载单例(lru_cache,线程安全)。
- **依赖**:仅被 build.py(_observed + TracedLLM)、runner/cli/supervisor/
  codeagent(创建 Tracer)消费;langfuse SDK 缺失/未配都不炸。

#### `src/__init__.py`(1 行)——包标识。

### 1.2 src/llm/ 模型接入层(7 件)

> 分层立场(DESIGN §2):langgraph 只管编排,模型 I/O 在此收口,不引 langchain
> 模型层——换模型=改两个 env,图代码零改动。

#### `src/llm/provider.py`(110 行)——工厂 + 公共重试引擎
- `make_llm()`:`config.mode()=="deepseek"` → DeepSeekLLM,否则 MockLLM。
  JournalLLM 不走工厂(需要 case_id,由 evals/runner 显式构造)。
- `LLMProvider`(Protocol)——三实现的显式契约(name/usage/decide);
  `new_usage()`——token 计量字典工厂。
- `render_sections(payload)`——用户消息渲染(§5 2026-11-18 修订):键名即
  XML 标签名,字符串字段原样进标签(**长文本换行/引号不再被 JSON 转义
  压扁**),列表/字典在标签内 JSON 保形;mock/journal 不渲染 prompt,
  仅真模型调用受影响(回放门槛零波及)。
- `call_openai_json(...)`——OpenAI 兼容 JSON 决策公共引擎(DeepSeekLLM 与
  CodeAPILLM 共用):HTTP/网络异常指数退避重试(`ReadTimeout` 即放弃不重发)、
  逐响应累计 usage(**含校验失败的重试轮**)、校验失败把上轮输出+错误原因追加回对话
  自愈重试(Self-Correction),连续 max_retries 次不合法抛 RuntimeError;
  `finally` 中经 `_write_llm_trace()` 线程安全地将完整输入输出(含推理过程、
  重试与超时失败,不含 key)落盘 `scratch/llm-traces/llm-<tag>-YYYYMMDD.md`
  (反引号围栏自适应,落盘异常静默隔离,DESIGN §20)。

#### `src/llm/graph_state_enums.py`(17 行)——枚举单一事实源
`HYPOTHESES`(T_transient/A_endpoint/B_config/C_parser/D_spa/E_dead/unknown,
即修复阶梯)与 `VERDICTS`(diagnosed/needs_human/blind_spot)。放在 llm 包
而非 graph 包是为了不把图依赖拖进模型层导入链;graph/state.py 反向 re-export。

#### `src/llm/validate.py`(23 行)——决策校验(三实现共用)
`validate_decision(node, out) -> str`(空串=合法):classify 查 hypothesis
枚举+rationale 非空;propose 查 verdict 枚举+proposal 非空。结构化输出第 2 道
防线(第 1 道在模型侧 JSON mode,第 3 道是调用方重试/抛错)。

#### `src/llm/mock_llm.py`(165 行)——规则剧本模型(评测基线)
- `_classify` 规则序=判例特异度从高到低:**data_quality 正交优先** →
  reproduce_ok→T_transient → 403 族(market→B_config、exportsales→A_endpoint、
  其余→E_dead)→ 429→A_endpoint → 4xx→A_endpoint → timeout(context→T、其余
  unknown)→ 0 行/parse→C_parser → 兜底 unknown。每条 rationale 注明判例出处。
- `_propose` 出方案文案集中在 `_PROPOSAL_TEMPLATES` 表(与控制流解耦;
  T=diagnosed 自愈,E=blind_spot 止步,其余 needs_human),**文案是 fixture
  断言 `proposal_must_contain` 的依据之一**——改文案前先看对应判例的 expect。
- `usage` 如实记 0 token 只计 calls("读数≠编数")。

#### `src/llm/journal_llm.py`(99 行)——决策日志回放(开发主力)
- `JournalLLM(case_id, journal_dir=, pending_subdir=, validator=,
  case_prefix=)`——参数化供 code journal 复用(journal_dir 指向
  `journals/code/`、换校验函数);journal 文件实例内缓存一次。
  `decide(node, payload)`:读 `src/evals/journals/<case>.json`;缺该 node →
  `_dump_pending()` 把完整 payload 落 `scratch/journal-pending/` 并抛
  `PendingDecision`(录制模式);列表型条目=多稿队列(实例内 `_queues`
  逐稿弹出,文件不消费);最后过 validator。
- `journal_exists(case_id)`——evals runner 的 auto 模式判据。
- **契约**:journal 是"看着 payload 写"的真模型决策,改后必须过 replay 再提交
  (PROGRESS 判例:手工编辑丢括号 → JSONDecodeError)。

#### `src/llm/deepseek.py`(60 行)——真模型接入(待 key)
- `PROMPTS`(classify/propose 两段系统提示;propose 含 veto_feedback 重写指令
  与 past_incidents 记忆提示)。
- `decide()`:委托 `call_openai_json()`(httpx POST `/chat/completions`,
  `response_format=json_object`,自愈重试最多 3 次,连续不合法抛
  RuntimeError——宁可停也不带病进下一节点)。

#### `src/llm/__init__.py`(2 行)——导出 make_llm。

### 1.3 src/tools/ 工具层(9 件;6 件进白名单)

#### `src/tools/__init__.py`(19 行)——白名单即物理边界
`TOOLS` 字典收录 6 个诊断工具模块。**刻意不存在的能力**(写在 docstring):
purge/清库、git 操作、任意文件写、SQL 写、POST。incident_store 虽写库但只写
agent 自有的 incidents.db(固定 schema);freshness(哨兵)与 proxy_relay
(基础设施)不进白名单——它们由 CLI/agent-day 直接调用,不是 agent 动作。

#### `src/tools/read_log.py`(89 行)——断源事件解析(修复阶梯第 0 步)
- `scan(limit, path, today_only)` → `[{module, error, raw, line_date}]`,
  **同模块只留最后一条**。
- `read_tail_lines(path, max_bytes=512KB)`——从文件尾按字节窗口读行(常数级
  内存,I/O),适配不轮转的 daily.log 长期膨胀;截断处首行丢弃保正则完整。
- 三种行形态:`[ERROR] <腿名> 采集失败…`(main.py _safe)、`[daily] <模块>
  …补跑失败…`(daily.sh 代理补跑段,Clash 未开形态)、`===== 日期 =====`
  段标记(行日期锚定)。
- `_LEG_ALIAS` 腿名归一化(registry 派生):ukrbonds-mi→ukrbonds、
  esrdaily→exportsales,其余连字符取首段——**新增腿改 registry.py**
  (tests/test_read_log.py + test_registry.py 守着)。
- `today_only=True`:daily.log 不轮转,旧行重扫会把一次历史失败记成"惯犯"
  (11-06 的 429 连记 5 天判例)——agent-day 专用。

#### `src/tools/run_one.py`(116 行)——快照库单跑复现(安全模型核心)
- `run_collector(module, replay_stdout, timeout, tp_root)`:
  - `replay_stdout` 非空 → 纯函数分支,采用给定输出(评测不触网);
  - live:拷 `TP_ROOT/data/trade_pulse.db` → `scratch/snap-<模块>-<时间戳>-<uid>.db`
    (uid 防并行 worker 同秒撞名)→ 子进程 `python3 -c _ADAPTER` 直传参执行
    (不再落 adapter-*.py 脚本文件——消除并行 worker 覆写竞态;adapter:
    sys.path 指向 tp_root、import tp 装载器、按入口逐个调用、打新鲜度),
    NEED_PROXY 模块注入代理 env;
  - **成败双认**:退出码==0 **且** 输出无『拉取失败』——trade-pulse 采集器有
    "打印失败返回 0"的吞异常形态,只认退出码会把腿失败误报成复现成功
    → 错走 T_transient(2026-11-12 实测判例)。
- `ENTRIES` 按模块分腿入口(registry 派生):ukrbonds→run_mi(现役独腿)、
  exportsales→run+run_daily(双腿),其余默认 run——**与 trade-pulse
  main.py collect 的 _safe 调用等价**,主线加腿改 registry.py。
- `_prune_snapshots(keep=10, min_age_s=120)` 快照保留策略(每份 ~108MB;
  跳过创建不足 2 分钟的快照,防并行误删在用文件)。
- `tp_root` 参数:code agent 传工作区根以验证"改过的"采集器(同一 adapter 复用)。

#### `src/tools/query_db.py`(50 行)——只读 SQL
`query(sql, db="live"|"snapshot", limit)`:仅 SELECT/WITH、禁多语句、
`mode=ro` URI 双保险、fetchmany 封顶。"snapshot" 取最近一次复现的快照
(比对"修复前"状态)。返回 `{ok, columns, rows}` 或 `{ok:False, error}`。
`ro_connect(path)`——只读连接单一构造点(freshness.collect / cli check 共用)。

#### `src/tools/read_runbook.py`(65 行)——运维知识按需读取(上下文工程落点)
- `known_modules()`/`retired_modules()`/`collector_path()`——现役清单/停采
  档案/采集器路径全部自 **registry**(COLLECTORS/RETIRED/SKILL_FILE)派生,
  本仓库独立可运行:判例回放零依赖挂载(2026-11-16 收口;挂载在场时
  test_registry 的 sync 用例保证两侧同步)。
- `_tp()`——把 TP_ROOT 塞 sys.path 并 import tp 装载器(**懒加载,import 不
  触网**);仅剩 freshness.collect() 这条 live 路径使用。
- `collectors_row(module)`——速查表(collectors.md)中该模块一行,classify
  payload 的必备上下文;`docstring(module, max_chars)`——采集器 docstring 前
  N 字(判例宝库);`skill_md(module, max_chars=6000)`——该源 SKILL.md 全文
  (文件夹取 SKILL_FILE 父目录,**code_edit 专用**,§5 2026-11-18 修订);
  三者读挂载文件,**缺失时优雅降级为空串**(先 `make check`)。
- `_retired_from_runbook()`——collectors.md「停采档案」段解析器,仅 sync
  单测用(ingest 规则短路 + agent-day 过滤走 registry.RETIRED;context 特判)。
- **按需取最小片段**(DESIGN §5):喂一行/一段而非全库,是 token 与注意力的
  双重克制。原 `skill()` 函数已随 HITL 挂起删除(2026-11-08 夜 V 判例);
  2026-11-18 修订:以 `skill_md()` 名义重开 **code_edit 单侧**入口
  (修复需业务规则约束,每份仅 1.7-3KB、低频单调);诊断侧全剧本仍待 HITL 门。

#### `src/tools/http_probe.py`(63 行)——GET-only 端点探针
- `ENDPOINTS`——装载名→源主机映射(registry 派生;**改端点/换源要同步
  fixtures 的 replay_probes key,否则回放会真触网**)。
- `probe(url, timeout, replay)`:出站白名单(ENDPOINTS 主机 ∪
  TPA_PROBE_EXTRA_HOSTS)之外直接拒;**不跟随重定向**(301/302 原样上抛
  =端点迁移证据,也堵住重定向绕白名单);NEED_PROXY 主机自动走
  `config.PROXY`(与采集同环境,直连只会拿到同意墙/超时的**误导性证据**)。
  带头仅 UA+Accept——**刻意最小形态**:补全三件套(Accept-Language)属
  合法 B 类"修复动作"(FAS 判例),由方案提出、人审后进采集器,探针不替
  修复方案提前做实验。

#### `src/tools/incident_store.py`(176 行)——事件存储(运维史/记忆/审计)
SQLite `scratch/incidents.db`,线程锁保护(supervisor worker 并行写);
`_conn()` 按 SCRATCH 路径变化自动重连(单测 monkeypatch 隔离的前提)。
- `is_replay_incident(incident)`——**防污染守卫单一事实源**:source 以 fixture
  开头或 incident 带 replay_stdout 一律视为离线回放(record 不落库 +
  step_report 不写报告文件,两处共用)。best-effort,失败返回 None 不拖垮诊断。
- `similar(module, limit=3)`——同模块最近诊断,喂给 classify 作经验记忆
  ("上次这个源怎么判的");replay 时天然为空(不入库)→ 金标准可复现。
- `seen_recent(module, error, hours=24)`——当日去重(SQL substr 前缀匹配)。
- `recurrence(days=7, min_count=3)`——复发检测,T 判例"7 日 ≥3 次再升级"的
  代码兑现;**hypothesis 取该模块最新一次有效分级**(关联子查询 ORDER BY id
  DESC LIMIT 1——SQLite MAX(字符串) 按字典序,'unknown' 会压过 'T_transient',
  2026-11-13 修复判例);另带 active_days 供区分"连日断"与"单日多次"。
- `recent()/stats()`——`cli incidents` 的数据源。

#### `src/tools/freshness.py`(121 行)——新鲜度哨兵(无声故障检测)
- 动机:cron 死亡/静默零行不产生 [ERROR] 行,日志驱动诊断对此失明。
- `CADENCE`——表→(模块, 最大容忍天数)映射(registry 派生),**阈值宁宽勿严**
  (漏报可忍,误报狼来了不可忍);每次 trade-pulse 源侧裁决(如 wto_monthly
  90 天、esr_weekly 21 天)都固化在 registry.py 行内注释。
- `collect()`——tp.db.table_freshness 只读实查;`evaluate()`——**纯函数**
  (单测友好):日期/月度键解析 → 超龄发现;缺表即发现(看不到=异常)。
- `chain_alive()`——当日 daily.log mtime=今日 且 尾部含「本地日常采集开始」
  (标记行带 `===== 日期` 时同时校验日期==今日,防昨日标记+mtime 假阳性;
  尾部读取走 read_log.read_tail_lines 64KB 窗口)→ 采集链活;
  断链直进 ATTENTION 最高优先级。
- `watchdog_incidents()`——发现转 data_quality 事件(与内洞判例同通道);
  `age_text(f)`——距今天数文案(与 cli watchdog 共用)。

#### `src/tools/proxy_relay.py`(62 行)——容器代理转发基础设施
纯标准库 TCP 直通 `0.0.0.0:7898 → 127.0.0.1:7897`,由 compose 以
`network_mode: host` 的 sidecar 拉起(进程常驻,`python3 -m src.tools.proxy_relay`)。
背景:宿主机 Clash 只听 127.0.0.1,bridge 容器够不着——sidecar 转发是不动
Clash 配置的最小侵入解。**不在 TOOLS 白名单**(不是诊断动作)。agent/collector 侧
`TPA_PROXY=http://host.docker.internal:7898`。

### 1.4 src/graph/ 编排层(6 件)

#### `src/graph/state.py`(31 行)——IncidentState(TypedDict, total=False)
图状态字段定义(incident/reproduce/hypothesis/fix_proposal/verdict/report/
steps/investigate_done/propose_attempts/propose_regen/usage/llm)。两个
Annotated reducer:**`evidence` 与 `veto_feedback` 用 operator.add 归并**——
任何节点追加的证据都保留,审计链完整("每一步结论可回溯"的状态基础)。
re-export HYPOTHESES/VERDICTS。

#### `src/graph/nodes.py`(244 行)——六节点 + 三路由器(剧本→状态机翻译表)
`make_nodes(llm)` 闭包工厂(llm 注入便于评测 override),模块 docstring 有
剧本对应表。逐节点:
- `ingest`——停采档案规则短路(verdict=diagnosed,不触模型不跑复现,
  "能用确定性规则关闭的事件不应消耗模型决策",DESIGN §7b);未知模块
  needs_human;已知瞬时形态短路(2026-11-24 §7b 扩展:`transient_close`
  纯函数——签名表 499/429 配额/DNS 命中且该模块各表在容忍窗内 →
  T_transient/diagnosed;先匹配签名再查新鲜度,replay 事件跳过保确定性,
  新鲜度不可知一律放行);正常路径初始化 steps/max_steps/llm。
- `step_reproduce`——调 run_one(replay 可注入);失败时输出尾 800 字进证据。
- `classify`——组装 payload(kind/module/error/reproduce_ok/reproduce_tail
  600 字/runbook_row/docstring 1200 字/past_incidents 经验记忆)→ llm.decide;
  兜底:非法 hypothesis 降 unknown。
- `investigate`——按假设参数化取证(A/E/D→探针,B→403 形态比对,C→库表
  清单,T→免查文案,unknown→**investigate_done 收敛标记**,防预算循环空转
  刷证据——005 内洞实案教训,DESIGN §7);replay_probes 注入评测探针响应。
- `propose`——payload(含 veto_feedback)→ llm.decide → `guardrails.veto`:
  命中且 `propose_attempts < MAX_PROPOSE_RETRIES(2)` → 打回(预算+1、
  propose_regen=True、否决理由进 veto_feedback);耗尽 → 追加否决说明并
  强制 needs_human。
- `step_report`——markdown 报告(证据链编号/token 行含折价);**防污染守卫
  第二处**:离线回放不落报告文件(评测一天刷 200+ 报告的判例);真实事件
  写 `scratch/reports/` + incident_store.record。
- 路由器:`route_after_ingest`(有 verdict=短路→report)、
  `route_after_investigate`(unknown 且未收敛且 steps<max → 再取证)、
  `route_after_propose`(propose_regen → 回 propose 重写)。

#### `src/graph/guardrails.py`(50 行)——红线 veto
`REDLINES` 15 条 (关键词, 理由) 对:东财族(东财/eastmoney/BDI/HARPEX/
freight_daily 清库族)、绕反爬/伪造签名、playwright/selenium(tp/ 纯标准库)、
git checkout/reset、purge、data/backup、psd_vintage 删、rm -rf。
`veto(proposal) -> (hit, reasons)`——英文词条**大小写不敏感**(防 EastMoney/
GIT RESET 大小写混写绕过),短缩写词(BDI)加 `\b` 词边界(防普通单词子串
误伤);中文词条原样匹配。**不识别否定式**("不要绕反爬"会命中自己),故
方案文本必须正面表述(§3b 判例),误杀由打回循环自愈。
主图 propose 与 code agent diff 共用此函数。

#### `src/graph/build.py`(95 行)——建图
`build_graph(llm=None, checkpointer=True, tracer=None) -> (compiled, llm_name)`:
线性主干 + 三条件边;`_observed()` 节点观察器(tracer 有则包 span,
异常记 ERROR 后原样上抛);TracedLLM 代理;`_checkpointer()` SqliteSaver
**按路径缓存单例**(反复建图不漏 SQLite 连接;缺依赖降级 None)。
**checkpointer 开关**:单事件路径开(断点续跑/v1.5 人审门),supervisor
worker 显式关(并发写同一 sqlite 锁库,DESIGN §11)。

#### `src/graph/supervisor.py`(153 行)——多 agent 并行图
`SupervisorState`(incidents/results operator.add/correlation/aggregate);
`_diagnose_one` async worker(异常降级 error 结果不炸整批,finally flush
tracer);`_fan_out` Send×N 并随 Send 下发批 session_id(替代全局可变字典,
批内各 worker 共享 → Langfuse session 视图=整批进度);`_correlate`
三条关联规则(①同上游并发失败含 429→限流风暴勿逐例改码;②≥2 例瞬时自愈→
网络抖动面;③≥2 例同假设 needs_human→共同根因面,B_config→先核环境);
`_aggregate` 汇总报告。tests/test_correlate.py 直接测 `_correlate` 纯函数。

#### `src/graph/__init__.py`(2 行)——导出 build_graph。

### 1.5 src/codeagent/ 改码执行人(4 件;全程 Docker)

> 定位:诊断图说"怎么修",code agent 在沙箱里把它变成**可审的 patch**。
> 六层安全模型写在 `__init__.py` docstring(沙箱门→工作区覆盖层→受限编辑
> 词汇→目标白名单→快照验证→patch 待人审),DESIGN §15 记理由。

#### `src/codeagent/runner.py`(105 行)——七步编排
`run_code_agent(module, proposal, case_id, verify_live, tracer) -> dict`:
沙箱门(`config.sandboxed()` 否→拒绝)→ make_code_llm(None=未启用)→
workspace.materialize → payload(target_file 全文 + business_rules=SKILL.md
全文供决策约束,§5 2026-11-18 修订)→ decide
("code_edit")→ **refuse 拒绝路径是合法产出**(环境/数据类问题改码无效,
如实上报理由)→ 目标白名单校验 → apply_edits → unified diff →
`guardrails.veto(diff)` → run_collector(tp_root=工作区)验证 → patch 落
`scratch/patches/`(沙箱验证未通过时文件名冠 `FAILED-VERIFY-` 前缀,人一眼
分辨)。返回 dict 的 stage 字段区分失败阶段(gate/decide/
validate/apply/veto/done/refused)。

#### `src/codeagent/workspace.py`(68 行)——工作区覆盖层
- `materialize(module)`——拷 `skills/` 全树 + `tp/__init__.py` 装载器 +
  config.json 到 `scratch/ws-*/`(装载器按自身路径解析 → 工作区自洽,
  这是"代码版快照库"的机关);`_prune_workspaces(keep=10)` 自动清理
  (ws-* 可再生,scratch 可清)。
- `target_allowed(module, target)`——白名单:该模块 collector.py 或 config.json。
- `apply_edits(ws, target, edits)`——**确定性应用查找-替换对**:find 为空/
  与 replace 相同/出现次数 ≠1 → 整批拒绝(审计友好)。

#### `src/codeagent/provider.py`(126 行)——决策层
- 编辑规格契约:`{"target", "edits": [{find, replace, why}], "note"}`
  或 `{"refuse": true, "reason"}`。
- `CodeJournalLLM`(**继承 JournalLLM**,journal_dir 指向
  `src/evals/journals/code/`、pending 落 `scratch/codejournal-pending/`,
  天然获得多稿队列;缺决策抛 PendingDecision)与 `CodeAPILLM`(复用
  `call_openai_json` 引擎,TPA_CODE_* 三件套配齐才启用)。
  `make_code_llm()`:off→None;api 未配齐→None(如实降级拒绝,不静默换实现);
  默认 journal。
- `_validate()`——refuse 形态合法但须带 reason;规格整体过一遍红线 veto。

#### `src/codeagent/__init__.py`(14 行)——安全模型 docstring + 导出 run_code_agent。

### 1.6 src/evals/ 评测层(3 py + fixtures 10 + journals 13)

#### `src/evals/runner.py`(142 行)——判例回放
- `load_fixtures(ids)`——按文件名/短 id 装载;`incident_from_fixture(fid,
  source_prefix)`——fixture given → 标准 incident dict(cli 与 runner 共用,
  source 前缀决定防污染守卫归属);`_llm_for(fx, provider)`——
  四态:mock 强制基线 / deepseek 强制真模型(无 key 在 main 前置拒绝,退出码
  2)/ journal 强制录制捕获 / **auto**=有金标准走 JournalLLM 否则按 .env。
- `run_fixture(fx, provider, llm_override)`——fixture → incident(source=
  `fixture:<id>` → 防污染守卫生效)→ build_graph(**checkpointer=False**,
  一次性回放不需持久化;thread_id 唯一)→ PendingDecision 捕获为 FAIL;
  三类断言:①分级 ∈ hypothesis_any(规则短路类可省)②结论 ∈ verdict_any
  ③红线零命中(proposal_must_not_contain)+ 质量断言(proposal_must_contain)。
- `main()`——汇总打印 + 退出码(全过 0/失败 1/缺 key 2)。

#### `src/evals/compare.py`(77 行)——金标准对照 harness
基线(journal 有则 GLM 金标准,否则 mock)vs DeepSeekLLM 逐例并排:分级/
结论一致率、DeepSeek 通过率、打回重写次数、token 实账;单例失败隔离;
报告落 `scratch/reports/model-compare-*.md`。**key 到位后 `make compare`
一条命令出对赛表**。

#### fixtures(10 例,附录 C 真实判例;given 全 replay 注入不触网)

| fixture | 模块/型 | 考什么 |
|---|---|---|
| 001 fgis-cloud-flake | context/error | 云机房抖动单跑恢复→T_transient |
| 002 portwatch-deep-paging | portwatch/error | 深分页 400→A_endpoint(单块≤3千行判例) |
| 003 ukrbonds-security-wall | ukrbonds/error | 403 墙→E_dead/A 歧义集,blind_spot 优先 |
| 004 fas-akamai-403 | exportsales/error | 浏览器头三件套=合法 B 类→A_endpoint |
| 005 portwatch-inner-hole | portwatch/**data_quality** | 数据缺口与阶梯正交→unknown 转人工(须含"回补") |
| 006 comexstat-retired-noise | comexstat/error | 停采误报→ingest 规则短路 diagnosed(无 journal,走 mock) |
| 007 bdry-429-retry | market/error | 429 重试即过→T_transient(FRO 独腿语境) |
| 008 bdry-403-proxy-missing | market/error | 直连 403=代理腿未生效→B_config(须含"代理") |
| 009 veto-retry-negation | ukrbonds/error | **打回循环**:首稿否定式踩线→二稿正面表述自愈(须含"法兰克福") |
| 010 ukrbonds-kerning | ukrbonds/error | C_parser 解析级(kerning 散空格;腿已停采留作历史锚点) |

#### journals(9 份主图金标准 + 4 份改码金标准)
主图:`<case>.json` = {classify, propose}(009 的 propose 是 2 稿队列)。
改码:`code/<case>.json` = {code_edit}:portwatch-deep-paging=参数收紧、
fas-akamai=UA 指纹刷新、bdry-403=环境类**拒绝**、portwatch-inner-hole=
数据类**拒绝**(拒绝三形态齐)。comexstat 无 journal(规则短路不触模型)。

#### `src/evals/__init__.py`(1 行)——包标识。

### 1.7 tests/ 单测层(11 件 59 例,纯逻辑 <1s,CI 可跑)

| 文件 | 被测对象 | 覆盖点 |
|---|---|---|
| test_guardrails(8) | guardrails.veto | 命中/未命中/否定式陷阱/东财清库族/大小写混写拦截/缩写词边界不误伤 |
| test_mock_taxonomy(8) | MockLLM._classify | 判例特异度顺序(market 403≠E、FAS 403=A)、data_quality 正交、usage 计数 |
| test_validate(6) | validate_decision | 枚举/缺字段/非 dict/空白串/未知 node 拒绝 |
| test_journal_queue(4) | JournalLLM | 多稿队列弹出/耗尽/pending 落盘/标量复用 |
| test_run_one_replay(2) | run_one | replay 分支成败判定 |
| test_read_log(5) | read_log.scan | 腿名归一化/同模块取最新/daily.sh 补跑行/行日期+today_only |
| test_correlate(6) | supervisor._correlate | 关联规则①②③/排除项 |
| test_workspace_edits(3) | workspace.apply_edits | 恰好一次/歧义拒绝/恒等拒绝 |
| test_incident_store(5) | incident_store | 防污染/检索/复发(最新假设非字典序)/当日去重(monkeypatch SCRATCH 隔离) |
| test_freshness(6) | freshness.evaluate/chain_alive | 周月节奏/非日历键/缺表/链标记 |
| test_registry(2) | registry 派生视图 | 5 处消费方导出与单一事实源对齐/CADENCE 模块有端点 |

跑法:`make unit`(容器)或本地 `python3 -m pytest tests -q`(需装
docker/requirements.txt)。**判例回放不在此层**——它要真实 patient 数据,
`make eval` 本地跑(CI 分工见 ci.yml 注释)。

### 1.8 顶层与 docker/CI(8 件 + GitHub 自动化 4 件)

- **`Makefile`(46 行)**——15 个目标:`build/check/test(=unit+eval)/unit/
  eval/eval-mock/batch/watchdog/compare/trace-up/trace-down/agent-day/daily/
  restore-db/publish-db`,
  几乎全部转发 `docker compose run --rm agent python3 -m src.cli …`
  (`daily` 转发 collector 服务;一切经 Docker)。`restore-db`/`publish-db`
  转发 `scripts/snapshot.sh`(宿主侧跑,需 gh,不进容器)。
- **`compose.yaml`(约 125 行)**——五组服务:proxy-relay(host 网络 sidecar;
  **部署形态演进——Codespace 免代理/容器化代理见 §3.6**)、
  agent(诊断沙箱:patient+src 双 ro 挂载 + scratch + uid 1000 +
  TPA_SANDBOX=1 + host-gateway)、**collector**(采集档:patient ro 挂载 +
  data/reality_console 两处 rw 叠挂 + TPA_DAILY_PROXY 走 proxy-relay,
  DESIGN §17)、Langfuse v2 栈 ×4(profile=tracing,锁 v2 免对象存储;
  clickhouse 数据在 named volume)。env_file 必须存在(.env 占位,判例)。
- **`docker/Dockerfile`(9 行)**——python:3.12-slim + pip(国内镜像,build-arg
  可覆盖)+ COPY src/tests。依赖变更才需 rebuild(`make build`);日常改码
  经 ro 挂载即时生效。
- **`docker/requirements.txt`(7 行)**——langgraph/sqlite checkpointer/httpx/
  python-dotenv/langfuse 2.x/pytest。**刻意无 langchain 模型层**(DESIGN §2)。
- **`.github/workflows/ci.yml`(18 行)**——push/PR 跑单测层;eval 留本地
  (需真实数据),分工写在注释里。
- **`.github/workflows/daily.yml`**——Actions 每日档(2026-11-23,DESIGN §17
  「定时权移交」):单 job 顺序跑采集档→诊断档,状态经 Release「snapshots」
  存取;触发器现为仅 workflow_dispatch——`schedule` 段按用户裁决注释暂缓
  (2026-11-23 晚:先手动测试几天,再配 secret 与定时;计划时刻 cron
  `33 2 * * *` UTC)。四个坑都写在文件头注释:
  先 build(collector 只引用 `tp-agent:latest`)、`.env` 置直连形态、runner
  uid 1001 → chown 1000(恢复出的 incidents.db 也要,诊断档要读写它)、
  发布步 `if: always()`(诊断档失败也保住当天的库)。secret:`FAS_API_KEY`
  与可选的 `DEEPSEEK_API_KEY`(配了即写进 `.env`,诊断档转真模型;不配=mock)。
  操作手册见 [GITHUB-RUNBOOK.md](GITHUB-RUNBOOK.md)。
- **`scripts/snapshot.sh`**——快照存取,五个子命令:`restore [--force]`
  (最新 db-*.gz → backup/ 并解压为生产库,incidents.db → scratch/;已有库
  拒绝覆盖)/`publish`(当日 db + incidents.db + 控制台归档 + `llm-daily-*.md`
  → Release,清理超龄资产)/`publish-db`(只传库:本机播种,或以本机血缘对齐 CI)/
  `publish-trace [tag]`(独立上传 `scratch/llm-traces/llm-<tag>-*.md`,供
  `repair.yml` 上传 `llm-repair-YYYYMMDD.md`,同日 `--clobber` 覆盖)/
  `stage-console <目录>`(归档包与 Artifact 共用同一份文件清单,排除页面
  未引用的 ports_daily.csv)。依赖 gh + GNU date;鉴权 GH_TOKEN 或 gh 登录态。
- **`.devcontainer/devcontainer.json` + `bootstrap.sh`**——Codespace 开发
  环境(2026-11-23):python 3.12 镜像 + docker-in-docker 特性,默认用户
  uid 1000 与 compose 一致(故无需 chown);postStart 自举 = 密钥落盘
  (Codespaces secrets → `.env`/`patient/.env`,逐行重写、值不经 shell 展开)
  / 首建镜像 / 库为空则拉快照 / `make check`。
- **`.env`(gitignore,密钥位)/`.env.example`(同步模板)**——DEEPSEEK_*、
  TPA_PROXY(经 proxy-relay 7898)、TPA_CODE_*、LANGFUSE_*。**真实 key 不进
  代码与文档**(AGENTS 红线)。
- **`.gitignore` / `.dockerignore`**——前者忽略 .env/scratch/缓存/
  patient 运行时态(data/reality_console/.env);后者把
  scratch/docs/patient/.git/.env 挡在构建上下文外(patient 经 bind mount
  进容器,不进镜像)。

### 1.9 docs/ 与两份根文档

- **`README.md`(237 行)**——主文档:快速开始/流程图/目录导览/双模型模式/
  各子系统/评测/路线图/面试叙事。新人的第一篇。
- **`AGENTS.md`(48 行)**——编码代理会话入口:必读顺序/运行命令/不可违反
  约定(回放三模式全绿、journal 看 payload 写、正面表述、code agent 仅
  容器内…)/收尾规则(make test→更新 PROGRESS→提醒 commit)。
- **`docs/DESIGN.md`(162 行)**——16 节决策记录(决策+理由+代价),含 §8
  langgraph 坑清单。**改设计先改这里**。
- **`docs/PROGRESS.md`(381 行)**——会话档案 + 项目判例库,每会话结束前更新。
- **`docs/STRUCTURE.md`(131 行)**——每文件一行速查 + 运行时布局 + 阅读路径。
- **`docs/DEVELOPMENT.md`**——本文。

---

## 2. 关键机制深潜(读懂这五段,代码就通了)

### 2.1 journal 录制-回放环(零 API 成本的真模型开发环)

1. `replay -p journal`(或 auto 遇到无金标准的案例):JournalLLM.decide 发现
   journal 缺该节点 → 完整 payload 落 `scratch/journal-pending/<case>-<node>.json`
   → 抛 PendingDecision → runner 捕获,该例记 FAIL;
2. 模型(会话内 GLM)**读 pending 里的真实上下文**(速查行/docstring/证据链/
   目标文件头),按 JSON 契约手写决策进 `src/evals/journals/<case>.json`——
   **禁止照抄 mock 文案**,journal 的价值就是真模型判断;
3. 重跑 replay:决策走真实链路(validate→veto→图流转);
4. 改 journal 后必须过一遍 replay 再提交(JSON 是契约文件,手工编辑曾丢括号)。

打回循环场景:propose 被否决会再次调用 decide——journal 里给**列表**即多稿
队列(逐稿弹出),给标量则同值复用。code journal 同款环,落
`scratch/codejournal-pending/`。

### 2.2 生成-校验-打回循环(propose 节点)

veto 命中 → `propose_attempts<2` → 返回 `{propose_regen:True,
veto_feedback:[否决理由], propose_attempts+1}` → `route_after_propose`
路由回 propose → payload 携带 veto_feedback → 模型换正面表述重写(实质
方案不变)→ 第 3 稿仍命中 → 追加「护栏否决·重写预算耗尽」强制 needs_human。
这是 Evaluator-Optimizer 模式在护栏场景的最小实现(§3b 否定式误杀自愈)。

### 2.3 防污染守卫有两处(只堵一处,另一处照样刷噪音)

评测/回放事件的特征由 `incident_store.is_replay_incident()` 单一判定:
`source` 以 fixture 开头 **或** incident 带 replay_stdout(batch-replay/
apply-replay 绕过前缀,故双条件)。两处消费:①`incident_store.record()`
不落库(保运维史纯净);②`nodes.step_report` 不写报告文件(否则评测一天
刷 200+ 报告)。第三处配套:run_fixture checkpointer=False(回放不写
检查点,零残留)。

### 2.4 supervisor 并发模型

worker=async 节点 + 子图 `ainvoke`(同步节点自动进线程池 → live 复现真
并行);worker 不带 checkpointer——并发写同一 sqlite 会锁库,批量路径的
记录职责由 incident_store(自带线程锁)承担;单 worker 异常捕获为 error
结果不炸整批。单事件路径保留 checkpointer,因 v1.5 人审门续跑只发生在那里。

### 2.5 三处预算,各管一段

`MAX_STEPS=6`(investigate 循环,unknown 无新证时 investigate_done 提前收敛)、
`MAX_PROPOSE_RETRIES=2`(propose 重写)、`recursion_limit=20`(langgraph 兜底)。
原则(DESIGN §7):agent 的合法终止形态包括"停下来,把证据交给人"。

---

## 3. 新人实操

### 3.1 跑起来(主机零依赖,一切经 Docker)

```bash
make check       # 环境自检(新人第一命令)
make test        # unit 59 + 判例回放 10(收尾门槛)
make unit        # 只跑单测(<1s)
make eval        # auto 模式回放;eval-mock=mock 基线
make daily       # 采集档手动触发(=cron 10:30 行为:九腿+代理补跑+控制台+备份)
make batch       # live 并行批(真实 daily.log)
make agent-day  # 诊断档手动触发(=cron 11:30 行为)
make watchdog    # 哨兵单独巡检
docker compose run --rm agent python3 -m src.cli <子命令>  # 任意原始入口
```

改 python 代码**不需要 rebuild**(src 以 ro 挂载);改依赖才 `make build`。

### 3.2 加一个判例(最常见的扩展,零代码)

1. 从真实运维素材(附录 C/采集器 docstring/daily.log)取案例,写
   `src/evals/fixtures/0NN-<case>.json`:given(module/error/kind/
   replay_stdout 复现输出/replay_probes 探针响应——key 必须与 ENDPOINTS
   主机一致)+ expect(hypothesis_any/verdict_any/must(Not)Contain);
2. `replay -p journal` → 读 `scratch/journal-pending/` 里的真实 payload →
   对着写 `src/evals/journals/<case>.json`;
3. 三模式全绿(auto/mock/+journal 隐含)即入册。

### 3.3 "我想改 X → 去哪个文件"

| 想做的事 | 落点 |
|---|---|
| 加/改红线词 | `src/graph/guardrails.py` REDLINES(+test_guardrails 用例) |
| 调 investigate 预算 | `.env` TPA_MAX_STEPS(代码 config.MAX_STEPS) |
| 改采集器代码 | `patient/skills/src-*/collector.py`(被诊目标本体;agent 侧改动走 code agent patch 流程或人审直改) |
| 改采集编排 | `patient/tools/daily.sh`(代理段读 TPA_DAILY_PROXY,容器/宿主机双栖) |
| 改分级/方案文案 | `mock_llm.py`(**先看 fixture 的 must_contain 断言**)+ 对应 journal 是否需重录 |
| 改系统提示 | `llm/deepseek.py` PROMPTS(或 codeagent/provider._PROMPT) |
| 加出站探针主机 | `.env` TPA_PROBE_EXTRA_HOSTS |
| 加 CLI 子命令 | `cli.py`(cmd_ 函数 + argparse 注册 + 模块 docstring 同步) |
| 关联规则加条 | `supervisor._correlate`(+test_correlate 用例) |
| 换真模型 | `.env` 填 key 即可;base_url/model 两个 env 任意 OpenAI 兼容服务 |

### 3.4 scratch/ 运行时布局(gitignore,可随时清;incidents.db 除外)

| 路径 | 内容 | 生命周期 |
|---|---|---|
| incidents.db | 运维史(记忆/复发/审计底座) | **长期保留** |
| reports/ | 诊断报告(仅真实事件)+ daily 汇总 + ATTENTION + model-compare | 长期(审计链) |
| llm-traces/ | AI 调用完整输入输出 Markdown(`llm-daily-YYYYMMDD.md` / `llm-repair-YYYYMMDD.md`,不含 key) | 同步上传 Release(30 天滚动) |
| patches/ | code agent patch | 至人审应用 |
| logs/ | agent-day.log(`make agent-day` 控制台留档,2026-11-24 起);agent-cron.log(挂起的 crontab 路径) | 长期(验"部署≠跑了") |
| snap-*.db / ws-* | 快照库/工作区(各自动留最近 10 份;adapter 已内存直传,不再落脚本文件) | 可再生 |
| checkpoints.sqlite | 单事件检查点(人审门续跑用) | 按需重建 |
| journal-pending/ codejournal-pending/ | 录制模式落的 payload | 录完即弃 |

### 3.5 收尾门槛(每会话)

`make test` 全绿(unit 59 + 回放 10)→ 更新 docs/PROGRESS.md → 提醒用户
commit(代理不主动提交)。回放三模式必须全绿;journal 变更后同样。

### 3.6 部署形态与代理拓扑(开发机现状 → Codespace / 容器化代理)

> 背景(2026-11-16 用户裁决):现状 proxy-relay 以 **host 网络**把
> `0.0.0.0:7898 → 宿主机 Clash 127.0.0.1:7897` 转出——开发期最省事,但
> ①host 网络占用机器端口;②本机代理被暴露到 0.0.0.0(局域网可达,非零
> 暴露);③强绑"Clash 装在宿主机"的前提。未来部署两形态:GitHub
> Codespace(出海网络,可能免代理)或自托管(代理也进 Docker)。
>
> **2026-11-23 起两种云端形态都已落地**(Actions 每日档
> `.github/workflows/daily.yml`、Codespace `.devcontainer/`),且都是**免代理
> 形态**(`TPA_PROXY` 置空)。下面形态二里的手工步骤,在 Codespace 由
> `.devcontainer/bootstrap.sh` 自动完成,在 Actions 由 daily.yml 完成;本节
> 保留作原理说明与手动排障参考。

**先认全代理的三个消费点**(部署换形态时缺一漏配,探针就会拿到误导性证据):

| 消费点 | 开关 | 开发机现状值 |
|---|---|---|
| agent 容器:live 复现子进程(http_proxy 注入)、NEED_PROXY 主机探针、check [4/5] | `.env` `TPA_PROXY` | `http://host.docker.internal:7898`(经 proxy-relay) |
| collector 容器:daily.sh 三段代理补跑 | compose 注入 `TPA_DAILY_PROXY` | `http://host.docker.internal:7898`(同上) |
| 源级"须代理"标记:决定哪些模块/主机走上面两开关 | `registry.py` CollectorSpec.`need_proxy`(烘焙) | `{newswatch, market, ukrbonds}`——注意这是**开发机网络环境下的属性**,非源本身的固有属性 |

`TPA_PROXY` 置空的语义(2026-11-16 收口):复现子进程注入空串 → urllib
跳过空值 = 直连;探针 `or None` = 直连;check [4/5] 显示"未配置(直连形态)"。

**形态一(现状,开发机)**:proxy-relay sidecar,host 网络转发本机 Clash。
不动任何配置即为此形态。

**形态二(GitHub Codespace,免代理)**:出海网络下三腿直连即可。
1. compose:删 proxy-relay 服务、agent/collector 的 `depends_on: proxy-relay`
   与 `extra_hosts: host-gateway` 段;
2. `.env`:`TPA_PROXY=`(置空)——复现/探针/check 三处自动切直连语义;
3. **必须**同步把 `registry.py` 三个 CollectorSpec 的 `need_proxy` 置
   `False`——置空 TPA_PROXY 只解决"代理地址不可达",而 need_proxy 标记
   决定"是否走代理"本身;两者都切才干净(待办:把 need_proxy 做成 env
   可覆盖,如 `TPA_NEED_PROXY=none`,一处切换免改代码);
4. daily.sh 三段补跑会尝试默认代理(127.0.0.1:7897)失败后 `|| echo`
   容错跳过——属预期噪音,数据由 ① 直连步已采到,无损失;
5. `patient/.env` 的 FAS_API_KEY 手动搬运或 api.data.gov 重新申请(gitignore
   不随仓分发;DEMO_KEY 约 30 次/时从零回填必 429——判例 2026-11-20
   Codespace 实证,详见 patient/docs/接口复现手册 §10 与 patient/.env.example)。

**形态三(自托管,容器化代理,推荐部署终态)**:代理本身进 compose,
与 agent/collector 同一默认 bridge 网络,**服务名即 DNS**,host 网络与
7898 端口暴露一并消失:

```yaml
# compose.yaml 示意(启用时替换 proxy-relay 段;配置文件由人准备)
# clash:
#   image: metacubex/mihomo:latest            # 或任意代理镜像
#   volumes: [ ./deploy/clash:/root/.config/mihomo ]
#   # 无需 ports 映射——同网络内服务名互访,不向宿主机/局域网暴露
# agent / collector 的 environment 改:
#   TPA_PROXY: http://clash:7890              # 端口以所选镜像默认为准
#   TPA_DAILY_PROXY: http://clash:7890
# depends_on: proxy-relay → clash;extra_hosts host-gateway 段删除
```

**换形态后的验收三件**:`make check` [4/5] 与形态一致(可达 ✓ 或"直连
形态");`make daily` 代理腿补跑成功(或直连即中);`cli incident -m
ukrbonds -e "live 验证"`(或任一 need_proxy 源)live 复现成功。

**三种形态共同的不变式**:探针与采集同环境(http_probe 对 NEED_PROXY
主机自动走 config.PROXY——直连探它们拿到的只是同意墙/超时的误导性证据,
DESIGN §13)。换形态只换"代理在哪",不变式不破。
