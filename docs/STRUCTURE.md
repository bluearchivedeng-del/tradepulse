# tp-agent 项目结构手册(84 个在册文件 + patient 子树,每文件一行功能;2026-11-16 更新)

> 配套 [README.md](../README.md)(主文档)/[DESIGN.md](DESIGN.md)(设计决策)/
> [DEVELOPMENT.md](DEVELOPMENT.md)(逐文件开发文档,本文的深度版)。
> 运行时产物(scratch/ 与 patient/data|reality_console,gitignore)在文末单独列出。

## 顶层(10 件)

| 文件 | 功能 |
|---|---|
| `README.md` | 主文档:是什么/快速开始/架构/安全模型/各子系统/评测/路线图 |
| `AGENTS.md` | 编码代理会话入口:必读顺序/运行命令/红线约定/收尾规则 |
| `Makefile` | 常用入口封装:`build/test/unit/eval/batch/daily/watchdog/compare/agent-day/trace-up(down)` |
| `compose.yaml` | Docker 编排:agent 诊断沙箱(patient+src 只读挂载+uid1000+TPA_SANDBOX)+ collector 采集档 + Langfuse v2 栈(profile=tracing) |
| `.env` / `.env.example` | 密钥与开关(DEEPSEEK_* / TPA_CODE_* / LANGFUSE_*,example 为同步模板) |
| `.gitignore` / `.dockerignore` | 忽略 scratch/.env 等(前者对 git,后者对构建上下文) |

## docker/ 与 CI(3 件)

| 文件 | 功能 |
|---|---|
| `docker/Dockerfile` | python:3.12-slim 镜像:pip 装 requirements + COPY src/tests |
| `docker/requirements.txt` | 依赖清单(langgraph/langfuse/httpx/pytest,刻意无 langchain 模型层) |
| `.github/workflows/ci.yml` | CI:只跑单测层(eval 需真实 trade-pulse 数据,留本地) |

## docs/(5 件)

| 文件 | 功能 |
|---|---|
| `docs/DEVELOPMENT.md` | 开发文档:逐文件代码导览(关键符号/依赖/坑)+ 机制深潜 + 改码落点速查 |
| `docs/DESIGN.md` | 16 节设计决策记录(每条=决策+理由+代价,含 §8 langgraph 坑清单) |
| `docs/PROGRESS.md` | 会话档案 + 项目自己的判例库(每会话结束前更新) |
| `docs/MCP-SKILLS-GUIDE.md` | MCP/Skill 生态学习手册(概念/获取地图/热门榜单 TOP50×2/学习路径) |
| `docs/STRUCTURE.md` | 本手册 |

## src/ 顶层(4 件)

| 文件 | 功能 |
|---|---|
| `src/__init__.py` | 包标识 |
| `src/registry.py` | 采集器注册表(单一事实源):8 现役采集器的 entries/腿别名/endpoint/need_proxy/表节奏/skill 路径 + RETIRED 停采快照,派生 ENDPOINTS/NEED_PROXY/ENTRIES/LEG_ALIASES/CADENCE/SKILL_FILE 供 6 处消费方引用——**独立可运行的根基**(回放零依赖挂载) |
| `src/config.py` | 配置中枢:.env 装载(剥行内注释)/路径解析(容器内外回退)/价格与代理/沙箱标记 `sandboxed()`;NEED_PROXY 自 registry 派生 |
| `src/cli.py` | 全部 CLI 入口:`check 环境自检`/scan/incident/replay/tools/batch/incidents/apply/agent-day/watchdog/compare |
| `src/tracing.py` | Langfuse 埋点:Tracer(span/generation)三层降级 + TracedLLM 代理 + 节点摘要 |

## src/llm/ —— 模型接入层(7 件)

| 文件 | 功能 |
|---|---|
| `provider.py` | 工厂:有 key→DeepSeekLLM,无 key→MockLLM |
| `mock_llm.py` | 规则剧本模型:修复阶梯+判例代码化(评测基线/编排回归锚点) |
| `journal_llm.py` | GLM 决策日志回放:录制-回放环(pending 落盘)+ 多稿队列(打回循环) |
| `deepseek.py` | 真模型接入(预留):httpx 直调+JSON 校验+3 次重试+token 记账 |
| `validate.py` | 决策校验(三 provider 共用第 2 道防线) |
| `graph_state_enums.py` | HYPOTHESES/VERDICTS 枚举单一事实源 |
| `__init__.py` | 导出 make_llm |

## src/tools/ —— 工具层(9 件;6 个诊断工具进 TOOLS 白名单,proxy_relay 为基础设施)

