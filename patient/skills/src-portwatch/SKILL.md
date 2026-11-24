---
name: src-portwatch
description: IMF PortWatch 采集技能(海峡日度通行 + 中国 72 港 + 港口静态属性)→ chokepoints_daily / ports_daily / ports_meta,供§一/§二(§四 2026-11-10 并入§二)。当这些节的数据停滞、portwatch 采集失败或 PortWatch 端点/翻页行为变更时使用:单跑复现 → 读 collector.py docstring 判例 → 修本文件夹代码 → 复跑验证。代码即技能,修码=自升级。
---

# src-portwatch:IMF PortWatch(海峡 + 港口 + 静态属性)

**源与端点**:IMF PortWatch ArcGIS REST(`services9.arcgis.com/weJ1QsnbCHdG` 组织,免 key)——`Daily_Chokepoints_Data` / `Daily_Ports_Data` / `PortWatch_ports_database` 三个 FeatureServer。AIS 模型估算。
**落表**:`chokepoints_daily`(8 海峡,2019 起)/ `ports_daily`(中国 72 港,约 107 万行)/ `ports_meta`(静态全量 ~2,065 港,空表自愈)。
**频率与滞后**:日度,滞后 8-10 天(港口层常再慢 1-2 天);海峡层发布快于港口层。
**config 键**:`chokepoints`(8 海峡,name=PortWatch 英文名)/ `ports`(72 中国港,含 `region` 五区归属与 `grain` 粮港标注)。
**消费节区**:§一 海峡 / §二 中国港口地域观察(含监控覆盖率行与区域挂靠画像,原§四 2026-11-10 并入)/ §四 异常注册。

## 运行与自升级闭环

```bash
python3 skills/tp-collect/scripts/run_one.py portwatch            # 增量(海峡+港口+静态)
python3 skills/tp-collect/scripts/run_one.py portwatch --backfill # 全史回填(小块分页)
```

1. 单跑复现(上命令)→ 2. 读 `collector.py` 顶部 docstring(端点结构/分页分块/重试策略/全部判例)→ 3. 直接改 `collector.py` → 4. 复跑到写入恢复、`main.py status` 各表回预期 → 5. 波及控制台则 `bash skills/tp-console/scripts/accept.sh`。跨源排障总剧本见 tp-collect 技能。

## 判例速查(详情在 collector.py docstring)

- **增量/回填分道**:增量=72 港合并单查(936 行/16.8s)+升序切片**遇错即停**+8 次指数重试(**429/499 网关硬错除外**:按服务端 Retry-After 再试 1 次即停,2026-11-24 裁决);回填=小块(海峡 3/港 2)防深分页——**offset>1 万必 400**;
- **自愈不变式=缺口只能尾形**:增量起点=全表 MAX(date) 回退 12 天重叠窗;MAX 不虚高,次日 since 必覆盖(反面判例:"跳过失败块继续"会造内洞);
- 服务端每请求 3-5s 处理时延与行数无关——提速唯一路径=合并请求;
- **探测上游必须用 config 真实 portid(portNNNN)**,用 LOCODE 得到 200 合法但恒 0 行的假退化读数;
- 层隔离:海峡/港口/静态表互不拖累;海峡层间歇 400=负载均衡坏节点轮询,重试窗口要够长。
- **499 Token Required(GWM_0003,2026-11-17 起)**:两个日度层被 IMF 站点重构锁死(连 ?f=json 元数据都拒;静态层/TradeNow 正常)——非查询格式问题,是源侧边界;站方维护窗=每周二 6-9 AM ET。处置=等维护窗后复探,勿铸 token;若服务迁新 URL 改 collector.py BASE 服务名。排查实录与三路排查法(组织目录/AGO 公开搜索/Port Monitor 体验配置)见 docs/README.md 附录 C 当日判例。
- **429 配额(与 499 同为网关硬错)**:配额计数可被他人占满——2026-11-24 实测静默 6.5 分钟仅 2 请求仍 429、直连/代理双出口同拒;勿长退避硬等(加压上游且纯浪费),_fetch_page 已收缩为按 Retry-After 再试 1 次;次日 12 天重叠窗自愈(11-07 四表全 429 次日自愈先例)。
