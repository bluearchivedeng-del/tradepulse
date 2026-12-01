# 2026-11-29 故障复盘与修复记录：`esrdaily` 顽固 403 与 Agent 沙箱复现 300s 超时

> **后续状态（2026-11-30）**：由于 `www.fas.usda.gov` 对云机房持续返回 Akamai 403 且周度 `esr_weekly` 已覆盖全部签约汇总，现已正式退役日度大单腿（`esrdaily` / `esr_daily`）；本文保留作为历史排障档案与 Agent 子腿路由/护栏改造记录。

本文档记录 `2026-11-28` 至 `2026-11-29` 期间 GitHub Actions `daily` 流水线连续 5 次运行中暴露的**两类核心故障**（采集端 `esrdaily` 顽固 `HTTP 403` 与 Agent 诊断端沙箱复现 `300s` 超时/探针错位/护栏误伤），包含详细现场排查证据、根因剖析与最终代码级解决方案。

---

## 一、 故障现场时间线与现象

在 `2026-11-28`（4 次运行）与 `2026-11-29`（最新一次运行 `#46264691982`）的 GitHub Actions `daily` 工作流中：

1. **采集档（`make daily`）现象**：
   8 个数据源采集组中其余 7 组全部正常落库，唯独 `exportsales+esrdaily` 组每次均出现同一条报错：
   ```text
   == exportsales+esrdaily ==
   [exportsales] 写入 358 行(作物年 2026~2027,key=环境变量个人 key)
   [ERROR] esrdaily 采集失败,跳过: HTTP Error 403: Forbidden
   ```
   导致日度大单表 `esr_daily` 停留在 `2026-11-25`（579 行），漏采了期间新发布的公告（如 `2026-11-27` 的 `export-sales-netherlands`）。

2. **诊断与自愈档（`make agent-day`）现象**：
   * `2026-11-28` 第 1 次运行（`#46119740313`，耗时 14m7s）首次捕获该报错并调用 AI 诊断，定性为 `blind_spot (E_dead)` 记入 `incidents.db` 与 `casebook.md`。
   * `2026-11-28` 随后的 3 次手动重跑（`#46121401422`、`#46125733709`、`#46143808598`，各耗时 ~2m40s）因命中 `incident_store.seen_recent()` 的 **24 小时同模块同错误去重窗口**，直接跳过 AI 诊断。
   * `2026-11-29 12:54 UTC` 最新一次运行（`#46264691982`，耗时 12m7s）距前次已超 24 小时，去重窗口期满，事件再次进入诊断图并发给 AI（`glm-5.3-flash`），产出报告 `20261129-130623-exportsales.md` 与调用留档 `llm-daily-20261129.md`：
     * **异常 1（复现卡死 300s 被强杀）**：`[复现·live] 失败(exit=-9, 300.1s)`，输出尾仅有 `[adapter] 超时 300s`，连 `403` 都没复现出来就被看门狗 `SIGKILL`。
     * **异常 2（探针打错目标主机）**：`[探针] https://api.fas.usda.gov → HTTP 404(源主机层面异常)`——报错的是 `www.fas.usda.gov` 上的 `esrdaily` 网页腿，探针却去探测了 `api.fas.usda.gov` 的 API 网关根路径。
     * **异常 3（AI 第一稿方案被护栏打回重写）**：`[护栏] 第1稿命中红线,打回重写: 『git checkout』...; 『data/backup』...`——AI 为了声明遵守红线，在方案中写了“未提交状态下禁 `git checkout`/reset……`psd_vintage` 与 `data/backup` 保持只读不动”，结果因字面包含红线词子串被护栏打回，多烧了一轮 `propose`（8,631 tokens，耗时 161s）。

---

## 二、 根因深度剖析

### 1. Bug 1 根因：为什么 `esrdaily` 在 GitHub Actions 上顽固报 `HTTP 403`？

