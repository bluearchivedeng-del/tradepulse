SHELL := /bin/bash
BRIDGE_COMPOSE_ARGS := $(shell \
	files=""; \
	docker network inspect tradepulse-langfuse_default >/dev/null 2>&1 && files="$$files -f compose.langfuse-bridge.yaml"; \
	docker network inspect tradepulse-qdrant_default >/dev/null 2>&1 && files="$$files -f compose.qdrant-bridge.yaml"; \
	[ -n "$$files" ] && echo "-f compose.yaml$$files" || true \
)
.PHONY: build sandbox-build check test daily orchestrate orchestrate-dry only verify restore-db mcp research eval langfuse-init langfuse-up langfuse-down langfuse-status qdrant-up qdrant-down qdrant-status rag-status rag-sync rag-search rag-eval rag-bench rag-ablation

build:       ## 构建全部容器镜像（orchestrator / skill-runner / verifier + code-sandbox）
	docker compose build
	docker compose --profile sandbox build code-sandbox

sandbox-build: ## 仅构建独立断网科学计算沙箱镜像（code-sandbox：numpy/pandas/scipy/scikit-learn/statsmodels）
	docker compose --profile sandbox build code-sandbox

check:       ## 环境自检（挂载/数据库/权限/代理/模型/计算沙箱/Langfuse/Qdrant）
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli check

test:        ## 全量验证（单元测试与安全回归）
	docker compose run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m pytest tests -q

daily:       ## 每日 LangGraph 双容器编排采集与公告语义提取（可选 ONLY=mod1,mod2 定向只跑指定采集器）
	mkdir -p runtime/data/logs scratch/logs runtime/data
	printf '===== %s 本地日常采集开始 =====\n' "$$(date '+%F %T')" | tee -a runtime/data/logs/daily.log
	set -o pipefail; \
	export TPA_RUNNER_TOKEN="$$(python3 -c 'import secrets; print(secrets.token_hex(32))')"; \
	trap 'docker compose stop skill-runner >/dev/null 2>&1 || true; docker compose rm -f skill-runner >/dev/null 2>&1 || true' EXIT; \
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm orchestrator $(if $(ONLY),python3 -m src.cli orchestrate --only "$(ONLY)") 2>&1 | tee -a runtime/data/logs/daily.log scratch/logs/orchestrate.log
	printf '===== %s 完成 =====\n' "$$(date '+%F %T')" | tee -a runtime/data/logs/daily.log

orchestrate: daily ## daily 别名：运行双容器 LangGraph 编排采集与提取

only:        ## 定向模式：ONLY=eia[,mod2] 仅跑指定采集器及其关联提取（跳过规划器/护栏），随后 verify
	@test -n "$(ONLY)" || { echo "用法: make only ONLY=<采集器1[,采集器2]>"; exit 2; }
	$(MAKE) daily ONLY="$(ONLY)"
	$(MAKE) verify

orchestrate-dry: ## 预演 LangGraph 技能菜单决策（不启动 skill-runner、不触网、不写库）
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli orchestrate --dry-run $(if $(DATE),--date $(DATE))

verify:      ## 跨模块确定性守门、控制台生成与本地库备份（无网络、无密钥）
	mkdir -p runtime/data/logs scratch/reports
	set -o pipefail; docker compose run --rm verifier 2>&1 | tee -a runtime/data/logs/verify.log

restore-db:  ## 从 Release 拉取最新（或指定 DATE=YYYYMMDD）数据库快照（覆盖已有库传 FORCE=1）
	bash scripts/snapshot.sh restore $(if $(FORCE),--force) $(if $(DATE),--date $(DATE))

mcp:         ## 启动只读 MCP stdio 服务端（动态 Skill + 6 个固定原子工具；不启动 skill-runner）
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -T -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli mcp

