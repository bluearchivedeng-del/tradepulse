SHELL := /bin/bash
.PHONY: build check test daily orchestrate orchestrate-dry only verify restore-db mcp research

build:       ## 构建容器镜像
	docker compose build

check:       ## 环境自检（挂载/数据库/权限/代理/模型）
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli check

test:        ## 全量验证（单元测试与安全回归）
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m pytest tests -q

daily:       ## 每日 LangGraph 双容器编排采集与公告语义提取（可选 ONLY=mod1,mod2 定向只跑指定采集器）
	mkdir -p runtime/data/logs scratch/logs runtime/data
	printf '===== %s 本地日常采集开始 =====\n' "$$(date '+%F %T')" | tee -a runtime/data/logs/daily.log
	set -o pipefail; \
	export TPA_RUNNER_TOKEN="$$(python3 -c 'import secrets; print(secrets.token_hex(32))')"; \
	trap 'docker compose stop skill-runner >/dev/null 2>&1 || true; docker compose rm -f skill-runner >/dev/null 2>&1 || true' EXIT; \
	docker compose run --rm orchestrator $(if $(ONLY),python3 -m src.cli orchestrate --only "$(ONLY)") 2>&1 | tee -a runtime/data/logs/daily.log scratch/logs/orchestrate.log
	printf '===== %s 完成 =====\n' "$$(date '+%F %T')" | tee -a runtime/data/logs/daily.log

orchestrate: daily ## daily 别名：运行双容器 LangGraph 编排采集与提取

only:        ## 定向模式：ONLY=eia[,mod2] 仅跑指定采集器及其关联提取（跳过规划器/护栏），随后 verify
	@test -n "$(ONLY)" || { echo "用法: make only ONLY=<采集器1[,采集器2]>"; exit 2; }
	$(MAKE) daily ONLY="$(ONLY)"
	$(MAKE) verify

orchestrate-dry: ## 预演 LangGraph 技能菜单决策（不启动 skill-runner、不触网、不写库）
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli orchestrate --dry-run $(if $(DATE),--date $(DATE))

verify:      ## 跨模块确定性守门、控制台生成与本地库备份（无网络、无密钥）
	mkdir -p runtime/data/logs scratch/reports
	set -o pipefail; docker compose run --rm verifier 2>&1 | tee -a runtime/data/logs/verify.log

restore-db:  ## 从 Release 拉取最新（或指定 DATE=YYYYMMDD）数据库快照（覆盖已有库传 FORCE=1）
	bash scripts/snapshot.sh restore $(if $(FORCE),--force) $(if $(DATE),--date $(DATE))

mcp:         ## 启动只读 MCP stdio 服务端（动态 Skill + 6 个固定原子工具；不启动 skill-runner）
	docker compose run --rm --no-deps -T -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli mcp

research:    ## 只读交互式贸易研究（可选 Q="问题" SAVE=1 SEARCH="关键词" LIST=1）
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli research \
		$(if $(LIST),--list-skills) \
		$(if $(SEARCH),--search-skills "$(SEARCH)") \
		$(if $(Q),--ask "$(Q)") \
		$(if $(SAVE),--save)