查看 `patient/skills/src-esr/collector.py` 可知，`exportsales` 模块有两条完全独立的采集腿：
* **周报腿 `run()`**：请求 `https://api.fas.usda.gov/api/esr/exports/...`，通过 `X-Api-Key` 传参。在 GitHub Actions 中 `collector` 容器由 `compose.yaml` 注入了 `patient/.env` 中的 `FAS_API_KEY`，因此每次都成功写入 358 行。
* **日度大单腿 `run_daily()`（日志腿名 `esrdaily`）**：请求 `https://www.fas.usda.gov/newsroom/search?news%5B0%5D=news_type%3A10106`。
  1. **无状态裸请求丢失 Akamai 会话 Cookie**：实测 `www.fas.usda.gov` 前置了 Akamai CDN/WAF（响应头含 `X-Akamai-Transformed`、`Akamai-GRN`，并下发 `Set-Cookie: ak_bmsc=...` 会话凭证）。原 `_http()` 每次调用 `urllib.request.urlopen(req)` 均是全新的无 Cookie 请求，且缺少现代浏览器导航请求头（`Sec-Fetch-Dest/Mode/Site/User`、`Upgrade-Insecure-Requests`），在 GitHub Actions（Azure 公网机房 IP 段）翻页或连抓时极易被 Akamai 边缘规则判定为异常爬虫而返回 `HTTP 403`。
  2. **403 盲目进入退避重试**：原 `_http(url, retries=3)` 捕获所有 `Exception` 后一律 `time.sleep` 重试 3 次，对 `403/404` 等确定性客户端状态码没有快断。
  3. **缺少容忍窗降级与代理补跑通道**：`esr_daily` 的表新鲜度容忍窗为 **14 天**（`src/registry.py`），但一旦列表页第 0 页遭遇云机房 IP 临时 `403`，`run_daily()` 直接抛出未捕获异常导致整条腿在 `daily.log` 中记为 `[ERROR]`，即便库内数据距今仅 2~4 天也天天触发断源告警。

---

### 2. Bug 2 根因：为什么 Agent 沙箱复现会卡死 300s 超时且探针指鹿为马？

这是本次排查中最隐蔽的**跨层耦合 Bug**（涉及安全隔离、日志归一化与注册表多入口设计）：

1. **安全隔离设计导致 `agent` 容器内无 `FAS_API_KEY`**：
   * 为落实密钥最小权限原则（防止 LLM/Code Agent 窃取业务采集 Key），`.github/workflows/daily.yml` 将 `patient/.env` 保持为宿主机 Runner 属主（`1001:1001`、`0600`），仅通过 `compose.yaml` 的 `env_file` 注入给 `collector` 容器；`agent` 容器（`uid 1000`）既没有 `FAS_API_KEY` 环境变量，也无权读取 `/srv/trade-pulse/.env`。
   * 同时 `src/tools/run_one.py` 的 `_build_subprocess_env()` 严格执行环境变量白名单清洗，子进程同样不含 `FAS_API_KEY`。
2. **日志扫描丢弃了子腿名 `leg`，导致 `run_one` 从头跑了周报腿 `run()`**：
   * `daily.log` 报错原文是 `[ERROR] esrdaily 采集失败,跳过: HTTP Error 403: Forbidden`。
   * `src/tools/read_log.py` 通过 `LEG_ALIASES` 将 `esrdaily` 归一化为 `module="exportsales"` 后，**没有保留原始报错子腿 `leg="esrdaily"`**。
   * 当诊断图 `reproduce` 节点调用 `run_one.run_collector("exportsales")` 时，它按照 `src/registry.py` 中 `exportsales` 的 `entries=("run", "run_daily")` **顺序执行全部两个入口**——先跑周报腿 `run()`，再跑日度腿 `run_daily()`！
