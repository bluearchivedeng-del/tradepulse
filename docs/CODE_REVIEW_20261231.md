# tp-agent 全量代码审查档案

- **分支**：`wip/code-review`（自合并后 main `41957ff` 切出；**未动 main**）
- **日期**：2026-12-30 ～ 2026-12-31
- **基线**：修复 P0-1 死锁后 `make test` = **363 passed / 6 skipped**（4 分 16 秒）
- **方法**：三路只读代理分区深扫（runtime 采集器 / src 编排 / 控制台+测试）+ pyflakes/vulture 静态候选 + 每条发现人工引用核对（懒加载映射 / `_GROUPS` / registry 字符串 dispatch / SKILL 装载名 / config 键 / tests 调用面）+ 合并裁决法证（25 个冲突文件对照双亲）
- **红线**：全程未削弱任何安全测试；`runtime/` 零三方依赖保持；`test_oil_balance` 字节级 SHA 守卫未触碰；数据库只读；密钥类文件零接触
- **合并质量**：你的 EIA 合并（41957ff）经法证 **零语义丢失**（engine.py 取 wip 版即超集；schema.py 少 `run_brief` 与 brief.py 删除自洽；registry 保留两侧 freight/eia 改动）

## 一、发现与修复总表（按优先度排序）

| # | 优先度 | 发现 | commit | 单步还原 |
|---|---|---|---|---|
| 1 | **P0-1** | Langfuse 懒初始化同线程自死锁（origin/main 带病） | `7a0e554` | `git revert 7a0e554` |
| 2 | P0-2 | `seasonal_band_chart` 死函数（§九瘦身后零调用，99 行） | `7858242` | `git revert 7858242` |
| 3 | P0-3 | `_current_spec_fingerprints` 死包装（src/ 面唯一真死函数） | `246e330` | `git revert 246e330` |
| 4 | P0-4 | `ui.ROOT` 纯死写 + `console_ui.ROOT` 仅派生用 | `adb7fad` | `git revert adb7fad` |
| 5 | P0-5 | 根目录 Langfuse 调试转储无 gitignore 罩 | `cdd4ec9` | `git revert cdd4ec9` |
| 6 | P1-1 | eia `_shift_ym` 与 `kernel/parse.shift_ym` 逐字重复 | `19b0202` | `git revert 19b0202` |
| 7 | P1-2 | `net.fetch(proxy=)`/`get_opener`/`_OPENERS` 死通用性（9 调用点零使用） | `625bc02` | `git revert 625bc02` |
| 8 | P1-4 | kcs 双份手写浏览器头 | `840c6be` | `git revert 840c6be` |
| 9 | P1-3 | esr/eia 两份 `_redact_key` 规则漂移 → `net.redact_key` | `5c51fee` | `git revert 5c51fee` |
| 10 | P1-5 | search_texts 去重核心双实现 + 12_000 魔数双写 | `df7c8a2` | `git revert df7c8a2` |
| 11 | P1-6 | cli check Qdrant 探活与 `health_check()` 同构 | `ec136ee` | `git revert ec136ee` |
| 12 | P1-7 | 四份 console 路径夹具三胞胎 → conftest 单一夹具 | `73ee370` | `git revert 73ee370` |
| 13 | P1-8 | §九 `__init__` 8 个无消费复导出 | `f9febe0` | `git revert f9febe0` |
| 14 | P2-a | 小修批（只写属性/死参/陈旧排除/占位形参正名/pyflakes 三清/口径注释） | `17a6b81` | `git revert 17a6b81` |
| 15 | P2-b | runlog `wasde_dates` 收下即弃修复（--only 留档 WASDE 行恒"未配置"） | `67dd525` | `git revert 67dd525` |
| 16 | P2-c | 三守护测试（装载名防漂移/镜像同步/remark_hash 平价）+ AGENTS.md 补全 | `d0ff982` | `git revert d0ff982` |

每批守门：P0（定向 129 passed）→ P1 第一波（全量 363 passed）→ P1 第二波（全量 363 passed）→ P2（全量 + orchestrate-dry + verify + accept.sh，见第五节终验记录）。

## 二、P0-1 详情（本轮最重要的发现）

