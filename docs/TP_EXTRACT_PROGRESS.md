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

## 4. 回来后的下一步操作指引

1. **推送到远端**：本轮改动已提交到本地 `main` 分支，确认文档无误后执行 `git push` 即可同步至远端并生效于每日流水线。
2. **存量历史按需批跑提取**（不修改现网，确认后随时可执行）：
   ```bash
   # 对刚上传的 vnfast / motie 历史原文执行一次批量提取（按 content_hash 幂等，不重复消费 token）
   docker compose run --rm extractor python3 skills/tp-extract/runner.py --sources vnfast,motie --limit 30
   # 如需补齐/清洗历史 korea_flash 存量（含 4 条 12 月错值与缺失 balance）
   docker compose run --rm extractor python3 skills/tp-extract/runner.py --sources korea_flash --include-legacy --limit 30
   ```
3. **定期用更强模型在 Vibe Coding 审计**：
   ```bash
   # 导出包含「原始原文 + 缩减 MD + 完整 Prompt 输入 + LLM 原始输出 + 守门结果」的审计包
   docker compose run --rm extractor python3 skills/tp-extract/runner.py --export-audit --source vnfast --limit 20 --out /srv/trade-pulse/data/audit_vnfast.md
   ```
4. **后续接入新公告文本源（零正则 3 步）**：
   - 新 `src-*/collector.py` 只抓列表与去脚本原文写 `text_archive`；
   - 在 `patient/skills/tp-extract/reduce.py` 增加一份 `ReduceSpec`；
   - 在 `patient/skills/tp-extract/specs.py` 声明一份 `SourceSpec` 并加入 `SPECS`。
