"""油轮运价代理采集器:Yahoo 行情腿(装载名 market,现役独腿=FRO;技能文件夹名
src-bdry 沿用历史——BDRY 干散腿 2026-11-10 退役,git 可考)。

2026-11-03 用户裁决新增控制台「九、市场坐标」章节;2026-11-06 用户裁决
整节撤销(价格类信息不适于预测,判断基准=§六 PSD)——分三批撤尽:
①CFTC 持仓与 CBOT 价差;②USD/BRL 与盘榨腿;③能源锚(豆粕/豆油/WTI)。
采集函数与 quote 按裁决删除(git 历史可考),复活=market.run 接线 +
config quotes 键 + kernel SCHEMA + CSV 导出(附录 B)。cot_weekly/
fx_daily 表与 grain_daily 内 CORN/WHEAT/SOYBEAN/_DEF/_M2/SOYMEAL/
SOYOIL/WTI 旧序列已于 2026-11-06 清库(清前快照 data/backup/
db-20261106b.gz,复活须重回填)。

现役腿(config market.quotes,现仅 1 条,Yahoo v8 图表接口;BDRY 干散腿
2026-11-10 用户裁决"失真判定仅油轮"后退役,序列已于 2026-11-12 清出 grain_daily(快照 db-purge-20261112-152841.gz),
复活=加回 quote+report 恢复 _dry_proxy_pct):
FRO(Frontline 原油轮船东股价)——§一 各海峡油轮序列失真判定腿
(2026-11-10 用户裁决接入:冻结 BDTI 换活源、页面文案不出现源站名;
tp/report._tanker_proxy_pct 2019-01-01 起与海峡序列同窗分位(2026-11-10
用户裁决"时间窗口和 IMF 对上";旧制近 2 年窗系 BDRY 时代漂移防护,已退役);
VLCC 现货驱动船东盈利,分位高
≈原油轮运价偏热;BWET 弃用判例=report.py docstring 与 docs 附录 C)。
**本机需代理**(https_proxy=http://127.0.0.1:7897,直连为区域同意墙)
——与 newswatch 同款环境变量方案,urllib 自动识别;daily.sh ②b 补跑。
旧 grainprices/cot/fx 采集器代码未入 git,本模块为 2026-11-03 新写。
"""
import json
import time
import urllib.parse
import urllib.request

from . import db

YAHOO_URL = ("https://query1.finance.yahoo.com/v8/finance/chart/"
             "{symbol}?interval=1d&range=10y")
UA = "Mozilla/5.0 (X11; Linux x86_64) trade-pulse/0.1"


def _get(url, timeout=60, retries=3):
    last = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as e:  # noqa: BLE001 代理未开/瞬断退避重试
            last = e
            if attempt < retries:
                time.sleep(attempt * 5)
    raise last


def _normalize(v, unit):
    """量纲防呆(旧判例):美元/蒲 与 美分/蒲 相差 100 倍,落入 1.5~40
    视为美元口径 ×100,统一美分/蒲。"""
    if unit == "cents_bu" and 1.5 <= v <= 40:
        return v * 100
    return v


def _yahoo_series(symbol):
    payload = json.loads(_get(YAHOO_URL.format(
        symbol=urllib.parse.quote(symbol))))
    result = payload["chart"]["result"][0]
    ts = result.get("timestamp") or []
    closes = result["indicators"]["quote"][0].get("close") or []
    from datetime import datetime, timezone
    out = []
    for t, c in zip(ts, closes):
        if c is not None:
            out.append((datetime.fromtimestamp(t, tz=timezone.utc)
                        .strftime("%Y-%m-%d"), float(c)))
    if not out:
        raise RuntimeError(f"Yahoo {symbol} 空数据")
    return out


def collect_quotes(conn, entries):
    """config market.quotes → 各表(前缀/远月进 grain_daily,BRL 进 fx_daily)。"""
    for e in entries:
        try:
            rows = _yahoo_series(e["yahoo"])
        except Exception as err:  # noqa: BLE001 单序列失败不拖垮其余
            print(f"[market] {e['name']}({e['yahoo']}) 拉取失败: {err}")
            continue
        unit = e.get("unit")
        db_rows = [(e["series_id"], d, _normalize(v, unit)) for d, v in rows]
        n = db.upsert_many(conn, e.get("table", "grain_daily"),
                           ["series_id", "date", "value"], db_rows)
        conn.commit()
        print(f"[market] {e['name']}({e['yahoo']}) 写入 {n} 行 → "
              f"{e.get('table', 'grain_daily')}.{e['series_id']}")
        time.sleep(1)
    return True


def run(conn, cfg):
    collect_quotes(conn, (cfg.get("market") or {}).get("quotes", []))
