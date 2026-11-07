# tp-doctor 进度档案(每会话结束前更新)

## 2026-11-07 · v1 骨架会话(项目创建)

**已落地**
- Docker 沙箱(python:3.12-slim 本机镜像,零下载):trade-pulse/src 双只读挂载
- 模型层:MockLLM(规则剧本)+ DeepSeekLLM(httpx 直调,JSON 校验×3 重试),key 预留 .env
- 工具层 5 件:read_log / run_one(快照库复现)/ query_db(只读 SQL)/
  read_runbook(速查表行+判例 docstring)/ http_probe(GET-only)
- LangGraph 图六节点两条件边 + SQLite checkpointer;红线 veto 12 条
- 判例回放 3/3 全绿(fgis 云机房抖动 T / portwatch 深分页 400 A / 乌债 403 墙 E)
- scan 实测:从真实 daily.log 挖出 3 个历史断源(portwatch/tradenow 429、comexstat 429)

**待办(下次会话按序)**
- [ ] DeepSeek key 到位后:真模型判例回放,记录与 Mock 基线的差距
- [ ] 新判例 fixture:附录 C 的 FAS Akamai 403(完整浏览器头三件套=合法 B 类)、
      ports_daily 增量盲区(内洞不自愈形态)、BDRY 429(代理腿);scan 实测发现的
      comexstat 429(停采模块误报——ingest 拒绝路径的真实案例,值得固化为 fixture)
- [ ] live 复现实测(容器直连 USDA/FGIS;newswatch/market 走 host.docker.internal:7897)
- [ ] v1.5:interrupt 人审门 + A 级批准后自动 apply + 复跑验证
- [ ] v2:判例回放作为剧本修订的回归门(可审计 RSI)

**判例(本项目自己的)**
- langgraph 节点名不得与 state 键同名(reproduce/report 撞过,已冠 step_)
- compose env_file 必须存在:仓库根放了占位 .env(gitignore)
