SHELL := /bin/bash
LF_COMPOSE_ARGS := $(shell docker network inspect tradepulse-langfuse_default >/dev/null 2>&1 && echo "-f compose.yaml -f compose.langfuse-bridge.yaml")
.PHONY: build sandbox-build check test daily orchestrate orchestrate-dry verify restore-db mcp research eval langfuse-init langfuse-up langfuse-down langfuse-status

build:       ## 构建全部容器镜像（orchestrator / skill-runner / verifier + code-sandbox）
	docker compose build
	docker compose --profile sandbox build code-sandbox

sandbox-build: ## 仅构建独立断网科学计算沙箱镜像（code-sandbox：numpy/pandas/scipy/scikit-learn/statsmodels）
	docker compose --profile sandbox build code-sandbox

check:       ## 环境自检（挂载/数据库/权限/代理/模型/计算沙箱/Langfuse）
	docker compose $(LF_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli check

test:        ## 全量验证（单元测试与安全回归）
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m pytest tests -q

daily:       ## 每日 LangGraph 双容器编排采集与公告语义提取（orchestrator 只读主控 + skill-runner 隔离沙箱）
	mkdir -p runtime/data/logs scratch/logs runtime/data
	printf '===== %s 本地日常采集开始 =====\n' "$$(date '+%F %T')" | tee -a runtime/data/logs/daily.log
	set -o pipefail; \
	export TPA_RUNNER_TOKEN="$$(python3 -c 'import secrets; print(secrets.token_hex(32))')"; \
	trap 'docker compose stop skill-runner >/dev/null 2>&1 || true; docker compose rm -f skill-runner >/dev/null 2>&1 || true' EXIT; \
	docker compose $(LF_COMPOSE_ARGS) run --rm orchestrator 2>&1 | tee -a runtime/data/logs/daily.log scratch/logs/orchestrate.log
	printf '===== %s 完成 =====\n' "$$(date '+%F %T')" | tee -a runtime/data/logs/daily.log

orchestrate: daily ## daily 别名：运行双容器 LangGraph 编排采集与提取

orchestrate-dry: ## 预演 LangGraph 技能菜单决策（不启动 skill-runner、不触网、不写库）
	docker compose $(LF_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli orchestrate --dry-run $(if $(DATE),--date $(DATE))

verify:      ## 跨模块确定性守门、控制台生成与本地库备份（无网络、无密钥）
	mkdir -p runtime/data/logs scratch/reports
	set -o pipefail; docker compose run --rm verifier 2>&1 | tee -a runtime/data/logs/verify.log

restore-db:  ## 从 Release 拉取最新（或指定 DATE=YYYYMMDD）数据库快照（覆盖已有库传 FORCE=1）
	bash scripts/snapshot.sh restore $(if $(FORCE),--force) $(if $(DATE),--date $(DATE))

mcp:         ## 启动只读 MCP stdio 服务端（动态 Skill + 6 个固定原子工具；不启动 skill-runner）
	docker compose run --rm --no-deps -T -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli mcp

research:    ## 只读交互式贸易研究（自动拉起断网 code-sandbox 科学计算容器；可选 Q="问题" SAVE=1 ROUNDS=2 SEARCH="关键词" LIST=1）
ifeq ($(strip $(LIST)$(SEARCH)),)
	set -o pipefail; \
	export TPA_SANDBOX_TOKEN="$$(python3 -c 'import secrets; print(secrets.token_hex(32))')"; \
	trap 'docker compose --profile sandbox stop code-sandbox >/dev/null 2>&1 || true; docker compose --profile sandbox rm -f code-sandbox >/dev/null 2>&1 || true' EXIT; \
	docker compose --profile sandbox up -d --wait code-sandbox && \
	docker compose $(LF_COMPOSE_ARGS) run --rm --no-deps \
		-e TPA_SKILL_RUNNER_URL= \
		-e TPA_CODE_SANDBOX_URL=http://code-sandbox:8766 \
		-e TPA_SANDBOX_TOKEN="$$TPA_SANDBOX_TOKEN" \
		orchestrator python3 -m src.cli research \
		$(if $(ROUNDS),--max-rounds "$(ROUNDS)") \
		$(if $(Q),--ask "$(Q)") \
		$(if $(SAVE),--save)
else
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli research \
		$(if $(LIST),--list-skills) \
		$(if $(SEARCH),--search-skills "$(SEARCH)")
endif

eval:        ## Research Agent V2 客观离线评测与 A/B 对比（运行问答时自动拉起 code-sandbox；支持 SUITE/IDS/CANDIDATES/TRIALS/ATOMIC=1/PAIRWISE=1/NO_JUDGE=1/JUDGE_MODEL/JUDGE_BASE_URL/JUDGE_API_KEY_ENV/JUDGE_ONLY/COMPARE/EXPORT_BLIND/CALIBRATE）
ifeq ($(strip $(LIST)$(JUDGE_ONLY)$(COMPARE)$(EXPORT_BLIND)$(CALIBRATE)),)
	set -o pipefail; \
	export TPA_SANDBOX_TOKEN="$$(python3 -c 'import secrets; print(secrets.token_hex(32))')"; \
	trap 'docker compose --profile sandbox stop code-sandbox >/dev/null 2>&1 || true; docker compose --profile sandbox rm -f code-sandbox >/dev/null 2>&1 || true' EXIT; \
	docker compose --profile sandbox up -d --wait code-sandbox && \
	docker compose $(LF_COMPOSE_ARGS) run --rm --no-deps \
		-e TPA_SKILL_RUNNER_URL= \
		-e TPA_CODE_SANDBOX_URL=http://code-sandbox:8766 \
		-e TPA_SANDBOX_TOKEN="$$TPA_SANDBOX_TOKEN" \
		orchestrator python3 -m src.cli eval \
		$(if $(DB),--db "$(DB)") \
		$(if $(SUITE),--suite "$(SUITE)") \
		$(if $(IDS),--ids "$(IDS)") \
		$(if $(SKILL),--skill "$(SKILL)") \
		$(if $(CANDIDATES),--candidates "$(CANDIDATES)") \
		$(if $(TRIALS),--trials "$(TRIALS)") \
		$(if $(NO_JUDGE),--no-judge) \
		$(if $(ATOMIC),--atomic-judge) \
		$(if $(PAIRWISE),--pairwise) \
		$(if $(JUDGE_MODEL),--judge-model "$(JUDGE_MODEL)") \
		$(if $(JUDGE_BASE_URL),--judge-base-url "$(JUDGE_BASE_URL)") \
		$(if $(JUDGE_API_KEY_ENV),--judge-api-key-env "$(JUDGE_API_KEY_ENV)") \
		$(if $(JUDGE_EFFORT),--judge-effort "$(JUDGE_EFFORT)") \
		$(if $(NO_LANGFUSE),--no-langfuse) \
		$(if $(LANGFUSE_DATASET),--langfuse-dataset "$(LANGFUSE_DATASET)")
else
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli eval \
		$(if $(LIST),--list-questions) \
		$(if $(DB),--db "$(DB)") \
		$(if $(SUITE),--suite "$(SUITE)") \
		$(if $(IDS),--ids "$(IDS)") \
		$(if $(SKILL),--skill "$(SKILL)") \
		$(if $(CANDIDATES),--candidates "$(CANDIDATES)") \
		$(if $(TRIALS),--trials "$(TRIALS)") \
		$(if $(NO_JUDGE),--no-judge) \
		$(if $(ATOMIC),--atomic-judge) \
		$(if $(PAIRWISE),--pairwise) \
		$(if $(JUDGE_MODEL),--judge-model "$(JUDGE_MODEL)") \
		$(if $(JUDGE_BASE_URL),--judge-base-url "$(JUDGE_BASE_URL)") \
		$(if $(JUDGE_API_KEY_ENV),--judge-api-key-env "$(JUDGE_API_KEY_ENV)") \
		$(if $(JUDGE_EFFORT),--judge-effort "$(JUDGE_EFFORT)") \
		$(if $(JUDGE_ONLY),--judge-only "$(JUDGE_ONLY)") \
		$(if $(COMPARE),--compare $(COMPARE)) \
		$(if $(EXPORT_BLIND),--export-blind "$(EXPORT_BLIND)") \
		$(if $(CALIBRATE),--calibrate $(CALIBRATE))
endif

langfuse-init: ## 首次生成本地 Langfuse v4 强随机密钥文件 .env.langfuse（不覆盖已有文件、不回显明文）
	python3 scripts/init_langfuse_env.py

langfuse-up:   ## 在本地高配机按需拉起独立 Langfuse v4 可观测看板（仅监听 127.0.0.1:3000）
	docker compose -f compose.langfuse.yaml --env-file .env.langfuse up -d

langfuse-down: ## 停止本地 Langfuse v4 容器以释放内存（数据持久化在 Docker 命名卷）
	docker compose -f compose.langfuse.yaml --env-file .env.langfuse down

langfuse-status: ## 查看本地 Langfuse v4 各容器健康状态
	docker compose -f compose.langfuse.yaml --env-file .env.langfuse ps
