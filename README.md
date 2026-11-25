# tp-agent —— trade-pulse 的 agent 化升级(断源自愈)

把 trade-pulse(粮食+海运贸易观测系统)的**断源排障剧本**
(`skills/tp-collect/SKILL.md`,人照着执行的五步流程)改造成 LangGraph 状态机:
日志里的采集失败事件进来,结构化诊断报告(根因假设/证据链/修复方案/结论)出去。

**完全自含(2026-11-16 继任落地)**:被诊目标随迁本仓 `patient/` 子树
(trade-pulse 的采集器 skills 全树 + tp 装载器 + config.json + 采集编排
daily.sh/catchup.sh + 判例档案 docs),**每日采集职责亦由本仓接管**
(compose `collector` 服务,`make daily`);`../trade-pulse` 仓库删除后
诊断与采集一切照常。patient 仍以 ro 挂载进 agent 容器(容器路径沿用
`/srv/trade-pulse`,消费方代码零改动),agent 与被诊目标的边界、安全
模型四层均不变——继任决策与切换日清单见 [docs/DESIGN.md](docs/DESIGN.md) §17。

**v1 是诊断-only**:agent 只读不写——一切代码/config 修复都以提案形式产出,
由人审执行。自主性按风险等级逐级释放(v1.5 计划),这是本项目的核心设计立场,
详见 [docs/DESIGN.md](docs/DESIGN.md)。

## 快速开始(容器内,主机零污染)

常用入口已 Makefile 化(`make test / batch / agent-day / trace-up`),
以下为等价的原始命令:

```bash
cd tp-agent
docker compose run --rm agent python3 -m src.cli check     # 环境自检(挂载/数据库/写权限/代理/模型)
docker compose run --rm agent python3 -m src.cli replay    # 判例回放评测(10 例全绿)
docker compose run --rm agent python3 -m src.cli scan      # 扫描真实 daily.log 断源
docker compose run --rm agent python3 -m src.cli tools     # 工具白名单(护栏自证)
# 手工事件入图(离线 replay,不触网):
docker compose run --rm agent python3 -m src.cli incident -m portwatch \
    -e "HTTPError: 400 Bad Request" --replay-fixture portwatch-deep-paging
# live 事件(真实采集器跑快照库,生产库零接触):
docker compose run --rm agent python3 -m src.cli incident -m ukrbonds -e "夜间采集失败"
# supervisor 并行批(多事件 fan-out + 跨事件关联;live 实测 3 事件 14s):
docker compose run --rm agent python3 -m src.cli batch --from-scan
docker compose run --rm agent python3 -m src.cli batch --replay portwatch-deep-paging,bdry-429-retry
docker compose run --rm agent python3 -m src.cli incidents  # 诊断历史(事件存储)
```

**新机器部署三件事**(clone 后、`make check` 前):①`cp .env.example .env`
(agent 侧配置位);②`cp patient/.env.example patient/.env` 并填 `FAS_API_KEY`
(api.data.gov 免费注册——ESR 回填必配;gitignore 密钥不随仓分发,缺省回退
公共 DEMO_KEY 约 30 次/时仅够日常增量,从零回填必 429,判例 2026-11-20
Codespace);③免代理环境(如 Codespace)`TPA_PROXY=` 置空(直连形态)。

模型三模式(`.env` 与 `-p` 参数控制):**mock**(规则剧本,确定性基线)、
**glm5.3-journal**(决策日志回放——开发期"零 API 成本的真实模型"模式,见下)、
**deepseek**(填 key 即启)。判例回放默认 auto:有决策日志的 fixture 走 journal。

需代理的源(market/ukrbonds/newswatch)复现与探针经 **proxy-relay sidecar**:
宿主机 Clash 只监听 127.0.0.1,bridge 容器够不着——sidecar 以 host 网络把
`0.0.0.0:7898 → 127.0.0.1:7897`(`src/tools/proxy_relay.py`,纯标准库),
容器内 `TPA_PROXY=http://host.docker.internal:7898`,不动 Clash 配置。

## 一次诊断的完整流程(剧本 → 状态机的翻译)

以 portwatch 深分页 400 为例(附录 C 真实判例):

