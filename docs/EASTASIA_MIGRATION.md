# 东亚外贸快源（`ship-pulse`）迁移说明

本文档记录将独立项目 `ship-pulse`（韩国·台湾·越南官方月度/旬度进出口）并入 `tradepulse`（`patient/` + 控制台 §九）后的现役规格、密钥与代理约定及退役清单。迁移于 2026-12-01 完成，2026-12-02 退役 `src-koreahs` 与 `src-koreaten` 并收敛至统一 SQLite 持久层与公共内核。

## 1. 密钥与安全约定

- **东亚 7 个现役公开数据源均免 API Key**，无需新增 CI Secret。
- 全部密钥统一维护于根目录 `.env`（受 `.gitignore` 保护）；`compose.yaml` 仅向 `collector` 透传 `FAS_API_KEY`（USDA `src-esr`，通过 `X-Api-Key` 请求头传递）与代理变量，模型密钥不进入采集容器。
- 已退役源/功能遗留的 `COMTRADE_KEY`（原 `src-koreahs`）与 `KOREA_AI_API_KEY`（原韩国旬报 AI 互验）已移除运行时接线，但在 `src/config.py` 与 `src/tools/run_one.py` 中继续保留脱敏与子进程环境剥离防线。

## 2. 代理与采集约定

`main.py collect` 默认直连；受限网络下由 `tools/daily.sh` 通过 `TPA_DAILY_PROXY`（默认复用 `TPA_PROXY`）对代理腿执行补跑。`patient/config.json` 中 `taiwan.proxy` / `koreacustoms.proxy` 默认留空（跟随环境变量）。

| 采集器 | 出站主机 | 代理策略 | 目标表 |
|---|---|---|---|
| `koreacustoms` | `www.customs.go.kr`（验证走 `news.google.com`） | 主体直连；验证段失败走代理 | `korea_flash`, `korea_verify` |
| `koreamotie` | `www.motir.go.kr` | 直连 | `korea_motie` |
| `koreakcs` | `tradedata.go.kr` | 显式直连（`ProxyHandler({})`） | `korea_kcs_monthly`, `korea_kcs_item`, `korea_kcs_partner` |
| `taiwan` | `www.mof.gov.tw`, `service.mof.gov.tw` | `NEED_PROXY`（受限网络代理补跑） | `partner_monthly` (`TW`), `tw_verify` |
| `taiwanitem` | `www.mof.gov.tw`, `service.mof.gov.tw` | `NEED_PROXY`（受限网络代理补跑） | `tw_item`, `tw_item_partner` |
| `vietnam` | `www.nso.gov.vn` | 直连 | `partner_monthly` (`VN`), `vn_item_monthly` |
| `vnfast` | `www.nso.gov.vn` | 直连 | `vn_fast_monthly`, `partner_monthly` (`VN` 快报补位) |

`tools/daily.sh` 代理补跑段涵盖：`taiwan`、`taiwanitem` 与仅重跑外部验证段的 `koreacustoms --entry verify_pending`。

## 3. 模块结构与持久层对齐

- **现役口径**：全仓现役采集器 **15 个**（原 8 + 东亚 7），现役 SQLite 表 **24 张**（原 12 + 东亚 12，统一存于 `patient/data/trade_pulse.db` 并随 Release `snapshots` 持久传递，无外部附件或本地缓存目录）。
- **公共支撑**：
  - `patient/skills/kernel/`：`db.py`、`biffread.py`（纯标准库 BIFF8 `.xls` 读取器）、`net.py`、`parse.py`（ODS/数值/年月工具）、`news_verify.py`（Google News RSS 交叉验证公共引擎）。
  - `patient/skills/tp-console/`：`eastasia_section.py` 渲染 §九 东亚外贸晴雨表（复用统一图表模块 `charts.py` 与翻译/词典层 `krzh.py`，DB 边界 `_EscapedConn` 全字段 HTML 转义与故障隔离）。
- **Agent 侧对齐**：`src/registry.py` 登记次级官方主机（`service.mof.gov.tw`）、长耗时复现超时（`koreakcs` 900s / `vietnam` 600s）与共享表国别分区（`partner_monthly:TW`/`VN`）；`src/codeagent/canary.py` 对共享表与收缩表执行行级过滤对拍；回归测试覆盖见 `tests/test_eastasia_migration.py` 与 `tests/test_registry.py`。

## 4. 退役与精简记录（2026-12-02）

- **退役 `src-koreahs`（UN Comtrade）与 `src-koreaten`（KCS 附件/Wayback）**：控制台 §九 零消费 `korea_hs_monthly` 与 `korea_tenraw`，已从现役移除并纳入 `src/registry.py::RETIRED` 与 `collectors.md` 停采档案；`web.archive.org` 已移出出站白名单；生产库与 Release `snapshots`（`db-20261202.gz` 起）已 `DROP TABLE` + `VACUUM` 对齐至 24 张现役表。
- **按控制台消费收缩采集范围**：`koreamotie` 仅写 `kind='item'` 20 品目；`koreakcs` 品目腿仅抓 `lvl=3`；`taiwanitem` 仅入库 `CHN`/`USA` 伙伴；`vietnam` 跳过 `E03` 且品目表仅落 `WORLD`/`China, PR`/`United States`；中文展示词典统一收口至 `tp-console/krzh.py`。
