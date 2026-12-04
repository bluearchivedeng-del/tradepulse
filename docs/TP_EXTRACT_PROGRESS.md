# `tp-extract` 通用公告文本语义提取改造进展说明（2026-12-04）

## 1. 背景与问题审视

对全仓 3 条公告文本采集腿（`src-korea/customs.py`、`src-korea/motie.py`、`src-vietnam/fast.py`）与旧版 `tp-verify` 进行了逐行审计，并拉取 Release 快照 `db-20261204.gz` 实测验证，定位到以下核心问题：

- **正则提数脆弱且已在线上产生错账/漏账**：
  - `korea_flash`（376 期）：4 期 12 月收官公报误将全年顺差存入当月、5 期节假日括号同比误存年累计、143 期（38%）`balance_usd` 为 `NULL`（实际就在表内）、351 期（93%）`semis_usd` 为 `NULL`；且 88% 留档混有大量 jQuery/页脚垃圾，HTML 汇总表被拍成空格糊糊。
  - `vn_fast_monthly`（11 期）：2 期实锤错误（`2026-05` 因实站把 `tổng` 拆成 `t ổng`，把进出口总额 `99.07B` 错当进口；`2026-06` 同句覆盖把出口 `50.79B` 抄给了进口）。
  - `korea_motie`（9 期）：旧正则在负号 `-` 下触发 FIFO 队列错位；且 2025-06~2025-11 旧版散文形态全部提取为 0 项。
- **职责耦合与旧 `tp-verify` 缺陷**：
  - 旧 `tp-verify` 既混杂采集提数纠偏又存在 `seen` 跨表 `YYYY-MM` 键碰撞（导致 `motie`/`vnfast` 永远进不了 LLM）、二段守门键 `ValueError` 崩溃、`_text_has_number` 拦死韩语负数却放行 100 倍单位错乱等缺陷。

---

## 2. 本次落地架构（通用 `tp-extract` 技能 + 全链路审计）

将「公告文本语义提取」从采集正则与 `tp-verify` 彻底剥离，收口为独立公共技能 **`patient/skills/tp-extract/`**，并保持 100% 纯 Python 标准库（零第三方依赖）与严格密钥隔离：

```text
make daily:
  1. collector 容器（无模型密钥，仅 FAS_API_KEY + 代理）
     - 12 个结构化源不变；
     - 3 个公告文本采集器（customs.py / motie.py / fast.py）瘦身为：
       列表发现 + 标题/URL 期号定界 + 抓网页去 <script>/<style> → 完整原文存入 text_archive.raw_content
  2. extractor 容器（仅持 TPA_LLM_*，无 FAS_API_KEY）
     - 运行 skills/tp-extract/runner.py：
       ① reduce.py ：raw_content → GFM Markdown（保 <table> 含 colspan/rowspan）→ 按 ReduceSpec 裁剪写回 text_archive.content
       ② engine.py ：零锚定盲提 Prompt（XML 防闭合标签注入，不喂旧值）→ 调 llmc.py（纯标准库 SSE 流式保活）
       ③ 三道硬守门：单位线索与量级界 + 逐字引文（兼容韩/中散空格）与词边界无符号原值锚定 + 源级业务不变式
       ④ 写入业务表（korea_flash / korea_motie / vn_fast_monthly 并同步 partner_monthly 快报行），
          全链路留痕 llm_extract_log（原文/缩减 MD/完整 Prompt 输入/LLM 原始输出/守门结果/模型名）
     - 随后重生成 HTML 控制台与本地库备份

make agent-day: 顺序与逻辑不变（此时业务表已由 tp-extract 填好最新数据）

make verify（verifier 容器，无密钥）:
  - 彻底回归纯确定性跨表/表内守门与控制台徽章刷新（预留未来控制台产出抽检扩展位）
```

### 核心新增与变更文件

