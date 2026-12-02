#!/usr/bin/env bash
# trade-pulse 每日采集、控制台生成与数据库备份编排脚本。
# 默认直连；受限网络环境下显式设置 TPA_DAILY_PROXY（如 http://host:port）即可开启代理补跑。
set -u
cd "$(dirname "$0")/.."
mkdir -p data/logs data/backup
PROXY="${TPA_DAILY_PROXY:-}"
FAIL=0

echo "===== $(date '+%F %T') 本地日常采集开始 ====="

# 1. 全量增量采集（单源故障由 _safe 隔离；主进程级异常记入 FAIL）
if ! python3 main.py collect; then
  echo "[daily] main.py collect 异常退出" >&2
  FAIL=1
fi

_proxy_leg() {
  local mod="$1" entry="$2" fail_msg="$3"
  http_proxy="$PROXY" https_proxy="$PROXY" HTTP_PROXY="$PROXY" HTTPS_PROXY="$PROXY" \
    python3 - "$mod" "$entry" <<'EOF' || echo "$fail_msg"
import json, sys; sys.path.insert(0, ".")
import tp
cfg = json.load(open("config.json", encoding="utf-8"))
conn = tp.db.connect()
try:
    getattr(getattr(tp, sys.argv[1]), sys.argv[2])(conn, cfg)
finally:
    conn.close()
EOF
}

# 2. 可选代理补跑（仅当 TPA_DAILY_PROXY 非空时执行）
if [ -n "$PROXY" ]; then
  _proxy_leg newswatch run "[daily] newswatch 代理补跑失败(代理不可达?),跳过"
  _proxy_leg ukrbonds run_mi "[daily] ukrbonds MI 日频补跑失败(代理不可达?),跳过"
  _proxy_leg koreahs run "[daily] koreahs 代理补跑失败(代理不可达?),跳过"
  _proxy_leg taiwan run "[daily] taiwan 代理补跑失败(代理不可达?),跳过"
  _proxy_leg taiwanitem run "[daily] taiwanitem 代理补跑失败(代理不可达?),跳过"
  # 韩国旬报外部交叉验证(Google News 韩文检索):仅重跑验证段,不重复刮关税厅列表
  _proxy_leg koreacustoms verify_pending "[daily] koreacustoms 代理补跑失败(代理不可达?),跳过"
fi

# 3. 生成 HTML 控制台与图表
if ! python3 skills/tp-console/reality_console.py; then
  echo "[daily] reality_console.py 生成失败" >&2
  FAIL=1
fi

# 4. 在线数据库快照备份（原子写入 + 滚动保留最近 14 份）
if ! python3 - <<'EOF'
import gzip, os, shutil, sqlite3, time
from pathlib import Path

bak = Path("data/backup")
bak.mkdir(exist_ok=True)
dst = bak / ("db-" + time.strftime("%Y%m%d") + ".gz")
pid = os.getpid()
tmp_db = bak / f"db-tmp-{pid}"
tmp_gz = bak / f"{dst.name}.tmp-{pid}"
try:
    s = sqlite3.connect("data/trade_pulse.db")
    d = sqlite3.connect(tmp_db)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()
    with open(tmp_db, "rb") as fi, gzip.open(tmp_gz, "wb") as fo:
        shutil.copyfileobj(fi, fo)
    tmp_gz.replace(dst)
finally:
    for p in (tmp_db, tmp_gz):
        if p.exists():
            p.unlink()

olds = sorted(bak.glob("db-*.gz"))
for p in olds[:-14]:
    p.unlink()
print(f"[backup] {dst.name}({dst.stat().st_size // 1024} KB);目录共保留 {len(list(bak.glob('db-*.gz')))} 份")
EOF
then
  echo "[daily] 数据库备份失败(采集结果不受影响)" >&2
  FAIL=1
fi

python3 main.py status || FAIL=1
echo "===== $(date '+%F %T') 完成 ====="
exit "$FAIL"
