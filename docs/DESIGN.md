# 架构与安全设计

本文记录 `tradepulse` 的核心架构决策、安全边界与自治演进机制。

## 1. 同仓异权：被诊目标与自治代理分离

被诊目标（`patient/`，粮食·海运·东亚外贸观测系统）与自治代理（`src/`）同仓部署，但运行时通过容器挂载维持严格的物理隔离：

- **`collector` 容器**：负责执行 `patient/tools/daily.sh`，仅对 `patient/data/` 与 `patient/reality_console/` 挂载读写权限，其余代码树只读。
- **`agent` 容器**：将 `./patient` 与 `./src` 均以 `:ro` 只读挂载进容器，仅可写入 `scratch/` 运行时目录。任何诊断或复现操作都无法直接修改生产数据库与源码。
- **采集器注册表（`src/registry.py`）**：作为现役采集器的单一事实源，统一声明入口函数、日志别名、源主机端点、代理需求、监控表容忍天数与技能路径，供诊断图、探针白名单、新鲜度哨兵与日志解析器共享。

## 2. 纵深安全模型与代码级护栏

系统将安全约束下沉到基础设施与确定性代码层，而非依赖提示词自觉：

1. **Docker 最小权限容器**：全部执行在容器内完成（`cap_drop: ALL`、`no-new-privileges:true`、uid 1000），Code Agent 启动前强制检查 `TPA_SANDBOX=1`，宿主机不具备改码路径。
2. **只读挂载与最小子进程环境**：生产库、采集器源码与 Agent 自身代码在诊断容器内物理不可写；`run_one.py` 启动采集器子进程时仅透传最小白名单环境变量，彻底剥离 `DEEPSEEK_API_KEY`、`TPA_CODE_API_KEY`、`GH_TOKEN` 等私有密钥，并脱敏输出尾段。
3. **快照隔离与静态 AST 安全审计**：
   - **数据快照（`src/tools/run_one.py`）**：单跑复现与补丁验证均先将生产库拷贝至 `scratch/snap-*.db`，在独立子进程中执行采集器，自动滚动清理旧快照。
   - **工作区覆盖层（`src/codeagent/workspace.py`）**：改码时将 `skills/`、`tp/` 装载器与 `config.json` 复制到 `scratch/ws-*/`，实现代码级沙箱隔离。
   - **静态安全闸（`src/codeagent/security.py`）**：任何 LLM 修改的 `.py`/`.json` 在执行闸①前均经 AST 与语法审计，禁止新增高危模块（`os`/`subprocess`/`socket`/`base64` 等）、禁止高危调用（`eval`/`exec`/`__import__`/`open`）及非白名单出站 URL 主机。
4. **工具白名单与红线否决（`src/tools/`、`src/graph/guardrails.py`）**：
   - 能力层最小化：只读 SQL（仅限 `SELECT`/`WITH`，`mode=ro` URI 打开）、出站白名单 `GET` 探针（限定协议与端口、禁用重定向跟随，既保留 `301/302` 迁移证据又防止绕过白名单）；不存在清库、`git` 写操作或任意文件写入工具。
   - 表达层红线否决：诊断提案与代码 diff 均过确定性关键词校验（禁止受限源、禁止绕过反爬/签名伪造、禁止引入浏览器依赖、禁止删库或破坏 `psd_vintage` 历史快照）。
   - **否决重写循环**：由于关键词校验不识别否定句式，方案命中红线且未超预算（默认最多重试 2 次）时，否决理由随状态回流 `propose` 节点触发重写；预算耗尽则强制降级 `needs_human`。

## 3. 双层编排：单事件状态机与并行 Supervisor