| 模块 | 文件 | 职责 |
|---|---|---|
| 新技能 `tp-extract` | `patient/skills/tp-extract/{SKILL.md,reduce.py,engine.py,specs.py,runner.py}` | 通用 HTML→MD 缩减、零锚定盲提引擎、声明式源注册表、`--export-audit` 审计包导出 |
| 公共内核 | `patient/skills/kernel/{db.py,parse.py,llmc.py}` | 幂等迁移审计列（`text_archive.title/raw_content`、`llm_extract_log.*`）、`strip_scripts`、SSE 流式保活 JSON 客户端 |
| 文本采集腿瘦身 | `patient/skills/src-korea/{customs.py,motie.py}`、`src-vietnam/fast.py` | 移除数值提取正则，统一收口为列表发现 + 期号定界 + 完整去脚本原文落 `text_archive` |
| 守门解耦 | `patient/skills/tp-verify/{verifier.py,SKILL.md}` | 回归纯确定性跨表守门（补齐 M 段暂/确漂移、`vnfast` 双边与表内守门、`motie` 覆盖率） |
| 编排与安全 | `compose.yaml`、`Makefile`、`SECURITY.md`、`AGENTS.md` | 新增最小权限 `extractor` 容器接入 `make daily`，保持 `collector` 零模型密钥 |
| 控制台徽章 | `patient/skills/tp-console/sections/eastasia/korea.py` | 修复 `needs_review` 徽章渲染为 `✗` |
| 回归测试 | `tests/{test_text_extract.py,test_annual_context_guard.py,test_cross_verify.py}` | 覆盖缩减、守门、纯 LLM 建行、审计导出、动态注册新源、SSE 流式与三腿原文留档 |

---

## 3. 真实 API（`glm-5.3-flash`）与回归验证结果

所有真 API 实测均在 Release 快照的内存只读副本上进行，**未修改生产库、未读取/输出 `.env`**：

| 测试集 | 样本范围（真实上传数据） | 缩减效果 | 实测结果 |
|---|---|---|---|
| **韩国 KCS（`korea_flash`）** | 17 篇跨 2018~2026 四代版式（7 篇历史疑难 + 10 篇分层常规，119 字段） | 平均 2,177 → 1,114 字（-49%，0 残留 JS） | **17/17 零拦截、0 幻觉**；原库正确字段 100% 吻合（直取百万美元精确表），4 条 12 月年累计错账与节假日同比错账全修，历史 `NULL` `balance` 自动补齐 |
| **越南 NSO（`vnfast`）** | 全部 11 期 `2026-01 ~ 2026-11`（44 字段） | 1.67~2.0 万字 → 1,467~3,029 字（-88%） | **11/11（44/44）全对、0 拦截**；自动修复线上 2 期实锤错账（`2026-05`: `99.07→52.14`，`2026-06`: `50.79→53.43`），与 E02 终值误差 <0.5% |
| **韩国 MOTIE（`motie`）** | 5 期端到端（`2026-10/11` 20 品目表 + `2025-06/07/11` 旧版散文，140 字段） | 1.1~1.3 万字 → 422~1,800 字（最高 -96%） | **5/5（140/140）零拦截**；2026 两期与原库 `20/20` 完全一致；2025 三期（旧正则 0 项）精准提取 11/8/11 个品目且正确映射缩写（`차부품`/`무선통신`/`바이오`）；SSE 流式彻底消除超时 |
| **全量自动化测试** | `make test`（Docker 容器）+ `patient/` 零第三方依赖 AST 检查 | — | **118 passed + 7/7 判例回放通过**（含 `test_security_hardening.py` / `test_prompt_render.py` / `test_eastasia_migration.py`） |

---

## 4. 二轮代码复核、缺陷修复与真实 HTML / 全量历史复测（2026-12-04）

针对首轮实现与实测覆盖盲区（首轮 33 篇真 API 样本均来自旧版已去标签纯文本快照，`_HTMLToMarkdown` 从未在三站真实完整 HTML 上验证），开展了逐行代码复核与实时网页抓取验证，定位并修复了以下阻塞项与加固项：

### 4.1 发现与修复清单