```
daily.log [ERROR] portwatch ...
  │
  ▼ ingest        定位断源:模块名合法性(装载器 tp._SOURCES 校验;停采档案误报规则短路)
  ▼ step_reproduce 单跑复现:快照库上跑 collector(主线库只读,物理不可写)
  ▼ classify      修复阶梯分级 T/A/B/C/D/E(LLM 决策点①;依据=速查表行+该源判例 docstring)
  ▼ investigate   分级定向取证:GET-only 探针打源主机(HTTP 200 → 排除端点迁移,指向请求形态)
  ▼ propose       起草修复方案(LLM 决策点②)→ 红线否决检查
  │                 └─ 命中且重写预算未尽 → 带否决理由打回本节点重写(生成-校验-打回循环,
  │                    否定式误杀自愈;预算耗尽才降级 needs_human)
  ▼ step_report   结案报告(markdown,证据链编号,落 scratch/reports/)
```

产出示例:`needs_human / A_endpoint`——"深分页 400 → 单块≤3千行/单港单查(判例)"，
改码需人审。瞬时故障(FGIS 云机房抖动)则自闭环 `diagnosed / T_transient`。

## 目录导览(按读码顺序)

| 文件 | 职责 | 读码要点 |
|---|---|---|
| `src/config.py` | .env/路径解析 | 容器内外路径自动回退,沙箱内外行为一致的前提 |
| `src/llm/provider.py` | 模型工厂 | 接口窄到 `decide(node, payload)`,Mock/DeepSeek 完全可互换 |
| `src/llm/mock_llm.py` | 规则剧本模型 | 修复阶梯+判例的代码化;也是评测基线 |
| `src/llm/deepseek.py` | 真实模型接入 | JSON 输出+逐决策点校验+3 次重试,不带病进下一节点 |
| `src/tools/` | 工具层(5 个) | **白名单即物理边界**:只读或快照写;purge/git/文件写/POST 不存在 |
| `src/tools/run_one.py` | 快照库复现 | 安全模型核心:拷快照→子进程跑 collector,主线零风险 |
| `src/graph/state.py` | IncidentState | `evidence` 用 reducer 归并——审计链完整 |
| `src/graph/nodes.py` | 六节点+路由器 | 每个节点对应剧本第 0~3 步,注释里有翻译表 |
| `src/graph/guardrails.py` | 红线否决 | AGENTS.md 的"约定红线"→ 代码强制 |
| `src/graph/build.py` | 建图 | 线性主干+两个条件边+SQLite checkpointer(断点续跑) |
| `src/graph/supervisor.py` | **supervisor 多agent图** | Send fan-out 并行 worker + 汇聚关联(同上游风暴/多源瞬时) |
| `src/tools/incident_store.py` | 事件存储 | 诊断历史落库可查询;离线回放防污染守卫 |
| `src/evals/` | 判例回放 | fixture(附录 C 真实案例)+ runner 三类断言;需真实 trade-pulse 数据,留本地跑 |

**配套文档**:[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)(**开发文档:逐文件
代码导览——关键符号/依赖关系/坑,新人入门首选**)、[docs/STRUCTURE.md](docs/STRUCTURE.md)
(结构手册:在册文件一行速查 + 运行时布局 + 阅读路径)、
[docs/DESIGN.md](docs/DESIGN.md)(16 节设计决策)、[docs/PROGRESS.md](docs/PROGRESS.md)
(会话档案+项目判例库)。

## 双层编排:单事件图 与 supervisor 批

单事件图(六节点)回答"这个断源怎么了";supervisor 图
(`src/graph/supervisor.py`)回答"这批断源之间有没有共同根因":
`START --Send×N--> diagnose_one(并行,各跑一张完整子图)--汇聚--> step_aggregate`。
worker 为 async 节点 + 子图 ainvoke,live 复现(网络阻塞)获得真并行——
实测 3 事件(含 2 个真实 ArcGIS 复现 + 快照拷贝)14.2s 完成。
关联规则(确定性代码,判例驱动):同上游主机并发失败(如 portwatch/tradenow
同源 ArcGIS 且含 429 → "上游限流风暴,勿逐例改码")、多源瞬时自愈(网络抖动面)。