research:    ## 只读交互式贸易研究（自动拉起断网 code-sandbox 科学计算容器；可选 Q="问题" SAVE=1 ROUNDS=2 SEARCH="关键词" LIST=1）
ifeq ($(strip $(LIST)$(SEARCH)),)
	set -o pipefail; \
	export TPA_SANDBOX_TOKEN="$$(python3 -c 'import secrets; print(secrets.token_hex(32))')"; \
	trap 'docker compose --profile sandbox stop code-sandbox >/dev/null 2>&1 || true; docker compose --profile sandbox rm -f code-sandbox >/dev/null 2>&1 || true' EXIT; \
	docker compose --profile sandbox up -d --wait code-sandbox && \
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps \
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
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps \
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

qdrant-up:     ## 按需拉起本地 Qdrant 向量数据库（仅监听 127.0.0.1:6333/6334）
	docker compose -f compose.qdrant.yaml up -d --wait

qdrant-down:   ## 停止本地 Qdrant 容器以释放内存（索引数据持久化在命名卷 qdrant_storage）
	docker compose -f compose.qdrant.yaml down

qdrant-status: ## 查看本地 Qdrant 容器健康状态
	docker compose -f compose.qdrant.yaml ps

rag-status:    ## 查看 Qdrant Hybrid RAG 集合统计、量化档位与同步状态
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli rag status

rag-sync:      ## 增量同步只读主库语料至 Qdrant（可选 SOURCES=news,archive,tw_remarks LIMIT=200 QUANT=sq8 SPARSE_ONLY=1 REBUILD=1 BATCH=64 CONCURRENCY=4）
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli rag sync \
		$(if $(SOURCES),--sources "$(SOURCES)") \
		$(if $(LIMIT),--limit "$(LIMIT)") \
		$(if $(QUANT),--quant "$(QUANT)") \
		$(if $(SPARSE_ONLY),--sparse-only) \
		$(if $(REBUILD),--full-rebuild) \
		$(if $(BATCH),--batch-size "$(BATCH)") \
		$(if $(CONCURRENCY),--concurrency "$(CONCURRENCY)")

rag-search:    ## 执行 Hybrid RAG 检索诊断（必传 Q="查询词"；可选 SOURCE=all SINCE= MODE=hybrid NO_RERANK=1 LIMIT=8 JSON=1）
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli rag search "$(Q)" \
		$(if $(SOURCE),--source "$(SOURCE)") \
		$(if $(SINCE),--since "$(SINCE)") \
		$(if $(MODE),--mode "$(MODE)") \
		$(if $(NO_RERANK),--no-rerank) \
		$(if $(LIMIT),--limit "$(LIMIT)") \
		$(if $(JSON),--json)

rag-eval:      ## 运行 5 基线（SQL LIKE / Sparse / Dense / Hybrid / Hybrid+Rerank）离线召回评测（可选 DATASET= MODES= LIMIT= NO_LANGFUSE=1）
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 -m src.cli rag eval \
		$(if $(DATASET),--dataset "$(DATASET)") \
		$(if $(MODES),--modes "$(MODES)") \
		$(if $(LIMIT),--limit "$(LIMIT)") \
		$(if $(NO_LANGFUSE),--no-langfuse)

rag-bench:     ## 运行 Qdrant 量化压测台（exact / fp32 / sq8 / bq；可选 N=50000 DIM=1024 QUERIES=50 KEEP=1）
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 scripts/bench_qdrant.py \
		$(if $(N),--n "$(N)") \
		$(if $(DIM),--dim "$(DIM)") \
		$(if $(QUERIES),--queries "$(QUERIES)") \
		$(if $(KEEP),--keep)

rag-ablation:  ## 运行 RAG 单变量受控消融实验（HTTP/gRPC + DBSF/TimeDecay/ServerGroup/AdaptiveRerank/MultiQuery/HyDE；可选 LIMIT= NO_HYDE=1）
	docker compose $(BRIDGE_COMPOSE_ARGS) run --rm --no-deps -e TPA_SKILL_RUNNER_URL= orchestrator python3 scripts/ablation_rag.py \
		$(if $(LIMIT),--limit "$(LIMIT)") \
		$(if $(NO_HYDE),--no-hyde)