| 级别 | 模块 / 文件 | 发现的问题（均已复现） | 修复方案 |
|---|---|---|---|
| **P0** | `tp-extract/reduce.py` | 1. `_SKIP_TAGS` 含 `<form>` 与 `<option>` 且仅用整型 `_skip_depth`：实测 live `customs.go.kr` 详情页正文包在 `<form>` 内，旧版直接吞掉整篇正文（仅剩 155 字导航头）；任意未闭合 `<option>` 亦会让 `_skip_depth` 永不归零。<br>2. 实测 live KCS 详情页将正文与数据表嵌套在外层布局 `<table>` 内，旧版把内层表格拍扁成单行并转义出 276 个 `\|`，破坏表格结构；单元格用 `" ".join` 导致 `<span>` 拆字。<br>3. `<head><title>` 与前置目录 TOC 可能先命中 `start_patterns`。 | 改用标签栈 `_skip_stack`（移除 `form`/`option`，新增 `head` 并在 `<body>` 隐式闭合）；外层含嵌套表格的布局表按块级流展平并保留内层 GFM 管道表，单元格改为按行 `"".join` 不拆字；`start_patterns` 紧邻停止锚点（TOC）时自动向后寻找真实正文起点。 |
| **P0** | `tp-verify/verifier.py` | `make verify` 对 `korea_flash` 只要满足 `\|bal-(exp-imp)\|≤150`（含 `bal IS NULL`）就无条件 `ON CONFLICT DO UPDATE` 将 `korea_verify` 覆写为 `verified` 并清空 `evidence`，直接抹掉 `tp-extract` 写入的 `corrected`（`✓*`）与 `needs_review`（`✗`）徽章。 | `ON CONFLICT DO UPDATE` 增加条件守卫：原状态为 `corrected`/`needs_review` 时不被 `verified` 覆盖，仅当确定性守门发现 `mismatch`/`needs_review` 时升级覆盖，旧 `mismatch` 修复后仍可恢复为 `verified`。 |
| **P0** | `tp-extract/engine.py`、`specs.py` | 1. 正负号缺少守门：`value=-5.2` + `sign="pos"` 或引文含 `△`/`-`/`감소`/`적자` 却填 `sign="pos"` 均未被拦截。<br>2. `semis_usd` 缺少 `<= exp_usd` 不变式，表行不含 `백만` 时 100 倍误标（如 `1200M → 120000M`）可绕过三道门；`motie` 缺少 `unit_require_in_doc`。<br>3. 裸数字引文（`"10000"`）与跨多行省略号（`"수출 ... 10000"`）可放行；反之 `.00`/`,00` 尾零格式（如 `45,00 tỷ USD`）与韩语弯引号（`‘12.2월` vs `'12.2월`，在 `2018-12-31` 实测中触发）会被误杀。 | 新增值/符号冲突与引文紧邻符号方向校验；`_kf_check_invariants` 增加 `semis_usd <= exp_usd`、`motie` 补齐 `unit_require_in_doc`；要求引文含 ≥2 非数字上下文字符，省略号限制跨距 ≤200 字且跨行 ≤1 行（兼容 MOTIE 双行表）；补齐 `.00`/`,00` 候选并统一弯引号/波浪号归一；`<meta>` 补充大小写不敏感 XML 闭合标签转义；`vnfast` 写入后联动重算次月 `partner_monthly` 快报差值。 |
| **P1** | `src-vietnam/fast.py`、`tp-extract/runner.py`、`llmc.py`、`.github/workflows/daily.yml` | 1. `fast.py` 每日重抓近 2 月会覆写 `text_archive.content` 回原始 HTML。<br>2. `runner.py` CLI 未传 `report_dir`（生产不生成 `extract_report.json`），缺定向 `--keys` 与 `--retry-review`；`export_audit` 截断原始 HTML 前 8000 字全是页头且未兼容 legacy KCS。<br>3. `llmc.py` 末次重试失败后仍多余 sleep；`daily.yml` 步骤名仍写旧文案。 | `fast.py` 改为 `ON CONFLICT` 原文未变时保留缩减 MD；`runner.py` 接入 `report_dir`、`--keys`、`--retry-review`、已提取项 `content` 同步、自适应反引号围栏及审计包去标签全章节视图与 legacy 回退；清理 `llmc.py` 末次 sleep 并同步 `daily.yml` 步骤名。 |

### 4.2 二轮真实 HTML + 全量历史复测结果（`glm-5.3-flash`，全在隔离临时库运行）

