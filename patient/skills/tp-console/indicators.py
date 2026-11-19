"""指标计算:7 日均值、2019 以来历史分位、同比、状态灯。

刻意保持朴素:历史分位天然含同期/季节对比;
显式季节调整与 ML 异常检测留给后续版本。
"""
from datetime import date, timedelta

WINDOW = 7


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def rolling_means(values, window=WINDOW):
    return [_mean(values[i - window + 1:i + 1])
            for i in range(window - 1, len(values))]


def percentile_of(current, distribution):
    if not distribution:
        return None
    below = sum(1 for v in distribution if v <= current)
    return 100.0 * below / len(distribution)


def status_light(pct):
    if pct is None:
        return "⚠️ 数据不足"
    if pct < 5 or pct > 95:
        return "🔴 极端"
    if pct < 20 or pct > 80:
        return "🟠 偏离"
    return "🟢 正常"


def stats(rows, window=WINDOW, seasonal=False, lookback_days=None):
    """rows: [(date:str, value), ...] 任意顺序;window 按频率选(日度 7 / 月度 3)。

    seasonal=True 时分位只与"同月历史"比较(粮食贸易南北半球季节性强,
    全史分位会在每年淡季误报;同月分位天然含季节对照)。
    日度序列的同比为"近 window 日均值 vs 去年同窗均值"(双端平滑,
    免疫单日 0 值/AIS 缺口伪影);月度序列仍为最新月 vs 去年同月。
    lookback_days=N 时对照分布仅取最近 N 天(运价等跨世纪序列用:
    2003-10 超级周期会稀释当前体制下的极端判定;对照样本 <30 回退全历史)。
    """
    obs = sorted((d, v) for d, v in rows if v is not None)
    if not obs:
        return {"latest_date": None, "status": "⚠️ 无数据"}
    dates = [d for d, _ in obs]
    values = [v for _, v in obs]
    latest_date, latest_value = obs[-1]
    if len(values) < window:  # 样本不足时用全部均值,避免除零
        window = max(1, len(values))
    cur = _mean(values[-window:])
    dist = rolling_means(values, window)
    if lookback_days:
        try:
            cut = (date.fromisoformat(latest_date[:10])
                   - timedelta(days=lookback_days)).isoformat()
            recent = [m for j, m in enumerate(dist)
                      if dates[j + window - 1] >= cut]
            if len(recent) >= 30:
                dist = recent
        except ValueError:  # 月度日期无法做天级回溯,保持全历史
            pass
    if seasonal:
        lm = latest_date[5:7]
        dist = [m for j, m in enumerate(dist)
                if dates[j + window - 1][5:7] == lm] or dist
    pct = percentile_of(cur, dist)

    yoy = None
    if len(latest_date) == 7:
        # 月度序列:与去年同月(±1 个月容差)比较
        y, m = int(latest_date[:4]), int(latest_date[5:7])
        target_key = (y - 1) * 12 + m
        for d, v in obs:
            if len(d) == 7 and v:
                key = int(d[:4]) * 12 + int(d[5:7])
                if abs(key - target_key) <= 1 and v:
                    yoy = 100.0 * (latest_value - v) / v
                    break
    else:
        # 日度序列:近 window 日均值 vs 去年同窗均值——单日观测噪声大,
        # 末日恰为 0/AIS 缺口会使"单日 vs 单日"同比爆出 ±100% 伪影
        # (实测富查伊拉:月均 4.7 万吨/日健康而末日=0 → 显示 -100%)
        target = date.fromisoformat(latest_date) - timedelta(days=365)
        prior = [v for d, v in obs
                 if abs((date.fromisoformat(d) - target).days) <= 10 and v]
        if prior:
            base = sum(prior) / len(prior)
            yoy = 100.0 * (cur - base) / base

    if len(obs) < 30:
        # 新序列样本积累期:分位与状态灯无统计意义,不输出
        return {
            "latest_date": latest_date,
            "latest_value": latest_value,
            "mean7": cur,
            "pct": None,
            "yoy": yoy,
            "status": "⏳ 样本积累中",
            "n_obs": len(obs),
        }

    return {
        "latest_date": latest_date,
        "latest_value": latest_value,
        "mean7": cur,
        "pct": pct,
        "yoy": yoy,
        "status": status_light(pct),
        "n_obs": len(obs),
    }


def fmt(v, digits=0, suffix=""):
    if v is None:
        return "—"
    return f"{v:,.{digits}f}{suffix}"


def fmt_yoy(v):
    if v is None:
        return "—"
    return f"{v:+.1f}%"
