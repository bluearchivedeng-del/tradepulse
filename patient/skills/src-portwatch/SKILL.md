---
name: src-portwatch
description: IMF PortWatch 采集技能（8 大海峡日度通行、中国 72 港日度吞吐与全球港口静态属性），写入 chokepoints_daily、ports_daily 与 ports_meta，供控制台 §一、§二、§四 消费。当对应数据停滞或 PortWatch ArcGIS 端点/分页行为变更时使用。
---

# src-portwatch：IMF PortWatch（海峡 + 港口 + 静态属性）

- **上游接口**：IMF PortWatch ArcGIS REST（组织 `services9.arcgis.com/weJ1QsnbMYJlCHdG`，免 Key 直连），包含三个 FeatureServer 图层：
  - `Daily_Chokepoints_Data` → `chokepoints_daily`（8 大海峡，2019 年起日度通行）
  - `Daily_Ports_Data` → `ports_daily`（中国 72 港，2019 年起日度挂靠与吞吐）
  - `PortWatch_ports_database` → `ports_meta`（全球港口静态属性与份额，空表自动刷新）
- **更新节奏**：日度采集，AIS 模型估算自然滞后 8–10 天（港口层通常比海峡层再慢 1–2 天）。
- **配置键**：`config.json` 中的 `chokepoints`（`name` 必须与 PortWatch 英文名一致）与 `ports`（`id` 格式为 `portNNNN`，含五沿海区域 `region` 与核心粮港 `grain` 标注）。
- **消费节区**：控制台 §一 海峡日度通行、§二 中国港口地域观察（含监控覆盖率与区域船型画像）、§四 异常聚焦注册。

## 单跑与修复流程

```bash
python3 skills/tp-collect/scripts/run_one.py portwatch            # 日常增量（海峡 + 港口 + 静态）
python3 skills/tp-collect/scripts/run_one.py portwatch --backfill # 全史回填（小块分页）
```

排障步骤：单跑复现 → 阅读 `collector.py` 顶部 docstring（端点结构、分页分块与重试策略）→ 修改 `collector.py` → 复跑确认写入恢复与 `main.py status` 正常 → 必要时运行 `bash skills/tp-console/scripts/accept.sh`。

## 业务约束与不变式

- **增量与回填分道**：
  - 增量模式将 72 港合并为单次查询以摊薄服务端固定请求时延（每请求约 3–5 秒，与返回行数弱相关），按日期升序切片并执行遇错即停。
  - 全史回填必须按小块拆分（海峡 ≤3、港口 ≤2，或单港单查），严格控制单次查询行数以避免 ArcGIS 深分页 `offset > 10000` 触发 HTTP 400。
- **尾形缺口自愈不变式**：增量起点为全表 `MAX(date)` 回退 12 天重叠窗；采集必须升序执行且遇错即停，确保 `MAX(date)` 不虚高、缺口始终位于尾部并在次日运行中自动补齐（禁止跳过失败分片继续拉取后续日期，以免制造无法自动回补的中间空洞）。
- **层级隔离**：海峡、港口与静态属性三层独立执行，单层异常不拖累其余层。
- **查询键与探针约定**：查询与探测港口层必须使用 `config.json` 中的真实 `portid`（`portNNNN`），使用 `LOCODE` 会返回 HTTP 200 但恒为 0 行的假性退化结果。
- **网关硬错处置**：间歇性 400/504/超时保留指数退避重试（跨越负载均衡异常节点）；但 `499 Token Required`（`GWM_0003`，上游维护锁）与 `429` 共享配额超限（`maximum allowed request units`）属于上游网关硬拒绝，须按服务端 `Retry-After` 最多重试 1 次即停止，不进行长退避硬等、不伪造 token，由次日 12 天重叠窗自动自愈。
