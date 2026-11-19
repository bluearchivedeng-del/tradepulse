---
name: tp-retire
description: trade-pulse 停采/撤节/清库三级退役剧本。当用户裁决撤下某控制台节、停采某采集器、或清理不再需要的历史数据时使用。三级:A 撤展示(数据照采)/ B 停采留库(模块删除,git 可考)/ C 清库(连数据一起,走 scripts/purge.py 安全清库:清前快照+保留集域对眼+行数断言+VACUUM)。含孤儿图清扫、悬空引用清理、附录 B 复活公式登记与 accept.sh 验收。红线:psd_vintage 与 data/backup/ 永不清、删数据测试只允许内存库(freight_daily 曾列「勿清」红线,2026-11-12 其消费方被裁决撤销后已清库——红线随消费方存亡)。
---

# tp-retire:停采 / 撤节 / 清库(三级退役)

项目史三次大扫除(2026-11-02/05/06)固化的退役剧本。**退役是用户裁决事项**,先确认级别再动工:

| 级 | 含义 | 先例 |
|---|---|---|
| **A 撤展示** | 页面块撤下,数据照采(后台仍消费或留观测) | 2026-11-04 港口遥测/驾驶舱 |
| **B 停采留库** | 摘全部接线,模块文件删除(git 可考),数据留库 | 2026-11-05 comexstat |
| **C 清库** | 在 B 之上连历史数据一起清(须用户额外明示) | 2026-11-06 八张停采表+活表停采序列 |

## 第 1 步:B 级停采(反向接线清单)

按接线六件套**反向**摘除(见 tp-add-source 第 3 步,倒序执行):

1. 页面块撤除:生成器(skills/tp-console/reality_console.py)内该节/该表渲染段删除;**悬空引用全清**(docs/接口复现手册.md 行、跨节互证句、图例、§八源状态表行——grep 该数据源名逐处核对);
2. CSV 导出撤除(index.html 里的行数注释随之消失=预期 diff);
3. `main.py` backfill+collect 接线摘除;`config.json` 键删除(**只用编辑器,禁 checkout/reset**);
4. `skills/kernel/db.py` SCHEMA+freshness 摘除——**改 SCHEMA 后必须内存库 executescript+表清单核对**(py_compile 不查 SCHEMA 字符串判例);
5. **源技能文件夹 `skills/src-<name>/` 整夹删除 + `tp/__init__.py` _SOURCES 行删除**(git 历史可考,工作区 `rm` 即可,**禁用 git checkout/reset 类命令**);
6. **孤儿 SVG 清扫**:页面不再引用的图从 `reality_console/charts/` 删除(accept.sh 的零孤儿检查会抓漏网的;注意 zoom 放大图常成对);
7. `docs/README.md` **附录 B 登记**(状态/理由/**复活公式**(几处:git 恢复模块/接线/config/SCHEMA/CSV;C 级还须重回填))+ 模块节改沿革口径 + 附录 E 记档;附录 A 总表同步。

**验收**:`bash skills/tp-console/scripts/accept.sh`——diff 的每一段都必须能解释为本次意图改动(撤块/CSV 注释/时钟行),解释不了=错删。

## 第 2 步:C 级清库(只在用户明示"数据也删"时)

**永不清**:psd_vintage(归档红线)、data/backup/。仍在采集的表/序列清了也会回来,勿做无用功。(freight_daily 曾列此线「§一 在读」,2026-11-12 用户裁决撤销其消费方后已按本流程清库——判断红线是否解除,看消费方是否还在,勿凭惯性保留。)

用本技能脚本(内置 2026-11-06 误删判例的全部防护):

```bash
# ① 写 spec.json(见脚本头部注释;每个 delete 必须给 keep_where 保留条件)
# ② 演练:--dry-run 打印将删行数 + 保留列的 DISTINCT 取值域(人工对眼)
python3 skills/tp-retire/scripts/purge.py spec.json --dry-run
# ③ 确认取值域无误后执行(自动:清前快照 → 事务删除 → 行数断言 → VACUUM → integrity_check)
python3 skills/tp-retire/scripts/purge.py spec.json
```

**为什么必须走脚本**(2026-11-06 实抓判例):手写 DELETE 的保留集若与 DB 取值域不符(如 config 用中文名、库存英文键),会全表误删——脚本强制 dry-run 域对眼 + 保留行数>0 断言 + 清前快照三重防护;恢复判例:ATTACH 备份库回填须 INSERT 后**先 commit 再 DETACH**。

## 第 3 步:收尾(所有级别)

1. `python3 main.py status` 正常;`bash skills/tp-console/scripts/accept.sh` 全 PASS/REVIEW 归因完毕;
2. 附录 B/C/E、AGENTS.md、skills/(collectors.md 速查表)同步数据状态;
3. 提醒用户 commit(退役与清库必须尽快提交固化,防并行会话误判)。

## 级别选择建议

- 只是"页面上不想看"→ A(数据与采集零成本保留,回滚=生成器 git 恢复);
- "采集也不用了"→ B(默认级;数据留库是历史判例口径,复活成本低);
- "数据也占地方/也不会复活"→ C(不可逆,靠快照兜底;复活须重回填,历史仅存 data/backup 快照)。