**现象**：合并后 main 本地 `make test` 挂死 13 小时（pytest CPU 仅 4 秒）；`tests/test_audit_bugfixes.py::test_provider_reserves_max_tokens_and_avoids_consecutive_user_messages` 首当其冲。

**根因**（faulthandler 线程栈实锤）：`_get_client()` 持非重入 `_CLIENT_LOCK` → 锁内 `_build_default_sdk_client()` → `_register_extra_secrets()` 重入同锁 → **同线程自死锁**。第二条同型路径：锁内 except 分支 `_warn_once()` → `_merged_extra_secrets()` 重入。

**触发条件**：`config.langfuse_enabled()` 为真——你本机配置了 Langfuse（栈在跑）→ 本地必挂（`make test` 挂死、`make daily` 首次 LLM 调用同样会挂）；CI 未配 Langfuse → 全绿掩盖至今。**该 bug 在 origin/main 本就存在**（`5d01757` 迁移官方 SDK v5 引入，与 EIA 合并无关）。

**修复**：`_CLIENT_LOCK` 改 `threading.RLock()`（一行根治两条重入路径）+ 挂点测试补 `is_tracing_active` 隔离补丁（单测不再依赖环境是否配置 Langfuse）。

## 三、P2 批次明细

1. `qdrant_store.InMemoryVectorStore.payload_indexes` 只写属性两处删除（纯测试替身，真实索引逻辑在 `_ensure_payload_indexes`）
2. `langfuse.TraceHandle.root_span_id` 只写行删除
3. `sections/energy/eia.py _steo_month_window` 的 `sids=None` 死参数删除（两调用点均不传）
4. `scripts/snapshot.sh` 陈旧 `CONSOLE_EXCLUDE="ports_daily.csv"` 排除删除（该 CSV 已不导出，三处引用一并清理）
5. `runlog.record_observe` 的 `_wasde_dates` 收下即弃修复：改名 `wasde_dates` 并落 `self._wasde_dates`，`render_markdown` 在 `--only` 模式（无规划器输入）下回退显示——修复"§1 WASDE 近 12 期恒显（未配置）"的留档完整性 bug
6. 测试占位形参改名：`half_boom(...td...)`→`today`、`run_fn=lambda mod, to:`→`_timeout`（签名镜像，不可删只可正名）
7. `AGENTS.md` 同步约定补全：skill_runner 六镜像常量 + run_one `_PROXY_MODS` + `(装载名)` 校验表述修正
8. `registry.py` usda 条目注释：`psd_annual`/`circular_issue` 有意不重复登记新鲜度
9. `verifier.py` `_VERDICTS` 注释：corrected/unverified/none 三桶与提取侧词表对齐、counts 恒 0 属预期
10. `planner.py` `_shift_ym` 加"刻意拷贝"注释（容器挂载边界，防未来误判再"去重"）
11. **新增守护测试** `test_active_table_aliases_sync_with_registry`：collectors.md 现役表 `(装载名)` 与 registry 逐值对齐（原仅停采档案有校验）
12. **新增守护测试** `test_skill_runner_and_run_one_mirrors_match_registry`：skill-runner 容器零 `src/` 挂载导致的六个手工镜像常量 + `_PROXY_MODS`，与 registry/main 单一事实源逐值钉死
13. **新增守护测试** `test_remark_hash_parity_with_tp_extract_twse_labels`：跨模块边界刻意双实现的 remark_hash 同源契约钉死
14. pyflakes 修正版全仓扫描捞出的 3 处：verifier 死 `import re`、test_console_integrity 死 `timedelta`、test_twse_labeling 无占位 f-string

> 注：首轮"pyflakes 全仓 0 发现"是**假阴性**——xargs 分批 + `>` 重定向互相截断，仅存最后一批输出。修正后全仓重扫为上表 3 处真发现 + energy 7 条故意的供单测复导（`# noqa: F401` 已标注，pyflakes 不认 noqa 属预期）。

## 四、审后不动清单（记因，均为亲自核实后的裁决）

