# 全量重构上线后次日核验与收尾清单（2026-12-08）

> 用途：供次日 `.github/workflows/daily.yml` 跑完一轮真实生产采集后，配合 AI 快速完成**生产首跑核验 → `scripts/snapshot.sh` 存量迁移分支退役 → 临时审计文档清理**三步收口。

---

## 一、2026-12-07 已完成基线（无需重复）

- **全量审计修复与重构已推送 `origin/main`（`fef199f..e32d571`）**：
  - `77eb66e`（P0）、`c819a2b`（L1）、`204fffa`（L2·代码）、`19ecfc3`（L2·基建测试）、`9d73e36`（L3·`grain/` 拆分与常量下沉）、`6d4a0d3`（L3·全仓卫生）、`e32d571`（`docs/FULL_AUDIT_20261207.md` §十执行记录与 9 项决策补录）。
- **CI 已通过**：`.github/workflows/ci.yml` 已在 `e32d571` 上跑绿（26s）。
- **环境卫生已收口**：
  - 本地 `origin` 已更新至新仓库地址 `https://github.com/bluearchivedeng-del/tradepulse.git`；
  - GitHub Actions 与 Codespaces 仓库级 Secrets 已删除退役的 `COMTRADE_KEY`、`TPA_CODE_API_KEY`，仅保留 `DEEPSEEK_API_KEY` 与 `FAS_API_KEY`（`KOREA_AI_API_KEY` 本就不存在）。

---

## 二、步骤 1：核验生产 `daily.yml` 首跑与控制台页面

### 1.1 检查流水线运行结果
```bash
gh run list --workflow daily.yml -L 3
# 若有告警或异常，查看具体日志与产物：
# gh run view <RUN_ID>
```
重点确认：
- `collector`、`extractor`、`verifier`、`agent` 四个阶段全部成功；
- `verify_report.json` 与控制台 `summary.json`、`index.html`、`charts/*.svg` 正常生成并上传；
- 若本地已同步生产库 `patient/data/trade_pulse.db`，可补跑一次 `bash patient/skills/tp-console/scripts/accept.sh`。

### 1.2 控制台肉眼抽查清单（重点覆盖本轮 P0 与 L3 改动）
- [ ] **§三 国别月度物量（TradeNow）**：核对月度同比数值合理（P0-1：已修复去年同月精确匹配，不再错取 13 个月前）；主图与近 6 月放大图均使用 3 月均线（P0-2）。
- [ ] **`summary.json`**：异常聚焦条目仅包含 `cat` / `title` / `pri` / `st`，不含 `<figure>` HTML 与内部排序键 `dev`（P0-3）。
- [ ] **§五 对华粮食装船 & §六 全球粮食供需与库存时钟**：`grain/` 拆包重构后表格、微柱、WASDE 修订考古、滚动修订与 FAS circular 渲染完整（L3-1）。
- [ ] **§七 乌主权债双折线图**：末端圆点精准落在折线终点上，相邻标注避让无重叠（P0-7）。
- [ ] **§八 东亚外贸晴雨表（韩/台/越）**：验证徽章正常展示（含 `needs_review`），无未知原文或截断 HTML 实体（P0-4）；韩国 `7408` / `854460` / `45100` / `45200` 中文品名与映射准确（P0-9）。
- [ ] **§九 生成时钟与数据源发布状态**：各数据源日期与状态列正常（P0-6）；核对新增的「公告文本腿 · 原文留档与语义提取状态」附表（`korea_flash` / `vnfast` 原文留档至、语义提取至、状态及 `needs_review` 告警行；顺便观察 `needs_review` 实际条数，作为是否需后续再引入 `tp-extract-reason-console` 剩余 `reason` 补救的依据）。

---

## 三、步骤 2：核验双层 Release 切换并收口 `scripts/snapshot.sh`

### 2.1 核验线上 Release 状态
```bash
bash scripts/snapshot.sh list-archive
gh release view snapshots --json assets --jq '.assets[].name'
```

### 2.2 满足以下两个条件后，执行代码收口
- [ ] 公开 Release `snapshots` 仅剩最新 1 期 `db-YYYYMMDD.gz`、`console-YYYYMMDD.tar.gz`、`incidents.db`（无更早的 `db-*.gz`，无历史遗留 `llm-*.md`）；
- [ ] 草稿 Release `snapshots-archive` 已创建且包含滚动历史 `db-*.gz`。

### 2.3 `scripts/snapshot.sh` 收口动作
- [ ] 在 `prune_latest()` 中移除一次性存量迁移逻辑（移除 `arch_names`、`cutoff`、`mig_dir` 查询与 `if printf ... ^db-...` 下载再上传迁移分支，保留直接删除旧公开资产逻辑）；
- [ ] 将 `prune_latest()` 的资产名正则从 `^(db-[0-9]{8}\.gz|console-[0-9]{8}\.tar\.gz|llm-[a-z0-9_-]+-[0-9]{8}\.md)$` 收敛为 `^(db-[0-9]{8}\.gz|console-[0-9]{8}\.tar\.gz)$`（同步更新注释）；
- [ ] 运行 `bash -n scripts/snapshot.sh` 确认语法无误。

---

## 四、步骤 3：审计确认后清理临时文档

- [ ] 抽查确认 `docs/FULL_AUDIT_20261207.md` §10.2 中的 **9 项工程决策**均无需回退或微调；
- [ ] 删除两份临时过程文档：
  - `docs/FULL_AUDIT_20261207.md`
  - `docs/POST_RUN_CHECKLIST_20261208.md`（本文件）
- [ ] 确认 `docs/` 目录为空后，同步删除 `.dockerignore` 中的 `docs/` 行；
- [ ] （可选）如确认不再使用个人 IDE 目录忽略项，清理 `.gitignore` 中的 `.zcode/`；
- [ ] 运行 `make test` 与 `flake8` 全绿后，提交并推送收尾 commit。

---

## 五、次日新会话可直接复制的开场指令

> 请先阅读 `docs/POST_RUN_CHECKLIST_20261208.md` 和 `docs/FULL_AUDIT_20261207.md` §十。今天的 `daily.yml` 已经跑完了，请帮我按清单执行：
> 1. 核查最近一次 `daily.yml` 运行状态和 `scripts/snapshot.sh list-archive` 资产状态；
> 2. 若公开 Release `snapshots` 已完成双层切换且无旧资产残留，收口 `scripts/snapshot.sh` 移除一次性迁移分支与遗留 `llm-*.md` 正则；
> 3. 结合我对控制台页面的反馈确认无回退需求后，删除两份临时审计文档与 `.dockerignore` 中的 `docs/`，跑完 `make test` 并提交推送。