## Code Agent:改码执行人(必须全程 Docker)

诊断图说"怎么修",code agent 在沙箱里把它变成**可审的 patch**:

```
诊断(needs_human 方案)→ ① 沙箱门(TPA_SANDBOX≠1 直接拒绝,宿主机无改码能力)
→ ② 工作区覆盖层(skills+tp装载器+config 拷进 scratch,代码版快照库)
→ ③ 受限编辑(GLM journal/api 只产"精确查找-替换"对,find 须恰好一次)
→ ④ diff + 红线 veto → ⑤ 沙箱验证(改过的采集器对数据快照跑,无回归)
→ ⑥ patch 落盘 scratch/patches/,人审后由人类应用于主线
```

实测:`apply --replay-fixture portwatch-deep-paging` 全链路 12s——海峡回填块
3→2 的编辑、unified diff、改后采集器 live 验证通过、patch 待审,主线零接触。
code journal 现役 3 例:portwatch 参数收紧、**FAS UA 指纹刷新**(看码后不做
"加头"无效功——头三件套已在位)、**BDRY 拒绝改码**(环境类问题 refuse 是
合法产出——agent 知道何时不该动手同样是能力)。
配置位 `.env`(TPA_CODE_AGENT=journal|api|off + TPA_CODE_* 预留);
开发阶段由 GLM 决策日志模拟(`src/evals/journals/code/`),接入真模型=填 key。
限制(诚实声明):沙箱验证证明"无回归",不证明"原 bug 已修"——后者需人审后
触发原失败场景(如 backfill 腿)复现验证。

## 自动化闭环:采集档 daily + 诊断档 agent-day

**开发机为手动档**(2026-11-16 用户裁决:每日开关机,cron 不可靠,四行
crontab 注释挂起;**定时权定于移交 GitHub Actions,目前手动测试中**,见下节):
手动流程
`make daily`(采集档,collector 容器内跑 patient/tools/daily.sh:九腿采集+
代理补跑+控制台重生成+备份)→ `make agent-day`(诊断档,扫描采集产出
的断源)。恢复定时后为 10:30 采集 → 11:30 诊断两条 cron 链(DESIGN §17):

```
扫描 daily.log 断源 → supervisor 并行批 → scratch/reports/daily-YYYYMMDD.md
汇总(断源/结论/关联/事件存储近况)→ 有 needs_human/blind_spot/worker异常时
另写 ATTENTION-YYYYMMDD.md(高优先级标记,人只需要瞄这个文件)
```

运维判例沿袭:agent-cron.log 有「日常档开始」标记行——**部署≠跑了**,
次日须验。worker 故障隔离:单事件崩溃降级为 error 结果,不炸整批;
快照库只保留最近 10 份(自动清理)。**新鲜度哨兵**(无声故障检测,附录 C
自动化断链判例的代码化):表级节奏巡查(10 现役表 vs collectors.md 节奏,
超龄→data_quality 事件进图)+ 采集链标记(mtime+「本地日常采集开始」行,
断链直进 ATTENTION 最高优先级);`make watchdog` 单独巡检。
**当日去重**:同模块同错误 24h 只诊断一次(daily.log 旧行不轮转,重复
诊断只会污染复发统计);**复发升级**(T 判例兑现):7 日内 ≥3 次的惯犯
写进 ATTENTION。**跨事件关联规则三条**:同上游并发失败(含 429=上游
限流风暴)、多源瞬时自愈(勿逐例)、同假设并发 needs_human(共同根因面
优先,B_config→环境)。

## 在 GitHub 上运行:Actions 每日档 + Codespace 开发环境

操作手册(一次性准备、每日巡检、排障、额度)见
[docs/GITHUB-RUNBOOK.md](docs/GITHUB-RUNBOOK.md);本节只讲机制。

2026-11-23 用户裁决:**定时权移交 GitHub Actions**(本地 crontab 四行继续
挂起,作回退)。同一套 compose 栈原样跑在两个 GitHub 环境里,分工如下。
当前为**私有试点期**(用户裁决"先跑通再开源"),控制台经 Artifact 下载;
**定时触发暂缓**(同日晚裁决:先手动测试几天,再配 secret 与定时)——
`daily.yml` 的 `schedule` 段注释着,目前只有手动触发。

