# 2026-12-01 诊断链路修复与 v1.5 优化简报

> 对应提交：`a63d9f7` ｜ 触发契机：GitHub Actions `daily` Run `#46553241278`

## 一、背景（问题现场）

`2026-12-01` 的 `daily` 运行中，`portwatch` 海峡层遭遇上游 ArcGIS Online 更新期偶发 `400 Invalid URL`，50 秒后 Agent 单跑复现其实已自愈（`exit=0`，21.1s），但最终却产出互相矛盾的 `needs_human(A_endpoint)` 误报、污染病历库并消耗 **11,087 tokens / 189s**。

根因归结为两点：**信息喂错**（`<reproduce_ok>true</reproduce_ok>` 与 `[复现·live] 成功` 被模型反向理解成“Bug 稳定复现”，且 `reproduce_tail[-600:]` 被 11 表新鲜度截断，裁掉了采集写入日志）+ **架构天花板**（静态探针只测根域名、看不到源码、瞬时自愈也走全量深度思考）。

---

## 二、本次 4 项核心优化

### 1. 消除复现语义反转与输出截断
- **改动**：`src/graph/nodes.py`、`src/llm/deepseek.py`
- **做法**：
  - 将证据与报告文案改为无歧义表述：`单跑采集通过(原报错未复现/已恢复)` / `单跑采集仍报错(故障复现)`，并在 `classify` 新增显式 `reproduce_status` 与提示词极性约束。
  - `classify` 的 `reproduce_tail` 从 `600` 扩至 `1800` 字（失败尾段扩至 `1200` 字、`propose` 证据窗扩至 `14` 条），保住采集器自身写入日志不被末尾新鲜度表挤掉。

### 2. 单跑自愈 0 Token 快速闭环（规则与 LLM 分工干脆）
- **改动**：`src/graph/build.py`、`src/graph/nodes.py`
- **做法**：
  - 新增 `step_reproduce → route_after_reproduce` 条件边：当**活事件 + `kind=error` + 单跑通过（`exit=0`） + 输出无静默退化信号**（不含 `写入 0 行/条/组`、`失败`、`traceback` 等，且不误伤 `newswatch` 正常的 `命中 0 条`）时，直接以 **0 token** 结案为 `T_transient / diagnosed`。
  - 保留 **7 日复发 ≥3 次**与**新鲜度哨兵**双兜底；`data_quality`、单跑仍报错、疑似静默 0 写入及离线 `replay` 一律放行完整诊断。
  - 即便进入 `propose`，已确认单跑通过的活事件 `T_transient` 也走确定性模板结案，不再重复调模型。

### 3. v1.5 受限只读 ReAct 取证循环 + 按需源码定位（告别“瞎猜”）
- **改动**：`src/graph/nodes.py`、`src/graph/state.py`、`src/tools/http_probe.py`、`src/tools/read_runbook.py`、`src/llm/validate.py`、`src/llm/graph_state_enums.py`
- **做法**：
  - **基线精准探针**：`investigate` 第 0 步对 `portwatch` / `tradenow` 自动探测同主机白名单下的 ArcGIS 服务目录与图层元数据（`FeatureServer?f=json`、`FeatureServer/0?f=json`），提炼 `ArcGIS error`、`tables`、`updateLayerDefinitionStatus`、`lastEditDate` 等结构化摘要。
  - **受限 ReAct 循环（最多 3 步，`TPA_INVESTIGATE_MAX_STEPS`）**：活事件真模型路径下允许模型按需调度 4 个严格只读动作——白名单 GET `http_probe`、只读 SQL `query_db`、`config.json` 分节只读 `read_config`（物理隔离 `.env`）、收敛 `done`；内置重复动作去重与异常优雅降级。
  - **按需带行号源码**：`investigate` 与 `propose`（针对 `A_endpoint`/`B_config`/`C_parser`）按需注入目标 `collector.py` 带行号源码，方案直指真实常量、函数名与行号。

### 4. 分层推理预算、提示词去噪与 PortWatch 容错加固
- **改动**：`src/llm/provider.py`、`src/llm/deepseek.py`、`src/config.py`、`.env.example`、`patient/skills/src-portwatch/collector.py`
- **做法**：
  - `classify` / `investigate` 轻量节点默认启用 `reasoning_effort: "low"`（`TPA_FAST_REASONING_EFFORT`）并支持独立快模型 `TPA_FAST_MODEL`；若上游网关返回 `HTTP 400` 不支持扩展字段，自动剥离并立即重发。
  - 精简 `_PROPOSE` 提示词中冗长的禁词列举，改为简洁正面规范 + 300~600 字精炼定位要求，减少 CoT 文字自检内耗（代码级 `guardrails.veto()` 与打回重写闭环原样不动）。
  - 加固 PortWatch `_page_size()`（纯标准库）：元数据请求异常或返回 error JSON 时回退默认页大小 `1000`，既不绕过 `_fetch_page()` 重试循环也不污染缓存。

---

## 三、优化前后对比

| 维度 | 优化前 | 优化后（v1.5） |
|---|---|---|
| 瞬时故障（单跑恢复） | 易误判为 `needs_human`，耗 ~11k token / 3 分钟 | **0 token / 0 模型调用**直结，双安全网照常兜底 |
| 取证深度 | 仅测根域名 HTTP 200，看不到源码与库内明细 | ArcGIS 图层元数据探针 + 最多 3 步只读 ReAct（探针/SQL/配置）+ 带行号源码 |
| 轻量路由与 CoT 耗时 | 全节点满深度思考 + 护栏禁词自检内耗 | `classify`/`investigate` 走 `reasoning_effort=low`（可选快模型）+ 提示词去噪 |
| 安全与离线兼容 | 白名单探针 / 只读 SQL / 红线护栏 / 10 例回放 | **零削弱**，全部新动作受既有白名单与只读锁死，离线 `replay` 100% 确定 |

---

## 四、验证记录

- `make unit`：**151 passed**（新增 12 个回归用例，覆盖复现极性、截断、ReAct 越权拦截/只读 SQL/去重/降级、0 token 快结、400 降级与 PortWatch 容错）
- `make eval`（`auto`）：**10/10 PASS**
- `make eval-mock`（`mock`）：**10/10 PASS**
