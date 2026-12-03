# 架构与安全设计

本文记录 `tradepulse` 的核心架构决策、纵深安全边界与只读断源诊断链路。

## 1. 同仓异权：被诊目标与只读诊断 Agent 分离

被诊目标（`patient/`，粮食·海运·东亚外贸观测系统）与只读诊断 Agent（`src/`）同仓部署，运行时通过容器挂载维持严格的物理隔离：

- **`collector` 容器**：负责执行 `patient/tools/daily.sh`，仅对 `patient/data/` 与 `patient/reality_console/` 挂载读写权限，其余代码树只读；`compose.yaml` 仅显式透传 `FAS_API_KEY` 与代理环境变量，模型密钥不进入采集容器。
- **`agent` 容器**：将 `./patient` 与 `./src` 均以 `:ro` 只读挂载进容器，仅可写入 `scratch/` 运行时目录。任何诊断或复现操作都无法修改生产数据库、源码或配置，仅产出结构化根因报告与定位建议供人工调试修复。
- **采集器注册表（`src/registry.py`）**：作为全部 15 个现役采集器的单一事实源，统一声明入口函数、日志别名、源主机端点与次级官方主机、代理需求、监控表容忍天数、共享表国别分区、复现超时与技能路径，供诊断图、探针白名单、新鲜度哨兵与日志解析器共享。

## 2. 纵深安全模型与代码级护栏

系统将安全约束下沉到基础设施与确定性代码层，而非依赖提示词自觉：

1. **Docker 最小权限容器**：全部执行在容器内完成（`cap_drop: ALL`、`no-new-privileges:true`、非 root uid `1000`、`tmpfs /tmp`）；`compose.yaml` 注入 `TPA_SANDBOX=1` 标识容器沙箱态（供 `cli check` 自检识别）。
2. **只读挂载与最小子进程环境**：生产库、采集器源码与 Agent 自身代码在诊断容器内物理不可写；`src/tools/run_one.py` 启动采集器子进程时仅透传最小白名单环境变量，彻底剥离 `DEEPSEEK_API_KEY`、`GH_TOKEN` 等私有密钥（同时在 `src/config.py` 与子进程环境中继续保留已退役功能/源遗留键 `TPA_CODE_API_KEY`、`COMTRADE_KEY`、`KOREA_AI_API_KEY` 的脱敏与剥离防线），并对输出尾段全量脱敏。
3. **隔离数据快照（`src/tools/run_one.py`）**：单跑复现前先将只读生产库拷贝至 `scratch/snap-*.db`，在独立子进程中面向快照库执行目标采集器，与生产库物理隔离；旧快照按 `mtime` 自动滚动保留最近 10 份并设 120 秒并发保护窗，防止并行 worker 误删运行中快照。
4. **工具白名单与红线否决（`src/tools/`、`src/graphs/diagnosis/guardrails.py`）**：
   - 能力层最小化：只读 SQL（`src/tools/query_db.py`，仅限单条 `SELECT`/`WITH`，SQLite URI `mode=ro` 打开）、出站白名单 `GET` 探针（`src/tools/http_probe.py`，限定 `http/https` 与 80/443 端口、禁用重定向跟随，既保留 `301/302` 迁移证据又防止绕过白名单）、`config.json` 分节只读读取（`src/tools/read_runbook.py`）；不存在清库、`git` 写操作或代码/文件修改工具。
   - 表达层红线否决：诊断提案经确定性关键词与正则校验（禁止引回受限源、禁止绕过反爬/签名伪造、禁止引入浏览器第三方依赖、禁止删库或破坏 `psd_vintage` 历史快照与备份目录）。
   - **否决重写循环**：由于关键词校验不识别否定句式，方案命中红线且未超预算（默认最多重试 2 次，共 3 稿）时，否决理由随状态回流 `propose` 节点触发正面表述重写；预算耗尽则强制降级 `needs_human`。

## 3. 双层编排：单事件状态机与并行 Supervisor