- **单事件六节点状态机（`src/graph/build.py`、`src/graph/nodes.py`）**：将人工排障剧本编译为确定性主干 + 受限自主取证循环（v1.5）：
  `ingest → step_reproduce →(仍需诊断?)classify (LLM) → investigate (基线探针 + 受限只读 ReAct 循环) → propose (LLM + veto) → step_report`。
  - **单跑自愈零成本闭环**：活事件 `error` 类故障在 `step_reproduce` 实跑通过且无静默 0 写入/吞错信号时，直接短路至 `step_report` 以 `0 token` 结案为 `T_transient / diagnosed`（仍受 7 日复发 ≥3 次与新鲜度哨兵双安全网兜底）；`data_quality` 与离线 `replay` 不触发此短路。
  - **受限只读 ReAct 取证循环**：`investigate` 先执行零成本基线探针（含 PortWatch/TradeNow 的 ArcGIS 图层元数据 `?f=json` 摘要），在活事件真模型路径下允许模型在预算上限（默认 3 步，`TPA_INVESTIGATE_MAX_STEPS`）内按需调度 4 个严格只读动作——白名单 GET `http_probe`、只读 SQL `query_db`、`config.json` 分节只读 `read_config` 或提前收敛 `done`，并内置重复动作去重与异常优雅降级；预算耗尽后必进入 `propose` 结案。
- **Supervisor 并行批处理（`src/graph/supervisor.py`）**：使用 LangGraph `Send` 将多条断源事件并行分发至独立异步 worker 子图；单 worker 异常隔离为独立错误项，不拖垮整批。汇聚阶段通过确定性规则识别三类跨事件关联：同上游主机限流风暴、多源瞬时自愈面、同假设并发共因。

## 4. 窄模型接口与上下文工程

- **窄接口直连（`src/llm/provider.py`）**：所有模型实现统一 `decide(node, payload) -> dict` 协议，采用 `httpx` 直连任意 OpenAI 兼容接口，不引入重型框架耦合。
  - 诊断与改码均默认启用 SSE 流式传输（`stream: true`，兼容非流式 JSON 响应回退），推理期间持续保活连接、避免大载荷长思考期触发中间网关断连或 `ReadTimeout`；校验失败时将错误信息回传对话进行结构化自愈重试；遇到 `ReadTimeout` 或流中途已收块断流则立即放弃而不重发，避免重复计费。
  - **分层思考预算**：轻量路由与工具调度节点（`classify` / `investigate`）支持独立快模型（`TPA_FAST_MODEL`）与低推理深度（`TPA_FAST_REASONING_EFFORT=low`），上游若返回 HTTP 400 不支持扩展字段则自动剥离并立即重发；`propose` 聚焦根因方案与精炼输出，且已确认单跑自愈的 `T_transient` 直接确定性结案不消耗模型。
  - 未配置 API Key 时自动切换为内置确定性规则引擎，保障离线与零成本运行能力。
- **按需最小上下文**：
  - `classify` 接收错误摘要、无歧义复现状态（`reproduce_ok` + `reproduce_status`）、1800 字复现尾段（保住采集器写入日志不被表新鲜度挤掉）、该源速查行、docstring 片段与历史病历摘要。
  - `investigate` 与 `propose`（针对 `A_endpoint`/`B_config`/`C_parser`）按需注入带行号的目标 `collector.py` 源码，结合实证探针/SQL/配置结果直指具体常量与函数行号。
  - `code_edit` 额外注入该源完整 `SKILL.md` 业务约束与目标源码，确保补丁遵守源级不变式。
  - 用户载荷采用 XML 分节渲染（`render_sections`），保留代码与 Markdown 原始换行结构。

## 5. 确定性短路与无声故障哨兵

- **规则快速通道**：
  - 停采模块的历史日志残留直接短路结案，不消耗复现与模型资源。
  - 已知上游瞬时形态（如特定网关锁、共享配额耗尽、DNS 解析波动）或历史病历已证实的 `transient_no_fix` 故障，在对应数据表仍处于新鲜度容忍窗内时，直接规则短路为 `T_transient`，并在容忍窗内进行剧集去重避免刷屏；一旦表超窗，新鲜度哨兵自动打破短路升级排查。
