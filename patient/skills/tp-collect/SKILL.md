---
name: tp-collect
description: trade-pulse 数据采集与断源排障指南。当采集任务报错、main.py status 显示某表新鲜度停滞、上游数据源 URL 或页面结构变更时使用。流程：定位断源 → 单跑复现 → 按修复阶梯（A 端点 / B 配置 / C 解析 / D 端点重发现 / E 镜像或盲区）处置 → 验证闭环。速查表见同目录 collectors.md。
---

# tp-collect：数据采集与断源排障

系统包含 15 个独立数据源技能（`skills/src-*/collector.py`，经 `tp/` 装载器按 `tp.<装载名>` 调用）：粮食/海运源 8 个 + 东亚外贸快源 7 个（`src-korea*`/`src-taiwan*`/`src-vietnam`/`src-vnfast`，2026-12-01 迁自 ship-pulse，`src-koreahs` 与 `src-koreaten` 于 2026-12-02 退役，密钥与代理约定见仓库 `docs/EASTASIA_MIGRATION.md`）。日常采集由 `main.py _safe` 实施单源故障隔离，排障与修复始终以单个源技能为最小单元推进。

## 核心原则

1. **优先读取源技能规格**：修改某采集器前，先阅读对应 `skills/src-*/SKILL.md` 与 `collector.py` 顶部 docstring，了解端点结构、解析守卫与已知异常形态；跨源定位见同目录 `collectors.md`。
2. **修复阶梯从轻到重，命中即停**：完成修改后必须单跑复现并确认数据落库。
3. **严守工程约束**：保持纯 Python 标准库实现，遵守站点合规边界与历史档案保护要求。

## 第 0 步：定位断源

- **采集日志**（`data/logs/daily.log`）：查找 `[ERROR] <module> 采集失败,跳过: <异常>` 或代理补跑失败行。
- **表级新鲜度**：执行 `python3 main.py status`，对照 `collectors.md` 的「落表」列反查责任模块。
- **页面定位**：若控制台某节缺数或滞后，通过 `tp-console` 技能的章节映射表定位对应采集器。

## 第 1 步：单跑复现

仅针对目标模块运行，不触发全量采集：

```bash
python3 skills/tp-collect/scripts/run_one.py <module>              # 标准单跑
python3 skills/tp-collect/scripts/run_one.py newswatch --proxy     # 受限网络走代理
```

`run_one.py` 以幂等方式单跑指定采集器并自动回显各表最新日期。在受限网络环境下，`newswatch`、`ukrbonds` 以及东亚腿 `taiwan`、`taiwanitem`（另含 `koreacustoms`/`taiwan` 的 Google News 外部验证）需配合 `--proxy`（或 `https_proxy` 环境变量，`tools/daily.sh` 经 `TPA_DAILY_PROXY` 注入）运行；海外或云端环境可直接运行。`koreakcs` 在代码内显式直连，不受代理影响。

## 第 2 步：修复阶梯（按序排查）

| 级别 | 典型症状 | 处置方式 |
|---|---|---|
| **A 端点级** | 404 / 301 / 空响应 / 超时（源站路径迁移或参数越界） | 用 `curl -sL -w "%{http_code}"` 探测新旧端点，核对分页/查询参数后更新模块常量或请求逻辑 |
| **B 配置级** | 上游字段 ID、行号、列名或代理配置变化 | 更新 `config.json` 对应配置节或代理环境配置 |
| **C 解析级** | HTTP 200 但写入 0 行或数值异常（HTML / CSV / JSON 格式调整） | 留存原始响应样本核对结构，更新解析规则与字段守卫 |
| **D 端点重发现** | 页面改版为前端动态渲染或接口迁移 | 先验证直接 HTTP 请求是否可达；若确需从页面重发现 JSON/XHR 接口，应固化为标准库直接请求，不将浏览器库引入采集链 |
| **E 源不可达** | 官方下线、付费墙或强反爬限制 | 切换至公开官方镜像，或在文档中声明为已知数据盲区，不绕过站点限制 |

### 采集器公共不变式

修改任意 `collector.py` 时须保持以下约束：

- **幂等写入**：统一使用 `upsert_many()`，重复执行不产生脏数据。
- **重试与退避**：区分间歇性网络/服务端错误（指数退避）与网关硬拒绝（避免盲目重试）。
- **增量重叠窗**：增量拉取与全史回填分道，保持尾形缺口可次日自动自愈。
- **结构守卫**：保留表头列位、完整性与量纲校验，防止上游静默变更污染历史分位。
- **异常上抛**：采集器内部不吞掉关键失败异常，交由外层 `_safe` 统一捕获与告警。例外：东亚快源采集器沿用 ship-pulse 的「单项失败不拖垮整腿」策略（单月/单表/单附件失败时打印 `失败:`/`失败(`/`页失败` 后继续，退出码仍为 0），Agent 侧依赖 `src/tools/run_one.py` 的静默失败标记（`_SILENT_FAIL_MARKERS` / `detect_silent_failure`，供 `run_one.run_collector` 复现判定与 `src/graph/shortcuts.py` / `nodes.py` 快结守卫共用）识别这类输出——修改这些采集器的失败日志措辞时须同步该标记表。

## 第 3 步：验证闭环

1. 单跑目标采集器退出码为 0 且写入预期记录。
2. 核对 `python3 main.py status` 中对应数据表的最新日期已恢复。
3. 若改动波及控制台输出，执行 `bash skills/tp-console/scripts/accept.sh` 验证页面与导出文件一致性。

## 工程红线

- **数据源合规**：禁用受限商业镜像源；不绕过验证码、登录墙或客户端签名验证。
- **历史快照保护**：`psd_vintage` 与 `data/backup/` 不可中断或删除；严禁在生产库执行清库操作。
- **纯标准库**：采集器与控制台禁止引入第三方 Python 依赖（如 `playwright`、`selenium`、`requests`）。
- **配置保护**：修改 `config.json` 时使用精确编辑，避免粗暴重置覆盖本地变更。

## 速查索引

全部 15 个现役采集器的端点、落表与注意事项见同目录 [collectors.md](collectors.md)。