- **单事件六节点状态机（`src/graphs/diagnosis/build.py`、`src/graphs/diagnosis/nodes.py`、`src/graphs/diagnosis/shortcuts.py`）**：将人工排障剧本编译为确定性主干 + 受限自主取证循环：
  `ingest →(合法且未短路?) step_reproduce →(仍需诊断?) classify (LLM) → investigate (基线探针 + 受限只读 ReAct 循环) → propose (LLM + veto) → step_report`。
  - **单跑自愈零成本闭环**：活事件 `error` 类故障在 `step_reproduce` 实跑通过且无静默 0 写入/吞错信号时，经 `shortcuts.post_reproduce_transient_close` 直接短路至 `step_report`，以 `0 token` 结案为 `T_transient / diagnosed`（仍受 7 日复发 ≥3 次与新鲜度哨兵双安全网兜底）；`data_quality` 与离线 `replay` 不触发此短路。
  - **受限只读 ReAct 取证循环**：`investigate` 先执行零成本基线探针（含 PortWatch/TradeNow 的 ArcGIS 图层元数据 `?f=json` 摘要），在活事件真模型路径下允许模型在预算上限（默认 3 步，`TPA_INVESTIGATE_MAX_STEPS`）内按需调度 4 个严格只读动作——白名单 GET `http_probe`、只读 SQL `query_db`、`config.json` 分节只读 `read_config` 或提前收敛 `done`，并内置重复动作去重与异常优雅降级；预算耗尽后必进入 `propose` 结案。
- **Supervisor 并行批处理（`src/graphs/diagnosis/supervisor.py`）**：使用 LangGraph `Send` 将多条断源事件并行分发至独立异步 worker 子图；单 worker 异常隔离为独立错误项，不拖垮整批。汇聚阶段通过确定性规则识别三类跨事件关联：同上游主机限流风暴、多源瞬时自愈面、同假设并发共因。

## 4. 窄模型接口与上下文工程

- **窄接口直连（`src/llm/provider.py`、`src/llm/deepseek.py`）**：所有模型实现（`DeepSeekLLM` / `MockLLM`）统一 `decide(node, payload) -> dict` 协议，采用 `httpx` 直连任意 OpenAI 兼容接口，不引入重型框架耦合。
  - 诊断调用默认启用 SSE 流式传输（`stream: true`，兼容非流式 JSON 响应回退），推理期间持续保活连接、避免大载荷长思考期触发中间网关断连或 `ReadTimeout`；结构化 JSON 校验失败时将错误信息回传对话进行自愈重试；遇到 `ReadTimeout` 或流中途已收块断流则立即止损而不重发，避免重复计费。
  - **分层思考预算**：轻量路由与工具调度节点（`classify` / `investigate`）支持独立快模型（`TPA_FAST_MODEL`）与低推理深度（`TPA_FAST_REASONING_EFFORT=low`），上游若返回 HTTP 400 不支持扩展字段则自动剥离并立即重发；`propose` 聚焦根因定位方案与验证步骤，且已确认单跑自愈的 `T_transient` 直接确定性结案不消耗模型。
  - 未配置 `DEEPSEEK_API_KEY` 时自动切换为内置确定性规则引擎（`src/llm/mock_llm.py`），保障离线与零成本运行能力。
- **按需最小上下文**：
  - `classify` 接收错误摘要、无歧义复现状态（`reproduce_ok` + `reproduce_status`）、1800 字复现尾段（`error` 类优先剥离末尾表新鲜度摘要以保住采集器报错日志）、该源速查行、docstring 片段与同模块近期诊断史（`past_incidents`）。
  - `investigate`（含 `unknown`）与 `propose`（针对 `A_endpoint` / `B_config` / `C_parser`）按需注入带行号的目标 `collector.py` 源码，结合实证探针/SQL/配置结果直指具体常量与函数行号。
  - 用户载荷采用 XML 分节渲染（`render_sections`），对同名闭合标签做防注入转义，保留代码与 Markdown 原始换行结构。