- **新鲜度哨兵（`src/tools/freshness.py`）**：针对日志驱动无法察觉的“静默零写入”或采集链中断，按表级更新节奏巡检各现役表 `MAX(date)`，超窗生成 `data_quality` 事件进入诊断流；同时校验 `daily.log` 活跃标记，断链直达高优先级 `ATTENTION` 报告。

## 6. 历史病历库（Casebook）与自愈沉淀

`scratch/incidents.db` 除记录事件历史外，还维护结构化 `casebook` 与 `repairs` 表，并同步导出人类可读的 `scratch/casebook.md`：

- **故障归并**：`error_signature()` 保留关键 HTTP 状态码并归一化动态数字/日期/哈希，按 `(module, error_signature)` 归并完整生命周期（出现次数、活跃天数、自愈次数、当前定性与历次修复记录）。
- **自愈沉淀飞轮**：首次出现的 429/超时/5xx/连接抖动等疑似瞬时错误记为 `observing` 观察而不改代码；次日运行若该模块无报错且各表数据新鲜，系统自动将其升级为 `transient_no_fix`，后续同形态错误零成本短路。
- **经验反哺**：同模块历史病历与过往修码结果会注入后续 `classify`、`propose` 与 `code_edit` 上下文，持续提升诊断与修复准确度。

## 7. 沙箱 Code Agent 与四闸审合机制

系统通过分层准入、静态安全审计与四道自动闸门控制改码风险：

- **强 Bug 分层准入（`classify_strong_bug`）**：仅对 `needs_human` + `error` + 复现确认失败 + `A/B/C` 可改码分级的故障评估自动修复。确定性破损（400/404/301/解析异常等）当场触发；疑似限流/网络波动须跨 ≥2 个自然日持续复现或表超容忍窗才升级；同一病历触发修复或合法拒绝后进入 72 小时冷却期。
- **受限改码协议**：Code Agent 仅能针对本模块 `collector.py` 或 `config.json` 输出精确查找-替换对（`find` 必须唯一命中）或合法拒绝（`refuse: true`，适用于环境/数据类问题），不具备任意代码执行权限；应用前先过 AST 静态安全审计。
- **四道自动闸门**：
  1. **闸① 沙箱验证**：修改后的采集器在脱敏最小环境与数据快照库上实跑成功。
  2. **闸② 重叠窗回写对拍（`src/codeagent/canary.py`）**：验证前先在快照库挖除少量近期重叠窗探针行（保持 `MAX(date)` 锚点不变），跑完后既校验探针行确已回写（封堵空操作补丁），又将快照库与生产库同键值全量比对，可比样本不足或不一致率超阈值（默认 20%）即拦截。
  3. **闸③ 补丁后校验**：在 CI 工作区应用补丁后执行全量自动化校验，须全部通过。
  4. **闸④ 每日限额**：24 小时内最多允许生成 1 份 `[auto-repair]` 自动修复 PR，防止异常级联。
- **PR 人工审合与降级**：四闸全过则自动推送独立分支 `auto-repair/*` 并创建 **Draft PR**（永不直推默认分支 `main`）；任一闸门未通过或未开启 Actions PR 权限则丢弃工作区改动，将 `.patch` 作为 Artifact 交付人工审核。

## 8. 持久化与可观测性

- **无服务器持久化（`scripts/snapshot.sh`）**：GitHub Actions 单 Job 顺序完成快照恢复 → 采集 → 诊断与强 Bug 修复 → 四闸审合 PR → 状态发布。滚动 Release `snapshots` 保存每日压缩数据库快照（滚动保留 30 天）、`incidents.db`、`casebook.md` 与控制台归档。
- **脱敏调用留档**：公共模型调用引擎将真实 API 请求与响应（含校验重试与错误详情）经纵深密钥脱敏后按日落盘为可读 Markdown（`scratch/llm-traces/llm-<tag>-YYYYMMDD.md`）；在 Actions 中默认上传至短期 Artifact `llm-traces-YYYYMMDD`（不发布至匿名公开 Release），便于开发者审查推理输入输出。