| 项 | 不动原因 |
|---|---|
| `tp-extract` `TextFieldSpec`/`text_fields` 机制 | tp-extract SKILL.md:11 明文声明"默认关闭的源级扩展能力，供未来文本源复用"；引擎已接线、注释明确；删除会变更 spec_fingerprint 触发存量 needs_review 重提。**保留** |
| 内网 RPC HTTP 客户端三处（executor/_post、docker_backend×2） | 首轮未擅动；复审合并阶段已统一为 `trust_env=False` 并补安全回归测试（见第十节） |
| freight 本地 UA 变体 | 现 UA 在新浪线上端点工作正常；纯统一化改动无法离线验证拒风控风险。保留并在此记账 |
| planner 三个别名（`_wasde_avail_date` 等） | 承载 WASDE 领域文档与命名语义，内联损失可读性，12 行收益不值 |
| `summary.py` `energy_rendered` 语义漂移（实为"有数据"非"已渲染"） | 改名会变更 summary.json API 字段（MCP get_console_snapshot 消费方）+ 关联测试断言，属跨面 API 变更，留你决策 |
| `console_ui._esc` 与 `changelog._esc` 双实现 | changelog 须支持独立 CLI 冷启动，import console_ui 会连带拉入 charts/tp 桥，两行代码不值此耦合 |
| `twse_labels.remark_hash` 与 `twrevenue._remark_hash` 双实现 | 跨 tp-extract/tp-console 边界刻意不互相 import；已用新平价测试钉死同源契约（见 P2-13）替代代码合并 |
| `eia.py._fmt_rev` 与 `psd.py._fmt_rev` 同名 | 同名不同义（HTML 着色 span vs 百分比封顶），不可合并 |
| `charts.generate`（§七 债券图）在共享库文件里 | 活代码（signals.py:73 调用）；挪去专属 section 属结构美化，churn 大于收益，不动 |

## 五、环境清理（非 git 内容，本机已执行）

- `tp-agent-proxy-relay-1` 幽灵容器已删：`f0a8361` 退役 proxy-relay 后旧容器残留，`src.tools.proxy_relay` 模块已不存在导致无限崩溃重启
- `runtime/skills/{src-china,src-jodi,src-paj,src-oilcurve}/` 四个只含陈旧 `__pycache__` 的残留目录已删（无跟踪文件）
- 根目录 `trace-dcdf7…json`（Langfuse API 手动导出调试转储，2026-12-25 抓取）保留在磁盘、已由 `.gitignore` 新条目罩住防误提交

## 六、假阳翻案记录（防未来被工具误导盲删）

- `test_energy_console.py:712 td` / `test_orchestrator.py:464 to`（vulture 100% 置信）：monkeypatch 替身/回调的**签名占位参数**，删除会破坏 arity → 已改名而非删除
- `kcs.py:93 addheaders`（vulture）：urllib OpenerDirector 官方机制消费（每次请求前填充未重定向头），删除会改变出站指纹可能触发政府站风控
- `skill_runner.py`/`sandbox_server.py` 的 `do_GET/do_POST/log_message/daemon_threads/protocol_version/close_connection`：http.server 框架钩子
- `tp/__init__.py` `__getattr__/__dir__/__package__`：PEP 562 懒加载协议
- `tp-extract/reduce.py` `handle_starttag/endtag/data`：HTMLParser 钩子
- `orchestrator/schema.py`、`research/schema.py`、`rag/schema.py` 全部 TypedDict/state 字段：经字符串键/反射循环消费，全活
- `codeagent/graph.py` `pending_*` 变量：跨节点流式状态机中转字段
- tests 中 `assert "paj"/"jodi"/"oilcurve" not in ...` 一类：故意的防复活守卫，非残留
- `POST_HOOKS` 空注册插槽：docs/ARCHITECTURE.md 承诺的公开扩展 API，保留

## 七、遗留建议（供后续决策）

1. ~~内网 RPC trust_env 统一~~ → **已于复审合并阶段落盘**（`RemoteSkillRunner._post` 加 `trust_env=False` + 安全回归测试）
2. ~~CI 目前不跑 `make test`~~ → 勘误：`.github/workflows/ci.yml` 实际会在 push/PR 跑 `pytest tests -q`，此前未拦住死锁系因 CI 未配 `LANGFUSE_*` 且缺锁重入单测；**已于复审补齐 `_CLIENT_LOCK` 死锁回归测试与 `conftest.py` 全局 Langfuse 环境隔离**
3. `summary.py energy_rendered` 改名（跨 API 变更）
4. `RETIRED`/停采档案可考虑补记 jodi/paj/oilcurve/china 四个"实验后即删"的模块口径（你定措辞）
5. STEO 数据上 GitHub 的老话题（Release db-*.gz 为 CI 在 main 产出，wip 合并后 CI 会自动带上 EIA 表；或手动 `main.py backup` + `snapshot.sh publish-db` 对齐一次）