| 文件 | 功能 |
|---|---|
| `__init__.py` | 白名单注册表 TOOLS + 边界声明(刻意不存在 purge/git/写/POST) |
| `read_log.py` | 解析 daily.log 断源事件:[ERROR] 行(腿名→装载名归一化,ukrbonds-mi/esrdaily)+ daily.sh 代理补跑失败行;行日期标注+today_only(旧行重扫污染复发统计判例) |
| `run_one.py` | 快照库单跑采集器(复现/验证;按模块分腿入口 ukrbonds→run_mi 等+『拉取失败』标记判定;replay 注入;快照保留 10 份;tp_root 可指向工作区) |
| `query_db.py` | 只读 SQL(SELECT/WITH 单语句,ro 模式,行数封顶) |
| `read_runbook.py` | 运维知识按需读取:现役/停采/路径自 registry 派生;速查表行/判例 docstring 读挂载,缺失优雅降级空串 |
| `http_probe.py` | GET-only 端点探针:出站白名单+不跳重定向(301=迁移证据)+需代理主机(NEED_PROXY)与采集同环境 |
| `incident_store.py` | 事件存储:诊断历史落库(防污染守卫)+ similar 经验检索 + recurrence 复发 + seen_recent 当日去重 |
| `freshness.py` | 新鲜度哨兵:表级节奏巡查(CADENCE)+ 采集链标记(mtime+开始行)+ 纯函数 evaluate |
| `proxy_relay.py` | 容器代理转发基础设施(0.0.0.0:7898→宿主机 Clash 127.0.0.1:7897;compose sidecar host 网络,**不在 TOOLS 白名单**) |

## src/graph/ —— 编排层(6 件)

| 文件 | 功能 |
|---|---|
| `state.py` | IncidentState:图状态字段+evidence/usage 归并 reducer 定义 |
| `nodes.py` | 六节点(ingest/复现/分级/取证/提案/报告)+ 三路由器(合法性/预算/打回)+ propose 打回重写 |
| `guardrails.py` | 15 条红线 veto(东财族含 BDI/HARPEX/freight_daily 清库词/绕反爬/checkout/purge…英文词大小写不敏感+缩写词边界,命中进打回循环) |
| `build.py` | 建图:节点观察器包装(埋点)+ TracedLLM + checkpointer 开关 |
| `supervisor.py` | 多 agent 并行图:Send fan-out worker(故障隔离)+ 三条关联规则 + 批量汇总 |
| `__init__.py` | 延迟导出 build_graph(PEP 562,轻量命令不拉起 langgraph) |

## src/codeagent/ —— 改码执行人(4 件)

| 文件 | 功能 |
|---|---|
| `runner.py` | 编排七步:沙箱门→工作区→决策→白名单→受限编辑→diff veto→验证→patch(含 refuse 拒绝路径) |
| `workspace.py` | 工作区覆盖层:skills+装载器+config 拷贝;apply_edits 精确查找-替换(find 恰好一次) |
| `provider.py` | 决策层:CodeJournalLLM(GLM 金标准)/CodeAPILLM(预留)+ 编辑规格校验(含 refuse 合法形态) |
| `__init__.py` | 安全模型文档(六层约束)+ 导出 run_code_agent |

## src/evals/ —— 评测层(runner 3 件 + fixtures 10 + journals 13)

| 文件 | 功能 |
|---|---|
| `runner.py` | 判例回放:provider 四态(auto/mock/journal/deepseek)+ 三类断言(分级/结论/须含+红线) + token 合计 |
| `compare.py` | 金标准对照:GLM journal vs DeepSeek 逐例并排报告(一致率/通过率/重写次数/token) |
| `fixtures/00*.json`(10 件) | 判例输入:fgis 抖动/portwatch 400/乌债墙/FAS 头三件套/内洞(数据质量)/comexstat 停采误报/BDRY 429/BDRY 403 代理/veto 打回/kerning 解析级——**分级学全覆盖** |
| `journals/*.json`(9 件) | GLM 分级/提案金标准(009 propose 为两稿队列,演示打回自愈) |
| `journals/code/*.json`(4 件) | GLM 改码金标准:portwatch 参数收紧/FAS UA 指纹刷新/BDRY 环境类拒绝/inner-hole 数据类拒绝——**拒绝三形态** |
| `__init__.py` | 包标识 |

## patient/ —— 被诊目标子树(trade-pulse 随迁,2026-11-16 继任落地,DESIGN §17)

> 不逐文件展开(内含结构见 `patient/skills/README.md` 与 `patient/docs/`);
> 代码面进 git,运行时态(data/reality_console/.env)gitignore。

