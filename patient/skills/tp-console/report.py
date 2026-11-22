"""周报引擎退役后的存活件(2026-11-02 用户裁决:仅保留与控制台 HTML 相关代码)。

本模块原有约 900 行周报 md 引擎(render/七章模板/17 个表格助手)已随
周报产物退役删除(git 历史可考);现仅保留本技能内 reality_console.py
直接引用的部件:
  _tanker_proxy_pct —— 一节油轮失真判定的运价腿(FRO 船东股价代理;
                       2026-11-10 用户裁决:失真判定=各海峡油轮序列×油运价,
                       干散腿 BDRY/_dry_proxy_pct 与主导船型映射 _CP_METRIC
                       均随之退役;2026-11-12 用户裁决:撤销冻结 BDTI 回退,
                       _freight_pct_map 删除+freight_daily 清库,git 可考)
  _ukr_bonds_table  —— 八节乌主权债全景表(md 表格,控制台渲染)
  (_parity_snapshot 平价快照 2026-11-20 接入、同日三轮后随「出口平价
   判定」面板撤下而删除(用户裁决"中期看不到农业出海";采集腿与原始
   序列保留待裁决);复活=git 历史或 PROGRESS 2026-11-20 记档)
"""
from datetime import date as _date, timedelta as _td

from . import indicators


def _load(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


# 运价分位对照窗=2019-01-01 起,与 IMF PortWatch 海峡序列同窗同基期
# (2026-11-10 用户裁决"时间窗口和 IMF 对上";旧制=冻结腿近 5 年/活腿近
# 2 年的漂移防护窗,随裁决统一退役,判例 git 可考)
_IMF_START = "2019-01-01"

# 主导船型映射 _CP_METRIC 已随 2026-11-10 用户裁决退役(失真判定统一为
# 各海峡油轮序列,不再按海峡取主导船型;git 可考)。
# 冻结回退腿 _freight_pct_map(BDTI 历史分位)已随 2026-11-12 用户裁决
# 删除:东财禁源数据不再保留,freight_daily 整表清库(git 可考)。


def _tanker_proxy_pct(conn):
    """油轮腿运价代理 FRO(Frontline 原油轮船东股价)→ (分位, 最新日期)。

    对照窗=2019-01-01 起,与 IMF 海峡通行序列同窗同基期(2026-11-10 用户
    裁决"时间窗口和 IMF 对上";旧制近 2 年窗系 BDRY 时代的漂移防护,随
    裁决退役)。沿革:同日裁决冻结 BDTI 换活源且页面不出现源站名——首选
    BWET(原油轮 FFA ETF,概念最正)因 Yahoo 数据脏弃用(bar 级 ±20% 跳变
    遍布两年、adjclose 与 raw 完全相同不复权、月度采样自相矛盾;
    stooq=JS 挑战页、MI 未收录),改用 FRO 股价:VLCC 现货运价直接驱动
  Frontline 盈利,分位高≈原油轮运价偏热(股价含市场 β/派息除权噪声,
  仅作悖论腿);失真判定=各海峡油轮序列(同日裁决),干散腿 BDRY/
  _dry_proxy_pct 退役(git 可考)。距令 >7 天=运价腿不可用,失真判定
  暂停(2026-11-12 撤销冻结回退,页面直接展示 ⚠️ 不可用)。"""
    rows = _load(conn, "SELECT date, value FROM grain_daily "
                 "WHERE series_id='FRO' AND date>=? ORDER BY date",
                 (_IMF_START,))
    if not rows:
        return None, None
    st = indicators.stats(rows)
    return st.get("pct"), st.get("latest_date")


def _ukr_bonds_table(conn):
    """乌主权债表(交易所日收盘,美分/美元面值):2029/2035 最新价与近 4 周涨跌。

    停火观察的战时定价基准盘——价格向 80+ 收敛=市场定价停火框架;
    期限结构(短端 2029 vs 长端 2035 的价差)=恢复信心定价。
    2026-11-11 用户裁决仅保留日频展示:数据腿=MI 交易所日收盘(D 后缀序列,
    2024-09 上市起);EAVEX 周报腿退役出页面(YTM 为其独有字段,不再展示,
    采集保留为档案/交叉核对,真源=docs 模块七);近 4 周=最新收盘对 28 天
    前最近收盘的涨跌。"""
    rows = []
    # 角色注(动量闸/长端弹性)2026-11-11 用户裁决删除,判读真源=docs 模块七读法段
    for sid, label in (("UKRBOND_2029D", "2029"), ("UKRBOND_2035D", "2035")):
        hist = conn.execute(
            "SELECT date, price FROM bond_daily "
            "WHERE series_id=? AND price IS NOT NULL ORDER BY date",
            (sid,)).fetchall()
        if len(hist) < 2:
            continue
        d, price = hist[-1]
        tgt = (_date.fromisoformat(d) - _td(days=28)).isoformat()
        cands = [r for r in hist if r[0] <= tgt]
        base = (cands[-1] or hist[0])[1] if cands else hist[0][1]
        chg4w = (100.0 * (price - base) / base) if base else None
        rows.append(
            f"<tr><td>乌债 {label}</td><td>{d}</td><td>{price:.1f}</td>"
            f"<td>{indicators.fmt_yoy(chg4w)}</td></tr>")
    if not rows:
        return ""
    return ("<table><tr><th>债券</th><th>最新收盘</th><th>价格(美分)</th>"
            "<th>近4周</th></tr>" + "".join(rows) + "</table>")
