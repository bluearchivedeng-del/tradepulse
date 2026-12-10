SHELL := /bin/bash
.PHONY: build check test daily orchestrate orchestrate-dry agent-day verify restore-db

build:       ## 构建容器镜像
	docker compose build

check:       ## 环境自检（挂载/数据库/权限/代理/模型）
	docker compose run --rm agent python3 -m src.cli check

test:        ## 全量验证（单元测试 + 离线判例回放）
	docker compose run --rm agent bash -c 'python3 -m pytest tests -q && python3 -m src.cli replay'

daily:       ## 每日 LangGraph 双容器编排采集与公告语义提取（orchestrator 只读主控 + skill-runner 隔离沙箱）
	mkdir -p patient/data/logs scratch/logs patient/data
	printf '===== %s 本地日常采集开始 =====\n' "$$(date '+%F %T')" | tee -a patient/data/logs/daily.log
	set -o pipefail; \
	export TPA_RUNNER_TOKEN="$$(python3 -c 'import secrets; print(secrets.token_hex(32))')"; \
	trap 'docker compose stop skill-runner >/dev/null 2>&1 || true; docker compose rm -f skill-runner >/dev/null 2>&1 || true' EXIT; \
	docker compose run --rm orchestrator 2>&1 | tee -a patient/data/logs/daily.log scratch/logs/orchestrate.log
	printf '===== %s 完成 =====\n' "$$(date '+%F %T')" | tee -a patient/data/logs/daily.log

orchestrate: daily ## daily 别名：运行双容器 LangGraph 编排采集与提取

orchestrate-dry: ## 预演 LangGraph 技能菜单决策（不启动 skill-runner、不触网、不写库）
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli orchestrate --dry-run $(if $(DATE),--date $(DATE))

agent-day:   ## 每日故障扫描、新鲜度哨兵、LangGraph 并行诊断与日报汇总
	mkdir -p scratch/logs
	set -o pipefail; docker compose run --rm agent python3 -m src.cli agent-day 2>&1 | tee -a scratch/logs/agent-day.log

verify:      ## 跨模块确定性守门、控制台生成与本地库备份（无网络、无密钥）
	mkdir -p patient/data/logs
	set -o pipefail; docker compose run --rm verifier 2>&1 | tee -a patient/data/logs/verify.log

restore-db:  ## 从 Release 拉取最新（或指定 DATE=YYYYMMDD）数据库快照（覆盖已有库传 FORCE=1）
	bash scripts/snapshot.sh restore $(if $(FORCE),--force) $(if $(DATE),--date $(DATE))
