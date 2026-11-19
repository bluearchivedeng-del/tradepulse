# trade-pulse 运维技能包(程序本体也在其中)

按**功能**划分的技能,每个技能 = 一个自包含文件夹(SKILL.md 剧本 + 代码/速查表/脚本),标准 Agent Skills 格式——任何编码代理或人拿到即可按剧本执行,**不绑定特定工具、不依赖任何工具的自动发现**。**2026-11-07 用户裁决「代码随技能存放」:爬取类代码(最易因网站改版而坏)全部入技能文件夹,断源时 AI 定位到对应技能就地修码复跑=自升级闭环;`tp/` 仅剩一个 import 兼容装载器。**

## 如何运行程序(新环境 AI 先读这里)

```bash
python3 main.py backfill   # 首次全量回填(约几分钟,免装依赖:纯 Python 3.10+ 标准库)
python3 main.py collect    # 每日增量采集(8 个源技能)
python3 main.py status     # 各表数据新鲜度
python3 skills/tp-console/reality_console.py   # 生成唯一产物 reality_console/index.html(八节)
python3 -m http.server 8642 --bind 127.0.0.1   # 项目根起服 → http://127.0.0.1:8642/reality_console/
```

- 数据落 `data/trade_pulse.db`(SQLite,不进 git;每日快照 data/backup/ 保留 14 份);
- 自动化:crontab 每日 10:30 跑 `tools/daily.sh`(采集→代理补跑→重生成→快照),`@reboot tools/catchup.sh` 开机补跑——**换机后须重装这两行 crontab**;
- 代理:Google News 哨兵、Yahoo(FRO 运价)与 MI 乌债日频三腿需 `https_proxy=http://127.0.0.1:7897`(daily.sh 已内置三段);
- `tp/` 包 = 装载器:把技能内代码按 `tp.<装载名>` 暴露给 main.py/生成器(import 全兼容;增删采集器=改 `_SOURCES` 一行)。

## 技能地图

| 技能 | 内容 | 何时用 |
|---|---|---|
| **源技能(代码+剧本,自升级闭环的单位)** |||
| `src-portwatch` | IMF 海峡/港口/静态属性 | §一/§二 数据停滞或 PortWatch 变更 |
| `src-tradenow` | IMF 国别月度物量 | §三 停滞 |
| `src-usda` | USDA PSD 供需+vintage | §六 停滞、WASDE 月度例行 |
| `src-fgis` | FGIS 出口检验 | §五 检验腿停滞 |
| `src-esr` | FAS ESR 签约+日度大单 | §五 签约腿停滞 |
| `src-ukrbonds` | MI 乌债日频(须代理;EAVEX 周频 2026-11-11 停采) | §七 乌债停滞 |
| `src-bdry` | Yahoo FRO 油轮运价代理(须代理) | §一 运价腿停滞 |
| `src-newswatch` | Google News 哨兵(须代理) | §七 哨兵停滞 |
| **产物与底件** |||
| `tp-console` | 控制台生成器(reality_console/charts/indicators/report)+ 验收协议 | 重生成、改生成器后回归 |
| `kernel` | db.py(连接/SCHEMA/upsert/新鲜度) | 改表结构 |
| **运维剧本** |||
| `tp-collect` | 断源排障总入口(定位→单跑→修复阶梯→验证)+ run_one.py | 采集失败/新鲜度停滞 |
| `tp-add-source` | 新数据源接入(接线六件套) | 用户裁决放行新源后 |
| `tp-retire` | 三级退役(撤展示/停采/清库)+ purge.py | 撤节、停采、清数据 |
| `browser-to-curl` | 端点攻坚(通用,可单独分发) | curl 打不开/要浏览器 |

## 移植到其他电脑 / 给其他工具用

- **随仓库走**:clone 或拷贝整个项目即得;全部代码纯标准库,零安装(browser-to-curl 的 discover_xhr.py 需 playwright,仅调研期可选);
- **代理使用**:无自动发现——由 `AGENTS.md` 必读清单指引,直接读 `skills/<名>/SKILL.md` 照剧本执行;
- **换机后清单**:装 Python 3.10+ → `main.py backfill` → 重生成控制台 → 重装 crontab 两行(daily.sh 10:30 + @reboot catchup.sh)→ `.env`(FAS key,可选);
- **注册到宿主工具(可选)**:自行拷贝/符号链接技能文件夹;注册与否不影响剧本可用性。

## 红线速查(全技能共用,违反=方案直接否决)

- **东财全线禁用**(用户令);**不绕反爬**(登录墙/验证码/客户端签名是站点边界,不通就换镜像或声明盲区);
- **psd_vintage 与 data/backup/ 勿断勿删**(历史不可回补);删数据的测试只允许内存库;
- **config.json 含未提交改动时禁用 git checkout/reset 类命令**;
- 采集器/生成器纯标准库,浏览器/发现型脚本只放技能 `scripts/`,不进运行链;
- 改动生成器/配置后必跑 `skills/tp-console/scripts/accept.sh`,diff 每一段都必须能解释为意图改动。
