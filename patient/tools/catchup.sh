#!/usr/bin/env bash
# 开机补跑(2026-11-05 待办落地;判例:11-03/04/05 三次 10:30 关机断采均手动补)。
# 由 crontab @reboot 调用(sleep 90 等网络就绪后);亦可用作手动兜底检查。
# 幂等前提:daily.sh 全步骤可重复(collect 幂等/控制台重生成/快照当日覆盖)。
# 判定标记=当日 daily.log 中的「本地日常采集开始」行。三段式:
#   10:30 前开机→退出(让位常规档);10:30~10:45 开机→等到 10:46 复查标记
#   (堵住"常规档已错过+catchup 又提前退出"的当日双漏窗口,2026-11-05 夜补);
#   10:45 后开机→查标记,无则补跑。
set -u
cd "$(dirname "$0")/.."
mkdir -p data/logs

TODAY=$(date '+%F')
NOW_MIN=$(( $(date '+%H') * 60 + $(date '+%M') ))
if [ "$NOW_MIN" -lt 630 ]; then        # 10:30 前开机:让位常规 crontab,直接退出
  exit 0
fi
if [ "$NOW_MIN" -lt 645 ]; then        # 10:30~10:45 间开机:常规档已错过——
  while [ $(( $(date '+%H') * 60 + $(date '+%M') )) -lt 646 ]; do
    grep -q "^===== ${TODAY} .* 本地日常采集开始" data/logs/daily.log 2>/dev/null && exit 0
    sleep 60                           # 等到 10:46 再查一次(最长约 16 分钟;
  done                                 # 此窗口内若常规档因故补发,标记在则退出)
fi
if grep -q "^===== ${TODAY} .* 本地日常采集开始" data/logs/daily.log 2>/dev/null; then
  exit 0                              # 当日已跑(标记在,含中途失败——
fi                                    # 失败腿由次日 collect 12 天重叠窗自愈)

echo "===== $(date '+%F %T') 开机补跑触发(@reboot:当日 10:30 常规采集未跑)====="
exec bash tools/daily.sh
