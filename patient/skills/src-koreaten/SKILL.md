---
name: src-koreaten
description: 韩国旬报多通道原始档案采集技能（korea_tenraw：关税厅官方附件 kcs_attach 通道 + Wayback 快照 wayback 通道）。排查韩国旬报附件缺档、历史档案补全或 Wayback 回填时使用。
---

# src-koreaten：韩国旬报多通道原始档案采集器

- **上游接口**：`https://www.customs.go.kr`（官方附件 `nttFileDownload.do?fileKey=`，免会话直连）；Wayback 回填段另走 `https://web.archive.org`（次级主机，受限网络需代理）
- **目标表**：`korea_tenraw`（`kcs_attach` / `wayback` 通道），并经 `flash_fill_from_archives` 回补 `korea_flash` 缺期
- **更新节奏**：`run` 挂载点 = `attach_pass`（增量窗 `attach_recent_days`，默认 180 天，随旬报发布追新附件）；`wayback_backfill` 与全史附件补档仅走 `backfill`
- **配置键**：`koreaten`（`proxy` 留空 = 跟随环境变量 `http(s)_proxy`；`attach_sleep`；`attach_recent_days`；`skip_wayback`）
- **消费节区**：§九 东亚外贸晴雨表（韩国档案支撑）

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py koreaten                    # 增量:追新附件 + 档案→flash 补缺
python3 skills/tp-collect/scripts/run_one.py koreaten --proxy            # 受限网络(仅回填段需要)
# Wayback 深回填 / 全史附件补档(串行,勿与其他写库任务并发):
#   python3 main.py backfill
```

## 业务约束与不变式

- 附件落 `patient/data/korea/attach/`（文件名 = `{期号}__{附件名}`，全局唯一）；`korea_tenraw.extra.files[].path` 记录的是登记时的绝对路径，**判断「已归档」一律按文件名解析到当前 `ATTACH_DIR`**（`_local_attach`）——迁移与容器挂载下旧绝对路径失效，按原路径判会触发全史重下。
- 对 `customs.go.kr` 保持 `attach_sleep`（默认 1.5s）+ 失败冷却 45s 重试；连续 6 个附件失败即熔断本轮（幂等，重跑续）。
- agent 诊断沙箱内 `patient/` 为只读挂载：下载成功但落盘失败时打印「只读挂载,跳过落盘登记」且不计入失败熔断。
- `web.archive.org` 在受限网络环境下需走代理：CDX 大页易 5xx，须分页+退避重试，快照抓快会触发 429；CDX 结果缓存于 `patient/data/cache/wayback_cdx.json`（12 小时）。
- CI 冷档案：附件盘不随数据库快照走，`run` 只追增量窗内的缺档附件，历史缺档由 `backfill` 补。
