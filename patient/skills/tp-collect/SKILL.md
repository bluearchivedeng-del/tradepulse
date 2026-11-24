---
name: tp-collect
description: trade-pulse 数据采集与断源修复。当 CI/collect 报"采集失败"、main.py status 显示某表新鲜度停滞、数据源 URL 或页面格式变更、WASDE 发布后月度采集、或需要为某个 tp/ 采集器修码时使用。流程:status/日志定位断源 → 单跑采集器复现 → 修复阶梯(端点→config→解析→端点重发现→镜像或盲区)→ 单跑验证+控制台 diff 验收。判例在各采集器 docstring(速查表见本目录 collectors.md);红线:东财全线禁用、不绕反爬、psd_vintage 勿断、config 禁 checkout 类命令。
---

# tp-collect:数据采集与断源修复

8 个采集器,代码在各源技能内(`skills/src-*/collector.py`,2026-11-07 用户裁决「代码随技能存放」;经 `tp/` 装载器以 `tp.<名>` 访问)→ SQLite(data/trade_pulse.db)→ 控制台。
market(Yahoo FRO 运价腿,§一 消费)与 newswatch 本机必须代理;
采集器是独立故障单元:单源故障由 `main.py _safe` 隔离,不拖垮整次 collect——
所以修复永远是"定位一个源技能、修一个技能、验一个技能",不做全量重写。
**自升级闭环**:断源 → 定位 src-* 技能 → 单跑复现 → 读该技能 collector.py 顶部 docstring(端点/解析/判例)→ **就地改 collector.py** → 复跑验证——修码即修技能。
停采源复活 = git 恢复 src-* 技能文件夹 + `tp/__init__.py` _SOURCES 行 + main.py 接线 + config 键 + db SCHEMA。

## 三条原则(先读)

1. **判例在 docstring。** 修哪个采集器,先读它头顶的模块注释——端点结构、解析坑、
   回退链、历史判例都在那里(例:esr 的 429 退避与断点判例、portwatch 的翻页分块)。
   本技能不重复这些细节,`collectors.md` 只做模块→端点→落表的定位。
2. **修复阶梯从轻到重,命中即停;改完必须单跑验证**,禁止"改完就走"。
3. **红线不可越**(文末速查);越线方案(绕反爬/引回东财)直接否决,换镜像或声明盲区。

## 第 0 步:定位断源

- **采集日志**(data/logs/daily.log):`[ERROR] <name> 采集失败,跳过: <异常>` —— name 即模块名(main.py `_safe` 包装)。
- **手动**:`python3 main.py status` → 哪张表"最新"日期异常久远 → 查 `collectors.md` 的"落表"列反查模块。
- **用户报"页面上 XX 数据旧/没了"** → 先经 tp-console 技能的章节↔采集器映射表定位模块,再回到本技能。
- 月度例行:WASDE(每月 10-12 日)发布后跑一次 `collect`——psd_vintage 快照自动入库,历史不可回补。
- 自动化断链排查:当日 daily.log 无「本地日常采集开始」行 = crontab/@reboot 补跑都没跑(附录 C 判例)。

## 第 1 步:单跑复现(不要全量 collect)

```bash
python3 skills/tp-collect/scripts/run_one.py <module>          # 例: ukrbonds
python3 skills/tp-collect/scripts/run_one.py newswatch --proxy # 需代理的源
python3 skills/tp-collect/scripts/run_one.py exportsales --daily  # 日度大单入口
```

脚本 = 单跑该采集器(幂等,落生产库)+ 自动回显全部表新鲜度。
无脚本环境的等价手写:

```bash
python3 - <<'EOF'
import json, sys; sys.path.insert(0, ".")
from tp import db, <module>          # 例: ukrbonds
cfg = json.load(open("config.json"))
conn = db.connect()
<module>.run(conn, cfg)              # 观察异常栈与输出行数(ukrbonds 例外:入口=run_mi)
EOF
```

- **newswatch、market(FRO)与 ukrbonds(MI 日频)必须代理**:`https_proxy=http://127.0.0.1:7897`(脚本 `--proxy` 已内置);其余源直连。
- USDA FGIS 对云机房时通时断:失败先重跑一次再判死(判例)。

## 第 2 步:修复阶梯(按序尝试)

| 级 | 症状 | 动作 |
|---|---|---|
| A 端点级 | 404/301/空响应/超时——源侧 URL 迁移 | `curl -sL -A "Mozilla/5.0" -w "%{http_code}"` 验证新旧端点 → 改模块常量(`API_BASE` 等)→ 回第 1 步 |
| B 配置级 | 源侧 id/行号/列名变了 | 改 `config.json` 对应节(**只用编辑器改,禁 checkout/reset——config 含未提交改动**) |
| C 解析级 | 请求 200 但行数为 0 / 值错乱——页面或 PDF 格式变 | 先把原始响应 dump 到 /tmp 看真实结构,再改正则;数字散空格、表头星号、字段换位等判例见该模块 docstring |
| D 端点重发现 | curl 打不开/SPA 空壳/JS 渲染 | 先 curl 分类(多数"要浏览器"的站点 curl 直连可用);确属 SPA 时在宿主侧用浏览器渲染定位 XHR(调研动作,不进采集链)→ curl 复放;会话绑定或站点挑战墙即放弃该端点,转 E 级 |
| E 源死亡 | 官方下线/付费墙/持续反爬 | 找官方镜像(判例:印度 AGMARKNET 403 → FAO GIEWS 正是其镜像)或按 `docs/README.md` 附录 D 声明盲区——不硬扛、不绕墙 |

**改采集器时的既有不变式**(各源细节在其 docstring):幂等写入、重试退避、增量带重叠窗(增量与回填分道)、列位/期数/量纲守卫;异常保持上抛——单源隔离是 `main.py` `_safe` 的职责,采集器内吞异常=失败信号丢失。

## 第 3 步:验证闭环

1. 单跑该采集器成功(输出新行数 ≥1);
2. `python3 main.py status` → 该表"最新"恢复到预期日期(run_one 已自动回显);
3. 若影响控制台显示 → 跑 `skills/tp-console/scripts/accept.sh` 做基线 diff 验收;
4. 涉及删数据的实验**只允许内存库**(`--db :memory:` 或 `sqlite3.connect(":memory:")`),生产库与 `data/backup/` 勿动。

## 红线速查

- **东财全线禁用**(用户令):BDI 族/中国 10Y 冻结留档。勿以任何理由引回。
- **不绕反爬**:客户端签名头/验证码/登录墙是站点边界。判例:乌债日频十端点攻坚(2026-11-02,附录 D)——法兰克福 API 有数据但带 X-Security 签名头,止步。
- **psd_vintage 与 data/backup/ 勿断勿删**:月度快照历史不可回补。
- **tp/ 纯标准库**:禁止引入任何第三方依赖(playwright/selenium/requests 均不可)。
- **config.json 含未提交改动时禁用 git checkout/reset 类命令**(2026-10-29 误回滚事故判例)。

## 速查表

见同目录 `collectors.md`(源技能 × 端点 × 落表 × 特殊注意,8 行存活 + 停采档案)。每个采集器有独立源技能文件夹 `skills/src-*/`(含自己的 SKILL.md 与 collector.py)——修码去那里,本表只做跨源定位。
