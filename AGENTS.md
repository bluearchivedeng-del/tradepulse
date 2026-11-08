# AGENTS.md — tp-doctor 会话入口(自动读取)

trade-pulse 的断源自愈 agent(LangGraph,诊断-only v1)。**关系**:本项目只读
消费 ../trade-pulse(挂载 /srv/trade-pulse:ro),永不写主线仓库;反向亦然——
trade-pulse 的 AGENTS.md 对本项目无管辖,但红线(东财禁用/不绕反爬/vintage 勿动)
在本项目 guardrails.py 代码化强制。

## 新会话开工前必读(按序)

1. `README.md` —— 全项目主文档(架构/目录导览/安全模型/双模型模式)
2. `docs/DESIGN.md` —— 设计决策(改设计先改这里)
3. `docs/PROGRESS.md` —— 进度与待办(**每会话结束前更新**)

## 运行(一切经 Docker,主机零依赖)

```bash
cd tp-doctor
docker compose build                                   # 改依赖/代码入镜像时
docker compose run --rm doctor python3 -m src.cli replay   # 判例回放(9 例必须全绿)
docker compose run --rm doctor python3 -m src.cli batch --from-scan   # supervisor 并行批
docker compose run --rm doctor python3 -m src.cli incidents            # 诊断历史
```

## 不可违反的约定

- **回放三模式必须全绿**:`replay`(auto)与 `replay -p mock` 是合并门槛;
  GLM 决策日志(src/evals/journals/)变更后同样要全绿;
- **journal 决策必须"看着 payload 写"**:`replay -p journal` 落 pending →
  读 pending 里的真实上下文(速查行/docstring/证据链)再写决策,禁止照抄
  mock 规则的文案——journal 的价值就是真模型判断;
- **方案文本用正面表述**:veto 是关键词匹配,"不要 XX"式否定句会命中自己
  的红线词(DESIGN §3b);
- **工具白名单 additions 需谨慎**:新工具=新权限,先过 DESIGN.md §6 的分层
  (能力层最小化),写类工具必须走"受审写"设计(v1.5);
- **code agent 仅容器内**:TPD_SANDBOX≠1 必须拒绝(沙箱门);patch 只落
  scratch/patches/,应用主线永远是人;编辑规格只许查找-替换对;
- **新增判例 fixture 优先从真实运维素材取**(trade-pulse 附录 C / 采集器
  docstring / daily.log 实况),不编造;code journal 的编辑规格必须对着
  pending payload 里的真实源码写;
- **.env 是密钥位**:DEEPSEEK_API_KEY 由用户填写,代码与文档中不得出现真实 key;
- scratch/ 是运行时产物(快照库/报告/检查点/pending),gitignore,可随时清空。

## 会话收尾规则

1. `docker compose run --rm doctor python3 -m src.cli replay` 全绿;
2. 更新 `docs/PROGRESS.md`;
3. 提醒用户 commit(代理不主动提交)。