## 5. 确定性短路与无声故障哨兵

- **规则快速通道（`src/graphs/diagnosis/shortcuts.py`）**：
  - 停采模块（`registry.RETIRED`）的历史日志残留与未知模块名在 `ingest` 直接短路结案，不消耗复现与模型资源。
  - 已知上游瞬时签名（PortWatch 499 网关锁、ArcGIS 429 共享配额、DNS 解析失败）在对应模块全部在册表仍处于新鲜度容忍窗内时，直接规则短路为 `T_transient`，并在容忍窗内基于诊断史做瞬时剧集去重避免刷屏；一旦表超窗，新鲜度哨兵自动打破短路升级排查。
  - 活事件 `error` 单跑自愈且无静默失败/零写入信号时，在 `step_reproduce` 后直接以 0 token 结案。
- **新鲜度哨兵（`src/tools/freshness.py`）**：针对日志驱动无法察觉的“静默零写入”或采集链中断，按 `registry.CADENCE` 表级节奏与 `registry.TABLE_PARTITIONS` 共享表国别分区（`partner_monthly:TW`/`VN`）巡检各现役表 `MAX(date)`，超窗生成 `data_quality` 事件进入诊断流；同时校验 `daily.log` 当日活跃标记与 `mtime`，断链直达高优先级 `ATTENTION` 报告。

## 6. 事件存储与复发升级（`src/tools/incident_store.py`）

`scratch/incidents.db` 维护精简的 `incidents` 诊断流水表（跨运行随 Release `snapshots` 持久化；离线回放由 `is_replay_incident()` 强制拦截严禁落库），为日常诊断编排（`src/daily_ops.py`）提供四项基础能力：

- **当日与剧集去重**：`seen_recent()` 阻止 24 小时内同模块同错误前缀重复立案；`latest_for()` 配合表容忍窗对已规则结案的已知瞬时错误执行剧集去重。
- **7 日复发升级**：`recurrence()` 统计近 7 日同模块累计事件数，达到 ≥3 次且当日活跃时自动升级写入 `ATTENTION-YYYYMMDD.md`，兜底掩盖在单跑自愈或瞬时波动下的慢性退化。
- **历史诊断反哺**：`similar()` 向 `classify` 注入同模块最近 3 条诊断记录（时间、报错、假设分级与结论），辅助判断偶发抖动与持续故障。
- **计量与日报汇总**：`recent()` 与 `stats()` 汇总累计诊断数、API 调用次数与 token 用量，写入 `daily-YYYYMMDD.md`。

## 7. 持久化与可观测性

- **无服务器持久化（`scripts/snapshot.sh`、`.github/workflows/daily.yml`）**：GitHub Actions 单 Job 顺序完成快照恢复 → 增量采集与控制台生成 → 故障扫描、哨兵巡检与 LangGraph 诊断 → 快照与报告发布。滚动 Release `snapshots` 保存每日压缩数据库快照 `db-YYYYMMDD.gz`（滚动保留 30 天）、诊断史 `incidents.db` 与控制台归档 `console-YYYYMMDD.tar.gz`（排除页面未引用的 `ports_daily.csv`）。
- **产物与脱敏留档（`src/llm/trace.py`）**：
  - 每日诊断报告（`daily-YYYYMMDD.md`、`ATTENTION-YYYYMMDD.md` 与单事件报告）及控制台产物通过 Actions Artifacts 保留，核心摘要同步写入 GitHub Step Summary。
  - 公共模型调用引擎将每次真实 API 调用的完整请求与响应（含校验重试与错误详情）经纵深密钥脱敏后按日落盘为可读 Markdown（`scratch/llm-traces/llm-<tag>-YYYYMMDD.md`）；在 Actions 中默认上传至短期 Artifact `llm-traces-YYYYMMDD`（不发布至公开 Release），便于开发者审查推理输入输出。