| 测试集 | 样本范围与实测耗时 | 缩减效果 | 实测结果 |
|---|---|---|---|
| **三站实时完整 HTML 端到端** | 实时抓取 `customs.go.kr`（`2026-11-30\|M\|prelim`）、`motir.go.kr`（`2026-11`）、`nso.gov.vn`（`2026-11`），3 篇 / 50 字段（`132.7s`） | KCS `179,886 → 2,615` 字（0 转义 `\|`）；MOTIE `207,303 → 657` 字；VNFAST `72,424 → 2,216` 字 | **3/3（50/50）全 `extracted`、0 拦截**：KCS 直取百万美元精确表 `121639 / 73029 / 48609` 与同比/日均全吻合；MOTIE 20/20 品目与原库 `diffs={}`；VNFAST 4/4 与原库完全一致；审计包完整保留原始数据表 |
| **历史快照 `vnfast` 全量** | 全部 11/11 期 `2026-01 ~ 2026-11`（44 字段，`147.6s`） | 平均 `19,374 → 2,273` 字（-88%） | **11/11（44/44）0 拦截**：自动修复 `2026-05`（`99.07 → 52.14`）与 `2026-06`（`50.79 → 53.43`）；其余 9 期全 `verified`（`2026-04` 快报 `48.80B` 确系官方原文，与 E02 终值 `50.64B` 的 +3.77% 为官方修订） |
| **历史快照 `motie` 全量** | 全部 9/9 期（含首轮未测的 `2025-08/09` 与 `2026-08/09`，共 133 品目 / 266 字段，`840.1s`） | 平均 `11,787 → 1,075` 字（-91%） | **9/9（266/266）0 拦截**：2026 四期（`08~11`）全部 `20/20 verified`；2025 五期散文（`06/07/08/09/11`）精准提取 `11 / 8 / 8 / 15 / 11` 个品目（含 `△6.3` / `△4.7` 负同比通过符号守门） |
| **历史快照 `korea_flash` 定向样本** | 全部 4 条 12 月错账（`2018~2021`）+ 6 条跨代样本（`2023~2026`，含 `balance=NULL` / 负同比 / `P1`/`P2`），共 10 期（`614.1s`） | 376 期全量离线缩减 0 空串，平均 `2,177 → 1,114` 字 | **10/10 最终零错账**：`2019/2020/2021` 三条 12 月错账首轮即修复（`39200→2017`、`45600→6944`、`29500→-600`），`2023-07-10` 缺失 `balance_usd` 自动补齐（`NULL→-2276`），5 条常规样本 100% 吻合；`2018-12-31` 首轮暴露弯引号 `‘`→`'` 差异（`43억` 已提对），补充弯引号归一后 `--retry-review` 复跑修复（`70000→4300`） |
| **提取后 `tp-verify` 守门与徽章保留** | 对提取后的历史快照运行全量 `verifier.run`（498 项） | — | 非运价告警由 7 项清零至 1 项（仅剩 `vietnam/2026-04` 官方修订）；全部 5 条 `korea_verify` 的 `corrected` 徽章在 `verifier.run` 后完好保留，未被覆写为 `verified` |
| **全量自动化测试** | `make test`（Docker 容器） | — | **124 passed + 7/7 判例回放通过**（含新增 4 组加固回归用例与 `origin/main` 历史补档用例：未闭合 `<option>` / `<form>` / 嵌套布局表 / TOC / 符号守门 / `.00` / 弯引号 / `semis<=exp` / `verifier` 徽章保留 / `vnfast` 覆写防护与老帖 URL 补档） |

---

## 5. 回来后的下一步操作指引

1. **已推送远端**：两轮改造与修复均已提交并推送至 `origin/main`，次日定时流水线将直接生效。
2. **存量历史按需批跑提取**（不修改现网，确认后随时可执行）：
   ```bash
   # 对 vnfast / motie 全部历史原文执行批量提取（按 content_hash 幂等，不重复消费 token）
   docker compose run --rm extractor python3 skills/tp-extract/runner.py --sources vnfast,motie --limit 30
   # 定向清洗 4 条 12 月 KCS 历史错账（精确命中，无需扫全量 376 期）
   docker compose run --rm extractor python3 skills/tp-extract/runner.py --sources korea_flash --include-legacy \
     --keys "2018-12-31|M|final,2019-12-31|M|prelim,2020-12-31|M|prelim,2021-12-31|M|prelim"
   # 如需重跑历史上标记为 needs_review 的条目
   docker compose run --rm extractor python3 skills/tp-extract/runner.py --retry-review --limit 20
   ```
3. **定期用更强模型在 Vibe Coding 审计**：
   ```bash
   # 导出包含「去标签全章节原文 + 缩减 MD + 完整 Prompt 输入 + LLM 原始输出 + 守门结果」的审计包
   docker compose run --rm extractor python3 skills/tp-extract/runner.py --export-audit --source vnfast --limit 20 --out /srv/trade-pulse/data/audit_vnfast.md
   ```
4. **后续接入新公告文本源（零正则 3 步）**：
   - 新 `src-*/collector.py` 只抓列表与去脚本原文写 `text_archive`；
   - 在 `patient/skills/tp-extract/reduce.py` 增加一份 `ReduceSpec`；
   - 在 `patient/skills/tp-extract/specs.py` 声明一份 `SourceSpec` 并加入 `SPECS`。