| | GitHub Actions | Codespace |
|---|---|---|
| 用途 | 跑采集档 + 诊断档(现为手动触发,定时暂缓) | 交互开发/调试,`make` 命令与本机等价 |
| 生命周期 | 每个 job 一台全新 VM,跑完即焚 | 磁盘保留,闲置 30 分钟自动停机 |
| 状态 | 生产库/诊断史/控制台归档存 Release 资产 | 首次启动自动拉最新快照 |
| Docker | runner 自带 | devcontainer 加 docker-in-docker |

**每日档**([.github/workflows/daily.yml](.github/workflows/daily.yml))在
一个 job 里顺序跑,每次运行的流程相同(计划时刻 cron `33 2 * * *` UTC =
北京 10:33;恢复定时 = 取消 `schedule` 段的注释并推送 main):
构建镜像(缓存走 Actions cache,不推 GHCR)→ 写入配置(直连形态)→
`scripts/snapshot.sh restore`(拉最新快照)→ 修正属主 → `make daily` →
`make agent-day` → `scripts/snapshot.sh publish`(当日快照回传)→ 上传
Artifact → 诊断汇总写进步骤摘要。诊断档紧跟采集档,因为它读的是当天的
`daily.log` 与生产库。

**持久层** = 滚动 Release「snapshots」([scripts/snapshot.sh](scripts/snapshot.sh)
自动维护,勿手改):`db-YYYYMMDD.gz`(每日库快照,保留 30 天;最新一份含全部
历史,逐日份供控制台〇节对比与回滚)、`incidents.db`(诊断史:当日去重/
复发升级/经验记忆)、`console-YYYYMMDD.tar.gz`(控制台归档,不含页面未引用
的 `ports_daily.csv`)、`llm-daily-YYYYMMDD.md` / `llm-repair-YYYYMMDD.md`
(每次真实 AI 调用的完整输入输出 Markdown 记录,同日重跑覆盖、滚动保留 30 天,
不含 API key;无 AI 调用则跳过上传)。

```bash
# 本机的 gh 访问 github.com 须带代理(直连不通;git push 走 SSH 不受影响)
export HTTPS_PROXY=http://127.0.0.1:7897
make publish-db   # 本机当日 db-YYYYMMDD.gz 上传:首次播种 / 当天以本机血缘对齐 CI(需 gh auth login)
make restore-db   # 拉最新快照到本地(新机/Codespace 起步);覆盖已有库:make restore-db FORCE=1
```

**看结果**:Actions run 页面 → Artifacts 下载 `console-<日期>`(解压后浏览器
打开 `index.html`,保留 14 天)与 `reports-<日期>`(诊断报告,保留 30 天);
run 页面底部的步骤摘要直接显示当日诊断汇总;历史归档在 Releases「snapshots」。

**Codespace**:仓库已含 `.devcontainer/`(docker-in-docker 特性),从 GitHub
新建 Codespace 即可。每次启动自动跑 [bootstrap.sh](.devcontainer/bootstrap.sh):
`.env`/`patient/.env` 缺则按 example 生成(`TPA_PROXY` 置空=直连),Codespaces
secrets(`DEEPSEEK_API_KEY`/`TPA_CODE_API_KEY`/`FAS_API_KEY`)存在则同步进
文件,首次构建镜像,生产库为空则拉快照,最后 `make check`。控制台本地伺服
端口 8642 已配置转发。

**需要配的 secrets**(Actions 与 Codespaces 是两套,各配一份):Actions 侧
`FAS_API_KEY`(不配则回退 DEMO_KEY,仅够日常增量)、可选 `DEEPSEEK_API_KEY`
(配了诊断档即用真模型 `glm-5.3-flash`;不配=mock 规则剧本)与 `TPA_CODE_API_KEY`
(修复档 `repair.yml` 用);Codespaces 侧同名按需另配。

**启用步骤**:① 播种首个快照(已完成);② 提交并推送(已完成);
③ Actions 页手动 Run workflow 测试,逐项核对日志;④ 配好 secret 后恢复
`daily.yml` 的 `schedule` 段并推送 main,定时生效(`schedule` 只在默认分支生效)。

