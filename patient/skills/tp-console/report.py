"""周报引擎退役后的存活件(2026-11-02 用户裁决:仅保留与控制台 HTML 相关代码)。

本模块原有约 900 行周报 md 引擎(render/七章模板/17 个表格助手)已随
周报产物退役删除(git 历史可考);现仅保留本技能内 reality_console.py
直接引用的部件:
  _ukr_bonds_table  —— 八节乌主权债全景表(md 表格,控制台渲染)
  (_tanker_proxy_pct FRO 股价代理 2026-11-22 随 AIS 失真自动判定撤销而
   删除——运价改由§一 航贸运价参考子区直接成图并读(数据=src-freight
   新浪腿,BDTI/BCTI 等);沿革:2026-11-10 接入、11-12 撤冻结 BDTI 回退,
   git 可考;复活=backup/retire-fro-*.tar.gz 归档)
  (_parity_snapshot 平价快照 2026-11-20 接入、同日三轮后随「出口平价
   判定」面板撤下而删除(用户裁决"中期看不到农业出海";采集腿与原始
   序列保留待裁决);复活=git 历史或 PROGRESS 2026-11-20 记档)
"""
from datetime import date as _date, timedelta as _td

from . import indicators


# §一 数据窗口文案用的海峡序列起点(运价对照窗 2019-01-01 旧制已随
# 失真判定撤销退役,2026-11-22,git 可考;运价图自身窗口=全史)
_IMF_START = "2019-01-01"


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
        base = cands[-1][1] if cands else hist[0][1]
        chg4w = (100.0 * (price - base) / base) if base else None
        rows.append(
            f"<tr><td>乌债 {label}</td><td>{d}</td><td>{price:.1f}</td>"
            f"<td>{indicators.fmt_yoy(chg4w)}</td></tr>")
    if not rows:
        return ""
    return ("<table><tr><th>债券</th><th>最新收盘</th><th>价格(美分)</th>"
            "<th>近4周</th></tr>" + "".join(rows) + "</table>")
