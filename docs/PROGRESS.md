# tp-agent 进度档案(每会话结束前更新)

## 2026-11-25(三) · 三轮:历史病历库(Casebook) + 诊断后强 Bug 直修一体化闭环(DESIGN §21)

- **用户裁决(三项全采纳推荐方案)**:
  1. 诊断后遇到确认「强 bug」直接触发修复,不再单独手动跑修复 Action——自动修复主链并入 `.github/workflows/daily.yml`,删除独立 `.github/workflows/repair.yml`(本地仍保留 `make agent-apply` 手动调试);
  2. 分层触发门槛:400/404/301/解析异常等确定性破损且复现失败 → 当场直修;429/超时/5xx/连接断开等疑似瞬时波动 → 首次记入 `observing` 病历观察,次日无报错且表新鲜则自动归档为 `transient_no_fix`(无需改码),跨 ≥2 天持续复现或表超新鲜度容忍窗才升级强 bug;叠加 72h 修复冷却防反复烧 token;
  3. 结构化病历存入现有 `scratch/incidents.db`(`casebook` + `repairs` 表,老库自动幂等迁移),每次运行导出人类可读 `scratch/casebook.md` 同步上传 Release「snapshots」(`scripts/snapshot.sh publish`,非日期持久资产不被 30 天清理误删)。
- **代码实现**:
  - `src/tools/incident_store.py`:新增 `error_signature()`(保留 HTTP 状态码、归一动态数字/日期/hex)、`is_flaky_error()`、`casebook`/`repairs` 表与老库迁移、`mark_recovered_cases()`(次日自愈自动沉淀 `transient_no_fix`)、`lookup_case()`、`casebook_for_module()`、`record_repair()`、`mark_repair_applied()`、`in_repair_cooldown()`、`export_casebook_md()`;离线 replay 守卫全程隔离零污染;
  - `src/graph/nodes.py` & `supervisor.py`:`ingest` 新增历史瞬时病历短路(`casebook_transient_close`,表超窗自动打破短路);`transient_episode_reported` 覆盖病历已证实瞬时错;`classify`/`propose` 注入 `casebook_matches` 反哺诊断;worker 返回 `reproduce_ok`/`fix_proposal`/`full_error` 供内存直修复用(免二次诊断);
  - `src/codeagent/runner.py` & `provider.py` & `src/llm/deepseek.py`:新增纯函数 `classify_strong_bug()` 分层准入器;`run_code_agent` 注入 `casebook_history` 并在 `daily` 下调用 `code_edit` 时自动切 `TPA_LLM_TRACE_TAG=repair` 分开留档;
  - `src/cli.py` & `Makefile` & `.env.example` & `src/config.py`:`cmd_agent_day` 串联「自愈沉淀 → 强 bug 判定 → 沙箱直修与闸①② → 落盘 `READY-AUTO-APPLY.json` → 导出 `casebook.md`」;新增 `cli casebook` / `make casebook` 与 `cli mark-applied`;
  - `.github/workflows/daily.yml`(并删 `repair.yml`)与 `scripts/snapshot.sh`:同 job 顺序跑采集 → 诊断+强 bug 闸①② → 闸③(补丁后 `make test && make eval-mock`)+闸④(每日限一,`fetch-depth: 20` 防浅克隆漏判)自动 `[auto-repair]` 推送并回写 `casebook` → `snapshot.sh publish` 上传快照/`incidents.db`/`casebook.md`/双档 `llm-*.md`。
- **单测与文档**:新增 `tests/test_casebook_autorepair.py` 19 例,同步 `DESIGN.md`(§21)、`README.md`、`AGENTS.md`、`DEVELOPMENT.md`、`GITHUB-RUNBOOK.md`、`GITHUB-DAILY-TODO.md`。
- **验证**:`daily.yml`/`ci.yml`/`compose.yaml` YAML 解析全过、`bash -n scripts/snapshot.sh` 通过、`make test`(unit **123** + 回放 auto **10/10**)与 `make eval-mock`(**10/10**)全绿。

## 2026-11-25(三) · 二轮:项目定型精简清理(退役 Langfuse / proxy-relay / catchup.sh / STRUCTURE.md / grain_daily 空表与本地旧残留)

- **本地运行时残留清理(共释放 ~137 MB,均属 gitignore 产物)**:
  - 清空 `scratch/` 2026-11-20 测试残留(~78 MB,保留 `.gitkeep`;正式诊断史与快照由 Release「snapshots」持久);
  - 删除 3 个已退役/移除技能在磁盘遗留的 `__pycache__` 空壳目录(`patient/skills/{src-bdry,browser-to-curl,tp-retire}`);
  - 清空 `patient/reality_console/`(~24 MB)与 `patient/data/`(~34 MB)的 2026-11-20 早期回填测试残留(保留 `.gitkeep`;需真数据时 `make restore-db` 从 Release 拉最新库);
  - 清理全仓 `__pycache__/` 与 `.pytest_cache/`。
- **退役不再使用的功能与冗余文件(用户裁决"项目基本定型,不再使用的都可删除")**:
  - **自托管 Langfuse 栈整套退役**:删除 `src/tracing.py`、`docker/requirements.txt` 中的 `langfuse` 依赖、`compose.yaml` 四个 `langfuse-*` 服务及 `volumes`、`Makefile` 的 `trace-up`/`trace-down`、`.env.example` 的 `LANGFUSE_*` 段,并清除 `build.py`/`supervisor.py`/`cli.py`/`evals/runner.py`/`codeagent/runner.py` 中的无用 `Tracer`/`TracedLLM` 挂钩(AI 调用观测已由 `llm-*.md` Markdown 留档+Release 取代,DESIGN §20);
  - **本地 Clash `proxy-relay` sidecar 退役**:删除 `src/tools/proxy_relay.py` 及 `compose.yaml` 中 `proxy-relay` 服务与 `depends_on`/`extra_hosts`(避免云端/开源环境空跑 `network_mode: host` 监听 `0.0.0.0:7898`);`src/config.py` 与 `.env.example` 的 `TPA_PROXY` 默认置空(直连形态);`patient/tools/daily.sh` 在 `TPA_DAILY_PROXY` 显式为空时静默跳过代理补跑段(消除 CI/Codespace 日志噪音;宿主机未设变量仍回退 `127.0.0.1:7897`,标准代理 URL 仍可直填);
  - **个人本地遗留与过时文档清理**:删除 `patient/tools/catchup.sh`(同步更新 `src/cli.py` 断链告警文案、`src/tools/read_log.py` 与 `patient/skills/README.md`)与过时重复文档 `docs/STRUCTURE.md`;
  - **空表清理**:摘除 `patient/skills/kernel/db.py` 中 FRO 退役后零消费的 `grain_daily` 建表空壳,同步 `patient/skills/kernel/SKILL.md`(13 张现役表=12 freshness 表+`ports_meta`),经 SQLite `:memory:` `executescript` 验证通过。
- **保留确认**:`docs/GITHUB-DAILY-TODO.md`(仍含待执行的定时/开源清单)、`src/evals/fixtures/007-008`(现役 `market` 停采回归判例)、`src/evals/compare.py` 与 `accept.sh`/`run_one.py` 运维脚本继续保留。
- **验证**:`patient/skills/kernel/db.py` SCHEMA 经 SQLite `:memory:` 验证 13 表全过(无 `grain_daily`)、`bash -n patient/tools/daily.sh` 通过、全仓 66 个 `.py` AST 解析无误且零残留引用;`make test`(unit **104** + 回放 auto **10/10**)与 `make eval-mock`(**10/10**)全绿。

## 2026-11-25(三) · 一轮:daily 实跑全绿(2m53s) + AI 调用完整输入输出 Markdown 留档并分档传 Release

- **Actions `daily` 实跑(Run `#45572260829`,手动触发)**:全绿成功,总耗时 **2m53s**
  (昨日 12m49s → 2m53s:镜像走 gha 缓存 + 7 组并行采集 + `FAS_API_KEY` 生效 +
  全源健康)。7 组全通无断源(portwatch 499/429 已自愈,exportsales 走个人 key
  写入 353 行);诊断档 `断源 0 | 哨兵 0 | token 0`(无 AI 调用);快照与控制台已上传
  Release「snapshots」(`db-20261125.gz` / `incidents.db` / `console-20261125.tar.gz`)。
  *(注:Codespace 内置 `GITHUB_TOKEN` 仅具备 `actions:read` 权限,触发 `workflow_dispatch`
  报 HTTP 403,需网页手动触发或另行 `gh auth login`。)*
- **AI 调用完整输入输出留档(用户裁决"偏好人看的 md,然后分开放",DESIGN §20)**:
  - `src/config.py`:新增 `llm_traces_dir()` / `llm_trace_enabled()`(`TPA_LLM_TRACE`,
    默认开启)/ `llm_trace_tag()`(`TPA_LLM_TRACE_TAG`,默认 `local`);
  - `src/llm/provider.py`:在公共引擎 `call_openai_json()` 的 `finally` 中线程安全
    落盘 `scratch/llm-traces/llm-<tag>-YYYYMMDD.md`——一次覆盖诊断 AI(`classify`/
    `propose`)与修复 AI(`code_edit`),完整记录 `system_prompt`、XML `user_content`、
    逐次尝试回复(含 `reasoning_content` 推理过程、校验重试与自愈反馈、HTTP 错误体、
    `ReadTimeout` 失败)、耗时与 token;反引号围栏按正文自适应(防 `SKILL.md` 内嵌
    ```` ``` ```` 破版);绝不落盘 API key 与请求头;落盘异常静默吞掉不拖垮主链路;
  - `src/cli.py`:`agent-day` / `apply` 在未显式配置标签时默认设 `daily` / `repair`,
    本地与 CI 分档命名一致;
  - `scripts/snapshot.sh`:新增 `publish-trace [tag]` 子命令与 `upload_traces()`,
    `publish` 自动附带上传 `llm-daily-*.md`(同日 `--clobber` 覆盖,无调用静默跳过),
    `prune` 30 天滚动清理同步覆盖 `llm-<tag>-YYYYMMDD.md`;
  - `.github/workflows/daily.yml` 与 `repair.yml`:分别写入 `TPA_LLM_TRACE_TAG=daily`
    / `repair`,步骤摘要标注 Release 文件名;`repair.yml` 增加 `if: always()` 上传步
    `snapshot.sh publish-trace repair`(即便 `code_edit` 超时失败也能在 Release 看到
    实际发出的完整 prompt 与载荷规模);`.env.example` 与 README/DESIGN/DEVELOPMENT 同步;
- **验证**:新增 `tests/test_llm_trace.py` 7 例(围栏自适应/完整内容与零密钥泄漏/
  校验重试/ReadTimeout 失败留档且不重发/daily 与 repair 分文件/开关关闭/落盘异常隔离);
  `make test` unit **104** + 回放 auto **10/10** + `make eval-mock` **10/10** 全绿;
  `bash -n scripts/snapshot.sh` + 桩测试验证 `publish`/`publish-trace`/`prune` 三路径全过;
  `scratch/llm-traces/` 未被评测污染;
- **诊断 AI 统一改用 `glm-5.3-flash`(用户裁决)**:`.env.example`、`daily.yml` 与本机
  Codespace `.env` 均将 `TPA_MODEL` 切为 `glm-5.3-flash`(与 `repair.yml` /
  `TPA_CODE_MODEL` 对齐,端点 `https://api.z.ai/api/paas/v4`;需要用 `glm-5.3` 做
  金标准对照时临时改 `.env` 即可);
- **开源前全仓体检与收口(用户令"检查并把所有细节修复好,未来会开源")**:
  - **Workflows**:①`ci.yml` 限 `push.branches: [main]`(防 `snapshots` tag 误触发)、
    对 `docs/**` / 根文档加 `paths-ignore`(刻意保留 `patient/skills/**/*.md` 供单测)、
    补 `permissions: contents: read` 与 `concurrency` 取消过时 run;②`daily.yml` 补
    fork 守卫(`if: github.event_name != 'schedule' || github.repository == ...`,
    `schedule` 仍按约定保持注释);③`repair.yml` 修复 `apply` 合法返回 0 但无补丁
    (无 needs_human / 已自愈 / code agent 合法拒绝)时 `ls *.patch` 在 `set -eu` 下
    崩溃误红的 bug;
  - **隐私脱敏与安全**:移除 `patient/docs/README.md` 末尾个人 Tailscale 主机名/IP
    与远程桌面段落;脱敏 `docs/PROGRESS.md` 中运营商 IP 前缀与个人工作区名;加固
    `.gitignore`(补 `.env.*` / `*.db` / `*.sqlite*` / `*.key` / `*.pem` / `.DS_Store`);
    新增标准 `SECURITY.md`;扫描 131 个跟踪文件与 git 历史确认零 API key 泄漏;
  - **文档同步**:更新 `AGENTS.md` / `README.md` 单测计数(→104 例),刷新
    `docs/GITHUB-RUNBOOK.md` 与 `docs/GITHUB-DAILY-TODO.md` 为现态与开源切换清单
    (注:`LICENSE` 需用户拍板协议类型后再补;git 历史旧 commit 留痕已如实提醒)。

## 2026-11-24(二) · 十五轮:四闸全自动落地 + 端点/超时排查收敛 + 账单事故(会话收尾)

- **四闸全自动(用户裁决,承接"重叠窗验证数据正确性"的确认)**:
  闸②重叠窗对拍 `codeagent/canary.py`(验证快照库=生产库副本+补丁采集器
  回写 → 同键值与生产库全量比对;可比行<3=证据不足、不一致率>20%=不过;
  刻意改值的正确修复也被拦=失败方向倒向人审)+ runner 挂接 + cli 退出码 3
  (对拍未过=提案降级);闸③闸④在 repair.yml:git apply 补丁到代码树跑
  make test 三模式 + 每日限 1 个 [auto-repair] 提交,全过自动 commit 推送
  (GITHUB_TOKEN 推送不触发 workflow);permissions 升 contents: write;
  单测 6 例(tests/test_canary.py:量纲爆表/个别修订放行/证据不足/容差/
  无表失败)。记档:AGENTS 红线改写、DESIGN §9、README;
- **用户原议"Google 检索抽查对值"**:数值型序列搜不到精确值+撞反爬红线,
  其精神(独立真值抽查)由对拍闸承接(DESIGN §9 记档);
- **第四轮(国际端点+flash)仍 code_edit ReadTimeout 300s**:z.ai 与
  bigmodel 双端点、5.3 与 flash 双模型、3 次与 1 次重试——三变量全排除,
  大请求(全源码+SKILL.md)必挂、小请求(诊断)恒通;**根因未明,排查续
  2026-11-25**(候选方向:非流式长生成的服务端保持/CI 网络路径对大
  payload 的处理;本机复现被用户叫停)。超时不重发已验证生效(run3/4
  耗时构成=诊断+单次 300s);
- **账单事故与判例**:用户发现 z.ai API 现金奖包持续扣费,排查发现本机
  **漏网容器**(取消前台 Bash 只杀了 docker 客户端,agent-run 容器存活
  继续调 API)——已 docker stop 清除;判例=本机跑模型调用试验必须以
  docker stop 收尾或加超时。钱包卫生建议已给用户:tp-agent 单独 key
  小额度隔离实验爆炸半径(待用户操作);
- **明续清单**:①code_edit ReadTimeout 根因(本机最小成本复现→分流
  网络路径/请求形状;若请求形状问题考虑流式或裁剪 payload);②四闸
  端到端首验(仍无一份真 patch);③错误消息"连续 N 次"未反映实际
  尝试次数(超时 break 后文案失真,小改);④悬而未决:daily/repair 的
  schedule 恢复、控制台孤儿分支、newswatch②段 CI 直连被重置。

## 2026-11-24(二) · 十四轮:端点正名 api.z.ai(用户澄清"key 即国际站")+ 修复档三轮复盘

## 2026-11-24(二) · 十四轮:端点正名 api.z.ai(用户澄清"key 即国际站")+ 修复档三轮复盘

- **三轮复盘**:flash 首秀半好半坏——诊断全通且快(needs_human/A_endpoint
  与金标准一致,不再超时),超时不重发生效(470s=诊断~170s+code_edit 仅
  一次 300s,旧代码会是 3×300s);code_edit 仍 300s ReadTimeout;
- **根因(用户澄清)**:所用 key 是**国际站**的,而 .env/repair.yml 端点
  一直写着国内站 open.bigmodel.cn——国内站对美国机房的长请求挂起
  (诊断小请求能过、code_edit 大请求必挂,三轮全中此模式)。实测两站
  同 key 双通(models 均 200 且含 glm-5.3/flash),端点统一切
  `https://api.z.ai/api/paas/v4`(repair.yml/.env/.env.example 三处);
- **判例**:海外 runner 调智谱必须走国际站;国内站长请求(非流式,
  全生成完才回字节)在跨洋链路上挂起,与模型速度无关;
- **自动化闸门设计讨论(进行中)**:用户提出"随机抽查+Google 检索对值"
  的验证 skill;助手回应——对数值型序列 Google 检索不可行(搜不到
  精确数值+撞反爬红线),其精神(独立真值对拍)由**重叠窗对拍闸**承接:
  修复后采集器回拉 12 天重叠窗,同日期值应与库内历史一致,量纲/解析/
  串号类错误当天即爆表;四闸全自动方案(verify+对拍+回放+限额自停)
  待用户最终裁决。

## 2026-11-24(二) · 十三轮:修复层降本两刀(用户裁决"必须降低成本",选"全换 flash")

## 2026-11-24(二) · 十三轮:修复层降本两刀(用户裁决"必须降低成本",选"全换 flash")

- **刀一 ReadTimeout 不重试(provider.py)**:读超时即 break 放弃——请求已
  送达,服务端会完整生成并计费,重发=同一次生成付 N 遍且大概率再超时
  (判例:code_edit 120s×3 三倍计费即 ~$1 大头);连接类错误未送达不计费,
  保留重试。最坏成本 3 倍→1 倍,零质量代价;
- **刀二 修复层全换 glm-5.3-flash(约 1/10 价,用户三选一裁决)**:repair.yml
  内 TPA_MODEL 与 TPA_CODE_MODEL 均覆写为 flash(**仅此 workflow**——
  本地 eval/compare 金标准 apparatus 保持 5.3,尺子不换)+ 本地 .env
  TPA_CODE_MODEL + .env.example 模板默认。敢换的结构性理由:patch 只是
  提案,人审 + make test 回放回归门两道免费质量闸兜底;干净一轮 ≈ 几分钱,
  最坏(超时即弃)≈ 一毛内。质量不足的回退路径:分层(诊断 flash+改码
  5.3)或全回 5.3;