**云端与开发机的三点差异**:① Actions runner 用户 uid 是 1001,而 compose
容器用户固定 `1000:1000`——workflow 在跑之前把容器要写的目录 chown 给 1000
(`patient/data/logs` 除外:`make daily` 的 `tee` 在宿主侧写日志);Codespace
默认用户就是 uid 1000,无此事。② 容器内时钟为 UTC:日志时间戳差 8 小时,
日期不受影响。③ 本机与 CI 各跑 `make daily` 是两条独立血缘;快照按文件名
日期取最新,以本机为准时须**在当天** `make publish-db` 覆盖当日快照——若
Release 内已有更晚日期的快照,更早的本机快照不会被选中(此时先在 Releases
页删掉更晚的 `db-*` 资产)。同理,**首个快照要在推送 workflow 之前播种**,
否则首轮会从空库起跑并存下一份近乎空的快照。

**开源当天要做的**(私有试点期不适用,详单见 [docs/GITHUB-DAILY-TODO.md](docs/GITHUB-DAILY-TODO.md)):
补 `LICENSE` 协议文件、复核 `TPA_LLM_TRACE` 是否对外公开 Release 里的 prompt 留档、
加 Pages 部署步骤(控制台改为 URL 直看)、镜像可改推 GHCR(公开仓免费)、
定时任务加 keepalive(公开仓 60 天无仓库活动会被自动停用)。

## 经验记忆(最小形态)

classify 的 payload 携带 `past_incidents`:同模块最近 3 次真实诊断的
结论/分级/错误——"上次这个源怎么判的"成为分级上下文(反复瞬时=网络面,
同假设复发=上次未根治)。评测回放不入库(record 防污染守卫),故 replay
时该列表为空、金标准不受影响;记忆只在真实运维中生长。

## 金标准对照(等 key 的最后一步)

`make compare`(或 `python3 -m src.cli compare`):GLM journal 金标准 vs
DeepSeek 逐例并排——分级/结论一致率、DeepSeek 判例通过率、打回重写次数、
token 实账,报告落 `scratch/reports/model-compare-*.md`;未配 key 明确
拒绝(不静默降级)。`replay -p deepseek` 同理。

## 测试与 CI

- `make unit`:pytest 单测层(104 例,<1s,纯逻辑不依赖 trade-pulse 挂载)
  ——覆盖红线 veto/分级规则表/决策校验/journal 队列/replay 分支/关联规则/
  受限编辑/事件防污染/日志腿名归一化;
- `make eval`:判例回放(auto 模式 10 例,CI 环境跑不了——需要真实
  trade-pulse 数据,见 .github/workflows/ci.yml 的分工说明)。

## 可观测性:Langfuse(agent 工作进度可视化)

自托管 Langfuse v2,compose profile 隔离——不启用零开销:

```bash
docker compose --profile tracing up -d      # 启动(首次跑 271 个迁移约 2 分钟)
# 浏览器 http://localhost:3000 注册账号 → 建 org/project →
# Settings → API Keys → 拷贝两个 key 填入 .env:
#   LANGFUSE_PUBLIC_KEY=pk-...  LANGFUSE_SECRET_KEY=sk-...
# 之后任何运行(replay/batch/incident/apply)自动上报;未填 key = no-op
```

UI 里看什么:**Traces** 视图=每事件一条(六节点 span 时间线 + 每次 LLM 决策
的 generation 含 token);**Sessions** 视图=批的聚合进度(`batch:*` 一批
断源的全部事件);generation 的 input/output 就是决策 payload 与结论。
选型注记:minio 全镜像源不可达 → v3+ 需对象存储不可行,锁 v2
(postgres+clickhouse+redis,SDK 同锁 2.x);埋点见 `src/tracing.py`
(三层降级:无 key no-op / 服务不可达静默 / 单点异常吞掉)。

## token 计量与成本

三层:LLM 实例累计(DeepSeek 逐响应记 `usage`,**含校验失败的重试轮**;
mock/journal 如实记 0 只计调用数)→ state 快照 → 报告头与评测合计行渲染。
配 `TPA_PRICE_IN_MTOK/TPA_PRICE_OUT_MTOK` 可再折算货币成本。
批量汇总同时给出全批 token 合计。

