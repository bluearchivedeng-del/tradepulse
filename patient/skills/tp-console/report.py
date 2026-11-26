"""控制台公共渲染辅助件（海峡基准起点常量与乌主权债汇总表）。"""
from datetime import date as _date, timedelta as _td

from . import indicators

_IMF_START = "2019-01-01"


def _ukr_bonds_table(conn):
    """生成乌克兰主权债（2029/2035）交易所日收盘与近 4 周涨跌 HTML 表格。"""
    rows = []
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