- 成本结构备忘:code_edit 全源码+SKILL.md 大载荷深度推理是大头(~7-8 成),
  诊断 2 小调用次之;判定"质量不足"的观察点=find 片段命中率/编辑被拒率
  /人审打回率,连续数轮异常再回退;
- **修复档第二轮(latest 首战,旧代码 bdf1b72)= 改前成本样本**:`--latest`
  选择器首次实战(选中事件 #2 exportsales 403),真模型诊断全通
  (needs_human/E_dead,300s 窗足够);code_edit 再撞 ReadTimeout×3
  (5.3 思考超 300s,CI 链路慢放大)→ 无 patch,19 分钟。此形态即两刀
  所杀:flash 思考快应在窗内完成,超时不重发最坏只付一遍。

## 2026-11-24(二) · 十二轮:修复档接真事件(apply --latest,用户裁决"要加上")+ 首跑 success

## 2026-11-24(二) · 十二轮:修复档接真事件(apply --latest,用户裁决"要加上")+ 首跑 success

- **背景**:十一轮落地的修复档是 fixture 题库重演形态,不会自动消化当日
  ATTENTION 里的真事件(向用户如实校准后,用户裁决"要加上"事件选择器);
- **实现**:incident_store.latest_needs_human(最近一条 needs_human,module
  可滤;评测事件写入侧已拦,只按 verdict 挑)+ cli apply --latest 分支
  (重构 incident 入图,source=apply-latest 活事件形态——瞬时形态可被
  规则短路、复现为真实单跑;--replay-fixture 改可选,二者二选一)+
  Makefile agent-apply 支持 LATEST=1 + repair.yml 输入 fixture=latest
  (默认,真事件接诊;其他值=判例重演)。单测 4 例
  (tests/test_apply_latest.py:挑选/module 过滤/空库/diagnosed-only);
- **修复档首跑(9ab2f74,fixture=portwatch-deep-paging)如实录**:job 显
  success 是 continue-on-error 的表象——apply 步实际崩于诊断层 propose
  决策点(**ReadTimeout 90s ×3 重试后 RuntimeError**,耗时 ~10 分钟,
  code agent 未启动、无 patch;job 绿+patch Artifact 缺席+摘要"未产出
  patch"即此形态的如实产物)。判读:apply 走真模型诊断(非 replay 的
  journal 接管),glm-5.3 对 propose 大载荷思考期超 90s,与上午 code_edit
  120s 超时同类,CI 到 bigmodel 链路更慢放大之。修复:deepseek.py decide
  超时 90→300s(与 code_edit 对齐);顺带 repair.yml 补写 patient/.env
  (FAS key,--latest 真事件复现须与生产同配额面)及其 chown;
- secrets 三把齐(TPA_CODE_API_KEY/DEEPSEEK_API_KEY/FAS_API_KEY,后者
  消除 exportsales 的 DEMO_KEY 降级,自下轮 daily 生效);用户亦确认
  gh CLI 可代网页配置 secret(同 API 同权限)。

## 2026-11-24(二) · 十一轮:修复层上 Actions(提案型,用户晚裁"修复层也通过 Actions 做")

## 2026-11-24(二) · 十一轮:修复层上 Actions(提案型,用户晚裁"修复层也通过 Actions 做")

- **裁决链如实记档**:上午定型裁决曾将 v1.5(自动 apply)/v2 标记"不再规划";
  晚间用户明确要看自动修复且要求经 Actions 做——口径收窄为"v1.5 的 interrupt
  交互人审门与 v2 RSI 不规划,修复执行经**提案型**恢复"(README 路线图与
  DESIGN §9 修订同步;其间用户亦澄清备选形态"手动修复=直接 vibe coding,
  不需要 API"——该逻辑成立,最终选择是保留 CI 自动提案通道);
- **落地**:`.github/workflows/repair.yml`(手动触发,fixture/verify 两个
  输入;定时待测再裁)+ Makefile `agent-apply` 目标(FIXTURE 默认
  portwatch-deep-paging,VERIFY 可关)。链路:构建(走 gha 缓存)→ 写 .env
  (TPA_CODE_* 三件套 + api 模式,密钥经 env 不进日志)→ restore 快照
  (验证与工作区需真数据)→ chown → `cli apply --replay-fixture` → patch
  上传 Artifact(留 90 天)+ diff 写步骤摘要;
- **红线不动**:应用主线永远是人——runner 只读检出(contents: read)、
  不推分支不写 Release,patch 交付后人审应用,应用前判例回放三模式全绿
  (回归门不变);`continue-on-error` 只为"验证失败不吞 patch"(上游不可达
  时 patch 照样交付,摘要如实标注);
- **secrets**:repo 配 `TPA_CODE_API_KEY` + `DEEPSEEK_API_KEY`(从本机
  .env 管道直传,不回显);有 journal 的 fixture 诊断走金标准零 token,
  真模型花费集中在 code_edit 一次(glm-5.3,超时已放宽 300s);
- **成本裁决连带**:flash/分层/维持 5.3 的悬案仅在修复档常态化后才有
  月度账可算,首轮实测后 revisit。

## 2026-11-24(二) · 十轮:GitHub Actions 首轮实跑(三轮达成全绿,抓掉 3 个 CI 形态缺陷)

## 2026-11-24(二) · 十轮:GitHub Actions 首轮实跑(三轮达成全绿,抓掉 3 个 CI 形态缺陷)

- **过程**:用户要求看 Actions 实跑效果,共触三轮——一轮 23s 死于构建步
  (build-push-action 默认在 context 根找 Dockerfile,实际在 docker/ 下;
  本机走 compose build 从未暴露,补 `file: docker/Dockerfile`,5dcb00e);
  二轮 483s 死于诊断档 mkdir,但**根因更早**:恢复步 env 漏配 GH_TOKEN,
  snapshot.sh 把鉴权失败吞成"空库开始"兜底 → 采集档在空库上拉全史
  (7 分钟、ports_daily 0 行、备份仅 1.2MB),发布步又把这份空库后裔
  `db-20261124.gz` 顶上"最新"位(**污染次日血缘,已手动删除该资产**);
  修复三处(2376f98):恢复步补 GH_TOKEN、snapshot.sh restore 区分
  "Release 不存在"(合法空库起步)与鉴权/网络失败(硬退出;桩模拟四分支
  验证)、属主步补 scratch/logs 归 runner(agent-day 的 tee 在 runner 侧写,
  chown -R 给容器 1000 后 runner 无法 mkdir);
- **三轮 769s 全绿**,§1.4 清单四项未验证事项全部落定:①采集腿从美国机房
  可达:freight/FGIS/usda/tradenow/ukrbonds/newswatch 全通,portwatch 499
  与本机同现(证实上游网关锁),exportsales 无 secret 回退 DEMO_KEY 得 403
  (预期降级,待配 FAS_API_KEY);②chown 后容器可写 ✓(数据落库+控制台
  154 张图,坏库形态只有 86);③诊断档 ~5 分钟(大头=exportsales 复现
  300s 超时);④控制台 Artifact 2.5MB 图齐全 ✓;
- **诊断档首演即亮点**:portwatch 499 被当日上午刚提交的瞬时形态规则
  **零模型结案**(报告标注"模型: rule | token: 未触模型",判据=签名命中+
  各表在容忍窗内),exportsales 403 走完整 mock 链出 needs_human(A_endpoint)
  进 ATTENTION——批汇总 token=0;诊断史 incidents.db 首次随快照发布;
- **快照血缘**:db-20261124.gz 26.35MB(播种库 26.34MB+当日增量),控制台
  归档同日 --clobber 覆盖;额度:13 分钟/日 ≈ 390 分钟/月,2,000 分钟
  上限内富余;
- **遗留观察**:newswatch ② 段代理补跑在 CI 上直连被 Google 重置 ×15
  (① 段已拿数,无损;若嫌噪音可让 daily.sh 在 TPA_PROXY 空时跳过补跑段,
  涉及 patient 行为改动留用户裁决);构建缓存已写入 gha,后续构建 ~1 分钟;
  secret 与定时仍按 11-23 裁决等用户发话。

## 2026-11-24(二) · 九轮:GLM 真模型启用 + 401 排障大戏(根因=助手抄错 key)+ 成本控制

- **启用**:用户充值后填入 DEEPSEEK_API_KEY(诊断层)+ TPA_CODE_* 三件套
  (修复层,api 模式)——GLM-5.3 与 journal 金标准同版本;
- **401「身份验证失败」排障全程(下午 ~2.5h,教训重大)**:容器内引擎调用
  全天 401、宿主探针大多 200,先后证伪:网络模式(host 网络容器也 401)/
  TLS 版本(3.12/3.14 基座均中招)/请求形状(httpx/urllib/大小体/
  response_format/红线关键词全通过)/compose 与裸 run/env/user。期间
  叠加平台侧真实抖动(同 key 同栈间歇全 401 数分钟)加重迷雾。**最终根因:
  助手把 key 抄进 .env 时漏了 4 个字符(46 位 vs 原文 49 位)——引擎一直
  在用真·无效 key,401 是货真价实的鉴权失败;探针用 shell 里的原文所以
  恒通**。机械逐字节比对后修正,引擎同款调用立即 200;
  - **判例**:①"探针通、被测系统死"且完美复现时,先 diff 两者的**配置
    装载值**而不是网络/TLS/平台——配置值要用 repr+len 逐字节核,肉眼看
    长随机串必看岔;②平台抖动(间歇 401)与本地配置错误可以叠加共存,
    "窗口开合"叙事会掩护真根因;③ pkill -f 的模式若包含在自家命令行里
    会自杀;④后台任务的 grep 管道有缓冲,输出空 ≠ 没在跑;
- **留存的改进(排障副产物)**:镜像基座 python 3.12→3.14(与宿主对齐,
  daocloud 拉 tag 本地化;Dockerfile 注释记判例);引擎 401/429 长退避
  45s(分钟级平台抖动跨窗重试,provider.py);code_edit 超时 120→300s
  (glm-5.3 推理模型对源码+剧本大载荷思考超 120s,ReadTimeout×3 重试
  =三倍计费,provider.py);
- **验证进展**:诊断层真模型全链 ✓(apply 对 portwatch 深分页判
  needs_human/A_endpoint,与金标准一致);make test 87 例+回放 auto 10/10、
  eval-mock 10/10 全绿;**code_edit 与 compare 的端到端验证被中止**
  (用户看到 ~$1 消费提出成本疑问,助手停掉两个后台验证)——待成本
  方案裁决后续跑;
- **成本账(~$1 的构成,助手核算)**:大头=apply#1 的 code_edit 120s 超时
  ×3 重试(客户端断开但服务端完整生成并计费,同一次编辑付三遍)+ apply#2
  一轮 + compare 真跑部分;探针合计可忽略(<¥0.1,max_tokens 封顶);
  错误 key 时期全部 401 不计费。**常态成本**:日常链路(CI/journal/mock)
  零 API;一次干净的单事件修复=诊断 2 小决策+1 次 code_edit,估几毛钱
  量级。降费选项待用户裁决:全换 glm-5.3-flash(约 1/10 价)/分层(诊断
  flash+修复 5.3,两个 env 本就独立)/维持 5.3。

## 2026-11-24(二) · 八轮:GLM API 接入(用户裁决弃 DeepSeek 改智谱,已申请 key)

- **裁决(用户)**:修复层 API 选 GLM(智谱);key 已申请并交付(只入
  `.env`,gitignore;git grep 核查跟踪文件零泄漏);
- **选型落地**:模型 **glm-5.3**——与全部 journal 金标准(诊断 9 + 改码 4)
  同版本,真模型行为与金标准同源;备选 glm-5.4(最新)/glm-5.3-flash(便宜),
  改 `TPA_MODEL`/`TPA_CODE_MODEL` 一行即换。端点
  `https://open.bigmodel.cn/api/paas/v4`(OpenAI 兼容,Bearer 裸 key,
  `call_openai_json` 的 URL 拼接/Bearer/json_object 请求形状实测匹配);
- **探测发现(接线前实测)**:key 有效(models 列表 13 个模型 ID 全量返回),
  但 **chat 全被 `429 code 1113 余额不足` 挡住——新账户无赠送额度,须充值
  后才能真跑**;
- **配置分工(防测试门变红的关键取舍)**:修复层 `TPA_CODE_AGENT=api`
  三件套已配齐(余额到账前 `cli apply` 的 decide 段会如实报错,不炸);
  诊断层 `DEEPSEEK_API_KEY` **刻意留空**——填了则 `make test` 的 auto 回放
  会把无 journal 的 3 例(006/007/008)导向真模型,余额缺位时全红。充值后
  填 key 即全链启用(届时建议先为 3 例补录 journal,把 auto 回放收回到
  金标准轨道,再做 `make compare` 与 `apply --replay-fixture
  portwatch-deep-paging` 两步验证);
- `.env.example` 模板同步(GLM 为现役写法,DeepSeek 留既往注释;不含真实 key);
- **验证**:容器内配置装载核验(诊断 mock+GLM base/model、修复 api 三件套);
  `make test` unit **82** + 回放 10/10 全绿——**82 例为本日并行会话新增 12 例**
  (70→82,非本轮改动,如实记档);
- **安全注记**:key 已出现在会话记录中;若该记录会转交他人,先在平台上
  旋转 key。CI 不受影响(daily.yml 无 secret 时自动 mock,与本地一致)。

## 2026-11-24(二) · 七轮(小):`make agent-day` 控制台输出留档(用户问「日志有没有单独文件夹方便人工看」)

- **盘点回答**:采集日志已有专位 `patient/data/logs/daily.log`(`make daily`
  的 tee 追加,77KB/38 个日期段,`===== 日期 =====` 分段,人工直读;
  **刻意单文件不轮转**——read_log 日期段扫描/freshness 尾部链标记都依赖
  此结构);诊断侧报告本有固定去处(scratch/reports/ 的 daily-*.md 与
  ATTENTION-*.md,即"人只需要瞄这个"的设计),**缺口=手动跑
  `make agent-day` 的控制台输出不留本地档**(CI 侧在 Actions 步骤摘要);
- **补缺**:Makefile agent-day 目标加 tee 追加 `scratch/logs/agent-day.log`
  (与 daily 目标同款模式,cli 自带「日常档开始」标记分段);DEVELOPMENT
  §3.4 logs/ 行同步;`make -n` 干跑验证(不实跑 agent-day——今日
  portwatch 429 是真实待诊事件,留待正式诊断档,不拿它试日志);
- **两个化石文件盘点未动**:patient/data/logs/http8642.log(321KB,
  2026-11-19 自旧机"补档" deliberate 保留的 http.server 访问日志)、
  scratch/logs/doctor-cron.log(2.7KB,改名前遗迹)——均有"特意保留"的
  历史,去留待用户裁决;
- CI 形态注:每日档在 Actions 上的日志 = run 页控制台 + 步骤摘要 +
  reports Artifact(runner 内的 daily.log/agent-day.log 随机器即焚,不回传)。

## 2026-11-24(二) · 六轮:collect 并行化(用户裁决「可并行的采集并行,日志必须串行」)

- **裁决(用户)**:完全串行不好——互不影响的腿应并行;但日志记录必须
  保持串行(数据可并行,log 不可并行);
- **实现(仅改 patient/main.py,~80 行;backfill 保持串行——新机一次性
  路径,对上游最温和)**:
  - **分组原则:同一源主机 = 同一限流面 → 同组串行,不同主机并行**,
    7 组:`portwatch+tradenow`(同 services9.arcgis.com,ArcGIS 按分钟共享
    配额判例)/`usda`/`context`/`exportsales+esrdaily`(同
    api.fas.usda.gov,api.data.gov 配额)/`ukrbonds-mi`/`freight`/`newswatch`
    ——**对同一网站的请求永不并发**(直接回应"IP 请求过多"之忧);
  - **日志串行化**:`_LaneStdout` 线程分流 stdout——工作线程 print 进
    线程私有缓冲,整组完成后主线程一次性写出(块间互斥、块内行序与串行
    一致);`_safe` 未动,`[ERROR]` 行格式不变;组标题 `== 名 ==` 两个
    等号,不撞 read_log 的 `=====` 五等号日期标记与三种行正则;
  - **SQLite**:每组线程独立 `db.connect()`(连接不可跨线程)+
    `PRAGMA busy_timeout=30000` 兜底并行写锁;`db.py` 零改动;
  - daily.sh **未动**:②②c 两段代理补跑本就走代理、秒级完成,慢的是
    ①内直连注定失败的超时等待——已被并行吸收;
- **验证(三层)**:①桩测试(伪造采集器 300 行高频输出×9 腿):零交错
  行、复合组组内串行、[ERROR] 行 read_log 正则全命中、0.41s vs 串行
  1.6s;②容器内真跑 `collect`(代理形态,5m11s,瓶颈=ArcGIS 组的 429
  失败路径):七组块按完成序落盘、数据落库(乌债 2242 行至 11-24/FGIS
  47 周/esr 353 行)、零 database is locked;③`read_log.scan` 对新格式
  日志实测解析,portwatch/tradenow 断源正确提取;`make test` unit 70 +
  回放 auto 10/10、eval-mock 10/10;
- **顺带实证(回应 IP 请求过多之忧)**:本轮 ArcGIS 三次 429 读数
  12004/12811/13331 units(上限 6000/min)——计数在请求前已被其他使用者
  占满,与并行化无关(组内串行、全组十来个请求);验证日志存
  scratch/collect-para-test.log(未碰 daily.log,防污染 agent-day 当日扫描);
- **注意**:生产直连形态下 newswatch/ukrbonds 的直连超时从"串行阻塞
  全链"变为"各自 lane 内消化",①collect 墙钟≈最长 lane 而非各腿之和。

## 2026-11-24(二) · 五轮:定型清仓——全仓逐文件复核,MCP 手册删除 + 路线图冻结(用户令「逐文件看,不再需要的都删」)

- **裁决(用户)**:项目定型,短期不再变动,开发阶段的文字/代码如不再
  需要即删——对全部 128 个在册文件按「运行链/运维档案/开发期遗留」
  三类过了一遍;
- **删除 `docs/MCP-SKILLS-GUIDE.md`**(203 行,MCP/Skill 生态调研学习手册):
  讲的是"如何为 agent 获取新能力",零运行时耦合,属最纯粹的后续开发类
  文档;**2026-11-16「保留」裁决由本次定型裁决覆盖**(该手册 §5 的
  playwright-mcp/D 级触发条件已随二轮关单作废)。引用收口:README 配套
  文档段、DEVELOPMENT §0.6 目录树(7→6 件)与 §1.9、STRUCTURE docs 表;
  顺手去掉两处早会漂移的文件计数("83 个在册文件"/"docs/(5 件)"——
  11-13 判例:写数字就要接受它过期撒谎);
- **README 路线图改为定型注**:v1.5(人审门+自动 apply)与 v2(可审计
  RSI)不再规划(原设计记录留 DESIGN §9);DEVELOPMENT §3.3 速查表删
  「新采集腿上线」「停采/复活模块」两行(冻结工作流;表内其余修复类
  落点保留);README/DESIGN 正文里零星 v1.5 提法属设计立场表述,未逐处
  清洗(定型注已给出总口径);
- **顺手修正**:patient skills/README 代理行漂移(三腿含 Yahoo FRO →
  两腿,FRO 11-22 已退役、新浪运价腿直连免 key,与接口复现手册 §2 对齐);
- **复核后保留(及理由)**:
  - 运行链:src 全部(诊断图/工具层/codeagent/评测——mock 模式每日在
    Actions 实跑)、tests(修复回归门)、patient 11 技能、docker/compose/
    Makefile/scripts/.devcontainer/.github(Action 与 Codespace 依赖);
  - 运维档案:PROGRESS(审计链+判例库,AGENTS 收尾规则要求)、DESIGN
    (决策记录)、GITHUB-RUNBOOK(Actions 操作手册)、GITHUB-DAILY-TODO
    (**仍含待用户动作**:手动首跑验证/配 secret/恢复定时——测试期清单
    未过完,且可能有并行会话在写,不动)、patient 两份判例档案(修复
    的知识库)、catchup.sh(挂起的 crontab 回退路径的组成部分);
  - 架构叙事:README「面试叙事」节保留;
- **两个更大的删减候选,未动待裁**:`src/codeagent/`(受审写子系统,
  仅本地 `cli apply` 可触发,CI 每日档不产 patch——定型后大概率不再跑,
  但它是修复执行机制与项目核心卖点,删则牵动 tests/journal/DESIGN §15/
  README 章节)与 `src/evals/compare.py`(金标准对照,仅配 DeepSeek key
  后有用)。均建议保留:体积小、自洽、不碍运行;
- **验证**:`make test` unit 70 + 回放 auto 10/10;`make eval-mock` 10/10。

## 2026-11-24(二) · 四轮:tp-retire 技能删除(用户裁决「采集内容已定型,尽可能精简」)

- **裁决(用户)**:采集内容定型,后续仅采集与修复,希望尽可能精简——
  三轮时助手曾建议保留 tp-retire(修复失败后的停采出口),用户复核后
  裁定不必要;
- **删除**:`patient/skills/tp-retire/` 整目录(SKILL.md 56 行 +
  scripts/purge.py 152 行,本轮唯一实质代码删减)。purge.py 曾是唯一带
  防护的生产库清库工具(11-06 误删判例的三重防护),采集内容定型后
  该路径不再需要,git 历史与附录 B/E 记档可考;
- **引用收口**:guardrails「purge」红线**保留**、理由文案去掉技能指针
  ("清库属人审流程,agent 永不执行",改前核实测试/journal/fixture 零断言);
  tp 装载器 docstring、tp-collect 复活公式句尾、kernel SKILL 两处
  (停采摘 SCHEMA=数据留库;生产库数据不删——不再有受审清库通道,与
  "内容定型"一致)、skills/README 技能地图行、patient docs/README 两处;
  DEVELOPMENT/STRUCTURE 技能目录数→11。**不动**:agent 侧 `registry.RETIRED`
  停采档案与 ingest 短路(治 daily.log 历史误报,与退役剧本无关);
  `cli tools`/工具白名单 docstring 的"purge 刻意不存在"能力边界描述;
- **保留的 11 个技能即全部存量**:8 采集器 + kernel + tp-console(程序本体,
  装载器/daily.sh 直接调用)+ tp-collect(修复流程本身:速查表进 agent
  分级上下文、run_one.py 被各源剧本引用)——按"仅采集与修复"标准
  已无可再删项;
- **代价(显式)**:若未来某源彻底死亡须停采,步骤需从 git 历史
  (本轮删除的 SKILL.md)与附录 B 复活公式倒推;生产库数据从此不删;
- **未动**:档案历史条目原样保留;
- **验证**:`make test` unit 70 + 回放 auto 10/10;`make eval-mock` 10/10。

## 2026-11-24(二) · 三轮:tp-add-source 技能删除(用户裁决「仅采集与修复现有接口,不再新增数据源」)

- **裁决(用户)**:后续不再新增数据源、不再有新开发,项目只做采集与修复
  现有接口——据此逐个复核剩余 13 个技能的用途与引用;
- **结论:可删的只有 `tp-add-source`**(新数据源接入剧本,59 行纯文档,零
  代码/测试引用)。已删目录并收口五个文件里的 6 处活引用:
  `tp/__init__.py` docstring、tp-collect(复活公式一句)、tp-retire(反向
  摘除的指针)、skills/README 技能地图行、patient docs/README(结构树+
  技能清单);DEVELOPMENT/STRUCTURE 技能目录数→12;
- **搬了一行**:tp-add-source 第 2 步「采集器硬约束」是跨源的不变式清单,
  修复改采集器时仍适用,压缩成一行并入 tp-collect 修复阶梯表下方(幂等
  写入/重试退避/增量重叠窗/三类守卫/异常上抛);其中"异常保持上抛"一条,
  按关键词在各源剧本与 docstring 里没搜到对应表述;
- **其余 12 个保留,理由**:
  - 10 个是程序本体(8 个 src-* 采集器 + kernel + tp-console),装载器或
    `daily.sh` 直接调用;
  - `tp-collect` 即"修复"流程本身:collectors.md 被 agent 读进分级上下文,
    run_one.py 被各源剧本引用;
  - `tp-retire` 是修复失败后的出口——源彻底死亡须停采,否则每天都报错并
    进诊断报告;purge.py 是唯一带防护的清库工具,护栏红线理由也写着"清库
    走 tp-retire 人审流程"。去留待用户另裁;
- **未动**:patient docs/README 档案里四处历史条目原样保留;
- **验证**:`make test` unit 70 + 回放 auto 10/10;`make eval-mock` 10/10。

## 2026-11-24(二) · 二轮:browser-to-curl 技能删除(用户裁决「功能已经不再需要」)

- **裁决与理由(用户)**:部署通过 GitHub Actions 跑,修复也在 Actions 上;
  后续不再新增数据源——链路里没有浏览器,"攻新端点"的工作负载不再存在,
  故整包删除、**不搬判据**(助手上一轮建议把 A/B/C/D 分级表并入 tp-collect,
  用户未取);
- **删除**:`patient/skills/browser-to-curl/` 整目录(SKILL.md 100 行 +
  scripts/discover_xhr.py 81 行)。删前核实:①脚本是全仓唯一依赖浏览器库的
  文件,宿主机未装 playwright、镜像依赖无、patient/ 不进镜像——三个环境
  都跑不了,零代码/测试引用;②agent 从未读过该 SKILL.md(read_runbook 只读
  collectors.md/采集器 docstring/src-* 剧本),它在 agent 里只是两个字符串
  标签;mock 的 D_spa 模板不可达(分级器无判成 D 级的分支),journals/
  fixtures 零引用、无 D 级判例;③判例档案里 11-04~11-10 四个条目记过按它
  攻坚,之后两次接新源(11-20 平价腿、11-22 新浪运价)的记录里都没有它;
- **引用收口**:agent 侧 `mock_llm` D_spa 模板、`deepseek` 分级提示 D_spa 行
  改为自含表述(不再提名已删技能);patient 侧 tp-collect(description+阶梯
  D 行)、tp-add-source(description/硬门槛/第 1 步:改为"只接 curl 可直接
  复放的端点")、skills/README(技能地图行+playwright 注)、接口复现手册
  (§8 出处注标"已删除,git 历史可考";删「日后新增端点的攻坚路径」附节)、
  patient docs/README 结构树两处;DEVELOPMENT/STRUCTURE 技能目录数→13
  (原写 15,11-22 删 src-bdry 后已漂移为 14)。**保留不动**:附录 C 历史
  条目、src-esr collector.py 与 src-ukrbonds SKILL.md 的"攻坚记档"出处注
  (史实);
- **待办关单**:「浏览器工具 D 级」两处(11-08 夜 II/夜 III)随本次裁决关闭;
  MCP 手册 §5 的 MCP 化触发条件①(挂 playwright-mcp 做 D 级)随之作废(手册
  正文未动);
- **保留项(待用户另裁)**:agent 分级枚举 `D_spa` 未删——它只是分类标签
  (现役源改版为 JS 渲染时转人审),不是浏览器功能,删除属分级体系变更;
  `tp-add-source` 未动(不再新增源后基本闲置,但退役源复活流程与采集器
  规范仍引用它);
- **顺手修正**:skills/README 技能地图漂移(`src-bdry` 行→`src-freight`,
  11-22 退役后未同步);该文件其余既有漂移(代理仍写三腿含 Yahoo FRO、
  crontab 口径)未动;
- **验证**:`make test` unit 70 + 回放 auto 10/10;`make eval-mock` 10/10;
  8 个 mock 方案模板(含新 D_spa 文案)逐一过 veto 零命中。

## 2026-11-24(二) · 手动采集档实跑 + 控制台伺服(用户令"跑数据采集层,给控制台链接")

- **采集档**:`make check` 5/5 → `make daily` 16:41:35–17:00:28(约 19 分钟,
  退出码 0);九腿 8 绿 1 部分:usda 六商品/FGIS(47 周,较昨日 +1 周,最新
  2026-11-19)/tradenow/freight(数据至 11-23)/exportsales(个人 key)/esr_daily
  正常;newswatch 与乌债 MI 直连失败(14 话题全部 timed out / URLError)、代理
  补跑两段兜住(新闻命中 10 条,news_event 35→40 行;乌债 2242 行至 11-24);
- **唯一断源**:portwatch 海峡层 `499 Token Required`(GWM_0003),港口层 936
  行+静态属性 2071 行照常写入;11-22、11-23 两日海峡层均写入 104 行,属上游
  瞬时形态(附录 C portwatch 499 判例,11-19 当日自愈先例);
  chokepoints_daily 最新 11-15 与昨日相同(容忍 14 天,watchdog 在窗内)。
  **诊断档 `make agent-day` 本次未跑**(用户只要采集层)。注意 agent-day 的
  `today_only` 按容器 UTC 日期取行:这条 [ERROR] 行须在次日北京时间 08:00
  (UTC 零点)前跑诊断档才会被诊断,过期即被跳过;
- **同节追加(用户追问:海峡层怎么设计、要不要 AI 修、再试一次、采集用时)**:
  - **重试**(`skills/tp-collect/scripts/run_one.py portwatch`,17:11:55–
    17:16:41,286s):海峡层仍失败,错误由 499 变为 `429 … API calls quota
    exceeded (8080 request units)! maximum allowed request units (6000) per
    Minute`;港口层/静态层成功(幂等重写,行数不变,无数据变化,控制台无需
    重生成)。请求面:未带 --backfill,窗口=海峡 since=2026-11-03/港口
    since=2026-11-01,与采集档同一条增量查询;脚本连带重拉港口层 936 行与
    静态表 2071 行,共约 14 个请求,其中 8 个是采集器内置重试;
  - **429 归因实测(用户质疑"是否请求了历史数据导致请求过多")**:与本机
    请求量及出口 IP 均无关——17:25:14 静默 6.5 分钟后仅发 2 个请求(元数据
    +查询)仍 429(7983 单位);17:26:24 经代理仅发 1 个请求仍 429(9133),
    两条路径出口已核不同(直连 CN 出口 / 代理 KR 出口,两路径出口 IP 不同)。读数
    逐次不同(8080/7983/9133)=上游该图层的配额计数在被他人占满。先例:
    11-07 采集档同一 429 文案(6328–6539),海峡/港口/静态/tradenow 四样
    全中,无人为重试。**更正**:采集器只上抛末次错误,重试前 7 次的错误码
    不可知(此前写"8 次皆 429"系推断)。17:18 直连元数据探测两图层均
    HTTP 200(海峡层 maxRecordCount 现为 10000,docstring 记 2000——上游该层
    配置有变)。此后仅按用户问询各探 1 次:17:33:24 仍 429(9072 单位);
  - **诊断层实测(MockLLM 纯函数调用,不触网不落库;时点 17:0x,树=HEAD
    b7d72b7;其后并行会话对 mock_llm 仅改 D_spa 模板文案,分级规则未动)**:
    499 持续时判 unknown/needs_human(进 ATTENTION=误报),上游恢复后才
    T_transient;collectors.md 速查行对 499 零提及,真模型同样拿不到该判例
    (判例只在 src-portwatch/SKILL.md,classify 不读 SKILL.md);
  - **设计结论(用户直觉"不用 AI 修",同意;以下为建议,待用户裁决)**:
    ①采集器按错误类别定重试——坏节点类(间歇 400/504/超时)保留 8 次指数
    退避,网关硬错类(499/429 配额)最多 2 次并遵守服务端 Retry-After,仍败
    即停(尾形缺口+12 天重叠窗保证次日自愈;每次省约 4 分钟,且不给限流中
    的上游加压);②诊断层加确定性短路——已知瞬时形态(499/429 配额/DNS/
    超时)且该模块各表在容忍窗内 → T_transient+diagnosed,零模型调用,
    仍入 incident_store 供复发统计,不进 ATTENTION(同 §7b 停采模块短路);
    ③升级沿用两条已有确定性路径:7 日 ≥3 次复发(第 3 天进 ATTENTION)、
    表超容忍窗(本轮若持续,11-30 起哨兵报)。AI 只留给首次出现的新形态
    (499 在 11-17 即是,当时人+助手排查后写成了判例);
  - **观察(n=2,未定论)**:两次 499 都在周二 UTC 06:17(11-17)/08:41
    (11-24);SKILL 记的维护窗"每周二 6-9 AM ET"=UTC 11–14,与两次观测
    对不上;计划中的 Actions 时刻 02:33 UTC 在两候选窗之外;
  - **计时分解(今日 18 分 53 秒)**:newswatch 14 话题直连各超时(单次
    探针实测 40.1s)=9 分 22 秒,本机网络特有(Codespace 实测美区直连可达);
    海峡层 499 重试 8 次约 4 分 20 秒(等待序列合计 255s;portwatch+usda
    今日 6 分 47 秒 vs 昨日约 3 分钟),故障日特有;其余约 5 分钟。阶段:
    控制台 12s、备份+status 13s。逐腿用时本机日志不可得(stdout 成块缓冲
    且行无时间戳);compose collector 加 `PYTHONUNBUFFERED=1` 可让 Actions
    步骤日志逐行带时间戳(建议,未改)。
  - **落地(用户裁决「改」,patient/ 例外改动)**:①建议①网关硬错重试
    收缩已实施——`src-portwatch/collector.py` 新增 `GATEWAY_CODES=(429,499)`
    /`GATEWAY_RETRIES=2`/`GATEWAY_WAIT=60`,`_fetch_page` 重构为 while 循环:
    payload 错误码命中硬错族 → 预算收缩为总尝试 ≤2、间隔取服务端
    Retry-After(60s);瞬时形态(超时/400/5xx)预算不变(增量 8 次指数/
    回填 5 次线性);tradenow 复用 `_iter_rows` 自动受益;docstring 记裁决
    来由。②同步 `src-portwatch/SKILL.md` 判例速查两处(增量分道行加例外、
    新增 429 条目)与 `tp-collect/collectors.md` portwatch 行。建议②
    (诊断层确定性短路)未做,留待用户发话;
  - **过程判例(首版重构自纠)**:等待值若在循环顶提前计算,场景"瞬时
    错误耗尽 8 次预算"在末次尝试 `waits[7]` 越界且位于 try 外——IndexError
    顶掉真实错误上抛。假响应+假时钟五场景回归抓出(A 持续 429:2 次/60s;
    B 499 后恢复;C 纯瞬时:8 次 7 等待与旧行为逐项一致;D 瞬时转 429 即停;
    E 回填线性不变),改回"睡眠时才取等待值"原语义后全绿;
  - **实跑验证**:17:44:40–17:47:45(185s)三层全 429——配额压力已扩散至
    港口/静态层(11-07 形态重演;当日 16:41 港口/静态已成功落库,数据无损);
    改动前同场景(海峡/港口各 8 次退避 255s+静态 5 次线性)≈9 分钟。报错
    文案/层隔离/尾形缺口语义不变;三层全败未写库,run_one 不进 daily.log;
    `make test` unit 70 + 回放 10/10。
  - **建议②落地(用户裁决"按照你的思路来"):已知瞬时形态规则结案**
    (agent 侧,DESIGN §7b 扩展)——`src/graph/nodes.py` 新增
    `_TRANSIENT_SIGNATURES` 签名表(499 Token Required / ArcGIS
    request-units 配额 / DNS name resolution,各带判例出处)+ 纯函数
    `transient_close`(签名命中且 fresh_ok=True 且 kind=error →
    T_transient/diagnosed)+ `_module_fresh_enough`(live 只读实查,
    三态:超窗/不可知/无在册表一律放行——失败方向倒向多诊断);ingest
    接线在停采与未知模块判定之后,先匹配签名再查新鲜度(常规事件零额外
    开销),**replay 事件跳过**(与防污染守卫同判据,金标准/journal 零波及);
    结案照常入 incident_store → 复发升级与哨兵超窗两条安全网原样。配套:
    collectors.md portwatch 行补 499/429 判例(速查行喂 classify payload,
    短路未触发时模型有据可依——当日实测缺口)、DEVELOPMENT 两处 ingest
    描述。**验证**:新增 tests/test_transient_rule.py 12 例(签名/门槛
    False+None/data_quality/普通 400/ESR 纯 429 不误伤/接线含 replay 跳过
    与停采优先),unit 70→82;真实 499 事件端到端 1s 结案(模型=rule、
    未触模型、复现未执行,live 新鲜度门槛实查两表均在窗内放行);三模式
    回放 auto+mock 10/10 与改动前逐字一致。已知边界记 DESIGN:签名取自
    日志行,错误形态次日改变即自然回完整链(错关窗口 ≤1 天)。
  - **三轮(用户裁决"取一个报错即可"):瞬时形态剧集去重**——修复档节奏
    不固定(隔数天到一周乃至更长,用户澄清"2-3 天只是举例")、部分源容忍
    窗以旬/月计,同一爬虫连续多日同错误属设计内等待,不应逐日报到
    (去重窗锚定容忍窗而非运行节奏,与诊断频率解耦)。落地:
    `incident_store.latest_for`(窗口内同错误
    上一条结论)+ `nodes.transient_episode_reported`(三条件全真才跳过:
    签名命中+表在窗内+上一条=规则瞬时结案;任何一环不成立放行)+ 
    `cli._filter_scan_incidents` 第三道过滤(整例不进图,不再产报告/记录)。
    窗长=该模块最大表容忍天数×24(portwatch 336h/tradenow 2160h);升级
    边界完全落在容忍窗(表超窗→哨兵→完整诊断),**复发计数不再介入**
    (transient_close 文案同步改为"哨兵另行报警",旧断言"复发"随改);
    错误文本改变即新剧集;手工 incident 不经此滤。DESIGN §7b 剧集去重段
    + DEVELOPMENT 过滤器描述同步。**验证**:单测 82→87(剧集四态+过滤器
    接线,incidents.db 沿 test_incident_store 隔离手法);make test 87 +
    auto 10/10 + mock 10/10;
  - **环境观察(用户已配真模型)**:`.env` 现有 DEEPSEEK_API_KEY(46 字符)
    + TPA_BASE_URL=open.bigmodel.cn/api/paas/v4 + TPA_MODEL=glm-5.3——
    GLM 经 OpenAI 兼容端点接入,mode() 转 deepseek 模式。auto 回放中 3 个
    无金标准判例(comexstat/bdry-429/bdry-403)标签随之 mock→deepseek,
    但三者均为规则短路,**真模型模式当轮 token 实耗 0**;当前累计 API
    花费=0(此前全 mock/journal)。真实诊断的单事件成本待首轮实跑看
    报告头 token 行。
- **控制台**:重生成 index.html + 154 图 + 11 CSV;伺服
  `python3 -m http.server 8642 --bind 127.0.0.1 --directory patient/reality_console`
  (nohup setsid,日志 /dev/null)→ http://127.0.0.1:8642/ 。从
  `reality_console/` 而非 `patient/` 根起服:页面资源全为相对路径
  (`charts/…`/`data/…`),子目录起服即可,不必把含 `patient/.env`(FAS key)
  与生产库的整棵 `patient/` 挂上 HTTP(哪怕仅回环);URL 路径因此与文档
  惯用的 `/reality_console/index.html` 不同。该进程不在 compose/systemd
  管辖,重启即消失;
- **判例:proxy-relay 显示 "Up Less than a second" ≠ 崩溃循环**:本次开机
  内核按 RTC 把时钟置为 14:59:51 UTC(快 8 小时),19 秒后 chronyd 步回
  −28800 秒(journal:"System clock was stepped by -28800.594560 seconds");
  dockerd 与 relay 恰在校正前 5 秒启动,StartedAt 记成 15:00:05Z(真实
  07:00:05Z),运行时长算成负数。判据看 RestartCount=0、7898 在听、
  check [4/5] 可达;
- **验证**:watchdog 全部现役表在容忍窗内、采集链正常;`make test` unit 70 +
  回放 10/10;备份 db-20261124.gz(26982 KB),目录保留 14 份。

## 2026-11-23(一) · 定时权移交 GitHub Actions(Actions 每日档 + Codespace devcontainer,私有试点期)

- **起因**:手动 `make daily` 实跑一轮(16 分钟,九腿走完;newswatch 与乌债
  MI 直连失败、代理补跑兜住,控制台重生成 154 图 11 CSV);随后用户提出
  计划开源,要求"每日自动跑采集层与诊断层、历史数据与控制台存 GitHub、
  经 URL 看控制台",并比较 Actions 与 Codespaces 两方案;
- **裁决链**:①定时、即抛、对外发布只有 Actions 能全占,Codespace 定位为
  交互开发机;②用户裁决**先在私有仓跑通再开源**;③免费档 Pages 只给公开
  仓 → 用户选"试点期控制台走 Artifact 下载",Pages 留到开源当天;
- **新增四件**:`scripts/snapshot.sh`(restore/publish/publish-db/
  stage-console,持久层 = 滚动 Release「snapshots」)、`Makefile`
  restore-db/publish-db、`.github/workflows/daily.yml`(单 job:构建→配置→
  恢复→chown→daily→agent-day→发布→Artifact→步骤摘要,cron UTC 02:33)、
  `.devcontainer/`(docker-in-docker + bootstrap.sh);
- **同日追加(用户令:写一份私有试点期的使用手册,接下来一周让 GitHub
  自动跑)**:新增 `docs/GITHUB-RUNBOOK.md`(现状/每日流程/「修复」到什么
  程度/一次性准备/每日巡检/结果位置/Codespace/额度/排障/本机与 CI 血缘/
  第七天清单,未实跑项一律标「待首轮验证」);daily.yml 密钥步接入可选
  secret `DEEPSEEK_API_KEY`——此前只读 FAS_API_KEY,我曾对用户说"加一个
  secret 即真模型",在当时的代码下并不成立,已补齐并实测(空值与含
  `# & \ $`、引号的 key 均逐字节一致);核实 `run_code_agent` 仅
  `cli apply` 调用,**agent-day 不产 patch,CI 每日档只产诊断报告**;
- **设计判例**:①诊断档读当日 daily.log 与生产库 → 必须紧跟采集档同一 job;
  ②runner uid 1001 ≠ 容器用户 1000:1000 → 先 chown,且须覆盖 restore 出来
  的 incidents.db(诊断档要读写),`patient/data/logs` 除外(tee 在宿主侧写);
  ③私有镜像不推 GHCR(与 Actions 产物共用 500MB 额度)→ 构建缓存走
  Actions cache;④Dockerfile 的清华源默认值在 runner 上经 build-arg 覆盖;
  ⑤`incidents.db` 随快照走:当日去重/复发升级/经验记忆三条链都读它;
- **桩测试抓到并修掉的三个脚本缺陷**:①EXIT trap 引用函数局部变量,
  `set -u` 下 publish 上传成功却必以 1 退出;②prune 的 console 模式少敲
  一位 `[0-9]`,永不匹配(改 `grep -E '{8}'`,与 restore 同款);③"暂存
  控制台"的 `|| echo` 会吞掉真失败并谎报"未生成"(改为仅确实缺文件才跳过)。
  判例:要在无人值守环境跑的脚本,上 CI 前先用桩把每条分支实跑一遍;
- **第四个缺陷——桩没测出,播种前对着真实目录才踩中**:`latest_db_gz` 按
  `db-*.gz` 通配取最新,而本机 backup/ 里另有清库前手工留的
  `db-purge-*.gz`(4 份,字母序排在数字后)→ `make publish-db` 选中
  `db-purge-20261123-060611.gz` 而非当日 `db-20261123.gz`;且 restore 只认
  `db-YYYYMMDD.gz`,存与取规则不一致 = 传错文件、CI 还取不到。改为与
  restore 同一条正则;按真实文件名(purge 快照+归档包+CSV)做了三例回归。
  判例补充:桩的输入要照着真实目录的形状造,只造干净名字测不出这类问题;
- **播种完成(2026-11-23 17:49)**:本机 `gh` 设备码登录(经代理发起、用户
  浏览器授权;账号 bluearchivedeng-del,令牌在系统密钥环,scope
  repo/read:org/gist)→ `make publish-db` 上传 `db-20261123.gz`(27.6MB),
  Release「snapshots」已建(标签指向 main 6ff07e2)。**存与取两条路径首次
  对着真实 GitHub 验证**:临时目录里按 daily.yml 的调用方式 `restore`
  (GH_REPO 指定仓库)→ 取回的压缩包与本地原件 sha256 一致、解压库
  integrity ok、14 表行数与生产库逐一相同;
- **判例:本机 `gh` 必须带代理**——首次登录未带代理,`github.com` 直连
  i/o timeout 而失败;实测直连 0/6、经 Clash 127.0.0.1:7897 六次即时响应。
  `git push` 走 SSH 不受影响,两者别混(runbook §1.1/§6/§7、README、
  snapshot.sh 头注释已记)。账单用量接口需令牌 `user` scope(未申请,
  不为此扩权)→ 额度核对在浏览器里看;
- **本机验证(全部以桩隔离,未触真实 GitHub)**:snapshot.sh 七场景(无
  Release 不阻断/空目录拒传且不建 Release/归档排除 ports_daily.csv/取最新
  快照/覆盖守卫/滚动清理只动带日期资产/临时目录无泄漏);workflow 的 run
  步骤原样抽出顺序执行两轮(首轮无种子、次轮同日重跑=覆盖)十项断言;
  bootstrap 三状态(全新/有镜像有库/幂等)八项断言,含带 `# & $ \ !` 与引号
  的密钥逐字节一致、权限 600、日志零泄露;真实 gh 2.104 的 9 个参数逐一
  核对存在;devcontainer 基础镜像 tag 的 manifest 存在;
- **`make test`**:unit 70 + 回放 10/10;
- **文档**:README 新增「在 GitHub 上运行」并更正手动档一句、DESIGN §17
  记档、AGENTS 运行段与密钥位、DEVELOPMENT 目录树/§1.8/§3.6;
- **定时触发暂缓(同日晚二次裁决,用户原话"先不做定时任务,我明天还会在
  测试,过几天再配 secret 和定时")**:此前推上 main 的 daily.yml 带着
  `schedule`,次日北京 10:33 即会自动首跑——与用户"定时过几天再配"的预期
  不符。处理=`on:` 段的 `schedule` 两行注释保留,仅留 workflow_dispatch
  (网页上禁用整个 workflow 会连手动测试一并挡掉,故不取);恢复 = 取消注释
  并推送 main。文档同步:README / AGENTS(明示"未经用户不要取消注释")/
  DEVELOPMENT / DESIGN §17 / 运行手册(现状表、"每次运行会发生什么"、§1
  状态注、§2 巡检自恢复起适用、§8 起算点)/ TODO 清单重写。随本次修订
  一并提交推送,**须在次日 10:33 前到达 GitHub**;
- **收尾(用户令"剩下的内容写一个文档,明天再做")**:新增
  `docs/GITHUB-DAILY-TODO.md`——一次性清单:现状表、明天唯一一件事(手动
  触发 → 交助手核对 → 四项待验证)、过几天两件事(配 secret / 恢复定时)、
  不要做的事、待用户定的三件事,以及**给下一会话的交接说明**(已验证 /
  未验证清单、未经用户明示不恢复定时、不自行触发运行、本机 gh 须带代理、
  命令)。运行手册头部加了指向它的入口;

**待办(本节新增)**
- [x] **播种**(2026-11-23 17:49 已完成,见上);
- [x] **提交并推送(2026-11-23 18:07,用户令)**:拆成两个提交——`81ebd4b`
      (用户的 FRO 退役/新浪运价源工作)、`fa5d471`(本次 GitHub 改动)。两个
      文档里双方改动交叠(PROGRESS 顶部相邻插入,是同一个 diff 块),第一个
      提交用"工作区文件剥去本节内容"的版本直接写入暂存区,工作区不动,事后
      核对暂存版本零本节关键词。推送前密钥扫描三项:本机 .env 真实值在待
      提交内容里原样搜索 0 命中、令牌格式 0、KEY= 后跟具体值 0。推送触发的
      ci 在 GitHub runner 上通过(fa5d471)——顺带证明 runner 从官方源
      `pip install -r docker/requirements.txt` 可行(每日档构建步的前提);
- [ ] **测试期(用户发话再做)**:Actions 页手动 Run workflow 跑首轮并核对
      ——**每日档至今仍未在 GitHub 上运行过**;
- [ ] **过几天(用户发话再做)**:配 Actions secret `FAS_API_KEY`(可选
      `DEEPSEEK_API_KEY`),Codespaces secrets 同名一份;恢复定时触发
      (取消 daily.yml `schedule` 两行注释并推送 main)——**定时触发现为
      暂缓状态,不得擅自恢复**;
- [ ] **Actions 首轮待验**(本机无法验证):各采集腿从美国机房的可达性
      (新浪 freight、Google News 对数据中心 IP 是否 429);runner 上 chown
      后容器可写;buildx + Actions cache 命中;Artifact 下载后 index.html
      图全显示;步骤摘要渲染;
- [ ] **第二轮起**:restore 命中、控制台〇节有对比基线、记录两档实际耗时
      (私有仓 2,000 分钟/月的预算依据);
- [ ] **Codespace 实跑**:Docker-in-Docker 下 compose 栈(host 网络、挂载)
      是否顺利;Codespace 自带 GITHUB_TOKEN 能否读私有仓 Release;
- [ ] **一周后**:Settings → Billing 核对分钟数与存储;Release 资产是否
      计入额度(文档未明示,现按 30 天滚动控风险);
- [ ] **开源当天**:加 Pages 部署步骤并实测 / 镜像改推 GHCR / keepalive;
- [ ] 咨询项:当日去重窗口 24h 与"每日一跑"节奏同宽——某天采集比前一天
      快几分钟时,持续存在的同一条错误会被判"已见过"而跳过当日诊断,
      复发升级相应推迟(本地与 CI 同此行为,设计如此,先记档不动)。

## 2026-11-22(日) · 八轮:运价源正名——src-freight 新浪腿接任,FRO/失真判定层退役(用户裁决)

- **调研→裁决**:用户否决股价代理(FRO)→ 全源调研付费/反爬全景 → 用户线索
  命中新浪宏观库 Excel 端点(`vMacExcle.php` 少 e 拼写勘误;AKShare 同名
  BDTI 接口走东财=禁源勿参考)→ 实测免 key 直连、五指数 2006 起日度;
- **src-freight 上线**:SKILL+collector+config freight 键+_SOURCES/main.py
  接线(db.py SCHEMA 14 表,table_freshness/CSV 导出/〇节 TABLES/§八 时钟
  行同步);首采 22,380 行(BCI 4925/BSI 4902/BDI 4995/BDTI 3980/BCTI 3578,
  至 2026-11-20;BCTI 缺段如实保留);
- **FRO 退役**:src-bdry 文件夹删除归档(backup/retire-fro-20261122-
  freight接任.tar.gz 含复活公式)、grain_daily.FRO 2,521 行清出(清前快照
  db-purge-20261122-*.gz;grain_daily 空表留壳)、config market 键/daily.sh
  ②b/report._tanker_proxy_pct 撤除、registry market→freight 换册
  (RETIRED 移 freight 入 market);
- **§一 形态转向**:失真自动判定层撤销(节首改一句鉴别方法论文案),
  新增「航贸运价参考」子区=5 指数 ×(全史+近6月)10 图(fr_*,144→154);
  当日读数记:BDTI 5081 全史分位 99.1%(与乌债暴跌/CTFI 中东→宁波 TCE
  107 万美元/天互证——战争溢价物理面兑现);
- **判例改造**:bdry-429/bdry-403 转 retired-noise 形态(comexstat 先例,
  journal 与 code journal 随模块退役删除);test_registry 快照同步
  (NEED_PROXY 两腿、SKILL_FILE 断言);
- **文档**:collectors.md 两侧同步、接口复现手册 §2 换源(须代理三腿→
  两腿)、README 模块一段重写+结构树+14 表、DESIGN §19 记档;
- **验证**:replay auto+mock 双模式 10/10、单测 70、控制台重生成 154 图
  11 CSV(失真旗零残留、〇节正确显示"航贸运价指数");
- **九轮(同日)**:运价图窗 2019 起(用户裁决,与海峡 AIS 同基期并读、
  状态灯分位同窗;CSV 导出仍全史)。

## 2026-11-22(日) · 七轮:〇节标签改直述式(用户裁决三轮)

- "一·油轮运价 FRO"式速记 → **"第X节(节全名)的XX数据"**直述
  ("第一节(海峡日度通行)的油轮运价 FRO"),方便不熟章节号的读者
  直接定位;TABLES 结构扩为 (表, 日期列, 节数, 节全名, 数据名),
  PSD 快照零修订/改数注保留;make test 全绿。

## 2026-11-22(日) · 六轮:§六 L0「缓冲异常雷达」横幅删除(用户裁决)

- **理由**:红/橙告警在 L1 矩阵格已点亮可见,横幅单独提炼属冗余;
- **删除面**(reality_console.py,git 可考):横幅渲染 append、
  `_pend_chip_html` 待决胶囊计算、`_psd_view` 内横幅构造与胶囊池
  收集(返回元组 6→4,`_psd_live[3]` 矩阵索引不受影响)、
  .s7-banner/.s7-chips/.s7-chip*/.s7-cmeta/.s7-chip-pend* 共 8 条死
  CSS;矩阵格点灯/分位角标/微柱/火花线全部保留;
- **文案同步**:矩阵锚定注「本矩阵与雷达锚」→「本矩阵锚」;
  patient/docs/README.md 三处(L0 条目改判例存档式、锚定注引文、
  滚动修订读法锚表述);
- **验证**:重生成后 index.html 雷达/chip 零残留、§六 矩阵红橙格与
  分位角标在、make test 全绿(单测+回放 10/10)。

## 2026-11-22(日) · 五轮:全仓深度去冗与性能优化 + 3 处隐蔽缺陷修复

- **范围**:`src/` 12 件 + `compose.yaml` + `tests/` 4 件 + `patient/` 9 件(控制台/图表/采集器/脚本);
- **`src/` 与配置**:
  - 死码/冗余清理:`freshness._parse_date` 删后三项不可达格式分支(`%Y-%m-%d` 已覆盖全部前缀)并合并 `chain_alive` 两次 `today()` 调用;`read_log` 删 `scan()` 冗余 `exists()` 与 `max(0, ...)` 防御;`tracing._NoSpan` 删未用的上下文管理协议;`graph_state_enums` 改 `get_args()` 自 `Literal` 单源派生 `HYPOTHESES`/`VERDICTS`;`journal_llm._dump_pending` 返回落盘路径消重复拼装;`guardrails.veto` 加载期预编译匹配表;`incident_store` 同锁内复用 `_conn()`;`provider.call_openai_json` 重试循环复用 `httpx.Client`;`nodes.report` 报告头与文件名同源 `localtime()`;`evals/runner` 与 `cli._invoke_single_graph` 的 `tr.flush()` 入 `finally`;`cli._run_batch` 消未用变量、`cmd_check` 补 `conn.close()` `finally`;`build.py` docstring 对齐三条条件边;`compose.yaml` 删未引用锚点 `&langfuse-env`;`test_incident_store` 删多余 `REPORTS` patch;
  - **2 处隐蔽缺陷修复**:①`cli.main()` 去掉前置 `config.ensure_dirs()`(各写盘方自带),使 `cli check` 在 `scratch` 不可写时能正常报 `✗ 不可写` 退出码 1 而非提前未捕获崩溃,只读子命令亦无建目录副作用;②`config.mtime_of()` 收口 `run_one._prune_snapshots` / `query_db._latest_snapshot` / `codeagent.workspace._prune_workspaces` 改按 `st_mtime` 排序(原字典序会按模块名跨模块误删新快照/误选旧快照);
- **`patient/`(被诊目标,经 `accept.sh` 与基准 md5 校验零功能变更)**:
  - `reality_console.py`:删零消费死代码/死 SQL/死 CSS(`_MY_MONTHS`/`_MY_SPAN`/`x_out`/`fgis_first`/`n_wk_all`/`base_parts`/`_prod_yoy`/`prod_cell`/`_ed_rows`/`note`/15 个未用 `psd_items` 键/未用主出口国 `_bloc_series("exp")` 死算/死 CSS `.RED/.ORANGE/.GREEN` 与 `table.s7-delta`/未用拆包变量与 `__import__('datetime')`);消除 SQL N+1 与重复计算(`_stats_note` 复用已算 `st`、§一 `n_tanker` 缓存、§二区域 3 查询合一与 72 港 ×3 合并为单查分组、§六 `_psd_view` 单次整表载入内存字典替代数千次往返、§八复用已查 `MAX`);**附带修复 L2327 `b.country=b.country` 自连拼写 Bug → `b.country=a.country`**(防多快照时 `_pend_n` 跨国笛卡尔积恒正);
  - 其余 `patient/` 件:`charts.py` 抽取公共 SVG 绘帧/网格/坐标轴/刻度与预计算 ordinal(144 张 SVG 逐字节一致);`purge.py` 删未用 `tempfile` 并补 `s.close()`;`src-newswatch` 消重复 `urllib.parse` 与 `title_cn` N+1 回查;`src-esr` 清理 `html_lib` 别名、未用返回值与冗余 `endswith("=")` 检查;`src-portwatch` 抽取 `_collect_merged` 公共增量路径(保留 `for chunk in _chunks(names, 3):` 原行兼容 code journal)并提顶 `import datetime`;`report.py`/`indicators.py` 去冗余分支;`daily.sh` 抽取 `_proxy_leg` 函数(保持 `[daily] ...` 失败日志原样供 `read_log` 解析);
- **验证**(`/tmp/tpa-venv` + 系统 python3):
  - `pytest tests -q`:70 passed(新增 3 例回归单测:时间戳解析 + 跨模块快照/工作区 mtime 排序);
  - `replay` auto 10/10 + mock 10/10 + `cli check/watchdog/scan/tools/incidents` 全部与改动前基线**逐字一致**;`batch --replay` 通过;code journal 4 份 `find` 串全部 1× 精确命中;`cli check` 不可写 `TPA_SCRATCH` 正常报 `✗ 不可写` 退出 1;
  - `reality_console.py` 耗时 **10.020s → 4.441s**(提速 2.25×):11 份 CSV 与 144 张 SVG **全部 md5 逐字节一致**,HTML 正文零 diff(仅 `<style>` 少两条死 CSS),`accept.sh` 全 PASS。

## 2026-11-22(日) · 四轮:src/ 等价精简(代码评审,零行为变更)

- **范围**:仅 src/(patient/ 按 AGENTS 约定不动);17 文件 ±100 行;
- **去重/一致性**:runner `_incident_from_fx` 统一 fixture→事件构造
  (run_fixture 原手抄一份);config 新增 `live_db()/daily_log()/
  collectors_md()` 路径函数(4+2+2 处手拼收口,函数形态保 monkeypatch
  TP_ROOT 生效);`query_db.ro_connect()` 只读连接单一构造点(freshness/
  cli check 复用);registry 新增派生视图 `HOSTS`(http_probe 白名单与
  supervisor 同上游关联共用,替代 urlparse/split 两套写法,现役端点
  结果逐一相等);compare 报告改走 `reports_dir()`(此前唯一直用
  REPORTS 处);`reports_dir()` 条件改写为与导入期快照比较(三种
  monkeypatch 情形逐一等价);`freshness.age_text()` 双处文案收口;
  agent-day 直用 registry.RETIRED(删重复计算与死 try)+ 报告文件名
  日期戳与 today_str 同源(跨零点不分裂);
- **死码/冗余**:is_replay_incident 冗余 `in` 判断、recurrence 子查询
  冗余 NULLIF、digest_state 恒真条件、`_tp()` 无效 hasattr 分支、
  JSONDecodeError⊂ValueError 重复捕获、usage 三行累加、supervisor
  四遍 sum→Counter、rmtree(ignore_errors) 外层 try、journal 冗余别名、
  cli `getattr(args,"no_dedup")`、`_env_int/_env_float` 合并 `_env_num`;
- **验证**(本机无 Docker:/tmp venv 装 requirements 同版依赖跑):unit
  67 passed;replay auto 10/10、mock 10/10,且与 HEAD 基线输出**逐字
  相同**;cli check/watchdog/scan/tools/incidents 输出新旧逐字相同;
- **文档**:DEVELOPMENT §registry/config/query_db/freshness 同步。

## 2026-11-22(日) · 三轮:〇节收敛为纯章节雷达(用户裁决二轮)

- **反馈**:初版〇节带行数/最新值两列数字+新闻清单+乌债明细,用户
  裁决"只要列出章节,自己去阅读";
- **实现**:〇节收敛为单行——"本次有更新:**章节名**、…"(有变化的
  表→章节标签,去重保序);仅 PSD 快照有增量时附"零修订/改数 N 处"
  短注(快照无增量则整项不出现)。行数/最新/新闻清单/乌债段全部移除;
- **顺手修正**:初版"PSD 修订:零修订"行在快照无增量时是库自比(新
  旧两侧 MAX 均为同一快照),恒零恒显示;现挂到"快照有增量"条件下,
  语义归位。另:初版乌债段列名误用 symbol/value(实为 series_id/
  price),一直被 OperationalError 静默吞掉从未渲染——随本轮整段删除
  一并消失(不渲染=无历史影响);
- **验证**:重生成后〇节 = "本次有更新:三·日频价格"(相对 11-20 备份
  PSD 快照无增量,正确不列);make test 67+10/10;
- **当日用户复核纠错**:grain_daily 标"三·日频价格"误导(FRO 消费节区
  =§一 油轮失真判定,§三 只有 TradeNow 物量)——三章标签改贴§八生成
  时钟口径:grain_daily→一·油轮运价 FRO、wto_monthly→三·国别物量
  (表名带 WTO 但内容是 TradeNow)、news_event→七·事件守望。

## 2026-11-22(日) · 二轮:控制台「〇、本次运行动态」增量节(用户裁决)

- **需求**:用户不想每次通读全页——顶部红线行下新增〇节,自动记录
  每次运行的新增/数据变动;
- **实现**(reality_console.py 新增 `_delta_section(conn)`,build 在
  红线 insert 后插 `idx_after_overview+1`):当前库 vs **backup/ 里
  日期非今日的最新日备份**(daily 管线控制台生成于当日备份之前,
  流程内基准=上次运行;当日重生成则跳过今日备份,基准仍是上次 daily)
  解压 ATTACH 只读对比;无备份/缺表/读取失败均降级占位,不阻塞生成;
- **验证**:重生成后基准正确锁定 db-20261120.gz(跳过当日 11-22);
  make test 67+10/10;
- **注**:IAB 截图能力本环境不可用(guest capture failed),视觉验收
  以 HTML 结构+内联样式审查代替;docstring 阅读路径已同步(红线→〇→三)。

## 2026-11-22(日) · 一轮:控制台悬停提示全量删除(用户裁决,纯展示层)

- **背景**:当日上午 make daily 采集(09:16–09:31,备份 db-20261122.gz)
  后,用户裁决删除控制台一切"鼠标悬停展示文字";
- **实现**(reality_console.py 落盘处,原 2777 行):统一后处理而非逐处
  删源码——re.sub 剥离 `title="…"` / `title='…'` 属性(浏览器原生
  tooltip)+ replace `cursor:help`(光标暗示)。源码 28 处 tip 文案构造
  保留(阈值/口径知识,便于将来恢复悬停),仅不再进页面;
  `<title>` 页面标题(标签页名)非属性,不受 `\s+title=` 模式影响;
- **重新生成**:collector 容器覆盖命令单跑
  `python3 skills/tp-console/reality_console.py`(无需全量 daily);
- **验证**:产物 `title=` 属性 26→0、cursor:help 2→0、页面标题保留;
  新闻链接(t_orig 英文撇号场景)/表头结构抽查完整,残片扫描零命中;
  index.html 151,380→147,851 字节;make test 67+10/10 全绿;
- **同日数据记**:psd_vintage 新增 11-19 快照(7,242 行)但逐格对比
  11-18 快照数值零变动(USDA 期未修数,纯例行存档);乌债 11-19/20
  两日全线回落 1.6~2.3 点;esr_weekly 补 11-12 周(大豆对华净销
  58.1 万吨/周装船 69.2 万吨);news_event 30→34 行(Trump-Xi 关税
  博弈+黑海走廊主线)。

## 2026-11-20(五) · 五轮:「中国出口流量」块撤下(用户裁决,纯展示层)

四轮退役平价采集腿后,用户裁决「中国出口流量(量的证据)」块一并删除
(§六 回到:库存时钟→修订考古→官方报告;图 145→144)。**本次无采集
退役、无清库**——该块消费的 PSD 与 TradeNow 各有其他消费方(§六 主
矩阵/§三 物量序列,TN_EXP_DRY_CHN 等本就在 §三 34 序列渲染清单内),
仅删生成器渲染块与 par_china_dry.svg。稻米出口量级结论(115→206→220
万吨,唯一真出口)与月度数据源调研(Comtrade 需 key/海关 412)已记档
本轮与三轮条目,需要时可随时复原块或走月度源接入。验证:accept.sh 全
PASS(144 图零孤儿零缺失)、make test 67+10/10。

## 2026-11-20(五) · 四轮:价格平价采集腿整体退役(用户裁决"不留僵尸采集")

三轮撤下面板后,用户裁决不留无消费方采集。执行(tp-retire 惯例):
- **清库**:grain_daily 15 条价格序列(SUGAR_ICE/CORN_CBOT/SOYBEAN_CBOT/
  WHEAT_CBOT/USDCNY/SPOT_*/​*_WB)共 13,833 行清出,表回 FRO 独腿 2,520 行;
- **复活保险(关键:该批代码当日未及入 git,归档即唯一存本)**:清库前
  快照 db-purge-20261120-115019.gz + 采集器代码与 config 片段归档
  data/backup/retire-pricelegs-20261120-115019.tar.gz(内含复活公式 README:
  归位→_SOURCES→main.py→registry→config→重回填);
- **卸线**:src-spot/src-pink 文件夹删除;tp/_SOURCES、main.py
  collect/backfill、registry.py 2 spec、控制台§八 3 行、config spot/pink/
  parity 三键与 market 5 quotes 全部回滚;
- **文档回滚**:collectors.md(10→8)、skills/README、接口复现手册
  (撤 §6c 与 2 行)、patient README(源数/模块六接口段/条目 7 退役注);
  DESIGN §18 四轮段;
- **保留**:「中国出口流量(量的证据)」块(PSD+TradeNow,数据另有
  消费方)、grain_daily.csv 里 FRO。
- 验证:accept.sh 全 PASS(145 图零孤儿零缺失、CSV 哈希稳定)、make test
  unit 67 + 回放 10/10。

## 2026-11-20(五) · 上 GitHub + Codespace 双层验收(采集层/agent 层)+ 日志落盘收口 + exportsales 429 当天闭环

> **并行会话注记**:本日另有一场会话(进口平价判定腿,见下条,13 文件
> 改动+src-spot/src-pink 两新目录)未提交在工作区;commit 时两场会话
> 成果同批,拆分与否待用户裁决。下方"回归"双保险:两场改动叠加后
> make test 仍全绿(下条自验 67+10/10,本条复验同)。

**目标(用户裁决)**:push GitHub 后用 Codespace 运行;分两层——第一层采集
(免代理/零 AI 依赖),第二层 agent 诊断验收。

**push**:本地 5 提交(含 patient 子树首次入库)上推 `115feb5..5c9d86e`;
git 全历史密钥扫描干净;repo 3.9MB(data/reality_console 已 gitignore)。

**Codespace 形态落地**(DEVELOPMENT §3.6 形态二首次实跑):`.env` 复制自
example 并 `TPA_PROXY=` 置空;proxy-relay 空转无害(上游 7897 无人在听);
collector 服务本就无 env_file——采集层零 AI 依赖是结构性的。

**第一层验收 ✅**:`make daily` 从零建库 22 分钟全量回填(海峡 23008/港口
206928 行),增量轮 10 分钟;9 腿 7 绿 1 黄 1 红——黄=newswatch 2 话题遭
Google News 429(数据中心 IP 信誉苗头,**观察项**:若扩散需议 newswatch 腿
形态);红=exportsales 429(见下)。代理补跑 16 行失败全为预期噪音
(直连步已采到数据)。

**接缝修复(用户在 Codespace 提交 a1d95fa)**:Makefile `daily` 目标改
`mkdir -p patient/data/logs` + `tee -a patient/data/logs/daily.log`——
复刻宿主 crontab `>>` 外壳重定向语义,零 patient 改动,`=====` 标记行
read_log 原生可扫;watchdog 链标记当轮验证转绿。已知取舍:tee 后
代理补跑失败行也入日志,read_log 的"代理腿断源信号"识别在直连形态下
属误报素材(根修属 TPA_NEED_PROXY 环境化待办,未动)。

**第二层验收 ✅(全零 API key)**:watchdog 双绿 / unit 67 / 回放 10/10
(journal 9+mock 1,全新机器复验"零挂载依赖") / `batch --from-scan` 对真
断源 exportsales 全链(mock 判 A_endpoint needs_human;复现 exit=-9 超时
300s) / `apply --replay-fixture portwatch-deep-paging` code agent 全链
(journal 决策→受限编辑→veto→沙箱验证 5.9s→patch 落盘,主线零接触) /
`incident` 手工复验。

**exportsales 429 当天闭环(本会话核心判例)**:batch 报告判例线索
"DEMO_KEY 标称 30 次/时"→开发机核实:`patient/.env` 有 `FAS_API_KEY`
(gitignore,**clone 不含**),ESR `_resolve_key()` 兜底 DEMO_KEY(~30 次/时,
docstring 明示"深度回填必须用个人 key")→首轮回填烧穿配额→后续 429 退避
`sleep(60×n)` 拖到复现 300s 超时。修复=手动传 `patient/.env` 进 Codespace
(gh 未认证,走剪贴板 echo);复验 `incident` 复现成功(37.8s)→T_transient
自愈结案。**教训:gitignore 的密钥/配置文件是换机部署的隐形依赖,部署
清单须含"patient/.env 单独搬运";判例库 docstring 直接定位根因是判例
价值的实证**。mock 叙事把修复判成"瞬时自愈"——结论对、故事不准,
mock vs 真模型的差距样本(留作 compare 素材)。

**回归**:开发机同步 a1d95fa 后(叠加并行会话改动)make test 全绿
(unit 67+回放 10/10);Codespace 侧同套全绿。

**会话末追加(用户裁决):密钥分发文档收口**——今日 429 判例沉淀为接手
文档,零代码改动:新增 `patient/.env.example`(申请路径/key 优先级/回填
必配注记);接口复现手册 §4 补注册指引、§10 "可选"改"必配"(api.data.gov
免费注册+gitignore 不随仓须搬运+判例引用);src-esr SKILL 源与端点补注;
README 快速开始加"新机器部署三件事";AGENTS 密钥位条目扩 patient/.env;
DEVELOPMENT §3.6 形态二补第 5 步。收尾 make test 复跑全绿(67+10/10)。

**待办(新增+既有)**
- [ ] **明日 daily 观察**:exportsales 个人 key 下应绿;newswatch 429 面
      是否扩散(≥3 话题则议:代理回填该腿/降频/接受缺腿);
- [x] FAS_API_KEY 的 Codespace 分发机制:2026-11-23 由 `.devcontainer/
      bootstrap.sh` 落盘解决(collector 读文件不读环境变量 → postStart 把
      Codespaces secret 写进 patient/.env,每次启动同步);
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照(既有;今日 mock
      叙事偏差样本追加);
- [ ] need_proxy 环境化(TPA_NEED_PROXY,既有;今日代理噪音误报素材加一);
- [ ] v1.5 人审门(既有)。

## 2026-11-20(五) · 三轮:出口平价面板撤下(用户裁决)+ 中国出口流量块接入

用户基于数据得出结论"中期看不到中国农业大规模出海"(库存×价格双证:
中国 FOB 高于国际的制度性结构 + 巨量库存在墙内不可贸易),裁决删除
「世界报警→买中国的货吗(出口平价判定)」面板。撤下:§六 面板渲染块 +
report._parity_snapshot/_CONV/_series(零消费删,墓碑注记)+ 8 张
par_*_export 图(图 153→145)。**保留**:src-spot/src-pink/market 新增
quotes 采集腿与 grain_daily 序列(数据继续入库、CSV 导出、§八 源表行
如实反映)、config parity 键、**「中国出口流量(量的证据)」块**(同日
早些时候用户要求接入:PSD 六商品年度出口表+TradeNow 中国干散月度双线图;
稻米 115→206→220 万吨放量=唯一真出口)。**待用户裁决**:价格采集腿
(spot/pink/market 5 符号)现无页面消费方——留流(数据入库)/停采留数/
彻底退役(清库)三选一。验证:accept.sh 全 PASS(145 图零孤儿零缺失),
make test 67+10/10。

## 2026-11-20(五) · 二轮:平价面板"判定优先"重构(出口方向,用户裁决)

用户评审首轮面板:信息冗余过多,且本意是**出口方向**——世界库存报警时立即
回答"国际是否会买中国的货(利好?)"。方法论(DESIGN §18 二轮):
**出口平价=国际基准 FOB−中国 FOB** 的 FOB 对 FOB 比较;目的国同质关税在
"买谁的"比较中自动抵消,破抵消的只有特惠安排/目的国配额/品质升贴水
(判定文案定性标注)。进口方向压缩为"进口窗口"一格。

- 面板:8 列矩阵+12 图 → 每商品一行(国际价/出口平价/进口窗口/一句话
  判定)+ 出口价差时序图 4 张(图 156→152);结构性事实入文案(糖/玉米/
  大豆/棕榈油=净进口→替代通道;稻米=唯一真出口品种但国内价盲区;小麦双盲区);
- 代码:config parity 每商品 +export_log_rmb/intl_fob_adj_usd 两常数;
  report._parity_snapshot +intl_fob/china_fob/exp_gap/exp_series,
  par_series(进口序列)退役;§六块整段重写(判定文案模板 _VERDICT);
- 采集/registry/测试零改动(纯计算与渲染层);
- 验证:accept.sh 全 PASS(152 图零孤儿零缺失、CSV 哈希稳定,REVIEW 1 块
  =意图改动);make test unit 67+回放 10/10;出口价差手算对值 4/4
  (糖 −1981/玉米 −557/大豆 −1740/棕榈油 −756);
- 文档:DESIGN §18 二轮段、patient README 模块六条目 7 重写+图数 152、
  接口复现手册 §6c 口径句、本条。

## 2026-11-20(五) · 进口平价判定腿接入(§六,用户裁决)+ 三份 circular PDF 实读 + make daily 实跑

**背景**:用户读 USDA circular(三份 PDF 已真实下载实读,scratch/circulars/)
后提出:世界库存报警的商品(如白糖)需补价格腿——国内库存增减只是需求
故事,真实买盘=国内价跌近"算上关税的国际到岸成本"。用户先令做**全商品
可行性调研**(六商品能否都拿到国内价+国际价),据调研结论批准实施。

**调研结论(决定覆盖面)**:白糖/玉米/大豆双侧齐备;棕榈油国际侧降级
WB 月度(BMD 期货无免费可编程源);小麦/稻米国内价源未接入=**声明盲区**
(郑商所 412 反爬墙+麦稻期货零成交;生意社全体系无麦/稻现价;候选
pfsc.agri.cn 留待单独裁决)。

**落地(裁决与定位=DESIGN §18)**:
- **定位=判定腿**(价差=贸易流触发条件读数,价差转正=配额外进口窗口
  打开;呼应 2026-11-06"价格不作预测"边界,FRO 姊妹框架;新序列名与
  旧清库 CORN/WHEAT/SOYBEAN 序列显式区分);
- **三数据腿**:`src-spot`(生意社现期表 /sf/,国内侧日度;华为云 WAF
  HW_CHECK 明文握手判 B 类修复;历史日期页静态 URL 回填 120 天)+ 
  `market.quotes` +5 符号(SB=F/ZC=F/ZS=F/ZW=F/CNY=X,Yahoo 白名单内
  config 级零代码)+ `src-pink`(WB Pink Sheet 月度 xlsx,页面现挖直链、
  zipfile+ElementTree 纯标准库解析、转置布局、Sugar $/kg ×1000);
- **计算在生成期** `report._parity_snapshot`(as-of 对齐:现货日取 ≤当日
  最近国际价/汇率,月度前向填充;交集对齐会因中美交易日历丢天数判例),
  常数在 config `parity`(关税/VAT=公开税则,运费/加工=常数近似+面板
  行注披露);**控制台§六尾部新块**:六商品速览矩阵(配额内外到岸/现货/
  价差/行注)+ 每商品双线图与价差图(`par_*` 12 张,144→156 图)+ §八
  src_rows +3 行(100ppi/Yahoo 商品行情/WB);
- **接线**:tp/_SOURCES +2、main.py collect/backfill、registry +2
  CollectorSpec(tables={} 置空——grain_daily 表级哨兵已归 market,
  CADENCE 表→模块一对一防冲突;test_registry 硬编码断言零改动);
- **文档**:接口复现手册 §6c + 速查表、collectors.md(8→10 源)、
  skills/README 技能地图、patient/docs/README(计数/模块六条目 7/数据源/
  图规范)、DESIGN §18、本条。

**首跑读数(2026-11-20)**:白糖 ICE 17.12¢/lb→配额外到岸 5328 vs 现货
5167,价差 −161 元(−3.0%)——与 circular 叙事(配额外倒挂)方向一致;
玉米 −416(仅配额内 1598 有利润=TRQ 满额逻辑);大豆 +1498(豆一国产豆
溢价,行注已声明口径);棕榈油对 MFN 线 −1198(FTA 线 8828 为实际进口
基准,两条都展示)。

**验证**:三腿容器内实跑全落库(spot 当日 4 行+回填 320 行;market 6
符号 ×10y;pink 6 系列 ×142 月至 2026M10);**对值 12/12**(100ppi 现期表
↔SunSirs 英文站双源互证、Yahoo 探针值、WB xlsx 直读);accept.sh 全 PASS
(156 图零孤儿零缺失、CSV 哈希稳定;REVIEW 块=意图改动逐段归因);
make test **unit 67 + 回放 10/10 全绿**。

**同会话前段**:`make daily` 实跑(07:29–07:44,九腿全落库,代理补跑
腿兜住 newswatch/ukrbonds/FRO 直连失败,db-20261120.gz 备份);控制台
http.server 8899 起服;三份 circular PDF 下载实读(scratch/circulars/,
Last-Modified 与 circular_issue 登记逐份吻合)。

**留待裁决**:小麦/稻米国内价源(pfsc.agri.cn 公开 JSON 接口攻坚);
circular_issue CADENCE 登记(沿 11-19 待办,表现已建数可登记)。

## 2026-11-19(四) · patient §六 大改同步(trade-pulse → 本仓拷贝,非软链)

**用户裁决**:上游 trade-pulse 对§六(库存时钟)内容做了大改,同步到
patient/(物理拷贝,明确不用软链——patient 本就是镜像副本设计)。

**同步范围(8 文件,整文件拷贝,拷前已验证两侧基线与 trade-pulse HEAD
逐字节一致,无本仓特有适配需保留)**:
- `skills/src-usda/`(SKILL.md+collector.py):FAS circular 官方报告接入
  (外链制,`circular_issue` 表只登记发布日)+ 属性集切换(官方国内消费 125
  顶替期初库存 20,食糖例外仍采 20);
- `skills/kernel/db.py`:`circular_issue` 表 DDL + freshness 表登记;
- `config.json`:`circulars` 键(grain/oilseeds/sugar 三系列);
- `skills/tp-console/reality_console.py`:§六双视图重构(psd_vintage 定稿
  锚 + 滚动修订视图)+ circular 近 7 日表归§六(903 行 diff 主体);
- `docs/接口复现手册.md`:§6 代码表更新 + 新§6b(circular 端点/判新/节奏);
- `docs/README.md` + `skills/src-portwatch/SKILL.md`:源数 11→12/表数
  13→14/CSV 10→11 等;**混入§一 portwatch 499 Token Required 判例**
  (README 附录 C+SKILL 一行指针)——与§六内容同文件交织无法干净拆分,
  为保镜像不漂移一并同步,用户报告时已说明。

**影响面核查**:registry.py 未动(usda 腿无增减,circular 端点同宿主
apps.fas.usda.gov 已在白名单);guardrails psd_vintage 红线不受影响;
fixtures/journals 无钉死旧属性码 20 或 usda docstring 的断言。
**待办(未做,留裁决)**:`circular_issue` 是否纳入 registry freshness
CADENCE(建议首次 `make daily` 采集建表后再登记,阈值参考月刊族 40 天,
避免现在登记触发"表缺失"假警报)。
**回归**:拷贝后 py_compile/JSON 校验通过;make test unit 67 全过 + 回放
10/10(auto)。**注意**:上游改动尚未在 trade-pulse 侧 commit。

**同会话追加:运行时产物同步(data/+reality_console/,用户提示这几天
trade-pulse 有采集运行)**。两库自 11-16 分叉(patient 迁移日自跑一次,
trade-pulse 续跑至 11-19),逐表主键级 diff 判定 **trade-pulse 库为严格
超集(patient 全表零独占行)→ 整文件拷贝零损失**,无需行级合并。已拷:
`trade_pulse.db`(vintage 至 11-19 属性切换快照,+14,484 行;/circular_issue
3 行真实登记)、`.psd_fetch_state`、backup 链延长(db-20261117/18.gz)+
psd 双 CSV 全量新版、`daily.log`(前缀关系已验证,直接覆盖零损失)+
`http8642.log` 补档、reality_console 新版产物(index/charts/data 合并拷)。
**取舍**:同名 db-20261116.gz 保留 patient 侧 16:05 较新版(同日晚于
trade-pulse 13:38 版,后者原件留在上游未删)。integrity_check ok,
行数与源一致;make test 重跑全绿(67+10/10)。**连带发现**:patient 侧
容器化采集(11-16 16:0x)未写 data/logs/daily.log(日志路径与宿主跑
法不同),下次 `make daily` 后值得核对 collector 形态日志落点,否则
make batch 的断源素材会缺容器段实况。**同日验证(用户触发)**:make check
5/5 → make daily 全链路 16 分钟成功(11:32-11:48 UTC,历史基准 15-27 分):
§六 新代码全路径过(circular_issue 入新鲜度汇总 3 行;控制台 11 CSV;
db-20261119.gz 落盘);乌债/运价/新闻首轮直连失败均被②代理补跑救回
(设计行为);**日志落点实锤**:容器形态 daily 日志走 compose stdout,
daily.sh 自身不写 data/logs/daily.log(写日志是宿主 crontab 重定向),
make batch 素材缺口待收口;portwatch 499 当日恢复(海峡 104/港口 936 行
写入)。控制台经 `python3 -m http.server 8899` 本地起服验证可看。

## 2026-11-18(三) · 上下文工程双改(DESIGN §5 修订):XML 分节渲染 + code_edit 开放 SKILL.md

**用户裁决**:①修复阶段(code_edit)向模型开放该源 SKILL.md 全文
(classify/propose 维持最小上下文不变,诊断侧全剧本仍待 HITL 门);
②用户消息拼接废弃 json.dumps,改 XML 标签分节。原设想"仅 name/description"
经核实不存在(基线=docstring/全文源码),本裁决是在真实基线上的增量。

**已落地**
- `provider.render_sections(payload)`:键名即标签名,字符串字段原样进标签
  (长文本换行/引号不再被 JSON 转义压扁),结构字段标签内 JSON 保形;
  call_openai_json 用户消息切换至此;mock/journal 不渲染 prompt,回放零波及;
- `read_runbook.skill_md(module, max_chars=6000)`:SKILL_FILE 父目录/SKILL.md,
  缺失优雅降级空串;code_edit payload 新增 business_rules 字段,同轮
  target_file_head 改名 target_file(用户命名);code_edit 系统提示补两句
  (business_rules 性质说明 + §3b 回声防护:why/note 正面表述转述红线,
  防剧本否定句被照抄命中 veto);
- **单测 59→67**:test_prompt_render(4)+test_skill_md(4,TP_ROOT 回退
  patient/ 故独立可跑);DESIGN §5 修订三条 + DEVELOPMENT(provider/
  read_runbook/codeagent-runner 三条目)同步。

**回归(实际运行)**:unit 67 全过 + 回放 10/10(auto+mock 双模式)。
**风险注记**:真模型(live GLM/DeepSeek/code-api)prompt 格式已变,
历史 journal 金标准仍可回放(decision 回放不渲染 prompt);下次 live 落
journal 时新 prompt 生效,提案/编辑规格若现否定句回声由打回循环自愈。

## 2026-11-16(三) · 完全继任落地:patient 子树吸收 + 采集容器化(DESIGN §17)

**会话末追加(代理形态演进,用户裁决)**:现状 proxy-relay 的 host 网络
0.0.0.0:7898 暴露是开发机形态,未来部署两形态——Codespace(免代理)或
自托管容器化代理(compose 同网络服务名互访,host 暴露消失)。已落
DEVELOPMENT §3.6(三消费点表+三形态切换步骤+验收三件)与 DESIGN §13
注记;配套把"TPA_PROXY 置空"收口为统一"直连"语义——http_probe 空串
`or None`(原空串交 httpx 会报"连接层故障"误导性证据)、cli check [4/5]
未配置时显示"直连形态"。新立待办:need_proxy 环境化(见下)。

**用户裁决**:①未来单独部署 tp-agent,完全不依赖 trade-pulse,后者可能
整体删除——被诊目标须吸收进本仓;②每日采集职责由本仓接管,且**收进
Docker**(collector 服务);③HTML 控制台(tp-console)**随迁保留**;
④**本次不切 crontab**(吸收+验证完即收,切换写清单择日执行)。

**已落地**
- **patient/ 子树**(代码面进 git):main.py/tp 装载器/config.json/tools
  (daily.sh+catchup.sh)/skills 全树(15 技能,判例宝库随迁)/docs 判例
  档案;不拷 trade-pulse 根 README/AGENTS(双入口混淆)与 reality_console
  产物(可重生成,make daily 首跑已自建 96MB);数据 rsync 487MB
  (库 112MB+backup 379MB+daily.log,gitignore);
- **容器路径机关**:compose 挂载源 `../trade-pulse` → `./patient`,容器内
  仍是 /srv/trade-pulse → **agent 容器代码零改动**;config 回退序
  TPA_TP_ROOT → 仓内 patient → 报错(追问收口:过渡回退分支当日即删,
  patient 进 git 后 clone 即有,旧仓回退无服务对象——依赖不留化石);
- **collector 服务 + make daily**:daily.sh 三段代理补跑改读
  TPA_DAILY_PROXY(默认 127.0.0.1:7897 宿主机不变;容器注入
  host.docker.internal:7898 走 proxy-relay——采集链唯一行为变更点),
  ro 挂载 + data/reality_console 两处 rw 叠挂;
- **文档**:DESIGN §17(继任决策+切换日清单 5 步)、README/AGENTS/
  DEVELOPMENT/STRUCTURE 全量同步;顺手修掉改名遗漏的 13 处
  `docker compose run --rm doctor` 旧服务名(README 9+DEVELOPMENT 3+
  STRUCTURE 1——上会话只改了 compose,文档示例漏网)。

**回归(实际运行)**:unit 59 + 回放 10/10(auto+mock);make check 5/5 绿;
live 抽查 scan/watchdog(FGIS live 复现 19.2s ok=True);**make daily 容器
全链一轮成功**(九腿+三段代理补跑经 relay 生效:ukrbonds 至 11-16、
news_event 11-14、market FRO 2514 行+控制台 144 图首生成+备份)。
**独立部署演练**:rsync 全仓到 ~/tp-drill(无 trade-pulse 兄弟,注意
/tmp 有上次残留的 root 空目录 trade-pulse 删不掉故挪 home)→
check 5/5 + unit 59 + 回放 10/10 全绿——"删除 trade-pulse 仍可运行"
含 live 面成立。
- **死内容审计(会话末追加,用户令"不再使用的删掉")**:符号级/模块级
  复查全部有活调用方(watchdog_incidents/_prune_*/new_usage/_tp/
  _retired_from_runbook 等;proxy_relay 由 compose `-m` 启动不算孤儿);
  .env 无 TPD_ 陈旧键;实际删除三件运行时垃圾——src/__pycache__(本会话
  宿主机 import 尝试残留)、patient/data/logs/http8642.log(328KB
  http.server 访问日志,零消费方)、scratch/snap-context-*.db(108MB
  本次 FGIS 验证快照,可再生);MCP-SKILLS-GUIDE 用户裁决**保留**
  (上轮待人审项销号)。

**判例(本项目自己的)**
- **fresh clone 三目录属主陷阱**:gitignore 目录(scratch/patient.data/
  reality_console)clone 后不存在,Docker bind mount 以 root 建目录,
  容器 user 1000 写不进去(check PermissionError)——修法=.gitkeep +
  gitignore `dir/*` + `!dir/.gitkeep` 例外(git 不能反包含被忽略目录
  内文件,须忽略内容而非目录);已补进 DESIGN §17 切换清单第 0 步;
- /tmp 有 root 属主残留目录(sticky 位删不掉),隔离演练选址先 ls 排查;
- proxy-relay 是 host 网络机器级资源:同一台机两个 compose 项目不能
  同时跑 relay(端口 7898 冲突)——演练期间停主栈 relay、完场恢复。

**待办(下次会话按序)**
- [ ] ~~切换日执行 DESIGN §17 清单 5 步~~ → **2026-11-16 晚改判:开发阶段
      手动档**——用户每日开关机 cron 不可靠,四行 crontab 注释挂起(备份
      ~/crontab.backup-20261116-manual,取消注释即恢复定时);手动流程
      make daily → make agent-day;原"最后 rsync data"步骤**作废**(数据权
      已交 patient,反向 rsync 会旧盖新);**删仓现在即可**(crontab 是
      最后活引用且已挂起)——同晚做了删除模拟实验:隐藏 ../trade-pulse
      后 check 5/5 + unit 59 + 回放 10/10 + scan/watchdog 全绿,恢复原样;
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照评测(既有待办);
- [ ] **need_proxy 环境化**:registry 的 need_proxy 是开发机网络环境属性,
      部署 Codespace/容器代理形态需改 registry 或做成 env 覆盖
      (TPA_NEED_PROXY=none,一处切换免改代码)——见 DEVELOPMENT §3.6/
      DESIGN §13(2026-11-16 用户裁决部署形态演进时立的项);
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证(既有待办);
- [ ] (小)patient/docs 主文档 243KB 与 kernel SKILL.md"13 表/实 12 表"
      文档漂移——patient 侧档案原样随迁未动,修不修待人审裁决。

## 2026-11-16(二) · 项目定位升级 + 改名 tp-doctor→tp-agent + 独立可运行落地

**用户裁决(定位)**:本项目是 trade-pulse 的 **agent 化升级(继任)**,不是
从属工具——"把 trade-pulse 完全删除,本项目也应能单独运行"。名字弃 doctor
(暗示外部医生)改 **tp-agent**。

**已落地**
- **改名(全量)**:目录 tp-doctor→tp-agent;compose 服务 doctor→agent、
  镜像 tp-agent:latest;环境变量前缀 TPD_→TPA_(.env 同步,值原样);
  CLI/Makefile/cron 命令 doctor-day→agent-day;日志 doctor-cron.log→
  agent-cron.log;README/AGENTS/DEVELOPMENT/STRUCTURE/DESIGN 定位文案改
  "升级继任+独立可运行";文档单测计数 55→59。旧路径留过渡软链
  tp-doctor→tp-agent(确认无引用后可删);旧 compose 容器/镜像已清
  (langfuse 栈 4 容器属旧项目名,trace 数据在旧 named volume,未动);
  **crontab 两行已改**(11:30 agent-day → scratch/logs/agent-cron.log,
  备份 /tmp/crontab.bak);
- **独立可运行(本次真正的工程收获)**:/tmp 隔离副本(无 trade-pulse
  兄弟目录)暴露了回放链的隐藏挂载依赖——ingest 经 read_runbook
  `import tp` 读 _SOURCES、解析 collectors.md 停采档案。收口方案:
  registry 新增 `skill` 路径视图(SKILL_FILE,不规则目录 src-fgis/
  src-esr/src-bdry 显式声明)+ `RETIRED` 停采快照(烘焙自 collectors.md
  2026-11-06 清库档案);read_runbook 的 known/retired/collector_path 全部
  改 registry 派生,collectors_row/docstring 挂载缺失时优雅降级空串;
  workspace/runner 的 _SOURCES 查询换 SKILL_FILE;_tp() 仅剩
  freshness.collect() live 路径使用;
- **sync 防漂移**:test_registry 新增 4 例——known/skill/retired 独立派生
  (零挂载,CI 可跑)+ 挂载在场时 registry 快照 ↔ collectors.md 档案 ↔
  tp._SOURCES 三方逐值同步(不在场自动 skip);

**回归(实际运行)**:主仓 unit 59 例全过(含 2 例 sync)+ 回放 10/10;
**独立副本(无挂载)回放 10/10**——"删除 trade-pulse 仍可单独运行"验证成立。

**判例(本项目自己的)**:①"回放不依赖挂载"此前只是断言——/tmp 隔离副本
一跑就打回原形(ingest import tp 当场崩);独立可运行必须是**跑出来的**,
不是文档写的;②compose 项目名随目录走,改名后 proxy-relay(image 无 build
段)会去 registry 拉 tp-agent:latest——先 `make build` 再 run;③agent 会话
中途 mv 项目目录会把 shell 的 cwd 锚点搞丢(ENOENT),Write 一个占位目录
再软链恢复。

## 2026-11-16 · 交接维护(scratch 大扫除 + 全文件核查)

**已落地**
- scratch 快照清理:删 6×108MB `snap-*.db`(644MB→264K);incidents.db/
  reports/patches/checkpoints 按 STRUCTURE 运行时生命周期表保留;
  清理后 `make test` 全绿(unit 55 + 回放 10/10);
- 全 81 在册文件交叉核查:无死代码、无孤儿模块(proxy_relay 由 compose
  sidecar 启动、freshness 被哨兵消费、evals 23 个 JSON 全部在回放器在册);
  结论=仓库无进一步可删项(fa98f44 已做过死代码清理);
- 上会话(2026-11-13 晚)39 文件改动以 `620d478` 落库,工作区干净。

**待人审(新接手者裁决)**
- [ ] `scratch/patches/` 两补丁对照 trade-pulse 主线仍未应用
      (portwatch 分页 3→2、esr UA 刷新 rv:140)——按规矩应用永远是人;
- [x] `docs/MCP-SKILLS-GUIDE.md`(研究支线,零代码引用)去留裁决:
      **2026-11-16 用户裁决:保留**(可跳读,零运行时耦合)。

## 2026-11-13(晚) · 全量算法/并发缺陷修复与新人上手工程化落地

**背景**:针对全仓逐文件代码走查发现的 6 处算法/并发缺陷、跨模块样板重复与新人上手摩擦点进行一次性落地修复。

**核心修复与优化(共涉及 24 个文件)**
- **修复 `incident_store.recurrence()` SQL 字典序 Bug(`src/tools/incident_store.py`)**:
  原 SQL 使用 `MAX(COALESCE(NULLIF(hypothesis,'-'),'?'))` 取模块假设分级,因 SQLite 字符串 `MAX` 按 ASCII 字典序排列(`'unknown' > 'T_transient' > 'A_endpoint'`),导致 7 日窗内只要有过一次 `unknown`,后续即使全部恢复为 `T_transient` 仍会在 `ATTENTION-YYYYMMDD.md` 错报为 `recurrence(unknown)`。现改为关联子查询按 `ORDER BY id DESC LIMIT 1` 取最新一次有效分级;同时将 `seen_recent()` 优化为 SQL `substr` O(1) 查询,并提炼 `is_replay_incident()` 作为 `incident_store` 与 `nodes.step_report` 共用的单一防污染守卫。
- **消除并行 Worker 快照与脚本竞态(`src/tools/run_one.py`)**:
  去掉每次落盘 `scratch/adapter-{module}.py` 临时脚本文件,改为 `python3 -c` 内存直传参执行;快照文件名追加 `uuid4().hex[:6]` 防同秒撞名;`_prune_snapshots()` 增加 120s 新文件保护窗,防止并行 worker 误删正在运行的快照库。
- **不轮转日志尾部定长读取与日期戳校验(`src/tools/read_log.py`, `src/tools/freshness.py`)**:
  新增 `read_tail_lines()` 从文件末尾按 512KB 窗口读取,避免 `daily.log` 长期运行膨胀后每次 `scan()`/`chain_alive()` 全量读入内存;`chain_alive()` 增加标记行内 `YYYY-MM-DD` 日期与今日比对,防昨日标记+今日文件被 touch 产生假阳性。
- **收口采集器元数据单一事实源(`src/registry.py`, `tests/test_registry.py`)**:
  新建 `src/registry.py` 集中声明 8 个现役采集器的 `entries`/`leg_aliases`/`endpoint`/`need_proxy`/`tables`,原分散在 `config.py`、`run_one.py`、`read_log.py`、`http_probe.py`、`freshness.py` 5 处的配置全部改为从注册表派生(保持原有导出名 100% 兼容),新人增删采集腿只需改一处。
- **LLM 自愈重试与 Code Agent 去重(`src/llm/*`, `src/codeagent/*`)**:
  在 `llm/provider.py` 定义 `LLMProvider(Protocol)` 与公共 `call_openai_json()` 引擎(支持 HTTP 异常指数退避重试 + 校验失败将错误原因追加回对话自愈),`DeepSeekLLM` 与 `CodeAPILLM` 共用;`CodeJournalLLM` 继承 `JournalLLM`(天然获得多稿队列支持);`validate_decision` 补齐未知 node 名拦截;`workspace.py` 增加 `_prune_workspaces(keep=10)` 并放宽源码读取窗口至 20,000 字;未通过沙箱验证的 patch 自动冠以 `FAILED-VERIFY-` 前缀。
- **图编排与护栏加固(`src/graph/*`, `src/cli.py`)**:
  `guardrails.veto()` 支持英文红线词大小写不敏感匹配并对短词 `BDI` 加 `\b` 词边界保护;修复 `nodes.ingest` 未知模块提示被 `step_report` 覆盖丢失的问题;`build.py` 按路径缓存 `SqliteSaver` 防连接泄漏并过滤 `allowed_objects` 弃用告警;`supervisor.py` 移除全局可变字典 `_SESSION`,改为在 `_fan_out` 中按批次生成 `session_id`;`cli.py` 新增 `check` 环境自检子命令(`make check`),并统一 `scan --run` / `batch --from-scan` / `agent-day` 的停采过滤与 24h 去重。

**落地方式与审查裁决(本会话,ZCode)**
- 上述修改由外部模型(Gemini)走查产出、打包为 34 文件;本会话逐文件 diff 审查后应用。
- **拒绝 1 处**:http_probe 探针头改为"完整浏览器三件套"(含 Accept-Language)
  ——设计翻转:现行设计刻意让探针发最小头(UA+Accept),补全三件套是
  FAS 判例的 **B 类修复动作**(方案提出→人审→进采集器),探针不应替修复
  方案提前做实验;且该改动未同步 DESIGN.md,违反"改设计先改这里"约定。
  已回退为最小头(保留 `PROBE_HEADERS` 常量名),docstring 写明设计理由。
- **微调 2 处**:ci.yml 恢复被误删的 `cache: pip`、修正提及不存在桩回放的注释;
  agent-day 复发升级加"今日仍有该模块断源或最近事件在今日"门槛(健康日
  不重复炒旧惯犯——行为变化,接受理由:ATTENTION 是"今天要看什么"而非
  惯犯总榜)。
- **核实过的数值迁移**:registry.py 五项元数据与原 5 处常量逐值比对一致
  (含 wto_monthly 90/esr_weekly 21 裁决值)。

**回归(实际运行,非声明)**:unit 55 例全过(49→55:registry×2/
guardrails×2/incident_store×1/validate×1);回放 auto 10/10 + mock 10/10;
`make check` 五项全绿;watchdog/scan 真数据走通(scan 结果与改前一致);
batch --replay 双事件 fan-out 正常(session_id 经 Send 传递);
incident --replay-fixture 单事件路径正常。文档数字同步(49→55、81→83 文件、
AGENTS/README/STRUCTURE/DEVELOPMENT 增 check 命令与 registry 条目)。

**判例(本项目自己的)**:①SQLite `MAX(字符串列)` 是字典序聚合不是"取
最新"——聚合语义与时间语义混用时,关联子查询 `ORDER BY id DESC LIMIT 1`
才是对的;②外部模型的批量改动要按 hunk 裁决而非整文件二进制接受——
本次 34 文件里 31 原样接受、2 修改后接受、1 处设计翻转被拒,整文件接受
会把未经 DESIGN.md 的设计变更悄悄带进来;③"取证工具带上了修复动作"
(probe 发三件套)这类改动回放测不出来——fixtures 注入探针响应,只有
live 行为会变,审查时对"诊断工具与修复动作的边界"要单独过一遍。

## 2026-11-13 · 全量巡检+开发文档(逐文件导览)

**背景**:用户要求①逐文件检查清理遗留内容 ②写新人可凭代码掌握每个文件的开发文档。

**全量巡检(81 文件逐个读)+ 清理 10 处**
- **真缺陷**:`evals/runner.py` main 用 `config.mode()` 但从未 import——
  `replay -p deepseek` 无 key 时 NameError 崩溃(而非设计的"明确拒绝");
  修复后验证:输出拒绝文案 + 退出码 2;
- 死代码:tracing.py 未使用的 `from . import config`;cli.py cmd_apply 与
  supervisor._session 的函数内重复 import(模块顶已有);
- 配置遗留:Makefile .PHONY 含幽灵目标 trace/clean 且漏 agent-day;
  compose 声明的 `langfuse-ch` 卷从未挂载——clickhouse 无卷,trace 数据
  重启即失,与 trace-down 注释"数据不丢"矛盾(已挂 `/var/lib/clickhouse`);
  .env.example TPA_PROXY 仍写旧端口 7897(架构已 7898 经 proxy-relay);
- 文档失真:cli.py docstring 只列 4 子命令(实 10);README"auto 模式 9 例"
  (实 10)、evals 表"可挂 CI"(实留本地);STRUCTURE journals 8 件(实 9)、
  总数 78(工作树 81)。
- 非遗留的疑点核实后不动:DESIGN 缺 §10/§14 编号(git 全历史从未存在,
  系编号跳跃非删除残留);state.py 的 VERDICTS re-export(成对 API 面约定)。

**新增 `docs/DEVELOPMENT.md`(约 400 行)**
- §0 全局观(数据流/六节点图/supervisor/三模式/安全四层/目录树)→
  §1 逐文件精讲(全部 81 文件:关键符号/依赖关系/坑,含 10 fixture 与
  13 journal 逐个一句话)→ §2 机制深潜×5(journal 录制环/打回循环/
  防污染两处/worker 并发/三处预算)→ §3 实操(加判例四步/"我想改 X
  去哪"速查表/scratch 布局/收尾门槛);
- README 配套文档、STRUCTURE(docs 5 件+阅读路径)、AGENTS 必读序均已挂链。

**回归**:unit 49 + 回放 auto 10/10 + mock 10/10;deepseek 无 key 拒绝路径
文案与退出码验证;scratch 零残留。

**判例**:①声明的 named volume 不挂载=降级承诺悬空——"数据不丢"注释对
无卷服务是空话,巡检要看 volumes 是否真被引用;②例数/端口号类文档失真
最易积累(本次 9→10、8→9、78→81、7897→7898 同批抓出四处)——写文档时
带具体数字,就要接受数字过期时它是第一批撒谎的;③函数内重复 import 模块
级名字是无感的死代码,静态扫描(定义零引用/import 后零出现)比人眼可靠。

## 2026-11-12(午后) · esr 裁决落地/容器代理打通/日常档噪音根治

**esr_weekly 停滞=源停发非断链(用户裁决"数据在库")**
- 核实(直接拿 trade-pulse 数据):daily.log 连续两日"[exportsales] 写入 343 行"
  + live 复现同形——API/key/采集全健康,但最新周停在第 43 周(2026-10-29),
  esr_daily 公告照发 → USDA 源侧没发新周报;
- 处置:watchdog 事件先入库留档(#17 needs_human,诚实记录),再容忍 10→21 天
  (漏三期才报,tradenow 90 天裁决同款先例;源恢复可回调)。

**容器用宿主机代理:proxy-relay sidecar(通)**
- 根因:`ss` 证实 Clash 只监听 127.0.0.1:7897,bridge 容器经 host-gateway
  必 Connection refused;docker.io 又拉不了 socat 镜像(minio 判例同款环境);
- 方案:`src/tools/proxy_relay.py`(纯标准库 TCP 直通,0.0.0.0:7898→127.0.0.1:7897)
  以 `network_mode: host` sidecar 跑在本镜像里;doctor depends_on 它;
  `.env` TPA_PROXY 固化了旧 7897 端口是最后一环(实测 urllib 经 7898 → 200);
- 端到端验证:ukrbonds live 复现 10.1s 真拉 4 只债(ok=True 是真成功)。

**日常档噪音根治(两处)**
- **旧行重扫**:daily.log 不轮转,11-07 的 429 旧行每天被重扫重录,
  portwatch/tradenow 连记 5 天"惯犯"而每日单跑其实已恢复——修=read_log
  行日期标注(`=====` 段标记)+ agent-day `today_only=True`;
- **停采模块复发榜**:comexstat 7 日计 4 次进 ATTENTION,与 ingest 短路的
  "无需修复"结论自相矛盾——修=agent-day 诊断批滤停采模块+复发榜兜底过滤
  (图内短路规则保留,是直接 incident 调用的安全网)。

**cron 断链真相**:不是 crontab 坏——机器上午不在运行(11-09 全天无、
10~12 日 14:00 才开机,trade-pulse 自己的 10:30 档同样错过、@reboot
catchup 在补)。沿袭该先例给 tp-agent 加了 @reboot 补跑行(sleep 120)。

**清档**:AGENTS/README/STRUCTURE 例数同步(49 例/79 文件/15 红线/
tools 9 件)、DESIGN §4 快照体积改实数、tools 包 docstring 澄清
proxy_relay 不在白名单、README 补 proxy-relay 说明。

**回归**:unit 49 + 三模式 10/10×3;agent-day 复跑安静(仅剩修复前
已入库的冻结复发计数,7 日窗自然滚出);scratch 零残留。

**判例**:①"复现成功"契约要认采集器的吞异常形态(退出码+『拉取失败』
标记双认);②不轮转日志的"复发"必须带行日期,否则一次历史失败会被
计数成惯犯;③主机代理只听 127.0.0.1 时,host 网络 sidecar 转发是不动
用户代理配置的最小侵入解。

## 2026-11-12 · 对齐 trade-pulse 重构收尾(EAVEX/BDRY 退役、freight 清库)

**背景**:trade-pulse「代码随技能存放」重构后连发三次退役裁决——EAVEX 周频腿
2026-11-11 停采删除(ukrbonds 现役独腿=run_mi/Markets Insider,需代理)、
BDRY 干散腿 2026-11-10 退役+11-12 序列清出(market 现役=Yahoo FRO 独腿)、
freight_daily 2026-11-12 整表清库(东财禁源族)。本次把 tp-agent 全链对齐。

**代码对齐(硬破坏三处 + 语义若干)**
- **run_one 多腿入口**:ukrbonds 无 run() 只有 run_mi()(adapter 原先必崩
  AttributeError)——ENTRIES 按模块分腿(ukrbonds→run_mi、exportsales→
  run+run_daily,与 main.py collect _safe 等价);**『拉取失败』标记判定**:
  run_mi 首错即停是"打印失败返回 0"的吞异常形态,只认退出码会把腿失败
  误报成复现成功→错走 T_transient(实测抓到);
- **read_log 腿名归一化**:main.py _safe 现役腿名 ukrbonds-mi/esrdaily
  连字符/无分隔两种形态旧正则都漏——归一化到装载名;新增 daily.sh
  ②②b②c 代理补跑失败行识别(Clash 未开=代理腿断源信号);
- **探针对齐**:ENDPOINTS ukrbonds eavex.com.ua→markets.businessinsider.com;
  代理从"news.google.com 特判"改为 NEED_PROXY 主机集(market/ukrbonds 同环境,
  直连探它们只会拿到同意墙/慢超时的误导证据);NEED_PROXY + ukrbonds;
- guardrails +BDI/HARPEX/freight_daily 三词(东财禁源清库族,2026-11-12
  用户裁决代码化);mock/nodes/freshness 的 BDRY 措辞全部换 market FRO 语境。

**journal 重录 ×4**(003/007/009/010:payload 里的 docstring/速查行已换新,
旧决策全引 EAVEX/BDRY 时代语境)——按录制-回放环走:删→replay 落 pending→
对着新 payload 写。010 kerning 判例**留作历史锚点**(腿已停采,决策明示
"优先怀疑已退役路径误接线");007 复现输出换真实库数字(2514 行 FRO)。
fixtures 探针 key 随 ENDPOINTS 同步换主机(不同步=回放真触网)。

**live 验证时抓到两个环境事实(→ 均已在本日午后档处置,见上)**
- **esr_weekly 停滞**:最新 2026-10-29(14 天>容忍 10,ESR 周四发布已漏两期,
  esr_daily 却新鲜)——哨兵真发现,建议触发一次 exportsales 诊断核实;
- **容器内代理不可达**:主机 Clash(127.0.0.1:7897)curl 200,容器到
  host.docker.internal:7897 与 172.17.0.1:7897 均 Connection refused
  (疑 Clash 只听 127.0.0.1)——market/ukrbonds 的沙箱内复现/探针必失败。
  修法=Clash 开允许局域网(0.0.0.0)即可,TPA_PROXY 已指向 host.docker.internal。

**回归**:单测 43→48(read_log×4+guardrails 东财清库族×1);回放三模式
10/10×3;scan/watchdog 真数据走通;ukrbonds live 复现 ok=False(诚实判定)。

**判例**:trade-pulse 的采集器吞异常形态(打印失败返回 0)会穿透 tp-agent
的"退出码=成败"契约——复现判定要退出码+失败标记双认。

## 2026-11-08(夜 V) · 全量整理:审计出两个真实缺陷 + 330MB 清理

**审计发现并修复**
- **报告噪音缺陷**:report 节点写文件无 fixture 过滤(事件入库有)——评测一天
  刷 200+ 报告;修复=同款防污染守卫(replay 源不落盘),清 260 个噪音,
  留 12(incidents.db 引用的 10 个审计链 + ATTENTION/daily);
- **检查点虚耗**:评测一次性回放竟写 langgraph checkpoint;修复=run_fixture
  checkpointer=False(单事件路径保留,人审门要用);
- 删死代码 read_runbook.skill(HITL 挂起无调用方;DESIGN §5 留档注释)。

**清理成果**:scratch 330MB→112KB(快照/工作区/adapter/检查点全再生件);
docker prune 无悬空层。回归:43 单测 + 10/10×2 + **回放零残留验证**。

**判例**:防污染守卫要做两处(入库+落盘)——只堵一处,另一处照样刷噪音。

## 2026-11-08(夜 IV) · tradenow 裁决 + 两大件挂起

- **tradenow 停滞=误报**(用户裁决"比较延迟",2026-11-08):wto_monthly 容忍
  窗 45→90 天;哨兵复巡全绿;今日误报条目留在 incidents.db 作历史
  (诚实记录,不删);
- **挂起(用户裁决)**:v1.5 人审门基建、LLM 工具自主选择——待令再启。

## 2026-11-08(夜 III) · 哨兵+对照 harness+拒绝改码第 4 例

**已落地**
- **新鲜度哨兵**(src/tools/freshness.py):表级节奏(CADENCE 10 表,阈值宁宽
  勿严)+ 链标记(mtime+「本地日常采集开始」);agent-day 集成 + `make
  watchdog` 单巡;**首巡即真发现:tradenow wto_monthly 停在 2026-09
  (68 天>45 容忍)——已走通 哨兵→图→needs_human→ATTENTION 全程**(待人工
  核实:源滞后 vs 真停滞);
- **当日去重**(seen_recent 24h):同模块同错误一天只诊断一次——修复
  daily.log 旧错误行不轮转导致的重复诊断/复发统计污染;跨日持续由
  recurrence 第 3 天接住;
- **对照 harness**:`replay -p deepseek`(无 key 明确拒绝)+ `src/evals/
  compare.py`(金标准 vs DeepSeek 逐例并排:一致率/通过率/重写次数/token
  实账,报告落盘)+ `make compare`——key 到位后一条命令出对赛表;
- **code journal 第 4 例**(portwatch-inner-hole 拒绝改码):数据手术≠
  代码手术——拒绝三形态齐(环境类/数据类/正常修复类);
- 单测 36→43(哨兵×6 + seen_recent×1);三模式 10/10。

**注意**:今日 recurrence 计数被开发期多跑污染(同日 3-4 次),去重上线后
明起自然收敛;tradenow 停滞待人工核实。

**待办(需用户输入/下会话)**
- [ ] **人工核实 tradenow**:wto_monthly 是否真停滞(查 10 月 daily.log 有无
      tradenow 成功行/失败行;若源滞后则放宽 CADENCE 至 60 天)
- [ ] v1.5 人审门(门的基建不依赖裁决,可先建;apply 边界等裁决)
- [ ] LLM 工具自主选择(6~10h 专场)
- [x] ~~浏览器工具 D 级(排工具自主选择之后)~~ → **2026-11-24 用户裁决关单:功能不再需要**(部署与修复都在 Actions,链路无浏览器;后续不新增源),见 2026-11-24 二轮
- [ ] DeepSeek key → `make compare` 出对赛报告

## 2026-11-08(夜 II) · 快赢三连:C_parser 判例/复发升级/关联规则③

**已落地**
- 判例 010 ukrbonds-kerning(C_parser 解析级,kerning 散空格判例)——
  **分级学全覆盖**(T/A/B/C/E/unknown/规则短路/打回循环/数据质量 全有 fixture);
  journal 金标准 ×2 决策(取证含 query_db 对真实库实查);
- **复发升级落地**:incident_store.recurrence(7 日 ≥3 次)→ agent-day
  把惯犯写进 ATTENTION("勿再按瞬时自愈关闭")——T 判例从文案变代码;
- **关联规则③**:≥2 例同假设 needs_human → 共同根因面提示
  (B_config → "环境共同根因,先核代理/网络");
- 单测 33→36(规则③×2 + 复发×1);三模式 10/10。

**待办(需用户输入/下会话)**
- [ ] v1.5 人审门:interrupt 审批流(门的基建不依赖裁决,可先建;
      "批准后做什么"等用户裁决:自动应用 vs 永远人工)
- [ ] LLM 工具自主选择(第 6 项,6~10h,独立设计专场)
- [x] ~~浏览器工具 D 级(playwright 入 doctor 镜像+导航域名白名单+反爬行为闸)~~ → **2026-11-24 用户裁决关单**(功能不再需要,browser-to-curl 技能同日删除),见 2026-11-24 二轮
- [ ] DeepSeek key 到位后:金标准对照评测(10 例 + code journal 3 例)

## 2026-11-08(研究支线) · MCP/Skills 学习手册(docs/MCP-SKILLS-GUIDE.md)

**背景**:用户系统学习 MCP/skill 概念与生态(问答十余轮),要求成果随项目版本化。

**已落地(纯文档,零运行时改动)**
- 手册九章:三层概念(说法/事实判据+快递员)/获取地图(MCP 目录+Skills
  来源+商店式映射)/安装三轨道/爬虫选型/tp-agent 采用原则/安全/网络/
  **热门榜单 TOP50×2 逐行注释版**/学习路径;
- 关键沉淀:§1d 协议角色与报文时序(发起方/接收方、模型不直接说协议、
  自述对称 tools/list↔frontmatter)、§1b 远程发现(URL=厂商文档,
  Inspector 验菜单)、§2b skills 无 server/key/价格;
- 生态数据入档:Registry 47,879 / SDK 月下载 9700 万 / 49% 公司采用 /
  82% 路径漏洞警示;头部装机四件=Filesystem/GitHub/Playwright/Context7。

**结论(对 tp-agent 的影响)**:概念问答验证了现有设计的正确性——技能层
(read_runbook)与工具层(进程内)已按正确分层存在;MCP 化维持"三触发条件"
原则(§5);浏览器工具是唯一值得排期的平台型能力(D 级工作负载)。

## 2026-11-08(午夜) · 无人工干预五连:自动化闭环/健壮性/记忆/测试/code journal ×2

**已落地**
- **agent-day + cron**:唯一日常入口(扫描→批→daily 汇总→ATTENTION 文件),
  crontab 11:30 已装(trade-pulse 10:30 后);实测全链路 ✓;
- **worker 故障隔离**(单事件崩溃→error 结果不炸整批)+ **快照保留 10 份**;
- **经验记忆**:classify payload 携带同模块最近 3 次真实诊断(评测不入库,
  replay 时记忆为空——可复现性优先);
- **单测层 33 例 + Makefile + GH Actions**(unit 纯逻辑 CI 可跑;eval 需
  trade-pulse 数据留本地);tests/ 已挂载容器并入镜像;
- **code journal ×2**:FAS=看码后刷新 UA 指纹(头三件套已在位,不做无效加头)、
  BDRY=refuse 拒绝改码(环境类;refuse 成为编辑规格的合法形态);
- 回归:unit 33 通过 0.4s + 三模式 replay 9/9。

**判例(本项目自己的)**
- pytest 在容器里收集 0 例:tests/ 未挂载未 COPY——两处都要;
- `*[gen] or [x]` 语法非法,starred 表达式不能参与 or——先算列表再展开。

**明天待验(部署≠跑了判例)**:11:30 后查 scratch/logs/agent-cron.log
有无「日常档开始」行 + daily-YYYYMMDD.md 生成。

**待办(需用户输入/下会话)**
- [ ] v1.5 人审门:interrupt 审批流——**等用户裁决 apply 边界**
      (批准后自动应用主线分支 vs 永远人工执行)
- [ ] LLM 工具自主选择(第 6 项,工作量大,独立设计专场)
- [ ] DeepSeek key 到位后:金标准对照评测(9 例 + code journal 3 例)

## 2026-11-08(深夜 II) · 生成-校验-打回循环(用户问询:节点输出检查/打回)

**审计结论**:检查-路由已有(ingest/investigate 两处条件边),但"打回上游
重做"缺失——veto 命中是一票降级 needs_human,不重试。

**已落地**
- propose→veto→打回循环:否决理由经 veto_feedback 随 payload 回流重写,
  预算 2 次(MAX_PROPOSE_RETRIES),耗尽才降级;route_after_propose 路由;
- JournalLLM 列表型条目=多稿决策队列(打回场景逐稿弹出,文件保持完整队列);
- DeepSeek 提示词加"收到 veto_feedback 换正面表述重写"指令;
- 判例 009 veto-retry-negation:首稿否定式踩双红线(绕反爬+伪造签名)→
  打回 → 第二稿含法兰克福判例正面表述通过;mock 的 E 级方案同步补判例措辞;
- 回归:三模式 9/9;journal 17 次调用 vs mock 16(多出即重写稿)。

**叙事价值**:§3b 否定式误杀从"人工兜底"变"自愈循环"——这是
Evaluator-Optimizer 模式(生成-校验-打回)在护栏场景的最小实现。

## 2026-11-08(深夜) · Langfuse 可观测性(用户需求:看 agent 工作进度)

**已落地**
- 自托管 Langfuse v2(compose profile=tracing):web+postgres+clickhouse
  (25.3-alpine)+redis;不启用零开销;`docker compose --profile tracing up -d`;
- 埋点层 src/tracing.py:三层降级(无 key no-op/服务不可达静默/单点吞掉),
  节点=span、LLM 决策=generation(token 差值)、批=session 归组
  (supervisor worker 共享 batch:* session);
- 覆盖面:诊断图(经 build_graph tracer 参数+节点观察器包装)、评测回放、
  supervisor 批、code agent(TracedLLM 代理);`.env` 预留 LANGFUSE_*;
- 回归:mock/auto 8/8(no-op 模式),镜像带 langfuse 2.x SDK。

**启动攻坚判例(值得留档)**
- docker hub 直连被墙:daocloud 有 langfuse(2 与 latest)但 minio 403 →
  **锁 v2 免对象存储**(v3+/v4 需 S3);
- v2.9x 反移植了 v3 的 CLICKHOUSE_MIGRATION_URL:不设 = "no scheme" 报错;
  且必须原生协议 DSN `clickhouse://default:pwd@host:9000`(http:// 会报
  unknown driver,坑两跳);
- CLICKHOUSE_PASSWORD 是给 default 用户设密,不存在 clickhouse 用户;
- v2 镜像无独立 worker(/app/web/server.js 单进程),compose 勿配 worker;
- 容器内 wget localhost 走 IPv6 而 CH 只听 IPv4 → 假"拒连",测试用容器名;
- compose 锚点 environment 在 web/worker 间共享可用(&langfuse-env)。

**待用户一步**:浏览器 localhost:3000 注册 → org/project → 拷 key 填 .env
(之后任意运行即上图)。

## 2026-11-08(夜) · code agent(用户裁决:必须全程 Docker,开发期 GLM 模拟)

**已落地**
- `src/codeagent/`:runner/workspace/provider 三件;
- 六层安全:沙箱门(TPA_SANDBOX)→ 工作区覆盖层 → 受限编辑词汇
  (查找-替换对,find 恰好一次)→ 目标白名单 → 快照库验证 → patch 待人审;
- `.env` 预留 TPA_CODE_AGENT/TPA_CODE_API_KEY/TPA_CODE_BASE_URL/TPA_CODE_MODEL;
- GLM 编辑规格金标准 ×1(journals/code/portwatch-deep-paging:海峡回填块
  3→2,对着真实源码写,数值注明待人审复核);
- 实测闭环:apply 全链路(诊断→改码→diff veto→live 验证 12.1s→patch 落盘),
  主线零接触;沙箱门验证(清 TPA_SANDBOX 即拒绝);三模式回归 8/8。
- run_one.run_collector 参数化 tp_root(工作区验证复用同一 adapter)。

**限制(诚实声明,README/DESIGN 已记)**
- 沙箱验证=无回归,≠修复确认(需触发原失败场景,如 backfill 腿);
- cmd_apply 诊断段用 auto provider(独立跑 build_graph 未过 journal 映射,
  proposal 文案与金标准略异——不影响方向,待 v1.5 统一)。

**待办(下次会话按序)**
- [ ] code journal 扩:fas-akamai(加浏览器头三件套的编辑规格)、
      bdry-403(config.json 环境段?属环境类不动码,适合做"拒绝改码"用例)
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照(8 例+code journal)
- [ ] v1.5:interrupt 人审门接 apply(patch 批准后由人类执行 → 批准后自动
      应用到主线分支?需用户裁决应用边界)
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)

## 2026-11-08(晚) · 审计补齐:token 计量/多agent并行/结果交互/egress

**背景**:用户对照 agent 工程清单审计(模型配置/护栏/token/并行/交互),
确认缺口后按优先级补齐。

**已落地**
- **token 计量三层**:LLM 实例累计(DeepSeek 逐响应 usage,重试轮也记账;
  mock/journal 记 0 只计调用)→ state 快照 → 报告头/评测合计/批量汇总;
  TPA_PRICE_*_MTOK 可选货币换算;
- **supervisor 多 agent 图**(src/graph/supervisor.py):Send fan-out 并行
  worker(async+ainvoke 真并行)+ 确定性汇聚(同上游风暴/多源瞬时关联,
  判例驱动);live 实测 3 事件 14.2s(含 2× ArcGIS 真复现+快照拷贝);
- **事件存储**(incident_store):诊断历史落 scratch/incidents.db 可查询
  (`cli incidents`);防污染守卫两轮加固(fixture 前缀 → replay_stdout 特征);
- **egress 白名单**:探针仅 ENDPOINTS∪TPA_PROBE_EXTRA_HOSTS,不跳重定向
  (301 上抛=端点迁移证据);
- mock 补 429 规则(持续限流→A_endpoint,引 ESR 退避判例);
- 回归:三模式 8/8、离线批不落库、运维史干净(3 例 live)。

**新判例(本项目自己的)**
- langgraph 节点名≠state 键:supervisor 的 aggregate 又撞一次(§8 判例应验)
- async 节点必须 ainvoke——sync invoke 报 "No synchronous function provided"
- 事件防污染看 source 前缀不够(batch-replay 绕过),按"带 replay 数据
  即离线"判定才封死
- supervisor worker 并发写同一 checkpoint sqlite 会锁库 → worker 关
  checkpointer,记录职责归 incident_store(DESIGN §11 取舍)

**待办(下次会话按序)**
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照评测(8 例全套+token 实账)
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)
- [ ] (小)mock 的 reproduce_ok 分支文案对非 USDA/FGIS 源不贴切(低优先)
- [ ] (小)aggregate 的第三条关联规则(批量 needs_human 共同环境根因)留了头未写

## 2026-11-08(下午) · 判例扩充 ×5 + live 链路验证

**已落地**
- 新判例 fixture ×5(共 8):fas-akamai-403(头三件套=合法 B 类)、
  portwatch-inner-hole(kind=data_quality,阶梯正交→unknown 转人工)、
  comexstat-retired-noise(停采误报,ingest 规则短路 diagnosed)、
  bdry-429-retry(T)、bdry-403-proxy-missing(B_config 代理腿);
- 事件分型(kind: error|data_quality)贯穿 incident/classify/mock/CLI;
- 停采档案解析(read_runbook.retired_modules)——ingest 识别历史误报直接结案;
- 断言升级:proposal_must_contain(质量断言,原只有 must_not 护栏断言);
- **eval 发现并修复设计缺陷**:unknown 分支预算循环空转 6 轮刷重复证据、
  挤掉有效上下文 → investigate_done 收敛标记(DESIGN §7 判例);
- mock 规则细化:market-403→B_config、exportsales-403→A_endpoint
  (判例特异度先于通用 4xx 形态)、B 级提案分支、unknown 提案补回补先例;
- **live 链路验证**:incident -m ukrbonds 真采集器快照复现 57.6s 成功,
  生产库零接触,三模式 8/8 全绿。

**待办(下次会话按序)**
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照评测(8 例全套)
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)
- [ ] (小)mock 的 reproduce_ok 分支文案是 USDA/FGS 通用判例,对其他源
      不贴切(ukrbonds live 验证时可见)——journal 模式无此问题,低优先

**判例(本项目自己的)**
- langgraph 节点名不得与 state 键同名(reproduce/report 撞过,已冠 step_)
- invoke 命中已完成 thread_id → 直接返回旧终态不重跑(极具迷惑性,已修)
- compose env_file 必须存在:仓库根放了占位 .env(gitignore)
- 容器 root 写挂载卷 → 主机 rm 不掉;compose 已固定 user: 1000:1000
- 手工编辑 journal JSON 丢 classify 收尾括号(JSONDecodeError 于 classify)——
  journal 是契约文件,改后必须过一遍 replay 再提交

## 2026-11-08(上午) · journal 模式会话("零 API 成本真模型")

**已落地**
- JournalLLM 决策日志回放:录制-回放环(`replay -p journal` 落 pending →
  GLM-5.3 填 `src/evals/journals/*.json` → 走真实校验链入图);
- GLM-5.3 真实决策 ×6(三案例 classify+propose,基于真实 payload:
  速查行+判例 docstring),journal/auto/mock 三模式回放全绿;
- 修复:invoke 复用已完成 thread_id 返回旧终态(评测改唯一 id,
  DESIGN §8 判例);compose `user: 1000:1000` 治 root 属主产物;
- validate_decision 抽公共件(三 provider 共用),枚举单一事实源
  (llm/graph_state_enums.py)。

**关键认知(面试素材)**
- veto 关键词不识别否定式——方案文本必须正面表述(§3b);
- journal 决策要"看着 payload 写",这是它与 mock 规则的本质区别。

**待办(下次会话按序)**
- [ ] 新判例 fixture:FAS Akamai 403(完整浏览器头三件套=合法 B 类)、
      ports_daily 增量盲区、comexstat 停采误报(scan 实测发现的 ingest
      拒绝路径)、BDRY 429(代理腿)——每个都走一遍 journal 录制环
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照评测
- [ ] live 复现实测(容器直连 USDA/FGIS;newswatch/market 走 host 网关代理)
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)

