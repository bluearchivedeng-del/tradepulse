"""航贸运价指数采集器(新浪财经宏观库,装载名 freight)。

§一「航贸运价参考」子区的数据源(2026-11-22 用户裁决:AIS 失真自动判定
撤销,运价直接成图与海峡 AIS 并读;FRO 股价代理同日退役)。旧
freight_daily(东财 BDI 族 6 指数+HARPEX)2026-11-12 因东财禁源清库,
本腿=同名表新浪源复活(用户线索:手机版宏观库 Excel 导出端点;真实拼写
vMacExcle.php——新浪自己少拼一个 e,cate=industry 为正确拼写)。

源与端点:http://quotes.sina.cn/mac/view/vMacExcle.php
  ?cate=industry&event=22&from=0&num=5000&condition=
GBK 编码 CSV 文本:首行标题、次空行、第 3 行列头,", " 分隔,数据倒序
(最新在前)。BCI/BSI/BDI/BCTI/BDTI 五列 2006-09-28 起日度约 4000~5000 点
(BHMI 死列仅 1 点、HRCI 2011 年断,均不取;BCTI 序列约 400 点缺段属源
方缺口,如实保留)。免 key 免登录直连(国内 CDN,无需代理);全量拉取
幂等 upsert(单次约 5000 行,不做增量分页——量小,简单可靠)。

判例(2026-11-22 实测):本 Excel 导出端点无 Referer 防盗链(同门
jsonp 接口 getMacDATA 有,勿混用);AKShare 的 macro_china_bdti_index
走东财 datacenter(本项目禁源),勿参考其 URL。
"""
import urllib.request

from . import db

URL = ("http://quotes.sina.cn/mac/view/vMacExcle.php"
       "?cate=industry&event=22&from=0&num=5000&condition=")
UA = "Mozilla/5.0 (X11; Linux x86_64) trade-pulse/0.1"


def run(conn, cfg):
    entries = (cfg.get("freight") or {}).get("indices", [])
    if not entries:
        return
    req = urllib.request.Request(URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode("gbk")
    lines = [l for l in text.splitlines() if l.strip()]
    cols = [p.strip() for p in lines[1].split(", ")]
    di = cols.index("截止日期")
    for e in entries:
        want = e["col"].strip()
        try:
            ci = cols.index(want)
        except ValueError:               # 源方改列名即显式报出,不静默
            print(f"[freight] {e['index_id']} 列名未命中,跳过;表头={cols}")
            continue
        rows = []
        for l in lines[2:]:
            parts = [p.strip() for p in l.split(", ")]
            if len(parts) <= ci or not parts[ci] or not parts[di]:
                continue
            try:
                v = float(parts[ci])
            except ValueError:
                continue
            if v > 0:                    # 剔零(源方偶发 0 占位)
                rows.append((e["index_id"], parts[di], v))
        n = db.upsert_many(conn, "freight_daily",
                           ["index_id", "date", "value"], rows)
        conn.commit()
        latest = rows[0][1] if rows else "—"   # 倒序返回,首行即最新
        print(f"[freight] {e['index_id']} 写入 {n} 行 → 数据至 {latest}")
    return True
