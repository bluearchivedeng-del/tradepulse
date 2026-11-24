.PHONY: build check test unit eval eval-mock batch watchdog compare trace-up trace-down agent-day agent-apply daily restore-db publish-db

build:            ## 构建镜像(改依赖/代码入镜像时)
	docker compose build

check:            ## 环境自检(新人上手第一命令:挂载/数据库/代理/模型)
	docker compose run --rm agent python3 -m src.cli check

test: unit eval   ## 全量测试 = 单测 + 判例回放(auto 模式)

unit:             ## 单测层(纯逻辑,不依赖 trade-pulse 挂载)
	docker compose run --rm agent python3 -m pytest tests -q

eval:             ## 判例回放(auto:有 GLM 金标准走 journal)
	docker compose run --rm agent python3 -m src.cli replay

eval-mock:        ## 判例回放(mock 基线)
	docker compose run --rm agent python3 -m src.cli replay -p mock

batch:            ## live 并行批(daily.log 断源)
	docker compose run --rm agent python3 -m src.cli batch --from-scan

watchdog:         ## 新鲜度哨兵单独巡检(表节奏+采集链标记)
	docker compose run --rm agent python3 -m src.cli watchdog

compare:          ## 金标准对照 GLM vs DeepSeek(需 .env 已填 key)
	docker compose run --rm agent python3 -m src.cli compare

trace-up:         ## 启动 Langfuse 栈(profile=tracing,首次迁移约 2 分钟)
	docker compose --profile tracing up -d

trace-down:       ## 停 Langfuse 栈(数据在 named volume 不丢)
	docker compose --profile tracing down

agent-day:       ## 日常档手动触发(=cron 行为);控制台输出留档 scratch/logs/agent-day.log
	mkdir -p scratch/logs
	docker compose run --rm agent python3 -m src.cli agent-day 2>&1 | tee -a scratch/logs/agent-day.log

FIXTURE ?= portwatch-deep-paging   # agent-apply 场景模式默认值(LATEST=1 时不用)
VERIFY ?= true                     # agent-apply 默认开沙箱 live 验证

agent-apply:     ## 修复档(code agent:LATEST=1 挑诊断史真事件 / 默认 fixture 场景重演)
	docker compose run --rm agent python3 -m src.cli apply \
	  $(if $(LATEST),--latest,--replay-fixture $(FIXTURE)) \
	  $(if $(filter-out true,$(VERIFY)),--no-verify,)

daily:           ## 采集档手动触发(=10:30 cron 行为:九腿采集+代理补跑+控制台+备份)
	mkdir -p patient/data/logs
	docker compose run --rm collector 2>&1 | tee -a patient/data/logs/daily.log

restore-db:       ## 从 Release「snapshots」拉最新数据库快照到本地(新机/Codespace 起步;需 gh;覆盖已有库 FORCE=1)
	bash scripts/snapshot.sh restore $(if $(FORCE),--force)

publish-db:       ## 本机当日数据库快照上传到 Release「snapshots」(首次播种/以本机血缘对齐 CI;需 gh)
	bash scripts/snapshot.sh publish-db