**判例(本项目自己的)**
- langgraph 节点名不得与 state 键同名(reproduce/report 撞过,已冠 step_)
- invoke 命中已完成 thread_id → 直接返回旧终态不重跑(极具迷惑性,已修)
- compose env_file 必须存在:仓库根放了占位 .env(gitignore)
- 容器 root 写挂载卷 → 主机 rm 不掉;compose 已固定 user: 1000:1000

## 2026-11-07 · v1 骨架会话(项目创建)

**已落地**
- Docker 沙箱(python:3.12-slim 本机镜像,零下载):trade-pulse/src 双只读挂载
- 模型层:MockLLM(规则剧本)+ DeepSeekLLM(httpx 直调,JSON 校验×3 重试),key 预留 .env
- 工具层 5 件:read_log / run_one(快照库复现)/ query_db(只读 SQL)/
  read_runbook(速查表行+判例 docstring)/ http_probe(GET-only)
- LangGraph 图六节点两条件边 + SQLite checkpointer;红线 veto 12 条
- 判例回放 3/3 全绿(fgis 云机房抖动 T / portwatch 深分页 400 A / 乌债 403 墙 E)
- scan 实测:从真实 daily.log 挖出 3 个历史断源(portwatch/tradenow 429、comexstat 429)

**待办(已并入 2026-11-08 会话清单)**
- [x] DeepSeek key 到位前:journal 模式替代(2026-11-08 用户裁决落地)

**判例(已并入上方判例清单)**
