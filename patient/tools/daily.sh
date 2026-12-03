#!/usr/bin/env bash
# tradepulse 每日采集、控制台生成与数据库备份编排脚本。
# 默认直连；受限网络环境下显式设置 TPA_DAILY_PROXY（如 http://host:port）即可对直连失败腿开启代理补跑。
set -u
cd "$(dirname "$0")/.."
mkdir -p data/logs data/backup
PROXY="${TPA_DAILY_PROXY:-}"
FAIL=0
COLLECT_LOG="$(mktemp)"
trap 'rm -f "$COLLECT_LOG"' EXIT

echo "===== $(date '+%F %T') 本地日常采集开始 ====="

# 1. 全量增量采集（单源故障由 _safe 隔离；主进程级异常记入 FAIL）
set -o pipefail
if ! python3 main.py collect | tee "$COLLECT_LOG"; then
  echo "[daily] main.py collect 异常退出" >&2
  FAIL=1
fi
set +o pipefail

_proxy_leg() {
  local leg="$1" mod="$2" entry="$3" fail_msg="$4"
  # 仅当第 1 步直连该腿失败时才走代理补跑，避免每日重复请求同一源站
  if ! grep -qF "[ERROR] ${leg} 采集失败" "$COLLECT_LOG"; then
    return 0
  fi
  http_proxy="$PROXY" https_proxy="$PROXY" HTTP_PROXY="$PROXY" HTTPS_PROXY="$PROXY"     python3 main.py run "$mod" --entry "$entry" || echo "$fail_msg"
}

# 2. 可选代理补跑（仅当 TPA_DAILY_PROXY 非空且直连失败时执行）
if [ -n "$PROXY" ]; then
  _proxy_leg newswatch newswatch run "[daily] newswatch 代理补跑失败(代理不可达?),跳过"
  _proxy_leg ukrbonds-mi ukrbonds run_mi "[daily] ukrbonds MI 日频补跑失败(代理不可达?),跳过"
  _proxy_leg taiwan taiwan run "[daily] taiwan 代理补跑失败(代理不可达?),跳过"
  _proxy_leg taiwanitem taiwanitem run "[daily] taiwanitem 代理补跑失败(代理不可达?),跳过"
fi

# 3. 生成 HTML 控制台与图表
if ! python3 skills/tp-console/reality_console.py; then
  echo "[daily] reality_console.py 生成失败" >&2
  FAIL=1
fi

# 4. 控制台后跨模块随机抽样外部交叉验证（失败不中断主流程）
if [ -n "$PROXY" ]; then
  http_proxy="$PROXY" https_proxy="$PROXY" HTTP_PROXY="$PROXY" HTTPS_PROXY="$PROXY"     python3 skills/tp-verify/verifier.py --sample 5 || echo "[daily] tp-verify 抽检失败(不影响产出),跳过"
else
  python3 skills/tp-verify/verifier.py --sample 5 || echo "[daily] tp-verify 抽检失败(不影响产出),跳过"
fi

# 5. 在线数据库快照备份（原子写入 + 滚动保留最近 14 份）
if ! python3 main.py backup; then
  echo "[daily] 数据库备份失败(采集结果不受影响)" >&2
  FAIL=1
fi

python3 main.py status || FAIL=1
echo "===== $(date '+%F %T') 完成 ====="
exit "$FAIL"
