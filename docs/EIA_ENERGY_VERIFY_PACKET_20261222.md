# EIA 能源库存时钟（控制台 §九）算法与输出验证包

> **用途**：交给独立复核方（人或 AI）验证「§九 全球能源供需与库存时钟」的算法是否自洽、代码是否忠实实现规则、页面上的每个数字能否由原始输入重算得出。  
> **生成方式**：由 `scratch/build_eia_verify_packet.py` 以**只读**方式打开本地生产库与真实产物自动生成，数据子集、手算示例、HTML 均为抽取而非转述。  
> **基线**：git `0ac8b6f` + 工作区未提交改动；Python 3.14.4；渲染日期 2026-12-22；页面产物 `index.html` 生成时间(UTC) `2026-12-22 05:01`。

## 0. 怎么用这份文档

三层验证，可按需只做其中一层：

1. **规则层（§2）**：每小节先给规则与边界条件，紧跟对应源码原文。检查「规则说得对不对」「代码是不是这么做的」。
2. **数值层（§3 → §4 → §5）**：§3 给出重算所需的全部输入子集；§4 用这些输入逐项手算并给出页面显示值；§5 是真实产物里截取的 HTML。不运行任何代码即可核对。
3. **端到端（§11）**：按命令在本机复现，并可用 §3.5 给出的 CSV 哈希确认手头数据与本文一致。

§7 是生成脚本内**另一套独立实现**与模块输出的交叉比对结论；§8 是建议复核清单；§9 主动列出已知取舍与局限；§10 列出对应单测。

## 1. 数据流与输入概况

```text
SQLite(runtime/data/trade_pulse.db,只读)
  ├─ eia_weekly        周报 11 序列 ──┐
  ├─ eia_steo          STEO 最新快照镜像 ─┼─→ sections/energy.py:render_energy()
  └─ eia_steo_vintage  STEO 历次快照 ──┘        │
                                                ├─ ① 库存矩阵(可用天数 / 5 年同周分位 / Δ)
                                                ├─ ② 炼厂与实体流动表
                                                ├─ ③ STEO 平衡表 + 修订考古
                                                ├─ charts/eia_*_5y.svg × 3(seasonal_band_chart)
                                                └─ meta → summary.json["energy"]
reality_console.py:build() 把 §九 片段插在 §八 东亚板块之后、§十 发布状态之前(独立 try/except)
```

### 1.1 输入表

| 表 | 主键 | 用到的字段 | 说明 |
|---|---|---|---|
| `eia_weekly` | `(series_id, week_end)` | `series_id, week_end, value` | `week_end` 为周五(数据截止日)；`unit` 列存单位但不参与渲染 |
| `eia_steo` | `(series_id, period)` | `series_id, period, value` | 最新一期 STEO 镜像；`period` 为 `YYYY-MM`，含预测期 |
| `eia_steo_vintage` | `(snapshot_date, series_id, period)` | `snapshot_date` | 只用来取快照日期列表与做修订考古 |

### 1.2 周报序列（本次渲染）

| 序列 | 含义 | 库内单位 | 行数 | 起止 |
|---|---|---|---|---|
| `WCESTUS1` | 商业原油库存(剔SPR) | `MBBL` | 572 | 2016-01-01 → 2026-12-11 |
| `WGTSTUS1` | 车用汽油库存 | `MBBL` | 572 | 2016-01-01 → 2026-12-11 |
| `WDISTUS1` | 馏分油库存 | `MBBL` | 572 | 2016-01-01 → 2026-12-11 |
| `W_EPC0_SAX_YCUOK_MBBL` | 库欣原油库存 | `MBBL` | 572 | 2016-01-01 → 2026-12-11 |
| `NW2_EPG0_SWO_R48_BCF` | Lower48地下储气库 | `BCF` | 572 | 2016-01-01 → 2026-12-11 |
| `WCRRIUS2` | 炼厂原油投入 | `MBBL/D` | 572 | 2016-01-01 → 2026-12-11 |
| `WPULEUS3` | 炼厂开工率 | `%` | 572 | 2016-01-01 → 2026-12-11 |
| `WCRFPUS2` | 美国原油产量 | `MBBL/D` | 572 | 2016-01-01 → 2026-12-11 |
| `WCREXUS2` | 美国原油出口 | `MBBL/D` | 572 | 2016-01-01 → 2026-12-11 |
| `WGFUPUS2` | 汽油表观消费 | `MBBL/D` | 572 | 2016-01-01 → 2026-12-11 |
| `WDIUPUS2` | 馏分油表观消费 | `MBBL/D` | 572 | 2016-01-01 → 2026-12-11 |

单位换算基准：`MBBL` = 千桶，`MBBL/D` = 千桶/日，`BCF` = 十亿立方英尺，`%` = 百分数。

### 1.3 STEO（本次渲染）

| 序列 | 含义 | 单位 | 行数 | 起止 |
|---|---|---|---|---|
| `PAPR_WORLD` | 全球液态燃料产量 | `million barrels per day` | 84 | 2021-01 → 2027-12 |
| `PATC_WORLD` | 全球液态燃料消费 | `million barrels per day` | 84 | 2021-01 → 2027-12 |
| `PASC_OECD_T3` | OECD商业石油库存 | `million barrels, end-of-period` | 84 | 2021-01 → 2027-12 |

`eia_steo_vintage` 现有快照 1 份：`2026-12-21`。

## 2. 算法规则与源码对照

源码路径：`runtime/skills/tp-console/sections/energy.py`（纯标准库）。下列代码均为**原文抽取**。

### 2.1 取数与清洗

**规则**

- 周报：`SELECT series_id, week_end, value FROM eia_weekly WHERE value IS NOT NULL ORDER BY series_id, week_end`，按序列聚合成按日期升序的 `[(日期, 值)]`。
- **日期闸门**：`week_end` 必须是**严格 10 位**且可解析的 ISO 日期（`YYYY-MM-DD`）。不满足的行**整行丢弃**，不截断、不补救（截断会让 `2026-12-11'><script>` 伪装成合法日期混入序列）。
- `value` 不能转成浮点的行丢弃。只渲染 §2.12 `_STOCK_ROWS`（5 条库存）与 §2.7（开工率 + 4 条流量）列出的 11 个序列，其它 `series_id` 忽略。
- STEO：`period` 只取前 7 位（`YYYY-MM`）作为键；快照日期同样过 10 位 ISO 闸门。
- 任一查询因缺表等原因抛错时，降级为空（不中断整页）。

**源码**

```python
def _iso_date(s):
    """库内日期须为严格 10 位 ISO(YYYY-MM-DD)才进入渲染：既是解析前提，也把投毒/残缺行挡在页面之外
    （不截断——截断会让 `2026-12-11'><script>` 伪装成合法日期混入序列）。"""
    s = str(s)
    if len(s) != 10:
        return None
    try:
        return _date.fromisoformat(s).isoformat()
    except ValueError:
        return None

def _load_weekly(c):
    out = {}
    try:
        rows = c.execute(
            "SELECT series_id, week_end, value FROM eia_weekly "
            "WHERE value IS NOT NULL ORDER BY series_id, week_end").fetchall()
    except Exception:  # noqa: BLE001 旧库缺表时降级为空
        return {}
    for sid, d, v in rows:
        d = _iso_date(d)
        if d is None:
            continue
        try:
            out.setdefault(str(sid), []).append((d, float(v)))
        except (TypeError, ValueError):
            continue
    return out

def _load_steo(c):
    out = {}
    try:
        rows = c.execute(
            "SELECT series_id, period, value FROM eia_steo "
            "WHERE value IS NOT NULL ORDER BY series_id, period").fetchall()
    except Exception:  # noqa: BLE001
        return {}
    for sid, p, v in rows:
        p = _iso_month(p)
        if p is None:
            continue
        try:
            out.setdefault(str(sid), {})[p] = float(v)
        except (TypeError, ValueError):
            continue
    return out

def _snapshot_dates(c):
    try:
        return [d for d in (_iso_date(r[0]) for r in c.execute(
            "SELECT DISTINCT snapshot_date FROM eia_steo_vintage ORDER BY snapshot_date")) if d]
    except Exception:  # noqa: BLE001
        return []
```

### 2.2 展示单位换算（严防量级错 1000 倍）

| 对象 | 原始单位 | 换算 | 展示单位 | 格式 |
|---|---|---|---|---|
| 石油类库存水平（原油/库欣/汽油/馏分油） | 千桶 | ÷ 100,000 | 亿桶 | 千分位、2 位小数 |
| 天然气库存水平 | BCF | ×1 | Bcf | 千分位、0 位小数 |
| 石油类库存变化 Δ | 千桶 | ÷ 10 | 万桶 | 带符号、千分位、0 位小数 |
| 天然气库存变化 Δ | BCF | ×1 | Bcf | 带符号、0 位小数 |
| 流量（产量/出口/表观消费/炼厂投入） | 千桶/日 | ÷ 1000 | 百万桶/日 | 千分位、2 位小数（不用于可用天数，见 §2.3） |
| 炼厂开工率 | % | ×1 | % | 1 位小数 |
| STEO 产量/消费/隐含差 | 百万桶/日 | ×1 | — | 2 位小数（隐含差带符号） |
| OECD 商业库存 | 百万桶 | ×1 | — | 千分位、0 位小数 |


### 2.3 可用天数

**规则**

- `可用天数 = 最新库存 ÷ 4 周均流量`，其中「4 周均流量」= 流量序列中**日期 ≤ 库存最新周**的最近 **4 个观测**的算术平均。
- 分子分母单位必须分别是「千桶」与「千桶/日」，相除才得「天」。配对固定：商业原油 `WCESTUS1 ÷ WCRRIUS2`（炼厂原油投入）、汽油 `WGTSTUS1 ÷ WGFUPUS2`、馏分油 `WDISTUS1 ÷ WDIUPUS2`。库欣与天然气**没有**匹配的流量序列，不出数（显示 —）。
- 流量序列缺失、或均值为 0 时不出数。渲染时现算，**不落库**。显示 1 位小数。

- **分母滞后护栏**：若流量序列 ≤ 库存周的最新观测距库存周超过 3 天（即流量没覆盖到库存周），均值会取到更早的窗口——此时格内追加红字「分母滞后 n 周」，并把分母截止日写入 `summary.json` 的 `crude_ex_spr_flow_as_of`，不静默展示。

**源码**

```python
def _mean4(series, end):
    """截至 end（含）最近 4 个观测的均值。"""
    vals = [v for d, v in series if d <= end][-4:]
    return sum(vals) / len(vals) if vals else None

def days_of_supply(stock_series, flow_series):
    """可用天数 = 最新库存 ÷ 截至同周的 4 周均流量（千桶 ÷ 千桶/日 = 天；库存须为 MBBL、流量须为 MBBL/D）。"""
    if not stock_series or not flow_series:
        return None, None
    wk, stock = stock_series[-1]
    flow = _mean4(flow_series, wk)
    return (wk, stock / flow) if flow else (wk, None)
```

### 2.4 5 年同周季节分位

**规则**

1. 取当前（最新）观测日 `cur`，其 ISO 年记 `Y`，ISO 周号记 `w`。
2. 历史池 = 该序列中满足 **`Y − 5 ≤ 观测 ISO 年 < Y`**（`Y`、`w` 均取当前观测的 **ISO 年 / ISO 周**，与 §2.11 季节带图同口径）且**周号相邻**的全部观测值。相邻判定 **±1 周且跨年环绕**：第 1 周与第 52/53 周互为相邻，所以年初不会漏掉各年 12 月、年末不会漏掉各年 1 月；按 ISO 年归并则跨年那几天不会把当季（哪怕是上周）的观测误当历史。
3. 历史池样本数 `< 8` 时不出数（显示「⏳ 样本积累中」）。
4. `分位 = 100 × (历史池中 ≤ 当前值的个数) ÷ 历史池样本数`（经验分布函数，**含等号**）。显示 0 位小数。

**源码**（`percentile_of` 来自 `runtime/skills/tp-console/indicators.py`，与 §六 粮食库存时钟共用）

```python
_YEARS = 5

def same_week_history(series, cur, *, years=_YEARS):
    """过去 years 个完整 ISO 年、ISO 周号与 cur 相邻(±1 周，跨年环绕)的历史值集合。

    年份按 ISO 年（与季节带图同口径）：跨年那几天（如 2027-01-01 属 ISO 2026-W53）不会把当年的观测
    误当历史，也不会漏掉去年同季；周号相邻判定环绕，第 1 周与第 52/53 周互为相邻。"""
    cy, cw, _wd = _date.fromisoformat(cur).isocalendar()
    out = []
    for d, v in series:
        y, w, _wd = _date.fromisoformat(d).isocalendar()
        if cy - years <= y < cy and _iso_week_near(w, cw):
            out.append(v)
    return out

def seasonal_pct(series, cur, *, years=_YEARS, min_n=8):
    """5 年同周季节分位（%）；历史样本 < min_n 或最新值缺失时返回 None。"""
    hist = same_week_history(series, cur, years=years)
    cur_v = dict(series).get(cur)
    if cur_v is None or len(hist) < min_n:
        return None
    return indicators.percentile_of(cur_v, hist)

# runtime/skills/tp-console/indicators.py
def percentile_of(current, distribution):
    if not distribution:
        return None
    below = sum(1 for v in distribution if v <= current)
    return 100.0 * below / len(distribution)
```

### 2.5 告警分级与配色

**规则**（阈值均**含等号**）

| 分位 p | 格子 | 角标 | 状态文案 |
|---|---|---|---|
| `p ≤ 15` | 红 | 红 | 🔴 极低·紧平衡 |
| `15 < p ≤ 35` | 橙 | 橙 | 🟠 偏低 |
| `35 < p < 80` | 无 | 灰 | ⚪ 中性 |
| `p ≥ 80` | 浅绿 | 绿 | 🟢 宽松 |
| 不出数 | 无 | 无 | ⏳ 样本积累中 |

颜色语义：**低库存 = 红色告警**（紧平衡、利多价格），**高库存 = 绿色**（宽松、利空价格）。

**源码**

```python
def _lit(pct):
    """分位告警：≤15% 红格(低库存/紧平衡)、≤35% 橙格偏紧、≥80% 浅绿(高库存宽松)。"""
    if pct is None:
        return None
    if pct <= 15:
        return "red"
    if pct <= 35:
        return "org"
    if pct >= 80:
        return "grn"
    return None

def _status_text(pct):
    if pct is None:
        return "⏳ 样本积累中"
    if pct <= 15:
        return "🔴 极低·紧平衡"
    if pct <= 35:
        return "🟠 偏低"
    if pct >= 80:
        return "🟢 宽松"
    return "⚪ 中性"