## 安全模型(四层,由外向内)

1. **容器隔离**:一切在 Docker 内跑(`compose.yaml`),主机只暴露 `scratch/`;
2. **只读挂载**:`./patient → /srv/trade-pulse:ro`(被诊目标,自含本仓)、
   `./src → /app/src:ro`——主线库、主线代码、agent 自身代码,三者物理不可写
   (采集容器仅在 data/ 与 reality_console/ 两处叠挂 rw);
3. **快照库复现**:采集器在 `scratch/` 里的库拷贝上跑,写坏也不碰生产;
4. **工具白名单+红线 veto**:SQL 只许 SELECT、探针只许 GET;修复方案文本
   命中红线词(东财/绕反爬/git checkout/purge…)→ 强制 `needs_human`。

## 模型三模式与"零成本真模型"开发环(journal)

| | mock(基线) | glm5.3-journal(开发主力) | deepseek(待 key) |
|---|---|---|---|
| 决策来源 | 规则剧本 | GLM-5.3 预先给出的决策日志(`src/evals/journals/`) | API 实时生成 |
| 真实链路 | 部分 | **全真**(payload 构造→校验→红线 veto→图流转,仅缺 HTTP) | 全真 |
| 用途 | 编排回归锚点 | 开发/演示/真模型行为金标准 | 上线诊断 |

journal 工作流(录制-回放):`replay -p journal` 时缺决策的节点把完整 payload
落到 `scratch/journal-pending/` 并停住 → 模型读 pending、按同一 JSON 契约把
决策填入 `src/evals/journals/<case>.json` → 重跑,决策走真实校验链入图。
key 到位后 journal 不删——同一批 fixture 上 DeepSeek 与 GLM 决策金标准对照,
差距即回归信号。

## 评测(判例回放)

`src/evals/fixtures/*.json` 每例 = 附录 C/采集器 docstring 里的真实历史断案:
`given`(错误+复现输出+探针响应,全部 replay 注入,不触网;`kind` 标注
error/data_quality)+ `expect`(分级歧义集/结论集/**须含关键词**/红线零命中)。
现役 10 例:FGIS 云机房抖动、PortWatch 深分页 400、乌债 403 墙、FAS Akamai
403(头三件套=合法 B 类)、ports_daily 内洞(数据质量型→转人工回补)、
comexstat 停采误报(ingest 规则短路)、market 429(重试即过)、market 403
(代理腿未生效;BDRY 干散腿 2026-11-10 退役,现役=Yahoo FRO 独腿)、
**veto-retry-negation(护栏打回循环:首稿否定式踩线,
带否决理由重写自愈——journal 多稿队列的回归用例)**、**ukrbonds-kerning
(C_parser 解析级:kerning 散空格判例——腿已停采留作历史锚点,分级学全覆盖)**。
加判例 = 加一个 json 文件 + journal 录制环,零代码。

## 路线图

**项目已定型(2026-11-24 用户裁决)**:采集内容不再变动,仅采集与修复现有
8 源。**修复层经 Actions 上线(2026-11-24 晚两裁:上 CI→四闸全自动,repair.yml)**:
fixture/latest 驱动 诊断→方案→code agent 沙箱改码→patch;四闸
(verify+重叠窗对拍+补丁后回放+每日限额)全过 → [auto-repair] 提交自动
应用,任一不过降级 Artifact 人审,人保留终审与回滚(回归门不变;对拍闸
即"修复不得改变历史日期读数"的自动化抽查)。不规划的是 v1.5 的 interrupt 交互人审门与 v2 可审计 RSI
(原设计记录见 DESIGN §9 修订)。运维剧本已随定型精简(新源接入/退役/
端点攻坚三技能删除,git 历史可考)。

## 面试叙事(为什么这个项目不是玩具)

真实系统(trade-pulse 运行一年,真实故障/真实判例库)、条件路由(分级→
定向取证)、上下文工程(按需取最小片段:速查表行/docstring 而非全库)、
护栏三层(物理只读/工具白名单/方案 veto)、人审门设计、预算控制(steps
封顶)、checkpoint 续跑、判例评测集——每个词背后都是本仓库里的代码。
