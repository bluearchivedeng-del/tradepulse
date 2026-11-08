# tp-doctor 进度档案(每会话结束前更新)

## 2026-11-08 · journal 模式会话("零 API 成本真模型")

**已落地**
- JournalLLM 决策日志回放:录制-回放环(`replay -p journal` 落 pending →
  GLM-5.3 填 `src/evals/journals/*.json` → 走真实校验链入图);
- GLM-5.3 真实决策 ×6(三案例 classify+propose,基于真实 payload:
  速查行+判例 docstring),journal/auto/mock 三模式回放全绿;
- 修复:invoke 复用已完成 thread_id 返回旧终态(评测改唯一 id,
  DESIGN §8 判例);compose `user: 1000:1000` 治 root 属主产物;
- validate_decision 抽公共件(三 provider 共用),枚举单一事实源
  (llm/graph_state_enums.py)。

**关键认知(面试素材)**
- veto 关键词不识别否定式——方案文本必须正面表述(§3b);
- journal 决策要"看着 payload 写",这是它与 mock 规则的本质区别。

**待办(下次会话按序)**
- [ ] 新判例 fixture:FAS Akamai 403(完整浏览器头三件套=合法 B 类)、
      ports_daily 增量盲区、comexstat 停采误报(scan 实测发现的 ingest
      拒绝路径)、BDRY 429(代理腿)——每个都走一遍 journal 录制环
- [ ] DeepSeek key 到位后:真模型 vs GLM 金标准对照评测
- [ ] live 复现实测(容器直连 USDA/FGIS;newswatch/market 走 host 网关代理)
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)

**判例(本项目自己的)**
- langgraph 节点名不得与 state 键同名(reproduce/report 撞过,已冠 step_)
- invoke 命中已完成 thread_id → 直接返回旧终态不重跑(极具迷惑性,已修)
- compose env_file 必须存在:仓库根放了占位 .env(gitignore)
- 容器 root 写挂载卷 → 主机 rm 不掉;compose 已固定 user: 1000:1000

## 2026-11-07 · v1 骨架会话(项目创建)

**已落地**
- Docker 沙箱(python:3.12-slim 本机镜像,零下载):trade-pulse/src 双只读挂载
- 模型层:MockLLM(规则剧本)+ DeepSeekLLM(httpx 直调,JSON 校验×3 重试),key 预留 .env
- 工具层 5 件:read_log / run_one(快照库复现)/ query_db(只读 SQL)/
  read_runbook(速查表行+判例 docstring)/ http_probe(GET-only)
- LangGraph 图六节点两条件边 + SQLite checkpointer;红线 veto 12 条
- 判例回放 3/3 全绿(fgis 云机房抖动 T / portwatch 深分页 400 A / 乌债 403 墙 E)
- scan 实测:从真实 daily.log 挖出 3 个历史断源(portwatch/tradenow 429、comexstat 429)

**待办(已并入 2026-11-08 会话清单)**
- [x] DeepSeek key 到位前:journal 模式替代(2026-11-08 用户裁决落地)

**判例(已并入上方判例清单)**
