SHELL := /bin/bash
.PHONY: build check test daily extract agent-day verify restore-db

build:       ## 构建容器镜像
	docker compose build

check:       ## 环境自检（挂载/数据库/权限/代理/模型）
	docker compose run --rm agent python3 -m src.cli check

test:        ## 全量验证（单元测试 + auto/mock 双模式判例回放）
	docker compose run --rm agent bash -c 'python3 -m pytest tests -q && python3 -m src.cli replay'

daily:       ## 每日增量采集、通用公告 LLM 提取、生成 HTML 控制台与本地库备份
	mkdir -p patient/data/logs
	set -o pipefail; docker compose run --rm -e TPA_SKIP_POST=1 collector 2>&1 | tee -a patient/data/logs/daily.log
	set -o pipefail; docker compose run --rm $(if $(TPA_SKIP_POST),-e TPA_SKIP_POST=$(TPA_SKIP_POST)) extractor 2>&1 | tee -a patient/data/logs/daily.log

extract:     ## 单独运行通用公告文本语义提取（含重生成控制台与备份）
	mkdir -p patient/data/logs
	set -o pipefail; docker compose run --rm extractor 2>&1 | tee -a patient/data/logs/extract.log

agent-day:   ## 每日故障扫描、新鲜度哨兵、LangGraph 并行诊断与日报汇总
	mkdir -p scratch/logs
	set -o pipefail; docker compose run --rm agent python3 -m src.cli agent-day 2>&1 | tee -a scratch/logs/agent-day.log

verify:      ## 跨模块确定性守门、控制台徽章刷新与本地库备份
	mkdir -p patient/data/logs
	set -o pipefail; docker compose run --rm verifier 2>&1 | tee -a patient/data/logs/verify.log

restore-db:  ## 从 Release 拉取最新（或指定 DATE=YYYYMMDD）数据库快照（覆盖已有库传 FORCE=1）
	bash scripts/snapshot.sh restore $(if $(FORCE),--force) $(if $(DATE),--date $(DATE))
