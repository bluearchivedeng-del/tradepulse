SHELL := /bin/bash
.PHONY: build check test daily agent-day verify restore-db

build:       ## 构建容器镜像
	docker compose build

check:       ## 环境自检（挂载/数据库/权限/代理/模型）
	docker compose run --rm agent python3 -m src.cli check

test:        ## 全量验证（单元测试 + auto/mock 双模式判例回放）
	docker compose run --rm agent bash -c 'python3 -m pytest tests -q && python3 -m src.cli replay'

daily:       ## 每日增量采集、生成 HTML 控制台与本地库备份
	mkdir -p patient/data/logs
	set -o pipefail; docker compose run --rm collector 2>&1 | tee -a patient/data/logs/daily.log

agent-day:   ## 每日故障扫描、新鲜度哨兵、LangGraph 并行诊断与日报汇总
	mkdir -p scratch/logs
	set -o pipefail; docker compose run --rm agent python3 -m src.cli agent-day 2>&1 | tee -a scratch/logs/agent-day.log

verify:      ## 数据复核（确定性守门 + LLM 界内修正）并重生成控制台
	mkdir -p patient/data/logs
	set -o pipefail; docker compose run --rm verifier 2>&1 | tee -a patient/data/logs/verify.log

restore-db:  ## 从 Release「snapshots」拉取最新数据库快照（覆盖已有库传 FORCE=1）
	bash scripts/snapshot.sh restore $(if $(FORCE),--force)