3. **`run()` 在无 Key 下回退到 `DEMO_KEY` 并在 429 退避中把 300s 耗尽**：
   * 在 `agent` 沙箱子进程内，`exportsales.run()` 读不到个人 Key，自动回退到公共测试 Key `DEMO_KEY`。
   * `DEMO_KEY` 限额极低（约 20~30 次/小时），而 `_fetch()` 在遇到 `HTTP 429` 时执行 `time.sleep(60 * attempt)`（第 1 次睡 60s、第 2 次睡 120s、第 3 次睡 180s = 360s），加上每次请求间隔 `time.sleep(2)`，导致子进程**在第一条本无故障的周报腿 `run()` 里就直接睡满 300 秒被 `subprocess.run(timeout=300)` 以 `SIGKILL (exit=-9)` 强杀**，根本没走到真正报错的 `run_daily()`！
   * 更糟糕的是，因为子进程是被 `SIGKILL` 强杀的，Python 标准输出缓冲区尚未 flush，所以 `reproduce_tail` 只有一个空的 `[adapter] 超时 300s`，误导了 AI 以为是“403 进入了退避死循环”。
4. **子腿端点未区分导致 `investigate` 探针误探 `api.fas.usda.gov`**：
   * `exportsales` 在 `registry.py` 的主 `endpoint` 是 `https://api.fas.usda.gov`（其根路径 `/` 在正常情况下就返回 `HTTP 404`）。
   * 因为诊断事件丢失了 `leg="esrdaily"`，`investigate` 节点对 `exportsales` 的 `E_dead` 分级去探测了 `https://api.fas.usda.gov` 并得到 `HTTP 404(源主机层面异常)`，而非探测 `esrdaily` 真实对应的 `https://www.fas.usda.gov`。
5. **系统提示词未警示“禁止复述红线词字面”**：
   * `src/llm/deepseek.py` 的 `_PROPOSE` 提示词列出了红线（含 `git checkout`、`data/backup`），但未说明代码护栏 `guardrails.veto()` 是**无上下文的子串硬匹配**。推理模型在写方案时习惯先写一句“遵守红线：严禁执行 `git checkout`、严禁修改 `data/backup`”，结果第一稿必中护栏被打回重写，白白浪费一倍 Token 与两分半钟耗时。

---

## 三、 修复方案与代码改动清单

### 1. 采集端修复（`patient/`，保持 100% 纯标准库零第三方依赖）