```

**相关 CSS（`console_ui.py:CONSOLE_CSS`）**

```css
.s6-wrap{overflow-x:auto}
.s6-grp td{font-size:.78em;font-weight:700;color:#64748b;padding:4px 4px 1px;border-bottom:1px solid #e2e8f0;background:transparent}
.s6-cty{background:#f8fafc;border:1px solid #e2e8f0;font-weight:600;vertical-align:middle;padding:5px 8px}
.s6-cty-world{background:#0f172a;color:#f8fafc}
.s6-cty-agg{background:#eff6ff;color:#1d4ed8}
.s6-cty-pol{background:#f5f3ff;color:#3730a3;border-left:3px solid #6366f1}
.s6-badge{display:inline-block;font-size:.72em;font-weight:500;padding:0 4px;border-radius:3px;margin-left:3px;background:#e0f2fe;color:#0369a1}
.s6-cell{background:#fff;border:1px solid #e2e8f0;padding:5px 7px;vertical-align:top}
.s6-cell-red{background:#fef2f2;border:1.5px solid #ef4444}
.s6-cell-org{background:#fffbeb;border:1.5px solid #f59e0b}
.s6-cell-grn{background:#f0fdf4;border:1.5px solid #22c55e}
.s6-na{background:#fafafa;border:1px dashed #e2e8f0;color:#cbd5e1;text-align:center;vertical-align:middle}
.s6-top{display:flex;justify-content:space-between;align-items:baseline}
.s6-val{font-size:1.05em;font-weight:700;color:#0f172a}
.s6-cell-red .s6-val{color:#b91c1c}
.s6-cell-org .s6-val{color:#b45309}
.s6-cell-grn .s6-val{color:#15803d}
.s6-unit{font-size:.72em;font-weight:400;color:#64748b;margin-left:1px}
.s6-ptg{font-size:.72em;font-weight:600;color:#64748b;background:#f1f5f9;padding:0 4px;border-radius:3px}
.s6-ptg-red{background:#dc2626;color:#fff}
.s6-ptg-org{background:#d97706;color:#fff}
.s6-ptg-grn{background:#16a34a;color:#fff}
.s6-bar-row{display:flex;align-items:center;gap:5px;margin-top:3px}
.s6-track{position:relative;flex:1;height:5px;background:#f1f5f9;border-radius:2px;overflow:hidden}
.s6-zero{position:absolute;left:50%;top:0;bottom:0;width:1px;background:#94a3b8}
.s6-bar-neg{position:absolute;right:50%;top:0;bottom:0;background:#10b981}
.s6-bar-pos{position:absolute;left:50%;top:0;bottom:0;background:#ef4444}
.s6-dt{font-size:.72em;font-weight:600;min-width:32px;text-align:right}
.s6-dt-neg{color:#059669}
.s6-dt-pos{color:#dc2626}
.s6-dt-0{color:#94a3b8}
.s6-dt-bull{color:#059669}
.s6-dt-bear{color:#dc2626}
.s6-spark{margin:3px 0 1px;padding-top:2px;border-top:1px dashed #e2e8f0}
.s6-spark svg{width:100%;height:22px;display:block}
.s6-cty{position:sticky;left:0;z-index:2}
```

### 2.6 本周 Δ 与近 4 周累计 Δ

**规则**

- `本周 Δ = 当前值 − 基期值`，基期 = 序列中**日期与 `cur − 7 天` 相差 ≤ 3 天**的观测里**日期最接近**的那个。
- `近 4 周累计 Δ` 同理，目标日为 `cur − 28 天`，容差 3 天。
- 按日期找基期而不是按下标回看：缺周时宁可**不出数（—）**，也不错位相减。
- 颜色：**负值绿色（去库·利多）**、正值红色（累库·利空）、0 灰色。换算见 §2.2。

**源码**

```python
def _nearest(series, target, tol=3):
    """序列中日期与 target 相差 ≤ tol 天的最近观测值（周度数据偶有缺周，按日期而非下标回看）。"""
    best = None
    for d, v in series:
        delta = abs((_date.fromisoformat(d) - target).days)
        if delta <= tol and (best is None or delta < best[0]):
            best = (delta, v)
    return best[1] if best else None

def _delta(series, cur_d, back_days, tol=3):
    cur = _nearest(series, cur_d, 0)
    base = _nearest(series, cur_d - _td(days=back_days), tol)
    return (cur - base) if (cur is not None and base is not None) else None

def _num(v, digits=0, suffix=""):
    return "—" if v is None else f"{v:+,.{digits}f}{suffix}"

def _signed_cls(v):
    return "s6-dt-neg" if (v is not None and v < 0) else ("s6-dt-pos" if (v is not None and v > 0) else "s6-dt-0")

def _signed(v, digits=0, suffix=""):
    if v is None:
        return "—"
    return f"<span class='s6-dt {_signed_cls(v)}'>{_num(v, digits, suffix)}</span>"
```

### 2.7 流量 4 周均与同比

**规则**

- `4 周均` = 流量序列最近 4 个观测的均值（§2.3 的 `_mean4`）。
- `同比 = 100 × (4 周均 − 去年同窗 4 周均) ÷ 去年同窗 4 周均`。
- 「去年同窗」截止观测 = 序列中日期与 `cur − 364 天` 相差 ≤ 16 天的观测里最接近的那个；取其之前的 4 个观测求均值。找不到则不出数。
- **配色按价格含义，不按数值符号**（与库存「去库绿·利多 / 累库红·利空」同一语义）：需求侧（`demand`：原油出口、汽油/馏分油表观消费）同比**增长为利多→绿**、下降为利空→红；供给侧（`supply`：原油产量）增长为利空→红、下降为利多→绿；0 或不出数为灰。炼厂开工率行另给「周环比」（= §2.6 的本周 Δ，单位 pp，不着色）与 5 年同周分位（§2.4）。

**源码**

```python
def _yoy4(series, end):
    """近 4 周均值 vs 去年同窗（52 周前截止）4 周均值的同比 %。"""
    cur = _mean4(series, end)
    ed = _date.fromisoformat(end)
    cands = [d for d, _v in series if abs((_date.fromisoformat(d) - (ed - _td(days=364))).days) <= 16]
    base_end = min(cands, key=lambda d: abs((_date.fromisoformat(d) - (ed - _td(days=364))).days)) if cands else None
    base = _mean4(series, base_end) if base_end else None
    return (100.0 * (cur - base) / base) if (cur is not None and base) else None

def _flow_cls(yoy, side):
    """流量同比配色按价格含义(与库存「去库绿·利多 / 累库红·利空」同一语义),不按数值符号:
    需求侧(demand:出口/表观消费)增长=利多→绿、下降=利空→红;供给侧(supply:原油产量)增长=利空→红、下降=利多→绿。"""
    if yoy is None or yoy == 0:
        return "s6-dt-0"
    bull = (yoy > 0) if side == "demand" else (yoy < 0)
    return "s6-dt-bull" if bull else "s6-dt-bear"

def _render_flows(weekly):
    out = ["<h3>② 炼厂抢货与实体流动晴雨表</h3>",
           "<table><tr><th>指标</th><th>最新周</th><th>最新值</th><th>4 周均</th><th>同比(4 周均)</th><th>读法</th></tr>"]
    meta = {}
    u = weekly.get("WPULEUS3")
    if u:
        wk, cur = u[-1]
        cd = _date.fromisoformat(wk)
        d1 = _delta(u, cd, 7)
        pct = seasonal_pct(u, wk)
        out.append(
            f"<tr><td>炼厂开工率</td><td class='note'>{_esc(wk)}</td><td><b>{cur:.1f}%</b></td>"
            f"<td class='note'>周环比 {_num(d1, 1, 'pp')}</td><td>{'—' if pct is None else f'分位 {pct:.0f}%'}</td>"
            "<td class='note'>&gt;90% = 炼厂抢货(与原油投入、可用天数并读);急降多为检修/飓风</td></tr>")
        meta["refinery_util_pct"] = cur
    for sid, name, side, note in (
        ("WCRFPUS2", "美国原油产量", "supply", "页岩油边际供给;创新高 = 压制油价、支撑出口"),
        ("WCREXUS2", "美国原油出口", "demand", "出口放大 = 原油轮吨海里需求(直连 §一 BDTI/VLCC)"),
        ("WGFUPUS2", "汽油表观消费", "demand", "出行需求锚(汽油可用天数分母)"),
        ("WDIUPUS2", "馏分油表观消费", "demand", "工业与货运真实景气(柴油可用天数分母)"),
    ):
        s = weekly.get(sid)
        if not s:
            continue
        wk, cur = s[-1]
        m4 = _mean4(s, wk)
        yoy = _yoy4(s, wk)
        cls = _flow_cls(yoy, side)
        out.append(
            f"<tr><td>{name}</td><td class='note'>{_esc(wk)}</td><td>{cur / 1000.0:,.2f} 百万桶/日</td>"
            f"<td>{'—' if m4 is None else f'{m4 / 1000.0:,.2f}'} 百万桶/日</td>"
            f"<td><span class='{cls}'>{_num(yoy, 1, '%')}</span></td><td class='note'>{note}</td></tr>")
        meta[sid] = {"week": wk, "yoy4": yoy}
    out.append("</table><p class='note'>流量类单位为千桶/日(MBBL/D)，展示换算为百万桶/日；"
               "同比=近 4 周均值 vs 去年同窗 4 周均值(双端平滑，免疫单周扰动)。"
               "同比配色按<b>价格含义</b>(与库存「去库绿·利多 / 累库红·利空」同一语义,而非数值符号):"
               "<span class='s6-dt-bull'>需求侧(出口/表观消费)增长=利多·绿</span>、"
               "<span class='s6-dt-bear'>下降=利空·红</span>;"
               "<span class='s6-dt-bear'>供给侧(原油产量)增长=利空·红</span>、"
               "<span class='s6-dt-bull'>下降=利多·绿</span>。</p>")
    return "".join(out), meta
```

### 2.8 库存矩阵行：换算、取整、微柱与迷你走势

**规则**

- 迷你走势：取最近 **40 个观测**画折线（`_spark_line`，100×24，线色随告警分级，末端加点）。观测 < 4 个不画。
- 累计变化微柱：`满宽基准 = |当前库存| × 10%`（石油）或 `× 20%`（天然气）；`柱宽% = min(|Δ4| ÷ 满宽基准 × 48, 48)`。Δ4 < 0 柱子从中线向**左**（绿），Δ4 > 0 向**右**（红），Δ4 = 0 无柱。满宽基准是**展示常数**，无统计含义。
- 该序列无数据时整行显示 6 个「—」。

**源码**

```python
def _render_stock_row(weekly, sid, name, flow_sid, kind, badge):
    na = "<td class='s6-na'>—</td>"
    head = f"<tr><td class='s6-cty'>{_esc(name)}<span class='s6-badge'>{_esc(badge)}</span></td>"
    s = weekly.get(sid)
    if not s:
        return head + na * 6 + "</tr>", {}
    wk, cur = s[-1]
    cur_d = _date.fromisoformat(wk)
    pct = seasonal_pct(s, wk)
    lit = _lit(pct)
    is_oil = kind == "oil"
    # 展示单位：石油类库存 千桶→亿桶(÷1e5)、Δ 千桶→万桶(÷10)；天然气保持 Bcf
    lvl, lvl_unit = (cur / 1e5, "亿桶") if is_oil else (cur, "Bcf")
    d_unit, d_div = ("万桶", 10.0) if is_oil else ("Bcf", 1.0)
    d1 = _delta(s, cur_d, 7)
    d4 = _delta(s, cur_d, 28)
    days = lag = flow_as_of = None
    if flow_sid and weekly.get(flow_sid):
        days = days_of_supply(s, weekly[flow_sid])[1]
        lag = flow_lag_days(weekly[flow_sid], wk)
        flow_as_of = next((d for d, _v in reversed(weekly[flow_sid]) if d <= wk), None)
    # 分母(流量)未覆盖到库存周:4 周均会静默取到更早窗口,必须在格内明示滞后而不是照常展示
    lag_note = (f"<div class='s6-dt s6-dt-pos' style='text-align:left'>分母滞后 {lag / 7:.0f} 周</div>"
                if (days is not None and lag is not None and lag > 3) else "")
    spark = ""
    if len(s) >= 4:
        col = ("#dc2626" if lit == "red" else "#d97706" if lit == "org"
               else "#16a34a" if lit == "grn" else "#64748b")
        spark = f"<div class='s6-spark'>{_spark_line([v for _d, v in s[-40:]], w=100, h=24, stroke=col, dot=True)}</div>"
    ptg = (f"<span class='s6-ptg{f' s6-ptg-{lit}' if lit else ''}'>分位 {pct:.0f}%</span>"
           if pct is not None else "")
    bar = ""
    if d4 is not None and d4 != 0:
        width = min(abs(d4) / max(abs(cur) * (0.10 if is_oil else 0.20), 1e-9) * 48.0, 48.0)
        bar = f"<div class='{'s6-bar-neg' if d4 < 0 else 's6-bar-pos'}' style='width:{width:.0f}%'></div>"
    lvl_txt = f"{lvl:,.2f}" if is_oil else f"{lvl:,.0f}"
    lit_cls = f" s6-cell-{lit}" if lit else ""
    cells = (
        f"<td class='s6-cell{lit_cls}'>"
        f"<div class='s6-top'><span class='s6-val'>{lvl_txt}</span><span class='s6-unit'>{lvl_unit}</span></div>"
        f"<div class='s6-dt' style='text-align:left'>至 {_esc(wk[5:])}</div></td>"
        + (f"<td class='s6-cell'><div class='s6-top'><span class='s6-val'>{days:.1f}</span>"
           f"<span class='s6-unit'>天</span></div>{lag_note}</td>" if days is not None else na)
        + f"<td class='s6-cell'>{ptg}{spark}</td>"
        + (f"<td class='s6-cell'>{_signed(d1 / d_div, 0, f' {d_unit}')}</td>" if d1 is not None else na)
        + (f"<td class='s6-cell'><div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div>{bar}</div>"
           f"{_signed(d4 / d_div, 0, f' {d_unit}')}</div></td>" if d4 is not None else na)
        + f"<td class='s6-cell'>{_status_text(pct)}</td>"
    )
    return head + cells + "</tr>", {"week": wk, "pct": pct, "days": days, "lag": lag, "flow_as_of": flow_as_of,
                                    "d1": d1 / d_div if d1 is not None else None}

def _render_matrix(weekly):
    rows = ["<div class='s6-wrap'><table class='s6'><tr><th style='width:150px'>品种</th><th>最新库存</th>"
            "<th>可用天数</th><th>5 年同周分位</th><th>本周 Δ</th><th>近 4 周累计 Δ</th><th>状态</th></tr>"]
    meta = {}
    for sid, name, flow_sid, kind, badge in _STOCK_ROWS:
        tr, info = _render_stock_row(weekly, sid, name, flow_sid, kind, badge)
        rows.append(tr)
        meta[sid] = info
    rows.append("</table></div>")
    return "".join(rows), meta
```

`console_ui.py:_spark_line`：

```python
def _spark_line(vals, w=48, h=20, stroke="#0284c7", dot=False):
    """通用迷你折线 SVG（§五 FGIS 装船与 §六 世界行走势共用）。"""
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    span = max(hi - lo, 1e-6)
    pad_x = 0.0 if dot else 2.0
    pad_y = 3.0 if dot else 2.0
    pts = " ".join(
        f"{pad_x + i * (w - 2 * pad_x) / (len(vals) - 1):.1f},"
        f"{h - pad_y - (v - lo) / span * (h - 2 * pad_y):.1f}"
        for i, v in enumerate(vals))
    tail = ""
    if dot:
        ly = h - pad_y - (vals[-1] - lo) / span * (h - 2 * pad_y)
        tail = f"<circle cx='{w}' cy='{ly:.1f}' r='2.4' fill='{stroke}'/>"
    dims = "" if dot else f" width='{w}' height='{h}'"
    return (f"<svg{dims} viewBox='0 0 {w} {h}'>"
            f"<polyline fill='none' stroke='{stroke}' stroke-width='{'1.6' if dot else '1.8'}' "
            f"points='{pts}'/>{tail}</svg>")
```

### 2.9 STEO 全球供需平衡表

**规则**

- 聚合列 = **当季及之前 3 个季度**（每季 3 个日历月）+ **当年**（12 个月）+ **次年**（12 个月），共 6 列；「当」以**渲染当天**为准。
- 产量 / 消费 = 该列各月的算术平均，但**须该列月份齐全**（季度 3 个月、年度 12 个月）才出数；`隐含供需差 = 产量 − 消费`。缺月则三格均为 —（缺月均值有偏，宁可留空）。
- OECD 商业库存 = 该列**最后一个月**的值（期末口径，严格取期末月）；期末月缺失则为 —。
- STEO 期号须为严格 `YYYY-MM`（月份 01–12），否则该行不入渲染（`_iso_month`，不截断、不补救）。
- 「预测」标注：该列**首月 ≥ 最新快照月**（无快照则 ≥ 当月）时标注。
- **自检不变量**：同一年四个季度等长、月份不重叠不遗漏，所以**四个季度均值再平均 = 年度均值**（产量、消费、隐含差皆然）。

**源码**

```python
def _avg_over(perm, periods):
    """期均值:须该期月份齐全(季度 3 个月 / 年度 12 个月)才出数——缺月时的均值有偏,宁可留空。"""
    vals = [perm[p] for p in periods if p in perm]
    return sum(vals) / len(vals) if len(vals) == len(periods) else None

def _steo_periods(steo, snaps, today):
    """聚合期：最近 4 个季度(含当季) + 当年 + 次年；标注预测期(期首月 ≥ 最新快照月)。"""
    fc_from = (snaps[-1] if snaps else today.isoformat())[:7]
    y, m = today.year, today.month
    q0 = (m - 1) // 3                                   # 当季序号
    periods = []
    for k in (3, 2, 1, 0):
        qy, q = y + (q0 - k) // 4, (q0 - k) % 4
        periods.append((f"{qy}Q{q + 1}", _quarter_months(qy, q)))
    for yy in (y, y + 1):
        periods.append((f"{yy} 年", [f"{yy:04d}-{i:02d}" for i in range(1, 13)]))
    prod, cons, oecd = steo.get("PAPR_WORLD", {}), steo.get("PATC_WORLD", {}), steo.get("PASC_OECD_T3", {})
    cols = []
    for label, months in periods:
        p, c = _avg_over(prod, months), _avg_over(cons, months)
        cols.append({"label": label, "months": months, "prod": p, "cons": c,
                     "bal": (p - c) if (p is not None and c is not None) else None,
                     "oecd": oecd.get(months[-1]),          # 期末口径:严格取该期最后一个月,缺月不出数
                     "forecast": months[0] >= fc_from})
    return cols
```

### 2.10 STEO 修订考古

**规则**

- `s1` = 最新快照；`s0` = 早于 `s1` 的快照中**最新的一个与 `s1` 月份不同**者。没有 `s0` 时输出「待命」提示，不出表。
- 对「当年」「次年」两个年份分别计算：每份快照内该年的产量均值、消费均值、`隐含差 = 产量均值 − 消费均值`，**须凑满 12 个月**才出数（否则为 —）；修订量 = `s1 值 − s0 值`。
- 解读：`隐含差修订 < −0.05` → ⚠️ 缺口收紧；`> +0.05` → ⚠️ 过剩扩大；否则「基本持平」；隐含差修订因月份不齐无法计算时显示「—(年度月份不齐)」而不是「基本持平」。单元格 `|修订| < 0.005` 时显示「持平」，否则带符号 2 位小数。

**源码**

```python
def _render_steo(c, steo, snaps, today):
    out = ["<h3>③ EIA STEO 全球液体燃料供需平衡与修订考古</h3>"]
    meta = {"steo_latest_snapshot": snaps[-1] if snaps else None}
    cols = _steo_periods(steo, snaps, today)

    def _cell(v, digits=2, suffix="", *, bal=False):
        if v is None:
            return "<td>—</td>"
        if bal:
            cls = "s6-dt-neg" if v < 0 else ("s6-dt-pos" if v > 0 else "s6-dt-0")
            return f"<td><span class='{cls}' style='min-width:0'>{v:+.{digits}f}{suffix}</span></td>"
        return f"<td>{v:,.{digits}f}{suffix}</td>"

    head = "<tr><th>百万桶/日</th>" + "".join(
        f"<th>{_esc(col['label'])}{'<br><span class=\'note\'>预测</span>' if col['forecast'] else ''}</th>"
        for col in cols) + "</tr>"
    body = (
        "<tr><td>全球液态燃料产量</td>" + "".join(_cell(col["prod"]) for col in cols) + "</tr>"
        "<tr><td>全球液态燃料消费</td>" + "".join(_cell(col["cons"]) for col in cols) + "</tr>"
        "<tr><td><b>隐含供需差(产−需)</b></td>" + "".join(_cell(col["bal"], 2, "", bal=True) for col in cols) + "</tr>"
        "<tr><td>OECD 商业库存(期末,百万桶)</td>" + "".join(_cell(col["oecd"], 0) for col in cols) + "</tr>"
    )
    out.append(
        f"<table>{head}{body}</table><p class='note'>隐含供需差 = 产量 − 消费(百万桶/日):"
        "<span class='s6-dt-neg'>负值=全球去库·利多</span> / <span class='s6-dt-pos'>正值=全球累库·利空</span>;"
        "季度与年度为月度均值(月份齐全才出数,缺月留空)。STEO 自最新快照月起为预测值，历史月含 EIA 模型估算。</p>")
    this_year, next_year = today.year, today.year + 1
    meta["steo_global_balance_mmbd"] = {
        col["label"]: (round(col["bal"], 3) if col["bal"] is not None else None)
        for col in cols if col["label"].endswith(" 年") and col["label"][:4] in (str(this_year), str(next_year))
    }

    # 修订考古：最近两期不同月份的快照
    out.append("<h3>STEO 修订考古:本期快照较上一期改了什么</h3>")
    s1 = snaps[-1] if snaps else None
    s0 = next((s for s in reversed(snaps[:-1]) if s[:7] != s1[:7]), None) if s1 else None
    if not s1 or not s0:
        out.append(
            f"<p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照 {len(snaps)} 份"
            + (f"({_esc(snaps[0])}→{_esc(snaps[-1])})" if snaps else "")
            + "，尚无跨月基线可比;STEO 每月发布后首个采集日自动追加当日快照，自第二份(跨月)起本表自动出现。</p>")
        return "".join(out), meta

    try:
        series_map = {}
        for sid, snap, p, v in c.execute(
                "SELECT series_id, snapshot_date, period, value FROM eia_steo_vintage "
                "WHERE snapshot_date IN (?, ?) AND value IS NOT NULL", (s0, s1)):
            pm = _iso_month(p)
            if pm:
                series_map.setdefault((str(sid), str(snap), pm[:4]), []).append(float(v))
    except Exception:  # noqa: BLE001
        series_map = {}

    def _avg(sid, snap, yy):
        vals = series_map.get((sid, snap, yy)) or []
        return sum(vals) / len(vals) if len(vals) == 12 else None    # 年度均值须凑满 12 个月

    def _bal(sid_p, sid_c, snap, yy):
        p, c_ = _avg(sid_p, snap, yy), _avg(sid_c, snap, yy)
        return (p - c_) if (p is not None and c_ is not None) else None

    rv_rows = ["<table><tr><th>年份</th><th>全球产量修订</th><th>全球消费修订</th><th>隐含供需差修订</th><th>解读</th></tr>"]
    for yy in (str(this_year), str(next_year)):
        dp = _diff(_avg("PAPR_WORLD", s1, yy), _avg("PAPR_WORLD", s0, yy))
        dc = _diff(_avg("PATC_WORLD", s1, yy), _avg("PATC_WORLD", s0, yy))
        db = _diff(_bal("PAPR_WORLD", "PATC_WORLD", s1, yy), _bal("PAPR_WORLD", "PATC_WORLD", s0, yy))
        note = ("—(年度月份不齐)" if db is None else
                "⚠️ 缺口收紧" if db < -0.05 else
                "⚠️ 过剩扩大" if db > 0.05 else "基本持平")
        rv_rows.append(
            f"<tr><td>{yy} 年</td><td>{_fmt_rev(dp)}</td><td>{_fmt_rev(dc)}</td><td>{_fmt_rev(db)}</td>"
            f"<td class='note'>{note}</td></tr>")
    rv_rows.append("</table>")
    out.append("".join(rv_rows))
    out.append(f"<p class='note'>对比基准:{_esc(s0)} → {_esc(s1)}(单位:百万桶/日;年度=当年 12 个月均值)。</p>")
    return "".join(out), meta

def _diff(a, b):
    return (a - b) if (a is not None and b is not None) else None

def _fmt_rev(v, digits=2):
    if v is None:
        return "—"
    if abs(v) < 10 ** -digits:
        return "持平"
    return f"{v:+.{digits}f}"
```

### 2.11 季节带图（`charts.seasonal_band_chart`）

**规则**

1. 输入为某序列全部 `(日期, 值)`，升序；总点数 `< 4` 直接不画。调用方另要求该序列 **≥ 52 个观测**才调用。
2. 按 **ISO 年**分组；`cur_year` = 最大 ISO 年；历史年 = 落在 `[cur_year − 5, cur_year − 1]` 且有数据的 ISO 年。历史年为空、或今年点数 `< 4`，不画。
3. 横坐标 `x = 观测日 − 该 ISO 年 1 月 1 日` 的天数。
4. 灰带：对历史年中每个出现过的 **ISO 周号**，收集全部点 → `下沿 = min`、`上沿 = max`、`中位 = 中位数`（偶数个取中间两个的平均）、横坐标取这些点 x 的平均。
5. 坐标系：画布 760×270，左边距 10、右边距 100、上边距 44、下边距 22；x 范围 = 今年点 + 去年点 + 灰带点的 x 的 min…max；y 范围 = 今年值 + 去年值 + 灰带上沿/下沿的 min…max，再上下各留 **极差 × 6%**。
6. 纵轴 4 条等分网格线，标签 = `下界 + 极差 × i / 3`（i = 0…3），按 `÷ div` 换算（石油 ÷1e5 得亿桶、保留 2 位；天然气原值、0 位）。
7. 绘制顺序：灰带多边形（上沿正向 + 下沿反向闭合）→ 中位虚线 → 去年细线（≥2 点才画）→ 今年实线 → 末端红点与标注 `值+单位 (月-日)`。
8. 横轴刻度为今年 1–12 月 1 日，标签「N月」。图例：`N 年区间 / N 年中位 / 去年 / 今年`，N = 实际历史年数（≤5）。

**源码**（`runtime/skills/tp-console/charts.py`）

```python
PAD = {"l": 10, "r": 100, "t": 30, "b": 22}

def seasonal_band_chart(rows, title, out_path, *, years=5, unit="", div=1.0, w=W, h=270):
    """周度季节性带图（§九 能源库存时钟）：过去 years 个完整日历年同周 min–max 灰带 + 中位虚线
    + 去年细线 + 今年实线（末端标注最新值）。

    rows: [(YYYY-MM-DD 周五, value)] 任意顺序；按 ISO 周对齐各年（X 轴=ISO 年内日序）。
    div: 刻度换算除数（石油 千桶→亿桶 传 1e5，天然气 Bcf 传 1.0），unit 为换算后单位。
    无完整历史年或今年观测 < 4 点时返回 None（调用方须保证 1:1 引用，避免孤儿 SVG）。
    """
    pts = sorted((d, v) for d, v in rows if v is not None and len(str(d)) == 10)
    if len(pts) < 4:
        return None
    by_year = {}
    for d, v in pts:
        dt = _date.fromisoformat(d)
        iso_y, iso_w, _ = dt.isocalendar()
        by_year.setdefault(iso_y, []).append((dt, iso_w, v))
    cur_year = max(by_year)
    hist_years = [y for y in range(cur_year - years, cur_year) if y in by_year]
    if not hist_years or len(by_year.get(cur_year, [])) < 4:
        return None

    def _fmt_val(v):
        return f"{v / div:,.2f}" if div != 1 else f"{v:,.0f}"

    def _x(dt):
        return (dt - _date(dt.isocalendar()[0], 1, 1)).days

    # 按周号对齐历史年: 每周取 min / max / median 与该周的平均横坐标
    hist = {}
    for y in hist_years:
        for dt, wk, v in by_year[y]:
            hist.setdefault(wk, []).append((_x(dt), v))
    band = []
    for wk in sorted(hist):
        xs, vs = [p[0] for p in hist[wk]], [p[1] for p in hist[wk]]
        srt = sorted(vs)
        band.append((sum(xs) / len(xs), srt[0], srt[-1],
                     (srt[len(srt) // 2] if len(srt) % 2 else (srt[len(srt) // 2 - 1] + srt[len(srt) // 2]) / 2)))

    cur_pts = [(_x(dt), v) for dt, _w, v in by_year[cur_year]]
    last_pts = [(_x(dt), v) for dt, _w, v in by_year.get(cur_year - 1, [])]
    all_v = [v for _x_, v in cur_pts + last_pts] + [b for _x, lo, hi, b in band for b in (lo, hi)]
    x0, x1, ylo, yhi, X, Y = _make_axes([p[0] for p in cur_pts + last_pts] + [b[0] for b in band], all_v,
                                        w=w, h=h, t_pad=44)
    t0 = 44

    def _path(seq):
        return " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in seq)

    parts = _svg_head(title, w=w, h=h, title_fs=13)
    # 图例（灰带 / 中位虚线 / 去年细线 / 今年实线）
    n_hist = min(len(hist_years), years)
    legend = ((f"{n_hist} 年区间", "#e5e7eb", None), (f"{n_hist} 年中位", "#6b7280", "dash"),
              (f"{cur_year - 1}", "#9ca3af", "line"), (f"{cur_year}", "#2563eb", "bold"))
    lx = PAD["l"]
    for lab, col, kind in legend:
        if kind == "dash":
            parts.append(f'<line x1="{lx}" y1="30" x2="{lx + 14}" y2="30" stroke="{col}" stroke-width="1.4" '
                         'stroke-dasharray="4,3"/>')
        elif kind == "line":
            parts.append(f'<line x1="{lx}" y1="30" x2="{lx + 14}" y2="30" stroke="{col}" stroke-width="1"/>')
        elif kind == "bold":
            parts.append(f'<line x1="{lx}" y1="30" x2="{lx + 14}" y2="30" stroke="{col}" stroke-width="2.2"/>')
        else:
            parts.append(f'<rect x="{lx}" y="26" width="14" height="8" fill="{col}"/>')
        parts.append(f'<text x="{lx + 18:.0f}" y="33.5" font-size="11" fill="#374151">{html.escape(lab)}</text>')
        lx += 18 + _text_w(lab, 11, 0.55) + 18
    # 纵轴网格:刻度按 div 换算(石油 亿桶 / 天然气 Bcf),与右端最新值标注同口径
    for i in range(4):
        yv = ylo + (yhi - ylo) * i / 3
        gy = Y(yv)
        parts.append(f'<line x1="{PAD["l"]}" y1="{gy:.1f}" x2="{w - PAD["r"]}" y2="{gy:.1f}" '
                     'stroke="#e5e7eb" stroke-width="1"/>')
        parts.append(f'<text x="{w - PAD["r"] + 6}" y="{gy + 4:.1f}" font-size="10" fill="#6b7280">'
                     f'{_fmt_val(yv)}</text>')
    parts.append(f'<text x="{w - PAD["r"] + 6}" y="{t0 - 3}" font-size="10" fill="#6b7280">'
                 f'{html.escape(unit)}</text>')
    for m in range(1, 13):
        mx = X(_x(_date(cur_year, m, 1)))
        parts.append(f'<line x1="{mx:.1f}" y1="{t0}" x2="{mx:.1f}" y2="{h - PAD["b"]}" '
                     'stroke="#f3f4f6" stroke-width="1"/>')
        parts.append(f'<text x="{mx:.1f}" y="{h - 6}" font-size="10" fill="#9ca3af" '
                     f'text-anchor="middle">{m}月</text>')
    # 灰带（上沿正向 + 下沿反向闭合）
    upper = [(bx, hi) for bx, _lo, hi, _md in band]
    lower = [(bx, lo) for bx, lo, _hi, _md in reversed(band)]
    parts.append(f'<polygon points="{_path(upper + lower)}" fill="#e5e7eb" stroke="none"/>')
    parts.append(f'<polyline points="{_path([(bx, md) for bx, _lo, _hi, md in band])}" fill="none" '
                 'stroke="#6b7280" stroke-width="1.4" stroke-dasharray="4,3"/>')
    if len(last_pts) >= 2:
        parts.append(f'<polyline points="{_path(last_pts)}" fill="none" stroke="#9ca3af" stroke-width="1"/>')
    parts.append(f'<polyline points="{_path(cur_pts)}" fill="none" stroke="#2563eb" stroke-width="2.2"/>')
    lx_, ly_ = X(cur_pts[-1][0]), Y(cur_pts[-1][1])
    last_dt = by_year[cur_year][-1][0]
    parts.append(f'<circle cx="{lx_:.1f}" cy="{ly_:.1f}" r="3.2" fill="#dc2626"/>')
    ty = _dodge(ly_ - 6, _tick_slots(h, t_pad=t0), 10.0, 3.5, t0 + 4, h - PAD["b"] - 2.5)
    parts.append(f'<text x="{lx_ + 6:.1f}" y="{ty:.1f}" font-size="11" fill="#dc2626" font-weight="bold">'
                 f'{_fmt_val(cur_pts[-1][1])}{html.escape(unit)} ({last_dt.strftime("%m-%d")})</text>')
    return _write_svg(parts, out_path)
```

### 2.12 编排、输出隔离与 `summary.json` 的 `energy` 块

**规则**

- 进入本节先删除图表目录下遗留的 `eia_*.svg`；空库（周报与 STEO 都为空）只输出标题 + 一行待采集提示，不出表、不出图。
- 三张图仅在对应序列 ≥ 52 个观测时生成，生成后**立即**在页面引用（文件与引用 1:1）；否则只出图注「数据不足 52 周,未绘图」。
- `reality_console.py:build()` 用独立 `try/except` 包裹本节：异常时降级为提示行并删除全部 `eia_*.svg`，不影响其余章节。
- `meta` 键：`weekly_as_of`（全部周报最新日期）、`crude_ex_spr_days`、`crude_pct_5y`、`distillate_pct_5y`、`natgas_pct_5y`、`crude_ex_spr_flow_as_of`（原油可用天数分母的截止日）、`refinery_util_pct`、`crude_exports_yoy4_pct`、`steo_latest_snapshot`、`steo_global_balance_mmbd`（当年/次年隐含差，保留 3 位）。
- `summary.json`：`meta` 非空时写 `energy` 块并置 `sections_status.energy_rendered = true`；否则不写 `energy`、该标志为 `false`。

**源码**

```python
TITLE = "九、全球能源供需与库存时钟"

_MIN_CHART_WEEKS = 52

_CHARTS = (
    ("WCESTUS1", "eia_crude_5y.svg", "美国商业原油库存(剔 SPR)· 5 年季节带", "亿桶", 1e5),
    ("WDISTUS1", "eia_distillate_5y.svg", "美国馏分油(柴油)库存 · 5 年季节带", "亿桶", 1e5),
    ("NW2_EPG0_SWO_R48_BCF", "eia_natgas_5y.svg", "Lower 48 地下工作天然气库存 · 5 年季节带", "Bcf", 1.0),
)

_STOCK_ROWS = (
    ("WCESTUS1", "商业原油(剔 SPR)", "WCRRIUS2", "oil", "可贸易缓冲"),
    ("WGTSTUS1", "车用汽油", "WGFUPUS2", "oil", "出行消费"),
    ("WDISTUS1", "馏分油(柴油)", "WDIUPUS2", "oil", "工业货运景气"),
    ("W_EPC0_SAX_YCUOK_MBBL", "库欣(WTI 交割地)", None, "oil", "交割逼仓前瞻"),
    ("NW2_EPG0_SWO_R48_BCF", "天然气储库(Lower 48)", None, "gas", "季节性最强"),
)

def render_energy(conn, cfg, charts_dir=None):
    """§九 入口：返回 (html_fragments, meta)。空表时返回紧凑待采集提示且不产任何 SVG。"""
    c = conn.cursor()
    charts_root = Path(charts_dir) if charts_dir is not None else charts.CHARTS_DIR
    # 清理上一轮遗留的本节图表，保证「有文件必有引用」
    if charts_root.exists():
        for p in charts_root.glob("eia_*.svg"):
            try:
                p.unlink()
            except OSError:
                pass
    weekly = _load_weekly(c)
    steo = _load_steo(c)
    snaps = _snapshot_dates(c)
    if not weekly and not steo:
        return [f"<h2 id='energy'>{_esc(TITLE)}</h2>",
                "<p class='note'>⏳ EIA 能源周报与 STEO 尚未采集:配置 EIA_API_KEY 后由 eia 采集器回填"
                "(docker compose run --rm --no-deps skill-runner python3 main.py run eia --backfill)。</p>"], {}
    today = _date.today()
    wk_all = [d for s in weekly.values() for d, _v in s]
    steo_all = [p for s in steo.values() for p in s]
    H = [
        f"<h2 id='energy'>{_esc(TITLE)}</h2>",
        "<p class='note'>数据来源:美国能源信息署(EIA) Open Data API v2——周度石油周报 WPSR / 天然气储存周报 + 月度短期能源展望 STEO。</p>",
        "<p class='note'>数据窗口:周报 " + (_esc(min(wk_all)) + " 至 " + (_esc(max(wk_all))) if wk_all else "—")
        + ";STEO " + (_esc(min(steo_all)) + " 至 " + _esc(max(steo_all)) if steo_all else "—") + "(含预测期)。</p>",
    ]
    meta = {}
    if weekly:
        H.append("<h3>① 能源周度库存时钟</h3>")
        mtx, minfo = _render_matrix(weekly)
        H.append(mtx)
        H.append(
            "<p class='note'>格内:主数=期末库存(石油类 千桶→亿桶;天然气 Bcf);「可用天数」=库存 ÷ 近 4 周均流量"
            "(千桶 ÷ 千桶/日 = 天,渲染时现算不落库);「分位%」=过去 5 个完整 ISO 年同周(±1 周,跨年环绕)历史分位;"
            "红/橙格=低库存告警(≤15%/≤35%),浅绿格=高库存宽松(≥80%);微柱=近 4 周累计变化"
            "(左<b>绿</b>=去库·利多/右<b>红</b>=累库·利空,与 §六 颜色语义一致);"
            "「分母滞后 n 周」=该品种的流量序列未覆盖到库存周,可用天数按更早的 4 周均流量估算。</p>")
        last_wk = max(wk_all)
        meta.update({
            "weekly_as_of": last_wk,
            "crude_ex_spr_days": minfo["WCESTUS1"].get("days"),
            "crude_ex_spr_flow_as_of": minfo["WCESTUS1"].get("flow_as_of"),
            "crude_pct_5y": minfo["WCESTUS1"].get("pct"),
            "distillate_pct_5y": minfo["WDISTUS1"].get("pct"),
            "natgas_pct_5y": minfo["NW2_EPG0_SWO_R48_BCF"].get("pct"),
        })
        flow_html, fmeta = _render_flows(weekly)
        meta["refinery_util_pct"] = fmeta.get("refinery_util_pct")
        meta["crude_exports_yoy4_pct"] = (fmeta.get("WCREXUS2") or {}).get("yoy4")
        # 季节带图：仅 ≥52 周时生成，生成即引用（1:1）
        charts_root.mkdir(parents=True, exist_ok=True)
        figs = []
        for sid, fname, title, unit, div in _CHARTS:
            s = weekly.get(sid) or []
            note = "灰带=过去 5 年同周区间;虚线=5 年中位;细线=去年;实线=今年"
            if len(s) >= _MIN_CHART_WEEKS:
                p = charts.seasonal_band_chart(s, title, charts_root / fname, unit=unit, div=div)
            else:
                p = None
            if p is not None:
                figs.append(
                    f"<figure><img src='charts/{_esc(p.name)}' loading='lazy' alt='{_esc(title)}'>"
                    f"<figcaption><b>{_esc(title)}</b><br><span class='note'>{note}(单位:{_esc(unit)})</span></figcaption></figure>")
            else:
                figs.append(
                    f"<figure><figcaption><b>{_esc(title)}</b><br>"
                    f"<span class='note'>{note}(数据不足 {_MIN_CHART_WEEKS} 周,未绘图)</span></figcaption></figure>")
        H.extend(figs)
        H.append(flow_html)
    if steo:
        steo_html, smeta = _render_steo(c, steo, snaps, today)
        H.append(steo_html)
        meta.update(smeta)
    return H, meta
```

### 2.13 §十 发布状态中的 EIA 两行

**规则**

- **周报行**：应到周 = 满足「周五 `f` 且 `f + 6 天 ≤ 今日」的最新一个周五（石油周三 10:30 ET、天然气周四 10:30 ET 发布，UTC 次日晨跑起可见）。最新 `week_end ≥ 应到周` → ✅ 已更新；`≥ 应到周 − 7 天` → ⏳ 待发布/待采集；更早 → ⚠️ 滞后(查采集)；无数据 → ⚠️ 无数据。
- **STEO 行**：可见日 = `config.json:steo_release_dates` 中各发布日 + 1 天；`avail` = 不晚于今日的最大可见日。有快照且 `快照日 ≥ avail` → ✅ 已更新；否则 `今日 − avail ≤ 2 天` → ⏳ STEO 发布窗,待采集；再否则 ⚠️ 滞后(查采集)。无快照时：`今日 − avail ≤ 2 天` → ⏳ 发布窗；`avail` 已过更久 → ⚠️ 无数据；尚无到期发布 → ⏳ 待发布。

**源码**（嵌套于 `sections/signals.py:_render_freshness_clock`）

```python
def _eia_weekly_stat(actual):
        """周报以周五为数据截止日:石油周三/天然气周四 10:30 ET 发布,UTC 次日晨跑起可见——
        预期截止周 = 最新一个「周五 + 6 天 ≤ 今日」。"""
        a = _d9(actual)
        if a is None:
            return "⚠️ 无数据"
        d = today - _td(days=6)
        exp = d - _td(days=(d.weekday() - 4) % 7)
        return ("✅ 已更新" if a >= exp else
                "⏳ 待发布/待采集(石油周四、天然气周五 UTC 晨跑可见)" if a >= exp - _td(days=7) else "⚠️ 滞后(查采集)")

def _steo_stat(actual):
        """STEO 月度发布(日历取 config steo_release_dates):发布次日 UTC 晨跑起可见,0-2 天窗内未落快照属等待。"""
        avails = []
        for raw in (cfg or {}).get("steo_release_dates") or []:
            try:
                avails.append(_date.fromisoformat(str(raw)[:10]) + _td(days=1))
            except ValueError:
                continue
        avail = max((d for d in avails if d <= today), default=None)
        a = _d9(actual)
        if a is None:
            return "⏳ STEO 发布窗,待采集" if (avail and (today - avail).days <= 2) else ("⚠️ 无数据" if avail else "⏳ 待发布")
        if avail is None or a >= avail:
            return "✅ 已更新"
        return "⏳ STEO 发布窗,待采集" if (today - avail).days <= 2 else "⚠️ 滞后(查采集)"
```

## 3. 本次渲染的输入（重算所需子集）

以下子集由与渲染相同的取数函数从本地库抽出；想做全量核对可用 §3.5 的 CSV。

### 3.1 各序列最近 8 个观测（`周截止日 : 值`，原始单位）

覆盖：最新值、4 周均、本周 Δ、近 4 周累计 Δ。

```text
WCESTUS1                 [  MBBL]  2026-10-23:410625  2026-10-30:409760  2026-11-06:414417  2026-11-13:417797  2026-11-20:418906  2026-11-27:422194  2026-12-04:424555  2026-12-11:422481
WGTSTUS1                 [  MBBL]  2026-10-23:209180  2026-10-30:208958  2026-11-06:210757  2026-11-13:215949  2026-11-20:217682  2026-11-27:218820  2026-12-04:223235  2026-12-11:226344
WDISTUS1                 [  MBBL]  2026-10-23:102824  2026-10-30:99259  2026-11-06:103330  2026-11-13:104901  2026-11-20:105616  2026-11-27:106809  2026-12-04:112703  2026-12-11:113340
W_EPC0_SAX_YCUOK_MBBL    [  MBBL]  2026-10-23:26970  2026-10-30:27250  2026-11-06:27356  2026-11-13:26147  2026-11-20:25613  2026-11-27:25023  2026-12-04:24491  2026-12-11:24234
NW2_EPG0_SWO_R48_BCF     [   BCF]  2026-10-23:3724  2026-10-30:3801  2026-11-06:3862  2026-11-13:3882  2026-11-20:3858  2026-11-27:3834  2026-12-04:3811  2026-12-11:3756
WCRRIUS2                 [MBBL/D]  2026-10-23:16526  2026-10-30:16725  2026-11-06:17047  2026-11-13:16918  2026-11-20:17346  2026-11-27:17405  2026-12-04:17442  2026-12-11:17170
WPULEUS3                 [     %]  2026-10-23:92.8  2026-10-30:94.5  2026-11-06:95.2  2026-11-13:95.7  2026-11-20:97.5  2026-11-27:97.8  2026-12-04:97.7  2026-12-11:96.9
WCRFPUS2                 [MBBL/D]  2026-10-23:13992  2026-10-30:14003  2026-11-06:14013  2026-11-13:14032  2026-11-20:14065  2026-11-27:14088  2026-12-04:14215  2026-12-11:14202
WCREXUS2                 [MBBL/D]  2026-10-23:4854  2026-10-30:3675  2026-11-06:3455  2026-11-13:4488  2026-11-20:3269  2026-11-27:3722  2026-12-04:3538  2026-12-11:4284
WGFUPUS2                 [MBBL/D]  2026-10-23:8358  2026-10-30:8808  2026-11-06:8767  2026-11-13:8790  2026-11-20:8714  2026-11-27:8655  2026-12-04:8559  2026-12-11:8457
WDIUPUS2                 [MBBL/D]  2026-10-23:4207  2026-10-30:4439  2026-11-06:3411  2026-11-13:3785  2026-11-20:3917  2026-11-27:4151  2026-12-04:3152  2026-12-11:3809
```

### 3.2 同比所需的「去年同窗」观测（4 条流量序列）

```text
WCRFPUS2  目标日 = 2026-12-11 − 364 天
  今年窗 4 个: 2026-11-20:14065  2026-11-27:14088  2026-12-04:14215  2026-12-11:14202
  去年窗截止观测: 2025-12-12（距目标日 0 天）
  去年窗 4 个: 2025-11-21:13814  2025-11-28:13815  2025-12-05:13853  2025-12-12:13843
WCREXUS2  目标日 = 2026-12-11 − 364 天
  今年窗 4 个: 2026-11-20:3269  2026-11-27:3722  2026-12-04:3538  2026-12-11:4284
  去年窗截止观测: 2025-12-12（距目标日 0 天）
  去年窗 4 个: 2025-11-21:3598  2025-11-28:3613  2025-12-05:4009  2025-12-12:4664
WGFUPUS2  目标日 = 2026-12-11 − 364 天
  今年窗 4 个: 2026-11-20:8714  2026-11-27:8655  2026-12-04:8559  2026-12-11:8457
  去年窗截止观测: 2025-12-12（距目标日 0 天）
  去年窗 4 个: 2025-11-21:8726  2025-11-28:8326  2025-12-05:8456  2025-12-12:9078
WDIUPUS2  目标日 = 2026-12-11 − 364 天
  今年窗 4 个: 2026-11-20:3917  2026-11-27:4151  2026-12-04:3152  2026-12-11:3809
  去年窗截止观测: 2025-12-12（距目标日 0 天）
  去年窗 4 个: 2025-11-21:3362  2025-11-28:3430  2025-12-05:4158  2025-12-12:3786
```

### 3.3 5 年同周历史池（出分位的 6 个序列）

```text
WCESTUS1  当前 2026-12-11 (ISO 周 50) = 422481   历史池 n = 15，≤ 当前值 6 个
    2021-12-10  ISO 2021-W49  428286
    2021-12-17  ISO 2021-W50  423571
    2021-12-24  ISO 2021-W51  419995
    2022-12-09  ISO 2022-W49  424129
    2022-12-16  ISO 2022-W50  418234
    2022-12-23  ISO 2022-W51  418952
    2023-12-08  ISO 2023-W49  440773
    2023-12-15  ISO 2023-W50  443682
    2023-12-22  ISO 2023-W51  436568
    2024-12-06  ISO 2024-W49  421950
    2024-12-13  ISO 2024-W50  421016
    2024-12-20  ISO 2024-W51  416779
    2025-12-05  ISO 2025-W49  425691
    2025-12-12  ISO 2025-W50  424417
    2025-12-19  ISO 2025-W51  424822
WGTSTUS1  当前 2026-12-11 (ISO 周 50) = 226344   历史池 n = 15，≤ 当前值 13 个
    2021-12-10  ISO 2021-W49  218585
    2021-12-17  ISO 2021-W50  224118
    2021-12-24  ISO 2021-W51  222659
    2022-12-09  ISO 2022-W49  223583
    2022-12-16  ISO 2022-W50  226113
    2022-12-23  ISO 2022-W51  223008
    2023-12-08  ISO 2023-W49  224013
    2023-12-15  ISO 2023-W50  226723
    2023-12-22  ISO 2023-W51  226054
    2024-12-06  ISO 2024-W49  219689
    2024-12-13  ISO 2024-W50  222037
    2024-12-20  ISO 2024-W51  223667
    2025-12-05  ISO 2025-W49  220819
    2025-12-12  ISO 2025-W50  225627
    2025-12-19  ISO 2025-W51  228489
WDISTUS1  当前 2026-12-11 (ISO 周 50) = 113340   历史池 n = 15，≤ 当前值 0 个
    2021-12-10  ISO 2021-W49  123758
    2021-12-17  ISO 2021-W50  124154
    2021-12-24  ISO 2021-W51  122428
    2022-12-09  ISO 2022-W49  120171
    2022-12-16  ISO 2022-W50  119929
    2022-12-23  ISO 2022-W51  120212
    2023-12-08  ISO 2023-W49  113539
    2023-12-15  ISO 2023-W50  115024
    2023-12-22  ISO 2023-W51  115765
    2024-12-06  ISO 2024-W49  121335
    2024-12-13  ISO 2024-W50  118155
    2024-12-20  ISO 2024-W51  116461
    2025-12-05  ISO 2025-W49  116788
    2025-12-12  ISO 2025-W50  118500
    2025-12-19  ISO 2025-W51  118702
W_EPC0_SAX_YCUOK_MBBL  当前 2026-12-11 (ISO 周 50) = 24234   历史池 n = 15，≤ 当前值 6 个
    2021-12-10  ISO 2021-W49  32211
    2021-12-17  ISO 2021-W50  33674
    2021-12-24  ISO 2021-W51  34729
    2022-12-09  ISO 2022-W49  24368
    2022-12-16  ISO 2022-W50  25221
    2022-12-23  ISO 2022-W51  25026
    2023-12-08  ISO 2023-W49  30779
    2023-12-15  ISO 2023-W50  32465
    2023-12-22  ISO 2023-W51  33973
    2024-12-06  ISO 2024-W49  22894
    2024-12-13  ISO 2024-W50  23002
    2024-12-20  ISO 2024-W51  22682
    2025-12-05  ISO 2025-W49  21604
    2025-12-12  ISO 2025-W50  20862
    2025-12-19  ISO 2025-W51  21569
NW2_EPG0_SWO_R48_BCF  当前 2026-12-11 (ISO 周 50) = 3756   历史池 n = 15，≤ 当前值 15 个
    2021-12-10  ISO 2021-W49  3417
    2021-12-17  ISO 2021-W50  3362
    2021-12-24  ISO 2021-W51  3226
    2022-12-09  ISO 2022-W49  3412
    2022-12-16  ISO 2022-W50  3325
    2022-12-23  ISO 2022-W51  3112
    2023-12-08  ISO 2023-W49  3664
    2023-12-15  ISO 2023-W50  3577
    2023-12-22  ISO 2023-W51  3490
    2024-12-06  ISO 2024-W49  3747
    2024-12-13  ISO 2024-W50  3622
    2024-12-20  ISO 2024-W51  3529
    2025-12-05  ISO 2025-W49  3735
    2025-12-12  ISO 2025-W50  3569
    2025-12-19  ISO 2025-W51  3401
WPULEUS3  当前 2026-12-11 (ISO 周 50) = 96.9   历史池 n = 15，≤ 当前值 15 个
    2021-12-10  ISO 2021-W49  89.8
    2021-12-17  ISO 2021-W50  89.6
    2021-12-24  ISO 2021-W51  89.7
    2022-12-09  ISO 2022-W49  92.2
    2022-12-16  ISO 2022-W50  90.9
    2022-12-23  ISO 2022-W51  92
    2023-12-08  ISO 2023-W49  90.2
    2023-12-15  ISO 2023-W50  92.4
    2023-12-22  ISO 2023-W51  93.3
    2024-12-06  ISO 2024-W49  92.4
    2024-12-13  ISO 2024-W50  91.8
    2024-12-20  ISO 2024-W51  92.5
    2025-12-05  ISO 2025-W49  94.5
    2025-12-12  ISO 2025-W50  94.8
    2025-12-19  ISO 2025-W51  94.6
```

### 3.4 STEO 月份值（平衡表 6 列所用区间）

| 月份 | PAPR_WORLD 产量 | PATC_WORLD 消费 | PASC_OECD_T3 OECD 库存(期末) |
|---|---|---|---|
| 2026-01 | 106.1898 | 102.2768 | 2802.71 |
| 2026-02 | 108.9137 | 104.3800 | 2824.70 |
| 2026-03 | 96.5962 | 102.0316 | 2798.33 |
| 2026-04 | 95.6819 | 99.5772 | 2747.37 |
| 2026-05 | 94.6178 | 99.0684 | 2757.48 |
| 2026-06 | 99.4160 | 101.8052 | 2734.54 |
| 2026-07 | 101.9057 | 101.7226 | 2772.41 |
| 2026-08 | 101.1582 | 102.9315 | 2808.75 |
| 2026-09 | 103.5965 | 104.4424 | 2786.45 |
| 2026-10 | 105.6837 | 102.8820 | 2789.15 |
| 2026-11 | 104.4650 | 103.7584 | 2801.48 |
| 2026-12 | 104.8527 | 104.7549 | 2794.64 |
| 2027-01 | 105.0442 | 101.8574 | 2832.29 |
| 2027-02 | 105.8952 | 104.2441 | 2826.03 |
| 2027-03 | 106.4815 | 102.8919 | 2856.50 |
| 2027-04 | 107.4564 | 103.4957 | 2893.10 |
| 2027-05 | 108.2882 | 103.5596 | 2938.10 |
| 2027-06 | 108.3222 | 105.3085 | 2958.04 |
| 2027-07 | 108.9845 | 105.1435 | 2987.43 |
| 2027-08 | 109.1221 | 105.0238 | 3015.60 |
| 2027-09 | 109.0471 | 105.5180 | 3036.07 |
| 2027-10 | 109.5784 | 104.3248 | 3068.76 |
| 2027-11 | 110.0599 | 104.9753 | 3106.23 |
| 2027-12 | 109.6964 | 106.0676 | 3120.16 |

各列月份区间与 OECD 取值月份：

```text
2026Q1   月份 2026-01..2026-03  OECD 取 2026-03  预测标注=否（首月 2026-01 < 快照月 2026-12）
2026Q2   月份 2026-04..2026-06  OECD 取 2026-06  预测标注=否（首月 2026-04 < 快照月 2026-12）
2026Q3   月份 2026-07..2026-09  OECD 取 2026-09  预测标注=否（首月 2026-07 < 快照月 2026-12）
2026Q4   月份 2026-10..2026-12  OECD 取 2026-12  预测标注=否（首月 2026-10 < 快照月 2026-12）
2026 年   月份 2026-01..2026-12  OECD 取 2026-12  预测标注=否（首月 2026-01 < 快照月 2026-12）
2027 年   月份 2027-01..2027-12  OECD 取 2027-12  预测标注=是（首月 2027-01 ≥ 快照月 2026-12）
```

### 3.5 全量数据指纹（控制台导出的 CSV）

| 文件 | 行数(含表头) | sha256 |
|---|---|---|
| `runtime/reality_console/data/eia_weekly.csv` | 6293 | `ee0f2d0b3ee985d06728dcc792173e6850f5833692e65923159a4b83c999ad7a` |
| `runtime/reality_console/data/eia_steo_vintage.csv` | 145 | `d50bda16cf655d25fb6af91b169a16958d97c734cb128432e5ac41ec50008b47` |
| `runtime/reality_console/index.html` | — | `1a03aad7806e28445033a5a607e535b63c99e1a0a12b1eeb668a3930d90d67be` |
| `runtime/reality_console/summary.json` | — | `b19c6c470785fd3ceaf46f3d39ca38e323f24b1fd85951149cc149ff930932d2` |

## 4. 逐项手算（输入 → 算式 → 页面显示值）

### 4.1 库存矩阵

```text
[商业原油(剔 SPR)] WCESTUS1  分母 WCRRIUS2
  最新库存    : 422481 MBBL ÷ 100000 = 4.22481  → 显示「4.22 亿桶」（至 12-11）
  可用天数    : mean4(WCRRIUS2 ≤ 2026-12-11) = (17346 + 17405 + 17442 + 17170) ÷ 4 = 17340.7500  → 422481 ÷ 17340.7500 = 24.3635  → 显示「24.4 天」
  分母截止    : 2026-12-11（距库存周 0 天）  → 无滞后标记
  5 年同周分位: ISO 周 50；历史池 n = 15；≤ 当前值 6 个  → 100 × 6 ÷ 15 = 40.0000  → 显示「分位 40%」，状态「⚪ 中性」
  本周 Δ      : 422481 − 424555(2026-12-04) = -2074 MBBL ÷ 10 = -207.40  → 显示「-207 万桶」
  近 4 周累计  : 422481 − 417797(2026-11-13) = +4684 MBBL ÷ 10 = +468.40  → 显示「+468 万桶」
  微柱宽度    : min(|4684| ÷ (422481 × 0.10) × 48, 48) = min(5.322, 48) = 5.322  → style width:5%（右·红·累库）
[车用汽油] WGTSTUS1  分母 WGFUPUS2
  最新库存    : 226344 MBBL ÷ 100000 = 2.26344  → 显示「2.26 亿桶」（至 12-11）
  可用天数    : mean4(WGFUPUS2 ≤ 2026-12-11) = (8714 + 8655 + 8559 + 8457) ÷ 4 = 8596.2500  → 226344 ÷ 8596.2500 = 26.3306  → 显示「26.3 天」
  分母截止    : 2026-12-11（距库存周 0 天）  → 无滞后标记
  5 年同周分位: ISO 周 50；历史池 n = 15；≤ 当前值 13 个  → 100 × 13 ÷ 15 = 86.6667  → 显示「分位 87%」，状态「🟢 宽松」
  本周 Δ      : 226344 − 223235(2026-12-04) = +3109 MBBL ÷ 10 = +310.90  → 显示「+311 万桶」
  近 4 周累计  : 226344 − 215949(2026-11-13) = +10395 MBBL ÷ 10 = +1039.50  → 显示「+1,040 万桶」
  微柱宽度    : min(|10395| ÷ (226344 × 0.10) × 48, 48) = min(22.044, 48) = 22.044  → style width:22%（右·红·累库）
[馏分油(柴油)] WDISTUS1  分母 WDIUPUS2
  最新库存    : 113340 MBBL ÷ 100000 = 1.13340  → 显示「1.13 亿桶」（至 12-11）
  可用天数    : mean4(WDIUPUS2 ≤ 2026-12-11) = (3917 + 4151 + 3152 + 3809) ÷ 4 = 3757.2500  → 113340 ÷ 3757.2500 = 30.1657  → 显示「30.2 天」
  分母截止    : 2026-12-11（距库存周 0 天）  → 无滞后标记
  5 年同周分位: ISO 周 50；历史池 n = 15；≤ 当前值 0 个  → 100 × 0 ÷ 15 = 0.0000  → 显示「分位 0%」，状态「🔴 极低·紧平衡」
  本周 Δ      : 113340 − 112703(2026-12-04) = +637 MBBL ÷ 10 = +63.70  → 显示「+64 万桶」
  近 4 周累计  : 113340 − 104901(2026-11-13) = +8439 MBBL ÷ 10 = +843.90  → 显示「+844 万桶」
  微柱宽度    : min(|8439| ÷ (113340 × 0.10) × 48, 48) = min(35.740, 48) = 35.740  → style width:36%（右·红·累库）
[库欣(WTI 交割地)] W_EPC0_SAX_YCUOK_MBBL  （无可用天数）
  最新库存    : 24234 MBBL ÷ 100000 = 0.24234  → 显示「0.24 亿桶」（至 12-11）
  5 年同周分位: ISO 周 50；历史池 n = 15；≤ 当前值 6 个  → 100 × 6 ÷ 15 = 40.0000  → 显示「分位 40%」，状态「⚪ 中性」
  本周 Δ      : 24234 − 24491(2026-12-04) = -257 MBBL ÷ 10 = -25.70  → 显示「-26 万桶」
  近 4 周累计  : 24234 − 26147(2026-11-13) = -1913 MBBL ÷ 10 = -191.30  → 显示「-191 万桶」
  微柱宽度    : min(|-1913| ÷ (24234 × 0.10) × 48, 48) = min(37.891, 48) = 37.891  → style width:38%（左·绿·去库）
[天然气储库(Lower 48)] NW2_EPG0_SWO_R48_BCF  （无可用天数）
  最新库存    : 3756 BCF ×1 = 3756  → 显示「3,756 Bcf」（至 12-11）
  5 年同周分位: ISO 周 50；历史池 n = 15；≤ 当前值 15 个  → 100 × 15 ÷ 15 = 100.0000  → 显示「分位 100%」，状态「🟢 宽松」
  本周 Δ      : 3756 − 3811(2026-12-04) = -55 BCF  → 显示「-55 Bcf」
  近 4 周累计  : 3756 − 3882(2026-11-13) = -126 BCF  → 显示「-126 Bcf」
  微柱宽度    : min(|-126| ÷ (3756 × 0.20) × 48, 48) = min(8.051, 48) = 8.051  → style width:8%（左·绿·去库）
```

### 4.2 炼厂与实体流动表

```text
[炼厂开工率] WPULEUS3 (%)
  最新值    : 96.9  → 显示「96.9%」
  周环比    : 96.9 − 97.7(2026-12-04) = -0.8000  → 显示「周环比 -0.8pp」
  5 年同周分位: ISO 周 50；n = 15；≤ 当前值 15  → 100 × 15 ÷ 15 = 100.0000  → 显示「分位 100%」
[美国原油产量] WCRFPUS2 (MBBL/D)
  最新值    : 14202 ÷ 1000 = 14.2020  → 显示「14.20 百万桶/日」
  4 周均    : (14065 + 14088 + 14215 + 14202) ÷ 4 = 14142.5000  ÷ 1000 = 14.1425  → 显示「14.14 百万桶/日」
  同比      : 今年窗 (14065 + 14088 + 14215 + 14202) ÷ 4 = 14142.5000；去年窗截止 2025-12-12，(13814 + 13815 + 13853 + 13843) ÷ 4 = 13831.2500
              100 × (14142.5000 − 13831.2500) ÷ 13831.2500 = +2.2503  → 显示「+2.3%」 class=s6-dt-bear（供给侧增长 = 利空·红）
[美国原油出口] WCREXUS2 (MBBL/D)
  最新值    : 4284 ÷ 1000 = 4.2840  → 显示「4.28 百万桶/日」
  4 周均    : (3269 + 3722 + 3538 + 4284) ÷ 4 = 3703.2500  ÷ 1000 = 3.7033  → 显示「3.70 百万桶/日」
  同比      : 今年窗 (3269 + 3722 + 3538 + 4284) ÷ 4 = 3703.2500；去年窗截止 2025-12-12，(3598 + 3613 + 4009 + 4664) ÷ 4 = 3971.0000
              100 × (3703.2500 − 3971.0000) ÷ 3971.0000 = -6.7426  → 显示「-6.7%」 class=s6-dt-bear（需求侧下降 = 利空·红）
[汽油表观消费] WGFUPUS2 (MBBL/D)
  最新值    : 8457 ÷ 1000 = 8.4570  → 显示「8.46 百万桶/日」
  4 周均    : (8714 + 8655 + 8559 + 8457) ÷ 4 = 8596.2500  ÷ 1000 = 8.5962  → 显示「8.60 百万桶/日」
  同比      : 今年窗 (8714 + 8655 + 8559 + 8457) ÷ 4 = 8596.2500；去年窗截止 2025-12-12，(8726 + 8326 + 8456 + 9078) ÷ 4 = 8646.5000
              100 × (8596.2500 − 8646.5000) ÷ 8646.5000 = -0.5812  → 显示「-0.6%」 class=s6-dt-bear（需求侧下降 = 利空·红）
[馏分油表观消费] WDIUPUS2 (MBBL/D)
  最新值    : 3809 ÷ 1000 = 3.8090  → 显示「3.81 百万桶/日」
  4 周均    : (3917 + 4151 + 3152 + 3809) ÷ 4 = 3757.2500  ÷ 1000 = 3.7572  → 显示「3.76 百万桶/日」
  同比      : 今年窗 (3917 + 4151 + 3152 + 3809) ÷ 4 = 3757.2500；去年窗截止 2025-12-12，(3362 + 3430 + 4158 + 3786) ÷ 4 = 3684.0000
              100 × (3757.2500 − 3684.0000) ÷ 3684.0000 = +1.9883  → 显示「+2.0%」 class=s6-dt-bull（需求侧增长 = 利多·绿）
```

### 4.3 STEO 平衡表（6 列）

```text
[2026Q1] 月份 2026-01..2026-03
  产量 = (106.1898 + 108.9137 + 96.5962) ÷ 3 = 103.899896  → 显示「103.90」
  消费 = (102.2768 + 104.3800 + 102.0316) ÷ 3 = 102.896149  → 显示「102.90」
  隐含供需差 = 103.899896 − 102.896149 = +1.003747  → 显示「+1.00」
  OECD 商业库存(期末) = 2026-03 月值 = 2798.3304  → 显示「2,798」
  月份齐全    : 产量 3/3，消费 3/3 → 出数
[2026Q2] 月份 2026-04..2026-06
  产量 = (95.6819 + 94.6178 + 99.4160) ÷ 3 = 96.571899  → 显示「96.57」
  消费 = (99.5772 + 99.0684 + 101.8052) ÷ 3 = 100.150251  → 显示「100.15」
  隐含供需差 = 96.571899 − 100.150251 = -3.578352  → 显示「-3.58」
  OECD 商业库存(期末) = 2026-06 月值 = 2734.5417  → 显示「2,735」
  月份齐全    : 产量 3/3，消费 3/3 → 出数
[2026Q3] 月份 2026-07..2026-09
  产量 = (101.9057 + 101.1582 + 103.5965) ÷ 3 = 102.220149  → 显示「102.22」
  消费 = (101.7226 + 102.9315 + 104.4424) ÷ 3 = 103.032144  → 显示「103.03」
  隐含供需差 = 102.220149 − 103.032144 = -0.811995  → 显示「-0.81」
  OECD 商业库存(期末) = 2026-09 月值 = 2786.4485  → 显示「2,786」
  月份齐全    : 产量 3/3，消费 3/3 → 出数
[2026Q4] 月份 2026-10..2026-12
  产量 = (105.6837 + 104.4650 + 104.8527) ÷ 3 = 105.000482  → 显示「105.00」
  消费 = (102.8820 + 103.7584 + 104.7549) ÷ 3 = 103.798434  → 显示「103.80」
  隐含供需差 = 105.000482 − 103.798434 = +1.202048  → 显示「+1.20」
  OECD 商业库存(期末) = 2026-12 月值 = 2794.6449  → 显示「2,795」
  月份齐全    : 产量 3/3，消费 3/3 → 出数
[2026 年] 月份 2026-01..2026-12
  产量 = (106.1898 + 108.9137 + 96.5962 + 95.6819 + 94.6178 + 99.4160 + 101.9057 + 101.1582 + 103.5965 + 105.6837 + 104.4650 + 104.8527) ÷ 12 = 101.923107  → 显示「101.92」
  消费 = (102.2768 + 104.3800 + 102.0316 + 99.5772 + 99.0684 + 101.8052 + 101.7226 + 102.9315 + 104.4424 + 102.8820 + 103.7584 + 104.7549) ÷ 12 = 102.469245  → 显示「102.47」
  隐含供需差 = 101.923107 − 102.469245 = -0.546138  → 显示「-0.55」
  OECD 商业库存(期末) = 2026-12 月值 = 2794.6449  → 显示「2,795」
  月份齐全    : 产量 12/12，消费 12/12 → 出数
[2027 年] 月份 2027-01..2027-12（标注「预测」）
  产量 = (105.0442 + 105.8952 + 106.4815 + 107.4564 + 108.2882 + 108.3222 + 108.9845 + 109.1221 + 109.0471 + 109.5784 + 110.0599 + 109.6964) ÷ 12 = 108.164673  → 显示「108.16」
  消费 = (101.8574 + 104.2441 + 102.8919 + 103.4957 + 103.5596 + 105.3085 + 105.1435 + 105.0238 + 105.5180 + 104.3248 + 104.9753 + 106.0676) ÷ 12 = 104.367505  → 显示「104.37」
  隐含供需差 = 108.164673 − 104.367505 = +3.797169  → 显示「+3.80」
  OECD 商业库存(期末) = 2027-12 月值 = 3120.1587  → 显示「3,120」
  月份齐全    : 产量 12/12，消费 12/12 → 出数
```

## 5. 实际输出 HTML（截自 `runtime/reality_console/index.html`）

- 截取范围：`<h2 id='energy'>` 起至 `<h2 id='s10'>` 前，即 §九 全部内容，**未做任何改写**。
- 与当前代码在本机的重渲染结果逐字节比对：**一致**。
- 三张季节带图以 `<img src='charts/eia_*.svg'>` 外链，图表摘要与独立重算见 §6。

**顶栏导航（两枚相关链接）**

```html
<a href='#energy'>九、能源库存</a>
<a href='#s10'>十、发布状态</a>
```

**§九 全文**

```html
<h2 id='energy'>九、全球能源供需与库存时钟</h2>
<p class='note'>数据来源:美国能源信息署(EIA) Open Data API v2——周度石油周报 WPSR / 天然气储存周报 + 月度短期能源展望 STEO。</p>
<p class='note'>数据窗口:周报 2016-01-01 至 2026-12-11;STEO 2021-01 至 2027-12(含预测期)。</p>
<h3>① 能源周度库存时钟</h3>
<div class='s6-wrap'><table class='s6'><tr><th style='width:150px'>品种</th><th>最新库存</th><th>可用天数</th><th>5 年同周分位</th><th>本周 Δ</th><th>近 4 周累计 Δ</th><th>状态</th></tr><tr><td class='s6-cty'>商业原油(剔 SPR)<span class='s6-badge'>可贸易缓冲</span></td><td class='s6-cell'><div class='s6-top'><span class='s6-val'>4.22</span><span class='s6-unit'>亿桶</span></div><div class='s6-dt' style='text-align:left'>至 12-11</div></td><td class='s6-cell'><div class='s6-top'><span class='s6-val'>24.4</span><span class='s6-unit'>天</span></div></td><td class='s6-cell'><span class='s6-ptg'>分位 40%</span><div class='s6-spark'><svg viewBox='0 0 100 24'><polyline fill='none' stroke='#64748b' stroke-width='1.6' points='0.0,7.8 2.6,5.8 5.1,4.2 7.7,3.3 10.3,3.6 12.8,3.0 15.4,4.8 17.9,5.5 20.5,6.8 23.1,9.1 25.6,10.1 28.2,12.4 30.8,14.5 33.3,17.0 35.9,18.8 38.5,19.9 41.0,19.0 43.6,19.5 46.2,18.9 48.7,21.0 51.3,20.3 53.8,15.1 56.4,13.9 59.0,13.8 61.5,15.1 64.1,15.2 66.7,15.4 69.2,14.6 71.8,14.3 74.4,15.2 76.9,17.7 79.5,18.6 82.1,19.2 84.6,19.5 87.2,18.1 89.7,17.1 92.3,16.8 94.9,15.8 97.4,15.1 100.0,15.7'/><circle cx='100' cy='15.7' r='2.4' fill='#64748b'/></svg></div></td><td class='s6-cell'><span class='s6-dt s6-dt-neg'>-207 万桶</span></td><td class='s6-cell'><div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div><div class='s6-bar-pos' style='width:5%'></div></div><span class='s6-dt s6-dt-pos'>+468 万桶</span></div></td><td class='s6-cell'>⚪ 中性</td></tr><tr><td class='s6-cty'>车用汽油<span class='s6-badge'>出行消费</span></td><td class='s6-cell s6-cell-grn'><div class='s6-top'><span class='s6-val'>2.26</span><span class='s6-unit'>亿桶</span></div><div class='s6-dt' style='text-align:left'>至 12-11</div></td><td class='s6-cell'><div class='s6-top'><span class='s6-val'>26.3</span><span class='s6-unit'>天</span></div></td><td class='s6-cell'><span class='s6-ptg s6-ptg-grn'>分位 87%</span><div class='s6-spark'><svg viewBox='0 0 100 24'><polyline fill='none' stroke='#16a34a' stroke-width='1.6' points='0.0,3.0 2.6,4.2 5.1,4.4 7.7,5.2 10.3,8.0 12.8,10.1 15.4,12.9 17.9,14.0 20.5,15.9 23.1,16.6 25.6,17.7 28.2,16.2 30.8,16.1 33.3,16.5 35.9,15.6 38.5,16.6 41.0,17.5 43.6,18.2 46.2,17.9 48.7,17.9 51.3,18.6 53.8,19.0 56.4,18.7 59.0,19.9 61.5,20.4 64.1,19.8 66.7,19.5 69.2,20.2 71.8,21.0 74.4,20.8 76.9,19.2 79.5,20.6 82.1,18.8 84.6,18.9 87.2,18.1 89.7,15.7 92.3,15.0 94.9,14.4 97.4,12.4 100.0,11.0'/><circle cx='100' cy='11.0' r='2.4' fill='#16a34a'/></svg></div></td><td class='s6-cell'><span class='s6-dt s6-dt-pos'>+311 万桶</span></td><td class='s6-cell'><div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div><div class='s6-bar-pos' style='width:22%'></div></div><span class='s6-dt s6-dt-pos'>+1,040 万桶</span></div></td><td class='s6-cell'>🟢 宽松</td></tr><tr><td class='s6-cty'>馏分油(柴油)<span class='s6-badge'>工业货运景气</span></td><td class='s6-cell s6-cell-red'><div class='s6-top'><span class='s6-val'>1.13</span><span class='s6-unit'>亿桶</span></div><div class='s6-dt' style='text-align:left'>至 12-11</div></td><td class='s6-cell'><div class='s6-top'><span class='s6-val'>30.2</span><span class='s6-unit'>天</span></div></td><td class='s6-cell'><span class='s6-ptg s6-ptg-red'>分位 0%</span><div class='s6-spark'><svg viewBox='0 0 100 24'><polyline fill='none' stroke='#dc2626' stroke-width='1.6' points='0.0,5.6 2.6,3.0 5.1,4.8 7.7,7.6 10.3,10.3 12.8,13.3 15.4,17.2 17.9,18.3 20.5,18.1 23.1,17.8 25.6,19.7 28.2,18.4 30.8,18.5 33.3,17.7 35.9,15.0 38.5,12.9 41.0,17.2 43.6,13.2 46.2,12.0 48.7,11.1 51.3,14.1 53.8,14.1 56.4,15.5 59.0,17.4 61.5,16.7 64.1,14.9 66.7,13.5 69.2,13.9 71.8,15.8 74.4,15.9 76.9,18.1 79.5,16.6 82.1,17.9 84.6,21.0 87.2,17.5 89.7,16.1 92.3,15.5 94.9,14.4 97.4,9.3 100.0,8.7'/><circle cx='100' cy='8.7' r='2.4' fill='#dc2626'/></svg></div></td><td class='s6-cell'><span class='s6-dt s6-dt-pos'>+64 万桶</span></td><td class='s6-cell'><div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div><div class='s6-bar-pos' style='width:36%'></div></div><span class='s6-dt s6-dt-pos'>+844 万桶</span></div></td><td class='s6-cell'>🔴 极低·紧平衡</td></tr><tr><td class='s6-cty'>库欣(WTI 交割地)<span class='s6-badge'>交割逼仓前瞻</span></td><td class='s6-cell'><div class='s6-top'><span class='s6-val'>0.24</span><span class='s6-unit'>亿桶</span></div><div class='s6-dt' style='text-align:left'>至 12-11</div></td><td class='s6-na'>—</td><td class='s6-cell'><span class='s6-ptg'>分位 40%</span><div class='s6-spark'><svg viewBox='0 0 100 24'><polyline fill='none' stroke='#64748b' stroke-width='1.6' points='0.0,8.5 2.6,3.8 5.1,3.0 7.7,3.0 10.3,5.4 12.8,4.3 15.4,5.4 17.9,6.3 20.5,8.7 23.1,10.9 25.6,14.8 28.2,15.6 30.8,16.8 33.3,19.0 35.9,20.5 38.5,19.5 41.0,19.6 43.6,19.0 46.2,19.9 48.7,21.0 51.3,17.7 53.8,15.5 56.4,17.3 59.0,15.7 61.5,15.5 64.1,16.5 66.7,17.0 69.2,13.8 71.8,13.0 74.4,12.4 76.9,9.8 79.5,8.4 82.1,9.3 84.6,8.9 87.2,8.8 89.7,10.5 92.3,11.2 94.9,12.0 97.4,12.8 100.0,13.1'/><circle cx='100' cy='13.1' r='2.4' fill='#64748b'/></svg></div></td><td class='s6-cell'><span class='s6-dt s6-dt-neg'>-26 万桶</span></td><td class='s6-cell'><div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div><div class='s6-bar-neg' style='width:38%'></div></div><span class='s6-dt s6-dt-neg'>-191 万桶</span></div></td><td class='s6-cell'>⚪ 中性</td></tr><tr><td class='s6-cty'>天然气储库(Lower 48)<span class='s6-badge'>季节性最强</span></td><td class='s6-cell s6-cell-grn'><div class='s6-top'><span class='s6-val'>3,756</span><span class='s6-unit'>Bcf</span></div><div class='s6-dt' style='text-align:left'>至 12-11</div></td><td class='s6-na'>—</td><td class='s6-cell'><span class='s6-ptg s6-ptg-grn'>分位 100%</span><div class='s6-spark'><svg viewBox='0 0 100 24'><polyline fill='none' stroke='#16a34a' stroke-width='1.6' points='0.0,20.5 2.6,21.0 5.1,20.7 7.7,20.3 10.3,19.8 12.8,18.9 15.4,18.2 17.9,17.6 20.5,16.9 23.1,16.0 25.6,15.2 28.2,14.4 30.8,13.4 33.3,12.8 35.9,12.1 38.5,11.4 41.0,10.8 43.6,10.5 46.2,10.2 48.7,10.0 51.3,9.7 53.8,9.4 56.4,9.2 59.0,9.1 61.5,8.8 64.1,8.5 66.7,8.1 69.2,7.6 71.8,7.1 74.4,6.3 76.9,5.7 79.5,5.1 82.1,4.4 84.6,3.7 87.2,3.2 89.7,3.0 92.3,3.2 94.9,3.4 97.4,3.6 100.0,4.1'/><circle cx='100' cy='4.1' r='2.4' fill='#16a34a'/></svg></div></td><td class='s6-cell'><span class='s6-dt s6-dt-neg'>-55 Bcf</span></td><td class='s6-cell'><div class='s6-bar-row'><div class='s6-track'><div class='s6-zero'></div><div class='s6-bar-neg' style='width:8%'></div></div><span class='s6-dt s6-dt-neg'>-126 Bcf</span></div></td><td class='s6-cell'>🟢 宽松</td></tr></table></div>
<p class='note'>格内:主数=期末库存(石油类 千桶→亿桶;天然气 Bcf);「可用天数」=库存 ÷ 近 4 周均流量(千桶 ÷ 千桶/日 = 天,渲染时现算不落库);「分位%」=过去 5 个完整 ISO 年同周(±1 周,跨年环绕)历史分位;红/橙格=低库存告警(≤15%/≤35%),浅绿格=高库存宽松(≥80%);微柱=近 4 周累计变化(左<b>绿</b>=去库·利多/右<b>红</b>=累库·利空,与 §六 颜色语义一致);「分母滞后 n 周」=该品种的流量序列未覆盖到库存周,可用天数按更早的 4 周均流量估算。</p>
<figure><img src='charts/eia_crude_5y.svg' loading='lazy' alt='美国商业原油库存(剔 SPR)· 5 年季节带'><figcaption><b>美国商业原油库存(剔 SPR)· 5 年季节带</b><br><span class='note'>灰带=过去 5 年同周区间;虚线=5 年中位;细线=去年;实线=今年(单位:亿桶)</span></figcaption></figure>
<figure><img src='charts/eia_distillate_5y.svg' loading='lazy' alt='美国馏分油(柴油)库存 · 5 年季节带'><figcaption><b>美国馏分油(柴油)库存 · 5 年季节带</b><br><span class='note'>灰带=过去 5 年同周区间;虚线=5 年中位;细线=去年;实线=今年(单位:亿桶)</span></figcaption></figure>
<figure><img src='charts/eia_natgas_5y.svg' loading='lazy' alt='Lower 48 地下工作天然气库存 · 5 年季节带'><figcaption><b>Lower 48 地下工作天然气库存 · 5 年季节带</b><br><span class='note'>灰带=过去 5 年同周区间;虚线=5 年中位;细线=去年;实线=今年(单位:Bcf)</span></figcaption></figure>
<h3>② 炼厂抢货与实体流动晴雨表</h3><table><tr><th>指标</th><th>最新周</th><th>最新值</th><th>4 周均</th><th>同比(4 周均)</th><th>读法</th></tr><tr><td>炼厂开工率</td><td class='note'>2026-12-11</td><td><b>96.9%</b></td><td class='note'>周环比 -0.8pp</td><td>分位 100%</td><td class='note'>&gt;90% = 炼厂抢货(与原油投入、可用天数并读);急降多为检修/飓风</td></tr><tr><td>美国原油产量</td><td class='note'>2026-12-11</td><td>14.20 百万桶/日</td><td>14.14 百万桶/日</td><td><span class='s6-dt-bear'>+2.3%</span></td><td class='note'>页岩油边际供给;创新高 = 压制油价、支撑出口</td></tr><tr><td>美国原油出口</td><td class='note'>2026-12-11</td><td>4.28 百万桶/日</td><td>3.70 百万桶/日</td><td><span class='s6-dt-bear'>-6.7%</span></td><td class='note'>出口放大 = 原油轮吨海里需求(直连 §一 BDTI/VLCC)</td></tr><tr><td>汽油表观消费</td><td class='note'>2026-12-11</td><td>8.46 百万桶/日</td><td>8.60 百万桶/日</td><td><span class='s6-dt-bear'>-0.6%</span></td><td class='note'>出行需求锚(汽油可用天数分母)</td></tr><tr><td>馏分油表观消费</td><td class='note'>2026-12-11</td><td>3.81 百万桶/日</td><td>3.76 百万桶/日</td><td><span class='s6-dt-bull'>+2.0%</span></td><td class='note'>工业与货运真实景气(柴油可用天数分母)</td></tr></table><p class='note'>流量类单位为千桶/日(MBBL/D)，展示换算为百万桶/日；同比=近 4 周均值 vs 去年同窗 4 周均值(双端平滑，免疫单周扰动)。同比配色按<b>价格含义</b>(与库存「去库绿·利多 / 累库红·利空」同一语义,而非数值符号):<span class='s6-dt-bull'>需求侧(出口/表观消费)增长=利多·绿</span>、<span class='s6-dt-bear'>下降=利空·红</span>;<span class='s6-dt-bear'>供给侧(原油产量)增长=利空·红</span>、<span class='s6-dt-bull'>下降=利多·绿</span>。</p>
<h3>③ EIA STEO 全球液体燃料供需平衡与修订考古</h3><table><tr><th>百万桶/日</th><th>2026Q1</th><th>2026Q2</th><th>2026Q3</th><th>2026Q4</th><th>2026 年</th><th>2027 年<br><span class='note'>预测</span></th></tr><tr><td>全球液态燃料产量</td><td>103.90</td><td>96.57</td><td>102.22</td><td>105.00</td><td>101.92</td><td>108.16</td></tr><tr><td>全球液态燃料消费</td><td>102.90</td><td>100.15</td><td>103.03</td><td>103.80</td><td>102.47</td><td>104.37</td></tr><tr><td><b>隐含供需差(产−需)</b></td><td><span class='s6-dt-pos' style='min-width:0'>+1.00</span></td><td><span class='s6-dt-neg' style='min-width:0'>-3.58</span></td><td><span class='s6-dt-neg' style='min-width:0'>-0.81</span></td><td><span class='s6-dt-pos' style='min-width:0'>+1.20</span></td><td><span class='s6-dt-neg' style='min-width:0'>-0.55</span></td><td><span class='s6-dt-pos' style='min-width:0'>+3.80</span></td></tr><tr><td>OECD 商业库存(期末,百万桶)</td><td>2,798</td><td>2,735</td><td>2,786</td><td>2,795</td><td>2,795</td><td>3,120</td></tr></table><p class='note'>隐含供需差 = 产量 − 消费(百万桶/日):<span class='s6-dt-neg'>负值=全球去库·利多</span> / <span class='s6-dt-pos'>正值=全球累库·利空</span>;季度与年度为月度均值(月份齐全才出数,缺月留空)。STEO 自最新快照月起为预测值，历史月含 EIA 模型估算。</p><h3>STEO 修订考古:本期快照较上一期改了什么</h3><p class='note'>⏸ <b>月度修订幅度表:待命</b>——现有快照 1 份(2026-12-21→2026-12-21)，尚无跨月基线可比;STEO 每月发布后首个采集日自动追加当日快照，自第二份(跨月)起本表自动出现。</p>
```

**§十 中的 EIA 两行**

```html
<tr><td>EIA · 石油周报 WPSR / 天然气储存周报</td><td class='note'>周度:数据周五截止;石油周三、天然气周四 10:30 ET 发布(UTC 次日晨跑可见;需 EIA_API_KEY)</td><td class='note'>2026-12-11</td><td>✅ 已更新</td><td class='note'>§九</td></tr>
<tr><td>EIA · 短期能源展望 STEO(月度)</td><td class='note'>月度:每月 6-13 日 12:00 ET 发布(日历 steo_release_dates),发布次日 0-2 天窗落快照</td><td class='note'>2026-12-21</td><td>✅ 已更新</td><td class='note'>§九</td></tr>
```

**`summary.json` 的 `energy` 块与 `sections_status`**

```json
{
  "sections_status": {
    "eastasia_rendered": true,
    "energy_rendered": true
  },
  "energy": {
    "weekly_as_of": "2026-12-11",
    "crude_ex_spr_days": 24.36347908827473,
    "crude_ex_spr_flow_as_of": "2026-12-11",
    "crude_pct_5y": 40.0,
    "distillate_pct_5y": 0.0,
    "natgas_pct_5y": 100.0,
    "refinery_util_pct": 96.9,
    "crude_exports_yoy4_pct": -6.742634097204735,
    "steo_latest_snapshot": "2026-12-21",
    "steo_global_balance_mmbd": {
      "2026 年": -0.546,
      "2027 年": 3.797
    }
  }
}
```

## 6. 季节带图摘要与独立重算

| 文件 | 序列 | 图例 | 纵轴刻度 | 期末标注 | 灰带顶点数 | 生成字节 | sha256 |
|---|---|---|---|---|---|---|---|
| `eia_crude_5y.svg` | `WCESTUS1` | 5 年区间 / 5 年中位 / 2025 / 2026 | 3.99 / 4.35 / 4.72 / 5.09 亿桶 | 4.22亿桶 (12-11) | 104 | 7067 | `db1bb80be4943f5e…` |
| `eia_distillate_5y.svg` | `WDISTUS1` | 5 年区间 / 5 年中位 / 2025 / 2026 | 0.95 / 1.19 / 1.43 / 1.68 亿桶 | 1.13亿桶 (12-11) | 104 | 7074 | `735dc9b30a1fb9a3…` |
| `eia_natgas_5y.svg` | `NW2_EPG0_SWO_R48_BCF` | 5 年区间 / 5 年中位 / 2025 / 2026 | 1,227 / 2,194 / 3,160 / 4,127 Bcf | 3,756Bcf (12-11) | 104 | 7010 | `4e6c43813efad5b6…` |

横轴刻度均为 `1月 2月 3月 4月 5月 6月 7月 8月 9月 10月 11月 12月`。
生成脚本内另写一套不依赖 `charts.py` 的朴素实现（§2.11 规则的直译），从原始周报数据重算灰带多边形、中位线、去年线、今年线的**全部顶点坐标**以及纵轴刻度与期末标注，再与 SVG 文本逐一比对：

| 文件 | 顶点总数 | 最大偏差(px) | 结论 |
|---|---|---|---|
| `eia_crude_5y.svg` | 258 | 0.050 | PASS |
| `eia_distillate_5y.svg` | 258 | 0.050 | PASS |
| `eia_natgas_5y.svg` | 258 | 0.050 | PASS |

### 6.1 原油季节带：各 ISO 周的灰带取值（朴素重算，单位 千桶）

历史 ISO 年：2021, 2022, 2023, 2024, 2025；今年 ISO 年：2026（50 点）；去年 2025（52 点）。

| ISO 周 | 样本数 | 下沿 min | 上沿 max | 中位 | 平均 x(天) |
|---|---|---|---|---|---|
| 1 | 5 | 413298 | 482211 | 432403.0 | 4.80 |
| 2 | 5 | 412680 | 486563 | 429911.0 | 11.80 |
| 3 | 5 | 411663 | 476653 | 420678.0 | 18.80 |
| 4 | 5 | 415126 | 475659 | 421912.0 | 25.80 |
| 5 | 5 | 410387 | 469014 | 427432.0 | 32.80 |
| 6 | 5 | 411508 | 471394 | 439450.0 | 39.80 |
| 7 | 5 | 416022 | 479041 | 442964.0 | 46.80 |
| 8 | 5 | 413425 | 484605 | 447163.0 | 53.80 |
| 9 | 5 | 411562 | 498403 | 448530.0 | 60.80 |
| 10 | 5 | 415907 | 500799 | 446994.0 | 67.80 |
| 11 | 5 | 413399 | 502711 | 445042.0 | 74.80 |
| 12 | 5 | 409950 | 501835 | 448207.0 | 81.80 |
| 13 | 5 | 412371 | 498313 | 451417.0 | 88.80 |
| 14 | 5 | 421753 | 492423 | 457258.0 | 95.80 |
| 15 | 5 | 413733 | 493017 | 459993.0 | 102.80 |
| 16 | 5 | 414424 | 493107 | 453625.0 | 109.80 |
| 17 | 5 | 415727 | 485117 | 459633.0 | 116.80 |
| 18 | 5 | 424214 | 484691 | 459528.0 | 123.80 |
| 19 | 5 | 420820 | 486011 | 457020.0 | 130.80 |
| 20 | 5 | 419801 | 484349 | 455168.0 | 137.80 |
| 21 | 5 | 414733 | 479270 | 454689.0 | 144.80 |
| 22 | 5 | 416758 | 474029 | 455922.0 | 151.80 |
| 23 | 5 | 418714 | 467124 | 459652.0 | 158.80 |
| 24 | 5 | 418328 | 463293 | 457105.0 | 165.80 |
| 25 | 5 | 415106 | 460696 | 452342.0 | 172.80 |
| 26 | 5 | 418951 | 452182 | 445476.0 | 179.80 |
| 27 | 5 | 426021 | 458128 | 437580.0 | 186.80 |
| 28 | 5 | 422162 | 457420 | 439687.0 | 193.80 |
| 29 | 5 | 418993 | 456820 | 435598.0 | 200.80 |
| 30 | 5 | 426553 | 439771 | 433049.0 | 207.80 |
| 31 | 5 | 423662 | 445622 | 432010.0 | 214.80 |
| 32 | 5 | 424954 | 439662 | 430678.0 | 221.80 |
| 33 | 5 | 420684 | 433528 | 426029.0 | 228.80 |
| 34 | 5 | 418292 | 425395 | 422944.0 | 235.80 |
| 35 | 5 | 416637 | 427191 | 420707.0 | 242.80 |
| 36 | 5 | 417445 | 429633 | 420592.0 | 249.80 |
| 37 | 5 | 413964 | 430774 | 417513.0 | 256.80 |
| 38 | 5 | 413042 | 430559 | 416287.0 | 263.80 |
| 39 | 5 | 414063 | 429203 | 416931.0 | 270.80 |
| 40 | 5 | 420261 | 439082 | 424239.0 | 277.80 |
| 41 | 5 | 419748 | 437357 | 423785.0 | 284.80 |
| 42 | 5 | 421120 | 439945 | 426024.0 | 291.80 |
| 43 | 5 | 415966 | 436830 | 425509.0 | 298.80 |
| 44 | 5 | 421168 | 440755 | 435104.0 | 305.80 |
| 45 | 5 | 427581 | 439354 | 433003.0 | 312.80 |
| 46 | 5 | 424155 | 448054 | 431665.0 | 319.80 |
| 47 | 5 | 419084 | 449664 | 428448.0 | 326.80 |
| 48 | 5 | 413898 | 445031 | 427503.0 | 333.80 |
| 49 | 5 | 421950 | 440773 | 425691.0 | 340.80 |
| 50 | 5 | 418234 | 443682 | 423571.0 | 347.80 |
| 51 | 5 | 416779 | 436568 | 419995.0 | 354.80 |
| 52 | 5 | 415601 | 431065 | 420646.0 | 361.80 |

坐标系：x ∈ [1, 361.8]，y ∈ [398615.8200, 508603.1800]（千桶，已含 6% 留白）。`X(x) = 10 + (x − 1) ÷ 360.8 × 650`；`Y(y) = 44 + (508603.1800 − y) ÷ 109987.3600 × 204`。


## 7. 交叉比对结论（生成脚本内的独立重算 vs 模块输出）

| 检查项 | 结论 | 备注 |
|---|---|---|
| 文档内 HTML 与当前代码重渲染结果逐字节一致 | PASS | 一致 |
| 商业原油(剔 SPR):可用天数(模块 vs 朴素) | PASS | 24.36347908827473 vs 24.36347908827473 |
| 商业原油(剔 SPR):5 年同周分位(模块 vs 朴素) | PASS | 40.0 vs 40.0 |
| 商业原油(剔 SPR):本周 Δ / 近 4 周累计 Δ(模块 vs 朴素) | PASS | -2074.0/4684.0 vs -2074.0/4684.0 |
| 商业原油(剔 SPR):分母滞后天数(模块 vs 朴素) | PASS | 0 vs 0 |
| 商业原油(剔 SPR):分母滞后标记未显示(与滞后天数一致) | PASS | 滞后 0 天,分母截止 2026-12-11 |
| 商业原油(剔 SPR):显示字符串均出现在 HTML 中 | PASS | {"lvl": "4.22", "days": "24.4", "pct": "分位 40%", "d1": "-207", "d4": "+468", "width": "5%", "status": "⚪ 中性"} |
| 车用汽油:可用天数(模块 vs 朴素) | PASS | 26.330551112403665 vs 26.330551112403665 |
| 车用汽油:5 年同周分位(模块 vs 朴素) | PASS | 86.66666666666667 vs 86.66666666666667 |
| 车用汽油:本周 Δ / 近 4 周累计 Δ(模块 vs 朴素) | PASS | 3109.0/10395.0 vs 3109.0/10395.0 |
| 车用汽油:分母滞后天数(模块 vs 朴素) | PASS | 0 vs 0 |
| 车用汽油:分母滞后标记未显示(与滞后天数一致) | PASS | 滞后 0 天,分母截止 2026-12-11 |
| 车用汽油:显示字符串均出现在 HTML 中 | PASS | {"lvl": "2.26", "days": "26.3", "pct": "分位 87%", "d1": "+311", "d4": "+1,040", "width": "22%", "status": "🟢 宽松"} |
| 馏分油(柴油):可用天数(模块 vs 朴素) | PASS | 30.165679685940514 vs 30.165679685940514 |
| 馏分油(柴油):5 年同周分位(模块 vs 朴素) | PASS | 0.0 vs 0.0 |
| 馏分油(柴油):本周 Δ / 近 4 周累计 Δ(模块 vs 朴素) | PASS | 637.0/8439.0 vs 637.0/8439.0 |
| 馏分油(柴油):分母滞后天数(模块 vs 朴素) | PASS | 0 vs 0 |
| 馏分油(柴油):分母滞后标记未显示(与滞后天数一致) | PASS | 滞后 0 天,分母截止 2026-12-11 |
| 馏分油(柴油):显示字符串均出现在 HTML 中 | PASS | {"lvl": "1.13", "days": "30.2", "pct": "分位 0%", "d1": "+64", "d4": "+844", "width": "36%", "status": "🔴 极低·紧平衡"} |
| 库欣(WTI 交割地):可用天数(模块 vs 朴素) | PASS | None vs None |
| 库欣(WTI 交割地):5 年同周分位(模块 vs 朴素) | PASS | 40.0 vs 40.0 |
| 库欣(WTI 交割地):本周 Δ / 近 4 周累计 Δ(模块 vs 朴素) | PASS | -257.0/-1913.0 vs -257.0/-1913.0 |
| 库欣(WTI 交割地):显示字符串均出现在 HTML 中 | PASS | {"lvl": "0.24", "days": null, "pct": "分位 40%", "d1": "-26", "d4": "-191", "width": "38%", "status": "⚪ 中性"} |
| 天然气储库(Lower 48):可用天数(模块 vs 朴素) | PASS | None vs None |
| 天然气储库(Lower 48):5 年同周分位(模块 vs 朴素) | PASS | 100.0 vs 100.0 |
| 天然气储库(Lower 48):本周 Δ / 近 4 周累计 Δ(模块 vs 朴素) | PASS | -55.0/-126.0 vs -55.0/-126.0 |
| 天然气储库(Lower 48):显示字符串均出现在 HTML 中 | PASS | {"lvl": "3,756", "days": null, "pct": "分位 100%", "d1": "-55", "d4": "-126", "width": "8%", "status": "🟢 宽松"} |
| 炼厂开工率:周环比 / 分位(模块 vs 朴素) | PASS | -0.7999999999999972/100.0 vs -0.7999999999999972/100.0 |
| 美国原油产量:同比配色按价格含义(模块 vs 朴素)且出现在 HTML 中 | PASS | supply 侧 +2.25% → s6-dt-bear |
| 美国原油产量:4 周均 / 同比(模块 vs 朴素) | PASS | 14142.5/2.2503389064618164 vs 14142.5/2.2503389064618164 |
| 美国原油出口:同比配色按价格含义(模块 vs 朴素)且出现在 HTML 中 | PASS | demand 侧 -6.74% → s6-dt-bear |
| 美国原油出口:4 周均 / 同比(模块 vs 朴素) | PASS | 3703.25/-6.742634097204735 vs 3703.25/-6.742634097204735 |
| 汽油表观消费:同比配色按价格含义(模块 vs 朴素)且出现在 HTML 中 | PASS | demand 侧 -0.58% → s6-dt-bear |
| 汽油表观消费:4 周均 / 同比(模块 vs 朴素) | PASS | 8596.25/-0.581160006939224 vs 8596.25/-0.581160006939224 |
| 馏分油表观消费:同比配色按价格含义(模块 vs 朴素)且出现在 HTML 中 | PASS | demand 侧 +1.99% → s6-dt-bull |
| 馏分油表观消费:4 周均 / 同比(模块 vs 朴素) | PASS | 3757.25/1.988327904451683 vs 3757.25/1.988327904451683 |
| STEO 2026Q1:产量/消费均值、隐含差、OECD 期末(模块 vs 朴素) | PASS | prod 103.89989631333333 cons 102.89614893333334 bal 1.003747379999993 oecd 2798.330366 |
| STEO 2026Q2:产量/消费均值、隐含差、OECD 期末(模块 vs 朴素) | PASS | prod 96.57189911666667 cons 100.15025114000001 bal -3.5783520233333377 oecd 2734.541724 |
| STEO 2026Q3:产量/消费均值、隐含差、OECD 期末(模块 vs 朴素) | PASS | prod 102.22014903333333 cons 103.03214406666666 bal -0.8119950333333321 oecd 2786.448514 |
| STEO 2026Q4:产量/消费均值、隐含差、OECD 期末(模块 vs 朴素) | PASS | prod 105.0004821 cons 103.79843413333333 bal 1.2020479666666688 oecd 2794.64485 |
| STEO 2026 年:产量/消费均值、隐含差、OECD 期末(模块 vs 朴素) | PASS | prod 101.92310664083334 cons 102.46924456833334 bal -0.5461379274999985 oecd 2794.64485 |
| STEO 2027 年:产量/消费均值、隐含差、OECD 期末(模块 vs 朴素) | PASS | prod 108.16467347499999 cons 104.36750483333333 bal 3.7971686416666586 oecd 3120.158674 |
| STEO 表:全部显示字符串出现在 HTML 中 | PASS |  |
| STEO 不变量:2026 年四个季度均值再平均 = 年度均值 | PASS | 产量 101.923107 vs 年度 101.923107;隐含差 -0.546138 vs 年度 -0.546138;季度月份 ['2026-01..2026-03', '2026-04..2026-06', '2026-07..2026-09', '2026-10..2026-12'] |
| 季节带图 eia_crude_5y.svg:灰带/中位/去年/今年全部顶点、刻度与期末标注(朴素重算 vs SVG) | PASS | 顶点 104 个,最大偏差 灰带 0.050px / 中位 0.050px / 去年 0.049px / 今年 0.050px;与线上目录同名文件一致=True |
| 季节带图 eia_distillate_5y.svg:灰带/中位/去年/今年全部顶点、刻度与期末标注(朴素重算 vs SVG) | PASS | 顶点 104 个,最大偏差 灰带 0.050px / 中位 0.050px / 去年 0.050px / 今年 0.050px;与线上目录同名文件一致=True |
| 季节带图 eia_natgas_5y.svg:灰带/中位/去年/今年全部顶点、刻度与期末标注(朴素重算 vs SVG) | PASS | 顶点 104 个,最大偏差 灰带 0.050px / 中位 0.050px / 去年 0.049px / 今年 0.050px;与线上目录同名文件一致=True |

共 47 项，失败 0 项。

说明：朴素重算只覆盖 §3–§4 列出的数值与季节带图顶点；迷你走势图顶点（§2.8 给出公式）、§十 状态文案（由单测覆盖，见 §10）不在其内。


## 8. 建议复核清单

1. **单位与量级**：库存 千桶→亿桶（÷1e5）、Δ 千桶→万桶（÷10）、流量 千桶/日→百万桶/日（÷1000）是否处处正确；可用天数的分子分母是否同为「千桶」与「千桶/日」。
2. **可用天数结果是否物理合理**：原油约 20–30 天、汽油/馏分油约 20–35 天属正常区间；若出现上千天或小于 1 天，说明量级错了。
3. **分位定义**：是否为「≤ 当前值」计数；样本筛选是否严格为「前 5 个完整 ISO 年 × ISO 周相邻（±1，跨年环绕）」；跨年周（年初/年末）是否既不漏掉去年同季、也不混入当季观测；`min_n = 8` 是否被遵守。
4. **阈值边界**：15 / 35 / 80 是否含等号，与页面图例文字是否一致。
5. **Δ 基期**：是否按日期最近邻取基期而非下标；缺周时是否宁可留空。
6. **微柱方向**：负值在左且为绿、正值在右且为红，是否与页面说明一致。
7. **流量同比配色**：是否按价格含义（需求侧增长绿 / 供给侧增长红）而非数值符号，表下是否写明该规则。
8. **分母滞后**：流量序列未覆盖到库存周时，格内是否明示「分母滞后 n 周」、`summary.json` 是否给出分母截止日。
9. **STEO 列**：季度/年度是否为月份算术平均；隐含差是否 = 产量 − 消费；OECD 是否取期末月；「预测」标注规则是否如实；**每个季度列的月份区间是否为真实日历季度**（四个季度均值再平均应等于年度均值）。
10. **修订考古**：`s0` 的选取（不同月份）与 ±0.05 阈值；待命提示是否在仅一份快照时出现；年度均值是否须凑满 12 个月。
11. **STEO 月份齐全**：季度/年度列缺月时是否留空而不是取残缺均值；期末月缺失时 OECD 是否留空。
12. **季节带图**：灰带是 min–max 而非分位带；中位数口径；今年线是否只含今年 ISO 年的点。
13. **HTML 安全**：§九 片段内不应出现 `<script`、`on*=` 事件属性、`javascript:`；库内字段一律经 `html.escape(quote=True)`。
14. **零孤儿/零缺失**：每个 `charts/eia_*.svg` 文件都有对应 `<img>`，反之亦然。
15. **summary.json**：`energy` 块只含数值/日期/字典，无 HTML；`energy_rendered` 与是否渲染一致。


## 9. 已知取舍与局限（请复核方重点判断是否可接受）

1. 分位是经验分布函数（≤ 计数）：当前值等于历史最大时必为 100%、等于最小时必为 0%，不会落在 `(0, 1/n)` 区间。
2. 历史池按 **ISO 年**筛选、按 **ISO 周**对齐（与季节带图同口径），周号相邻跨年环绕。残余取舍：当前周为第 52/53 周时，「次年初」一侧的邻居（各历史年的第 1 周）按 ISO 年归并后会比「年末」一侧晚一个季节归档——它们仍在正确的日历位置上，对按位置比较的季节分位无实质影响。
3. `_mean4` 取「截至该周最近 4 个观测」而非严格 28 天：上游缺周时窗口自动拉长。
4. 本周 Δ / 累计 Δ 的基期容差为 ±3 天；缺周时显示「—」而不是错位相减，是有意设计。
5. 微柱满宽基准（石油 10%、天然气 20% 库存）是展示常数，无统计含义。
6. 「预测」标注规则是「列首月 ≥ 最新快照月」：含当月的季度/年度列不会标注，尽管其中当月及以后为预测值。
7. STEO 季度/年度为月度算术平均且含预测月；`eia_steo` 为最新快照镜像，历史月本身含 EIA 模型估算。
8. 修订考古阈值 ±0.05 百万桶/日与「持平」阈值 0.005 为经验值；本地库目前仅 1 份快照，该分支只有单测覆盖，尚未经真实跨月数据验证。
9. 季节带图：历史年只要求 ≥1 个年份存在（图例显示实际年数 N）；偶数样本的中位数取中间两个的平均；灰带为 min–max，极端年份会撑宽；x 轴按 ISO 年 1 月 1 日起算，与日历年初相差 0–3 天；纵轴刻度为 4 条等分线而非整数刻度。
10. 渲染依赖当天日期：STEO 的季度/年度列与 `summary.json` 中 `steo_global_balance_mmbd` 的键随日期变化；周报部分不受影响。
11. 库内日期只接受严格 10 位 ISO，其它行被**静默丢弃**，页面上不会有显式告警（守门器的跳变检查同样跳过这些行）。
12. 可用天数的分母是「炼厂原油投入 / 表观消费」口径，不是最终需求；库欣与天然气不计算可用天数（无匹配流量序列）。
13. 状态文案中的 emoji 与颜色语义（红=低库存利多、绿=高库存利空）是展示层约定，需与 §六 粮食时钟保持一致地理解。


## 10. 对应单元测试

| 文件 | 覆盖点 |
|---|---|
| `tests/test_energy_console.py`（23 项） | 可用天数/Δ 的物理口径与缺周行为；5 年同周分位与样本下限；同比；整页集成（图表 1:1 引用、告警格、summary 块、STEO 考古三种结论）；单快照待命；空库紧凑提示；<52 周不产图；故障隔离与孤儿图清理；投毒日期行丢弃；§十 两行状态规则；变更日志登记；CSV 导出不含 `fetched_at` |
| `tests/test_eia_collector.py`（16 项） | 采集器：仅 `X-Api-Key` 请求头且 URL 不含 Key、UA 前缀、显式排序与 `data[]=value`、分页、单位漂移拒写、增量/回填起点、脱敏、STEO 快照双触发幂等、纯标准库 |
| `tests/test_cross_verify.py`（eia 相关 3 项） | 守门：正常数据 verified、量级/库欣/开工率/STEO 越界、原油库存单周跳变与边界（恰 15% 不标） |
| `tests/test_console_integrity_and_skills_eval.py` | 全部 10 个研究 Skill 的 SQL 模板实库执行 ≥1 行；30 组检索 Top-1 基准 |

## 11. 端到端复现

```bash
make test                                    # 最近一次:234 passed / 3 skipped(挂载 .github、Makefile、compose.yaml 后 237 全通)
make verify                                  # 断网守门 + 生成控制台 + 备份
bash runtime/skills/tp-console/scripts/accept.sh   # 零孤儿/零缺失、CSV 幂等、summary 校验
python3 -m http.server 8642 --bind 127.0.0.1 --directory runtime/reality_console   # 本地预览,打开 /#energy
python3 scratch/build_eia_verify_packet.py   # 重新生成本验证包
```


## 附录 A：相关守门规则（`tp-verify`，`make verify` 时执行）

守门不参与渲染，但决定 §九 数据能否被信任：以下任一为 `mismatch` 时，相关数值不应被直接引用。

```python
_EIA_STOCK_BANDS = (
    ("WCESTUS1", "商业原油库存(剔 SPR)", 300000.0, 700000.0),
    ("W_EPC0_SAX_YCUOK_MBBL", "库欣原油库存", 0.0, 80000.0),
    ("WGTSTUS1", "车用汽油库存", 50000.0, 350000.0),
    ("WDISTUS1", "馏分油库存", 20000.0, 250000.0),
    ("NW2_EPG0_SWO_R48_BCF", "天然气储库(Lower 48)", 500.0, 5000.0),
    ("WCRFPUS2", "美国原油产量", 2000.0, 20000.0),
)

_EIA_STEO_BAND = (50.0, 150.0)

def _eia_series(conn, sid):
    """周报序列 [(ISO 周五, 值)] 升序;只收严格 10 位 ISO 日期行(残缺/投毒日期不参与守门)。"""
    out = []
    for d, v in conn.execute(
            "SELECT week_end, value FROM eia_weekly WHERE series_id=? AND value IS NOT NULL "
            "ORDER BY week_end", (sid,)):
        d = str(d)
        try:
            if len(d) != 10:
                continue
            _dtm.date.fromisoformat(d)
            out.append((d, float(v)))
        except (ValueError, TypeError):
            continue
    return out

def _det_eia(conn):
    """EIA 守门:周报库存/产量正值与量级带 + 库欣 < 同周商业原油 + 炼厂开工率 (0,105]
    + STEO 全球产需量级带 [50,150] + 商业原油库存单周环比 |>15%| 跳变留痕(needs_review)。"""
    out = {}
    series = {}
    issues = []
    for sid, name, lo, hi in _EIA_STOCK_BANDS:
        rows = _eia_series(conn, sid)
        if not rows:
            continue
        series[sid] = dict(rows)
        wk, v = rows[-1]
        if not (lo <= v <= hi):
            issues.append(f"{name} {wk}={v:,.0f} 越出 [{lo:,.0f},{hi:,.0f}]")
    crude = series.get("WCESTUS1") or {}
    cushing = series.get("W_EPC0_SAX_YCUOK_MBBL") or {}
    bad_cush = sorted(w for w, cv in cushing.items() if w in crude and cv >= crude[w])
    if bad_cush:
        issues.append(f"库欣 ≥ 同周商业原油 共 {len(bad_cush)} 周(如 {bad_cush[0]})")
    if crude:
        wk_ref = max(crude)
        out["stocks|latest"] = {
            "module": "eia", "item_key": "stocks|latest", "metric": "physical_bands",
            "db_value": f"{crude[wk_ref]:,.0f}@{wk_ref}",
            "verdict": "mismatch" if issues else "verified",
            "evidence": "; ".join(issues)[:500] if issues else
            f"{len(series)} 条库存/产量序列最新值为正且在量级带内,库欣 < 商业原油(至 {wk_ref})",
            "mirror": None,
        }
    util = _eia_series(conn, "WPULEUS3")
    if util:
        wk, v = util[-1]
        # 硬不变式 (0,105] 违背 → mismatch;落在 (0,40) 虽合法但史所未见(疫期谷值亦 >65%)→ 疑小数错位,留痕复核
        verdict = ("mismatch" if not (0 < v <= 105.0)
                   else "needs_review" if v < 40.0 else "verified")
        out["refinery|latest"] = {
            "module": "eia", "item_key": "refinery|latest", "metric": "utilization_range",
            "db_value": f"{v:.1f}%@{wk}", "verdict": verdict,
            "evidence": (f"炼厂开工率 {v:.1f}% 在 (0,105] 内" if verdict == "verified"
                         else f"炼厂开工率 {v:.1f}% 越出 (0,105]" if verdict == "mismatch"
                         else f"炼厂开工率 {v:.1f}% 低于 40%,疑小数/百分数错位(如 0.969 应为 96.9)"),
            "mirror": None,
        }
    prev_d = prev_v = None
    for d, v in sorted(crude.items()):
        if prev_v and abs(v / prev_v - 1) > 0.15:
            out[f"crude_jump|{d}"] = {
                "module": "eia", "item_key": f"crude_jump|{d}", "metric": "week_jump",
                "db_value": f"{v:,.0f}", "verdict": "needs_review",
                "evidence": (f"商业原油库存周环比 {100 * (v / prev_v - 1):+.1f}%"
                             f"({prev_d} {prev_v:,.0f}→{d} {v:,.0f}),疑缺周错位/上游修订"),
                "mirror": None,
            }
        prev_d, prev_v = d, v
    for sid, name in (("PAPR_WORLD", "全球液态燃料产量"), ("PATC_WORLD", "全球液态燃料消费")):
        rows = conn.execute(
            "SELECT period, value FROM eia_steo WHERE series_id=? AND value IS NOT NULL ORDER BY period",
            (sid,)).fetchall()
        if not rows:
            continue
        lo, hi = _EIA_STEO_BAND
        bad = [f"{p}={v:.1f}" for p, v in rows if not (lo <= v <= hi)]
        last_p, last_v = rows[-1]
        out[f"steo|{sid}"] = {
            "module": "eia", "item_key": f"steo|{sid}", "metric": "magnitude_band",
            "db_value": f"{last_v:.2f}@{last_p}", "verdict": "mismatch" if bad else "verified",
            "evidence": (f"{name} {len(bad)}/{len(rows)} 期越出 [{lo:.0f},{hi:.0f}] 百万桶/日(如 {'; '.join(bad[:3])})"
                         if bad else f"{name} 全部 {len(rows)} 期在 [{lo:.0f},{hi:.0f}] 百万桶/日内"),
            "mirror": None,
        }
    return out
```

## 附录 B：变更日志对 EIA 的摘要口径（`changelog.py:_fact_detail`）

```python
        elif key == "eia_weekly" and latest:
            row = cur.execute(
                "SELECT value FROM eia_weekly WHERE week_end=? AND series_id='WCESTUS1'", (latest,)
            ).fetchone()
            if row and row[0] is not None:
                return f"至 {latest}{rev_tag}（美国商业原油库存 {row[0] / 1e5:.2f} 亿桶）"
        elif key == "eia_steo" and latest:
            row = cur.execute(
                "SELECT AVG(CASE WHEN series_id='PAPR_WORLD' THEN value END) "
                "- AVG(CASE WHEN series_id='PATC_WORLD' THEN value END) FROM eia_steo_vintage "
                "WHERE snapshot_date=? AND series_id IN ('PAPR_WORLD','PATC_WORLD') AND period LIKE ?",
                (latest, latest[:4] + "-%"),
            ).fetchone()
            if row and row[0] is not None:
                return f"快照 {latest}{rev_tag}（{latest[:4]} 年隐含供需差 {row[0]:+.2f} 百万桶/日）"
```

变更日志仅在**新一周落地**（`MAX(week_end)` 变化）时上报 `eia_weekly`，纯历史回填不报。
