SHELL := /bin/bash
.PHONY: build check test unit eval eval-mock batch watchdog casebook agent-day agent-apply daily restore-db publish-db secrets-check secrets-sync help

build:            ## 构建容器镜像
	docker compose build

check:            ## 环境自检（挂载/数据库/权限/代理/模型）
	docker compose run --rm agent python3 -m src.cli check

test: unit eval   ## 全量测试 = 单元测试 + 判例回放

unit:             ## 单元测试
	docker compose run --rm agent python3 -m pytest tests -q

eval:             ## 判例回放（auto 模式）
	docker compose run --rm agent python3 -m src.cli replay

eval-mock:        ## 判例回放（规则引擎基线）
	docker compose run --rm agent python3 -m src.cli replay -p mock

batch:            ## 扫描 daily.log 并行批诊断
	docker compose run --rm agent python3 -m src.cli batch --from-scan

watchdog:         ## 新鲜度哨兵巡检（表节奏 + 采集链存活）
	docker compose run --rm agent python3 -m src.cli watchdog

casebook:         ## 查看历史病历库并导出 scratch/casebook.md
	docker compose run --rm agent python3 -m src.cli casebook --export

agent-day:        ## 日常自愈档：扫描 + 哨兵 → 批诊断 → 病历沉淀 → 强 bug 直修
	mkdir -p scratch/logs
	set -o pipefail; docker compose run --rm agent python3 -m src.cli agent-day $(if $(AUTO_REPAIR),--auto-repair,) 2>&1 | tee -a scratch/logs/agent-day.log

FIXTURE ?= portwatch-deep-paging
VERIFY ?= true

agent-apply:      ## 手动沙箱修复调试（LATEST=1 选取最新真事件 / 默认按 FIXTURE 重演）
	docker compose run --rm agent python3 -m src.cli apply \
	  $(if $(LATEST),--latest,--replay-fixture $(FIXTURE)) \
	  $(if $(filter-out true,$(VERIFY)),--no-verify,)

daily:            ## 每日采集、生成 HTML 控制台与本地库备份
	mkdir -p patient/data/logs
	set -o pipefail; docker compose run --rm collector 2>&1 | tee -a patient/data/logs/daily.log

restore-db:       ## 从 Release「snapshots」拉取最新数据库快照（覆盖已有库传 FORCE=1）
	bash scripts/snapshot.sh restore $(if $(FORCE),--force)

publish-db:       ## 将当日数据库快照上传至 Release「snapshots」
	bash scripts/snapshot.sh publish-db

secrets-check:    ## 只读对照：根目录 .env 里的密钥 vs GitHub Actions 与 Codespaces 密钥库（仅名称）
	bash scripts/sync-secrets.sh --check

secrets-sync:     ## 密钥轮换：以根目录 .env 为准，一键同步到 GitHub 两处密钥库（不打印值）
	bash scripts/sync-secrets.sh

help:             ## 显示全部可用目标及说明
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'
