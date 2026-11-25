# AGENTS.md — tp-agent 会话入口(自动读取)

trade-pulse 的 agent 化升级(LangGraph,诊断-only v1):把其断源排障剧本
编译为状态机。**完全自含(2026-11-16 继任落地)**——被诊目标随迁本仓
`patient/` 子树(采集器+tp 装载器+config.json+daily.sh+判例档案),
每日采集职责已由本仓接管(collector 容器);../trade-pulse 仓库删除后
一切照常。诊断/改码以只读挂载消费 patient(容器内 /srv/trade-pulse:ro,
路径沿用故消费方代码零改动),永不写主线数据。红线(东财禁用/不绕反爬/
vintage 勿动)在本项目 guardrails.py 代码化强制。继任决策与切换日清单
见 docs/DESIGN.md §17。

## 新会话开工前必读(按序)

1. `README.md` —— 全项目主文档(架构/目录导览/安全模型/双模型模式)
2. `docs/DEVELOPMENT.md` —— 逐文件开发文档(关键符号/依赖/坑;"我想改 X"
   落点速查在其 §3.3)
3. `docs/DESIGN.md` —— 设计决策(改设计先改这里)
4. `docs/PROGRESS.md` —— 进度与待办(**每会话结束前更新**)

## 运行(一切经 Docker,主机零依赖;常用入口已 Makefile 化)

开发阶段为**手动档**(2026-11-16 裁决:cron 四行注释挂起,恢复定时见
DESIGN §17)——采集与诊断都手动触发:

```bash
cd tp-agent
make build          # 改依赖/代码入镜像时
make check          # 环境自检(新人上手第一命令:挂载/数据库/代理/模型)
make test           # 收尾门槛:unit 123 例 + 判例回放 10 例
make daily          # 采集档(九腿采集+控制台+备份)
make batch          # live 并行批(daily.log 断源)
make agent-day     # 诊断+自愈档(扫描+哨兵+批诊断+病历沉淀+强 bug 直修;AUTO_REPAIR=1 或 TPA_AUTO_REPAIR=1 开直修)
make casebook      # 查看历史病历库并导出 scratch/casebook.md
make agent-apply   # 手动修复调试(code agent:LATEST=1 挑诊断史真事件 / 默认 fixture 场景重演;VERIFY=false 关验证)
make restore-db     # 从 Release「snapshots」拉最新数据库快照(新机/Codespace 起步;需 gh)
make publish-db     # 本机当日快照上传到 Release(首次播种/以本机血缘对齐 CI;需 gh)
```

**每日自愈档已上 GitHub Actions,定时触发暂缓**(2026-11-23 起;2026-11-25 诊断+强 bug 直修合一):
`.github/workflows/daily.yml` 在 GitHub 上顺序跑 `make daily` → `make agent-day`
(含历史病历自愈沉淀 + 强 bug 沙箱直修)→ 闸③闸④自动合入(四闸全过经 `[auto-repair]`
提交应用,任一不过降级 Artifact 人审),状态与 `casebook.md` 存 Release「snapshots」
(原独立 `repair.yml` 已合并移除,见 DESIGN §21)。用户裁决先手动测试几天,再配
secret 与定时——`schedule` 段目前注释着,**未经用户明示不要取消注释**
(恢复方式见该文件 `on:` 段)。本地 crontab 四行继续挂起作回退。Codespace
开发环境见 `.devcontainer/`。本地 `make daily` 仍可手动跑——与 CI 是两条
独立血缘,以本机为准时 `make publish-db` 覆盖当日快照。详见 README「在
GitHub 上运行」与 `docs/GITHUB-DAILY-TODO.md`。

## 不可违反的约定

- **回放三模式必须全绿**:`replay`(auto)与 `replay -p mock` 是合并门槛;
  GLM 决策日志(src/evals/journals/)变更后同样要全绿;
- **journal 决策必须"看着 payload 写"**:`replay -p journal` 落 pending →
  读 pending 里的真实上下文(速查行/docstring/证据链)再写决策,禁止照抄
  mock 规则的文案——journal 的价值就是真模型判断;
- **方案文本用正面表述**:veto 是关键词匹配,"不要 XX"式否定句会命中自己
  的红线词(DESIGN §3b);
- **工具白名单 additions 需谨慎**:新工具=新权限,先过 DESIGN.md §6 的分层
  (能力层最小化),写类工具必须走"受审写"设计(v1.5);
- **code agent 仅容器内**:TPA_SANDBOX≠1 必须拒绝(沙箱门);patch 只落
  scratch/patches/;应用分两路(2026-11-24 晚用户裁决四闸全自动):verify+
  重叠窗对拍+补丁后回放+每日限一全过 → CI 经 [auto-repair] 提交自动应用,
  任一不过降级 Artifact 人审;人保留终审与回滚(git revert);编辑规格只许查找-替换对;
- **新增判例 fixture 优先从真实运维素材取**(patient/docs 附录 C / 采集器
  docstring / daily.log 实况),不编造;code journal 的编辑规格必须对着
  pending payload 里的真实源码写;
- **patient/ 是被诊目标**:代码随迁后本会话不改其行为(唯一例外:容器化
  适配段,见 daily.sh 头注释);采集腿增删仍走 registry.py + patient 同步;
- **.env 是密钥位**:DEEPSEEK_API_KEY 由用户填写,代码与文档中不得出现真实 key;
  `patient/.env` 的 FAS_API_KEY(api.data.gov 免费注册)同理——gitignore 不随仓
  分发,**换新机器必须手动搬运或重新申请**(DEMO_KEY 兜底仅约 30 次/时,从零
  回填必烧穿 429,判例 2026-11-20;Codespace 例外:经 Codespaces secret 由
  `.devcontainer/bootstrap.sh` 落盘,Actions 经 repo secret 由 daily.yml 写入);
- scratch/ 是运行时产物(快照库/报告/检查点/pending),gitignore,可随时清空。

## 会话收尾规则

1. `make test`(unit 123 例 + 判例回放 10 例)全绿;
2. 更新 `docs/PROGRESS.md`;
3. 提醒用户 commit(代理不主动提交)。
