# tradepulse 技能包说明

`patient/skills/` 按功能划分为 18 个自包含技能目录（15 个现役公开数据源采集器 + 3 个公共支撑技能），每个技能包含业务与运维规格（`SKILL.md`）以及对应的程序源码或工具脚本。`tp/` 目录仅作为按需懒加载装载器，将各技能代码以 `tp.<装载名>` 暴露给 `main.py` 与控制台生成器。

## 运行入口

所有代码仅依赖 Python 3.10+ 标准库：

```bash
python3 main.py backfill                        # 首次全量回填
python3 main.py collect                         # 每日增量采集（15 个数据源，按源主机分组并行，单源故障隔离）
python3 main.py status                          # 查看各表数据新鲜度
python3 skills/tp-console/reality_console.py    # 生成 HTML 控制台 reality_console/index.html
python3 -m http.server 8642 --bind 127.0.0.1 --directory reality_console    # 本地静态预览（勿伺服上级目录）
```

- **数据库与备份**：全部历史与增量数据统一写入 `data/trade_pulse.db`（SQLite，24 张现役表，不入库），每日快照归档至 `data/backup/`（滚动保留 14 份）。
- **自动化运行**：通过仓库顶层 `make daily` 或 GitHub Actions（`.github/workflows/daily.yml`）执行 `tools/daily.sh` 完成采集、控制台生成与库快照。
- **可选代理**：海外或云端环境直连运行；受限网络环境下可配置 `TPA_DAILY_PROXY` 对 `src-newswatch`、`src-ukrbonds`、`src-taiwan`、`src-taiwanitem` 及 `src-koreacustoms` 外部验证腿执行代理补跑。

## 技能目录

| 技能 | 装载名 / 组成 | 职责 |
|---|---|---|
| `src-portwatch` | `portwatch` | IMF PortWatch 海峡通行、中国港口日度与港口静态属性采集 |
| `src-tradenow` | `tradenow` | IMF PortWatch 国别月度物量采集 |
| `src-usda` | `usda` | USDA PSD 年度供需、WASDE 版本快照与 FAS 官方报告发布日追踪 |
| `src-fgis` | `context` | USDA FGIS 周度出口检验采集 |
| `src-esr` | `exportsales` | USDA FAS ESR 周度出口销售采集 |
| `src-ukrbonds` | `ukrbonds` | Markets Insider 乌克兰主权债日频收盘价采集 |
| `src-freight` | `freight` | 新浪财经宏观库航贸运价指数采集（BCI/BSI/BDI/BCTI/BDTI） |
| `src-newswatch` | `newswatch` | Google News RSS 出口政策事件哨兵采集与标题翻译 |
| `src-koreacustoms` | `koreacustoms` | 韩国关税厅旬报快报（`korea_flash`）与外部媒体交叉验证（`korea_verify`） |
| `src-koreamotie` | `koreamotie` | 韩国产业通商资源部（MOTIE）月报 20 品目表（`korea_motie`） |
| `src-koreakcs` | `koreakcs` | 韩国关税统计门户 HS6/品目（`lvl=3`）/国别月度统计（`korea_kcs_*` 三表） |
| `src-taiwan` | `taiwan` | 台湾财政部（MOF）Table 2 月度进出口（`partner_monthly` TW）与外部验证 |
| `src-taiwanitem` | `taiwanitem` | 台湾财政部（MOF）Table 6–9 品目及伙伴国（CHN/USA）月度表（`tw_item*`） |
| `src-vietnam` | `vietnam` | 越南统计总局（NSO）E01/E02/E04–E07 月度进出口与品目表（`partner_monthly` VN、`vn_item_monthly`） |
| `src-vnfast` | `vnfast` | 越南统计总局越语站 M+6 社会经济月度快报（`vn_fast_monthly` 与 `partner_monthly` 补位） |
| `kernel` | `db` / `biffread` / `net` / `parse` / `news_verify` | SQLite 数据层（24 张现役表）、纯标准库 HTTP/ODS/BIFF8 解析与 Google News 核验内核 |
| `tp-console` | `reality_console` / `eastasia_section` / `charts` / `indicators` / `krzh` | 贸易现实控制台（九节）静态页面、统一 SVG 图表、中译词典与 CSV 导出生成 |
| `tp-collect` | `SKILL.md` / `collectors.md` / `scripts/run_one.py` | 断源排障流程、15 个现役采集器速查表与单源复现脚本 |

## 通用工程约束

- **合规边界**：仅接入公开可编程数据源，不绕过登录墙、验证码或客户端签名校验；遇到站点限制时优先寻找公开镜像或声明数据盲区。
- **零第三方依赖**：采集器与控制台生成器保持纯 Python 标准库实现。
- **历史档案保护**：`psd_vintage` 表与 `data/backup/` 不可中断或删除；禁止直接删改生产库数据。
- **修改验证**：调整采集器后须单跑复现并核对 `main.py status`；调整控制台生成器或配置后须执行 `skills/tp-console/scripts/accept.sh` 做基线对比验证。
