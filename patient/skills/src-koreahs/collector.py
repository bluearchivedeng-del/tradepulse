"""UN Comtrade 订阅 API——韩国月度 HS 分解(品目之下的商品真相层)。

韩国板块的"品目内分解"数据源:半导体(8542)拆 854231 处理器/854232
存储器/854239 其他,计算机(8471)拆 847170 存储单元(SSD 归此)/
847130 便携/847150 处理单元等。月频,与 MOTIE 月报同月轴但晚 2~3 周、
口径为确定值。旬报点亮异常 → 本表落地归因,加总恒等式验收:
Σ(8542+8541) ≈ MOTIE"半导体"行、Σ8471 ≈ MOTIE"컴퓨터"行
(性质别分组≈HS 集合,初值/确定值差进带宽,见 run 后对数输出)。

端点判例(2026-11-11 本机实测):
- 订阅端点 /data/v1/get/C/M/HS,header=Ocp-Apim-Subscription-Key,
  key 在项目根 .env 的 COMTRADE_KEY(勿入库勿提交,gitignore 已拦);
- **韩国报告方代码=410**——检索摘要会误给 144(=斯里兰卡),用错
  码静默返回空 data 无任何报错,以 410 为准;
- 本机须代理 https_proxy=http://127.0.0.1:7897(urllib 自动识别,
  CI 直连);无代理表现为空响应体 JSON 解析失败;
- **批量判例**:period 与 cmdCode 均收逗号列表,一次调用=12 月×
  全部码 → 96 个月全史 8 块×2 流=16 次调用(免费档 500 次/天);
  partnerCode 省略时返回全部伙伴行(约 40-250 行/组合),客户端
  按白名单过滤;
- **韩国月度上报严重滞后(2026-11-11 判例)**:对照国加拿大 2026-06
  已到货,而韩国 2026 全年未报——本表韩国腿截至 2025-12,2026 归因
  待其批量补报;近期月份的快速分解须走 KCS 关税统计门户(二期,
  tradedata.go.kr 匿名查询,端点攻坚见附录 D)。增量固定刷最近
  3 个月(幂等,韩国补报后自动追上)。

对数判例(2026-11-11 开通时):2024-12 854232 世界行 74.44 亿美元,
伙伴序=台湾(21.8)>中国(20.9)>香港(19.7)>越南(6.6)——HBM 赴台
封装的指纹,与公开叙事一致。
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from . import db

BASE = "https://comtradeapi.un.org/data/v1/get/C/M/HS"
REPORTER = 410          # 韩国 ISO 数字码(144=斯里兰卡,勿混)
_SLEEP = 1.2            # 预览接口同款限流节奏
_RETRIES = 4
_CHUNK = 12             # 每次 period 数(批量判例实测)

# HS 码清单:恒等式锚 + 半导体/计算机家族细分。
# 判例(2026-11-11):MOTIE"컴퓨터"品目≠HS8471 本体——2025-10 实测
# 8471 仅 63M$ 而 847330(计算机部件,SSD 板卡/模组归此口径)高达
# 2,041M$;故计算机家族=8471 全系 + 8470/8473 部件腿。
CODES = [
    "8542", "8541",                                    # HS4 锚(对数用)
    "854231", "854232", "854239",                      # IC 细分:处理器/存储器/其他
    "8471", "8470", "8473", "847330",                  # 计算机家族:本体+部件巨兽腿
    "847130", "847141", "847150", "847160", "847170",  # 便携/一体机/处理单元/输入输出/存储单元
]
# 入库伙伴白名单(0=世界):中国/美国/台湾/越南/香港/日本/德国/新加坡/印度
PARTNERS = {0, 156, 842, 490, 704, 344, 392, 276, 702, 356}


def _load_key():
    env_val = os.environ.get("COMTRADE_KEY", "").strip()
    if env_val:
        return env_val
    try:
        with open(db.REPO_ROOT / ".env", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("COMTRADE_KEY="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if val:
                        return val
    except FileNotFoundError:
        pass
    return None


def _pull(periods, flow, key, retries=_RETRIES):
    """一批(≤12 月×全部码)查询 → 行列表;error/空体线性退避重试。"""
    params = urllib.parse.urlencode({
        "reporterCode": REPORTER,
        # 判例:period 收 YYYYMM 裸串(带横杠报"field period is invalid")
        "period": ",".join(p.replace("-", "") for p in periods),
        "cmdCode": ",".join(CODES),
        "flowCode": flow,
    })
    last = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                f"{BASE}?{params}",
                headers={"Ocp-Apim-Subscription-Key": key,
                         "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=90) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            err = payload.get("error")
            if err:
                raise RuntimeError(f"Comtrade 错误: {err}")
            if "data" not in payload:
                raise RuntimeError(f"响应无 data: {str(payload)[:120]}")
            return payload["data"] or []
        except urllib.error.HTTPError as e:
            # 判例:重查询(12月×11码≈20s)偶发网关 400/429,带体重试
            try:
                body = e.read().decode("utf-8", "replace")[:200]
            except Exception:  # noqa: BLE001
                body = ""
            last = RuntimeError(f"HTTP {e.code}: {body}")
            if attempt < retries:
                time.sleep(5 * attempt)
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt < retries:
                time.sleep(3 * attempt)
    raise RuntimeError(
        f"Comtrade 韩国 HS 拉取失败({flow} {periods[0]}~): {last}")


def _month_range(start, end):
    out, y, m = [], int(start[:4]), int(start[5:7])
    while f"{y:04d}-{m:02d}" <= end:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def run(conn, cfg, backfill=False):
    key = _load_key()
    if not key:
        print("[koreahs] 缺 COMTRADE_KEY(.env),跳过")
        return 0
    today = date.today()
    end = f"{today.year:04d}-{today.month:02d}"
    sub = (cfg or {}).get("koreahs", cfg or {})
    if backfill:
        months = _month_range(sub.get("start", "2019-01"), end)
    else:
        # 增量:最近 3 个月(T+2~3 周到货+修订缓冲,幂等覆盖)
        months = _month_range(
            f"{today.year - (today.month <= 3):04d}-"
            f"{(today.month - 3 - 1) % 12 + 1:02d}", end)
    total = 0
    for flow in ("X", "M"):
        n = 0
        for i in range(0, len(months), _CHUNK):
            chunk = months[i:i + _CHUNK]
            rows = []
            for r in _pull(chunk, flow, key):
                v = r.get("primaryValue")
                if r.get("partnerCode") in PARTNERS and v is not None:
                    p = r["period"]
                    rows.append((f"{p[:4]}-{p[4:]}", str(r["cmdCode"]),
                                 flow, r["partnerCode"], v))
            n += db.upsert_many(
                conn, "korea_hs_monthly",
                ["month", "hs", "flow", "partner", "value_usd"], rows)
            conn.commit()
            time.sleep(_SLEEP)
        print(f"[koreahs] {flow} {months[0]}~{months[-1]} 写入 {n} 行")
        total += n
    return total
