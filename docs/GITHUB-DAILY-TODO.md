# 上线定时与开源切换清单

> 更新于 2026-11-25。试点期的首轮验证、三把 secret 配置、Codespace 联调与开源前安全/workflow 收口均已完成；本文件仅保留**剩余待你拍板的动作**。完整操作手册见 [GITHUB-RUNBOOK.md](GITHUB-RUNBOOK.md)。

## 一、当前进度

| 事项 | 状态 |
|---|---|
| 快照播种与每日滚动发布 | **已完成**（`db-20261125.gz` / `incidents.db` / `console-20261125.tar.gz`） |
| Actions 密钥（`FAS_API_KEY` / `DEEPSEEK_API_KEY` / `TPA_CODE_API_KEY`） | **已完成**（诊断与修复双 AI 均统一为 `glm-5.3-flash`） |
| Actions `daily` 全链实跑 | **已全绿**（2026-11-25 Run `#45572260829` 全源健康，耗时 **2m53s**） |
| Actions `ci` / `daily` 开源前加固与自愈合一 | **已完成**（`ci` 限 `main` + 跳过纯文档防误触发、`daily` 加 fork 守卫并合入病历库与强 bug 直修四闸全自动，移除独立 `repair.yml`） |
| 隐私脱敏与安全文件 | **已完成**（清除 `patient/docs/README.md` 个人远程桌面/Tailscale IP、脱敏 `PROGRESS.md`、`SECURITY.md` 与 `.gitignore` 加固） |
| 定时触发（`daily.yml` `schedule`） | **待启用**（仍注释着，未经明示不开启） |
| 仓库转公开（开源） | **待切换**（见下节清单） |

## 二、启用每日定时（你决定开跑时做）

1. 如果期间本机也跑过 `make daily`，当天先在本机执行 `make publish-db` 对齐最新数据血缘；若一直以 CI 为准可跳过。
2. 取消 `.github/workflows/daily.yml` 中 `schedule:` 两行注释并推送到 `main`，此后每天北京时间 10:33 自动运行（已内置 fork 守卫，仅在主仓定时跑）。
3. 恢复后次日确认 Actions 绿色通过；此后停用本机手动 `make daily`（本地 crontab 注释继续保留作回退）。

## 三、开源当天切换清单

1. **补 `LICENSE` 文件**：选定开源协议（如 MIT 或 Apache-2.0）后在仓库根目录新增 `LICENSE`。
2. **确认 AI 调用留档与病历本是否对外公开**：当前 `llm-daily-*.md` / `llm-repair-*.md` 与 `casebook.md` 会上传至 Release「`snapshots`」（不含 API key，但含完整 prompt、模型回复与历史修复方案）。公开仓所有人可见；若不想公开 prompt 留档，可将 `daily.yml` 中写入 `TPA_LLM_TRACE=0` 关闭。
3. **控制台改 GitHub Pages 直看**（可选）：在 `daily.yml` 补充 Pages 部署步，开放浏览器直访 URL，不再需要下载 Artifact 解压。
4. **镜像缓存可改推 GHCR**（可选）：公开仓库 GHCR 免费，可省去 runner 拉取/重建缓存开销。
5. **定时任务加 keepalive**（重要）：GitHub 公开仓库连续 60 天无代码提交会自动停用 `schedule` workflow，需要保活机制或定期提交。
6. **关于旧 Git 历史（透明提醒）**：本次已从当前分支移除历史文档里的个人主机名/Tailscale 内网地址，但旧 commit 历史中仍留有记录；若希望完全干净的公开历史，开源时可选择在全新公开仓做单次干净初始提交，或使用 `git filter-repo` 清理后再公开。
7. **清理开发期测试失败的旧 Actions 记录**（可选）：开源前可在 Actions 页面删掉早期调测失败的运行记录，让主页更整洁。