| 路径 | 功能 |
|---|---|
| `patient/main.py` | 采集 CLI(backfill/collect/status + _safe 故障隔离);容器内由 collector 服务调用 |
| `patient/tp/__init__.py` | PEP 562 懒加载装载器(_SOURCES 单一事实:装载名→skills 路径) |
| `patient/config.json` | 全部采集参数(海峡/港口/查询词/PSD 窗口/quotes…) |
| `patient/tools/daily.sh` | 采集档编排:九腿采集+三段代理补跑(TPA_DAILY_PROXY,容器/宿主机双栖)+控制台重生成+备份;= `make daily` |
| `patient/tools/catchup.sh` | @reboot 开机补跑(三窗口判定,幂等) |
| `patient/skills/` | 15 个技能目录:8 个 src-* 采集器(判例宝库在 docstring)+ kernel(SCHEMA)+ tp-collect(collectors.md 速查表/停采档案)+ tp-console(控制台)+ 剧本类 |
| `patient/docs/` | 判例档案:主文档(附录 C 运维判例/D 盲区/E 档案)+ 接口复现手册 |

## tests/ —— 单测层(13 件,67 例,纯逻辑不依赖挂载)

| 文件 | 覆盖 |
|---|---|
| `test_guardrails.py` | 红线命中/未命中/否定式陷阱/东财清库族/大小写混写拦截/缩写词边界不误伤 |
| `test_mock_taxonomy.py` | 分级规则表:判例特异度顺序/usage 计数 |
| `test_validate.py` | 决策校验枚举/缺字段 |
| `test_journal_queue.py` | 多稿队列弹出/耗尽/pending 落盘/标量条目复用 |
| `test_run_one_replay.py` | replay 分支成败判定 |
| `test_read_log.py` | 日志腿名归一化(ukrbonds-mi/esrdaily)+ daily.sh 代理补跑失败行 + 同模块取最新 |
| `test_correlate.py` | 关联规则①②③(同上游风暴/多源瞬时/同假设共因) |
| `test_workspace_edits.py` | 受限编辑:恰好一次/歧义拒绝/恒等拒绝 |
| `test_incident_store.py` | 防污染守卫/similar 检索/recurrence/seen_recent 去重 |
| `test_freshness.py` | 节奏判定纯函数(周/月/非日历键/缺表)+ 链标记 |
| `test_registry.py` | 注册表一致性:6 处消费方派生视图对齐 + known/retired/skill 独立派生(零挂载)+ 挂载在场时两侧 sync(不在场自动跳过) |
| `test_prompt_render.py` | XML 分节渲染:长文本换行不转义/结构字段 JSON 保形/分节有序(§5 2026-11-18) |
| `test_skill_md.py` | SKILL.md 全文取用:frontmatter 全文/不规则技能文件夹/上限裁断/缺失降级(code_edit 专用) |

## 运行时(gitignore,随时可清;标注者除外)

| 路径 | 内容 | 生命周期 |
|---|---|---|
| `scratch/incidents.db` | 运维史(记忆/复发/审计的数据底座) | **长期保留** |
| `scratch/reports/` | 诊断报告(仅真实事件)+ daily 汇总 + ATTENTION | 长期保留(审计链) |
| `scratch/patches/` | code agent 产出待人审 patch | 至人审应用 |
| `scratch/logs/` | cron 运行日志(agent-cron.log) | 长期(验证"部署≠跑了") |
| `scratch/snap-*.db` `ws-*` | 快照库/工作区(adapter 已内存直传,不再落脚本文件) | 可再生,各自动保留最近 10 份 |
| `scratch/checkpoints.sqlite` | 单事件路径 langgraph 检查点(人审门续跑用) | 按需重建 |
| `patient/data/` | 生产库 trade_pulse.db(112MB)+ backup/ 快照(含 2 份 db-purge,psd_vintage 红线)+ logs/daily.log | **长期保留**(独立部署走 rsync 迁移,DESIGN §17 切换清单) |
| `patient/reality_console/` | 控制台产物(index.html+SVG+CSV,daily.sh ③ 步重生成) | 可再生 |

## 建议阅读路径(新人/面试复习)

1. `README.md` 建全局观 → 2. `docs/DEVELOPMENT.md` 逐文件导览(§0 全局图+
   §3.3 改码落点速查)→ 3. `src/graph/nodes.py`(剧本→状态机翻译表)→
4. `src/llm/journal_llm.py` + 任一金标准(理解"零成本真模型")→
5. `src/tools/run_one.py` + `src/codeagent/workspace.py`(安全模型双柱)→
6. `src/graph/supervisor.py`(多 agent 形态)→ 7. `docs/DESIGN.md` 通读取舍。