* **[patient/skills/src-esr/collector.py](file:///workspaces/trade-pulge-agent/patient/skills/src-esr/collector.py)**：
  1. **引入会话级 `CookieJar` 与现代浏览器导航头**：
     使用 `http.cookiejar.CookieJar()` + `urllib.request.build_opener(HTTPCookieProcessor)` 保持跨请求 `ak_bmsc` Cookie，并在 `_BROWSER_HEADERS` 中补齐 `Upgrade-Insecure-Requests: 1` 及 `Sec-Fetch-Dest/Mode/Site/User` 现代浏览器导航头。
  2. **确定性 4xx 状态码快断**：
     `_http()` 捕获 `urllib.error.HTTPError` 时，若状态码为 `(400, 401, 403, 404, 410)` 则立即上抛，不再做无意义的退避重试。
  3. **`DEMO_KEY` 429 快断防挂死**：
     周报腿 `_fetch()` 中仅在 `key != "DEMO_KEY"` 时对 `429` 执行 `time.sleep(60 * attempt)` 等待；公共 `DEMO_KEY` 触发 429 时立即抛错退出，彻底杜绝沙箱无 Key 环境下睡死 300s。
  4. **14 天新鲜度容忍窗内 403 优雅跳过**：
     在 `run_daily()` 增量模式下，若云机房 IP 访问列表页仍遭遇边缘 CDN `403`，自动查询库内 `esr_daily` 最新公告日期：若距今 `<= 14` 天（在注册表规定的 14 天新鲜度容忍窗内），则打印日志 `[esr_daily] 官网 newsroom 403(云机房边缘限流),表在 14 天容忍窗内...,本轮优雅跳过` 并正常返回；若超过 14 天容忍窗则照常抛出异常触发告警。
* **[patient/tools/daily.sh](file:///workspaces/trade-pulge-agent/patient/tools/daily.sh)**：
  在 `TPA_DAILY_PROXY` 非空时的代理补跑段中新增 `_proxy_leg exportsales run_daily`。
* **[patient/skills/src-esr/SKILL.md](file:///workspaces/trade-pulge-agent/patient/skills/src-esr/SKILL.md)**：
  同步更新技能文档说明。

### 2. Agent 诊断端修复（`src/` & `tests/`）

* **[src/registry.py](file:///workspaces/trade-pulge-agent/src/registry.py)**：
  新增子腿入口映射 `LEG_ENTRIES`（`"esrdaily": ("run_daily",)`、`"ukrbonds-mi": ("run_mi",)`）与子腿专属端点映射 `LEG_ENDPOINTS` / `LEG_HOSTS`（`"esrdaily": "https://www.fas.usda.gov"`）。
* **[src/tools/read_log.py](file:///workspaces/trade-pulge-agent/src/tools/read_log.py)** & **[src/cli.py](file:///workspaces/trade-pulge-agent/src/cli.py)**：
  `read_log.scan()` 在解析 `[ERROR] <腿名> 采集失败` 时保留 `"leg": raw_leg` 字段，并由 `_filter_scan_incidents()` 透传至诊断事件 `incident["leg"]`。
* **[src/tools/run_one.py](file:///workspaces/trade-pulge-agent/src/tools/run_one.py)** & **[src/graph/nodes.py](file:///workspaces/trade-pulge-agent/src/graph/nodes.py)** & **[src/tools/http_probe.py](file:///workspaces/trade-pulge-agent/src/tools/http_probe.py)**：
  * `run_one.run_collector()` 支持 `leg` 参数：当 `leg="esrdaily"` 时仅单跑 `run_daily` 入口，不再连带运行 `run` 周报腿。
  * `nodes.investigate` 优先按 `LEG_ENDPOINTS.get(leg)` 选取探测 URL，并将 `LEG_HOSTS` 纳入 `http_probe` 出站白名单，确保 `esrdaily` 故障精准探测 `https://www.fas.usda.gov`。
* **[src/llm/deepseek.py](file:///workspaces/trade-pulge-agent/src/llm/deepseek.py)**：
  在 `_PROPOSE` 系统提示词中新增“重要写作铁律”，明确告知模型切勿在方案中复述 `git checkout`、`data/backup` 等红线禁用词字面本身，避免第一稿被护栏误杀打回。
* **[tests/test_read_log.py](file:///workspaces/trade-pulge-agent/tests/test_read_log.py)**、**[tests/test_run_one_replay.py](file:///workspaces/trade-pulge-agent/tests/test_run_one_replay.py)**、**[tests/test_security_hardening.py](file:///workspaces/trade-pulge-agent/tests/test_security_hardening.py)**：
  新增子腿保留、子腿专属复现入口路由与子腿探针白名单回归测试，并修复 `test_reality_console_xss_escaped_and_empty_db_safe` 在容器内挂载路径 `/srv/trade-pulse` 下的兼容寻址。

---

## 四、 验证结果

1. **线上真实抓取与 403 降级测试**：
   ```text
   [esr_daily] 新增 54 行活动;库内 53 行,最新公告日 2026-11-27
   [esr_daily] 官网 newsroom 403(云机房边缘限流),表在 14 天容忍窗内(库内 53 行,最新公告日 2026-11-27),本轮优雅跳过
   ```
2. **全量单元测试与双模式判例回放（`make test && make eval-mock`）**：
   * 单元测试：`132 passed in 0.74s`
   * 判例回放（`auto`）：`10/10 PASS`
   * 判例回放（`mock`）：`10/10 PASS`