## 八、终验记录（2026-12-31，全部通过）

| 关 | 结果 |
|---|---|
| `make test` 全量 | **366 passed / 6 skipped**（基线 363 + 3 个新守护测试） |
| `make orchestrate-dry` | 选中 11 / 跳过 5，跳过理由全部正确（eia 十二月快照判停准确） |
| `make verify` | 确定性守门 524 项（告警 22，正常水位）；控制台重生成 167 图 + 15 CSV（与审查前同量）；库备份 db-20261231.gz |
| `accept.sh` | 归零 diff 空 / 零孤儿（167 张）/ 零缺失 / CSV 连跑哈希稳定 / summary.json 合法 —— **全部 PASS** |

## 九、审核指南

```bash
git fetch origin
git checkout wip/code-review
cat docs/CODE_REVIEW_20261231.md    # 本档案：每步发现/证据/commit/单步还原命令
git log --oneline 41957ff..HEAD     # 16 个审查 commit 按优先度排列
```

- **批次边界指针**：`wip/code-review-p0`（=P0 全批终点 `cdd4ec9`）、`wip/code-review-p1`（=P1 全批终点 `f9febe0`）；只想合并到某优先度为止就 merge 对应指针而非 tip
- **不要哪一步**：`git revert <该步 commit>`——各步相互独立（P1 内每项也是独立 commit），还原任何一步不影响其余
- **只想看某优先度的净效果**：`git diff 41957ff..wip/code-review-p0`（P0 净 diff）、`git diff cdd4ec9..wip/code-review-p1`（P1 净 diff）、`git diff f9febe0..HEAD`（P2+档案净 diff）
- 合并整批进 main 后若不想保留本档案于仓库，单独 `git rm docs/CODE_REVIEW_20261231.md` 即可（它是最后一个 commit 的全部内容）

## 十、复审补充优化与合并记录（2026-12-31）

按 `wip/code-review-p0` → `wip/code-review-p1` → `wip/code-review` 顺序逐批 `--no-ff` 合并进 `main` 后，复审补齐以下遗漏项与安全/测试加固：

1. **全局 Langfuse 测试隔离 + P0-1 死锁回归测试**：`tests/conftest.py` 新增 `autouse` 夹具 `_isolate_langfuse_env`，全测试套件统一剥离本地 `.env` 的 `LANGFUSE_*` 并复位客户端（防其他单测误启真实 SDK/导出线程拖慢测试）；`tests/test_langfuse.py` 新增 `test_get_client_reentrant_lock_no_deadlock_on_init_and_error`，以线程超时守门覆盖初始化与异常两条 `_CLIENT_LOCK` 重入路径。
2. **内网 RPC 统一禁代理（安全加固）**：`src/orchestrator/executor.py` 的 `RemoteSkillRunner._post` 补 `trust_env=False`（与 `docker_backend.py` / `qdrant_store.py` / `langfuse.py` 一致，防止内网 Bearer Token 误经外部代理转发），并在 `tests/test_security_hardening.py` 新增回归单测。
3. **补齐遗漏单测与收敛**：`tests/test_orchestrator.py` 补 `--only` 留档展示 `WASDE 近 12 期` 的断言（覆盖 P2-b）；`runtime/skills/tp-console/sections/energy/eia.py` 冗余 `_shift_ym` 收敛至 `tp.parse.shift_ym`（`twse_labels.py` 独立加载副本补注释）；`scripts/snapshot.sh` 头部清理遗留 `ports_daily.csv` 注释；`tests/test_registry.py` 收紧 `_ENTRIES` 全量元组比对；`tests/test_audit_bugfixes.py` 与 `tests/test_console_integrity_and_skills_eval.py` 6 处内联路径注入改用 `ensure_console_path`；`src/orchestrator/graph.py` 改为 `from langgraph.types import Send` 消除 LangGraph v1.0 弃用告警；`src/mcp/tools.py` 修正 `dedupe_text_sections` 返回类型标注。

