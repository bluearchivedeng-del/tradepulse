# 每日任务上线:剩余步骤

> 写于 2026-11-23 晚。同日晚修订:用户裁决**先手动测试几天,secret 与定时
> 过几天再配**。这是一份一次性的清单,全部做完后可删除。操作细节的完整
> 说明在 [GITHUB-RUNBOOK.md](GITHUB-RUNBOOK.md),本文只列"做什么、什么
> 顺序、做完怎么确认"。

## 一、现在停在哪一步

| 事项 | 状态 |
|---|---|
| 本机完整数据库上传到 GitHub(播种) | 已完成:`db-20261123.gz` 在 Release「snapshots」里 |
| 代码与每日任务推送到 GitHub | 已完成,在 main 上 |
| 定时触发 | **暂缓**:任务里的定时段已注释掉,只能手动触发,不会自己跑 |
| 配置 secret | 未做,按安排过几天再配 |
| 每日在 GitHub 上实跑 | **从未跑过** |

**明天不会自动运行任何东西。** 要跑只能手动点,或者让助手触发。

## 二、明天(测试日):只做一件事

### 手动触发一轮,然后交给助手核对

1. 打开 <https://github.com/bluearchivedeng-del/trade-pulge-agent/actions>,
   左侧点 `daily` → 右上 Run workflow。也可以直接让助手触发。
2. 等 20–40 分钟(首轮没有构建缓存,比之后慢)。
3. 对助手说一句"跑完了"。本机 `gh` 已登录,助手可以自己拉取运行日志逐项
   核对,不需要截图或复制。需要你转述的只有一种情况:页面上根本找不到
   运行记录。

明天**不需要配 secret**。不配也能跑完,只是出口销售那条腿用限速很紧的
公共 key,诊断按固定规则出报告。

想多测几轮就再点几次:同一天多次运行会覆盖当天的快照,不会累积。每次
运行消耗约 20–40 分钟的额度。

### 这一轮要核对什么

清单在运行手册 §1.4。其中这四项至今没有任何实跑证据:

1. 各采集腿从 GitHub 美国机房能否连通(新浪的航运指数、Google News 最可能出问题);
2. runner 上改属主之后,容器是否真的能写;
3. 诊断档实际跑多久(关系到每月 2,000 分钟的额度够不够);
4. 控制台下载后打开,图是否齐全。

## 三、过几天(测试满意之后):两件事

### 第 1 件:配置 secret

打开 <https://github.com/bluearchivedeng-del/trade-pulge-agent/settings/secrets/actions>,
点 New repository secret:

| 名称 | 是否必需 | 值从哪来 |
|---|---|---|
| `FAS_API_KEY` | 建议 | 本机 `patient/.env` 里 `FAS_API_KEY=` 后面那一串 |
| `DEEPSEEK_API_KEY` | 可选 | DeepSeek 的 key;不配则诊断按固定规则出报告 |

### 第 2 件:恢复定时触发

1. **先让 GitHub 从本机最新的数据起步**:本机跑一次 `make daily`,再
   `make publish-db`,须在同一天。测试期间本机照常采集,这几天的新数据只
   在本机;这一步把它交给 GitHub。
2. 编辑 `.github/workflows/daily.yml`,取消 `on:` 段里 `schedule:` 那两行
   的注释,提交并推送到 main。从下一个北京时间 10:33 起每天自动运行。

这两步都可以直接让助手做。配 secret 与恢复定时互相独立,不必同一天做。

恢复之后:

- **本机的 `make daily` 就不要再跑了**,否则会形成两份互不相干的数据库;
  想看最新数据,按运行手册 §7 从 GitHub 取回。
- 每天按运行手册 §2 花一分钟巡检;
- 定时恢复之前 GitHub 那边缺的日子,由恢复后的第一轮补齐(各条腿按库内
  最新日期增量)——这一点会在那一轮得到验证。

## 四、不要做的事

- **不要取消 `schedule` 的注释**,直到你决定恢复定时。
- 不要再播种、不要再推送代码,两件事都已完成。
- **手动测试期间,本机的 `make daily` 照常跑**,你的控制台这几天照常更新。
  只有定时恢复之后才需要停(见上一节)。

## 五、需要你拿主意的事(不急,看过测试再定)

1. **某条采集腿如果在 GitHub 上始终不通怎么办。** 三个选项:接受这一腿
   在 GitHub 上缺失、继续在本机补、或换掉这条腿的数据源。
2. **诊断要不要切到真模型。** 不配模型 key 就是按固定规则出报告,零成本;
   配上 `DEEPSEEK_API_KEY` 即用真模型,每天有一定的 token 花费。
3. **要不要试用 Codespace。** 不是必须。要试的话,先在同一设置页的
   Codespaces 标签下把 secret 另配一份(Actions 和 Codespaces 是两套)。

## 六、给下一个会话的交接说明

这一节写给明天接手的助手。你没有本次对话的上下文,以下是需要知道的全部。

**背景**:仓库私有。用户要让 GitHub Actions 每天自动跑采集档和诊断档,
确认稳定后再决定是否开源。目前处于**手动测试期**:任务只能手动触发,
定时与 secret 等用户发话再配。设计取舍在 [DESIGN.md](DESIGN.md) §17
「定时权移交」,逐文件细节在 [DEVELOPMENT.md](DEVELOPMENT.md) §1.8,
进度档案在 [PROGRESS.md](PROGRESS.md) 最上面一节。

**结构**:`.github/workflows/daily.yml` 单个 job 顺序跑 `make daily` →
`make agent-day`,状态经 Release「snapshots」存取(`scripts/snapshot.sh`)。
`on:` 段里 `schedule` 两行注释着(计划时刻 cron `33 2 * * *` UTC = 北京
10:33),只有 `workflow_dispatch`。Codespace 环境在 `.devcontainer/`。

**已验证**:

- 脚本逻辑:桩测试覆盖各分支;并修掉了 4 个缺陷(EXIT trap 引用局部变量、
  清理模式少一位、暂存步吞错、purge 快照被误当最新)。
- 真实 GitHub:快照上传后取回,压缩包逐字节一致、14 张表行数一致。
- 推送触发的单测在 GitHub runner 上通过。

**未验证(等首轮)**:各采集腿从美国机房的可达性;runner 上 chown 后容器
可写;Docker-in-Docker 下的 compose 栈;诊断档时长;Release 资产是否计入
存储额度;Codespace 自带令牌能否读私有仓的 Release。

**必须知道的约束**:

- **未经用户明示,不要恢复定时触发**(不要取消 `schedule` 的注释)。
  AGENTS.md 里有同样的提醒。
- **不要自行触发运行**。每轮约 20–40 分钟额度,用户要求时再触发。
- 本机 `gh` 已登录(账号 bluearchivedeng-del),但本机直连 `github.com`
  不通,调用前要 `export HTTPS_PROXY=http://127.0.0.1:7897`(Clash 须开着)。
- `git push` 走 SSH,不受上一条影响。
- 提交规则照旧:不主动 commit/push;`patient/` 是被诊目标,不改其行为。
- 诊断档在 CI 上只产诊断报告,不改代码、不产 patch。

**命令**(在本机执行):

```bash
export HTTPS_PROXY=http://127.0.0.1:7897
gh workflow run daily.yml            # 触发一轮(用户要求时)
gh run list --workflow daily --limit 5
gh run watch <运行ID>                 # 等它跑完
gh run view <运行ID> --log-failed    # 只看失败步骤的日志
gh release view snapshots --json assets --jq '.assets[].name'
```
